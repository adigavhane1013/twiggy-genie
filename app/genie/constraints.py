"""Merge parsed restrictions with trusted account data before planning."""
from dataclasses import dataclass

from ..diet import ALLERGENS, DIETS, normalize_allergens
from .intent import Intent


@dataclass(frozen=True)
class Limits:
    diet: str
    exclude_allergens: list[str]
    max_total: int


def resolve(intent: Intent, profile, cart_budget: int | None = None) -> Limits:
    excluded = normalize_allergens([*profile.allergens, *intent.exclude_allergens])
    if excluded - ALLERGENS:
        raise ValueError("Cannot verify all requested exclusions against this catalogue.")
    diet = profile.diet
    requested = intent.diet
    if requested and (requested == "jain" or DIETS[requested] < DIETS[diet]):
        diet = requested
    caps = (profile.budget, cart_budget, intent.max_total)
    return Limits(diet, sorted(excluded), min(x for x in caps if x is not None))


def question(intent: Intent, cart_items: list[dict]) -> str | None:
    if intent.action == "clarify":
        return "What dish or cuisine would you like?"
    if intent.action in {"set_quantity", "replace", "remove"}:
        if not cart_items:
            return "Which dish would you like to add?"
        if not intent.target and len(cart_items) != 1:
            return "Which cart item should I change?"
        if intent.action == "set_quantity" and intent.quantity is None:
            return "How many portions would you like?"
    return None
