"""B's visit orchestration against A's atomic membership-usage contract.

- Check-in is implemented by A's SECURITY DEFINER SQL function
  register_membership_check_in(booking_id, actor_id), which changes the booking,
  inserts the Visit, and debits the membership/ledger in ONE DB transaction.
- No-show is a B-owned booked -> no_show update, followed by A's
  write_off_visit(booking_id), inside B's ONE UnitOfWork.
- No code in B writes memberships.visits_left or membership_usage directly.

Lock order for no-show: users -> class_sessions -> memberships ->
class_bookings -> membership_usage. For check-in, A's SQL owns those locks.
"""

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy.exc import DBAPIError

from app.db.uow import UnitOfWork
from app.exceptions.membership import (
    MembershipAccessDeniedError, MembershipLifecycleRetryError,
    MembershipNotFoundError,
)
from app.exceptions.membership_usage import (
    InsufficientVisitsError, MembershipUsageBookingNotFoundError,
    MembershipUsageConflictError, MembershipUsageIntegrityError,
)
from app.exceptions.visit import (
    VisitAccessDeniedError, VisitConflictError, VisitIntegrityError,
    VisitNotFoundError, VisitRetryError,
)
from app.models import User
from app.schemas.class_booking import ClassBookingReadSchema
from app.schemas.visit import VisitReadSchema
from app.services.membership_usage_service import MembershipUsageService


def _database_error(error: DBAPIError) -> None:
    """Handle retryable database failures, without hiding unknown SQL errors."""
    pending: list[object] = [error.orig]
    seen: set[int] = set()
    while pending:
        source = pending.pop()
        if source is None or id(source) in seen:
            continue
        seen.add(id(source))
        if getattr(source, "sqlstate", None) in ("40001", "40P01"):
            raise VisitRetryError("Concurrent transaction; please retry") from error
        pending.extend((getattr(source, "orig", None), getattr(source, "__cause__", None)))
    raise error


class VisitService:
    def __init__(
        self,
        uow_factory: Callable[[], UnitOfWork],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.uow_factory = uow_factory
        self.clock = clock

    @staticmethod
    def _authorize(actor: User, trainer_id: UUID) -> None:
        if not actor.is_active:
            raise VisitAccessDeniedError("Active staff account required")
        if actor.role == "admin":
            return
        if actor.role == "trainer" and actor.id == trainer_id:
            return
        raise VisitAccessDeniedError("Only admin or the assigned trainer can record attendance")

    async def record_attendance(
        self, *, booking_id: UUID, actor: User, outcome: Literal["attended", "no_show"],
    ) -> VisitReadSchema | ClassBookingReadSchema:
        try:
            if outcome == "attended":
                return await self._check_in(booking_id, actor)
            if outcome == "no_show":
                return await self._mark_no_show(booking_id, actor)
            raise ValueError(f"Unsupported attendance outcome: {outcome}")
        except MembershipUsageBookingNotFoundError as error:
            raise VisitNotFoundError(booking_id) from error
        except MembershipAccessDeniedError as error:
            raise VisitAccessDeniedError("Only admin or the assigned trainer can record attendance") from error
        except MembershipNotFoundError as error:
            raise VisitConflictError("Booking membership no longer exists") from error
        except MembershipLifecycleRetryError as error:
            raise VisitRetryError("Concurrent transaction; please retry") from error
        except MembershipUsageIntegrityError as error:
            raise VisitIntegrityError("Membership usage integrity failure") from error
        except (InsufficientVisitsError, MembershipUsageConflictError) as error:
            raise VisitConflictError("Visit cannot be recorded for this booking") from error
        except DBAPIError as error:
            _database_error(error)

    async def _check_in(self, booking_id: UUID, actor: User) -> VisitReadSchema:
        """A's SQL owns ALL mutation, locking and debit; B owns the commit."""
        async with self.uow_factory() as uow:
            assert uow.class_bookings is not None and uow.class_sessions is not None
            assert uow.membership_usage is not None and uow.visits is not None
            # These are NON-locking lookups for early 404/403. A's SQL rechecks
            # both authorization and booking refs once all locks are held.
            booking = await uow.class_bookings.get_by_id(booking_id)
            if booking is None:
                raise VisitNotFoundError(booking_id)
            session = await uow.class_sessions.get_by_id(booking.session_id)
            if session is None:
                raise VisitNotFoundError(booking_id)
            self._authorize(actor, session.trainer_id)

            debit = await MembershipUsageService(uow).register_check_in(booking_id, actor.id)
            if debit.booking_id != booking_id or debit.reason != "check_in" or debit.delta != -1:
                raise VisitIntegrityError("Check-in ledger does not match the booking")
            visit = await uow.visits.get_by_booking_id(booking_id)
            if visit is None:
                raise VisitIntegrityError("Check-in did not create an attendance row")
            result = VisitReadSchema.model_validate(visit)
            await uow.commit()
            return result

    async def _mark_no_show(self, booking_id: UUID, actor: User) -> ClassBookingReadSchema:
        now = self.clock()
        async with self.uow_factory() as uow:
            assert (uow.users is not None and uow.class_sessions is not None
                    and uow.class_bookings is not None and uow.membership_usage is not None
                    and uow.visits is not None and uow.session is not None)
            # Non-locking snapshot for IDs only. All decisions use locked rows.
            snapshot = await uow.class_bookings.get_by_id(booking_id)
            if snapshot is None:
                raise VisitNotFoundError(booking_id)
            owner = await uow.users.get_by_id_for_update(snapshot.user_id)
            if owner is None:
                raise VisitRetryError("Booking owner changed concurrently")
            session = await uow.class_sessions.get_by_id_for_update(snapshot.session_id)
            if session is None:
                raise VisitRetryError("Session changed concurrently")
            self._authorize(actor, session.trainer_id)
            locked_membership_id = await uow.class_bookings.lock_membership(
                snapshot.user_id, snapshot.membership_id,
            )
            if locked_membership_id != snapshot.membership_id:
                raise VisitRetryError("Booking membership changed concurrently")
            row = await uow.class_bookings.get_by_id_for_update(booking_id)
            if (row is None or row.user_id != snapshot.user_id
                    or row.session_id != snapshot.session_id
                    or row.membership_id != snapshot.membership_id):
                raise VisitRetryError("Booking changed concurrently")

            if row.status == "no_show":
                # Identical requests are idempotent ONLY if debit exists.
                debit = await uow.membership_usage.get_debit_by_booking_id(booking_id)
                if (debit is None or debit.membership_id != row.membership_id
                        or debit.reason != "no_show"):
                    raise VisitIntegrityError("No-show booking has no matching debit")
                return ClassBookingReadSchema.model_validate(row)
            if row.status != "booked":
                raise VisitConflictError("Only booked reservations can be marked no-show")
            if session.status == "cancelled":
                raise VisitConflictError("Cancelled sessions cannot be marked no-show")
            if now <= session.ends_at:
                raise VisitConflictError("No-show can be recorded only after the session ends")
            if await uow.visits.get_by_booking_id(booking_id) is not None:
                raise VisitIntegrityError("A check-in already exists for this booking")

            # A's debit only accepts status no_show. This write and A's debit
            # belong to exactly the same UoW and roll back together on error.
            row.status = "no_show"
            await uow.session.flush()
            debit = await MembershipUsageService(uow).write_off_visit(booking_id)
            if (debit.booking_id != booking_id or debit.membership_id != row.membership_id
                    or debit.reason != "no_show" or debit.delta != -1):
                raise VisitIntegrityError("No-show ledger does not match the booking")
            result = ClassBookingReadSchema.model_validate(row)
            await uow.commit()
            return result

    async def get_visit_by_booking_id(self, booking_id: UUID, *, actor: User) -> VisitReadSchema:
        async with self.uow_factory() as uow:
            assert (uow.class_bookings is not None and uow.class_sessions is not None
                    and uow.visits is not None)
            booking = await uow.class_bookings.get_by_id(booking_id)
            if booking is None:
                raise VisitNotFoundError(booking_id)
            session = await uow.class_sessions.get_by_id(booking.session_id)
            if session is None:
                raise VisitNotFoundError(booking_id)
            if not (actor.is_active and (actor.role == "admin"
                    or (actor.role == "trainer" and actor.id == session.trainer_id)
                    or (actor.role == "client" and actor.id == booking.user_id))):
                raise VisitNotFoundError(booking_id)
            visit = await uow.visits.get_by_booking_id(booking_id)
            if visit is None:
                raise VisitNotFoundError(booking_id)
            return VisitReadSchema.model_validate(visit)
