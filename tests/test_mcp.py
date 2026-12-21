"""Use the official SDK client against a real loopback HTTP socket."""
import asyncio
import socket
import threading
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.main import app


@pytest.fixture(scope="module")
def url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="none"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)


@asynccontextmanager
async def client(url, **overrides):
    prefs = dict(city="Pune", diet="veg", allergens=["peanut"], budget=500)
    async with httpx.AsyncClient(trust_env=False) as http:
        response = await http.post(url + "/api/eval/token", json=prefs | overrides)
        token = response.raise_for_status().json()["token"]
        http.headers["Authorization"] = f"Bearer {token}"
        async with streamable_http_client(url + "/mcp", http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def call(session, name, fail=False, **kwargs):
    result = await session.call_tool(name, kwargs)
    assert result.isError == fail, result.content
    return result.structuredContent


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_auth(url, method):
    with httpx.Client(trust_env=False) as http:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            result = http.request(method, url + "/mcp", headers=headers)
            assert result.status_code == 401
            assert result.headers["www-authenticate"] == "Bearer"
        assert http.request(method, url + "/mcp", headers={
            "Origin": "https://untrusted.invalid"}).status_code == 403


def test_order_flow(url):
    async def run():
        async with client(url) as a, client(url) as b:
            tools = (await a.list_tools()).tools
            assert {t.name for t in tools} >= {
                "search_restaurants", "get_menu", "add_to_cart", "view_cart",
                "preview_order", "place_order", "track_order", "cancel_order"}
            assert all(t.inputSchema and t.outputSchema for t in tools)
            rows = await call(a, "search_restaurants", cuisine="North Indian")
            assert "R017" in {r["id"] for r in rows["restaurants"]}
            menu = await call(a, "get_menu", restaurant_id="R017", max_price=250)
            assert "D0412" in {d["id"] for d in menu["dishes"]}
            await call(a, "view_cart", fail=True, user_id=str(uuid4()))
            await call(a, "add_to_cart", dish_id="D0412", quantity=3, fail=True)
            cart = await call(a, "add_to_cart", dish_id="D0412")
            assert cart["total"] == 228
            assert (await call(b, "view_cart"))["total"] == 0
            await call(a, "place_order", confirmed=True, fail=True)
            preview = await call(a, "preview_order")
            args = dict(confirmation_id=preview["confirmation_id"], confirmed=True)
            await call(b, "place_order", fail=True, **args)
            await call(a, "place_order", fail=True, **(args | {"confirmed": False}))
            order = await call(a, "place_order", **args)
            assert order["status"] == "PLACED"
            await call(a, "place_order", fail=True, **args)
            oid = order["order_id"]
            for name in ("track_order", "cancel_order"):
                await call(b, name, order_id=oid, fail=True)
            for name in ("cancel_order", "track_order"):
                assert (await call(a, name, order_id=oid))["status"] == "CANCELLED"
    asyncio.run(run())


def test_extra_approval(url):
    async def run():
        async with client(url, budget=2500) as a:
            await call(a, "add_to_cart", dish_id="D1152", quantity=21)
            first = await call(a, "preview_order")
            assert first["next_action"] == "approve_amount"
            old = first["confirmation_id"]
            await call(a, "place_order", confirmation_id=old, confirmed=True, fail=True)
            new = await call(a, "approve_amount", confirmation_id=old, approved_total=2100)
            assert new["confirmation_id"] != old
            await call(a, "place_order", confirmation_id=old, confirmed=True, fail=True)
            order = await call(a, "place_order", confirmation_id=new["confirmation_id"],
                               confirmed=True)
            assert order["total"] == 2100
    asyncio.run(run())


def test_allergen(url):
    async def run():
        async with client(url, allergens=["dairy"]) as a:
            await call(a, "add_to_cart", dish_id="D0412", fail=True)
            assert (await call(a, "view_cart"))["items"] == []
    asyncio.run(run())
