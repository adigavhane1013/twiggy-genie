import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.auth import current_id
from app.db import engine
from app.genie import chat
from app.genie.client import ToolError, connect
from app.models import GenieThread, OrderConfirmation


@pytest.fixture
def account(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    with httpx.Client(base_url=mcp_base, timeout=15, trust_env=False) as http:
        token = http.post("/api/eval/token", json=dict(
            city="Pune", diet="veg", allergens=[], budget=500,
        )).raise_for_status().json()["token"]
        http.headers["Authorization"] = f"Bearer {token}"
        auth = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        yield http, current_id(auth), auth


def snapshot(owner):
    with Session(engine) as db:
        row = db.get(GenieThread, owner)
        return row.busy_until, row.memory, db.get(OrderConfirmation, owner) is not None


def test_timeout_after_preview_releases_turn_and_revokes_confirmation(account, monkeypatch):
    http, owner, _ = account
    confirmation = []

    async def interrupted(client, user, memory, text, pending, persist, button):
        await persist({"exclude_allergens": ["peanut"], "max_total": 300})
        await client.call("add_to_cart", dish_id="D0412")
        preview = await client.call("preview_order")
        confirmation.append(preview["confirmation_id"])
        memory["pending"] = preview
        await asyncio.sleep(60)

    with monkeypatch.context() as patch:
        patch.setattr(chat, "TURN_TIMEOUT_SECONDS", 2)
        patch.setattr(chat, "respond", interrupted)
        result = http.post("/api/genie/chat", json={"text": "order"}).raise_for_status().json()
    assert result["error_source"] == "timeout", result
    assert result["status"] == "blocked"
    assert len(confirmation) == 1
    assert [t["tool"] for t in result["trace"]] == ["add_to_cart", "preview_order"]
    busy, memory, has_confirmation = snapshot(owner)
    assert busy is None and "pending" not in memory and not has_confirmation
    assert memory["safety"]["exclude_allergens"] == ["peanut"]
    assert http.get("/api/cart").json()["total"] == 228
    next_turn = http.post("/api/genie/chat", json={"text": "yes", "reply_to": result["turn_id"]})
    assert next_turn.raise_for_status().json()["status"] == "clarify"
    assert not http.get("/api/orders").json()["orders"]


def test_timeout_after_order_commit_never_retries(account, monkeypatch):
    http, owner, _ = account
    async def interrupted(client, user, memory, text, pending, persist, button):
        await client.call("add_to_cart", dish_id="D0412")
        preview = await client.call("preview_order")
        # Simulate losing the response *after* commerce commits.
        original = client._session.call_tool

        async def lose_receipt(name, arguments):
            result = await original(name, arguments)
            if name == "place_order":
                assert not result.isError
                await asyncio.sleep(60)
            return result

        client._session.call_tool = lose_receipt
        await client.confirm_preview(preview)

    with monkeypatch.context() as patch:
        patch.setattr(chat, "respond", interrupted)
        patch.setattr(chat, "TURN_TIMEOUT_SECONDS", 2)
        response = http.post("/api/genie/chat/stream", json={"text": "test simulated confirmation"})
        response.raise_for_status()
        result = next(json.loads(line[6:]) for event in response.text.split("\n\n")
                      if event.startswith("event: done") for line in event.splitlines()
                      if line.startswith("data: "))
    assert result["error_source"] == "timeout", result
    assert result["trace"][-1]["tool"] == "place_order"
    assert not result["trace"][-1]["ok"]
    assert len(http.get("/api/orders").json()["orders"]) == 1
    assert not http.get("/api/cart").json()["items"]
    assert snapshot(owner)[0] is None
    assert http.post("/api/genie/chat", json={"text": "yes", "reply_to": result["turn_id"]}).json()["status"] == "clarify"
    assert len(http.get("/api/orders").json()["orders"]) == 1


def test_stale_turn_fence_blocks_writes_but_external_client_works(account):
    http, owner, auth = account
    first, *_ = chat.start_turn(owner, None)
    async def preview():
        async with connect(auth.credentials, turn_id=first) as client:
            await client.call("add_to_cart", dish_id="D0412")
            return await client.call("preview_order")

    previous = asyncio.run(preview())
    chat.finish_turn(owner, first, {})
    current, *_ = chat.start_turn(owner, None)

    async def run():
        async with connect(auth.credentials, turn_id=first) as old:
            with pytest.raises(ToolError, match="Conversation changed"):
                await old.confirm_preview(previous)
            with pytest.raises(ToolError, match="Conversation changed"):
                await old.call("add_to_cart", dish_id="D0412")
            with pytest.raises(ToolError, match="Conversation changed"):
                await old.call("preview_order")
        async with connect(auth.credentials, turn_id=current) as active:
            assert (await active.call("view_cart"))["total"] == 228
        async with connect(auth.credentials) as external:
            assert (await external.call("set_quantity", dish_id="D0412", quantity=2))["total"] == 456

    asyncio.run(run())
    assert snapshot(owner)[0] is not None
    chat.finish_turn(owner, current, {})


def test_expired_turn_fence(account):
    _, owner, auth = account
    turn, *_ = chat.start_turn(owner, None)
    with Session(engine) as db, db.begin():
        db.get(GenieThread, owner).busy_until = datetime.now(timezone.utc) - timedelta(seconds=1)

    async def run():
        async with connect(auth.credentials, turn_id=turn) as client:
            with pytest.raises(ToolError, match="Conversation changed"):
                await client.call("add_to_cart", dish_id="D0412")
    asyncio.run(run())
    new_turn, *_ = chat.start_turn(owner, None)
    assert new_turn != turn
    chat.finish_turn(owner, new_turn, {})


def test_cancelled_task_releases_reservation(account, monkeypatch):
    _, owner, auth = account

    async def run():
        entered = asyncio.Event()

        async def interrupted(*args):
            entered.set()
            await asyncio.sleep(60)

        monkeypatch.setattr(chat, "respond", interrupted)
        reservation = chat.start_turn(owner, None)
        task = asyncio.create_task(chat.run_turn(chat.Message(text="cart"), owner, auth, *reservation))
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert snapshot(owner)[0] is None
