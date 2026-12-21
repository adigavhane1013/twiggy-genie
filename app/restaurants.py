"""Restaurant catalogue search scoped to the signed-in user's city."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import DB, Preferences, profile
from .models import Dish, Restaurant

router = APIRouter(prefix="/api", tags=["Restaurants"])


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cuisine: str | None = Field(default=None, min_length=1, max_length=60)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_price: int | None = Field(default=None, gt=0, description="Maximum price of one dish in rupees")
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


class SearchResults(BaseModel):
    count: int
    restaurants: list[RestaurantSummary]


def search_restaurants(db: Session, city: str, filters: SearchFilters) -> SearchResults:
    query = select(Restaurant).where(
        Restaurant.city == city, Restaurant.rating >= filters.min_rating
    )
    if filters.open_only:
        query = query.where(Restaurant.is_open.is_(True))
    if filters.cuisine:
        query = query.where(func.lower(Restaurant.cuisine) == filters.cuisine.lower())

    # When both filters are set, the same dish must meet both conditions.
    if filters.veg_only or filters.max_price is not None:
        matching = select(Dish.id).where(Dish.restaurant_id == Restaurant.id)
        if filters.veg_only:
            matching = matching.where(Dish.veg_type == "veg")
        if filters.max_price is not None:
            matching = matching.where(Dish.price <= filters.max_price)
        query = query.where(matching.exists())

    rows = db.scalars(query.order_by(Restaurant.rating.desc(), Restaurant.id)).all()
    return SearchResults(count=len(rows), restaurants=rows)


@router.get("/restaurants")
def list_restaurants(
    db: DB,
    user: Annotated[Preferences, Depends(profile)],
    filters: Annotated[SearchFilters, Query()],
) -> SearchResults:
    """Browse local restaurants. Menu filters check availability, not allergy suitability."""
    return search_restaurants(db, user.city, filters)
