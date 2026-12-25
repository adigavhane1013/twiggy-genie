"""Cart operations shared by the HTTP API and future MCP tools."""
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Preferences
from .delivery import destination, trip_to
from .diet import ALLERGENS, DIETS, matches_profile, normalize_allergens
from .models import Cart, CartItem, Dish, GenieThread, Profile, Restaurant
from .limits import MAX_BUDGET, MAX_QUANTITY


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    subtotal: int
    allergens: list[str]


class CartView(BaseModel):
    version: int
    budget: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartLine] = Field(default_factory=list)
    total: int = 0
    requires_extra_confirmation: bool = False
    location_source: str | None = None
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    eta_minutes: int | None = None
    blocked_reason: str | None = None


class CartService:
    """Use one instance per request. The authenticated account owns every query."""

    def __init__(self, db: Session, user_id: UUID):
        self.db = db
        self.user_id = user_id
        # A profile already exists even when two requests race to create the first cart.
        owner = db.get(Profile, user_id, with_for_update=True)
        if owner is None:
            raise HTTPException(401, "Unknown account")
        self.profile = Preferences.model_validate(owner)
        thread = db.get(GenieThread, user_id)
        self.safety = thread.memory.get("safety", {}) if thread else {}
        self.cart = db.get(Cart, user_id) or Cart(user_id=user_id, version=0)
        rows = db.scalars(select(CartItem).where(CartItem.user_id == user_id))
        self.lines = {line.dish_id: line for line in rows}
        self.quantities = {key: line.quantity for key, line in self.lines.items()}

    def _check_dish(self, dish: Dish) -> None:
        excluded = normalize_allergens(self.profile.allergens)
        if excluded - ALLERGENS:
            raise HTTPException(422, "The catalogue cannot check all your allergens")
        if excluded.intersection(dish.allergens):
            raise HTTPException(409, "Dish conflicts with your listed allergens")
        if not matches_profile(dish, self.profile, set()):
            raise HTTPException(409, "Dish conflicts with your diet")

    def _summary(self, quantities: dict[str, int], limit: int | None) -> CartView:
        budget = min(limit, self.profile.budget) if limit is not None else self.profile.budget
        budget = min(budget, self.safety.get("max_total", budget))
        result = CartView(version=self.cart.version, budget=budget)
        if not quantities:
            return result
        if any(type(q) is not int or not 1 <= q <= MAX_QUANTITY for q in quantities.values()):
            raise HTTPException(422, f"Quantity must be between 1 and {MAX_QUANTITY} per dish")

        dishes = self.db.scalars(
            select(Dish).where(Dish.id.in_(quantities)).order_by(Dish.id)
            .with_for_update(read=True)
        ).all()
        if len(dishes) != len(quantities):
            raise HTTPException(404, "Dish not found")
        # Keep an incompatible basket readable and removable. _stage and
        # review_cart reject blocked summaries before committing any purchase.
        diet = self.safety.get("diet", "nonveg")
        excluded = set(self.safety.get("exclude_allergens", []))
        for dish in dishes:
            self._check_dish(dish)
            if excluded - ALLERGENS or excluded.intersection(dish.allergens):
                result.blocked_reason = "Dish conflicts with your chat exclusions."
            elif dish.veg_type not in DIETS[diet] or (diet == "jain" and not dish.jain_friendly):
                result.blocked_reason = "Dish conflicts with your chat diet."
        if len({d.restaurant_id for d in dishes}) != 1:
            raise HTTPException(409, "Choose dishes from one restaurant or clear the cart first")

        restaurant = self.db.get(Restaurant, dishes[0].restaurant_id, with_for_update={"read": True})
        if not restaurant or restaurant.city != self.profile.city:
            raise HTTPException(404, "Restaurant not found in your city")
        if not restaurant.is_open:
            result.blocked_reason = "Restaurant is closed"

        result.restaurant_id = restaurant.id
        result.restaurant_name = restaurant.name
        for dish in dishes:
            quantity = quantities[dish.id]
            result.items.append(CartLine(
                dish_id=dish.id, name=dish.name, quantity=quantity,
                unit_price=dish.price, subtotal=dish.price * quantity, allergens=dish.allergens,
            ))
        result.total = sum(line.subtotal for line in result.items)
        result.requires_extra_confirmation = result.total > 2000
        if result.total > budget and not result.blocked_reason:
            result.blocked_reason = f"Cart total of ₹{result.total} exceeds your ₹{budget} budget"

        target = destination(self.db, self.user_id, self.profile)
        trip = trip_to(restaurant, target)
        result.location_source = target.source
        result.prep_minutes = max(d.prep_minutes for d in dishes)
        result.travel_minutes = trip.travel_minutes
        result.eta_minutes = trip.eta(result.prep_minutes, restaurant.is_open)
        return result

    def view(self) -> CartView:
        return self._summary(self.quantities, self.cart.max_total)

    def _stage(self, proposed: dict[str, int], limit: int | None) -> CartView:
        # Validate the complete proposed cart before writing any change.
        if not proposed:
            limit = None
        result = self._summary(proposed, limit)
        # A user can remove conflicting lines one at a time. Never allow an
        # addition, replacement or quantity increase while still blocked.
        removal_only = proposed.items() < self.quantities.items()
        if result.blocked_reason and not removal_only:
            raise HTTPException(409, result.blocked_reason)
        if proposed == self.quantities and limit == self.cart.max_total:
            return result

        self.cart.version += 1
        self.cart.max_total = limit
        self.db.add(self.cart)
        self.db.flush()
        for key, row in self.lines.items():
            if key not in proposed:
                self.db.delete(row)
        for key, quantity in proposed.items():
            if key in self.lines:
                self.lines[key].quantity = quantity
            else:
                self.db.add(CartItem(user_id=self.user_id, dish_id=key, quantity=quantity))
        result.version = self.cart.version
        return result

    def _save(self, proposed: dict[str, int], limit: int | None) -> CartView:
        result = self._stage(proposed, limit)
        self.db.commit()
        return result

    def _require_item(self, dish_id: str) -> int:
        if dish_id not in self.quantities:
            raise HTTPException(404, "Dish not in your cart")
        return self.quantities[dish_id]

    def add(self, dish_id: str, quantity: int = 1, max_total: int | None = None) -> CartView:
        if type(quantity) is not int or quantity < 1:
            raise HTTPException(422, "Quantity must be a positive integer")
        limit = self.cart.max_total
        if max_total is not None:
            if type(max_total) is not int or not 1 <= max_total <= MAX_BUDGET:
                raise HTTPException(422, f"Budget must be between 1 and {MAX_BUDGET}")
            limit = min(self.profile.budget, limit or self.profile.budget, max_total)
        proposed = self.quantities.copy()
        proposed[dish_id] = proposed.get(dish_id, 0) + quantity
        return self._save(proposed, limit)

    def set_quantity(self, dish_id: str, quantity: int) -> CartView:
        self._require_item(dish_id)
        return self._save(self.quantities | {dish_id: quantity}, self.cart.max_total)

    def replace(self, dish_id: str, new_dish_id: str) -> CartView:
        quantity = self._require_item(dish_id)
        proposed = self.quantities.copy()
        del proposed[dish_id]
        proposed[new_dish_id] = proposed.get(new_dish_id, 0) + quantity
        return self._save(proposed, self.cart.max_total)

    def remove(self, dish_id: str) -> CartView:
        self._require_item(dish_id)
        proposed = self.quantities.copy()
        del proposed[dish_id]
        return self._save(proposed, self.cart.max_total)

    def restore(self, quantities: dict[str, int], restaurant_id: str, version: int) -> CartView:
        """Restore all lines or none under the existing profile lock."""
        if self.cart.version != version or self.quantities:
            raise HTTPException(409, "Your cart changed or already has items. Please review it.")
        if not quantities:
            raise HTTPException(409, "No items to repeat")
        result = self._stage(quantities, None)
        if result.restaurant_id != restaurant_id:
            raise HTTPException(409, "The original restaurant no longer offers this meal")
        self.db.commit()
        return result

    def stage_checkout_clear(self) -> None:
        """Clear the cart in the same transaction as the order insert."""
        self._stage({}, None)

    def clear(self) -> CartView:
        return self._save({}, None)
