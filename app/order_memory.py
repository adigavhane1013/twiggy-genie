"""User-scoped delivered baskets. Historical receipts never authorize payment."""
from collections import Counter, defaultdict
from datetime import timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import lifecycle
from .cart import CartService, CartView
from .models import Order, OrderItem


class Recall(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    mode: Literal["usual", "last"] = "usual"
    restaurant: str | None = Field(None, min_length=1, max_length=150)


class Repeat(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: UUID
    expected_version: int = Field(ge=0, strict=True)


class PastLine(BaseModel):
    dish_id: str
    name: str
    quantity: int


class Meal(BaseModel):
    order_id: UUID
    restaurant_name: str
    items: list[PastLine]
    previous_total: int
    occurrences: int


class Memory(BaseModel):
    meal: Meal | None


def delivered(owner):
    # Match the simulator even between ticks, excluding cancelled receipts.
    cutoff = lifecycle.now_utc() - timedelta(seconds=lifecycle.STAGES[-1][0])
    return select(Order).where(
        Order.user_id == owner, Order.status != "CANCELLED",
        or_(Order.status == "DELIVERED", Order.created_at <= cutoff),
    )


def recall(db: Session, owner: UUID, request: Recall) -> Memory:
    query = delivered(owner)
    if request.restaurant:
        query = query.where(func.lower(Order.restaurant_name) == request.restaurant.lower())
    receipts = db.scalars(query.order_by(Order.created_at.desc(), Order.id.desc()).limit(50)).all()
    if not receipts:
        return Memory(meal=None)
    lines = defaultdict(list)
    for line in db.scalars(select(OrderItem).where(
            OrderItem.order_id.in_([r.id for r in receipts])).order_by(OrderItem.dish_id)):
        lines[line.order_id].append(line)

    def basket(receipt):
        return receipt.restaurant_id, tuple((x.dish_id, x.quantity) for x in lines[receipt.id])

    counts = Counter(map(basket, receipts))
    # max keeps the first (newest) receipt when frequencies tie.
    chosen = receipts[0] if request.mode == "last" else max(receipts, key=lambda r: counts[basket(r)])
    return Memory(meal=Meal(
        order_id=chosen.id, restaurant_name=chosen.restaurant_name,
        items=[PastLine.model_validate(x, from_attributes=True) for x in lines[chosen.id]],
        previous_total=chosen.total, occurrences=counts[basket(chosen)],
    ))


def repeat(cart: CartService, request: Repeat) -> CartView:
    receipt = cart.db.scalar(delivered(cart.user_id).where(Order.id == request.order_id))
    if receipt is None:
        raise HTTPException(404, "Delivered order not found")
    rows = cart.db.scalars(select(OrderItem).where(OrderItem.order_id == receipt.id))
    return cart.restore({x.dish_id: x.quantity for x in rows}, receipt.restaurant_id,
                        request.expected_version)
