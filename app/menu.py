"""Authenticated, profile-filtered menus for the restaurant catalogue."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import DB, Preferences, profile
from .delivery import Destination, destination, trip_to
from .diet import ALLERGENS, matches_profile, normalize_allergens
from .models import Dish, Restaurant

router = APIRouter(prefix="/api/restaurants", tags=["Restaurants"])


class MenuFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    veg_type: Literal["veg", "egg", "nonveg"] | None = None
    jain_only: bool = False
    max_price: int | None = Field(default=None, gt=0)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    min_rating: float = Field(default=0, ge=0, le=5)
    min_spice: int = Field(default=0, ge=0, le=5)
    max_spice: int = Field(default=5, ge=0, le=5)
    exclude_allergens: list[str] = Field(
        default_factory=list, max_length=40,
        description="Additional exclusions. Repeat the parameter for multiple allergens.",
    )

    @model_validator(mode="after")
    def check_range(self):
        if self.min_spice > self.max_spice:
            raise ValueError("min_spice must not exceed max_spice")
        return self


class MenuItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    rating: float
    prep_minutes: int
    eta_minutes: int | None = None


class Menu(BaseModel):
    restaurant_id: str
    restaurant_name: str
    is_open: bool
    location_source: str
    distance_km: float
    travel_minutes: int
    count: int
    dishes: list[MenuItem]
    message: str | None = None


def get_menu(db: Session, user: Preferences, restaurant_id: str,
             filters: MenuFilters, target: Destination) -> Menu:
    restaurant = db.get(Restaurant, restaurant_id)
    if not restaurant or restaurant.city != user.city:
        raise HTTPException(404, "Restaurant not found in your city")

    extra = normalize_allergens(filters.exclude_allergens)
    if (normalize_allergens(user.allergens) | extra) - ALLERGENS:
        raise HTTPException(422, "The catalogue cannot check one or more requested allergens")

    # The request can narrow the saved budget and dietary restrictions.
    limit = min(user.budget, filters.max_price or user.budget)
    query = select(Dish).where(
        Dish.restaurant_id == restaurant_id,
        Dish.price <= limit,
        Dish.rating >= filters.min_rating,
        Dish.spice_level.between(filters.min_spice, filters.max_spice),
    )
    if filters.veg_type:
        query = query.where(Dish.veg_type == filters.veg_type)
    if filters.jain_only:
        query = query.where(Dish.veg_type == "veg", Dish.jain_friendly.is_(True))

    rows = db.scalars(query.order_by(Dish.rating.desc(), Dish.price, Dish.id))
    trip = trip_to(restaurant, target)
    items = []
    for dish in rows:
        if not matches_profile(dish, user, extra):
            continue
        eta = trip.eta(dish.prep_minutes, restaurant.is_open)
        if filters.max_eta_minutes is not None and (eta is None or eta > filters.max_eta_minutes):
            continue
        item = MenuItem.model_validate(dish)
        item.eta_minutes = eta
        items.append(item)
    return Menu(
        restaurant_id=restaurant.id, restaurant_name=restaurant.name,
        location_source=target.source, distance_km=trip.distance_km,
        travel_minutes=trip.travel_minutes,
        is_open=restaurant.is_open, count=len(items), dishes=items,
        message=None if items else "No dishes match your profile, budget and filters.",
    )


@router.get("/{restaurant_id}/menu")
def read_menu(
    restaurant_id: str,
    db: DB,
    user: Annotated[Preferences, Depends(profile)],
    filters: Annotated[MenuFilters, Query()],
    target: Annotated[Destination, Depends(destination)],
) -> Menu:
    """Browse by listed ingredients. A closed menu can be viewed but cannot take orders."""
    return get_menu(db, user, restaurant_id, filters, target)
