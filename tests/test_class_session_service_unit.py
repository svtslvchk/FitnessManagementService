"""Модульные проверки расписания в памяти; ограничения EXCLUDE проверяются интеграционными тестами."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.exceptions.class_session import (
    ClassSessionNotFoundError, SessionCapacityError, SessionHasBookingsError,
    SessionInvalidScheduleError, SessionOverlapError, SessionStatusConflictError,
    SessionUnavailableResourceError,
)
from app.models import ClassSession, ClassType, Room, Trainer, TrainerSpecialization, User
from app.schemas.class_session import ClassSessionCreateSchema, ClassSessionUpdateSchema
from app.services.class_session_service import ClassSessionService

NOW = datetime(2032, 1, 15, 9, 0, tzinfo=timezone.utc)
START = NOW + timedelta(hours=2)


class FakeUsers:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, user_id):
        self.uow.locks.append(("user", user_id))
        return self.items.get(user_id)


class FakeTrainers:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, user_id):
        self.uow.locks.append(("trainer", user_id))
        return self.items.get(user_id)


class FakeClassTypes:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, class_type_id):
        self.uow.locks.append(("class_type", class_type_id))
        return self.items.get(class_type_id)


class FakeRooms:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, room_id):
        self.uow.locks.append(("room", room_id))
        return self.items.get(room_id)


class FakeSpecializations:
    def __init__(self, uow):
        self.uow = uow
        self.items = set()

    async def get_by_pair(self, trainer_id, class_type_id, *, for_update=False):
        assert for_update is False, "App role cannot SELECT FOR UPDATE on specialization links"
        self.uow.locks.append(("specialization", (trainer_id, class_type_id)))
        return (TrainerSpecialization(trainer_id=trainer_id, class_type_id=class_type_id)
                if (trainer_id, class_type_id) in self.items else None)


class FakeSessions:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}
        self.booked = set()
        self.race = False
        self.overlap = False

    async def create(self, **fields):
        if self.overlap:
            raise IntegrityError("INSERT", {}, OverlapConstraintError())
        row = ClassSession(
            id=uuid4(), created_at=NOW, status="scheduled", **fields,
        )
        self.items[row.id] = row
        return row

    async def get_by_id(self, session_id):
        return self.items.get(session_id)

    async def get_by_id_for_update(self, session_id):
        self.uow.locks.append(("session", session_id))
        row = self.items.get(session_id)
        if row is not None and self.race:
            row.trainer_id = uuid4()
        return row

    async def update(self, row, fields):
        if self.overlap:
            raise IntegrityError("UPDATE", {}, OverlapConstraintError())
        for field, value in fields.items():
            setattr(row, field, value)

    async def has_any_bookings(self, session_id):
        return session_id in self.booked

    async def cancel(self, row):
        row.status = "cancelled"

    async def get_all(self, *, status, trainer_id, room_id, class_type_id,
                      starts_from, starts_before, limit, offset, sort_order):
        filtered = self._filters(status, trainer_id, room_id, class_type_id, starts_from, starts_before)
        filtered.sort(key=lambda i: (i.starts_at, str(i.id)), reverse=sort_order == "desc")
        return filtered[offset:offset+limit]

    async def count(self, *, status, trainer_id, room_id, class_type_id, starts_from, starts_before):
        return len(self._filters(status, trainer_id, room_id, class_type_id, starts_from, starts_before))

    def _filters(self, status, trainer_id, room_id, class_type_id, starts_from, starts_before):
        return [r for r in self.items.values() if (
            (status is None or r.status == status) and
            (trainer_id is None or r.trainer_id == trainer_id) and
            (room_id is None or r.room_id == room_id) and
            (class_type_id is None or r.class_type_id == class_type_id) and
            (starts_from is None or r.starts_at >= starts_from) and
            (starts_before is None or r.starts_at < starts_before)
        )]


class OverlapConstraintError(Exception):
    sqlstate = "23P01"
    constraint_name = "ex_room_session_overlap"


class FakeUow:
    def __init__(self):
        self.locks = []
        self.users = FakeUsers(self)
        self.trainers = FakeTrainers(self)
        self.class_types = FakeClassTypes(self)
        self.rooms = FakeRooms(self)
        self.trainer_specializations = FakeSpecializations(self)
        self.class_sessions = FakeSessions(self)
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        return False

    async def commit(self):
        self.commits += 1


def setup_data(uow, *, room_capacity=30):
    trainer_id = uuid4()
    uow.users.items[trainer_id] = User(
        id=trainer_id, full_name="Anna", email="anna@example.com",
        password_hash="fake", role="trainer", is_active=True,
    )
    uow.trainers.items[trainer_id] = Trainer(user_id=trainer_id, is_available=True)
    uow.class_types.items[1] = ClassType(
        id=1, name="Yoga", default_duration_minutes=60, is_active=True,
    )
    uow.rooms.items[1] = Room(id=1, name="Hall 1", capacity=room_capacity, is_active=True)
    uow.trainer_specializations.items.add((trainer_id, 1))
    return trainer_id


def input_data(trainer_id, **changes):
    fields = dict(
        trainer_id=trainer_id, class_type_id=1, room_id=1,
        starts_at=START, capacity=20,
    )
    fields.update(changes)
    return ClassSessionCreateSchema(**fields)


def service(uow):
    return ClassSessionService(lambda: uow, clock=lambda: NOW)


@pytest.mark.asyncio
async def test_create_uses_default_duration_and_lock_order():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    read = await service(uow).create_session(input_data(trainer_id))
    assert read.ends_at == START + timedelta(minutes=60)
    assert read.status == "scheduled" and read.capacity == 20
    assert read.class_type_id == 1 and read.room_id == 1
    assert uow.commits == 1
    assert [name for name, _ in uow.locks] == ["user", "trainer", "class_type", "room", "specialization"]


@pytest.mark.asyncio
async def test_create_with_explicit_duration():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    end = START + timedelta(minutes=75)
    read = await service(uow).create_session(input_data(trainer_id, ends_at=end))
    assert read.ends_at == end


@pytest.mark.asyncio
async def test_create_rejects_past_start():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    with pytest.raises(SessionInvalidScheduleError):
        await service(uow).create_session(input_data(trainer_id, starts_at=NOW))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_create_rejects_overcapacity():
    uow = FakeUow()
    trainer_id = setup_data(uow, room_capacity=10)
    with pytest.raises(SessionCapacityError):
        await service(uow).create_session(input_data(trainer_id, capacity=20))
    assert uow.commits == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    "missing_user", "wrong_role", "inactive_user", "missing_trainer",
    "unavailable_trainer", "inactive_class_type", "inactive_room",
    "missing_specialization", "missing_class_type", "missing_room",
])
async def test_resource_validation(change):
    uow = FakeUow()
    trainer_id = setup_data(uow)
    if change == "missing_user":
        del uow.users.items[trainer_id]
    elif change == "wrong_role":
        uow.users.items[trainer_id].role = "client"
    elif change == "inactive_user":
        uow.users.items[trainer_id].is_active = False
    elif change == "missing_trainer":
        del uow.trainers.items[trainer_id]
    elif change == "unavailable_trainer":
        uow.trainers.items[trainer_id].is_available = False
    elif change == "inactive_class_type":
        uow.class_types.items[1].is_active = False
    elif change == "inactive_room":
        uow.rooms.items[1].is_active = False
    elif change == "missing_specialization":
        uow.trainer_specializations.items.clear()
    elif change == "missing_class_type":
        del uow.class_types.items[1]
    elif change == "missing_room":
        del uow.rooms.items[1]
    with pytest.raises(SessionUnavailableResourceError):
        await service(uow).create_session(input_data(trainer_id))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_overlapping_room_translates_database_conflict():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    uow.class_sessions.overlap = True
    with pytest.raises(SessionOverlapError):
        await service(uow).create_session(input_data(trainer_id))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_get_visibility_and_missing():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    assert (await service(uow).get_session(obj.id)).id == obj.id
    uow.class_sessions.items[obj.id].status = "cancelled"
    with pytest.raises(ClassSessionNotFoundError):
        await service(uow).get_session(obj.id)
    assert (await service(uow).get_session(obj.id, include_history=True)).status == "cancelled"
    with pytest.raises(ClassSessionNotFoundError):
        await service(uow).get_session(uuid4(), include_history=True)


@pytest.mark.asyncio
async def test_list_filters_and_nonadmin_history():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    second = await service(uow).create_session(input_data(
        trainer_id, starts_at=START + timedelta(days=1),
    ))
    uow.class_sessions.items[second.id].status = "cancelled"
    result = await service(uow).list_sessions()
    assert result.total == 1 and result.items[0].id == obj.id
    result = await service(uow).list_sessions(include_history=True)
    assert result.total == 2
    result = await service(uow).list_sessions(status="cancelled")
    assert result.total == 0
    result = await service(uow).list_sessions(include_history=True, status="cancelled")
    assert result.total == 1 and result.items[0].id == second.id
    result = await service(uow).list_sessions(room_id=2)
    assert result.total == 0


@pytest.mark.asyncio
async def test_update_preserves_duration_when_start_moves():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    moved = START + timedelta(hours=3)
    result = await service(uow).update_session(obj.id, ClassSessionUpdateSchema(starts_at=moved, capacity=25))
    assert result.starts_at == moved
    assert result.ends_at == moved + timedelta(hours=1)
    assert result.capacity == 25
    assert uow.commits == 2
    assert uow.locks[5][0] == "user"  # При обновлении сначала блокируется пользователь, затем занятие.


@pytest.mark.asyncio
async def test_update_rejects_bookings():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    uow.class_sessions.booked.add(obj.id)
    with pytest.raises(SessionHasBookingsError):
        await service(uow).update_session(obj.id, ClassSessionUpdateSchema(capacity=25))
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_update_rejects_invalid_status_and_dates():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    with pytest.raises(SessionInvalidScheduleError):
        await service(uow).update_session(obj.id, ClassSessionUpdateSchema(ends_at=START - timedelta(minutes=5)))
    uow.class_sessions.items[obj.id].status = "completed"
    with pytest.raises(SessionStatusConflictError):
        await service(uow).update_session(obj.id, ClassSessionUpdateSchema(capacity=25))


@pytest.mark.asyncio
async def test_update_translates_overlap_from_database():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    uow.class_sessions.overlap = True
    with pytest.raises(SessionOverlapError):
        await service(uow).update_session(obj.id, ClassSessionUpdateSchema(capacity=25))


@pytest.mark.asyncio
async def test_update_concurrent_trainer_change_is_rejected():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    uow.class_sessions.race = True
    with pytest.raises(SessionStatusConflictError):
        await service(uow).update_session(obj.id, ClassSessionUpdateSchema(capacity=25))


@pytest.mark.asyncio
async def test_cancel_is_idempotent_and_blocks_completed():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    first = await service(uow).cancel_session(obj.id)
    assert first.status == "cancelled"
    again = await service(uow).cancel_session(obj.id)
    assert again.status == "cancelled" and uow.commits == 2
    uow.class_sessions.items[obj.id].status = "completed"
    with pytest.raises(SessionStatusConflictError):
        await service(uow).cancel_session(obj.id)


@pytest.mark.asyncio
async def test_cancel_rejects_existing_bookings():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    obj = await service(uow).create_session(input_data(trainer_id))
    uow.class_sessions.booked.add(obj.id)
    with pytest.raises(SessionHasBookingsError):
        await service(uow).cancel_session(obj.id)
    assert uow.class_sessions.items[obj.id].status == "scheduled"
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_cancel_missing_session():
    with pytest.raises(ClassSessionNotFoundError):
        await service(FakeUow()).cancel_session(uuid4())
