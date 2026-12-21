import pytest
from fastapi.testclient import TestClient

from app.delivery import Pin, distance_km
from app.main import app

client = TestClient(app)
location = "/api/profile/location"
search = "/api/restaurants"
menu = f"{search}/R017/menu"
restaurant_pin = {"lat": 18.52179, "lng": 73.89671}


def account(city="Pune", **changes):
    data = {"city": city, "diet": "veg", "allergens": ["peanut", "soy"], "budget": 500}
    token = client.post("/api/eval/token", json=data | changes).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_distance_reference():
    assert distance_km(0, 0, Pin(lat=0, lng=1)) == pytest.approx(111.195, abs=0.001)


@pytest.mark.parametrize("city", ["Pune", "Mumbai", "Bengaluru", "Delhi", "Hyderabad", "Chennai"])
def test_city_fallback(city):
    auth = account(city)
    point = client.get(location, headers=auth).json()
    assert point["source"] == "city_estimate"
    body = client.get(search, headers=auth).json()
    assert body["location_source"] == "city_estimate"
    assert body["count"] > 0
    assert all(r["city"] == city and r["distance_km"] > 0 for r in body["restaurants"])


def test_text_address_does_not_claim_exact_coordinates():
    body = client.get(menu, headers=account(address="Kharadi, Pune")).json()
    assert body["location_source"] == "city_estimate"
    assert body["distance_km"] == 2.6 and body["travel_minutes"] == 8
    assert all(d["eta_minutes"] == 8 + d["prep_minutes"] for d in body["dishes"])


def test_deadline_includes_exact_minute():
    auth = account()
    params = {"max_price": 250, "min_spice": 3, "max_spice": 3, "min_rating": 4.5}
    body = client.get(menu, headers=auth, params=params | {"max_eta_minutes": 18}).json()
    assert [(d["id"], d["eta_minutes"]) for d in body["dishes"]] == [("D0412", 18)]
    assert client.get(menu, headers=auth, params=params | {"max_eta_minutes": 17}).json()["count"] == 0


def test_pin_update_reset_and_isolation():
    a, b = account(), account()
    assert client.put(location, headers=a, json=restaurant_pin).json()["source"] == "profile_pin"
    mine = client.get(menu, headers=a).json()
    assert mine["distance_km"] == mine["travel_minutes"] == 0
    assert mine["location_source"] == "profile_pin"
    assert all(d["eta_minutes"] == d["prep_minutes"] for d in mine["dishes"])
    assert client.get(menu, headers=b).json()["travel_minutes"] == 8
    nearby = dict(restaurant_pin, lat=18.53179)
    assert client.put(location, headers=a, json=nearby).status_code == 200
    assert client.get(menu, headers=a).json()["travel_minutes"] == 4
    assert client.delete(location, headers=a).json()["source"] == "city_estimate"
    assert client.get(menu, headers=a).json()["travel_minutes"] == 8


def test_search_uses_eligible_dishes_and_deadline():
    auth = account()
    rows = client.get(search, headers=auth).json()["restaurants"]
    estimates = {row["id"]: row["fastest_eta_minutes"] for row in rows}
    assert estimates["R059"] is None and estimates["R107"] is None
    assert estimates["R017"] == 18
    for limit in (17, 18, 30):
        rows = client.get(search, headers=auth, params={"max_eta_minutes": limit}).json()["restaurants"]
        expected = {r for r, eta in estimates.items() if eta is not None and eta <= limit}
        assert {row["id"] for row in rows} == expected


def test_search_eta_matches_menu_at_price_cap():
    auth = account()
    params = {"max_eta_minutes": 30, "max_price": 250, "veg_only": True}
    rows = client.get(search, headers=auth, params=params).json()["restaurants"]
    assert rows
    for row in rows:
        url = f"{search}/{row['id']}/menu"
        items = client.get(url, headers=auth, params={"max_price": 250, "max_eta_minutes": 30}).json()
        assert row["fastest_eta_minutes"] == min(d["eta_minutes"] for d in items["dishes"])


def test_closed_restaurant_has_no_eta():
    auth = account()
    url = f"{search}/R065/menu"
    dishes = client.get(url, headers=auth).json()["dishes"]
    assert dishes and all(d["eta_minutes"] is None for d in dishes)
    assert client.get(url, headers=auth, params={"max_eta_minutes": 90}).json()["count"] == 0
    result = client.get(search, headers=auth, params={"open_only": False, "max_eta_minutes": 90})
    assert all(r["is_open"] for r in result.json()["restaurants"])


def test_location_requires_authenticated_account():
    assert client.get(location).status_code == 401
    assert client.put(location, json=restaurant_pin).status_code == 401
    assert client.delete(location).status_code == 401


def test_invalid_inputs():
    auth = account()
    for pin in [{"lat": 91, "lng": 0}, {"lng": 12}, dict(restaurant_pin, user_id="other")]:
        assert client.put(location, headers=auth, json=pin).status_code == 422
    for url in [menu, search]:
        assert client.get(url, headers=auth, params={"max_eta_minutes": 0}).status_code == 422
