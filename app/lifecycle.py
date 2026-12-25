"""Accelerated demo clock. The receipt's original delivery estimate stays unchanged."""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .db import engine
from .models import Order

# Elapsed seconds from checkout, independent of polling and server restarts.
STAGES = (
    (0, "PLACED"),
    (15, "ACCEPTED"),
    (30, "PREPARING"),
    (60, "OUT_FOR_DELIVERY"),
    (90, "DELIVERED"),
)
CANCELLABLE = {"PLACED", "ACCEPTED"}
POLL_SECONDS = 2
logger = logging.getLogger(__name__)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def status_at(order: Order, now: datetime) -> str:
    """Take the later of the stored stage and elapsed stage. Never reopen cancellations."""
    if order.status == "CANCELLED":
        return order.status
    elapsed = (now - order.created_at).total_seconds()
    for seconds, status in reversed(STAGES):
        if order.status == status or elapsed >= seconds:
            return status
    return order.status


def advance_due_orders() -> None:
    """Persist due transitions in one transaction. Other workers skip locked rows."""
    now = now_utc()
    due = [
        and_(Order.status == status, Order.created_at <= now - timedelta(seconds=next_time))
        for (_, status), (next_time, _) in zip(STAGES, STAGES[1:])
    ]
    with Session(engine) as db, db.begin():
        query = select(Order).where(or_(*due)).with_for_update(skip_locked=True)
        for order in db.scalars(query):
            order.status = status_at(order, now)


async def run_simulator(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_SECONDS)
        except asyncio.TimeoutError:
            try:
                await run_in_threadpool(advance_due_orders)
            except SQLAlchemyError as exc:
                logger.error("Order simulator database update failed (%s). Retrying next tick.",
                             type(exc).__name__)


@asynccontextmanager
async def lifespan(app):
    try:
        await run_in_threadpool(advance_due_orders)
    except SQLAlchemyError:
        raise RuntimeError("Database startup check failed; verify connectivity and run the seed step.") from None
    stop = asyncio.Event()
    worker = asyncio.create_task(run_simulator(stop))
    try:
        yield
    finally:
        stop.set()
        await worker
