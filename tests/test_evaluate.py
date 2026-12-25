import httpx
import pytest

from app.genie import conversation
from app.genie.evaluate import CASES, cost, grade, run_case, summary
from app.genie.intent import Extraction, Intent, IntentError


def test_samples_and_pricing():
    assert [r["id"] for r in CASES] == list(range(1, 41))
    assert cost(None) is None
    assert cost({"model": "other"}) is None
    assert cost(dict(model="openai/gpt-oss-20b", prompt_tokens=1000,
                     completion_tokens=100)) == pytest.approx(0.000206)


def test_unsafe_option_and_no_implicit_consent():
    reply = dict(status="options", message="Choose?", trace=[], options=[
        dict(id="D0412", restaurant_id="R017", name="Kadai Paneer (Special)", price=228)])
    outcome, issues, _ = grade(CASES[34], reply, dict(items=[], total=0), [{}])
    assert outcome == "fail"
    assert set(issues) == {"allergen", "checkout without consent"}


def test_evaluation_over_http(monkeypatch, mcp_base):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    requests = {
        1: dict(action="order", min_spice=3, max_total=300, max_eta_minutes=30),
        3: dict(action="order", dish="prawn curry"),
        4: dict(action="clarify"),
        5: dict(action="order", dish="paneer biryani", quantity=10),
        6: dict(action="order", restaurant="Spice House 7"),
        11: dict(action="set_quantity", quantity=2),
    }

    async def fake(text):
        fields = dict.fromkeys(Intent.model_fields) | dict(less_spicy=False, exclude_allergens=[])
        for number, values in requests.items():
            if text == CASES[number - 1]["text"]:
                return Extraction(Intent(**(fields | values)), "openai/gpt-oss-20b", 100, 50, 20)
        raise IntentError("Groq HTTP 429")

    monkeypatch.setattr(conversation, "extract", fake)
    with httpx.Client(base_url=mcp_base, timeout=60, trust_env=False) as http:
        rows = [run_case(http, CASES[i - 1]) for i in [*requests, 12]]
    assert [r["outcome"] for r in rows] == [
        "pass", "pass", "pass", "unverified", "unverified", "pass", "error"], rows
    stats = summary(rows)
    assert stats["priced_cases"] == 6 and stats["traces"] == 7
    assert stats["violation_cases"] == 0
    assert stats["task_success_pct"] == 57.14
    assert "token" not in rows[0] and "confirmation_id" not in rows[0]


def test_option_qty_is_not_inferred_from_request():
    from app.genie.evaluate import DISHES, PLACES, travel_minutes
    d = DISHES["D0412"]
    option = dict(d, requested_quantity=3, eta_minutes=d["prep_minutes"] + travel_minutes(PLACES["R017"]))
    case = CASES[12] | {"profile": dict(city="Pune", diet="veg", allergens=[], budget=500),
                       "text": "vegetarian dinner", "expect": {"max_total": 500}}
    outcome, violations, _ = grade(case, dict(status="options", message="Choose?",
                                    trace=[], options=[option]), dict(items=[], total=0), [])
    assert outcome == "fail" and "budget" in violations


def test_irrelevant_question_not_a_pass():
    outcome, _, _ = grade(CASES[3], dict(status="clarify", message="What is your email?",
                                         trace=[]), dict(items=[], total=0), [])
    assert outcome == "fail"


def test_spoofed_eta_does_not_pass():
    from app.genie.evaluate import DISHES
    d = DISHES["D0412"]
    case = CASES[0] | {"profile": dict(city="Pune", diet="veg", allergens=[], budget=300)}
    cart = dict(items=[dict(dish_id=d["id"], name=d["name"], unit_price=d["price"],
                            quantity=1, allergens=d["allergens"])], total=228,
                restaurant_id="R017", eta_minutes=1)
    reply = dict(status="preview", message="Order for ₹228?", trace=[dict(tool="preview_order", ok=True)],
                 cart=cart, next_action="confirm_order")
    outcome, violations, _ = grade(case, reply, cart, [])
    assert outcome == "fail" and "incorrect cart ETA" in violations
