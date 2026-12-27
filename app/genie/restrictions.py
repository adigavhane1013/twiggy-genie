"""Only safety fields carry across requests. Never inherit a dish or an action."""
import re

from ..diet import ALIASES, ALLERGENS, normalize_allergens

# Ordered from most to least restrictive. Jain also requires the Jain label.
DIET_ORDER = ("jain", "veg", "eggetarian", "nonveg")
LABELS = "|".join(sorted(ALLERGENS | ALIASES.keys(), key=len, reverse=True)).replace("_", "[ _-]")
EXCLUSION = re.compile(
    rf"\b(?:no|without|avoid|exclude|allergic to|allergy to|don't want)\s+"
    rf"((?:{LABELS})\b(?:\s*(?:,|and|or|/)\s*(?:{LABELS})\b)*)"
)
HINDI_ALLERGY = re.compile(r"(?:^|[,;.!?]|\bmujhe\b)\s*(?:mujhe\s+)?([^,;.!?]+?)\s+se\s+(?:allergy|allergic)(?:\s+hai)?\b")
HINDI_STANDALONE = re.compile(r"(?:mujhe\s+)?([^;.!?]+?)\s+se\s+(?:allergy|allergic)(?:\s+hai)?")
HINDI_KNOWN = re.compile(
    rf"\b((?:{LABELS})\b(?:\s*(?:,|aur|and|/)\s*(?:{LABELS})\b)*)"
    r"\s+se\s+(?:allergy|allergic)\b"
)
FREE = re.compile(rf"\b({LABELS})(?:[ -]?free|\s+nahi(?:n)?|\s+mat)\b")


def split_hindi(group):
    return re.split(r"\s*(?:,|\baur\b|\band\b|/)\s*", group)


def hindi_declaration(text):
    match = HINDI_STANDALONE.fullmatch(text)
    return match and all(1 <= len(label.split()) <= 2 for label in split_hindi(match[1]))


def explicit(text):
    """Back up extraction for common, explicit restrictions, even on model failure."""
    query = " ".join(text.casefold().split())
    labels = FREE.findall(query)
    standalone = query.rstrip(".!?").strip()
    if hindi_declaration(standalone):
        labels.extend(split_hindi(HINDI_STANDALONE.fullmatch(standalone)[1]))
    else:
        for group in HINDI_ALLERGY.findall(query) + HINDI_KNOWN.findall(query):
            # An unsupported label is not silently discarded.
            labels.extend(split_hindi(group))
    for group in EXCLUSION.findall(query):
        labels.extend(re.split(r"\s*(?:,|\band\b|\bor\b|/)\s*", group))
    diet = None
    if re.search(r"\bjain\b", query):
        diet = "jain"
    elif re.search(r"\bveg(?:etarian)?\b", re.sub(r"\bnon[ -]?veg(?:etarian)?\b", "", query)):
        diet = "veg"
    caps = re.findall(
        r"\b(?:under|below|within|budget(?: of)?|at most|up to)\s*"
        r"(?:₹|rs\.?|inr)?\s*([1-9]\d{0,6})\b(?![.,]\d|\s*(?:min|hour|hr|km|sec))", query)
    caps.extend(re.findall(
        r"(?<![\w.,])(?:₹|rs\.?|inr)?\s*([1-9]\d{0,6})\s*(?:rupaye|rupees|rs\.?)?\s*(?:ke andar|se kam)\b",
        query))
    return dict(diet=diet, exclude_allergens=labels, max_total=min(map(int, caps), default=None))


def tighten(previous, *, diet, exclude_allergens, max_total):
    diets = [d for d in (previous.get("diet"), diet) if d]
    caps = [v for v in (previous.get("max_total"), max_total) if v is not None]
    excluded = normalize_allergens(previous.get("exclude_allergens", []) + exclude_allergens)
    # Bound persisted data. An unsupported label must continue to block checkout.
    if excluded - ALLERGENS:
        excluded = (excluded & ALLERGENS) | {"unknown"}
    result = {}
    if diets:
        result["diet"] = min(diets, key=DIET_ORDER.index)
    if caps:
        result["max_total"] = min(caps)
    if excluded:
        result["exclude_allergens"] = sorted(excluded)
    return result
