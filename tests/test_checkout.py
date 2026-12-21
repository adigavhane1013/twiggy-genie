from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cart import CartService
from app.db import engine
from app.main import app
from app.models import Dish, Order, OrderConfirmation, Restaurant

client = TestClient(app)
orders = "/api/orders"
items = "/api/cart/items"


def account(budget=500):
    profile = {"city": "Pune", "diet": "veg", "allergens": ["peanut", "soy"], "budget": budget}
    token = client.post("/api/eval/token", json=profile).json()["token"]
    return {"Authorization": "Bearer " + token}


def cart(auth):
    return client.get("/api/cart", headers=auth).json()


def preview(auth):
    response = client.post(orders + "/preview", headers=auth)
    assert response.status_code == 200, response.text
    return response.json()


def ready(dish_id="D0412", quantity=2, budget=500):
    auth = account(budget)
    response = client.post(items, headers=auth, json={"dish_id": dish_id, "quantity": quantity})
    assert response.status_code == 200, response.text
    return auth, preview(auth)


def place(auth, review, **extra):
    body = {"confirmation_id": review["confirmation_id"], "confirmed": True}
    return client.post(orders + "/place", headers=auth, json=body | extra)


def approve(auth, review, amount):
    body = {"confirmation_id": review["confirmation_id"], "approved_total": amount}
    return client.post(orders + "/approve-amount", headers=auth, json=body)


def expire(review):
    with Session(engine) as db, db.begin():
        pending = db.scalar(select(OrderConfirmation).where(
            OrderConfirmation.confirmation_id == UUID(review["confirmation_id"])
        ))
        pending.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)


def test_preview_and_receipt():
    auth, review = ready()
    assert review["cart"] == cart(auth)
    assert review["cart"]["total"] == 456
    assert review["next_action"] == "confirm_order"
    expires = datetime.fromisoformat(review["expires_at"].replace("Z", "+00:00"))
    assert 270 < (expires - datetime.now(timezone.utc)).total_seconds() <= 300
    response = place(auth, review)
    assert response.status_code == 201, response.text
    order = response.json()
    assert order["status"] == "PLACED" and order["total"] == 456
    assert order["items"] == review["cart"]["items"]
    assert order["delivery"] == review["delivery"]
    assert cart(auth)["items"] == [] and cart(auth)["version"] == 2
    url = orders + "/" + order["order_id"]
    assert client.get(url, headers=auth).json() == order
    assert client.get(url, headers=account()).status_code == 404
    assert place(auth, review).status_code == 409


def test_empty_and_unauthenticated():
    assert client.post(orders + "/preview", headers=account()).status_code == 409
    assert client.post(orders + "/preview").status_code == 401
    auth, review = ready()
    assert place({}, review).status_code == 401
    assert place(account(), review).status_code == 409
    assert place(auth, review, confirmation_id=str(uuid4())).status_code == 409
    assert client.post(orders + "/place", headers=auth, json={"confirmed": True}).status_code == 422
    assert client.post(orders + "/place", headers=auth,
                       json={"confirmation_id": review["confirmation_id"]}).status_code == 422
    assert cart(auth) == review["cart"]


@pytest.mark.parametrize("changes,code", [
    ({"confirmed": False}, 409), ({"confirmed": "yes"}, 422),
    ({"confirmed": 1}, 422), ({"total": 1}, 422), ({"user_id": str(uuid4())}, 422),
    ({"confirmation_id": "invalid"}, 422),
])
def test_unconfirmed_or_forged_input(changes, code):
    auth, review = ready()
    assert place(auth, review, **changes).status_code == code
    assert cart(auth) == review["cart"]


def test_new_preview_replaces_previous():
    auth, first = ready()
    second = preview(auth)
    assert first["confirmation_id"] != second["confirmation_id"]
    assert place(auth, first).status_code == 409
    assert place(auth, second).status_code == 201


def test_expired_id_leaves_cart_intact():
    auth, review = ready()
    expire(review)
    assert place(auth, review).status_code == 410
    assert cart(auth) == review["cart"]
    assert place(auth, preview(auth)).status_code == 201


def test_cart_edits_invalidate_even_after_restoring_quantity():
    auth, review = ready()
    for quantity in [1, 2]:
        response = client.patch(items + "/D0412", headers=auth, json={"quantity": quantity})
        assert response.status_code == 200
        assert place(auth, review).status_code == 409
    assert cart(auth)["total"] == 456
    assert place(auth, preview(auth)).status_code == 201


def test_destination_change_invalidates_even_when_eta_unchanged():
    auth, review = ready()
    pin = {"lat": 18.51159, "lng": 73.874473}
    assert client.put("/api/profile/location", headers=auth, json=pin).status_code == 200
    assert cart(auth)["eta_minutes"] == review["cart"]["eta_minutes"]
    assert place(auth, review).status_code == 409
    second = preview(auth)
    assert client.delete("/api/profile/location", headers=auth).status_code == 200
    assert place(auth, second).status_code == 409


@pytest.mark.parametrize("model,key,field,value", [
    (Dish, "D0412", "price", 229),
    (Dish, "D0412", "allergens", ["soy"]),
    (Dish, "D0412", "veg_type", "nonveg"),
    (Restaurant, "R017", "is_open", False),
])
def test_revalidate_catalogue_before_placing(model, key, field, value):
    auth, review = ready()
    with Session(engine) as db, db.begin():
        row = db.get(model, key)
        original = getattr(row, field)
        setattr(row, field, value)
    try:
        assert place(auth, review).status_code == 409
    finally:
        with Session(engine) as db, db.begin():
            setattr(db.get(model, key), field, original)
    assert cart(auth) == review["cart"]


def test_exact_threshold_needs_only_final_confirmation():
    auth, review = ready("D1152", 20, 2500)
    assert review["cart"]["total"] == 2000 and review["next_action"] == "confirm_order"
    assert approve(auth, review, 2000).status_code == 409
    assert place(auth, review).status_code == 201


def test_high_value_requires_two_separate_decisions():
    auth, review = ready("D1152", 21, 2500)
    assert review["cart"]["total"] == 2100 and review["next_action"] == "approve_amount"
    assert place(auth, review).status_code == 409
    assert place(auth, review, amount_approved=True).status_code == 422
    assert approve(auth, review, 2000).status_code == 409
    assert approve(account(2500), review, 2100).status_code == 409
    second = approve(auth, review, 2100).json()
    assert second["next_action"] == "confirm_order"
    assert second["expires_at"] == review["expires_at"]
    assert second["confirmation_id"] != review["confirmation_id"]
    assert cart(auth) == review["cart"]
    assert place(auth, review).status_code == 409
    assert approve(auth, second, 2100).status_code == 409
    assert place(auth, second).status_code == 201


def test_high_value_approval_expires():
    auth, review = ready("D1152", 21, 2500)
    expire(review)
    assert approve(auth, review, 2100).status_code == 410


def test_concurrent_confirmation_places_only_one_order():
    auth, review = ready()
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: place(auth, review), range(2)))
    assert sorted(r.status_code for r in responses) == [201, 409]
    order_id = UUID(next(r.json()["order_id"] for r in responses if r.status_code == 201))
    with Session(engine) as db:
        owner = db.get(Order, order_id).user_id
        assert db.scalar(select(func.count()).select_from(Order).where(Order.user_id == owner)) == 1


def test_rollback_does_not_lose_cart_or_confirmation(monkeypatch):
    auth, review = ready()
    original = CartService.stage_checkout_clear

    def fail_after_flush(service):
        original(service)
        service.db.flush()
        raise RuntimeError("Simulated interruption before commit")

    with monkeypatch.context() as patch:
        patch.setattr(CartService, "stage_checkout_clear", fail_after_flush)
        with pytest.raises(RuntimeError, match="Simulated interruption"):
            place(auth, review)
    assert cart(auth) == review["cart"]
    assert place(auth, review).status_code == 201
