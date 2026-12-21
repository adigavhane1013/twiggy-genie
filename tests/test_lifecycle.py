from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import lifecycle
from app.db import engine
from app.main import app
from app.models import Order

client = TestClient(app)
orders = "/api/orders"


def account():
    profile = {"city": "Pune", "diet": "veg", "allergens": ["soy"], "budget": 500}
    token = client.post("/api/eval/token", json=profile).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def place(auth):
    assert client.post("/api/cart/items", headers=auth, json={"dish_id": "D0412"}).status_code == 200
    preview = client.post(orders + "/preview", headers=auth).json()
    body = {"confirmation_id": preview["confirmation_id"], "confirmed": True}
    placed = client.post(orders + "/place", headers=auth, json=body)
    assert placed.status_code == 201
    return placed.json()


def clock(monkeypatch, order, seconds):
    created = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))
    monkeypatch.setattr(lifecycle, "now_utc", lambda: created + timedelta(seconds=seconds))


def resource(order):
    return f"{orders}/{order['order_id']}"


def persisted_status(order):
    with Session(engine) as db:
        return db.get(Order, UUID(order["order_id"])).status


@pytest.mark.parametrize("seconds,stage,following,allowed", [
    (0, "PLACED", "ACCEPTED", True),
    (14.99, "PLACED", "ACCEPTED", True),
    (15, "ACCEPTED", "PREPARING", True),
    (29.99, "ACCEPTED", "PREPARING", True),
    (30, "PREPARING", "OUT_FOR_DELIVERY", False),
    (60, "OUT_FOR_DELIVERY", "DELIVERED", False),
    (90, "DELIVERED", None, False),
])
def test_tracking_boundaries(monkeypatch, seconds, stage, following, allowed):
    auth = account()
    order = place(auth)
    clock(monkeypatch, order, seconds)
    tracking = client.get(resource(order) + "/track", headers=auth).json()
    assert tracking["status"] == stage and tracking["can_cancel"] is allowed
    assert tracking["next_status"] == following
    assert (tracking["next_update_at"] is None) == (following is None)
    assert "delivery" not in tracking
    assert persisted_status(order) == stage
    receipt = client.get(resource(order), headers=auth).json()
    assert receipt == order | {"status": stage}


@pytest.mark.parametrize("seconds", [0, 15, 29.99])
def test_cancel_before_prep_is_terminal_and_repeatable(monkeypatch, seconds):
    auth = account()
    order = place(auth)
    clock(monkeypatch, order, seconds)
    url = resource(order)
    first = client.post(url + "/cancel", headers=auth).json()
    assert first["status"] == "CANCELLED" and not first["can_cancel"]
    assert first["next_update_at"] is None and first["next_status"] is None
    clock(monkeypatch, order, 100)
    lifecycle.advance_due_orders()
    assert client.post(url + "/cancel", headers=auth).json() == first
    assert client.get(url + "/track", headers=auth).json() == first
    assert persisted_status(order) == "CANCELLED"


@pytest.mark.parametrize("seconds,stage", [(30, "PREPARING"), (60, "OUT_FOR_DELIVERY"), (99, "DELIVERED")])
def test_late_cancel_rechecks_even_when_worker_has_not_run(monkeypatch, seconds, stage):
    auth = account()
    order = place(auth)
    clock(monkeypatch, order, seconds)
    response = client.post(resource(order) + "/cancel", headers=auth)
    assert response.status_code == 409 and stage in response.json()["detail"]
    assert persisted_status(order) == stage


def test_listing_pagination_and_owner_isolation():
    a, b = account(), account()
    first, last = place(a), place(a)
    foreign = place(b)
    p1 = client.get(orders, headers=a, params={"limit": 1}).json()
    p2 = client.get(orders, headers=a, params={"limit": 1, "offset": 1}).json()
    assert p1["has_more"] and not p2["has_more"]
    assert p1["orders"][0]["order_id"] == last["order_id"]
    assert p2["orders"][0]["order_id"] == first["order_id"]
    assert "delivery" not in p1["orders"][0]
    assert client.get(resource(foreign) + "/track", headers=a).status_code == 404
    assert client.post(resource(foreign) + "/cancel", headers=a).status_code == 404
    assert persisted_status(foreign) == "PLACED"


def test_authentication_and_invalid_inputs():
    auth = account()
    missing = f"{orders}/{uuid4()}"
    assert client.get(orders).status_code == 401
    assert client.get(missing + "/track").status_code == 401
    assert client.post(missing + "/cancel").status_code == 401
    assert client.get(missing + "/track", headers=auth).status_code == 404
    assert client.post(missing + "/cancel", headers=auth).status_code == 404
    assert client.get(orders + "/bad-id/track", headers=auth).status_code == 422
    assert client.get(orders, headers=auth, params={"limit": 101}).status_code == 422
    assert client.get(orders, headers=auth, params={"offset": -1}).status_code == 422
    assert client.get(orders, headers=auth).json() == {"orders": [], "has_more": False}


def test_startup_catches_up_during_downtime():
    auth = account()
    order = place(auth)
    with Session(engine) as db, db.begin():
        row = db.get(Order, UUID(order["order_id"]))
        row.created_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert persisted_status(order) == "PLACED"
    with TestClient(app):
        assert persisted_status(order) == "DELIVERED"


def test_simulator_persists_without_reads_and_never_regresses(monkeypatch):
    order = place(account())
    for seconds, expected in [(16, "ACCEPTED"), (65, "OUT_FOR_DELIVERY"),
                              (5, "OUT_FOR_DELIVERY"), (100, "DELIVERED"), (0, "DELIVERED")]:
        clock(monkeypatch, order, seconds)
        lifecycle.advance_due_orders()
        assert persisted_status(order) == expected


def test_cancellation_and_simulator_cannot_overwrite_each_other(monkeypatch):
    auth = account()
    order = place(auth)
    clock(monkeypatch, order, 20)
    url = resource(order) + "/cancel"
    with ThreadPoolExecutor(max_workers=3) as pool:
        worker = pool.submit(lifecycle.advance_due_orders)
        calls = [pool.submit(client.post, url, headers=auth) for _ in range(2)]
        worker.result()
        assert all(call.result().json()["status"] == "CANCELLED" for call in calls)
    assert persisted_status(order) == "CANCELLED"
