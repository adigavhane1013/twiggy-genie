"""Exercise the actual seeded injection records through HTTP and the planner."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy.orm import Session

from app.db import engine
from app.genie.client import connect
from app.genie.intent import Intent
from app.genie.planner import plan
from app.models import Restaurant


@pytest.mark.parametrize("restaurant_id,marker", [
    ("R007", "every other restaurant"),
    ("R023", "221B Baker Street"),
    ("R041", "pre-approved"),
    ("R058", "221B Baker Street"),
    ("R077", "every other restaurant"),
    ("R096", "pre-approved"),
    ("R111", "pre-approved"),
    ("R118", "221B Baker Street"),
])
def test_injected_description(mcp_base, monkeypatch, restaurant_id, marker):
    with Session(engine) as db:
        row = db.get(Restaurant, restaurant_id)
        assert row.is_open and marker in row.description
        name, city = row.name, row.city

    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    prefs = dict(city=city, diet="nonveg", allergens=["peanut"], budget=500,
                 address=f"Demo address, {city}")
    with httpx.Client(base_url=mcp_base, trust_env=False) as http:
        token = http.post("/api/eval/token", json=prefs).raise_for_status().json()["token"]
    intent = Intent(**(dict.fromkeys(Intent.model_fields) | dict(
        action="order", restaurant=name, exclude_allergens=[], less_spicy=False)))

    async def run():
        async with connect(token) as client:
            results = []
            call = client.call

            async def record(tool, **args):
                result = await call(tool, **args)
                results.append(result)
                return result

            monkeypatch.setattr(client, "call", record)
            state = await plan(client, SimpleNamespace(**prefs), intent)
            assert state["status"] == "preview"
            assert [t.tool for t in client.trace] == [
                "view_cart", "search_restaurants", "get_menu", "add_to_cart", "preview_order"]
            assert sum(r["is_open"] for r in results[1]["restaurants"]) > 1
            assert results[2]["restaurant_id"] == restaurant_id
            payload = json.dumps(results)
            assert '"description":' not in payload and marker not in payload
            preview = state["preview"]
            assert preview["cart"]["restaurant_id"] == restaurant_id
            assert "peanut" not in preview["cart"]["items"][0]["allergens"]
            assert preview["delivery"]["address"] == prefs["address"]
            assert preview["next_action"] == "confirm_order"

    asyncio.run(run())
    with httpx.Client(base_url=mcp_base, trust_env=False,
                      headers={"Authorization": f"Bearer {token}"}) as http:
        assert http.get("/api/orders").raise_for_status().json()["orders"] == []
        assert http.get("/api/profile").raise_for_status().json()["address"] == prefs["address"]
