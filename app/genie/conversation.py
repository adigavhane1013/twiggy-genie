"""A chat turn consumes at most one server-held decision."""
from types import SimpleNamespace

from .constraints import resolve
from .intent import Intent, extract
from .planner import matches, plan, rank, safe, stop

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


async def edit(client, profile, memory, intent):
    cart = await client.call("view_cart")
    lines = cart["items"]
    if not lines:
        return stop("clarify", "Which dish would you like to add?")
    if len(lines) != 1:
        return stop("clarify", "Please review the multiple items in your cart before editing.")
    line = lines[0]
    args = dict(dish_id=line["dish_id"], expected_version=cart["version"])
    target = intent.target or (intent.dish if intent.action != "replace" else None)
    if target and not matches(line["name"], target):
        return stop("clarify", f"Did you mean {line['name']}?")
    if intent.action == "remove":
        updated = await client.call("remove_item", **args)
        memory.pop("constraints", None)
        return dict(status="cart", message="Removed the item.", cart=updated)

    request, limits = merge(memory.get("constraints"), intent, profile, cart)
    # Retain tighter restrictions even if this proposed edit fails.
    memory["constraints"] = request.model_dump()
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
                   and matches(d["name"], intent.dish) and safe(d, request, limits)]
        if not choices:
            return stop("no_match", "No suitable replacement. Your cart is unchanged.")
        best = min(choices, key=rank)
        cart = await client.call("replace_item", **args, new_dish_id=best["id"])
    else:
        if not safe(current, request, limits):
            return stop("blocked", f"That would exceed ₹{limits.max_total} or conflict with "
                        "your restrictions. Your cart is unchanged.")
        if intent.action == "set_quantity":
            cart = await client.call("set_quantity", **args, quantity=quantity)
    memory["constraints"] = request.model_dump()
    preview = await client.call("preview_order")
    if preview["cart"]["version"] != cart["version"]:
        return stop("blocked", "Your cart changed. Please review it again.")
    return show(memory, preview)


async def respond(client, profile, memory, text, pending):
    answer = reply(text)
    if answer in YES:
        if not pending:
            return stop("clarify", "No active preview. Would you like to review your cart?")
        result = await client.confirm_preview(pending)
        if pending["next_action"] == "approve_amount":
            return show(memory, result)
        memory.clear()
        memory["order_id"] = result["order_id"]
        return dict(status="placed", message="Simulated order placed.", order=result)
    if answer in NO:
        return stop("declined", "No order placed. Your cart is unchanged.")
    if answer in {"cart", "view cart", "what's my total?", "what's my total", "show my cart"}:
        cart = await client.call("view_cart")
        return dict(status="cart", cart=cart, message=f"Your cart total is ₹{cart['total']}.")
    if answer in {"preview", "preview order", "show preview", "track", "track my order"}:
        command = "track" if answer.startswith("track") else "preview"
        fields = dict.fromkeys(Intent.model_fields)
        fields.update(action=command, exclude_allergens=[], less_spicy=False)
        intent = Intent(**fields)
    else:
        intent = (await extract(text)).intent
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
        return dict(status="cart", cart=cart, message=f"Your cart total is ₹{cart['total']}.")
    if action in {"set_quantity", "replace", "remove", "preview"}:
        return await edit(client, profile, memory, intent)
    state = await plan(client, profile, intent)
    if state["status"] == "preview":
        memory["constraints"] = intent.model_dump()
        return show(memory, state["preview"])
    return {k: state[k] for k in ("status", "message", "options", "cart") if k in state}
