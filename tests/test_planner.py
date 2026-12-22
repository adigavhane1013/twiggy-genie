import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.genie.check_intent import sample
from app.genie.client import ToolError, connect
from app.genie.intent import Intent
from app.genie.planner import plan


def parsed(**values):
    defaults = dict.fromkeys(Intent.model_fields)
    defaults.update(action="order", less_spicy=False, exclude_allergens=[])
    return Intent(**(defaults | values))


@pytest.fixture
def account(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")

    def create(number):
        data = sample(number)["profile"]
        with httpx.Client(trust_env=False) as http:
            result = http.post(mcp_base + "/api/eval/token", json=data)
        return result.raise_for_status().json()["token"], SimpleNamespace(**({"budget": 500} | data))
    return create


def test_preview_then_stale_write(account):
    token, profile = account(1)

    async def run():
        async with connect(token) as client:
            intent = parsed(diet="veg", max_total=300, max_eta_minutes=30,
                            min_spice=3, exclude_allergens=["peanut"])
            state = await plan(client, profile, intent)
            assert state["status"] == "preview"
            cart = state["preview"]["cart"]
            assert cart["total"] <= 300 and cart["eta_minutes"] <= 30
            assert "peanut" not in cart["items"][0]["allergens"]
            assert state["options"][0]["spice_level"] >= 3
            assert [t.tool for t in client.trace][-2:] == ["add_to_cart", "preview_order"]
            with pytest.raises(ToolError, match="Cart changed"):
                await client.call("add_to_cart", dish_id=cart["items"][0]["dish_id"], expected_version=0)
            assert (await client.call("view_cart")) == cart
    asyncio.run(run())


@pytest.mark.parametrize("number,values,status", [
    (11, dict(action="set_quantity", quantity=2), "clarify"),
    (4, dict(action="clarify"), "clarify"),
    (1, dict(action="search", min_spice=3), "options"),
    (3, dict(dish="prawn curry"), "blocked"),
    (1, dict(dish="paneer tikka", exclude_allergens=["dairy"]), "blocked"),
    (6, dict(restaurant="Spice House 7"), "no_match"),
    (1, dict(exclude_allergens=["sesame"]), "blocked"),
    (1, dict(action="reply"), "unsupported"),
])
def test_no_unrequested_write(account, number, values, status):
    token, profile = account(number)

    async def run():
        async with connect(token) as client:
            state = await plan(client, profile, parsed(**values))
            assert state["status"] == status
            if status == "blocked":
                assert [t.tool for t in client.trace] == ["view_cart"]
            assert {t.tool for t in client.trace} <= {"view_cart", "search_restaurants", "get_menu"}
            assert not (await client.call("view_cart"))["items"]
    asyncio.run(run())
