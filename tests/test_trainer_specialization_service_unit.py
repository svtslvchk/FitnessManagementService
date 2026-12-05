"""Behavioral tests for specialization links, using in-memory fakes."""

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.exceptions.class_type import ClassTypeNotFoundError
from app.exceptions.trainer import InactiveTrainerAccountError, TrainerNotFoundError
from app.exceptions.trainer_specialization import (
    InactiveClassTypeError,
    TrainerSpecializationAlreadyExistsError,
    TrainerSpecializationInUseError,
    TrainerSpecializationNotFoundError,
)
from app.models import ClassType, Trainer, TrainerSpecialization, User
from app.schemas.trainer_specialization import TrainerSpecializationCreateSchema
from app.services.trainer_specialization_service import TrainerSpecializationService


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

    async def get_by_id_for_update(self, trainer_id):
        self.uow.locks.append(("trainer", trainer_id))
        return self.items.get(trainer_id)

    async def get_by_id(self, trainer_id):
        return self.items.get(trainer_id)


class FakeClassTypes:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}

    async def get_by_id_for_update(self, class_type_id):
        self.uow.locks.append(("class_type", class_type_id))
        return self.items.get(class_type_id)


class ForeignKeyError(Exception):
    sqlstate = "23503"
    constraint_name = "fk_session_trainer_specialization"


class FakeSpecializations:
    def __init__(self, uow):
        self.uow = uow
        self.items = {}
        self.in_use = set()
        self.duplicate_race = False

    async def get_by_pair(self, trainer_id, class_type_id, *, for_update=False):
        if for_update:
            self.uow.locks.append(("specialization", (trainer_id, class_type_id)))
        return self.items.get((trainer_id, class_type_id))

    async def create(self, *, trainer_id, class_type_id):
        if self.duplicate_race:
            class UniqueError(Exception):
                sqlstate = "23505"
                constraint_name = "trainer_specializations_pkey"
            raise IntegrityError("INSERT", {}, UniqueError())
        obj = TrainerSpecialization(trainer_id=trainer_id, class_type_id=class_type_id)
        self.items[(trainer_id, class_type_id)] = obj
        return obj

    async def delete(self, obj):
        key = (obj.trainer_id, obj.class_type_id)
        if key in self.in_use:
            raise IntegrityError("DELETE", {}, ForeignKeyError())
        del self.items[key]

    def _all(self, trainer_id, *, active_only, search):
        rows = [
            (link, self.uow.class_types.items[link.class_type_id])
            for (uid, _), link in self.items.items()
            if uid == trainer_id
        ]
        if active_only:
            rows = [(link, ct) for link, ct in rows if ct.is_active]
        if search:
            rows = [(link, ct) for link, ct in rows if search.strip().lower() in ct.name.lower()]
        return sorted(rows, key=lambda row: row[0].class_type_id)

    async def get_all_for_trainer(self, trainer_id, *, active_only, search, limit, offset):
        return self._all(trainer_id, active_only=active_only, search=search)[offset:offset+limit]

    async def count_for_trainer(self, trainer_id, *, active_only, search):
        return len(self._all(trainer_id, active_only=active_only, search=search))


class FakeUow:
    def __init__(self):
        self.locks = []
        self.users = FakeUsers(self)
        self.trainers = FakeTrainers(self)
        self.class_types = FakeClassTypes(self)
        self.trainer_specializations = FakeSpecializations(self)
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        return False

    async def commit(self):
        self.commits += 1


def setup_data(uow, *, user_active=True, trainer_available=True):
    trainer_id = uuid4()
    user = User(
        id=trainer_id, full_name="Anna", email=f"{trainer_id}@example.com",
        password_hash="fake", role="trainer", is_active=user_active,
    )
    trainer = Trainer(user_id=trainer_id, is_available=trainer_available)
    trainer.user = user
    uow.users.items[trainer_id] = user
    uow.trainers.items[trainer_id] = trainer
    uow.class_types.items[1] = ClassType(
        id=1, name="Yoga", default_duration_minutes=60, is_active=True,
    )
    uow.class_types.items[2] = ClassType(
        id=2, name="Boxing", default_duration_minutes=45, is_active=True,
    )
    return trainer_id


@pytest.mark.asyncio
async def test_add_and_list_specialization_and_lock_order():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    row = await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=1))
    assert row.class_type_id == 1 and row.trainer_id == trainer_id
    assert row.class_type_name == "Yoga" and row.class_type_is_active is True
    assert uow.commits == 1
    assert [entry[0] for entry in uow.locks] == ["user", "trainer", "class_type"]
    result = await service.list_specializations(trainer_id)
    assert result.total == 1 and result.items[0].class_type_name == "Yoga"
    assert result.limit == 20 and result.offset == 0


@pytest.mark.asyncio
async def test_missing_trainer_or_missing_profile():
    uow = FakeUow()
    service = TrainerSpecializationService(lambda: uow)
    with pytest.raises(TrainerNotFoundError):
        await service.add_specialization(uuid4(), TrainerSpecializationCreateSchema(class_type_id=1))
    user_id = uuid4()
    uow.users.items[user_id] = User(
        id=user_id, full_name="No profile", email="no@example.com",
        password_hash="fake", role="trainer", is_active=True,
    )
    with pytest.raises(TrainerNotFoundError):
        await service.add_specialization(user_id, TrainerSpecializationCreateSchema(class_type_id=1))
    with pytest.raises(TrainerNotFoundError):
        await service.list_specializations(uuid4())
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_inactive_account_cannot_gain_specialization():
    uow = FakeUow()
    trainer_id = setup_data(uow, user_active=False)
    with pytest.raises(InactiveTrainerAccountError):
        await TrainerSpecializationService(lambda: uow).add_specialization(
            trainer_id, TrainerSpecializationCreateSchema(class_type_id=1)
        )
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_wrong_role_is_not_treated_as_trainer():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    uow.users.items[trainer_id].role = "client"
    with pytest.raises(TrainerNotFoundError):
        await TrainerSpecializationService(lambda: uow).add_specialization(
            trainer_id, TrainerSpecializationCreateSchema(class_type_id=1)
        )


@pytest.mark.asyncio
async def test_missing_class_type_and_disabled_class_type():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    with pytest.raises(ClassTypeNotFoundError):
        await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=99))
    uow.class_types.items[1].is_active = False
    with pytest.raises(InactiveClassTypeError):
        await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=1))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_duplicate_is_conflict_even_with_race():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    data = TrainerSpecializationCreateSchema(class_type_id=1)
    await service.add_specialization(trainer_id, data)
    with pytest.raises(TrainerSpecializationAlreadyExistsError):
        await service.add_specialization(trainer_id, data)
    assert uow.commits == 1
    uow.trainer_specializations.items.clear()
    uow.trainer_specializations.duplicate_race = True
    with pytest.raises(TrainerSpecializationAlreadyExistsError):
        await service.add_specialization(trainer_id, data)
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_list_filters_inactive_types_and_trainer_availability():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    for number in [1, 2]:
        await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=number))
    uow.class_types.items[2].is_active = False
    regular = await service.list_specializations(trainer_id)
    assert regular.total == 1 and regular.items[0].class_type_name == "Yoga"
    admin = await service.list_specializations(trainer_id, include_inactive=True)
    assert admin.total == 2
    assert admin.items[1].class_type_is_active is False
    found = await service.list_specializations(trainer_id, include_inactive=True, search="box", limit=1, offset=0)
    assert found.total == 1 and found.items[0].class_type_name == "Boxing"
    missed = await service.list_specializations(trainer_id, include_inactive=True, limit=1, offset=1)
    assert missed.total == 2 and missed.items[0].class_type_name == "Boxing"
    uow.trainers.items[trainer_id].is_available = False
    with pytest.raises(TrainerNotFoundError):
        await service.list_specializations(trainer_id)
    assert (await service.list_specializations(trainer_id, include_inactive=True)).total == 2
    uow.users.items[trainer_id].is_active = False
    with pytest.raises(TrainerNotFoundError):
        await service.list_specializations(trainer_id)
    assert (await service.list_specializations(trainer_id, include_inactive=True)).total == 2


@pytest.mark.asyncio
async def test_remove_specialization_and_repeated_removal():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=1))
    await service.remove_specialization(trainer_id, 1)
    assert uow.commits == 2
    assert uow.trainer_specializations.items == {}
    with pytest.raises(TrainerSpecializationNotFoundError):
        await service.remove_specialization(trainer_id, 1)


@pytest.mark.asyncio
async def test_removal_of_specialization_used_by_sessions_is_blocked():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=1))
    uow.trainer_specializations.in_use.add((trainer_id, 1))
    with pytest.raises(TrainerSpecializationInUseError):
        await service.remove_specialization(trainer_id, 1)
    assert uow.commits == 1
    assert (trainer_id, 1) in uow.trainer_specializations.items


@pytest.mark.asyncio
async def test_remove_allowed_if_user_inactive_but_profile_exists():
    uow = FakeUow()
    trainer_id = setup_data(uow)
    service = TrainerSpecializationService(lambda: uow)
    await service.add_specialization(trainer_id, TrainerSpecializationCreateSchema(class_type_id=1))
    uow.users.items[trainer_id].is_active = False
    await service.remove_specialization(trainer_id, 1)
    assert uow.commits == 2
