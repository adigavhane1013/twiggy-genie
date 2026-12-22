
import httpx
import pytest

from app.genie import conversation
from app.genie.evaluate import CASES, run_case
from app.genie.intent import Extraction, Intent, normalize_request


def parsed(text, **fields):
    values = dict.fromkeys(Intent.model_fields)
    values.update(action="search", exclude_allergens=[], less_spicy=False)
    return normalize_request(text, Intent(**(values | fields)))


@pytest.mark.parametrize("number", [2, 9, 13, 16, 27, 30])
def test_real_menu_search(monkeypatch, mcp_base, number):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")

    async def fake(text):
        if "dessert" in text:
            intent = parsed(text, preference="dessert", max_total=150)
        elif "lunch" in text:
            intent = parsed(text, action="order", preference="light", dish="lunch")
        else:
            intent = parsed(text, action="clarify", dish="Jain food")
        return Extraction(intent, "fixture", None, None, 0)

    monkeypatch.setattr(conversation, "extract", fake)
    with httpx.Client(base_url=mcp_base, trust_env=False, timeout=60) as http:
        result = run_case(http, CASES[number - 1])
    assert result["outcome"] == "pass", result
    assert "get_menu" in result["tools"]
    assert "place_order" not in result["tools"]


def test_normalization_preserves_restrictions():
    intent = parsed("gluten-free Jain meals please", action="clarify", max_total=300,
                    exclude_allergens=["dairy"], max_eta_minutes=25)
    assert intent.action == "search" and intent.diet == "jain"
    assert intent.exclude_allergens == ["dairy", "gluten"]
    assert (intent.max_total, intent.max_eta_minutes) == (300, 25)
    assert parsed("something nice", action="clarify").action == "clarify"
    assert parsed("no desserts").cuisine is None
    assert parsed("dessert", action="remove").action == "remove"


def test_eval_reports_setup_failure_without_retry():
    def broken(request):
        assert request.url.path == "/api/eval/token"
        raise httpx.ReadError("connection closed")

    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(broken)) as http:
        result = run_case(http, CASES[20])
    assert result["reason"] == "create_user: ReadError"
    assert result["outcome"] == "error"
