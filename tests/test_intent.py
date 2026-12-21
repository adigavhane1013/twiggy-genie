import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from app.genie.check_intent import sample
from app.genie.constraints import question, resolve
from app.genie.intent import Intent, IntentError, extract


def fields(**changes):
    values = dict.fromkeys(Intent.model_fields)
    return values | {"action": "order", "exclude_allergens": [], "less_spicy": False} | changes


def profile(diet="veg"):
    return SimpleNamespace(diet=diet, allergens=["peanuts"], budget=500)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "dummy-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-20b")

    def invoke(handler, text=None):
        return asyncio.run(extract(text or sample(1)["text"], transport=httpx.MockTransport(handler)))
    return invoke


def test_strict_contract(run):
    def respond(request):
        body = json.loads(request.content)
        assert request.headers["authorization"] == "Bearer dummy-key"
        assert body["messages"][-1] == {"role": "user", "content": sample(1)["text"]}
        assert "tools" not in body
        spec = body["response_format"]["json_schema"]
        schema = spec["schema"]
        assert spec["strict"] and not schema["additionalProperties"]
        assert set(schema["required"]) == set(schema["properties"])
        data = fields(diet="veg", max_total=300, min_spice=3, max_eta_minutes=30,
                      exclude_allergens=["peanut"])
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data)}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 50},
        })
    result = run(respond)
    assert result.intent.max_total == 300
    assert result.prompt_tokens == 80 and result.completion_tokens == 50


@pytest.mark.parametrize("bad", [
    {"action": "place_order"}, {"confirmed": True}, {"quantity": 0},
    {"max_total": -1}, {"max_eta_minutes": "30"}, {"min_spice": 4, "max_spice": 1},
])
def test_unsafe_or_invalid_response(run, bad):
    def respond(request):
        message = {"content": json.dumps(fields(**bad))}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": message}]})
    with pytest.raises(IntentError, match="No action"):
        run(respond)


@pytest.mark.parametrize("status", [401, 429, 503])
def test_provider_error(run, status):
    with pytest.raises(IntentError) as err:
        run(lambda req: httpx.Response(status, text="private provider details"))
    assert str(status) in str(err.value)
    assert "private" not in str(err.value) and "dummy-key" not in str(err.value)


def test_limits():
    intent = Intent(**fields(diet="nonveg", max_total=1000, exclude_allergens=["milk"]))
    limits = resolve(intent, profile("jain"), 300)
    assert limits.diet == "jain" and limits.max_total == 300
    assert limits.exclude_allergens == ["dairy", "peanut"]
    assert resolve(intent, profile()).max_total == 500
    assert resolve(Intent(**fields(diet="veg")), profile("nonveg")).diet == "veg"


def test_unknown_exclusion():
    with pytest.raises(ValueError, match="Cannot verify"):
        resolve(Intent(**fields(exclude_allergens=["sesame"])), profile())


def test_contextual_quantity():
    intent = Intent(**fields(action="set_quantity", quantity=2))
    item = {"dish_id": "D0412"}
    assert question(intent, []).endswith("?")
    assert question(intent, [item]) is None
    assert question(intent, [item, {"dish_id": "D0410"}]).endswith("?")


def test_intent_archive():
    for number in range(1, 41):
        record = sample(number)
        assert record["text"] and record["profile"]["diet"]


def test_400_diagnostics_are_opt_in():
    def handler(req):
        return httpx.Response(400, json={"error": {
            "code": "example_code", "message": "Invalid JSON dummy-key gsk_example",
            "failed_generation": "private content"}})
    from unittest.mock import patch
    with patch.dict("os.environ", GROQ_API_KEY="dummy-key"):
        for enabled in (True, False):
            with pytest.raises(IntentError) as exc:
                asyncio.run(extract("make it two", transport=httpx.MockTransport(handler),
                                    diagnose=enabled))
            message = str(exc.value)
            assert ("example_code" in message) == enabled
            assert all(value not in message for value in ("dummy-key", "gsk_example", "private content"))


def test_non_json_diagnostic():
    from app.genie.intent import bad_request_detail
    assert bad_request_detail(httpx.Response(400, text="private"), "key") == "No JSON diagnostic."


@pytest.mark.parametrize("spice", [None, False, True])
def test_relative_spice_boundary(run, spice):
    def respond(request):
        from jsonschema import validate
        schema = json.loads(request.content)["response_format"]["json_schema"]["schema"]
        data = fields(action="replace" if spice else "set_quantity",
                      less_spicy=spice, quantity=None if spice else 2)
        validate(data, schema)
        message = {"content": json.dumps(data)}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": message}]})

    result = run(respond, "swap for something less spicy" if spice else sample(11)["text"])
    assert result.intent.less_spicy is (spice is True)
    if not spice:
        assert result.intent.quantity == 2
        assert question(result.intent, []) == "Which dish would you like to add?"


def test_spice_normalization_is_narrow():
    from app.genie.intent import parse_intent
    missing = fields()
    del missing["less_spicy"]
    for bad in (missing, fields(less_spicy="false"), fields(exclude_allergens=None)):
        with pytest.raises(ValueError):
            parse_intent(json.dumps(bad))
    with pytest.raises(ValueError):
        Intent(**fields(less_spicy=None))
