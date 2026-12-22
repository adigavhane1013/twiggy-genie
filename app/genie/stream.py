"""Authenticated SSE for Genie chat and simulated delivery updates."""
import asyncio
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..auth import bearer, current_id
from ..db import engine
from ..tracking import track_order
from .chat import Message, run_turn, start_turn

router = APIRouter(prefix="/api/genie", tags=["Genie"])
Owner = Annotated[UUID, Depends(current_id)]
Auth = Annotated[HTTPAuthorizationCredentials, Depends(bearer)]
HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
# Keep a submitted turn alive if the browser disconnects mid-write.
active: set[asyncio.Task] = set()


def event(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def stream(iterator):
    return StreamingResponse(iterator, media_type="text/event-stream", headers=HEADERS)


@router.post("/chat/stream", response_class=StreamingResponse)
async def stream_chat(body: Message, owner: Owner, auth: Auth):
    # Auth, stale replies and competing turns must fail before the SSE headers.
    reservation = await run_in_threadpool(start_turn, owner, body.reply_to)
    queue = asyncio.Queue()

    def emit(name, data):
        queue.put_nowait(event(name, data))

    async def produce():
        try:
            result = await run_turn(body, owner, auth, *reservation, emit=emit)
            emit("text", {"text": result["message"]})
            emit("done", result)
        except Exception:
            emit("error", {"message": "Check your cart and order history before trying again."})
        finally:
            queue.put_nowait(None)

    async def read():
        yield event("start", {"message": "Processing your message"})
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=10)
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                return
            yield item

    task = asyncio.create_task(produce())
    active.add(task)
    task.add_done_callback(active.discard)
    return stream(read())


def snapshot(order_id, owner):
    # Release the DB session between ticks. Reuse the same owner check as MCP.
    with Session(engine) as db:
        return track_order(order_id, db, owner).model_dump(mode="json")


@router.get("/orders/{order_id}/stream", response_class=StreamingResponse)
async def stream_order(order_id: UUID, owner: Owner, auth: Auth):
    first = await run_in_threadpool(snapshot, order_id, owner)

    async def updates():
        previous = None
        current = first
        while True:
            if current["status"] != previous:
                yield event("order", current)
                previous = current["status"]
            if current["next_status"] is None:
                yield event("done", {"status": previous})
                return
            await asyncio.sleep(2)
            try:
                current_id(auth)
                current = await run_in_threadpool(snapshot, order_id, owner)
            except HTTPException:
                yield event("error", {"message": "Order no longer available. Check your session."})
                return
            except Exception:
                yield event("error", {"message": "Tracking interrupted. Reconnect to refresh."})
                return

    return stream(updates())
