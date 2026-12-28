"""Single-turn planning. Graph writes end at a preview, never at checkout."""
import re
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..diet import DIETS
from .client import GenieClient, ToolError
from .constraints import Limits, question, resolve
from .intent import Intent


class State(TypedDict, total=False):
    intent: Intent
    cart: dict
    limits: Limits
    per_portion: int
    restaurants: list[dict]
    fallback: str
    options: list[dict]
    preview: dict
    status: str
    message: str


def words(value):
    return re.findall(r"\w+", (value or "").casefold())


# Only short-circuit obvious conflicts. All other requests still use menu labels.
INGREDIENTS = {
    "shellfish": {"prawn", "prawns", "shrimp", "crab", "lobster"},
    "dairy": {"paneer", "milk", "cheese", "yogurt", "curd"},
    "egg": {"egg", "eggs"},
    "peanut": {"peanut", "peanuts", "groundnut", "groundnuts"},
    "soy": {"soy", "soya", "tofu"},
}


def matches(name, requested):
    if not requested:
        return True
    tokens = words(requested)
    if not tokens:
        return False
    available = set(words(name))
    return all(t in available or t.removesuffix("s") in available for t in tokens)


def safe(dish, intent, limits):
    eta = dish["eta_minutes"]
    return (
        dish["veg_type"] in DIETS[limits.diet]
        and (limits.diet != "jain" or dish["jain_friendly"])
        and not set(dish["allergens"]).intersection(limits.exclude_allergens)
        and dish["price"] * (intent.quantity or 1) <= limits.max_total
        and eta is not None
        and (intent.max_eta_minutes is None or eta <= intent.max_eta_minutes)
        and (intent.min_spice is None or dish["spice_level"] >= intent.min_spice)
        and (intent.max_spice is None or dish["spice_level"] <= intent.max_spice)
    )


def rank(dish):
    return (-dish["rating"], dish["eta_minutes"], dish["price"], dish["id"])


# Catalogue v1 names, excluding desserts and snack-only dishes. Light is a
# browsing preference based on dish names, not a nutritional or health claim.
LIGHT_MEALS = frozenset({
    "idli sambar", "lemon rice", "millet khichdi", "paneer tikka salad",
    "quinoa salad", "rava upma", "sprouts chaat", "grilled chicken bowl",
})
MEALS = LIGHT_MEALS | {
    "aloo paratha", "butter chicken", "chettinad chicken", "chicken kathi roll",
    "chilli paneer", "chole bhature", "crab masala", "dal makhani", "egg biryani",
    "egg fried rice", "fish fry", "hyderabadi chicken biryani", "jeera rice",
    "kadai paneer", "kung pao chicken", "masala dosa", "mutton biryani",
    "mysore masala dosa", "paneer biryani", "paneer butter masala", "pav bhaji",
    "prawn curry", "rogan josh", "schezwan fried rice", "veg dum biryani",
    "veg hakka noodles", "veg manchurian", "veg thali",
}


def meal_preference(intent):
    if intent.action == "search" and not (intent.dish or intent.cuisine or intent.restaurant):
        preference = (intent.preference or "").casefold().strip()
        if preference in {"meal", "light"}:
            return preference
    return None


def matches_meal(name, preference):
    if preference is None:
        return True
    base = name.split(" (", 1)[0].casefold().strip()
    return base in (LIGHT_MEALS if preference == "light" else MEALS)


def stop(status, message):
    return {"status": status, "message": message}


def build_graph(client: GenieClient, profile):
    async def inspect_cart(state: State):
        intent = state["intent"]
        cart = await client.call("view_cart")
        query = question(intent, cart["items"])
        if query:
            return stop("clarify", query)
        if intent.action == "view_cart":
            return {"cart": cart, "status": "cart"}
        if intent.action not in {"order", "search"}:
            return stop("unsupported", "This preview demo handles new orders and searches.")
        if not any((intent.dish, intent.restaurant, intent.cuisine, intent.diet,
                    intent.max_total, intent.min_spice is not None, intent.max_spice is not None,
                    intent.max_eta_minutes, intent.exclude_allergens, meal_preference(intent))):
            return stop("clarify", "What dish or cuisine would you like?")
        if cart["items"]:
            restaurant = cart["restaurant_name"]
            if intent.restaurant and words(intent.restaurant) != words(restaurant):
                return stop("blocked", f"Your cart is from {restaurant}. "
                            "Clear it before changing restaurants.")
            if cart.get("blocked_reason"):
                return stop("blocked", cart["blocked_reason"])
            if intent.action == "order" and not intent.dish:
                return stop("clarify", f"Which dish from {restaurant} should I add?")
        try:
            limits = resolve(intent, profile, cart["budget"])
        except ValueError as exc:
            return stop("blocked", str(exc))
        meat = {"chicken", "mutton", "fish", "lamb", "beef", "pork"} | INGREDIENTS["shellfish"]
        if limits.diet != "nonveg" and meat.intersection(words(intent.dish)):
            return stop("blocked", "That dish conflicts with your diet. Would you like an alternative?")
        for allergen in limits.exclude_allergens:
            if INGREDIENTS.get(allergen, set()).intersection(words(intent.dish)):
                return stop("blocked", f"That dish conflicts with your {allergen} exclusion. "
                            "Would you like an alternative?")
        remaining = limits.max_total - cart.get("total", 0)
        per_portion = remaining // (intent.quantity or 1)
        if per_portion < 1:
            return stop("no_match", "The requested portions cannot fit your remaining budget.")
        return {"limits": limits, "cart": cart, "per_portion": per_portion}

    async def discover(state: State):
        i, limits = state["intent"], state["limits"]
        cuisine = i.cuisine
        if words(cuisine) == ["dessert"] or (not cuisine and words(i.dish) in (["dessert"], ["desserts"])):
            cuisine = "Desserts"
        # In the seeded catalogue every biryani belongs to this cuisine.
        if not cuisine and "biryani" in words(i.dish):
            cuisine = "Biryani"
        filters = dict(
            open_only=True,
            max_price=state["per_portion"],
            veg_only=limits.diet in {"veg", "jain"}, max_eta_minutes=i.max_eta_minutes,
        )
        rows = await client.call("search_restaurants", cuisine=cuisine, **filters)
        choices = [r for r in rows["restaurants"] if r["is_open"] and
                   (not i.restaurant or words(r["name"]) == words(i.restaurant))]
        cart = state["cart"]
        if cart["items"]:
            choices = [r for r in choices if r["id"] == cart["restaurant_id"]]
            if not choices:
                return stop("no_match", f"No matching dishes at {cart['restaurant_name']} "
                            f"within ₹{state['per_portion']} per portion. Your cart is unchanged.")
        if not choices and not i.restaurant and not cart["items"]:
            # Keep the budget, portion count, diet, allergies, spice and ETA.
            # A different category can only produce a list for explicit selection.
            fallback = None
            if (words(cuisine) == ["biryani"] and "chicken" in words(i.dish)
                    and limits.diet == "nonveg"):
                fallback = "chicken biryani"
            elif (words(cuisine) == ["desserts"] and
                  words(i.dish) in ([], ["dessert"], ["desserts"])):
                fallback = "desserts"
            if fallback:
                other = await client.call("search_restaurants", cuisine=None, **filters)
                candidates = [r for r in other["restaurants"] if r["is_open"]]
                if fallback == "desserts":
                    candidates = [r for r in candidates if r["cuisine"] == "Street Food"]
                else:
                    preferred = ("Chinese", "Street Food", "North Indian", "South Indian", "Healthy")
                    candidates = [r for r in candidates if r["cuisine"] in preferred]
                # Inspect one highly rated restaurant per cuisine first.
                first = {}
                for r in candidates:
                    first.setdefault(r["cuisine"], r)
                return {"restaurants": list(first.values()), "fallback": fallback}
        if not choices:
            if cuisine and not i.restaurant:
                return stop("no_match", f"No open {cuisine} restaurant matched your filters "
                            f"within ₹{limits.max_total}. Would you like another cuisine?")
            cap = limits.max_total // (i.quantity or 1)
            return stop("no_match", f"No open restaurant matched all filters at ₹{cap} or less "
                        f"per portion (₹{limits.max_total} total budget). Would you like another option?")
        return {"restaurants": choices}

    async def choose(state: State):
        i, limits = state["intent"], state["limits"]
        preference = meal_preference(i)
        exact, alternatives = [], []
        fallback = state.get("fallback")
        matched_menus = 0
        for r in state["restaurants"]:
            menu = await client.call(
                "get_menu", restaurant_id=r["id"], jain_only=limits.diet == "jain",
                veg_type="veg" if limits.diet in {"veg", "jain"} else None,
                max_price=state["per_portion"], max_eta_minutes=i.max_eta_minutes,
                min_spice=i.min_spice or 0, max_spice=5 if i.max_spice is None else i.max_spice,
                exclude_allergens=limits.exclude_allergens,
            )
            if not menu["is_open"]:
                continue
            before = len(exact)
            for dish in menu["dishes"]:
                if not safe(dish, i, limits) or not matches_meal(dish["name"], preference):
                    continue
                item = dict(dish, restaurant_id=r["id"], restaurant_name=r["name"],
                            requested_quantity=i.quantity or 1)
                if fallback:
                    if fallback == "desserts" or "chicken" in words(dish["name"]):
                        alternatives.append(item)
                    continue
                dessert = r["cuisine"] == "Desserts" and words(i.dish) in (["dessert"], ["desserts"])
                if dessert or matches(dish["name"], i.dish):
                    exact.append(item)
                else:
                    alternatives.append(item)
            matched_menus += len(exact) > before
            if matched_menus >= 3:
                break
        if fallback:
            prefix = f"No matching {fallback} within ₹{limits.max_total} in {profile.city}."
            label = "street food snacks" if fallback == "desserts" else "other chicken dishes"
            options, seen = [], set()
            for item in sorted(alternatives, key=rank):
                base = item["name"].split(" (")[0].casefold()
                if base not in seen:
                    options.append(item)
                    seen.add(base)
                if len(options) == 3:
                    break
            if not options:
                return stop("no_match", prefix + " Would you like to try another cuisine?")
            quantity = i.quantity or 1
            note = f" Each option is for {quantity} portions." if quantity > 1 else ""
            return {**stop("no_match", f"{prefix} Would you like one of these {label} instead?" + note),
                    "options": options}
        if not exact:
            if preference:
                label = "light meal" if preference == "light" else "meal"
                return stop("no_match", f"No matching {label} meets your restrictions. "
                            "Would you like another option?")
            return {**stop("no_match", "No matching dish meets your restrictions."),
                    "options": sorted(alternatives, key=rank)[:3]}
        options = sorted(exact, key=rank)[:3]
        # "Light" is subjective. For a purchase request, prefer common light
        # meals only if there is a safe match. Browsing still returns options.
        if (i.action == "order" and not i.dish and not i.less_spicy
                and words(i.preference) in (["light"], ["light", "lunch"], ["light", "meal"])):
            light = [d for d in exact if {"sprouts", "idli", "upma", "salad", "khichdi"}
                     .intersection(words(d["name"]))]
            if light:
                return {"options": sorted(light, key=rank)[:3]}
        if i.action == "search" or i.preference or i.less_spicy:
            return {**stop("options", "Which of these options would you prefer?"), "options": options}
        return {"options": options}

    async def prepare(state: State):
        cart = await client.call(
            "add_to_cart", dish_id=state["options"][0]["id"], quantity=state["intent"].quantity or 1,
            max_total=state["limits"].max_total, expected_version=state["cart"]["version"],
        )
        preview = await client.call("preview_order")
        if preview["cart"]["version"] != cart["version"]:
            return stop("blocked", "Cart changed. Please review it again.")
        total = cart["total"]
        prompt = (f"Approve the amount of INR {total}?" if preview["next_action"] == "approve_amount"
                  else f"Place this order for INR {total}?")
        return {"status": "preview", "message": prompt, "cart": cart, "preview": preview}

    graph = StateGraph(State)
    graph.add_node("inspect_cart", inspect_cart)
    graph.add_node("discover", discover)
    graph.add_node("choose", choose)
    graph.add_node("prepare", prepare)
    graph.add_edge(START, "inspect_cart")
    for source, target in (("inspect_cart", "discover"), ("discover", "choose"), ("choose", "prepare")):
        graph.add_conditional_edges(source, lambda s: "status" in s, {True: END, False: target})
    graph.add_edge("prepare", END)
    return graph.compile()


async def plan(client: GenieClient, profile, intent: Intent):
    try:
        return await build_graph(client, profile).ainvoke({"intent": intent})
    except ToolError as exc:
        return stop("blocked", str(exc))
