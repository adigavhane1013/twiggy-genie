"""One authenticated MCP connection per Genie turn. No shared user state."""
import os
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from time import perf_counter
from uuid import UUID

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

# The model may request these. Explicit user decisions belong to the orchestrator.
MODEL_TOOLS = frozenset({
    "search_restaurants", "get_menu", "view_cart", "add_to_cart", "set_quantity",
    "replace_item", "remove_item", "preview_order", "track_order",
    "get_order_memory", "repeat_to_cart", "list_orders",
})
DECISION_TOOLS = frozenset({"approve_amount", "place_order", "cancel_order"})


class ToolError(Exception):
    """A rejected operation. Never retry a write automatically."""


@dataclass(frozen=True)
class Trace:
    tool: str
    ok: bool
    elapsed_ms: int


class GenieClient:
    def __init__(self, session, tools):
        self._session = session
        self.schemas = {
            tool.name: {"name": tool.name, "description": tool.description,
                        "parameters": tool.inputSchema}
            for tool in tools if tool.name in MODEL_TOOLS
        }
        self.trace: list[Trace] = []
        self.emit = None
        self.language = "en"
        self._search_announced = False

    async def call(self, name: str, **arguments) -> dict:
        """Dispatch a model tool call. Never route model output to decision methods."""
        if name not in self.schemas:
            raise ToolError("Tool unavailable to the model")
        return await self._invoke(name, arguments)

    async def confirm_preview(self, pending):
        """Only the explicit reply handler may call this with server-held data."""
        args = {"confirmation_id": pending["confirmation_id"]}
        if pending["next_action"] == "approve_amount":
            return await self._invoke("approve_amount", dict(args, approved_total=pending["total"]))
        if pending["next_action"] == "confirm_order":
            return await self._invoke("place_order", dict(args, confirmed=True))
        raise ToolError("Unknown confirmation step")

    async def confirm_cancellation(self, pending):
        if pending.get("next_action") != "confirm_cancel":
            raise ToolError("No cancellation pending")
        return await self._invoke("cancel_order", {"order_id": pending["order_id"]})

    async def _invoke(self, name, arguments):
        if self.emit:
            self.emit("tool_start", {"tool": name})
        start = perf_counter()
        ok = False
        try:
            response = await self._session.call_tool(name, arguments)
            if response.isError:
                message = next((block.text for block in response.content
                                if block.type == "text"), "Tool rejected request")
                raise ToolError(message)
            if response.structuredContent is None:
                raise ToolError("Missing structured result")
            ok = True
            return response.structuredContent
        finally:
            trace = Trace(name, ok, round(1000 * (perf_counter() - start)))
            self.trace.append(trace)
            if self.emit:
                self.emit("tool_end", asdict(trace))
                if ok:
                    self.publish(name, response.structuredContent)

    def publish(self, name, data):
        # Never stream raw arguments, preview credentials or arbitrary tool results.
        if name in {"view_cart", "repeat_to_cart", "add_to_cart", "set_quantity", "replace_item", "remove_item"}:
            self.emit("cart", data)
        elif name in {"preview_order", "approve_amount"}:
            self.emit("cart", data["cart"])
        elif name == "place_order":
            self.emit("cart_cleared", {})
        elif name == "search_restaurants" and not self._search_announced:
            self._search_announced = True
            self.emit("text", {"text": "Maine nearby restaurants check kiye. " if self.language == "hinglish"
                               else "I checked nearby restaurants. "})
        if name in {"repeat_to_cart", "add_to_cart", "set_quantity", "replace_item"}:
            lines = ", ".join(f"{x['quantity']} × {x['name']}" for x in data["items"])
            message = (f"{data['restaurant_name']} se {lines}. Estimated delivery {data['eta_minutes']} minutes. "
                       if self.language == "hinglish" else
                       f"{lines} from {data['restaurant_name']}. Estimated delivery in {data['eta_minutes']} minutes. ")
            self.emit("text", {"text": message})


@asynccontextmanager
async def connect(token: str, *, turn_id: UUID | None = None):
    """Use the raw bearer token from verified request auth and a server-configured URL."""
    if not token or any(c.isspace() for c in token):
        raise ValueError("Expected one raw bearer token")
    url = httpx.URL(os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp"))
    if url.scheme != "https" and not (
        url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError("Remote MCP requires HTTPS")
    headers = {"Authorization": f"Bearer {token}"}
    if turn_id is not None:
        headers["X-Twiggy-Turn"] = str(turn_id)
    async with httpx.AsyncClient(
        headers=headers, trust_env=False,
        follow_redirects=False, timeout=20,
    ) as http:
        async with streamable_http_client(str(url), http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                missing = (MODEL_TOOLS | DECISION_TOOLS) - {t.name for t in tools}
                if missing:
                    raise ToolError(f"Missing Twiggy tools: {sorted(missing)}")
                yield GenieClient(session, tools)
