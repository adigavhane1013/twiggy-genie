"""Import the official Round 2 data, preserving the evaluator's IDs."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from sqlalchemy.dialects.postgresql import insert

from .db import Base, engine
from .models import Dish, Restaurant

ARCHIVE = Path(__file__).resolve().parents[1] / "data" / "twiggy_genie_v1.zip"
SHA256 = "c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f"


def read_catalogue():
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Expected the original Twiggy v1 archive")
    with ZipFile(ARCHIVE) as data:
        restaurants = json.loads(data.read("twiggy_genie_v1/restaurants.json"))
        dishes = json.loads(data.read("twiggy_genie_v1/dishes.json"))
    ids = {r["id"] for r in restaurants}
    if len(restaurants) != 120 or ids != {f"R{i:03d}" for i in range(1, 121)}:
        raise ValueError("Missing or duplicate restaurant IDs")
    if {d["id"] for d in dishes} != {f"D{i:04d}" for i in range(1, 3001)}:
        raise ValueError("Unexpected dish IDs")
    if Counter(d["restaurant_id"] for d in dishes) != {key: 25 for key in ids}:
        raise ValueError("Expected 25 dishes per restaurant")
    return restaurants, dishes


def seed():
    restaurants, dishes = read_catalogue()
    with engine.begin() as connection:
        Base.metadata.create_all(connection)
        for model, rows in [(Restaurant, restaurants), (Dish, dishes)]:
            statement = insert(model)
            connection.execute(
                statement.on_conflict_do_update(
                    index_elements=["id"],
                    set_={k: statement.excluded[k] for k in rows[0] if k != "id"},
                ),
                rows,
            )
    print(f"Imported {len(restaurants)} restaurants and {len(dishes)} dishes.")


if __name__ == "__main__":
    seed()
