"""Read and cancel simulated orders belonging to the authenticated account."""
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import DB, current_id
from . import lifecycle
from .models import Order

router = APIRouter(prefix="/api/orders", tags=["Orders"])
Owner = Annotated[UUID, Depends(current_id)]


class Tracking(BaseModel):
    order_id: UUID
    restaurant_name: str
    total: int
    created_at: datetime
    status: str
    can_cancel: bool
    next_status: str | None
    next_update_at: datetime | None


class History(BaseModel):
    orders: list[Tracking]
    has_more: bool


def current_order(db: Session, user_id: UUID, order_id: UUID) -> Order:
    # Check time after acquiring the lock so a delayed cancellation cannot slip through.
    order = db.scalar(select(Order).where(
        Order.id == order_id, Order.user_id == user_id
    ).with_for_update())
    if order is None:
        raise HTTPException(404, "Order not found")
    order.status = lifecycle.status_at(order, lifecycle.now_utc())
    return order


def summary(order: Order, status: str) -> Tracking:
    following = None
    update_at = None
    for (_, stage), (seconds, next_stage) in zip(lifecycle.STAGES, lifecycle.STAGES[1:]):
        if stage == status:
            following = next_stage
            update_at = order.created_at + timedelta(seconds=seconds)
            break
    return Tracking(
        order_id=order.id, restaurant_name=order.restaurant_name, total=order.total,
        created_at=order.created_at, status=status, can_cancel=status in lifecycle.CANCELLABLE,
        next_status=following, next_update_at=update_at,
    )


@router.get("")
def order_history(db: DB, user_id: Owner, limit: int = Query(20, ge=1, le=100),
                  offset: int = Query(0, ge=0)) -> History:
    """List the signed-in user's orders, newest first."""
    return history(db, user_id, limit, offset)


def history(db: Session, user_id: UUID, limit=20, offset=0, active_only=False) -> History:
    now = lifecycle.now_utc()
    query = select(Order).where(Order.user_id == user_id)
    if active_only:
        query = query.where(
            Order.status.not_in(("DELIVERED", "CANCELLED")),
            Order.created_at > now - timedelta(seconds=lifecycle.STAGES[-1][0]),
        )
    rows = db.scalars(query.order_by(Order.created_at.desc(), Order.id.desc())
                      .offset(offset).limit(limit + 1)).all()
    return History(
        orders=[summary(row, lifecycle.status_at(row, now)) for row in rows[:limit]],
        has_more=len(rows) > limit,
    )


@router.get("/{order_id}/track")
def track_order(order_id: UUID, db: DB, user_id: Owner) -> Tracking:
    order = current_order(db, user_id, order_id)
    result = summary(order, order.status)
    db.commit()
    return result


@router.post("/{order_id}/cancel")
def cancel_order(order_id: UUID, db: DB, user_id: Owner) -> Tracking:
    """Allow cancellation until preparation starts. Retrying a cancellation is harmless."""
    order = current_order(db, user_id, order_id)
    if order.status in lifecycle.CANCELLABLE:
        order.status = "CANCELLED"
    result = summary(order, order.status)
    db.commit()
    if result.status != "CANCELLED":
        raise HTTPException(409, f"Cannot cancel an order with status {result.status}")
    return result
