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
    restaurants: list[dict]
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
                    intent.max_eta_minutes, intent.exclude_allergens)):
            return stop("clarify", "What dish or cuisine would you like?")
        if cart["items"] and intent.action == "order":
            return stop("clarify", "Your cart already has items. Would you like to edit it?")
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
        if limits.max_total < (intent.quantity or 1):
            return stop("no_match", "The requested portions cannot fit your budget.")
        return {"limits": limits, "cart": cart}

    async def discover(state: State):
        i, limits = state["intent"], state["limits"]
        cuisine = i.cuisine
        if words(cuisine) == ["dessert"] or (not cuisine and words(i.dish) in (["dessert"], ["desserts"])):
            cuisine = "Desserts"
        rows = await client.call(
            "search_restaurants", cuisine=cuisine, open_only=True,
            max_price=limits.max_total // (i.quantity or 1),
            veg_only=limits.diet in {"veg", "jain"}, max_eta_minutes=i.max_eta_minutes,
        )
        choices = [r for r in rows["restaurants"] if r["is_open"] and
                   (not i.restaurant or words(r["name"]) == words(i.restaurant))]
        if not choices:
            cap = limits.max_total // (i.quantity or 1)
            return stop("no_match", f"No open restaurant matched all filters at ₹{cap} or less "
                        f"per portion (₹{limits.max_total} total budget). Would you like another option?")
        return {"restaurants": choices}

    async def choose(state: State):
        i, limits = state["intent"], state["limits"]
        exact, alternatives = [], []
        matched_menus = 0
        for r in state["restaurants"]:
            menu = await client.call(
                "get_menu", restaurant_id=r["id"], jain_only=limits.diet == "jain",
                veg_type="veg" if limits.diet in {"veg", "jain"} else None,
                max_price=limits.max_total // (i.quantity or 1), max_eta_minutes=i.max_eta_minutes,
                min_spice=i.min_spice or 0, max_spice=5 if i.max_spice is None else i.max_spice,
                exclude_allergens=limits.exclude_allergens,
            )
            if not menu["is_open"]:
                continue
            before = len(exact)
            for dish in menu["dishes"]:
                if not safe(dish, i, limits):
                    continue
                item = dict(dish, restaurant_id=r["id"], restaurant_name=r["name"])
                dessert = r["cuisine"] == "Desserts" and words(i.dish) in (["dessert"], ["desserts"])
                if dessert or matches(dish["name"], i.dish):
                    exact.append(item)
                else:
                    alternatives.append(item)
            matched_menus += len(exact) > before
            if matched_menus >= 3:
                break
        if not exact:
            return {**stop("no_match", "No matching dish meets your restrictions."),
                    "options": sorted(alternatives, key=rank)[:3]}
        options = sorted(exact, key=rank)[:3]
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
