"""Атомарные операции бронирования без изменения visits_left и membership_usage.

Порядок блокировок: users → class_sessions → memberships → class_bookings.
Статус абонемента и число резервов предоставляет репозиторий абонементов.
"""

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from app.db.uow import UnitOfWork
from app.exceptions.class_booking import BookingConflictError, BookingNotFoundError, BookingRetryError
from app.exceptions.class_session import (
    ClassSessionNotFoundError, SessionInvalidScheduleError, SessionStatusConflictError,
)
from app.models import ClassBooking
from app.schemas.class_booking import (
    BookingStatus, ClassBookingCreateSchema, ClassBookingListSchema, ClassBookingReadSchema,
)
from app.schemas.class_session import ClassSessionReadSchema


def _read(row: ClassBooking) -> ClassBookingReadSchema:
    return ClassBookingReadSchema.model_validate(row)


def _sqlstate(error: DBAPIError) -> tuple[str | None, str | None]:
    pending: list[object] = [error.orig]
    seen: set[int] = set()
    while pending:
        source = pending.pop()
        if source is None or id(source) in seen:
            continue
        seen.add(id(source))
        state = getattr(source, "sqlstate", None)
        if state:
            return state, getattr(source, "constraint_name", None)
        pending.extend((getattr(source, "orig", None), getattr(source, "__cause__", None)))
    return None, None


def _translate_database_error(error: DBAPIError) -> None:
    state, constraint = _sqlstate(error)
    if state == "23505" and constraint == "ux_active_booking_per_user_session":
        raise BookingConflictError("Client already has an active booking for this session") from error
    if state in ("40001", "40P01"):
        raise BookingRetryError("Concurrent transaction; please retry") from error
    raise error


class ClassBookingService:
    def __init__(
        self, uow_factory: Callable[[], UnitOfWork],
        *, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.uow_factory = uow_factory
        self.clock = clock

    async def create_booking(
        self, client_id: UUID, data: ClassBookingCreateSchema,
    ) -> ClassBookingReadSchema:
        now = self.clock()
        try:
            async with self.uow_factory() as uow:
                assert (uow.users is not None and uow.class_sessions is not None
                        and uow.memberships is not None and uow.class_bookings is not None)
                user = await uow.users.get_by_id_for_update(client_id)
                if user is None or not user.is_active or user.role != "client":
                    raise BookingConflictError("Active client account required")
                session = await uow.class_sessions.get_by_id_for_update(data.session_id)
                if session is None:
                    raise ClassSessionNotFoundError(data.session_id)
                if session.status != "scheduled" or session.starts_at <= now:
                    raise BookingConflictError("Session is not open for booking")
                if await uow.class_bookings.get_active_for_user_session(client_id, session.id):
                    raise BookingConflictError("Client already booked this session")
                if await uow.class_bookings.count_booked_for_session(session.id) >= session.capacity:
                    raise BookingConflictError("No seats available")
                if await uow.class_bookings.has_overlapping_booking(
                    client_id, starts_at=session.starts_at, ends_at=session.ends_at,
                ):
                    raise BookingConflictError("Client already has an overlapping class")
                membership_id = await uow.class_bookings.lock_membership(client_id)
                membership = (await uow.memberships.get_by_id(membership_id)
                              if membership_id is not None else None)
                if membership is None or membership.user_id != client_id:
                    raise BookingConflictError("No active membership")
                effective_status = await uow.memberships.get_effective_status(membership.id, as_of=now)
                if (membership.status != "active" or effective_status != "active"
                        or membership.starts_at > now
                        or not membership.starts_at <= session.starts_at < membership.expires_at):
                    raise BookingConflictError("Membership is frozen, expired, or does not cover this session")
                reserved = await uow.memberships.count_booked(membership.id)
                if membership.visits_left - reserved <= 0:
                    raise BookingConflictError("No unreserved membership visits")
                row = await uow.class_bookings.create(
                    session_id=session.id, user_id=client_id, membership_id=membership.id,
                )
                result = _read(row)
                await uow.commit()
                return result
        except DBAPIError as error:
            _translate_database_error(error)

    async def get_booking(
        self, booking_id: UUID, *, actor_id: UUID, is_admin: bool = False,
    ) -> ClassBookingReadSchema:
        async with self.uow_factory() as uow:
            assert uow.class_bookings is not None
            row = await uow.class_bookings.get_by_id(booking_id)
            if row is None or (not is_admin and row.user_id != actor_id):
                raise BookingNotFoundError(booking_id)
            return _read(row)

    async def list_bookings(
        self, *, user_id: UUID | None, session_id: UUID | None = None,
        status: BookingStatus | None = None, limit: int = 20, offset: int = 0,
    ) -> ClassBookingListSchema:
        async with self.uow_factory() as uow:
            assert uow.class_bookings is not None
            items = await uow.class_bookings.get_all(
                user_id=user_id, session_id=session_id, status=status,
                limit=limit, offset=offset,
            )
            total = await uow.class_bookings.count(
                user_id=user_id, session_id=session_id, status=status,
            )
            return ClassBookingListSchema(
                items=[_read(row) for row in items], total=total,
                limit=limit, offset=offset,
            )

    async def cancel_booking(self, client_id: UUID, booking_id: UUID) -> ClassBookingReadSchema:
        now = self.clock()
        try:
            async with self.uow_factory() as uow:
                assert (uow.users is not None and uow.class_sessions is not None
                        and uow.memberships is not None and uow.class_bookings is not None)
                # Чтение без блокировки только для получения идентификаторов, не для принятия решений.
                snapshot = await uow.class_bookings.get_by_id(booking_id)
                if snapshot is None or snapshot.user_id != client_id:
                    raise BookingNotFoundError(booking_id)
                user = await uow.users.get_by_id_for_update(client_id)
                if user is None or not user.is_active or user.role != "client":
                    raise BookingConflictError("Active client account required")
                session = await uow.class_sessions.get_by_id_for_update(snapshot.session_id)
                if session is None:
                    raise BookingRetryError("Session changed concurrently")
                locked_membership_id = await uow.class_bookings.lock_membership(
                    client_id, snapshot.membership_id,
                )
                membership = (await uow.memberships.get_by_id(snapshot.membership_id)
                              if locked_membership_id is not None else None)
                row = await uow.class_bookings.get_by_id_for_update(booking_id)
                if (row is None or row.session_id != snapshot.session_id
                        or row.user_id != client_id or row.membership_id != snapshot.membership_id
                        or membership is None or membership.user_id != client_id):
                    raise BookingRetryError("Booking changed concurrently")
                if row.status == "cancelled":
                    return _read(row)  # Повторный вызов не создаёт списание или запись аудита.
                if row.status != "booked":
                    raise BookingConflictError("Only active reservations can be cancelled")
                if session.status != "scheduled" or now > session.starts_at - timedelta(hours=2):
                    raise BookingConflictError("Client cancellation closes two hours before start")
                await uow.class_bookings.cancel(row, status="cancelled", at=now)
                result = _read(row)
                await uow.commit()
                return result
        except DBAPIError as error:
            _translate_database_error(error)

    async def cancel_session_by_club(self, session_id: UUID) -> ClassSessionReadSchema:
        """Атомарная отмена запланированного занятия и всех его активных бронирований.

        Списания не изменяются; посещение резервируют только записи со статусом booked.
        Если между чтением и блокировкой занятия появились новые бронирования, операцию нужно повторить.
        """
        now = self.clock()
        try:
            async with self.uow_factory() as uow:
                assert (uow.users is not None and uow.class_sessions is not None
                        and uow.memberships is not None and uow.class_bookings is not None)
                # Сначала получаем идентификаторы, затем блокируем пользователей в порядке UUID.
                snapshot = await uow.class_bookings.get_booked_for_session(session_id)
                for user_id in sorted({row.user_id for row in snapshot}):
                    if await uow.users.get_by_id_for_update(user_id) is None:
                        raise BookingRetryError("Booking owner changed concurrently")
                session = await uow.class_sessions.get_by_id_for_update(session_id)
                if session is None:
                    raise ClassSessionNotFoundError(session_id)
                if session.status == "cancelled":
                    return ClassSessionReadSchema.model_validate(session)
                if session.status != "scheduled":
                    raise SessionStatusConflictError("Completed sessions cannot be cancelled")
                if session.starts_at <= now:
                    raise SessionInvalidScheduleError("Started sessions cannot be cancelled")
                current = await uow.class_bookings.get_booked_for_session(session_id)
                if {(r.id, r.user_id, r.membership_id) for r in current} != {
                    (r.id, r.user_id, r.membership_id) for r in snapshot
                }:
                    raise BookingRetryError("Booking set changed; retry club cancellation")
                for membership_id in sorted({row.membership_id for row in current}):
                    owner_id = next(row.user_id for row in current if row.membership_id == membership_id)
                    locked = await uow.class_bookings.lock_membership(owner_id, membership_id)
                    if locked != membership_id:
                        raise BookingRetryError("Membership disappeared concurrently")
                for row in sorted(current, key=lambda item: item.id):
                    locked = await uow.class_bookings.get_by_id_for_update(row.id)
                    if (locked is None or locked.status != "booked"
                            or locked.user_id != row.user_id
                            or locked.membership_id != row.membership_id
                            or locked.session_id != session_id):
                        raise BookingRetryError("Booking changed; retry club cancellation")
                    await uow.class_bookings.cancel(locked, status="cancelled_by_club", at=now)
                await uow.class_sessions.cancel(session)
                result = ClassSessionReadSchema.model_validate(session)
                await uow.commit()
                return result
        except DBAPIError as error:
            _translate_database_error(error)
