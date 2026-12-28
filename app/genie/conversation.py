"""A chat turn consumes at most one server-held decision."""
import re
from types import SimpleNamespace

from .constraints import resolve
from . import cancellation, hinglish
from .restrictions import EXCLUSION, hindi_declaration, explicit, tighten
from .intent import Intent, extract, shortcut_intent
from .planner import matches, plan, rank, safe, stop, words

YES = {"yes", "yes, place it", "yes place it", "haan", "ha"}
NO = {"no", "nope", "nahi", "nahin"}


def reply(text):
    return text.casefold().strip().rstrip(".!").strip()


def show(memory, preview):
    cart = preview["cart"]
    total = cart["total"]
    step = preview["next_action"]
    memory["pending"] = dict(confirmation_id=preview["confirmation_id"],
                             next_action=step, total=total)
    prompt = (f"Approve ₹{total}? I'll ask again before placing the order."
              if step == "approve_amount" else f"Place this order for ₹{total}?")
    return dict(status="preview", message=prompt, cart=cart, delivery=preview["delivery"],
                expires_at=preview["expires_at"], next_action=step)


def merge(previous, intent, profile, cart):
    old = Intent.model_validate(previous) if previous else intent
    prior = resolve(old, profile, cart["budget"])
    context = SimpleNamespace(diet=prior.diet, allergens=prior.exclude_allergens,
                              budget=prior.max_total)
    limits = resolve(intent, context)
    times = [x for x in (intent.max_eta_minutes, old.max_eta_minutes) if x is not None]
    data = intent.model_dump()
    data.update(diet=limits.diet, exclude_allergens=limits.exclude_allergens,
                max_total=limits.max_total, max_eta_minutes=min(times, default=None))
    for field in ("min_spice", "max_spice"):
        if data[field] is None:
            data[field] = getattr(old, field)
    return Intent.model_validate(data), limits


def allergy_warning(cart, exclusions):
    conflicts = []
    for item in cart["items"]:
        overlap = sorted(set(item["allergens"]).intersection(exclusions))
        if overlap:
            labels = ", ".join(x.replace("_", " ") for x in overlap)
            conflicts.append(f"{item['name']} lists {labels}.")
    if conflicts:
        return " ".join(conflicts) + " Checkout is blocked. Remove or replace the conflicting item."


async def acknowledge(client, exclusions):
    cart = await client.call("view_cart")
    labels = ", ".join(x.replace("_", " ") for x in exclusions)
    message = f"I’ll exclude {labels} from your food options."
    warning = allergy_warning(cart, exclusions) or cart.get("blocked_reason")
    if warning:
        return dict(status="blocked", cart=cart, message=f"{message} {warning}")
    return dict(status="cart", cart=cart, message=message)


def cart_summary(cart):
    items = ", ".join(f"{x['quantity']} × {x['name']} (₹{x['subtotal']})" for x in cart["items"])
    return f"{items}. Total ₹{cart['total']}." if items else "Your cart is empty."


def remember_line(memory, cart, dish_id, request):
    # A milder swap on one line must not change another line's spice range.
    active = {item["dish_id"] for item in cart["items"]}
    previous = memory.get("line_limits", {})
    memory["line_limits"] = {k: v for k, v in previous.items() if k in active}
    memory["line_limits"][dish_id] = request.model_dump()


async def review(client, memory, cart):
    preview = await client.call("preview_order")
    if preview["cart"]["version"] != cart["version"]:
        return stop("blocked", "Your cart changed. Please review it again.")
    return show(memory, preview)


def ask_line(memory, cart, intent, candidates):
    memory["edit_choice"] = dict(version=cart["version"], intent=intent.model_dump(),
                                 items=candidates)
    names = ", ".join(f"{i}. {x['name']} (₹{x['unit_price']} each)"
                      for i, x in enumerate(candidates, 1))
    return stop("clarify", f"{names}. Which item should I change?")


async def edit(client, profile, memory, intent, *, dish_id=None, version=None, button_text=None):
    cart = await client.call("view_cart")
    if version is not None and cart["version"] != version:
        return stop("blocked", "Your cart changed. Please review it again.")
    lines = cart["items"]
    if not lines:
        return stop("clarify", "Which dish would you like to add?")
    if intent.restaurant and words(intent.restaurant) != words(cart["restaurant_name"]):
        return stop("blocked", "That restaurant does not match your cart.")
    if intent.action == "preview":
        warning = allergy_warning(cart, intent.exclude_allergens) or cart.get("blocked_reason")
        if warning:
            return dict(status="blocked", cart=cart, message=warning)
        if intent.max_eta_minutes and (cart["eta_minutes"] or 0) > intent.max_eta_minutes:
            return stop("blocked", "Your cart exceeds the requested delivery time.")
        if len(lines) > 1:
            return await review(client, memory, cart)

    target = intent.target or (intent.dish if intent.action != "replace" else None)
    if dish_id:
        candidates = [x for x in lines if x["dish_id"] == dish_id]
    else:
        candidates = [x for x in lines if matches(x["name"], target)]
    if not candidates:
        return stop("clarify", "I couldn't find that item. Which cart item did you mean?")
    if len(candidates) > 1:
        return ask_line(memory, cart, intent, candidates)
    line = candidates[0]
    if button_text is not None:
        expected = (f"Remove {line['name']}" if intent.action == "remove" else
                    f"Set quantity of {line['name']} to {intent.quantity}")
        if button_text != expected:
            return stop("blocked", "Cart action changed. Please refresh your cart.")
    args = dict(dish_id=line["dish_id"], expected_version=cart["version"])
    if intent.action == "remove":
        updated = await client.call("remove_item", **args)
        memory.get("line_limits", {}).pop(line["dish_id"], None)
        message = f"Removed {line['name']}."
        if updated.get("blocked_reason"):
            message += " Checkout is still blocked. " + updated["blocked_reason"]
        return dict(status="cart", message=message, cart=updated)

    previous = memory.get("line_limits", {}).get(line["dish_id"])
    request, limits = merge(previous, intent, profile, cart)
    available = limits.max_total - (cart["total"] - line["subtotal"])
    # Retain tighter restrictions even if this proposed edit fails.
    remember_line(memory, cart, line["dish_id"], request)
    menu = await client.call("get_menu", restaurant_id=cart["restaurant_id"])
    current = next((d for d in menu["dishes"] if d["id"] == line["dish_id"]), None)
    if not current or not menu["is_open"]:
        return stop("blocked", "This dish is no longer available.")
    quantity = line["quantity"]
    if intent.action == "set_quantity":
        if intent.quantity is None:
            return stop("clarify", "How many portions would you like?")
        quantity = intent.quantity
    request = request.model_copy(update={"quantity": quantity})
    if intent.action == "replace":
        if not intent.dish and not intent.less_spicy:
            return stop("clarify", "What would you like instead?")
        if intent.less_spicy:
            ceiling = min(current["spice_level"] - 1,
                          request.max_spice if request.max_spice is not None else 5)
            if ceiling < 0:
                return stop("no_match", "This dish is already at the lowest spice level.")
            request = request.model_copy(update={"min_spice": None, "max_spice": ceiling})
        choices = [d for d in menu["dishes"] if d["id"] != line["dish_id"]
                   and d["price"] * quantity <= available
                   and matches(d["name"], intent.dish) and safe(d, request, limits)]
        if not choices:
            return stop("no_match", "No suitable replacement. Your cart is unchanged.")
        best = min(choices, key=rank)
        cart = await client.call("replace_item", **args, new_dish_id=best["id"])
    else:
        if current["price"] * quantity > available or not safe(current, request, limits):
            return stop("blocked", f"That would exceed ₹{limits.max_total} or conflict with "
                        "your restrictions. Your cart is unchanged.")
        if intent.action == "set_quantity":
            cart = await client.call("set_quantity", **args, quantity=quantity)
    chosen_id = best["id"] if intent.action == "replace" else line["dish_id"]
    remember_line(memory, cart, chosen_id, request)
    return await review(client, memory, cart)


# Accept only complete selections. A choice with extra requirements needs
# full intent parsing, and selecting a dish never means approving checkout.
ORDINALS = (
    ("1", "1st", "first", "pehla", "pahla", "pehli", "पहला"),
    ("2", "2nd", "second", "dusra", "doosra", "dusri", "दूसरा"),
    ("3", "3rd", "third", "teesra", "tisra", "teesri", "तीसरा"),
)


def selection(answer):
    match = re.fullmatch(
        r"(?:(?:please |order |choose |select |the |option |number )*)"
        r"(\w+)(?: one| option| wala| wali| वाला)?"
        r"(?: order kar do| order kardo| kar do| please| ऑर्डर कर दो)?", answer)
    if match:
        return next((n for n, group in enumerate(ORDINALS) if match[1] in group), None)
    return None


async def select_dish(client, profile, memory, suggestions, index):
    if not suggestions:
        return stop("clarify", "Which dish would you like? Please request fresh options.")
    if index >= len(suggestions["items"]):
        memory["suggestions"] = suggestions
        return {**stop("options", "Which of these options do you mean?"),
                "options": suggestions["items"]}
    chosen = suggestions["items"][index]
    intent = Intent.model_validate(suggestions["intent"])
    cart = await client.call("view_cart")
    if (cart["version"] != suggestions["version"] or
            (cart["items"] and cart["restaurant_id"] != chosen["restaurant_id"])):
        return stop("blocked", "Please review your cart before choosing a dish.")
    limits = resolve(intent, profile, cart["budget"])
    menu = await client.call("get_menu", restaurant_id=chosen["restaurant_id"])
    dish = next((d for d in menu["dishes"] if d["id"] == chosen["id"]), None)
    if (not menu["is_open"] or not dish or not safe(dish, intent, limits)
            or cart["total"] + dish["price"] * (intent.quantity or 1) > limits.max_total
            or any(dish[k] != chosen[k] for k in ("name", "price", "allergens", "spice_level"))):
        return stop("blocked", "That option changed or is unavailable. Please search again.")
    updated = await client.call("add_to_cart", dish_id=dish["id"], quantity=intent.quantity or 1,
                                expected_version=cart["version"], max_total=limits.max_total)
    remember_line(memory, updated, dish["id"], intent)
    return await review(client, memory, updated)


def history_request(text):
    """Recognize complete phrases only. Never discard extra instructions on a reorder."""
    text = " ".join(text.rstrip("?").split()).removeprefix("please ").removesuffix(" please")
    phrase, _, restaurant = text.partition(" from ")
    if phrase in {"what did i order last time", "show my last order", "my last order",
                  "what was my last order", "pichla order dikhao"}:
        return "last", False, restaurant
    if phrase in {"what is my usual", "what's my usual", "show my usual", "my usual",
                  "suggest something based on my past orders", "mera usual kya hai"}:
        return "usual", False, restaurant
    if phrase in {"repeat my previous order", "repeat my last order", "reorder my last order",
                  "order the same as last time", "pichla order repeat karo", "same as last time"}:
        return "last", True, restaurant
    if phrase in {"order my usual", "get me my usual", "reorder my usual",
                  "mera usual order kar do", "mera usual order kardo"}:
        return "usual", True, restaurant
    return None


async def recall_meal(client, memory, request):
    mode, reorder, restaurant = request
    args = {"mode": mode}
    if restaurant:
        args["restaurant"] = restaurant
    meal = (await client.call("get_order_memory", **args))["meal"]
    if not meal:
        where = " from that restaurant" if restaurant else ""
        return stop("clarify", f"No delivered orders{where} yet. What would you like to try?")
    lines = ", ".join(f"{x['quantity']} × {x['name']}" for x in meal["items"])
    count = meal["occurrences"]
    if mode == "usual" and count > 1:
        label = f"Your usual ({count} deliveries)"
    elif mode == "usual":
        label = "No repeat yet. Your last delivery"
    else:
        label = "Your last delivery"
    description = (f"{label} was {lines} from {meal['restaurant_name']} "
                   f"for ₹{meal['previous_total']}.")
    if not reorder or (mode == "usual" and count == 1):
        suffix = f" from {meal['restaurant_name']}" if restaurant else ""
        command = "Repeat my last order" if mode == "last" or count == 1 else "Order my usual"
        return stop("history", f'{description} Say “{command}{suffix}” for a current preview.')
    cart = await client.call("view_cart")
    if cart["items"]:
        return stop("clarify", "Your cart already has items. Would you like to review it?")
    updated = await client.call("repeat_to_cart", order_id=meal["order_id"],
                                expected_version=cart["version"])
    memory.pop("line_limits", None)
    preview = await client.call("preview_order")
    if updated["version"] != preview["cart"]["version"]:
        return stop("blocked", "Your cart changed. Please review it again.")
    result = show(memory, preview)
    if meal["previous_total"] != updated["total"]:
        result["message"] = f"Previous total ₹{meal['previous_total']}. " + result["message"]
    return result


async def respond(client, profile, memory, text, pending, persist, button=None):
    answer = hinglish.canonical(reply(text))
    suggestions = memory.pop("suggestions", None)
    choice = memory.pop("edit_choice", None)
    cancel_choice = memory.pop("cancel_choice", None)
    if button is not None:
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action="set_quantity" if button.quantity else "remove",
                      quantity=button.quantity or None, exclude_allergens=[], less_spicy=False)
        fields.update(memory.get("safety", {}))
        return await edit(client, profile, memory, Intent(**fields), dish_id=button.dish_id,
                          version=button.version, button_text=text)
    if answer == "reset chat restrictions":
        await persist({})
        memory.pop("line_limits", None)
        return stop("clarify", "Chat restrictions cleared. Saved preferences still apply. "
                    "What would you like?")

    # Keep restrictions independent of suggestions, cart edits and preview IDs.
    prior = memory.get("safety", {})
    stated = explicit(text)
    safety = tighten(prior, **stated)
    if safety != prior:
        await persist(safety)
    # A standalone declaration is never a purchase, even if extraction is unavailable.
    declaration = re.sub(r"^(?:i am|i['’]m|i have an|please) ", "", " ".join(answer.split()))
    if (EXCLUSION.fullmatch(declaration) or hindi_declaration(declaration)) and safety.get("exclude_allergens"):
        if "unknown" in safety["exclude_allergens"]:
            return stop("blocked", "I can't verify an exclusion against the catalogue. "
                        "With an empty cart, type ‘reset chat restrictions’ to start over.")
        return await acknowledge(client, safety["exclude_allergens"])
    # Keep cancellation confirmations distinct from checkout confirmations.
    is_cancel = pending and pending.get("next_action") == "confirm_cancel"
    if answer in cancellation.CANCEL_YES or (is_cancel and answer in YES):
        if is_cancel and answer in cancellation.CANCEL_YES | cancellation.PLAIN_YES:
            return await cancellation.confirm(client, pending)
        return stop("clarify", "No matching cancellation confirmation. "
                    "Request cancellation again.")
    if answer in cancellation.CANCEL_NO or (is_cancel and answer in NO):
        return stop("declined", "No cancellation made. Your order is unchanged.")
    cancel_request = cancellation.request(answer)
    if cancel_request:
        latest, oid, restaurant = cancel_request.groups()
        return await cancellation.begin(client, memory, latest=bool(latest),
                                        oid=oid, restaurant=restaurant)
    request = history_request(answer)
    if request:
        return await recall_meal(client, memory, request)
    if re.search(r"\b(usual|repeat my (?:last|previous) order|reorder my last order)\b", answer):
        return stop("clarify", "I can't safely apply those changes to a past order. "
                    "What dish and restrictions should I search for instead?")
    index = selection(answer)
    if cancel_choice and safety == prior:
        if answer.isdecimal() and len(answer) <= 3:
            index = int(answer) - 1
        if index is not None:
            return await cancellation.choose(client, memory, cancel_choice, index)
    if choice and safety == prior and answer not in YES | NO:
        items = choice["items"]
        if answer.isdecimal() and len(answer) <= 3:
            index = int(answer) - 1
        if index is not None:
            selected = items[index:index + 1] if 0 <= index < len(items) else []
        else:
            selected = [x for x in items if matches(x["name"], answer.removeprefix("the "))]
        if len(selected) == 1:
            return await edit(client, profile, memory, Intent.model_validate(choice["intent"]),
                              dish_id=selected[0]["dish_id"], version=choice["version"])
        if selected or index is not None:
            memory["edit_choice"] = choice
            return stop("clarify", "Which numbered cart item do you mean?")
    if index is not None:
        return await select_dish(client, profile, memory, suggestions, index)
    if answer in YES:
        if not pending:
            return stop("clarify", "No active preview. Would you like to review your cart?")
        result = await client.confirm_preview(pending)
        if pending["next_action"] == "approve_amount":
            return show(memory, result)
        memory.pop("line_limits", None)
        memory["order_id"] = result["order_id"]
        return dict(status="placed", message="Simulated order placed.", order=result)
    if answer in NO:
        return stop("declined", "No order placed. Your cart is unchanged.")
    if answer in {"cart", "view cart", "what's my total?", "what's my total", "show my cart"}:
        cart = await client.call("view_cart")
        return dict(status="cart", cart=cart, message=cart_summary(cart))
    if answer in {"preview", "preview order", "show preview", "track", "track my order"}:
        command = "track" if answer.startswith("track") else "preview"
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action=command, exclude_allergens=[], less_spicy=False)
        intent = Intent(**fields)
    elif edit_fields := hinglish.exact_edit(answer):
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(exclude_allergens=[], less_spicy=False)
        intent = Intent(**(fields | edit_fields))
    elif shortcut := shortcut_intent(text):
        intent = shortcut
    else:
        extraction = await extract(text)
        client.usage = {key: getattr(extraction, key, None)
                        for key in ("model", "prompt_tokens", "completion_tokens")}
        intent = extraction.intent
    combined = tighten(safety, diet=intent.diet, max_total=intent.max_total,
                       exclude_allergens=intent.exclude_allergens)
    if combined != safety:
        await persist(combined)
    if intent.action == "cancel":
        # A model classification may start a review. It cannot execute cancellation
        # or supply an ID. Specific IDs are accepted only from explicit user text.
        ids = re.findall(rf"\b{cancellation.ID}\b", answer)
        if len(ids) > 1 or intent.dish or intent.target:
            return stop("clarify", "Which order ID or restaurant do you want to cancel?")
        return await cancellation.begin(
            client, memory, oid=ids[0] if ids else None, restaurant=intent.restaurant,
            latest=bool(re.search(r"\b(latest|last|most recent)\b", answer)))
    if "unknown" in combined.get("exclude_allergens", []) and intent.action not in {
            "remove", "view_cart", "track"}:
        return stop("blocked", "I can't verify an exclusion against the catalogue. "
                    "With an empty cart, type ‘reset chat restrictions’ to start over.")
    if intent.action in {"other", "clarify", "reply"} and (
            intent.exclude_allergens or stated["exclude_allergens"]):
        return await acknowledge(client, combined["exclude_allergens"])
    # Inherited filters alone must never turn a vague order into an add.
    if intent.action == "order" and not any((
            intent.dish, intent.cuisine, intent.restaurant, intent.diet, intent.max_total,
            intent.exclude_allergens, intent.max_eta_minutes, intent.min_spice is not None,
            intent.max_spice is not None, stated["diet"], stated["max_total"],
            stated["exclude_allergens"])):
        return stop("clarify", "What dish or cuisine would you like?")
    intent = intent.model_copy(update=combined)
    action = intent.action
    if action == "track":
        if not memory.get("order_id"):
            return stop("blocked", "No order has been placed in this chat.")
        order = await client.call("track_order", order_id=memory["order_id"])
        return dict(status="tracking", message=order["status"], order=order)
    if action == "reply":
        return stop("clarify", "Please request a fresh preview to confirm.")
    if action == "view_cart":
        cart = await client.call("view_cart")
        return dict(status="cart", cart=cart, message=cart_summary(cart))
    if action in {"set_quantity", "replace", "remove", "preview"}:
        return await edit(client, profile, memory, intent)
    state = await plan(client, profile, intent)
    if state["status"] == "preview":
        remember_line(memory, state["preview"]["cart"], state["options"][0]["id"], intent)
        return show(memory, state["preview"])
    if state.get("options"):
        memory["suggestions"] = dict(items=state["options"], intent=intent.model_dump(),
                                     version=state["cart"]["version"])
    return {k: state[k] for k in ("status", "message", "options", "cart") if k in state}
