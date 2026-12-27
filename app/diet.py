"""Shared checks against the dietary and allergen labels in Twiggy v1."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .auth import Preferences
    from .models import Dish

DIETS = {
    "veg": {"veg"},
    "jain": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}
ALLERGENS = {"peanut", "tree_nut", "dairy", "egg", "soy", "gluten", "shellfish"}
ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "tree_nuts": "tree_nut", "eggs": "egg", "milk": "dairy",
    "soya": "soy", "soybean": "soy", "soybeans": "soy",
    "moongfali": "peanut", "mungfali": "peanut", "moongphali": "peanut",
    "doodh": "dairy", "dudh": "dairy", "anda": "egg", "ande": "egg",
}


def normalize_allergens(labels: list[str]) -> set[str]:
    """Keep unknown labels so the caller can stop instead of silently ignoring them."""
    names = {s.strip().casefold().replace("-", "_").replace(" ", "_") for s in labels}
    return {ALIASES.get(name, name) for name in names}


def matches_profile(dish: Dish, user: Preferences, extra: set[str]) -> bool:
    excluded = normalize_allergens(user.allergens) | extra
    return (
        dish.veg_type in DIETS[user.diet]
        and (user.diet != "jain" or dish.jain_friendly)
        and excluded <= ALLERGENS
        and excluded.isdisjoint(dish.allergens)
    )
