from starlette.routing import Route
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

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
