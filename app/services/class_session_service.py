"""Безопасное составление расписания. Изменения бронирований и посещений выполняются другими сервисами.

Ограничения EXCLUDE USING GiST в PostgreSQL окончательно защищают от пересечений. Сервис блокирует ресурсы и преобразует ошибки пересечения в HTTP 409.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from app.db.uow import UnitOfWork
from app.exceptions.class_session import (
    ClassSessionNotFoundError,
    SessionCapacityError,
    SessionHasBookingsError,
    SessionInvalidScheduleError,
    SessionOverlapError,
    SessionStatusConflictError,
    SessionUnavailableResourceError,
)
from app.models import ClassSession
from app.schemas.class_session import (
    ClassSessionCreateSchema, ClassSessionListSchema,
    ClassSessionReadSchema, ClassSessionUpdateSchema,
    SessionSortOrder, SessionStatus,
)


def _constraint_is(error: DBAPIError, sqlstate: str, *constraints: str) -> bool:
    pending: list[object] = [error.orig]
    seen: set[int] = set()
    while pending:
        obj = pending.pop()
        if obj is None or id(obj) in seen:
            continue
        seen.add(id(obj))
        if (getattr(obj, "sqlstate", None) == sqlstate
                and getattr(obj, "constraint_name", None) in constraints):
            return True
        pending.extend((getattr(obj, "__cause__", None), getattr(obj, "orig", None)))
    return False


def _raise_overlap(error: DBAPIError) -> None:
    if _constraint_is(error, "23P01", "ex_room_session_overlap", "ex_trainer_session_overlap"):
        raise SessionOverlapError("Room or trainer is occupied during that interval") from error
    raise error


def _read(row: ClassSession) -> ClassSessionReadSchema:
    return ClassSessionReadSchema.model_validate(row)


class ClassSessionService:
    def __init__(
        self, uow_factory: Callable[[], UnitOfWork],
        *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.uow_factory = uow_factory
        self.clock = clock

    @staticmethod
    def _check_period(starts_at: datetime, ends_at: datetime, now: datetime) -> None:
        if starts_at <= now or ends_at <= starts_at:
            raise SessionInvalidScheduleError("The session must start in the future and end later")

    @staticmethod
    async def _check_resources(
        uow: UnitOfWork, *, trainer_id: UUID, class_type_id: int,
        room_id: int, capacity: int, locked_user: object,
    ) -> object:
        assert (
            uow.trainers is not None and uow.class_types is not None
            and uow.rooms is not None and uow.trainer_specializations is not None
        )
        # Пользователь уже заблокирован вызывающим кодом до блокировки занятия.
        if (locked_user is None or locked_user.role != "trainer"
                or not locked_user.is_active):
            raise SessionUnavailableResourceError("Trainer account is unavailable")
        trainer = await uow.trainers.get_by_id_for_update(trainer_id)
        if trainer is None or not trainer.is_available:
            raise SessionUnavailableResourceError("Trainer profile is unavailable")
        class_type = await uow.class_types.get_by_id_for_update(class_type_id)
        if class_type is None or not class_type.is_active:
            raise SessionUnavailableResourceError("Class type is unavailable")
        room = await uow.rooms.get_by_id_for_update(room_id)
        if room is None or not room.is_active:
            raise SessionUnavailableResourceError("Room is unavailable")
        if capacity > room.capacity:
            raise SessionCapacityError("Session capacity exceeds room capacity")
        # Блокировки пользователя и профиля тренера согласуют удаление специализации и запись в расписание.
        # Саму связь не блокируем: у fitness_app нет права UPDATE
        # на trainer_specializations, необходимого для SELECT FOR UPDATE.
        if await uow.trainer_specializations.get_by_pair(
            trainer_id, class_type_id,
        ) is None:
            raise SessionUnavailableResourceError("Trainer lacks the required specialization")
        return class_type

    async def create_session(self, data: ClassSessionCreateSchema) -> ClassSessionReadSchema:
        now = self.clock()
        if data.starts_at <= now:
            raise SessionInvalidScheduleError("The session must start in the future")
        try:
            async with self.uow_factory() as uow:
                assert uow.users is not None and uow.class_sessions is not None
                user = await uow.users.get_by_id_for_update(data.trainer_id)
                class_type = await self._check_resources(
                    uow, trainer_id=data.trainer_id, class_type_id=data.class_type_id,
                    room_id=data.room_id, capacity=data.capacity, locked_user=user,
                )
                try:
                    ends_at = (data.ends_at if data.ends_at is not None
                               else data.starts_at + timedelta(minutes=class_type.default_duration_minutes))
                except OverflowError as error:
                    raise SessionInvalidScheduleError("Duration is outside supported calendar range") from error
                self._check_period(data.starts_at, ends_at, now)
                row = await uow.class_sessions.create(
                    class_type_id=data.class_type_id, trainer_id=data.trainer_id,
                    room_id=data.room_id, starts_at=data.starts_at,
                    ends_at=ends_at, capacity=data.capacity,
                )
                result = _read(row)
                await uow.commit()
                return result
        except DBAPIError as error:
            _raise_overlap(error)

    async def get_session(
        self, session_id: UUID, *, include_history: bool = False,
    ) -> ClassSessionReadSchema:
        async with self.uow_factory() as uow:
            assert uow.class_sessions is not None
            row = await uow.class_sessions.get_by_id(session_id)
            if row is None or (not include_history and
                               (row.status != "scheduled" or row.starts_at <= self.clock())):
                raise ClassSessionNotFoundError(session_id)
            return _read(row)

    async def list_sessions(
        self, *, include_history: bool = False,
        status: SessionStatus | None = None, trainer_id: UUID | None = None,
        room_id: int | None = None, class_type_id: int | None = None,
        starts_from: datetime | None = None, starts_before: datetime | None = None,
        limit: int = 20, offset: int = 0, sort_order: SessionSortOrder = "asc",
    ) -> ClassSessionListSchema:
        if not include_history:
            if status is not None and status != "scheduled":
                return ClassSessionListSchema(items=[], total=0, limit=limit, offset=offset)
            status = "scheduled"
            now = self.clock()
            if starts_from is None or starts_from < now:
                starts_from = now
        if (starts_from is not None and starts_before is not None
                and starts_before <= starts_from):
            return ClassSessionListSchema(items=[], total=0, limit=limit, offset=offset)
        filters = dict(
            status=status, trainer_id=trainer_id, room_id=room_id,
            class_type_id=class_type_id, starts_from=starts_from,
            starts_before=starts_before,
        )
        async with self.uow_factory() as uow:
            assert uow.class_sessions is not None
            items = await uow.class_sessions.get_all(
                **filters, limit=limit, offset=offset, sort_order=sort_order,
            )
            total = await uow.class_sessions.count(**filters)
            return ClassSessionListSchema(
                items=[_read(item) for item in items], total=total,
                limit=limit, offset=offset,
            )

    async def update_session(
        self, session_id: UUID, data: ClassSessionUpdateSchema,
    ) -> ClassSessionReadSchema:
        changes = data.model_dump(exclude_unset=True)
        now = self.clock()
        try:
            async with self.uow_factory() as uow:
                assert uow.users is not None and uow.class_sessions is not None
                # Чтение без блокировки позволяет сначала заблокировать пользователей-тренеров,
                # затем занятие согласно общему порядку блокировок.
                snapshot = await uow.class_sessions.get_by_id(session_id)
                if snapshot is None:
                    raise ClassSessionNotFoundError(session_id)
                old_trainer = snapshot.trainer_id
                target_trainer = changes.get("trainer_id", old_trainer)
                users = {}
                for user_id in sorted({old_trainer, target_trainer}):
                    users[user_id] = await uow.users.get_by_id_for_update(user_id)
                row = await uow.class_sessions.get_by_id_for_update(session_id)
                if row is None:
                    raise ClassSessionNotFoundError(session_id)
                if row.trainer_id != old_trainer:
                    raise SessionStatusConflictError("Concurrent trainer reassignment; please retry")
                if row.status != "scheduled":
                    raise SessionStatusConflictError("Only scheduled sessions can be edited")
                if row.starts_at <= now:
                    raise SessionInvalidScheduleError("Started sessions cannot be edited")
                if await uow.class_sessions.has_any_bookings(session_id):
                    raise SessionHasBookingsError("Cannot edit a session with booking history")
                class_type_id = changes.get("class_type_id", row.class_type_id)
                room_id = changes.get("room_id", row.room_id)
                capacity = changes.get("capacity", row.capacity)
                await self._check_resources(
                    uow, trainer_id=target_trainer, class_type_id=class_type_id,
                    room_id=room_id, capacity=capacity,
                    locked_user=users[target_trainer],
                )
                starts_at = changes.get("starts_at", row.starts_at)
                if "starts_at" in changes and "ends_at" not in changes:
                    # При изменении только начала сохраняется исходная длительность занятия.
                    try:
                        ends_at = starts_at + (row.ends_at - row.starts_at)
                    except OverflowError as error:
                        raise SessionInvalidScheduleError("Interval exceeds supported calendar range") from error
                    changes["ends_at"] = ends_at
                else:
                    ends_at = changes.get("ends_at", row.ends_at)
                self._check_period(starts_at, ends_at, now)
                if changes:
                    await uow.class_sessions.update(row, changes)
                result = _read(row)
                await uow.commit()
                return result
        except DBAPIError as error:
            _raise_overlap(error)

    async def cancel_session(self, session_id: UUID) -> ClassSessionReadSchema:
        """Отмена занятия без истории бронирований; согласованная отмена клубом выполняется сервисом бронирований."""
        async with self.uow_factory() as uow:
            assert uow.class_sessions is not None
            row = await uow.class_sessions.get_by_id_for_update(session_id)
            if row is None:
                raise ClassSessionNotFoundError(session_id)
            if row.status == "cancelled":
                return _read(row)  # Повторный вызов не меняет состояние.
            if row.status != "scheduled":
                raise SessionStatusConflictError("Completed sessions cannot be cancelled")
            if row.starts_at <= self.clock():
                raise SessionInvalidScheduleError("Started sessions cannot be cancelled")
            if await uow.class_sessions.has_any_bookings(session_id):
                raise SessionHasBookingsError("Club cancellation of booked sessions requires coordinated booking updates")
            await uow.class_sessions.cancel(row)
            result = _read(row)
            await uow.commit()
            return result
