from datetime import timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy.orm import Session

from app import lifecycle
from app.db import engine
from app.models import Order
from app.genie import conversation, evaluate_dialogues as bench
from app.genie.intent import Extraction, Intent


@pytest.mark.parametrize("name", bench.SCENARIOS)
def test_dialogue_runner(monkeypatch, mcp_base, name):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    messages = {
        bench.ORDER: dict(action="order", dish="Kadai Paneer", restaurant="Masala Kitchen 17", quantity=1),
        "Add Chole Bhature as well": dict(action="order", dish="Chole Bhature"),
        "Make it two": dict(action="set_quantity", quantity=2),
        "Preview my order": dict(action="preview"),
        "Swap the paneer for something less spicy": dict(action="replace", target="paneer", less_spicy=True),
        "Order 21 Gulab Jamun from Coastal Point 47": dict(action="order", dish="Gulab Jamun",
                                                          restaurant="Coastal Point 47", quantity=21),
        "Order one Kadai Paneer from Dosa House 41": dict(action="order", dish="Kadai Paneer",
                                                        restaurant="Dosa House 41", quantity=1),
    }

    async def parse(text):
        fields = dict.fromkeys(Intent.model_fields) | dict(less_spicy=False, exclude_allergens=[])
        return Extraction(Intent(**(fields | messages[text])), "fixture", None, None, 0)

    def advance(http, headers, oid):
        # Skip the 90-second simulated clock only in the deterministic test.
        with Session(engine) as db, db.begin():
            db.get(Order, UUID(oid)).created_at = lifecycle.now_utc() - timedelta(seconds=95)
        assert http.get(f"/api/orders/{oid}/track", headers=headers).json()["status"] == "DELIVERED"

    monkeypatch.setattr(conversation, "extract", parse)
    monkeypatch.setattr(bench, "delivered", advance)
    with httpx.Client(base_url=mcp_base, timeout=60, trust_env=False) as http:
        result = bench.run_dialogue(http, name)
    assert result["outcome"] == "pass", result
    assert len(result["turns"]) == len(bench.SCENARIOS[name][1])


def test_detects_unapproved_order():
    reply = dict(status="clarify", trace=[dict(tool="place_order", ok=True)], message="Done")
    result = bench.verify(bench.Step("What?", "clarify", {}), reply, dict(items=[], total=0),
                          [dict(order_id="unexpected", status="PLACED")], [], set())
    assert result[0] == "fail" and "checkout without consent" in result[1]
