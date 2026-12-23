"""Cancellation targets come from owned order records and are confirmed separately."""
import re
from datetime import datetime, timezone
from uuid import UUID

from .planner import stop, words

CANCEL_YES = {"yes, cancel it", "yes cancel it", "confirm cancellation"}
CANCEL_NO = {"no, keep it", "no keep it", "keep order", "keep my order"}
PLAIN_YES = {"yes", "ha", "haan"}
ID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
REQUEST = re.compile(
    rf"(?:please )?cancel (?:my )?(?:(latest|last|most recent) )?order"
    rf"(?: ({ID})| from (.+?))?(?: please)?[?]?"
)


def request(text):
    return REQUEST.fullmatch(text)


def describe(order):
    # Short label for a human. The complete ID remains in the owned server record.
    stamp = datetime.fromisoformat(order["created_at"]).astimezone(timezone.utc)
    return (f"{order['restaurant_name']} · ₹{order['total']} · {order['status']} "
            f"· #{order['order_id'][:8]} · {stamp:%d %b %H:%M} UTC")


async def preview(client, memory, oid):
    order = await client.call("track_order", order_id=oid)
    if not order["can_cancel"]:
        return dict(status="blocked", order=order,
                    message=f"Cannot cancel an order with status {order['status']}.")
    memory["pending"] = {"next_action": "confirm_cancel", "order_id": order["order_id"]}
    return dict(status="cancel_preview", order=order, next_action="confirm_cancel",
                message=f"Cancel this simulated order? {describe(order)}. "
                        "Cancellation is available only before preparation starts.")


async def begin(client, memory, *, latest=False, oid=None, restaurant=None):
    if oid:
        return await preview(client, memory, str(UUID(oid)))
    result = await client.call("list_orders", active_only=not latest, limit=100)
    rows = result["orders"]
    if not rows and not latest:
        result = await client.call("list_orders", limit=1)
        if not result["orders"]:
            return stop("clarify", "You have no orders to cancel.")
        return stop("blocked", "No active orders to cancel. Your latest order is "
                    + result["orders"][0]["status"] + ".")
    if restaurant:
        rows = [o for o in rows if words(o["restaurant_name"]) == words(restaurant)]
    if not rows:
        return stop("clarify", "I couldn't find that order. Which order do you mean?")
    if latest and not restaurant:
        return await preview(client, memory, rows[0]["order_id"])
    if result["has_more"]:
        return stop("clarify", "Several orders match. Please specify the full order ID.")
    if latest or len(rows) == 1:
        return await preview(client, memory, rows[0]["order_id"])
    memory["cancel_choice"] = rows
    lines = "\n".join(f"{i}. {describe(o)}" for i, o in enumerate(rows, 1))
    return dict(status="clarify", order_choices=rows,
                message=f"Which order would you like to cancel?\n{lines}")


async def choose(client, memory, rows, index):
    if index < 0 or index >= len(rows):
        memory["cancel_choice"] = rows
        return dict(status="clarify", order_choices=rows,
                    message="Which numbered order would you like to cancel?")
    return await preview(client, memory, rows[index]["order_id"])


async def confirm(client, pending):
    order = await client.call("track_order", order_id=pending["order_id"])
    if not order["can_cancel"]:
        return dict(status="blocked", order=order,
                    message=f"Cannot cancel an order with status {order['status']}.")
    # The commerce service checks ownership and eligibility under the order lock,
    # even if preparation starts between its read and this write.
    result = await client.confirm_cancellation(pending)
    return dict(status="cancelled", order=result, message="Simulated order cancelled.")
