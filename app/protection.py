"""Bound public request work without buffering streaming responses."""
import math
import os
import time
from threading import Lock

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from .auth import current_id

MAX_BODY_BYTES = 64 * 1024
WINDOW = 60
MAX_BUCKETS = 20_000


class RateLimiter:
    """Bounded fixed-window counters, shared by requests in one process."""

    def __init__(self, clock=time.monotonic, capacity=MAX_BUCKETS):
        self.clock = clock
        self.capacity = capacity
        self.buckets = {}
        self.prune_after = 0
        self.lock = Lock()

    def consume(self, rules):
        """Atomically allow all applicable limits or return Retry-After seconds."""
        now = self.clock()
        with self.lock:
            if now >= self.prune_after:
                self.buckets = {k: v for k, v in self.buckets.items() if v[0] > now}
                self.prune_after = now + WINDOW
            entries = []
            for key, limit in rules:
                expiry, count = self.buckets.get(key, (now + WINDOW, 0))
                if expiry <= now:
                    expiry, count = now + WINDOW, 0
                if count >= limit:
                    return max(1, math.ceil(expiry - now))
                entries.append((key, expiry, count + 1))
            if len(self.buckets) + sum(k not in self.buckets for k, _, _ in entries) > self.capacity:
                # Fail closed rather than evict active counters under a flood.
                return WINDOW
            for key, expiry, count in entries:
                self.buckets[key] = (expiry, count)
        return None


def rate_rules(scope, headers):
    path = scope["path"].rstrip("/")
    ip = (scope.get("client") or ("unknown", 0))[0]
    # Use ASGI's trusted peer address, never a user-supplied X-Forwarded-For.
    rules = []
    if path == "/api/eval/token":
        rules = [(("eval", ip), 60), (("eval", "*"), 180)]
    elif path == "/api/auth/signup":
        rules = [(("signup", ip), 12), (("signup", "*"), 60)]
    elif path == "/api/auth/login":
        rules = [(("login", ip), 15), (("login", "*"), 120)]
    elif path in {"/api/genie/chat", "/api/genie/chat/stream"}:
        rules = [(("chat-ip", ip), 60), (("chat", "*"), 120)]
        scheme, _, token = headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token:
            try:
                owner = current_id(HTTPAuthorizationCredentials(scheme=scheme, credentials=token))
            except HTTPException:
                pass
            else:
                rules.append((("chat-owner", str(owner)), 30))
    elif path == "/mcp":
        # Internal Genie also uses MCP on loopback; allow tool-intensive turns.
        rules = [(("mcp", ip), 1200), (("mcp", "*"), 2400)]
    elif path.startswith("/api/"):
        rules = [(("api", ip), 600)]
    return rules


class RequestGuard:
    """Pure ASGI middleware; SSE is passed through without buffering."""

    def __init__(self, app, *, limiter=None, rate_limits=None):
        self.app = app
        self.limiter = limiter if limiter is not None else RateLimiter()
        self.rate_limits = rate_limits

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        protected = path == "/mcp" or path.startswith(("/mcp/", "/api/"))
        headers = Headers(scope=scope)

        async def secure_send(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["X-Content-Type-Options"] = "nosniff"
                h["X-Frame-Options"] = "DENY"
                h["Referrer-Policy"] = "no-referrer"
                if protected:
                    h["Cache-Control"] = "no-store"
            await send(message)

        async def reject(status, detail, **extra):
            await JSONResponse({"detail": detail}, status_code=status,
                               headers=extra or None)(scope, receive, secure_send)

        if not protected:
            return await self.app(scope, receive, secure_send)

        enabled = self.rate_limits if self.rate_limits is not None else (
            os.getenv("TWIGGY_RATE_LIMITS", "on").lower() != "off")
        if enabled:
            retry = self.limiter.consume(rate_rules(scope, headers))
            if retry is not None:
                return await reject(429, "Too many requests. Try again later.",
                                    **{"Retry-After": str(retry)})

        lengths = headers.getlist("content-length")
        if lengths:
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
                return await reject(400, "Invalid Content-Length")
            # Avoid converting arbitrarily large digit strings to integers.
            digits = lengths[0].lstrip("0") or "0"
            if len(digits) > len(str(MAX_BODY_BYTES)) or int(digits) > MAX_BODY_BYTES:
                return await reject(413, "Request body too large")

        # Count actual bytes too, for chunked requests or a missing length.
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                return await reject(413, "Request body too large")
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        consumed = False

        async def replay():
            nonlocal consumed
            if consumed:
                return await receive()
            consumed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, secure_send)
