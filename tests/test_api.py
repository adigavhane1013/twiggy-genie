from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.auth import issue_token
from app.main import app

client = TestClient(app)
prefs = {"city": "Pune", "diet": "veg", "allergens": ["peanut"], "budget": 500}


def profile(token):
    return client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})


def test_health():
    assert client.get("/health").json() == {"restaurants": 120, "dishes": 3000, "cities": 6}


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_contract(diet):
    body = dict(prefs, diet=diet)
    first = client.post("/api/eval/token", json=body)
    second = client.post("/api/eval/token", json=body)
    assert first.status_code == second.status_code == 200
    assert set(first.json()) == {"token"}
    assert first.json() != second.json()
    assert profile(first.json()["token"]).json() == dict(body, address=None)


def test_bad_auth():
    assert client.get("/api/profile").status_code == 401
    assert profile("invalid").status_code == 401
    assert profile(issue_token(uuid4()).token).status_code == 401


def test_profile_isolation():
    a = client.post("/api/eval/token", json=prefs).json()["token"]
    b = client.post("/api/eval/token", json=dict(prefs, city="Delhi")).json()["token"]
    assert profile(a).json()["city"] == "Pune"
    assert profile(b).json()["city"] == "Delhi"


def test_invalid_fields():
    for field in [{"budget": -1}, {"diet": "invalid"}, {"user_id": "someone-else"}]:
        assert client.post("/api/eval/token", json=prefs | field).status_code == 422


def test_signup_login():
    details = {"email": f"{uuid4()}@example.com", "password": "local-test-2026"}
    body = dict(details, profile=dict(prefs, address="Example Road"))
    assert client.post("/api/auth/signup", json=body).status_code == 201
    assert client.post("/api/auth/signup", json=body).status_code == 409
    response = client.post("/api/auth/login", json=details)
    assert profile(response.json()["token"]).json() == body["profile"]
    wrong = dict(details, password="wrong-password")
    assert client.post("/api/auth/login", json=wrong).status_code == 401
    short = client.post("/api/auth/login", json=dict(details, password="abcde"))
    assert short.status_code == 422 and "abcde" not in short.text
