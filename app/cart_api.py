"""Authenticated cart endpoints. Clients never supply prices or user IDs."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .auth import DB, current_id
from .cart import CartService, CartView
from .limits import MAX_BUDGET, MAX_QUANTITY

router = APIRouter(prefix="/api/cart", tags=["Cart"])
DishID = Annotated[str, Field(pattern=r"^D[0-9]{4}$")]
PositiveInt = Annotated[int, Field(strict=True, gt=0, le=MAX_QUANTITY)]
Budget = Annotated[int, Field(strict=True, gt=0, le=MAX_BUDGET)]


class AddItem(BaseModel):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"examples": [{"dish_id": "D0412", "quantity": 1}]}
    )
    dish_id: DishID
    quantity: PositiveInt = 1
    max_total: Budget | None = Field(default=None, description="Optional lower cart budget")
    expected_version: int | None = Field(default=None, strict=True, ge=0)


class SetQuantity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: PositiveInt


class ReplaceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_dish_id: DishID


def own_cart(db: DB, user_id: Annotated[UUID, Depends(current_id)]) -> CartService:
    return CartService(db, user_id)


MyCart = Annotated[CartService, Depends(own_cart)]


@router.get("")
def view_cart(cart: MyCart) -> CartView:
    return cart.view()


@router.post("/items")
def add_to_cart(body: AddItem, cart: MyCart) -> CartView:
    """Add portions to the existing quantity."""
    if body.expected_version is not None and body.expected_version != cart.cart.version:
        raise HTTPException(409, "Cart changed. Please review it again.")
    return cart.add(body.dish_id, body.quantity, body.max_total)


@router.patch("/items/{dish_id}")
def update_quantity(dish_id: DishID, body: SetQuantity, cart: MyCart) -> CartView:
    """Set the exact number of portions."""
    return cart.set_quantity(dish_id, body.quantity)


@router.put("/items/{dish_id}/replace")
def replace_item(dish_id: DishID, body: ReplaceItem, cart: MyCart) -> CartView:
    """Replace the whole line, keeping its quantity."""
    return cart.replace(dish_id, body.new_dish_id)


@router.delete("/items/{dish_id}")
def remove_item(dish_id: DishID, cart: MyCart) -> CartView:
    return cart.remove(dish_id)


@router.delete("")
def clear_cart(cart: MyCart) -> CartView:
    return cart.clear()
