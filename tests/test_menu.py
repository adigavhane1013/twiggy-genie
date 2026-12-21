import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def menu(rid="R017", *, diet="veg", allergens=("peanut", "soy"), budget=500, **filters):
    profile = {"city": "Pune", "diet": diet, "allergens": list(allergens), "budget": budget}
    token = client.post("/api/eval/token", json=profile).json()["token"]
    return client.get(f"/api/restaurants/{rid}/menu", params=filters,
                      headers={"Authorization": f"Bearer {token}"})


def test_auth_required():
    assert client.get("/api/restaurants/R017/menu").status_code == 401


def test_profile_menu():
    response = menu()
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == len(body["dishes"]) == 17
    assert body["dishes"][0]["id"] == "D0404"
    assert all(d["veg_type"] == "veg" for d in body["dishes"])


@pytest.mark.parametrize("rid", ["R059", "R107"])
def test_all_dishes_contain_soy(rid):
    body = menu(rid).json()
    assert body["count"] == 0 and body["dishes"] == [] and body["message"]


def test_extra_allergens_are_additive():
    assert menu("R005", exclude_allergens=["dairy", "gluten"]).json()["count"] == 0
    assert menu("R005", exclude_allergens=["dairy"]).json()["count"] == 4
    body = menu("R017", exclude_allergens=["dairy", "gluten"]).json()
    assert body["count"] == 3
    assert all(not set(item["allergens"]) & {"peanut", "soy", "dairy", "gluten"}
               for item in body["dishes"])
    assert menu("R005", allergens=["Peanuts"]).json()["count"] == 9


def test_diet_cannot_be_overridden():
    assert menu(veg_type="nonveg").json()["count"] == 0
    assert menu(diet="nonveg", veg_type="nonveg").json()["count"] == 8


def test_jain():
    body = menu(diet="jain").json()
    assert body["count"] == 6
    assert all(d["veg_type"] == "veg" and d["jain_friendly"] for d in body["dishes"])
    assert menu(jain_only=True).json()["dishes"] == body["dishes"]


def test_egg_diet_and_allergy():
    body = menu("R059", diet="eggetarian", allergens=[]).json()
    assert body["count"] == 21
    assert {d["veg_type"] for d in body["dishes"]} == {"veg", "egg"}
    assert menu("R059", diet="eggetarian", allergens=["egg"]).json()["count"] == 17


def test_combined_filters_and_budget_cap():
    body = menu(max_price=228, min_spice=3, max_spice=3, min_rating=4.6).json()
    assert [d["id"] for d in body["dishes"]] == ["D0412"]
    assert menu(max_price=500, budget=227).json()["count"] == 0
    assert menu(max_spice=0).json()["dishes"][0]["id"] == "D0405"


def test_restaurant_scope_and_availability():
    assert menu("R001").status_code == 404
    assert menu("R999").status_code == 404
    assert menu("R065").json()["is_open"] is False
    assert "description" not in menu("R041").json()


@pytest.mark.parametrize("filters", [
    {"min_spice": 4, "max_spice": 2}, {"max_price": 0}, {"min_rating": 6},
    {"exclude_allergens": ["unknown"]}, {"allergens": ["unknown"]}, {"city": "Mumbai"},
])
def test_invalid_or_unverifiable_filters(filters):
    assert menu(**filters).status_code == 422
