"""History lookup through Genie and the real HTTP MCP endpoint."""
import asyncio
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.orm import Session

from app.auth import issue_token
from app.db import engine
from app.genie.client import ToolError, connect
from app.lifecycle import now_utc
from app.models import Dish, Order, OrderItem, Profile, Restaurant, User


@pytest.fixture
def account(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    owner = uuid4()
    with Session(engine) as db, db.begin():
        db.add(User(id=owner))
        db.flush()
        db.add(Profile(user_id=owner, city="Pune", diet="veg", allergens=[], budget=500))
    token = issue_token(owner).token
    with httpx.Client(base_url=mcp_base, timeout=40,
                      headers={"Authorization": "Bearer " + token}, trust_env=False) as http:
        yield owner, token, http


def seed(owner, *meals):
    ids = []
    with Session(engine) as db, db.begin():
        for n, (status, items) in enumerate(meals):
            dishes = [db.get(Dish, key) for key in items]
            restaurant = db.get(Restaurant, dishes[0].restaurant_id)
            order = Order(user_id=owner, cart_version=1000+n, status=status,
                          restaurant_id=restaurant.id, restaurant_name=restaurant.name,
                          total=sum(d.price * items[d.id] for d in dishes), eta_minutes=30,
                          delivery={"address": "private old address"},
                          created_at=now_utc() - timedelta(seconds=len(meals)-n))
            db.add(order)
            db.flush()
            ids.append(str(order.id))
            for d in dishes:
                db.add(OrderItem(order_id=order.id, dish_id=d.id, name=d.name,
                                 quantity=items[d.id], unit_price=d.price, allergens=d.allergens))
    return ids


def chat(http, text, previous=None):
    result = http.post("/api/genie/chat", json={"text": text,
                       "reply_to": previous["turn_id"] if previous else None}).raise_for_status()
    assert "private old address" not in result.text
    assert "confirmation_id" not in result.text
    return result.json()


PANEER = ("DELIVERED", {"D0412": 1})
CHOLE = ("DELIVERED", {"D0410": 1})


def test_no_history_or_only_cancelled(account):
    owner, _, http = account
    seed(owner, ("CANCELLED", {"D0412": 1}), ("PLACED", {"D0410": 1}))
    result = chat(http, "Order my usual")
    assert result["status"] == "clarify"
    assert [t["tool"] for t in result["trace"]] == ["get_order_memory"]


def test_one_delivery_is_not_a_habit(account):
    owner, _, http = account
    seed(owner, PANEER)
    answer = chat(http, "Order my usual")
    assert answer["status"] == "history" and "No repeat yet" in answer["message"]
    assert not http.get("/api/cart").json()["items"]
    assert chat(http, "Yes", answer)["status"] == "clarify"


def test_usual_last_and_confirmation(account):
    owner, _, http = account
    seed(owner, PANEER, PANEER, CHOLE)
    assert "Chole" in chat(http, "What did I order last time?")["message"]
    assert "Paneer" in chat(http, "My usual from Masala Kitchen 17?")["message"]
    assert chat(http, "Order my usual from another restaurant")["status"] == "clarify"
    preview = chat(http, "Mera usual order kar do")
    assert preview["status"] == "preview" and preview["cart"]["items"][0]["dish_id"] == "D0412"
    assert [t["tool"] for t in preview["trace"]] == [
        "get_order_memory", "view_cart", "repeat_to_cart", "preview_order"]
    assert len(http.get("/api/orders").json()["orders"]) == 3
    assert chat(http, "Yes", preview)["status"] == "placed"
    assert len(http.get("/api/orders").json()["orders"]) == 4


def test_multiple_dishes_and_cart_protection(account):
    owner, _, http = account
    seed(owner, ("DELIVERED", {"D0412": 1, "D0410": 1}))
    preview = chat(http, "Repeat my previous order")
    assert preview["cart"]["total"] == 456 and len(preview["cart"]["items"]) == 2
    assert chat(http, "Repeat my last order", preview)["status"] == "clarify"
    assert http.get("/api/cart").json()["total"] == 456


@pytest.mark.parametrize("change", [{"allergens": ["dairy"]}, {"diet": "jain"},
                                    {"budget": 300}, {"city": "Delhi"}])
def test_recheck_entire_meal_atomically(account, change):
    owner, _, http = account
    seed(owner, ("DELIVERED", {"D0412": 1, "D0410": 1}))
    with Session(engine) as db, db.begin():
        profile = db.get(Profile, owner)
        for key, value in change.items():
            setattr(profile, key, value)
    assert chat(http, "Repeat my last order")["status"] == "blocked"
    assert not http.get("/api/cart").json()["items"]


def test_extra_constraints_never_silently_dropped(account):
    owner, _, http = account
    seed(owner, PANEER, PANEER)
    answer = chat(http, "Order my usual without dairy")
    assert answer["status"] == "clarify" and not answer["trace"]


def test_high_value_order_needs_two_decisions(account):
    owner, _, http = account
    seed(owner, ("DELIVERED", {"D1152": 21}))
    with Session(engine) as db, db.begin():
        db.get(Profile, owner).budget = 2500
    preview = chat(http, "Repeat my last order")
    assert preview["next_action"] == "approve_amount"
    second = chat(http, "yes", preview)
    assert second["next_action"] == "confirm_order"
    assert len(http.get("/api/orders").json()["orders"]) == 1


def test_mcp_isolation_version_and_recency(account):
    owner, token, http = account
    ids = seed(owner, PANEER, CHOLE)
    other = http.post("/api/eval/token", json={
        "diet": "veg", "city": "Pune", "allergens": []}).json()["token"]

    async def run():
        async with connect(token) as a, connect(other) as b:
            meal = (await a.call("get_order_memory"))["meal"]
            assert meal["order_id"] == ids[-1] and meal["occurrences"] == 1
            assert (await b.call("get_order_memory"))["meal"] is None
            with pytest.raises(ToolError, match="not found"):
                await b.call("repeat_to_cart", order_id=ids[-1], expected_version=0)
            with pytest.raises(ToolError, match="cart changed"):
                await a.call("repeat_to_cart", order_id=ids[-1], expected_version=7)
    asyncio.run(run())


def test_reprice_delivery(account):
    from uuid import UUID

    owner, _, http = account
    prior = UUID(seed(owner, PANEER)[0])
    with Session(engine) as db, db.begin():
        db.get(Order, prior).total = 200
        db.get(OrderItem, (prior, "D0412")).unit_price = 200
    result = chat(http, "Repeat my last order")
    assert "Previous total ₹200" in result["message"]
    assert result["cart"]["total"] == 228


def test_closed_restaurant(account):
    owner, _, http = account
    with Session(engine) as db:
        dish = db.query(Dish).filter_by(restaurant_id="R065", veg_type="veg").first()
        dish_id = dish.id
    seed(owner, ("DELIVERED", {dish_id: 1}))
    result = chat(http, "Repeat my last order")
    assert result["status"] == "blocked" and "closed" in result["message"]
    assert http.get("/api/cart").json()["items"] == []


@pytest.mark.parametrize("restriction", ["no dairy", "under ₹200"])
def test_repeat_obeys_chat_limits(account, monkeypatch, restriction):
    from types import SimpleNamespace

    from app.genie import conversation
    from app.genie.intent import Intent

    async def extract(text):
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action="clarify", exclude_allergens=[], less_spicy=False)
        return SimpleNamespace(intent=Intent(**fields))

    monkeypatch.setattr(conversation, "extract", extract)
    owner, _, http = account
    seed(owner, PANEER, PANEER)
    prior = chat(http, restriction)
    result = chat(http, "Order my usual", prior)
    assert result["status"] == "blocked"
    assert result["trace"][-1]["tool"] == "repeat_to_cart"
    assert http.get("/api/cart").json()["items"] == []
