from types import SimpleNamespace

import httpx
import pytest

from app.genie import conversation
from app.genie.intent import Intent


@pytest.fixture
def chat_user(mcp_base, monkeypatch):
    monkeypatch.setenv("TWIGGY_MCP_URL", mcp_base + "/mcp")
    messages = {
        "spicy": dict(action="search", min_spice=3, max_eta_minutes=30,
                      max_total=300, exclude_allergens=["dairy"]),
        "chicken": dict(action="order", dish="Chicken Biryani", diet="nonveg"),
        "rice": dict(action="order", dish="Jeera Rice", restaurant="Masala Kitchen 17", quantity=3),
        "paneer": dict(action="order", dish="Kadai Paneer", restaurant="Masala Kitchen 17"),
        "one": dict(action="order", dish="Kadai Paneer", restaurant="Masala Kitchen 17",
                    max_total=300, exclude_allergens=["gluten"]),
        "two": dict(action="set_quantity", quantity=2),
        "swap": dict(action="replace", target="paneer", less_spicy=True),
        "remove": dict(action="remove"),
        "no dairy": dict(action="set_quantity", quantity=1, exclude_allergens=["dairy"]),
        "sweets": dict(action="order", restaurant="Coastal Point 47", dish="Gulab Jamun",
                       quantity=21, max_total=2500),
        "yes but change it": dict(action="reply"),
    }

    messages.update({
        "Milk makes me ill": dict(action="other", exclude_allergens=["milk"]),
        "dairy search": dict(action="search", exclude_allergens=["dairy"]),
        "budget question": dict(action="clarify", max_total=200),
        "rice please": dict(action="order", dish="Jeera Rice", restaurant="Masala Kitchen 17"),
        "Add Chole Bhature as well": dict(action="order", dish="Chole Bhature"),
        "show chole": dict(action="search", dish="Chole Bhature"),
        "double paneer": dict(action="set_quantity", quantity=2, target="paneer"),
        "remove paneer": dict(action="remove", target="paneer"),
        "remove rice dish": dict(action="remove", target="Jeera Rice"),
        "remove chole": dict(action="remove", target="chole"),
        "remove rice": dict(action="remove", target="rice"),
        "add elsewhere": dict(action="order", dish="Jeera Rice", restaurant="Dosa House 41"),
        "add paratha": dict(action="order", dish="Aloo Paratha"),
        "grill chicken": dict(action="order", dish="chicken", restaurant="Grill Cafe 59", diet="nonveg"),
        "veg search": dict(action="search", diet="veg"),
        "unknown exclusion": dict(action="search", exclude_allergens=["sesame"]),
        "Order paneer without dairy": messages["paneer"],
        "order": dict(action="order"),
    })
    async def extract(text):
        fields = dict.fromkeys(Intent.model_fields) | dict(less_spicy=False, exclude_allergens=[])
        return SimpleNamespace(intent=Intent(**(fields | messages[text])))

    monkeypatch.setattr(conversation, "extract", extract)
    clients = []

    def create(budget=500, diet="veg", allergens=("peanut",)):
        http = httpx.Client(base_url=mcp_base, timeout=30, trust_env=False)
        clients.append(http)
        prefs = dict(city="Pune", diet=diet, allergens=list(allergens), budget=budget)
        token = http.post("/api/eval/token", json=prefs).json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        return http

    yield create
    for client in clients:
        client.close()


def send(http, text, previous=None, code=200):
    reply_to = previous["turn_id"] if previous else None
    response = http.post("/api/genie/chat", json=dict(text=text, reply_to=reply_to))
    assert response.status_code == code, response.text
    assert "confirmation_id" not in response.text
    return response.json()


def test_turns_and_tracking(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    assert first["cart"]["total"] == 228
    second = send(a, "two", first)
    assert second["cart"]["total"] == 456
    send(a, "yes", first, 409)
    assert not a.get("/api/orders").json()["orders"]
    order = send(a, "Yes, place it!", second)
    assert order["order"]["total"] == 456
    send(a, "yes", second, 409)
    tracked = send(a, "track", order)
    assert tracked["order"]["order_id"] == order["order"]["order_id"]
    assert len(a.get("/api/orders").json()["orders"]) == 1


def test_different_owner(chat_user):
    a, b = chat_user(), chat_user()
    first = send(a, "paneer")
    send(b, "yes", first, 409)
    assert send(b, "cart")["cart"]["total"] == 0
    assert send(a, "yes")["status"] == "clarify"
    assert not a.get("/api/orders").json()["orders"]


def test_high_amount(chat_user):
    a = chat_user(2500)
    preview = send(a, "sweets")
    assert preview["next_action"] == "approve_amount"
    approved = send(a, "yes", preview)
    assert approved["next_action"] == "confirm_order"
    assert not a.get("/api/orders").json()["orders"]
    send(a, "yes", preview, 409)
    assert send(a, "yes", approved)["status"] == "placed"


def test_new_exclusions_and_budget_survive(chat_user):
    a = chat_user()
    first = send(a, "one")
    rejected = send(a, "two", first)
    assert rejected["status"] == "blocked"
    assert send(a, "yes", rejected)["status"] == "clarify"
    changed = send(a, "swap")
    assert changed["cart"]["items"][0]["dish_id"] == "D0404"
    assert changed["cart"]["total"] == 286
    assert send(a, "remove", changed)["cart"]["total"] == 0


@pytest.mark.parametrize("reply", ["no", "yes but change it", "cart"])
def test_nonconfirmation_consumes_preview(chat_user, reply):
    a = chat_user()
    first = send(a, "paneer")
    result = send(a, reply, first)
    assert send(a, "yes", result)["status"] == "clarify"
    assert not a.get("/api/orders").json()["orders"]
    assert send(a, "preview")["status"] == "preview"


def test_external_cart_change(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    a.patch("/api/cart/items/D0412", json={"quantity": 2}).raise_for_status()
    assert send(a, "yes", first)["status"] == "blocked"
    assert not a.get("/api/orders").json()["orders"]


def test_failed_edit_keeps_new_exclusion(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    failed = send(a, "no dairy", first)
    assert failed["status"] == "blocked"
    assert send(a, "preview", failed)["status"] == "blocked"


def test_two_then_swap(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    second = send(a, "two", first)
    swapped = send(a, "swap", second)
    assert swapped["status"] == "preview"
    assert swapped["cart"]["items"][0]["quantity"] == 2
    assert swapped["cart"]["items"][0]["dish_id"] == "D0422"
    assert swapped["cart"]["total"] == 456


def streamed(http, text, previous=None):
    from app.genie.live import events

    data = {"text": text, "reply_to": previous["turn_id"] if previous else None}
    rows = list(events(http, "POST", "/api/genie/chat/stream", json=data))
    assert rows[0][0] == "start" and rows[-1][0] == "done"
    assert "confirmation_id" not in str(rows) and "Bearer " not in str(rows)
    assert [obj for name, obj in rows if name == "tool_end"] == rows[-1][1]["trace"]
    return rows, rows[-1][1]


def test_streaming_checkout(chat_user):
    a = chat_user()
    rows, first = streamed(a, "paneer")
    assert [d["tool"] for n, d in rows if n == "tool_start"][-2:] == [
        "add_to_cart", "preview_order"]
    assert any(n == "cart" and d["total"] == 228 for n, d in rows)
    assert any(n == "text" and "Paneer" in d["text"] for n, d in rows[:-2])
    rows, second = streamed(a, "two", first)
    assert second["cart"]["total"] == 456
    rows, final = streamed(a, "yes", second)
    assert final["status"] == "placed"
    assert ("cart_cleared", {}) in rows
    replay = a.post("/api/genie/chat/stream", json={"text": "yes", "reply_to": second["turn_id"]})
    assert replay.status_code == 409
    assert len(a.get("/api/orders").json()["orders"]) == 1


def test_stream_amount_approval(chat_user):
    a = chat_user(2500)
    _, first = streamed(a, "sweets")
    _, approval = streamed(a, "yes", first)
    assert approval["next_action"] == "confirm_order"
    assert a.get("/api/orders").json()["orders"] == []
    _, final = streamed(a, "yes", approval)
    assert final["status"] == "placed"


def test_stream_before_completion(chat_user, monkeypatch):
    import asyncio
    import threading
    from app.genie.client import GenieClient
    from app.genie.live import events

    a = chat_user()
    release = threading.Event()
    invoke = GenieClient._invoke

    async def pause(self, name, arguments):
        if name == "preview_order":
            assert await asyncio.to_thread(release.wait, 8)
        return await invoke(self, name, arguments)

    monkeypatch.setattr(GenieClient, "_invoke", pause)
    stream = events(a, "POST", "/api/genie/chat/stream", json={"text": "paneer"})
    try:
        for name, data in stream:
            if name == "cart" and data["total"] == 228:
                break
        else:
            pytest.fail("No cart event before preview")
        assert a.post("/api/genie/chat", json={"text": "cart"}).status_code == 409
    finally:
        release.set()
    assert list(stream)[-1][0] == "done"


def test_order_stream_cancel_and_isolation(chat_user):
    from app.genie.live import events

    a, b = chat_user(), chat_user()
    receipt = send(a, "yes", send(a, "paneer"))
    oid = receipt["order"]["order_id"]
    path = f"/api/genie/orders/{oid}/stream"
    assert b.get(path).status_code == 404
    feed = events(a, "GET", path)
    assert next(feed)[1]["status"] in {"PLACED", "ACCEPTED"}
    a.post(f"/api/orders/{oid}/cancel").raise_for_status()
    assert [(k, obj["status"]) for k, obj in feed] == [
        ("order", "CANCELLED"), ("done", "CANCELLED")]


def test_delivered_stream_closes(chat_user, monkeypatch):
    from app import lifecycle
    from app.genie.live import events

    a = chat_user()
    receipt = send(a, "yes", send(a, "paneer"))
    oid = receipt["order"]["order_id"]
    monkeypatch.setattr(lifecycle, "STAGES", ((0, "PLACED"), (0, "DELIVERED")))
    rows = list(events(a, "GET", f"/api/genie/orders/{oid}/stream"))
    assert [(k, obj["status"]) for k, obj in rows] == [
        ("order", "DELIVERED"), ("done", "DELIVERED")]


def test_stream_requires_auth(mcp_base):
    from uuid import uuid4
    with httpx.Client(base_url=mcp_base, trust_env=False) as http:
        assert http.post("/api/genie/chat/stream", json={"text": "cart"}).status_code == 401
        assert http.get(f"/api/genie/orders/{uuid4()}/stream").status_code == 401


@pytest.mark.parametrize("text,index", [("Pehla wala order kar do", 0), ("second one", 1),
                                         ("Option 3", 2)])
def test_exact_recommendation(chat_user, text, index):
    a = chat_user()
    first = send(a, "spicy")
    chosen = first["options"][index]
    result = send(a, text, first)
    assert result["status"] == "preview"
    assert result["cart"]["items"][0]["dish_id"] == chosen["id"]
    assert result["cart"]["total"] == chosen["price"] <= 300
    assert [t["tool"] for t in result["trace"]] == [
        "view_cart", "get_menu", "add_to_cart", "preview_order"]
    assert not a.get("/api/orders").json()["orders"]
    if chosen["price"] > 150:
        assert send(a, "two", result)["status"] == "blocked"


def test_selection_requires_current_list(chat_user):
    a = chat_user()
    first = send(a, "spicy")
    assert send(a, "first one")["status"] == "clarify"
    send(a, "first one", first, 409)
    assert send(a, "cart")["cart"]["total"] == 0
    assert conversation.selection("first one without gluten") is None


def test_early_diet_and_budget_feedback(chat_user):
    a = chat_user()
    result = send(a, "chicken")
    assert result["status"] == "blocked"
    assert [t["tool"] for t in result["trace"]] == ["view_cart"]
    rice = send(a, "rice")
    assert "₹166" in rice["message"] and "₹500" in rice["message"]
    assert send(a, "cart")["cart"]["total"] == 0


@pytest.mark.parametrize("first,follow", [
    ("dairy search", "paneer"), ("budget question", "rice please"),
    ("veg search", "grill chicken"), ("no dairy", "paneer"),
    ("unknown exclusion", "paneer"),
])
def test_limits_follow_named_requests(chat_user, first, follow):
    a = chat_user(diet="nonveg", allergens=[])
    previous = send(a, first)
    result = send(a, follow, previous)
    assert result["status"] in {"blocked", "no_match", "options"}
    assert not a.get("/api/cart").json()["items"]
    assert not any(t["tool"] == "add_to_cart" for t in result["trace"])


def test_tightening_invalidates_checkout(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    old = a.post("/api/orders/preview").raise_for_status().json()
    change = send(a, "dairy search", first)
    assert send(a, "preview", change)["status"] == "blocked"
    assert a.post("/api/orders/preview").status_code == 409
    assert a.post("/api/orders/place", json={"confirmation_id": old["confirmation_id"],
                                             "confirmed": True}).status_code == 409
    assert a.get("/api/cart").json()["total"] == 228
    assert not a.get("/api/orders").json()["orders"]


def test_reset_and_isolation(chat_user):
    a, b = chat_user(), chat_user()
    send(a, "dairy search")
    assert send(b, "paneer")["status"] == "preview"
    assert send(a, "paneer")["status"] == "blocked"
    reset = send(a, "reset chat restrictions")
    assert send(a, "paneer", reset)["status"] == "preview"


def test_missing_exclusion_in_extraction(chat_user):
    a = chat_user()
    assert send(a, "Order paneer without dairy")["status"] == "blocked"
    assert not a.get("/api/cart").json()["items"]


def test_chicken_control(chat_user):
    assert send(chat_user(diet="nonveg", allergens=[]), "grill chicken")["status"] == "preview"


def test_shared_cart_enforces_limits_and_requires_empty_reset(chat_user):
    a = chat_user()
    send(a, "paneer")
    send(a, "dairy search")
    assert send(a, "reset chat restrictions")["status"] == "blocked"
    assert a.get("/api/cart").json()["blocked_reason"]
    assert a.patch("/api/cart/items/D0412", json={"quantity": 2}).status_code == 409
    assert send(a, "remove")["cart"]["items"] == []
    assert a.post("/api/cart/items", json={"dish_id": "D0412"}).status_code == 409
    assert a.post("/api/cart/items", json={"dish_id": "D0410"}).status_code == 200


def test_tighter_budget_survives_later_higher_request(chat_user):
    a = chat_user()
    first = send(a, "budget question")
    second = send(a, "one", first)
    assert not a.get("/api/cart").json()["items"]
    assert a.get("/api/cart").json()["budget"] == 200
    assert second["status"] != "preview"


def test_home_budget_shortcut_and_reset(chat_user):
    from app.genie.intent import shortcut_intent
    from app.genie.planner import MEALS

    # The exact homepage prompt requires no model. The fixture's extractor
    # raises for any unrecognized message.
    a = chat_user()
    rows, result = streamed(a, "Find me a meal under ₹200")
    assert result["status"] == "options", result
    assert result["options"]
    for option in result["options"]:
        assert option["name"].split(" (")[0].casefold() in MEALS
        assert option["price"] <= 200 and option["veg_type"] == "veg"
        assert "peanut" not in option["allergens"]
    assert not result["usage"]
    assert a.get("/api/cart").json()["budget"] == 200
    assert not a.get("/api/orders").json()["orders"]
    # New chat still shares the tightened budget.
    assert send(a, "paneer")["status"] != "preview"
    assert a.get("/api/cart").json()["budget"] == 200
    reset = send(a, "reset chat restrictions")
    assert reset["status"] == "clarify"
    assert a.get("/api/cart").json()["budget"] == 500
    assert a.get("/api/profile").json()["allergens"] == ["peanut"]
    assert shortcut_intent("Find me a meal under ₹200 without dairy") is None
    assert shortcut_intent("Find me a meal under ₹200 and place it") is None


def test_home_meal_selection_and_checkout(chat_user):
    a = chat_user()
    _, result = streamed(a, "Find me a meal under ₹200")
    assert result["status"] == "options", result
    # Clicking Select for review uses the same numbered selection message.
    _, preview = streamed(a, "Option 1", result)
    assert preview["status"] == "preview", preview
    assert preview["cart"]["items"][0]["dish_id"] == result["options"][0]["id"]
    assert preview["cart"]["total"] <= 200
    assert not a.get("/api/orders").json()["orders"]
    assert send(a, "reset chat restrictions", preview)["status"] == "blocked"
    assert a.get("/api/cart").json()["budget"] == 200
    reviewed = send(a, "preview")
    placed = send(a, "yes", reviewed)
    assert placed["status"] == "placed"
    assert a.get("/api/cart").json()["budget"] == 200
    assert not a.get("/api/cart").json()["items"]


def test_home_light_shortcut(chat_user):
    from app.genie.planner import LIGHT_MEALS

    a = chat_user(allergens=("peanut", "dairy"))
    result = send(a, "Show me light vegetarian meals")
    assert result["status"] == "options", result
    assert result["options"]
    for option in result["options"]:
        assert option["name"].split(" (")[0].casefold() in LIGHT_MEALS
        assert option["price"] <= 500 and option["veg_type"] == "veg"
        assert not {"peanut", "dairy"}.intersection(option["allergens"])
    send(a, "Find me a meal under ₹200")
    # The catalogue has no qualifying Pune light meals for this cap.
    result = send(a, "Show me light vegetarian meals")
    assert result["status"] == "no_match", result
    assert not result.get("options")
    assert a.get("/api/cart").json()["budget"] == 200
    assert not a.get("/api/cart").json()["items"]


def test_home_fast_meal_shortcut(chat_user):
    from app.genie.planner import MEALS

    a = chat_user()
    result = send(a, "Show me meals that arrive in 30 minutes")
    assert result["status"] == "options", result
    assert result["options"]
    assert all(d["eta_minutes"] <= 30 and d["name"].split(" (")[0].casefold() in MEALS
               for d in result["options"])
    assert not a.get("/api/orders").json()["orders"]


@pytest.mark.parametrize("language", ["en", "hinglish"])
def test_search_announcement_emitted_once_per_turn(language):
    from app.genie.client import GenieClient

    messages = []
    client = GenieClient(None, [])
    client.language = language
    client.emit = lambda event, data: messages.append((event, data))
    # The second successful search is the fallback search. Tool traces remain
    # independent of the presentation text.
    client.publish("search_restaurants", {})
    client.publish("search_restaurants", {})
    assert len(messages) == 1 and messages[0][0] == "text"
    assert messages[0][1]["text"].startswith(
        "Maine nearby" if language == "hinglish" else "I checked nearby")


def test_explicit_limits_on_provider_error(chat_user, monkeypatch):
    from app.genie.intent import IntentError

    async def unavailable(text):
        raise IntentError("Model unavailable")

    a = chat_user()
    with monkeypatch.context() as patch:
        patch.setattr(conversation, "extract", unavailable)
        failed = send(a, "I am allergic to dairy. Show me dinner options.")
    assert failed["error_source"] == "model"
    assert send(a, "paneer", failed)["status"] == "blocked"


def test_inherited_limits_do_not_authorize_vague_order(chat_user):
    a = chat_user()
    first = send(a, "veg search")
    assert send(a, "order", first)["status"] == "clarify"
    assert not a.get("/api/cart").json()["items"]


def test_explicit_phrases_and_merging():
    from app.genie.restrictions import explicit, tighten

    first = tighten({}, **explicit("Jain food under ₹350, no dairy or peanuts"))
    final = tighten(first, **explicit("veg food within 30 minutes, soy nahi chahiye"))
    assert final == dict(diet="jain", max_total=350, exclude_allergens=["dairy", "peanut", "soy"])
    assert not tighten({}, **explicit("non-veg within 20 minutes"))


def test_stream_allergy_after_preview(chat_user):
    a = chat_user()
    _, first = streamed(a, "paneer")
    rows, warning = streamed(a, "I am allergic to dairy.", first)
    assert warning["status"] == "blocked"
    assert [t["tool"] for t in warning["trace"]] == ["view_cart"]
    assert "Kadai Paneer (Special) lists dairy" in warning["message"]
    assert "Checkout is blocked" in warning["message"]
    assert any(n == "cart" and d["blocked_reason"] for n, d in rows)
    _, retry = streamed(a, "preview", warning)
    assert retry["status"] == "blocked" and "dairy" in retry["message"]
    _, final = streamed(a, "Yes, place it", retry)
    assert final["status"] == "clarify" and not final["trace"]
    assert a.get("/api/cart").json()["total"] == 228
    assert not a.get("/api/orders").json()["orders"]


def test_allergy_only_empty_cart(chat_user):
    a = chat_user()
    result = send(a, "I'm allergic to milk and peanuts.")
    assert result["status"] == "cart"
    assert "exclude dairy, peanut" in result["message"]
    assert send(a, "paneer", result)["status"] == "blocked"


def test_model_other_with_exclusion(chat_user):
    a = chat_user()
    result = send(a, "Milk makes me ill", send(a, "paneer"))
    assert result["status"] == "blocked"
    assert "Kadai Paneer" in result["message"] and "dairy" in result["message"]
    assert not send(a, "yes", result)["trace"]


def pair(a):
    first = send(a, "paneer")
    second = send(a, "Add Chole Bhature as well", first)
    assert second["status"] == "preview", second
    return second


def basket(result):
    return {i["dish_id"]: i["quantity"] for i in result["cart"]["items"]}


def test_multi_checkout(chat_user):
    a = chat_user()
    two = pair(a)
    assert basket(two) == {"D0412": 1, "D0410": 1}
    assert two["cart"]["total"] == 456
    _, review = streamed(a, "preview", two)
    assert review["status"] == "preview"
    assert review["cart"] == two["cart"]
    order = send(a, "yes", review)["order"]
    assert len(order["items"]) == 2 and order["total"] == 456
    assert not a.get("/api/cart").json()["items"]


def test_multi_target_and_budget(chat_user):
    a = chat_user()
    two = pair(a)
    assert send(a, "double paneer", two)["status"] == "blocked"
    assert send(a, "add paratha")["status"] in {"blocked", "no_match"}
    assert send(a, "add elsewhere")["status"] == "blocked"
    assert send(a, "remove rice")["status"] == "clarify"
    assert a.get("/api/cart").json() == two["cart"]
    changed = send(a, "swap")
    assert basket(changed) == {"D0410": 1, "D0422": 1}
    assert basket(send(a, "remove chole", changed)) == {"D0422": 1}


def test_multi_clarification(chat_user):
    a = chat_user(1000)
    pair(a)
    ask = send(a, "two")
    assert ask["status"] == "clarify" and ask["message"].count("?") == 1
    assert "Paneer" in ask["message"] and "Chole" in ask["message"]
    result = send(a, "paneer", ask)
    assert result["status"] == "preview"
    assert {i["name"].split()[0]: i["quantity"] for i in result["cart"]["items"]} == {
        "Kadai": 2, "Chole": 1}
    assert send(a, "yes", result)["order"]["total"] == result["cart"]["total"]


def test_multi_stale_clarification(chat_user):
    a = chat_user(1000)
    pair(a)
    ask = send(a, "two")
    change = a.patch("/api/cart/items/D0412", json={"quantity": 2}).raise_for_status().json()
    assert send(a, "first", ask)["status"] == "blocked"
    assert a.get("/api/cart").json() == change


def test_multi_existing_options(chat_user):
    a = chat_user()
    first = send(a, "paneer")
    choices = send(a, "show chole", first)["options"]
    assert all(i["restaurant_id"] == "R017" and i["price"] <= 272 for i in choices)
    review = send(a, "show chole")
    assert basket(send(a, "first", review)) == {"D0410": 1, "D0412": 1}


def test_multi_exclusion_and_recovery(chat_user):
    a = chat_user()
    two = pair(a)
    blocked = send(a, "I am allergic to dairy.", two)
    assert blocked["status"] == "blocked"
    assert send(a, "preview", blocked)["status"] == "blocked"
    assert send(a, "yes")["status"] == "clarify"
    removed = send(a, "remove paneer")
    assert basket(removed) == {"D0410": 1}
    assert send(a, "preview", removed)["status"] == "preview"


def add_lines(client, *entries):
    for key, qty in entries:
        client.post("/api/cart/items", json={"dish_id": key, "quantity": qty}).raise_for_status()


def test_multi_approve_amount(chat_user):
    a = chat_user(2500)
    add_lines(a, ("D0412", 8), ("D0410", 1))
    review = send(a, "preview")
    assert review["cart"]["total"] == 2052
    assert review["next_action"] == "approve_amount"
    final = send(a, "yes", review)
    assert final["next_action"] == "confirm_order"
    assert not a.get("/api/orders").json()["orders"]
    assert len(send(a, "yes", final)["order"]["items"]) == 2


def test_multi_duplicate_names_and_stale_button(chat_user):
    a = chat_user(1000)
    add_lines(a, ("D0404", 1), ("D0405", 1))
    ask = send(a, "remove rice dish")
    assert ask["status"] == "clarify" and ask["message"].count("?") == 1
    edit = dict(text="Remove Jeera Rice", cart_edit=dict(dish_id="D0405", version=2, quantity=0))
    result = a.post("/api/genie/chat", json=edit).raise_for_status().json()
    assert basket(result) == {"D0404": 1}
    edit["cart_edit"]["dish_id"] = "D0404"
    stale = a.post("/api/genie/chat", json=edit).raise_for_status().json()
    assert stale["status"] == "blocked"
    assert basket(send(a, "cart")) == {"D0404": 1}


def test_multi_numbered_edit_and_stale_preview(chat_user):
    a = chat_user(1000)
    initial = pair(a)
    first, second = initial["cart"]["items"]
    ask = send(a, "remove", initial)
    assert f"1. {first['name']}" in ask["message"]
    assert f"2. {second['name']}" in ask["message"]
    result = send(a, "second", ask)
    assert result["cart"]["items"] == [first]
    assert result["cart"]["total"] == first["subtotal"]
    assert send(a, "yes", result)["status"] == "clarify"
    assert not a.get("/api/orders").json()["orders"]


def test_multi_button_version_and_increase(chat_user):
    a = chat_user(1000)
    cart = pair(a)["cart"]
    data = dict(text="Set quantity of Kadai Paneer (Special) to 2",
                cart_edit=dict(dish_id="D0412", version=cart["version"], quantity=2))
    result = a.post("/api/genie/chat", json=data).raise_for_status().json()
    assert result["status"] == "preview"
    assert basket(result) == {"D0412": 2, "D0411": 1}
    assert result["cart"]["total"] == 742


def test_multi_recover_by_removing_both_conflicts(chat_user):
    a = chat_user()
    pair(a)
    assert send(a, "I am allergic to dairy and gluten.")["status"] == "blocked"
    first = send(a, "remove paneer")
    assert first["cart"]["blocked_reason"]
    assert send(a, "preview")["status"] == "blocked"
    assert not send(a, "remove chole")["cart"]["items"]


def test_multi_summary_and_named_quantity(chat_user):
    a = chat_user(1000)
    pair(a)
    result = send(a, "double paneer")
    assert basket(result) == {"D0412": 2, "D0411": 1}
    summary = send(a, "show my cart", result)["message"]
    assert "Paneer" in summary and "Chole" in summary and "₹742" in summary
