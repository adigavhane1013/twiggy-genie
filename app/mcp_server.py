"""Expose commerce services through the official MCP Streamable HTTP transport."""
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import auth, cart_api, checkout, lifecycle, menu, order_memory, restaurants, tracking
from .cart import CartService, CartView
from .config import validate_production
from .db import engine
from .delivery import destination
from .models import GenieThread, Profile

server = Server("twiggy")
logger = logging.getLogger(__name__)


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MenuRequest(menu.MenuFilters):
    restaurant_id: str = Field(pattern=r"^R[0-9]{3}$")


class CartItemRequest(Empty):
    expected_version: int | None = Field(default=None, strict=True, ge=0)
    dish_id: cart_api.DishID


class QuantityRequest(CartItemRequest):
    quantity: cart_api.PositiveInt


class SwapRequest(CartItemRequest):
    new_dish_id: cart_api.DishID


class OrderRequest(Empty):
    order_id: UUID


class HistoryRequest(Empty):
    active_only: bool = False
    limit: int = Field(default=20, ge=1, le=100, strict=True)


# The same models validate arguments and publish schemas to clients.
TOOLS = {
    "search_restaurants": (restaurants.SearchFilters, restaurants.SearchResults,
                           "Find restaurants in your city. Check get_menu for eligible dishes."),
    "get_menu": (MenuRequest, menu.Menu, "List dishes matching your profile and filters."),
    "view_cart": (Empty, CartView, "Read your cart, total in INR and delivery estimate."),
    "add_to_cart": (cart_api.AddItem, CartView, "Add portions. max_total can lower the budget."),
    "set_quantity": (QuantityRequest, CartView, "Set the exact portion count of an existing dish."),
    "replace_item": (SwapRequest, CartView, "Swap a cart dish, keeping its portion count."),
    "remove_item": (CartItemRequest, CartView, "Remove a whole cart line on request."),
    "preview_order": (Empty, checkout.Preview,
                      "Show this preview to the user. Follow next_action before placing."),
    "approve_amount": (checkout.AmountApproval, checkout.Preview,
                       "Above INR 2000 only, after explicit amount approval. Show the new "
                       "preview and ask again before placing with the new confirmation_id."),
    "place_order": (checkout.PlaceRequest, checkout.Receipt,
                    "Only after a separate explicit yes to the current preview, set "
                    "confirmed=true and use its unexpired confirmation_id."),
    "get_order_memory": (order_memory.Recall, order_memory.Memory,
                         "Read your last or most frequent delivered meal, optionally by restaurant."),
    "repeat_to_cart": (order_memory.Repeat, CartView,
                       "On request only, copy your delivered meal into an empty cart at current "
                       "prices. Always preview again and ask for confirmation."),
    "list_orders": (HistoryRequest, tracking.History,
                    "Read your recent orders, newest first; optionally only active orders."),
    "track_order": (OrderRequest, tracking.Tracking, "Track one of your orders."),
    "cancel_order": (OrderRequest, tracking.Tracking,
                     "Cancel your order before preparation if requested."),
}


@server.list_tools()
async def list_tools():
    return [
        types.Tool(name=name, description=description, inputSchema=args.model_json_schema(),
                   outputSchema=result.model_json_schema(mode="serialization"))
        for name, (args, result, description) in TOOLS.items()
    ]


# Only Genie supplies a turn fence. Independent MCP clients are unaffected.
MUTATIONS = frozenset({
    "add_to_cart", "set_quantity", "replace_item", "remove_item", "repeat_to_cart",
    "preview_order", "approve_amount", "place_order", "cancel_order",
})


def execute(name, args, owner, turn=None):
    # Session and transaction stay on the same worker thread.
    with Session(engine) as db:
        if turn is not None and name in MUTATIONS:
            # Same lock order as start/finish_turn; hold through the commerce commit.
            db.get(Profile, owner, with_for_update=True)
            row = db.get(GenieThread, owner, with_for_update=True)
            if (row is None or row.turn_id != turn or not row.busy_until
                    or row.busy_until <= datetime.now(timezone.utc)):
                raise HTTPException(409, "Conversation changed. Check your cart and orders.")
        if name in ("search_restaurants", "get_menu"):
            user = auth.profile(owner, db)
            target = destination(db, owner, user)
            if name == "get_menu":
                return menu.get_menu(db, user, args.restaurant_id, args, target)
            return restaurants.search_restaurants(db, user, args, target)
        if name == "get_order_memory":
            return order_memory.recall(db, owner, args)
        if name == "list_orders":
            return tracking.history(db, owner, limit=args.limit, active_only=args.active_only)
        if name == "track_order":
            return tracking.track_order(args.order_id, db, owner)
        if name == "cancel_order":
            return tracking.cancel_order(args.order_id, db, owner)

        cart = CartService(db, owner)
        if name == "repeat_to_cart":
            return order_memory.repeat(cart, args)
        if name == "view_cart":
            return cart.view()
        if name == "add_to_cart":
            return cart_api.add_to_cart(args, cart)
        if isinstance(args, CartItemRequest) and args.expected_version is not None:
            if args.expected_version != cart.cart.version:
                raise HTTPException(409, "Cart changed. Please review it again.")
        if name == "set_quantity":
            return cart.set_quantity(args.dish_id, args.quantity)
        if name == "replace_item":
            return cart.replace(args.dish_id, args.new_dish_id)
        if name == "remove_item":
            return cart.remove(args.dish_id)
        if name == "preview_order":
            return checkout.preview_order(cart)
        if name == "approve_amount":
            return checkout.approve_amount(args, cart)
        if name == "place_order":
            return checkout.place_order(args, cart)
        raise ValueError("Unknown tool")


def error(message):
    return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=message)])


@server.call_tool(validate_input=False)
async def call_tool(name, arguments):
    if name not in TOOLS:
        return error("Unknown tool")
    try:
        args = TOOLS[name][0].model_validate(arguments)
    except ValidationError as exc:
        issue = exc.errors()[0]
        field = ".".join(map(str, issue["loc"])) or "arguments"
        return error(f"{field}: {issue['msg']}")
    try:
        state = server.request_context.request.state
        result = await run_in_threadpool(execute, name, args, state.owner, state.turn)
        return result.model_dump(mode="json")
    except HTTPException as exc:
        return error(str(exc.detail))
    except SQLAlchemyError as exc:
        logger.error("MCP database operation failed (%s)", type(exc).__name__)
        return error("Commerce operation failed")
    except Exception:
        logger.exception("MCP commerce operation failed")
        return error("Commerce operation failed")


@asynccontextmanager
async def lifespan(app):
    validate_production(os.environ)
    manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
    async with lifecycle.lifespan(app), manager.run():
        app.state.mcp = manager
        yield


class MCPTransport:
    """Authenticate every message, including initialization and tool discovery."""

    async def __call__(self, scope, receive, send):
        request = Request(scope)
        origin = request.headers.get("origin")
        if origin and origin not in os.getenv("MCP_ALLOWED_ORIGINS", "").split(","):
            response = JSONResponse({"detail": "Origin denied"}, status_code=403)
            return await response(scope, receive, send)
        try:
            request.state.owner = auth.current_id(await auth.bearer(request))
            request.state.turn = None
            header = request.headers.get("x-twiggy-turn")
            if header is not None:
                try:
                    request.state.turn = UUID(header)
                except ValueError:
                    raise HTTPException(400, "Invalid conversation turn") from None
        except HTTPException as exc:
            response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                                    headers=exc.headers)
            return await response(scope, receive, send)
        await request.app.state.mcp.handle_request(scope, receive, send)
