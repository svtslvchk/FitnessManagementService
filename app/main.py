from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text

from app.db.session import engine
from app.exceptions.handlers import request_validation_error_handler
from app.routers.analytics import router as analytics_router
from app.routers.auth import router as auth_router
from app.routers.membership import router as membership_router
from app.routers.membership_plan import router as membership_plan_router
from app.routers.membership_usage import router as membership_usage_router
from app.routers.payment import router as payment_router
from app.routers.user import router as user_router
from app.routers.user import users_router
from app.routers.room import router as room_router
from app.routers.class_type import router as class_type_router
from app.routers.trainer import router as trainer_router
from app.routers.trainer_specialization import router as trainer_specialization_router
from app.routers.class_session import router as class_session_router
from app.routers.class_booking import router as class_booking_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await engine.dispose()


app = FastAPI(
    title="Fitness Management Service",
    lifespan=lifespan,
)
app.add_exception_handler(RequestValidationError, request_validation_error_handler)

app.include_router(user_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(analytics_router, prefix="/api/v1")
app.include_router(users_router, prefix="/api/v1")
app.include_router(membership_plan_router, prefix="/api/v1")
app.include_router(membership_router, prefix="/api/v1")
app.include_router(membership_usage_router, prefix="/api/v1")
app.include_router(payment_router, prefix="/api/v1")
app.include_router(room_router, prefix="/api/v1")
app.include_router(class_type_router, prefix="/api/v1")
app.include_router(trainer_router, prefix="/api/v1")
app.include_router(trainer_specialization_router, prefix="/api/v1")
app.include_router(class_session_router, prefix="/api/v1")
app.include_router(class_booking_router, prefix="/api/v1")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/health/db")
async def database_health():
    async with engine.connect() as connection:
        user = await connection.scalar(text("SELECT current_user"))

    return {"status": "ok", "database_user": user}
