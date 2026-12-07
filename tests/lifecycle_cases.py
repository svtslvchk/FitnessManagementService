from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.session import session_factory
from app.db.uow import UnitOfWork
from app.services.membership_service import MembershipService
from tests.membership_cases import database_owner, seed_membership, seed_plan, seed_user


@dataclass(frozen=True)
class LifecycleCase:
    buyer: UUID
    admin: UUID
    plan: int
    membership: UUID
    payment: UUID | None


async def seed_case(*, payment=True, **membership_properties) -> LifecycleCase:
    buyer, admin, plan = await seed_user(), await seed_user("admin"), await seed_plan()
    membership, payment_id = await seed_membership(
        buyer, plan, payment=payment, **membership_properties,
    )
    return LifecycleCase(buyer, admin, plan, membership, payment_id)


def lifecycle_service() -> MembershipService:
    return MembershipService(lambda: UnitOfWork(session_factory))


async def seed_session(starts_at: datetime) -> UUID:
    trainer_id = await seed_user("trainer")
    name = f"Lifecycle test {uuid4().hex}"
    async with database_owner() as engine:
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO public.trainers (user_id) VALUES (:id)"), {"id": trainer_id}
            )
            room = await connection.scalar(text(
                "INSERT INTO public.rooms (name, capacity) VALUES (:name, 12) RETURNING id"
            ), {"name": name})
            kind = await connection.scalar(text(
                "INSERT INTO public.class_types (name, default_duration_minutes) "
                "VALUES (:name, 30) RETURNING id"
            ), {"name": name})
            await connection.execute(text(
                "INSERT INTO public.trainer_specializations (trainer_id, class_type_id) "
                "VALUES (:trainer, :kind)"
            ), {"trainer": trainer_id, "kind": kind})
            return await connection.scalar(text(
                "INSERT INTO public.class_sessions "
                "(trainer_id, room_id, class_type_id, starts_at, ends_at, capacity) "
                "VALUES (:trainer, :room, :kind, :starts, :ends, 12) RETURNING id"
            ), {
                "trainer": trainer_id, "room": room, "kind": kind,
                "starts": starts_at, "ends": starts_at + timedelta(minutes=30),
            })


async def insert_booking(
    connection: AsyncConnection, case: LifecycleCase, session_id: UUID, *, status="booked"
) -> UUID:
    return await connection.scalar(text(
        "INSERT INTO public.class_bookings (membership_id, user_id, session_id, status, cancelled_at) "
        "VALUES (:membership, :buyer, :session_id, :status, :cancelled_at) RETURNING id"
    ), {
        "membership": case.membership, "buyer": case.buyer,
        "session_id": session_id, "status": status,
        "cancelled_at": datetime.now(UTC) if status in ("cancelled", "cancelled_by_club") else None,
    })


async def seed_booking(case: LifecycleCase, starts_at: datetime, *, status="booked") -> UUID:
    session_id = await seed_session(starts_at)
    async with database_owner() as engine:
        async with engine.begin() as connection:
            return await insert_booking(connection, case, session_id, status=status)


@asynccontextmanager
async def reject_membership_status(membership_id: UUID, status: str):
    assert status in ("frozen", "cancelled")
    name = f"test_lifecycle_{uuid4().hex}"
    async with database_owner() as engine:
        async with engine.begin() as connection:
            await connection.execute(text(
                f"ALTER TABLE public.memberships ADD CONSTRAINT {name} "
                f"CHECK (id <> '{membership_id}' OR status <> '{status}') NOT VALID"
            ))
        try:
            yield
        finally:
            async with engine.begin() as connection:
                await connection.execute(text(
                    f"ALTER TABLE public.memberships DROP CONSTRAINT {name}"
                ))
