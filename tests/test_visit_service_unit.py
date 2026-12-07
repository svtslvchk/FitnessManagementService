"""Pure orchestration tests for B's integration with A's atomic usage service.

These mocks model a single shared UnitOfWork; DB locking/grants are tested by
running the full Docker suite against the project's *_test database.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.exceptions.membership_usage import (
    InsufficientVisitsError, MembershipUsageConflictError,
    MembershipUsageIntegrityError,
)
from app.exceptions.membership import MembershipAccessDeniedError, MembershipLifecycleRetryError
from app.exceptions.visit import (
    VisitAccessDeniedError, VisitConflictError, VisitIntegrityError,
    VisitNotFoundError, VisitRetryError,
)
from app.schemas.class_booking import ClassBookingReadSchema
from app.schemas.visit import VisitReadSchema
from app.services import visit_service as module

NOW = datetime(2032, 1, 15, 13, 0, tzinfo=timezone.utc)


class Store:
    def __init__(self):
        self.client = SimpleNamespace(id=uuid4())
        self.trainer = SimpleNamespace(id=uuid4(), role="trainer", is_active=True)
        self.other_trainer = SimpleNamespace(id=uuid4(), role="trainer", is_active=True)
        self.admin = SimpleNamespace(id=uuid4(), role="admin", is_active=True)
        self.visitor = SimpleNamespace(id=self.client.id, role="client", is_active=True)
        self.session = SimpleNamespace(
            id=uuid4(), trainer_id=self.trainer.id,
            starts_at=NOW - timedelta(hours=2), ends_at=NOW - timedelta(hours=1),
            status="scheduled",
        )
        self.booking = SimpleNamespace(
            id=uuid4(), user_id=self.client.id, session_id=self.session.id,
            membership_id=uuid4(), status="booked", booked_at=NOW - timedelta(days=1),
            cancelled_at=None,
        )
        self.visit = None
        self.debit = None
        self.calls = []
        self.fail = None
        self.commits = 0


class FakeUow:
    def __init__(self, store):
        self.store = store
        self.snap_status = store.booking.status
        self.snap_visit = store.visit
        self.snap_debit = store.debit
        self.committed = False
        self.session = self
        self.users = SimpleNamespace(get_by_id_for_update=self.lock_user)
        self.class_sessions = SimpleNamespace(
            get_by_id=self.read_session, get_by_id_for_update=self.lock_session,
        )
        self.class_bookings = SimpleNamespace(
            get_by_id=self.read_booking, get_by_id_for_update=self.lock_booking,
            lock_membership=self.lock_membership,
        )
        self.membership_usage = SimpleNamespace(get_debit_by_booking_id=self.get_debit)
        self.visits = SimpleNamespace(get_by_booking_id=self.get_visit)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        if not self.committed:
            self.store.booking.status = self.snap_status
            self.store.visit = self.snap_visit
            self.store.debit = self.snap_debit

    async def flush(self):
        self.store.calls.append("flush")

    async def commit(self):
        self.store.commits += 1
        self.committed = True
        self.store.calls.append("commit")

    async def read_booking(self, booking_id):
        return self.store.booking if booking_id == self.store.booking.id else None

    async def read_session(self, session_id):
        return self.store.session if session_id == self.store.session.id else None

    async def lock_user(self, user_id):
        self.store.calls.append("users")
        return self.store.client if user_id == self.store.client.id else None

    async def lock_session(self, session_id):
        self.store.calls.append("class_sessions")
        return await self.read_session(session_id)

    async def lock_membership(self, user_id, membership_id):
        self.store.calls.append("memberships")
        if user_id == self.store.client.id and membership_id == self.store.booking.membership_id:
            return membership_id
        return None

    async def lock_booking(self, booking_id):
        self.store.calls.append("class_bookings")
        return await self.read_booking(booking_id)

    async def get_debit(self, booking_id):
        return self.store.debit if booking_id == self.store.booking.id else None

    async def get_visit(self, booking_id):
        return self.store.visit if booking_id == self.store.booking.id else None


class FakeUsageService:
    def __init__(self, uow):
        self.uow = uow

    async def register_check_in(self, booking_id, actor_id):
        s = self.uow.store
        s.calls.append("register_check_in")
        if s.fail:
            raise s.fail
        if s.booking.status == "booked":
            s.booking.status = "attended"
            s.visit = SimpleNamespace(
                id=uuid4(), booking_id=booking_id,
                checked_in_at=NOW, checked_in_by=actor_id,
            )
            s.debit = SimpleNamespace(
                id=uuid4(), booking_id=booking_id,
                membership_id=s.booking.membership_id, reason="check_in", delta=-1,
            )
        elif s.booking.status != "attended":
            raise MembershipUsageConflictError(booking_id)
        return s.debit

    async def write_off_visit(self, booking_id):
        s = self.uow.store
        s.calls.append("write_off_visit")
        if s.fail:
            raise s.fail
        assert s.booking.status == "no_show"
        s.debit = SimpleNamespace(
            id=uuid4(), booking_id=booking_id,
            membership_id=s.booking.membership_id, reason="no_show", delta=-1,
        )
        return s.debit


@pytest.fixture
def scenario(monkeypatch):
    s = Store()
    monkeypatch.setattr(module, "MembershipUsageService", FakeUsageService)
    service = module.VisitService(lambda: FakeUow(s), clock=lambda: NOW)
    return s, service


async def test_check_in_calls_A_atomically_and_returns_visit(scenario):
    s, service = scenario
    result = await service.record_attendance(booking_id=s.booking.id, actor=s.trainer, outcome="attended")
    assert isinstance(result, VisitReadSchema)
    assert result.checked_in_by == s.trainer.id
    assert s.booking.status == "attended" and s.visit is not None
    assert s.debit.reason == "check_in"
    assert s.calls == ["register_check_in", "commit"]
    assert s.commits == 1


async def test_check_in_retry_returns_same_visit_and_no_second_debit(scenario):
    s, service = scenario
    a = await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")
    first_debit = s.debit.id
    b = await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")
    assert a == b and s.debit.id == first_debit and s.commits == 2


async def test_no_show_locks_in_project_order_and_calls_A(scenario):
    s, service = scenario
    result = await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")
    assert isinstance(result, ClassBookingReadSchema)
    assert result.status == "no_show" and s.visit is None
    assert s.debit.reason == "no_show" and s.commits == 1
    assert s.calls == ["users", "class_sessions", "memberships", "class_bookings", "flush", "write_off_visit", "commit"]


async def test_no_show_retry_does_not_call_A_again(scenario):
    s, service = scenario
    await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")
    calls = len(s.calls)
    await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")
    assert "write_off_visit" not in s.calls[calls:]
    assert s.commits == 1


async def test_no_show_missing_ledger_is_not_treated_as_success(scenario):
    s, service = scenario
    s.booking.status = "no_show"
    with pytest.raises(VisitIntegrityError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")
    assert s.commits == 0


@pytest.mark.parametrize("outcome", ["attended", "no_show"])
async def test_unrelated_trainer_denied(scenario, outcome):
    s, service = scenario
    with pytest.raises(VisitAccessDeniedError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.other_trainer, outcome=outcome)
    assert s.commits == 0 and s.debit is None


@pytest.mark.parametrize("outcome", ["attended", "no_show"])
async def test_client_denied(scenario, outcome):
    s, service = scenario
    with pytest.raises(VisitAccessDeniedError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.visitor, outcome=outcome)
    assert s.commits == 0


@pytest.mark.parametrize("outcome", ["attended", "no_show"])
async def test_missing_booking(scenario, outcome):
    s, service = scenario
    with pytest.raises(VisitNotFoundError):
        await service.record_attendance(booking_id=uuid4(), actor=s.admin, outcome=outcome)
    assert s.commits == 0


@pytest.mark.parametrize("status", ["attended", "cancelled", "cancelled_by_club"])
async def test_no_show_rejects_non_booked(scenario, status):
    s, service = scenario
    s.booking.status = status
    with pytest.raises(VisitConflictError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")


async def test_no_show_rejects_early_processing(scenario):
    s, _ = scenario
    s.session.ends_at = NOW + timedelta(hours=1)
    service = module.VisitService(lambda: FakeUow(s), clock=lambda: NOW)
    with pytest.raises(VisitConflictError, match="after the session ends"):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")


async def test_no_show_rejects_cancelled_session(scenario):
    s, service = scenario
    s.session.status = "cancelled"
    with pytest.raises(VisitConflictError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")


@pytest.mark.parametrize("error_type,expected", [
    (InsufficientVisitsError, VisitConflictError),
    (MembershipUsageConflictError, VisitConflictError),
    (MembershipUsageIntegrityError, VisitIntegrityError),
    (MembershipAccessDeniedError, VisitAccessDeniedError),
    (MembershipLifecycleRetryError, VisitRetryError),
])
@pytest.mark.parametrize("outcome", ["attended", "no_show"])
async def test_A_failure_rolls_back_B_status(scenario, error_type, expected, outcome):
    s, service = scenario
    s.fail = error_type(s.booking.id)
    with pytest.raises(expected):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome=outcome)
    assert s.booking.status == "booked"
    assert s.visit is None and s.debit is None and s.commits == 0


async def test_check_in_incompatible_booking_rejected(scenario):
    s, service = scenario
    s.booking.status = "no_show"
    with pytest.raises(VisitConflictError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")


async def test_check_in_rejects_wrong_ledger_values(scenario, monkeypatch):
    s, service = scenario

    async def bad_debit(self, booking_id, actor_id):
        self.uow.store.booking.status = "attended"
        return SimpleNamespace(booking_id=booking_id, reason="no_show", delta=-1)

    monkeypatch.setattr(FakeUsageService, "register_check_in", bad_debit)
    with pytest.raises(VisitIntegrityError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")
    assert s.booking.status == "booked" and s.commits == 0


async def test_get_visit_access_rules(scenario):
    s, service = scenario
    await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")
    assert await service.get_visit_by_booking_id(s.booking.id, actor=s.admin)
    assert await service.get_visit_by_booking_id(s.booking.id, actor=s.trainer)
    assert await service.get_visit_by_booking_id(s.booking.id, actor=s.visitor)
    with pytest.raises(VisitNotFoundError):
        await service.get_visit_by_booking_id(s.booking.id, actor=s.other_trainer)


async def test_no_show_does_not_create_visit(scenario):
    s, service = scenario
    await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="no_show")
    with pytest.raises(VisitNotFoundError):
        await service.get_visit_by_booking_id(s.booking.id, actor=s.admin)


async def test_inactive_admin_denied(scenario):
    s, service = scenario
    s.admin.is_active = False
    with pytest.raises(VisitAccessDeniedError):
        await service.record_attendance(booking_id=s.booking.id, actor=s.admin, outcome="attended")
