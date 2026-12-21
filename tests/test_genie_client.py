import asyncio

import httpx
import pytest

from app.genie.client import DECISION_TOOLS, ToolError, connect


@pytest.fixture
def token(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")

    def issue():
        prefs = dict(city="Pune", diet="veg", allergens=["peanut"], budget=500)
        with httpx.Client(trust_env=False) as http:
            response = http.post(mcp_base + "/api/eval/token", json=prefs)
            return response.raise_for_status().json()["token"]
    return issue


def test_edit_across_turns(token):
    user, other = token(), token()

    async def run():
        async with connect(user) as a:
            await a.call("add_to_cart", dish_id="D0412")
            assert user not in repr(a.trace)
        async with connect(user) as a, connect(other) as b:
            assert (await b.call("view_cart"))["items"] == []
            for _ in range(2):
                cart = await a.call("set_quantity", dish_id="D0412", quantity=2)
                assert cart["total"] == 456
            with pytest.raises(ToolError, match="diet"):
                await a.call("replace_item", dish_id="D0412", new_dish_id="D0413")
            assert not a.trace[-1].ok
            swapped = await a.call("replace_item", dish_id="D0412", new_dish_id="D0410")
            assert swapped["items"][0]["quantity"] == 2
            assert swapped["items"][0]["dish_id"] == "D0410"
            assert (await a.call("remove_item", dish_id="D0410"))["total"] == 0
    asyncio.run(run())


def test_no_model_checkout(token):
    async def run():
        async with connect(token()) as a:
            assert DECISION_TOOLS.isdisjoint(a.schemas)
            for name in (*DECISION_TOOLS, "unknown"):
                with pytest.raises(ToolError, match="unavailable"):
                    await a.call(name, confirmed=True)
            assert not a.trace
    asyncio.run(run())


def test_no_plaintext_remote(monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", "http://example.invalid/mcp")

    async def run():
        with pytest.raises(ValueError, match="HTTPS"):
            async with connect("example"):
                pytest.fail("Unexpected connection")
    asyncio.run(run())
