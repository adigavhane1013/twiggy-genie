"""Simulated delivery times from restaurant coordinates to a user's delivery point."""
from math import asin, ceil, cos, radians, sin, sqrt
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from .auth import DB, Preferences, current_id, profile
from .models import DeliveryPin, OrderConfirmation, Profile, Restaurant

router = APIRouter(prefix="/api/profile", tags=["Delivery"])
SPEED_KMH = 20
EARTH_RADIUS_KM = 6371.0


class Pin(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Destination(Pin):
    source: Literal["profile_pin", "city_estimate"]


def city_point(db: DB, city: str) -> Destination:
    lat, lng = db.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(Restaurant.city == city)
    ).one()
    if lat is None or lng is None:
        raise HTTPException(503, "No catalogue locations for this city")
    return Destination(lat=lat, lng=lng, source="city_estimate")


def distance_km(lat: float, lng: float, target: Pin) -> float:
    """Haversine distance in kilometres, before display rounding."""
    dlat, dlng = radians(target.lat - lat), radians(target.lng - lng)
    a = sin(dlat / 2) ** 2 + cos(radians(lat)) * cos(radians(target.lat)) * sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, max(0.0, a))))


class Trip(BaseModel):
    distance_km: float
    travel_minutes: int

    def eta(self, prep_minutes: int, is_open: bool) -> int | None:
        return prep_minutes + self.travel_minutes if is_open else None


def trip_to(restaurant: Restaurant, target: Destination) -> Trip:
    km = distance_km(restaurant.lat, restaurant.lng, target)
    return Trip(distance_km=round(km, 2), travel_minutes=ceil(km * 60 / SPEED_KMH))


@router.get("/location")
def destination(db: DB, user_id: Annotated[UUID, Depends(current_id)],
                user: Annotated[Preferences, Depends(profile)]) -> Destination:
    pin = db.get(DeliveryPin, user_id)
    if pin:
        return Destination(lat=pin.lat, lng=pin.lng, source="profile_pin")
    return city_point(db, user.city)


def lock_destination_change(db: DB, user_id: UUID) -> None:
    # Serialize pin changes with checkout, even when a pin is being added for the first time.
    db.execute(select(Profile.user_id).where(Profile.user_id == user_id).with_for_update())
    db.execute(delete(OrderConfirmation).where(OrderConfirmation.user_id == user_id))


@router.put("/location")
def save_location(pin: Pin, db: DB, user_id: Annotated[UUID, Depends(current_id)],
                  _user: Annotated[Preferences, Depends(profile)]) -> Destination:
    """Set the delivery pin for the signed-in account. Use the pin at the delivery address."""
    lock_destination_change(db, user_id)
    coords = pin.model_dump()
    statement = insert(DeliveryPin).values(user_id=user_id, **coords)
    db.execute(statement.on_conflict_do_update(index_elements=["user_id"], set_=coords))
    db.commit()
    return Destination(**coords, source="profile_pin")


@router.delete("/location")
def clear_location(db: DB, user_id: Annotated[UUID, Depends(current_id)],
                   user: Annotated[Preferences, Depends(profile)]) -> Destination:
    """Remove the signed-in user's pin and switch back to the city estimate."""
    lock_destination_change(db, user_id)
    db.execute(delete(DeliveryPin).where(DeliveryPin.user_id == user_id))
    db.commit()
    return city_point(db, user.city)
