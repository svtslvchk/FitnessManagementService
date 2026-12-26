"""Модульные проверки правил бронирования, порядка блокировок и управления транзакциями.

Конкурентный доступ к PostgreSQL дополнительно проверяется интеграционными тестами.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.exceptions.class_booking import BookingConflictError, BookingNotFoundError, BookingRetryError
from app.exceptions.class_session import SessionInvalidScheduleError
from app.models import ClassBooking, ClassSession, Membership, User
from app.schemas.class_booking import ClassBookingCreateSchema
from app.services.class_booking_service import ClassBookingService

NOW = datetime(2032, 1, 15, 9, 0, tzinfo=timezone.utc)
START = NOW + timedelta(hours=5)


class FakeUsers:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, user_id):
        self.uow.locks.append(("user", user_id))
        return self.items.get(user_id)


class FakeSessions:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, session_id):
        self.uow.locks.append(("session", session_id))
        return self.items.get(session_id)

    async def cancel(self, row):
        row.status = "cancelled"


class FakeMemberships:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}
        self.client_membership = {}
        self.effect = "active"
        self.booked = 0

    async def get_effective_status(self, membership_id, *, as_of):
        assert as_of == NOW
        return self.effect

    async def count_booked(self, membership_id):
        return self.booked

    async def get_by_id(self, membership_id):
        return self.items.get(membership_id)


class FakeBookings:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}
        self.seats = 0
        self.overlap = False
        self.raced = False
        self.created = 0
        self.mutations = []

    async def lock_membership(self, user_id, membership_id=None):
        if membership_id is None:
            row = self.uow.memberships.client_membership.get(user_id)
        else:
            row = self.uow.memberships.items.get(membership_id)
            if row is not None and row.user_id != user_id:
                row = None
        self.uow.locks.append(("membership", row.id if row else None))
        return row.id if row else None

    async def get_active_for_user_session(self, user_id, session_id):
        return next((r for r in self.items.values() if (
            r.user_id == user_id and r.session_id == session_id
            and r.status in ("booked", "attended", "no_show")
        )), None)

    async def count_booked_for_session(self, session_id):
        return self.seats + sum(
            row.status == "booked" and row.session_id == session_id
            for row in self.items.values()
        )

    async def has_overlapping_booking(self, user_id, *, starts_at, ends_at):
        return self.overlap

    async def create(self, *, session_id, user_id, membership_id):
        row = ClassBooking(
            id=uuid4(), session_id=session_id, user_id=user_id,
            membership_id=membership_id, status="booked", booked_at=NOW,
            cancelled_at=None,
        )
        self.items[row.id] = row
        self.created += 1
        return row

    async def get_by_id(self, booking_id):
        return self.items.get(booking_id)

    async def get_by_id_for_update(self, booking_id):
        self.uow.locks.append(("booking", booking_id))
        return self.items.get(booking_id)

    async def get_booked_for_session(self, session_id):
        found = [i for i in self.items.values() if i.session_id == session_id and i.status == "booked"]
        if self.raced:
            self.raced = False
            return [] if found else [ClassBooking(
                id=uuid4(), session_id=session_id, user_id=uuid4(), membership_id=uuid4(),
                status="booked", booked_at=NOW, cancelled_at=None,
            )]
        return found

    async def cancel(self, row, *, status, at):
        assert status in ("cancelled", "cancelled_by_club")
        row.status, row.cancelled_at = status, at
        self.mutations.append(row.id)

    async def get_all(self, *, user_id, session_id, status, limit, offset):
        items = [r for r in self.items.values() if (
            (user_id is None or r.user_id == user_id)
            and (session_id is None or r.session_id == session_id)
            and (status is None or r.status == status)
        )]
        return items[offset:offset+limit]

    async def count(self, *, user_id, session_id, status):
        return len(await self.get_all(
            user_id=user_id, session_id=session_id, status=status, limit=10000, offset=0,
        ))


class FakeUow:
    def __init__(self):
        self.users = FakeUsers(self)
        self.class_sessions = FakeSessions(self)
        self.memberships = FakeMemberships(self)
        self.class_bookings = FakeBookings(self)
        self.locks = []
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def commit(self):
        self.commits += 1


def setup_data(uow, *, seats=15, visits=3, status="active"):
    client_id, membership_id, session_id, trainer_id = uuid4(), uuid4(), uuid4(), uuid4()
    uow.users.items[client_id] = User(
        id=client_id, role="client", is_active=True,
        full_name="Client", email="test@example.com", password_hash="fake",
    )
    uow.class_sessions.items[session_id] = ClassSession(
        id=session_id, class_type_id=1, trainer_id=trainer_id, room_id=1,
        status="scheduled", capacity=seats, starts_at=START, ends_at=START+timedelta(hours=1),
        created_at=NOW,
    )
    membership = Membership(
        id=membership_id, user_id=client_id, plan_id=1, purchased_price=1000,
        purchased_duration_days=20, purchased_visit_limit=10,
        purchased_freeze_days_limit=0, visits_left=visits, status=status,
        starts_at=NOW-timedelta(days=1), expires_at=START+timedelta(days=10),
        created_at=NOW,
    )
    uow.memberships.items[membership_id] = membership
    uow.memberships.client_membership[client_id] = membership
    return client_id, membership_id, session_id


def service(uow, *, now=NOW):
    return ClassBookingService(lambda: uow, clock=lambda: now)


def input_data(session_id):
    return ClassBookingCreateSchema(session_id=session_id)


@pytest.mark.asyncio
async def test_book_reserves_without_debit_and_correct_lock_order():
    uow = FakeUow()
    user_id, membership_id, session_id = setup_data(uow)
    before = uow.memberships.items[membership_id].visits_left
    item = await service(uow).create_booking(user_id, input_data(session_id))
    assert item.membership_id == membership_id and item.status == "booked"
    assert uow.memberships.items[membership_id].visits_left == before
    assert [name for name, _ in uow.locks] == ["user", "session", "membership"]
    assert uow.commits == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", [
    "wrong_role", "inactive", "no_membership", "frozen", "effective_frozen",
    "expired", "not_covered", "no_visits", "all_reserved", "full_session",
    "overlap", "duplicate", "cancelled_session", "past_session",
])
async def test_book_rejects_invalid_state(problem):
    uow = FakeUow()
    user_id, membership_id, session_id = setup_data(uow)
    membership = uow.memberships.items[membership_id]
    session = uow.class_sessions.items[session_id]
    if problem == "wrong_role":
        uow.users.items[user_id].role = "trainer"
    elif problem == "inactive":
        uow.users.items[user_id].is_active = False
    elif problem == "no_membership":
        uow.memberships.client_membership.clear()
    elif problem == "frozen":
        membership.status = "frozen"
    elif problem == "effective_frozen":
        uow.memberships.effect = "frozen"
    elif problem == "expired":
        membership.expires_at = NOW-timedelta(seconds=1)
    elif problem == "not_covered":
        membership.expires_at = START-timedelta(seconds=1)
    elif problem == "no_visits":
        membership.visits_left = 0
    elif problem == "all_reserved":
        uow.memberships.booked = 3
    elif problem == "full_session":
        uow.class_bookings.seats = session.capacity
    elif problem == "overlap":
        uow.class_bookings.overlap = True
    elif problem == "duplicate":
        await uow.class_bookings.create(session_id=session_id, user_id=user_id, membership_id=membership_id)
    elif problem == "cancelled_session":
        session.status = "cancelled"
    elif problem == "past_session":
        session.starts_at = NOW-timedelta(hours=1)
    with pytest.raises(BookingConflictError):
        await service(uow).create_booking(user_id, input_data(session_id))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_cancel_before_two_hours_and_idempotent():
    uow = FakeUow()
    user_id, membership_id, session_id = setup_data(uow)
    item = await service(uow).create_booking(user_id, input_data(session_id))
    uow.locks.clear()
    result = await service(uow).cancel_booking(user_id, item.id)
    assert result.status == "cancelled" and result.cancelled_at == NOW
    assert uow.memberships.items[membership_id].visits_left == 3
    assert [name for name, _ in uow.locks] == ["user", "session", "membership", "booking"]
    again = await service(uow, now=START).cancel_booking(user_id, item.id)
    assert again.status == "cancelled"
    assert len(uow.class_bookings.mutations) == 1


@pytest.mark.asyncio
async def test_cancel_exactly_two_hours_before_allowed():
    uow = FakeUow()
    user_id, _, session_id = setup_data(uow)
    item = await service(uow).create_booking(user_id, input_data(session_id))
    result = await service(uow, now=START-timedelta(hours=2)).cancel_booking(user_id, item.id)
    assert result.status == "cancelled"


@pytest.mark.asyncio
async def test_cancel_too_late_and_wrong_owner_and_terminal():
    uow = FakeUow()
    user_id, _, session_id = setup_data(uow)
    item = await service(uow).create_booking(user_id, input_data(session_id))
    with pytest.raises(BookingNotFoundError):
        await service(uow).cancel_booking(uuid4(), item.id)
    with pytest.raises(BookingConflictError):
        await service(uow, now=START-timedelta(minutes=119)).cancel_booking(user_id, item.id)
    uow.class_bookings.items[item.id].status = "attended"
    with pytest.raises(BookingConflictError):
        await service(uow).cancel_booking(user_id, item.id)


@pytest.mark.asyncio
async def test_booking_visibility_and_list_filters():
    uow = FakeUow()
    user_id, _, session_id = setup_data(uow)
    item = await service(uow).create_booking(user_id, input_data(session_id))
    assert (await service(uow).get_booking(item.id, actor_id=user_id)).id == item.id
    with pytest.raises(BookingNotFoundError):
        await service(uow).get_booking(item.id, actor_id=uuid4())
    assert (await service(uow).get_booking(item.id, actor_id=uuid4(), is_admin=True)).id == item.id
    my_bookings = await service(uow).list_bookings(user_id=user_id)
    assert my_bookings.total == 1 and len(my_bookings.items) == 1
    assert (await service(uow).list_bookings(user_id=user_id, status="cancelled")).total == 0


@pytest.mark.asyncio
async def test_club_cancel_atomic_and_lock_order():
    uow = FakeUow()
    user_id, membership_id, session_id = setup_data(uow)
    booked = await service(uow).create_booking(user_id, input_data(session_id))
    uow.locks.clear()
    session = await service(uow).cancel_session_by_club(session_id)
    assert session.status == "cancelled"
    assert uow.class_bookings.items[booked.id].status == "cancelled_by_club"
    assert uow.class_bookings.items[booked.id].cancelled_at == NOW
    assert [name for name, _ in uow.locks] == ["user", "session", "membership", "booking"]
    assert uow.memberships.items[membership_id].visits_left == 3
    again = await service(uow).cancel_session_by_club(session_id)
    assert again.status == "cancelled"


@pytest.mark.asyncio
async def test_club_cancel_refuses_concurrent_booking_snapshot():
    uow = FakeUow()
    _, _, session_id = setup_data(uow)
    # Первое чтение не возвращает строк, при втором появляется ещё одно бронирование.
    responses = [[], [ClassBooking(
        id=uuid4(), session_id=session_id, user_id=uuid4(), membership_id=uuid4(),
        status="booked", booked_at=NOW, cancelled_at=None,
    )]]
    async def fake_get(_):
        return responses.pop(0)
    uow.class_bookings.get_booked_for_session = fake_get
    with pytest.raises(BookingRetryError):
        await service(uow).cancel_session_by_club(session_id)
    assert uow.commits == 0
    assert uow.class_sessions.items[session_id].status == "scheduled"


@pytest.mark.asyncio
async def test_club_cancel_no_booking_and_reject_started():
    uow = FakeUow()
    _, _, session_id = setup_data(uow)
    result = await service(uow).cancel_session_by_club(session_id)
    assert result.status == "cancelled"
    uow.class_sessions.items[session_id].status = "scheduled"
    with pytest.raises(SessionInvalidScheduleError):
        await service(uow, now=START).cancel_session_by_club(session_id)
