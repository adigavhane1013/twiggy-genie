"""Restaurant catalogue search scoped to the signed-in user's city."""
from itertools import groupby
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import DB, Preferences, profile
from .delivery import Destination, destination, trip_to
from .diet import matches_profile
from .models import Dish, Restaurant

router = APIRouter(prefix="/api", tags=["Restaurants"])


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cuisine: str | None = Field(default=None, min_length=1, max_length=60)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_price: int | None = Field(default=None, gt=0, description="Maximum price of one dish in rupees")
    max_eta_minutes: int | None = Field(default=None, gt=0)
    veg_only: bool = False
    open_only: bool = True


class RestaurantSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    is_open: bool
    distance_km: float
    travel_minutes: int
    fastest_eta_minutes: int | None


class SearchResults(BaseModel):
    location_source: str
    count: int
    restaurants: list[RestaurantSummary]


def search_restaurants(db: Session, user: Preferences, filters: SearchFilters,
                       target: Destination) -> SearchResults:
    # One query for at most 20 restaurants x 25 dishes in this catalogue.
    query = select(Restaurant, Dish).join(Dish).where(
        Restaurant.city == user.city, Restaurant.rating >= filters.min_rating
    )
    if filters.open_only:
        query = query.where(Restaurant.is_open.is_(True))
    if filters.cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == filters.cuisine.lower())
    if filters.veg_only:
        query = query.where(Dish.veg_type == "veg")
    if filters.max_price is not None:
        query = query.where(Dish.price <= filters.max_price)

    rows = db.execute(query.order_by(Restaurant.rating.desc(), Restaurant.id))
    results = []
    for restaurant, group in groupby(rows, key=lambda row: row[0]):
        trip = trip_to(restaurant, target)
        # A quick dish that violates the user's restrictions cannot set the ETA.
        prep = min((dish.prep_minutes for _, dish in group
                    if dish.price <= user.budget and matches_profile(dish, user, set())),
                   default=None)
        eta = trip.eta(prep, restaurant.is_open) if prep is not None else None
        if filters.max_eta_minutes is not None and (eta is None or eta > filters.max_eta_minutes):
            continue
        results.append(RestaurantSummary(
            id=restaurant.id, name=restaurant.name, city=restaurant.city,
            cuisine=restaurant.cuisine, rating=restaurant.rating,
            price_band=restaurant.price_band, is_open=restaurant.is_open,
            distance_km=trip.distance_km, travel_minutes=trip.travel_minutes,
            fastest_eta_minutes=eta,
        ))
    return SearchResults(location_source=target.source, count=len(results), restaurants=results)


@router.get("/restaurants")
def list_restaurants(
    db: DB,
    user: Annotated[Preferences, Depends(profile)],
    filters: Annotated[SearchFilters, Query()],
    target: Annotated[Destination, Depends(destination)],
) -> SearchResults:
    """Browse the city catalogue. An ETA limit requires a matching profile-compatible dish."""
    return search_restaurants(db, user, filters, target)
