from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
cart = "/api/cart"
items = cart + "/items"


def account(**changes):
    profile = {"city": "Pune", "diet": "veg", "allergens": ["peanut", "soy"], "budget": 500}
    response = client.post("/api/eval/token", json=profile | changes)
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def add(auth, dish="D0412", quantity=1, **extra):
    return client.post(items, headers=auth, json={"dish_id": dish, "quantity": quantity, **extra})


def view(auth):
    response = client.get(cart, headers=auth)
    assert response.status_code == 200
    return response.json()


def test_cart_lifecycle():
    auth = account()
    empty = view(auth)
    assert empty["items"] == [] and empty["total"] == empty["version"] == 0
    one = add(auth).json()
    assert one["total"] == 228 and one["version"] == 1
    assert one["restaurant_id"] == "R017" and one["eta_minutes"] == 18
    two = add(auth).json()
    assert two["total"] == 456 and two["items"][0]["quantity"] == 2
    assert len(two["items"]) == 1 and two == view(auth)
    updated = client.patch(items + "/D0412", headers=auth, json={"quantity": 1}).json()
    assert updated["total"] == 228 and updated["version"] == 3
    same = client.patch(items + "/D0412", headers=auth, json={"quantity": 1}).json()
    assert same == updated
    removed = client.delete(items + "/D0412", headers=auth).json()
    assert removed["items"] == [] and removed["version"] == 4


@pytest.mark.parametrize("dish,changes,reason", [
    ("D0102", {}, "allergens"),
    ("D1451", {}, "allergens"),
    ("D0412", {"allergens": ["milk"]}, "allergens"),
    ("D0403", {}, "diet"),
    ("D0412", {"diet": "jain"}, "diet"),
    ("D0403", {"diet": "eggetarian"}, "diet"),
    ("D1153", {"diet": "nonveg", "allergens": ["eggs"]}, "allergens"),
    ("D1602", {}, "closed"),
])
def test_direct_add_cannot_bypass_menu(dish, changes, reason):
    auth = account(**changes)
    response = add(auth, dish)
    assert response.status_code == 409 and reason in response.json()["detail"]
    assert view(auth)["version"] == 0


def test_allowed_diets():
    assert add(account(diet="jain"), "D0404").status_code == 200
    assert add(account(diet="eggetarian"), "D1153").status_code == 200
    assert add(account(diet="nonveg"), "D0403").status_code == 200
    assert add(account(allergens=["unknown"])).status_code == 422


def test_rejected_writes_preserve_original():
    auth = account()
    first = add(auth).json()
    assert add(auth, "D0404").status_code == 409  # 228 + 286 > 500
    assert add(auth, "D0101").status_code == 409  # another restaurant
    assert client.patch(items + "/D0412", headers=auth, json={"quantity": 3}).status_code == 409
    for new_id in ("D0403", "D0102", "D1602", "D9999"):
        response = client.put(items + "/D0412/replace", headers=auth, json={"new_dish_id": new_id})
        assert response.status_code in (404, 409)
    assert view(auth) == first


def test_replacement_keeps_quantity_and_merges():
    auth = account(budget=1000)
    add(auth, quantity=2)
    add(auth, "D0404")
    result = client.put(items + "/D0412/replace", headers=auth, json={"new_dish_id": "D0404"})
    assert result.status_code == 200
    assert result.json()["total"] == 858 and result.json()["items"][0]["quantity"] == 3
    assert len(view(auth)["items"]) == 1


def test_cart_eta_uses_slowest_dish_and_current_pin():
    auth = account(budget=514)
    add(auth)
    both = add(auth, "D0404").json()
    assert both["total"] == 514 and both["prep_minutes"] == 20 and both["eta_minutes"] == 28
    pin = {"lat": 18.53179, "lng": 73.89671}
    client.put("/api/profile/location", headers=auth, json=pin)
    assert view(auth)["eta_minutes"] == 24


def test_stricter_budget_persists_until_empty():
    auth = account()
    assert add(auth, max_total=300).json()["budget"] == 300
    assert add(auth, max_total=1000).status_code == 409
    assert view(auth)["budget"] == 300
    assert client.delete(cart, headers=auth).json()["budget"] == 500
    assert add(auth, quantity=3, max_total=9999).status_code == 409
    assert add(auth, quantity=2).json()["total"] == 456


def test_high_value_threshold():
    auth = account(budget=2500)
    exact = add(auth, "D1152", 20).json()
    assert exact["total"] == 2000 and exact["requires_extra_confirmation"] is False
    higher = add(auth, "D1152").json()
    assert higher["total"] == 2100 and higher["requires_extra_confirmation"] is True


def test_isolation():
    a, b = account(), account()
    first = add(a).json()
    assert not view(b)["items"]
    assert client.delete(items + "/D0412", headers=b).status_code == 404
    assert client.patch(items + "/D0412", headers=b, json={"quantity": 2}).status_code == 404
    assert client.delete(cart, headers=b).status_code == 200
    assert view(a) == first


def test_auth_and_unknown_items():
    assert add({}).status_code == 401
    assert client.get(cart).status_code == 401
    auth = account()
    assert add(auth, "D0001").status_code == 404
    assert add(auth, "D9999").status_code == 404
    assert add(auth, "bad").status_code == 422


@pytest.mark.parametrize("override", [
    {"quantity": 0}, {"quantity": -1}, {"quantity": 1.5}, {"quantity": True},
    {"quantity": "2"}, {"price": 1}, {"user_id": "someone"}, {"max_total": 0},
])
def test_invalid_request(override):
    auth = account()
    assert add(auth, **override).status_code == 422
    assert not view(auth)["items"]


def test_concurrent_adds_cannot_overspend():
    auth = account()
    with ThreadPoolExecutor(max_workers=3) as pool:
        statuses = list(pool.map(lambda _: add(auth).status_code, range(3)))
    assert sorted(statuses) == [200, 200, 409]
    saved = view(auth)
    assert saved["total"] == 456 and saved["version"] == 2
