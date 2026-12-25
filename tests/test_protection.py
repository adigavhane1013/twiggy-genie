import asyncio
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from app.auth import issue_token
from app.limits import MAX_BUDGET, MAX_QUANTITY
from app.main import app
from app.protection import MAX_BODY_BYTES, RateLimiter, RequestGuard

PREFS = dict(city="Pune", diet="veg", allergens=[], budget=500)


def test_rate_limiter_expires_and_isolates():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    assert limiter.consume([("a", 2)]) is None
    assert limiter.consume([("a", 2)]) is None
    assert limiter.consume([("a", 2)]) == 60
    assert limiter.consume([("b", 2)]) is None
    now[0] = 59.5
    assert limiter.consume([("a", 2)]) == 1
    now[0] = 60
    assert limiter.consume([("a", 2)]) is None


def test_rate_limit_capacity_and_atomicity():
    limiter = RateLimiter(capacity=2)
    assert limiter.consume([("a", 1), ("b", 4)]) is None
    assert limiter.consume([("a", 1), ("b", 4)]) is not None
    assert limiter.buckets["b"][1] == 1
    assert limiter.consume([("c", 2)]) is not None
    assert len(limiter.buckets) == 2


@pytest.fixture
def guarded():
    fake = FastAPI()

    @fake.post("/api/{tail:path}")
    @fake.post("/mcp")
    async def accept(request: Request):
        return {"length": len(await request.body())}

    @fake.get("/api/stream")
    async def updates():
        async def events():
            yield "first\n"
            yield "second\n"
        return StreamingResponse(events(), media_type="text/event-stream")

    return TestClient(RequestGuard(fake, rate_limits=True))


@pytest.mark.parametrize("path,limit", [("/api/eval/token", 60),
                                       ("/api/auth/signup", 12),
                                       ("/api/auth/login", 15)])
def test_anonymous_limits_ignore_forwarded_header(guarded, path, limit):
    for index in range(limit):
        assert guarded.post(path, json={}, headers={"X-Forwarded-For": str(index)}).status_code == 200
    response = guarded.post(path, json={}, headers={"X-Forwarded-For": "different"})
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0
    assert response.headers["cache-control"] == "no-store"


def test_chat_routes_share_verified_owner_limit(guarded):
    headers = {"Authorization": "Bearer " + issue_token(uuid4()).token}
    for i in range(30):
        path = "/api/genie/chat" + ("/stream" if i % 2 else "")
        assert guarded.post(path, json={}, headers=headers).status_code == 200
    assert guarded.post("/api/genie/chat", json={}, headers=headers).status_code == 429
    other = {"Authorization": "Bearer " + issue_token(uuid4()).token}
    assert guarded.post("/api/genie/chat/stream", json={}, headers=other).status_code == 200


def test_body_size_and_headers(guarded):
    response = guarded.post("/api/test", content=b"x" * MAX_BODY_BYTES)
    assert response.json() == {"length": MAX_BODY_BYTES}
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert guarded.post("/mcp", content=b"x" * (MAX_BODY_BYTES + 1)).status_code == 413


def test_chunked_body_limit_before_handler():
    called = False

    async def handler(scope, receive, send):
        nonlocal called
        called = True

    async def run():
        messages = iter([
            {"type": "http.request", "body": b"x" * MAX_BODY_BYTES, "more_body": True},
            {"type": "http.request", "body": b"x", "more_body": False},
        ])
        responses = []

        async def receive():
            return next(messages)

        async def send(message):
            responses.append(message)

        scope = {"type": "http", "path": "/api/test", "method": "POST", "headers": [],
                 "client": ("127.0.0.1", 1)}
        await RequestGuard(handler, rate_limits=False)(scope, receive, send)
        assert responses[0]["status"] == 413
        assert not called

    asyncio.run(run())


def test_stream_preserves_chunks_without_response_buffer(guarded):
    assert guarded.get("/api/stream").text == "first\nsecond\n"


def test_evaluator_remains_public_and_fresh(monkeypatch):
    # Explicitly enable production limits around the actual API, independent of pytest defaults.
    monkeypatch.setenv("TWIGGY_RATE_LIMITS", "on")
    client = TestClient(app)
    a = client.post("/api/eval/token", json=PREFS)
    b = client.post("/api/eval/token", json=PREFS)
    assert a.status_code == b.status_code == 200
    assert a.json()["token"] != b.json()["token"]


@pytest.mark.parametrize("budget", [MAX_BUDGET + 1, 2**31])
def test_invalid_budget_returns_422(budget):
    response = TestClient(app).post("/api/eval/token", json=PREFS | {"budget": budget})
    assert response.status_code == 422


@pytest.mark.parametrize("quantity", [MAX_QUANTITY + 1, 2**31])
def test_invalid_quantity_preserves_cart(quantity):
    client = TestClient(app)
    token = client.post("/api/eval/token", json=PREFS).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    assert client.post("/api/cart/items", headers=headers,
                       json={"dish_id": "D0412", "quantity": quantity}).status_code == 422
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_accumulated_quantity_rejected_before_mutation():
    # Exercise the service with a smaller bound so a normal-priced cart can reach it.
    from unittest.mock import patch
    client = TestClient(app)
    token = client.post("/api/eval/token", json=PREFS | {"budget": 1000}).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    with patch("app.cart.MAX_QUANTITY", 2):
        assert client.post("/api/cart/items", headers=headers,
                           json={"dish_id": "D0412", "quantity": 2}).status_code == 200
        assert client.post("/api/cart/items", headers=headers,
                           json={"dish_id": "D0412", "quantity": 1}).status_code == 422
    assert client.get("/api/cart", headers=headers).json()["total"] == 456


def test_real_mcp_with_protection_enabled(monkeypatch, mcp_base):
    from test_mcp import client, call
    monkeypatch.setenv("TWIGGY_RATE_LIMITS", "on")

    async def run():
        async with client(mcp_base) as session:
            cart = await call(session, "add_to_cart", dish_id="D0412", quantity=1)
            assert cart["total"] == 228
            await call(session, "add_to_cart", dish_id="D0412", quantity=2**31, fail=True)
            assert (await call(session, "view_cart"))["total"] == 228

    asyncio.run(run())


@pytest.mark.parametrize("field,value", [("quantity", MAX_QUANTITY + 1),
                                         ("max_total", MAX_BUDGET + 1)])
def test_intent_bound_without_provider(field, value):
    from pydantic import ValidationError
    from app.genie.intent import Intent
    fields = dict.fromkeys(Intent.model_fields) | dict(action="order", less_spicy=False,
                                                      exclude_allergens=[])
    with pytest.raises(ValidationError):
        Intent(**(fields | {field: value}))
