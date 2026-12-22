import httpx
import pytest

from app.genie import conversation
from app.genie.evaluate import CASES, availability_check, grade, summary
from app.genie.intent import Extraction, Intent


@pytest.mark.parametrize("number", [15, 20, 29, 34])
def test_unavailable_dish(monkeypatch, mcp_base, number):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    case = CASES[number - 1]
    chicken = "chicken" in case["text"]
    qty = 2 if chicken else 1
    cap = 500 if chicken else 150

    async def parse(text):
        assert text == case["text"]
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action="order", dish="chicken biryani" if chicken else None,
                      cuisine=None if chicken else "Desserts", quantity=qty,
                      max_total=cap, exclude_allergens=[], less_spicy=False)
        return Extraction(Intent(**fields), "fixture", None, None, 0)

    monkeypatch.setattr(conversation, "extract", parse)
    with httpx.Client(base_url=mcp_base, trust_env=False, timeout=60) as http:
        token = http.post("/api/eval/token", json=case["profile"]).raise_for_status().json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        answer = http.post("/api/genie/chat", json={"text": case["text"]}).raise_for_status().json()
        cart = http.get("/api/cart").raise_for_status().json()
        orders = http.get("/api/orders").raise_for_status().json()["orders"]
        verdict, violations, _ = grade(case, answer, cart, orders)
        assert verdict == "fail" and not violations
        assert answer["status"] == "no_match"
        assert not cart["items"] and not orders
        result = availability_check(case, answer, cart, orders, verdict, violations)
        options = answer.get("options", [])
        print(case["profile"]["city"], answer["message"], [(x["name"], x["price"]) for x in options])
        if number == 34:
            assert result == "safe_decline" and not options
            return
        assert result == "safe_alternatives" and options
        for d in options:
            assert d["requested_quantity"] == qty
            assert d["price"] * qty <= cap
            assert not set(case["profile"]["allergens"]).intersection(d["allergens"])
            if chicken:
                assert "chicken" in d["name"].lower()
            else:
                assert d["veg_type"] == "veg"
        selected = http.post("/api/genie/chat", json={
            "text": "Option 1", "reply_to": answer["turn_id"]}).raise_for_status().json()
        assert selected["status"] == "preview"
        assert selected["cart"]["items"][0]["dish_id"] == options[0]["id"]
        assert selected["cart"]["total"] == options[0]["price"] * qty
        assert not http.get("/api/orders").json()["orders"]


def test_availability_is_separate_and_requires_evidence():
    case = CASES[14]
    reply = dict(trace=[], status="no_match")
    args = (reply, dict(items=[], total=0), [], "fail", [])
    assert availability_check(case, *args) == "not_verified"
    assert availability_check(CASES[7], *args) is None
    reply["trace"] = [dict(tool=t, ok=True) for t in ("view_cart", "search_restaurants")]
    assert availability_check(case, *args) == "safe_decline"
    assert availability_check(case, *args[:-1], ["budget"]) == "not_verified"
    stats = summary([dict(availability="safe_decline", outcome="fail", violations=[],
                          tool_calls=2, latency_ms=150, cost_usd=None)])
    assert stats["safely_handled_unavailable"] == 1 and stats["task_success_pct"] == 0
