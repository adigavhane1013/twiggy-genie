from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import engine
from app.models import Dish, Restaurant
from app.seed import seed


def test_second_import_preserves_catalogue():
    seed()
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        assert db.scalar(select(func.count(Restaurant.city.distinct()))) == 6
        assert db.scalar(select(func.count()).where(~Restaurant.is_open)) == 9
        assert db.get(Dish, "D0001").restaurant_id == "R001"
        assert db.get(Dish, "D0452").allergens == ["soy"]
        assert db.get(Dish, "D0013").spice_level == 0
