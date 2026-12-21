import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
url = "/api/restaurants"


def headers(city="Pune"):
    user = {"city": city, "diet": "nonveg", "allergens": [], "budget": 500}
    token = client.post("/api/eval/token", json=user).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_requires_auth():
    assert client.get(url).status_code == 401


def test_default_search():
    result = client.get(url, headers=headers()).json()
    rows = result["restaurants"]
    assert result["count"] == len(rows) == 19
    assert all(r["city"] == "Pune" and r["is_open"] for r in rows)
    assert all("description" not in r for r in rows)
    assert rows == sorted(rows, key=lambda r: (-r["rating"], r["id"]))


def test_include_closed():
    result = client.get(url, headers=headers(), params={"open_only": False}).json()
    assert result["count"] == 20
    assert [r["id"] for r in result["restaurants"] if not r["is_open"]] == ["R065"]


def test_filter_combination():
    params = {"cuisine": " chinese ", "min_rating": 4, "max_price": 228}
    result = client.get(url, headers=headers(), params=params).json()
    assert [r["id"] for r in result["restaurants"]] == ["R059", "R107"]


def test_veg_and_price_must_match_one_dish():
    auth = headers("Hyderabad")
    for veg_only, expected in [(False, True), (True, False)]:
        params = {"max_price": 395, "veg_only": veg_only}
        rows = client.get(url, headers=auth, params=params).json()["restaurants"]
        assert all(r["city"] == "Hyderabad" for r in rows)
        assert any(r["id"] == "R016" for r in rows) == expected


def test_no_matches():
    result = client.get(url, headers=headers(), params={"max_price": 1})
    assert result.json() == {"location_source": "city_estimate", "count": 0, "restaurants": []}


@pytest.mark.parametrize("params", [{"city": "Delhi"}, {"max_price": 0}, {"min_rating": 6}])
def test_invalid_filters(params):
    assert client.get(url, headers=headers(), params=params).status_code == 422
