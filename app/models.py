from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, String
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    description: Mapped[str]  # Untrusted catalogue text
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint("price > 0 AND prep_minutes >= 0"),
        CheckConstraint("spice_level BETWEEN 0 AND 5"),
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String))
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("(email IS NULL) = (password_hash IS NULL)"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Eval users receive a bearer token only and have no login credentials.
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint("budget > 0"),
        CheckConstraint("diet IN ('veg', 'jain', 'eggetarian', 'nonveg')"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    city: Mapped[str]
    address: Mapped[str | None]
    diet: Mapped[str]
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String))
    budget: Mapped[int]


class DeliveryPin(Base):
    __tablename__ = "delivery_pins"
    __table_args__ = (
        CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("profiles.user_id"), primary_key=True)
    lat: Mapped[float]
    lng: Mapped[float]


class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (
        CheckConstraint("version >= 0"),
        CheckConstraint("max_total IS NULL OR max_total > 0"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("profiles.user_id"), primary_key=True)
    version: Mapped[int] = mapped_column(default=0)
    max_total: Mapped[int | None]


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (CheckConstraint("quantity > 0"),)

    user_id: Mapped[UUID] = mapped_column(ForeignKey("carts.user_id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]
