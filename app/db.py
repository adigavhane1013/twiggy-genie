import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session

load_dotenv()
url = make_url(os.environ["DATABASE_URL"])
if url.get_backend_name() != "postgresql":
    raise ValueError("DATABASE_URL must point to PostgreSQL")
engine = create_engine(url.set(drivername="postgresql+psycopg"), pool_pre_ping=True)


class Base(DeclarativeBase):
    pass


def session() -> Iterator[Session]:
    with Session(engine) as db:
        yield db
