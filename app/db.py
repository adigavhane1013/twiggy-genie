import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, TimeoutError

from .config import DatabaseConfig
from sqlalchemy.orm import DeclarativeBase, Session

load_dotenv()
config = DatabaseConfig.from_env(os.environ)
engine = create_engine(config.url, **config.engine_options())


def database_unavailable(exc):
    """Classify expected connectivity, contention and deadline failures."""
    if isinstance(exc, (InterfaceError, OperationalError, TimeoutError)):
        return True
    if isinstance(exc, DBAPIError):
        state = getattr(exc.orig, "sqlstate", "") or ""
        return exc.connection_invalidated or state.startswith("08") or state in {
            "55P03", "57014", "53300", "57P01", "57P02", "57P03",
        }
    return False


class Base(DeclarativeBase):
    pass


def session() -> Iterator[Session]:
    with Session(engine) as db:
        yield db
