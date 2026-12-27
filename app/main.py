import logging

from starlette.routing import Route
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from .db import database_unavailable

from .auth import DB, router
from .cart_api import router as cart_router
from .checkout import router as checkout_router
from .delivery import router as delivery_router
from .genie.chat import router as genie_router
from .genie.stream import router as stream_router
from .mcp_server import MCPTransport, lifespan
from .menu import router as menu_router
from .protection import RequestGuard
from .models import Dish, Restaurant
from .restaurants import router as restaurants_router
from .tracking import router as tracking_router
from .web_app import mount_web

logger = logging.getLogger(__name__)

app = FastAPI(title="Twiggy Commerce API", version="0.2.0", lifespan=lifespan)
app.add_middleware(RequestGuard)
app.include_router(router)
app.include_router(genie_router)
app.include_router(stream_router)
app.include_router(cart_router)
app.include_router(checkout_router)
app.include_router(tracking_router)
app.include_router(delivery_router)
app.include_router(restaurants_router)
app.include_router(menu_router)
app.router.routes.append(Route("/mcp", MCPTransport(), methods=["GET", "POST", "DELETE"]))


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Keep submitted credentials out of validation responses.
    issues = [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse({"detail": issues}, status_code=422)


@app.get("/health")
def health(db: DB):
    return {
        "restaurants": db.scalar(select(func.count()).select_from(Restaurant)),
        "dishes": db.scalar(select(func.count()).select_from(Dish)),
        "cities": db.scalar(select(func.count(Restaurant.city.distinct()))),
    }


@app.exception_handler(SQLAlchemyError)
async def database_error(request, exc):
    # A failed commit response is not proof the write was rolled back.
    transient = database_unavailable(exc)
    logger.error("Database request failed (%s)", type(exc).__name__)
    message = ("Database temporarily unavailable. Check cart and orders before retrying."
               if transient else "Database operation failed. Check cart and orders before retrying.")
    return JSONResponse({"detail": message}, status_code=503 if transient else 500,
                        headers={"Cache-Control": "no-store"})


@app.get("/health/live")
def live():
    """Process liveness is deliberately independent of PostgreSQL."""
    return {"status": "alive"}


@app.get("/health/ready")
def ready(db: DB):
    counts = health(db)
    ready = counts == {"restaurants": 120, "dishes": 3000, "cities": 6}
    return JSONResponse({"status": "ready" if ready else "not_ready"},
                        status_code=200 if ready else 503,
                        headers={"Cache-Control": "no-store"})


# Static routes are added after the API and MCP routes; no catch-all SPA rewrite.
mount_web(app)
