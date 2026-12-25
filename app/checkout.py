"""Server-owned previews and transactional simulated checkout."""
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import DB, current_id
from .cart import CartLine, CartService, CartView
from .cart_api import MyCart
from .delivery import Destination, destination
from .models import Order, OrderConfirmation, OrderItem
from .limits import MAX_BUDGET
from .tracking import current_order

router = APIRouter(prefix="/api/orders", tags=["Orders"])
PREVIEW_TTL = timedelta(minutes=5)


class DeliveryDetails(BaseModel):
    city: str
    address: str | None
    point: Destination


class Review(BaseModel):
    cart: CartView
    delivery: DeliveryDetails


class Preview(Review):
    confirmation_id: UUID
    expires_at: datetime
    next_action: Literal["approve_amount", "confirm_order"]


class AmountApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: UUID
    approved_total: int = Field(strict=True, gt=0, le=MAX_BUDGET)


class PlaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: UUID
    confirmed: StrictBool


class Receipt(BaseModel):
    order_id: UUID
    status: str
    created_at: datetime
    restaurant_id: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    eta_minutes: int
    delivery: DeliveryDetails


def review_cart(cart: CartService) -> Review:
    # Re-read and validate the actual catalogue, including prices, diet and availability.
    view = cart.view()
    if not view.items:
        raise HTTPException(409, "Cart is empty")
    if view.blocked_reason:
        raise HTTPException(409, view.blocked_reason)
    return Review(cart=view, delivery=DeliveryDetails(
        city=cart.profile.city, address=cart.profile.address,
        point=destination(cart.db, cart.user_id, cart.profile),
    ))


def show_preview(pending: OrderConfirmation, review: Review) -> Preview:
    needs_amount = review.cart.requires_extra_confirmation and not pending.amount_approved
    return Preview(
        cart=review.cart, delivery=review.delivery,
        confirmation_id=pending.confirmation_id, expires_at=pending.expires_at,
        next_action="approve_amount" if needs_amount else "confirm_order",
    )


@router.post("/preview")
def preview_order(cart: MyCart) -> Preview:
    """Create a new five-minute preview. No order is placed."""
    review = review_cart(cart)
    pending = OrderConfirmation(
        user_id=cart.user_id, confirmation_id=uuid4(),
        expires_at=datetime.now(timezone.utc) + PREVIEW_TTL,
        snapshot=review.model_dump(mode="json"), amount_approved=False,
    )
    result = show_preview(pending, review)
    cart.db.merge(pending)
    cart.db.commit()
    return result


def validate_preview(cart: CartService, confirmation_id: UUID) -> tuple[OrderConfirmation, Review]:
    # CartService holds the account's row lock until this transaction ends.
    pending = cart.db.get(OrderConfirmation, cart.user_id, with_for_update=True)
    if pending is None or pending.confirmation_id != confirmation_id:
        raise HTTPException(409, "Invalid or already used confirmation ID")
    if pending.snapshot["cart"]["version"] != cart.cart.version:
        raise HTTPException(409, "Cart changed. Request a new preview")
    review = review_cart(cart)
    if pending.snapshot != review.model_dump(mode="json"):
        raise HTTPException(409, "Order details changed. Request a new preview")
    if datetime.now(timezone.utc) >= pending.expires_at:
        raise HTTPException(410, "Confirmation expired. Request a new preview")
    return pending, review


@router.post("/approve-amount")
def approve_amount(body: AmountApproval, cart: MyCart) -> Preview:
    """Approve the exact amount above ₹2,000. Final confirmation is still required."""
    pending, review = validate_preview(cart, body.confirmation_id)
    if not review.cart.requires_extra_confirmation or pending.amount_approved:
        raise HTTPException(409, "No amount approval is pending")
    if body.approved_total != review.cart.total:
        raise HTTPException(409, "Approved amount does not match the cart total")
    pending.amount_approved = True
    pending.confirmation_id = uuid4()
    result = show_preview(pending, review)
    cart.db.commit()
    return result


def receipt(db: Session, order: Order) -> Receipt:
    lines = db.scalars(select(OrderItem).where(
        OrderItem.order_id == order.id
    ).order_by(OrderItem.dish_id))
    return Receipt(
        order_id=order.id, status=order.status, created_at=order.created_at,
        restaurant_id=order.restaurant_id, restaurant_name=order.restaurant_name,
        items=[CartLine.model_validate(line, from_attributes=True) for line in lines],
        total=order.total, eta_minutes=order.eta_minutes, delivery=order.delivery,
    )


@router.post("/place", status_code=201)
def place_order(body: PlaceRequest, cart: MyCart) -> Receipt:
    """Place one simulated order after the caller explicitly confirms the preview."""
    if not body.confirmed:
        raise HTTPException(409, "Order not confirmed")
    pending, review = validate_preview(cart, body.confirmation_id)
    view = review.cart
    if view.requires_extra_confirmation and not pending.amount_approved:
        raise HTTPException(409, "Approve the amount above ₹2,000 before final confirmation")

    order = Order(
        user_id=cart.user_id, cart_version=view.version, restaurant_id=view.restaurant_id,
        restaurant_name=view.restaurant_name, total=view.total, eta_minutes=view.eta_minutes,
        delivery=review.delivery.model_dump(mode="json"), status="PLACED",
        created_at=datetime.now(timezone.utc),
    )
    db = cart.db
    db.add(order)
    db.flush()
    for line in view.items:
        db.add(OrderItem(order_id=order.id, **line.model_dump(exclude={"subtotal"})))
    db.delete(pending)
    cart.stage_checkout_clear()
    result = receipt(db, order)
    db.commit()
    return result


@router.get("/{order_id}")
def get_order(order_id: UUID, db: DB, user_id: Annotated[UUID, Depends(current_id)]) -> Receipt:
    order = current_order(db, user_id, order_id)
    result = receipt(db, order)
    db.commit()
    return result
