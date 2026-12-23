"""Cancellation through the actual chat, MCP and order database."""
import asyncio
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app import lifecycle
from app.db import engine
from app.genie.client import ToolError, connect
from app.models import Order
from test_order_memory import account, chat, seed


def put(owner, *statuses):
    return seed(owner, *((status, {"D0412": 1}) for status in statuses))


def track(http, oid):
    return http.get(f"/api/orders/{oid}/track").raise_for_status().json()["status"]


def test_cancel_current(account):
    owner, _, http = account
    oid, = put(owner, "PLACED")
    preview = chat(http, "Cancel my order")
    assert preview["status"] == "cancel_preview"
    assert preview["order"]["order_id"] == oid
    assert "cancel_order" not in {t["tool"] for t in preview["trace"]}
    assert track(http, oid) == "PLACED"
    done = chat(http, "Yes, cancel it", preview)
    assert done["status"] == "cancelled"
    assert done["order"]["status"] == track(http, oid) == "CANCELLED"
    assert [t["tool"] for t in done["trace"]] == ["track_order", "cancel_order"]
    assert chat(http, "Yes, cancel it", done)["status"] == "clarify"
    assert http.post("/api/genie/chat", json={"text": "yes",
                     "reply_to": preview["turn_id"]}).status_code == 409


def test_cancel_choose(account):
    owner, _, http = account
    old, new = put(owner, "PLACED", "PLACED")
    ask = chat(http, "Cancel my order")
    assert ask["status"] == "clarify"
    assert [o["order_id"] for o in ask["order_choices"]] == [new, old]
    preview = chat(http, "second", ask)
    assert preview["order"]["order_id"] == old
    assert track(http, old) == track(http, new) == "PLACED"
    assert chat(http, "yes", preview)["status"] == "cancelled"
    assert track(http, old) == "CANCELLED" and track(http, new) == "PLACED"


def test_cancel_latest_decline(account):
    owner, _, http = account
    old, new = put(owner, "PLACED", "ACCEPTED")
    preview = chat(http, "Cancel my latest order")
    assert preview["order"]["order_id"] == new
    rejected = chat(http, "No", preview)
    assert rejected["status"] == "declined" and "cancel" in rejected["message"]
    assert chat(http, "yes", rejected)["status"] == "clarify"
    assert track(http, old) == "PLACED" and track(http, new) == "ACCEPTED"


@pytest.mark.parametrize("status", ["PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"])
def test_cancel_ineligible(account, status):
    owner, _, http = account
    oid, = put(owner, status)
    result = chat(http, "Cancel my latest order")
    assert result["status"] == "blocked" and status in result["message"]
    assert "cancel_order" not in {t["tool"] for t in result["trace"]}
    assert track(http, oid) == status


def test_cancel_expired(account):
    owner, _, http = account
    oid, = put(owner, "PLACED")
    preview = chat(http, "Cancel my order")
    with Session(engine) as db, db.begin():
        db.get(Order, UUID(oid)).created_at = lifecycle.now_utc() - timedelta(seconds=31)
    result = chat(http, "yes", preview)
    assert result["status"] == "blocked"
    assert "PREPARING" in result["message"]
    assert "cancel_order" not in {t["tool"] for t in result["trace"]}


def test_cancel_no_orders_or_forged_id(account):
    owner, token, http = account
    assert chat(http, "Cancel my order")["status"] == "clarify"
    from uuid import uuid4
    assert chat(http, f"Cancel order {uuid4()}")["status"] == "blocked"

    async def run():
        async with connect(token) as client:
            assert (await client.call("list_orders"))["orders"] == []
            with pytest.raises(ToolError, match="unavailable"):
                await client.call("cancel_order", order_id=str(uuid4()))
    asyncio.run(run())


def test_cancel_isolation_and_no_reply_to(account):
    owner, token, http = account
    oid, = put(owner, "ACCEPTED")
    preview = chat(http, "Cancel my order")
    other = http.post("/api/eval/token", json=dict(city="Pune", diet="veg",
                       allergens=[], budget=500)).raise_for_status().json()["token"]
    headers = {"Authorization": "Bearer " + other}
    rejected = http.post("/api/genie/chat", headers=headers,
                         json={"text": f"Cancel order {oid}"}).raise_for_status().json()
    assert rejected["status"] == "blocked"
    assert rejected["message"] == "Order not found"
    assert http.post("/api/genie/chat", headers=headers,
                     json={"text": "yes", "reply_to": preview["turn_id"]}).status_code == 409
    async def run():
        async with connect(other) as client:
            assert (await client.call("list_orders", active_only=True))["orders"] == []
    asyncio.run(run())
    assert chat(http, "Yes, cancel it")["status"] == "clarify"
    assert track(http, oid) == "ACCEPTED"


def test_cancel_confirmation_isolation(account):
    owner, _, http = account
    oid, = put(owner, "PLACED")
    http.post("/api/cart/items", json={"dish_id": "D0412"}).raise_for_status()
    checkout = chat(http, "preview")
    assert chat(http, "Yes, cancel it", checkout)["status"] == "clarify"
    assert http.get("/api/cart").json()["total"] == 228
    preview = chat(http, "Cancel my order")
    assert chat(http, "Yes, place it", preview)["status"] == "clarify"
    assert len(http.get("/api/orders").json()["orders"]) == 1
    assert track(http, oid) == "PLACED"


def test_cancel_stream_and_cart_unchanged(account, monkeypatch):
    from test_conversation import streamed
    owner, _, http = account
    oid, = put(owner, "ACCEPTED")
    http.post("/api/cart/items", json={"dish_id": "D0412"}).raise_for_status()
    cart = http.get("/api/cart").json()
    _, preview = streamed(http, "Cancel my order")
    rows, done = streamed(http, "yes", preview)
    assert done["status"] == "cancelled"
    assert not any(name == "cart_cleared" for name, _ in rows)
    assert http.get("/api/cart").json() == cart
    from app.genie.live import events
    tracking = list(events(http, "GET", f"/api/genie/orders/{oid}/stream"))
    assert tracking[0][1]["status"] == "CANCELLED"
    assert tracking[-1][0] == "done"


def test_active_history_filters_old_orders(account):
    owner, token, http = account
    old, new = put(owner, "PLACED", "ACCEPTED")
    with Session(engine) as db, db.begin():
        db.get(Order, UUID(old)).created_at = lifecycle.now_utc() - timedelta(seconds=100)
    preview = chat(http, "Cancel my order")
    assert preview["order"]["order_id"] == new
    assert track(http, old) == "DELIVERED"


def test_cancel_model_classification(account, monkeypatch):
    from types import SimpleNamespace
    from app.genie import conversation
    from app.genie.intent import Intent
    async def extract(text):
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action="cancel", exclude_allergens=[], less_spicy=False)
        return SimpleNamespace(intent=Intent(**fields))
    monkeypatch.setattr(conversation, "extract", extract)
    owner, _, http = account
    old, new = put(owner, "PLACED", "PLACED")
    result = chat(http, "Please call off my most recent delivery")
    assert result["status"] == "cancel_preview" and result["order"]["order_id"] == new
    assert track(http, new) == "PLACED"
