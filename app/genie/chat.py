"""Short database transactions around a turn. Never hold a lock during MCP or Groq I/O."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..auth import bearer, current_id, profile
from ..db import engine
from ..models import CartItem, GenieThread, OrderConfirmation, Profile
from .client import ToolError, connect
from .conversation import respond
from .intent import IntentError
from .planner import stop

router = APIRouter(prefix="/api/genie", tags=["Genie"])


class CartEdit(BaseModel):
    """An exact cart button action. A zero quantity means remove this line."""
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0)
    dish_id: str = Field(pattern=r"^D[0-9]{4}$")
    quantity: int = Field(ge=0)


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)
    reply_to: UUID | None = None
    cart_edit: CartEdit | None = None


def start_turn(owner, reply_to):
    now = datetime.now(timezone.utc)
    with Session(engine) as db, db.begin():
        user = profile(owner, db)
        db.execute(insert(GenieThread).values(user_id=owner, turn_id=uuid4(), memory={})
                   .on_conflict_do_nothing())
        row = db.get(GenieThread, owner, with_for_update=True)
        if row.busy_until and row.busy_until > now:
            raise HTTPException(409, "A reply is already in progress.")
        if reply_to and row.turn_id != reply_to:
            raise HTTPException(409, "That message is outdated. Request a new preview.")
        memory = dict(row.memory)
        if not reply_to:
            memory.pop("suggestions", None)
            memory.pop("edit_choice", None)
            memory.pop("cancel_choice", None)
        pending = memory.pop("pending", None)
        # Consume the decision before network I/O. A failed request cannot replay it.
        row.memory = dict(memory)
        turn = row.turn_id = uuid4()
        row.busy_until = now + timedelta(minutes=3)
        return turn, user, memory, pending if reply_to else None


def save_safety(owner, turn, limits):
    """Serialize limit changes with cart mutations, including non-chat checkout."""
    with Session(engine) as db, db.begin():
        db.get(Profile, owner, with_for_update=True)
        row = db.get(GenieThread, owner, with_for_update=True)
        if row.turn_id != turn:
            raise ToolError("Conversation changed. Please check your cart.")
        if not limits and db.scalar(select(CartItem.dish_id).where(CartItem.user_id == owner)):
            raise ToolError("Empty your cart before resetting chat restrictions.")
        old = db.get(OrderConfirmation, owner)
        if old:
            db.delete(old)
        row.memory = {**row.memory, "safety": limits}


def finish_turn(owner, turn, memory):
    with Session(engine) as db, db.begin():
        row = db.get(GenieThread, owner, with_for_update=True)
        if row.turn_id != turn:
            raise HTTPException(409, "Conversation changed. Refresh the cart.")
        row.memory = memory
        row.busy_until = None


@router.post("/chat")
async def chat(body: Message, owner: Annotated[UUID, Depends(current_id)],
               auth: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    turn, user, memory, pending = await run_in_threadpool(start_turn, owner, body.reply_to)
    return await run_turn(body, owner, auth, turn, user, memory, pending)


async def run_turn(body, owner, auth, turn, user, memory, pending, emit=None):
    try:
        async with connect(auth.credentials) as client:
            client.emit = emit

            async def persist(limits):
                await run_in_threadpool(save_safety, owner, turn, limits)
                memory["safety"] = limits

            try:
                result = await respond(client, user, memory, body.text, pending, persist,
                                       body.cart_edit)
            except (ToolError, IntentError) as exc:
                result = stop("blocked", str(exc))
                result["error_source"] = "model" if isinstance(exc, IntentError) else "tool"
            except ValueError:
                result = stop("blocked", "Unable to verify these restrictions.")
            result.update(usage=getattr(client, "usage", None), turn_id=str(turn), trace=[asdict(t) for t in client.trace])
    except Exception:
        memory.pop("pending", None)
        raise HTTPException(502, "Could not verify the result. Check cart and orders before retrying.") from None
    finally:
        await run_in_threadpool(finish_turn, owner, turn, memory)
    return result
