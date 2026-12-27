import json

import httpx
import pytest

from app.genie import conversation, evaluate_dialogues as bench
from app.genie.hinglish import canonical, language
from app.genie.intent import Extraction, Intent, IntentError
from app.genie.restrictions import explicit, tighten


def make_intent(**fields):
    base = dict.fromkeys(Intent.model_fields) | dict(less_spicy=False, exclude_allergens=[])
    return Extraction(Intent(**(base | fields)), "fixture", None, None, 0)


@pytest.mark.parametrize("text,expected", [
    ("Mujhe doodh se allergy hai", {"exclude_allergens": ["dairy"]}),
    ("Peanut aur soy se allergy hai", {"exclude_allergens": ["peanut", "soy"]}),
    ("Mujhe peanut, sesame se allergy hai", {"exclude_allergens": ["peanut", "unknown"]}),
    ("Moongfali nahi chahiye", {"exclude_allergens": ["peanut"]}),
    ("Anda nahi chahiye", {"exclude_allergens": ["egg"]}),
    ("Kuch spicy veg chahiye, 300 ke andar, peanut se allergy hai",
     {"diet": "veg", "max_total": 300, "exclude_allergens": ["peanut"]}),
    ("300 rupaye ke andar", {"max_total": 300}),
    ("30 minute ke andar", {}),
])
def test_hindi_safety(text, expected):
    assert tighten({}, **explicit(text)) == expected


@pytest.mark.parametrize("text", ["haan order kar do lekin peanut nahi",
                                  "haan, cancel kar do but keep my order", "haan?",
                                  "haan, order kar do aur quantity badhao"])
def test_mixed_replies_not_confirmation(text):
    assert canonical(text) == text


@pytest.mark.parametrize("name", bench.HINGLISH_SCENARIOS)
def test_hinglish_dialogue(monkeypatch, mcp_base, name):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")

    async def extract(text):
        if text == bench.HINGLISH_ORDER:
            return make_intent(action="order", dish="Kadai Paneer",
                               restaurant="Masala Kitchen 17", quantity=1)
        if text == bench.HINGLISH_SWEETS:
            return make_intent(action="order", dish="Gulab Jamun",
                               restaurant="Coastal Point 47", quantity=21)
        pytest.fail(f"Unexpected model call: {text}")

    monkeypatch.setattr(conversation, "extract", extract)
    with httpx.Client(base_url=mcp_base, timeout=30, trust_env=False) as http:
        result = bench.run_dialogue(http, name)
    assert result["outcome"] == "pass", result
    assert len(result["turns"]) == len(bench.HINGLISH_SCENARIOS[name][1])


@pytest.fixture
def chat(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    with httpx.Client(base_url=mcp_base, timeout=30, trust_env=False) as http:
        token = http.post("/api/eval/token", json=dict(
            city="Pune", diet="veg", allergens=[], budget=500)).raise_for_status().json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        previous = None

        def send(text):
            nonlocal previous
            reply = http.post("/api/genie/chat", json=dict(text=text, reply_to=previous)).raise_for_status().json()
            previous = reply["turn_id"]
            return reply
        yield http, send


def test_hinglish_selection_budget_and_language(chat, monkeypatch):
    http, send = chat

    async def extract(text):
        # Deliberately omit the budget and allergen fields from the mocked LLM.
        return make_intent(action="search", dish="Kadai Paneer",
                           restaurant="Masala Kitchen 17", min_spice=3)

    monkeypatch.setattr(conversation, "extract", extract)
    first = send("Masala Kitchen 17 se Kadai Paneer dikhao, 300 ke andar, peanut se allergy hai")
    assert first["status"] == "options"
    assert first["language"] == "hinglish"
    assert "kaunsa" in first["message"]
    picked = send("Pehla wala order kar do")
    assert picked["status"] == "preview" and picked["cart"]["total"] <= 300
    assert "order place kar dein?" in picked["message"]
    assert not http.get("/api/orders").json()["orders"]
    rejected = send("Do kar do")
    assert rejected["status"] == "blocked"
    assert http.get("/api/cart").json()["total"] == picked["cart"]["total"]


def test_hinglish_allergy_persists_without_model(chat, monkeypatch):
    http, send = chat

    async def unavailable(*args):
        raise IntentError("Model unavailable")

    monkeypatch.setattr(conversation, "extract", unavailable)
    result = send("Mujhe sesame se allergy hai")
    assert result["status"] == "blocked"
    assert result["language"] == "hinglish"
    assert not http.get("/api/cart").json()["items"]
    assert http.post("/api/cart/items", json={"dish_id": "D0412", "quantity": 1}).status_code == 409
    result = send("Haan, order kar do")
    assert result["status"] == "clarify"
    assert not http.get("/api/orders").json()["orders"]


def test_wrong_confirmation_and_extra_text_never_place(chat, monkeypatch):
    http, send = chat

    async def extract(text):
        if text == bench.HINGLISH_ORDER:
            return make_intent(action="order", dish="Kadai Paneer",
                               restaurant="Masala Kitchen 17", quantity=1)
        return make_intent(action="reply")

    monkeypatch.setattr(conversation, "extract", extract)
    assert send(bench.HINGLISH_ORDER)["status"] == "preview"
    assert send("Haan, cancel kar do")["status"] == "clarify"
    assert send("Order preview dikhao")["status"] == "preview"
    assert send("Haan order kar do lekin peanut nahi")["status"] in {"clarify", "cart"}
    assert not http.get("/api/orders").json()["orders"]
    assert http.get("/api/cart").json()["total"] == 228
    assert send("Haan, order kar do")["status"] == "clarify"


def test_english_language_unchanged(chat):
    _, send = chat
    result = send("view cart")
    assert language("view cart") == "en"
    assert result["message"] == "Your cart is empty."
    assert result["language"] == "en"


def test_hinglish_streamed_preview(chat, monkeypatch):
    http, _ = chat

    async def extract(text):
        return make_intent(action="order", dish="Kadai Paneer",
                           restaurant="Masala Kitchen 17", quantity=1)

    monkeypatch.setattr(conversation, "extract", extract)
    response = http.post("/api/genie/chat/stream", json={"text": bench.HINGLISH_ORDER})
    response.raise_for_status()
    done = next(json.loads(line[6:]) for event in response.text.split("\n\n")
                if event.startswith("event: done") for line in event.splitlines()
                if line.startswith("data: "))
    assert done["language"] == "hinglish" and done["status"] == "preview"
    assert "Maine nearby restaurants check kiye" in response.text
    assert "order place kar dein?" in response.text
    assert "confirmation_id" not in response.text
    assert not http.get("/api/orders").json()["orders"]
