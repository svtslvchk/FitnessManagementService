"""Модульные проверки бизнес-правил с имитацией репозиториев, без PostgreSQL."""

from uuid import uuid4

import pytest

from app.exceptions.trainer import (
    InactiveTrainerAccountError, InvalidTrainerAccountError,
    TrainerAlreadyExistsError, TrainerNotFoundError,
)
from app.exceptions.user import UserNotFoundError
from app.models import Trainer, User
from app.schemas.trainer import TrainerCreateSchema, TrainerUpdateSchema
from app.services.trainer_service import TrainerService


class FakeUsers:
    def __init__(self):
        self.items = {}
        self.locked = []

    async def get_by_id_for_update(self, user_id):
        self.locked.append(user_id)
        return self.items.get(user_id)


class FakeTrainers:
    def __init__(self, users):
        self.items = {}
        self.users = users
        self.locked = []

    async def get_by_id_for_update(self, user_id):
        self.locked.append(user_id)
        return self.items.get(user_id)

    async def get_by_id(self, user_id):
        item = self.items.get(user_id)
        if item is not None:
            item.user = self.users.items[user_id]
        return item

    async def create(self, *, user_id, bio, experience_years):
        item = Trainer(
            user_id=user_id, bio=bio,
            experience_years=experience_years, is_available=True,
        )
        self.items[user_id] = item
        return item

    async def update(self, item, changes):
        for key, value in changes.items():
            setattr(item, key, value)

    async def set_availability(self, item, is_available):
        item.is_available = is_available

    def _filtered(self, is_available, account_is_active, search):
        return [
            item for item in self.items.values()
            if (is_available is None or item.is_available == is_available)
            and (account_is_active is None or self.users.items[item.user_id].is_active == account_is_active)
            and (not search or search.lower() in self.users.items[item.user_id].full_name.lower())
        ]

    async def get_all(self, *, is_available, account_is_active, search, limit, offset,
                      sort_by, sort_order):
        items = self._filtered(is_available, account_is_active, search)
        for item in items:
            item.user = self.users.items[item.user_id]
        key = (lambda x: getattr(x.user, "full_name")) if sort_by == "full_name" else (lambda x: getattr(x, sort_by))
        return sorted(items, key=key, reverse=sort_order == "desc")[offset:offset+limit]

    async def count(self, *, is_available, account_is_active, search):
        return len(self._filtered(is_available, account_is_active, search))


class FakeUow:
    def __init__(self):
        self.users = FakeUsers()
        self.trainers = FakeTrainers(self.users)
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        pass

    async def commit(self):
        self.commits += 1


def user(uow, *, role="trainer", active=True, name="Coach"):
    user_id = uuid4()
    item = User(
        id=user_id, role=role, is_active=active, full_name=name,
        email=f"{user_id}@example.com", password_hash="fake",
    )
    uow.users.items[item.id] = item
    return item


@pytest.mark.asyncio
async def test_profile_requires_existing_account():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    with pytest.raises(UserNotFoundError):
        await service.create_trainer(TrainerCreateSchema(user_id=uuid4()))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_profile_requires_trainer_role_and_active_account():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    client = user(uow, role="client")
    with pytest.raises(InvalidTrainerAccountError):
        await service.create_trainer(TrainerCreateSchema(user_id=client.id))
    disabled = user(uow, active=False)
    with pytest.raises(InactiveTrainerAccountError):
        await service.create_trainer(TrainerCreateSchema(user_id=disabled.id))
    assert uow.commits == 0


@pytest.mark.asyncio
async def test_create_and_duplicate_and_user_lock():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    coach = user(uow, name="Anna Ivanova")
    result = await service.create_trainer(TrainerCreateSchema(
        user_id=coach.id, bio="Trainer", experience_years=4,
    ))
    assert result.full_name == "Anna Ivanova" and result.experience_years == 4
    assert result.user_id == coach.id and result.is_available
    assert uow.commits == 1
    assert uow.users.locked[0] == coach.id
    assert uow.trainers.locked[0] == coach.id
    with pytest.raises(TrainerAlreadyExistsError):
        await service.create_trainer(TrainerCreateSchema(user_id=coach.id))
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_edit_profile_and_clear_bio():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    coach = user(uow)
    await service.create_trainer(TrainerCreateSchema(
        user_id=coach.id, bio="Old", experience_years=1,
    ))
    result = await service.update_trainer(
        coach.id, TrainerUpdateSchema(experience_years=5, bio=None),
    )
    assert result.experience_years == 5 and result.bio is None
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_not_found():
    service = TrainerService(lambda: FakeUow())
    with pytest.raises(TrainerNotFoundError):
        await service.get_trainer(uuid4())
    with pytest.raises(TrainerNotFoundError):
        await service.update_trainer(uuid4(), TrainerUpdateSchema(bio="test"))


@pytest.mark.asyncio
async def test_availability_idempotent_and_inactive_user_cannot_be_enabled():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    coach = user(uow)
    await service.create_trainer(TrainerCreateSchema(user_id=coach.id))
    off = await service.set_trainer_availability(coach.id, is_available=False)
    assert off.is_available is False
    again = await service.set_trainer_availability(coach.id, is_available=False)
    assert again.is_available is False
    assert uow.commits == 3
    coach.is_active = False
    with pytest.raises(InactiveTrainerAccountError):
        await service.set_trainer_availability(coach.id, is_available=True)
    assert uow.commits == 3


@pytest.mark.asyncio
async def test_nonadmins_only_get_available_active_trainers():
    uow = FakeUow()
    service = TrainerService(lambda: uow)
    anna = user(uow, name="Anna")
    bob = user(uow, name="Bob")
    carl = user(uow, name="Carl", active=False)
    for person in (anna, bob):
        await service.create_trainer(TrainerCreateSchema(user_id=person.id))
    # Учётная запись деактивирована после создания профиля.
    carl.is_active = True
    await service.create_trainer(TrainerCreateSchema(user_id=carl.id))
    carl.is_active = False
    await service.set_trainer_availability(bob.id, is_available=False)
    visible = await service.list_trainers(search="an")
    assert visible.total == 1 and visible.items[0].full_name == "Anna"
    assert (await service.list_trainers()).total == 1
    assert (await service.list_trainers(include_unavailable=True)).total == 3
    assert (await service.list_trainers(is_available=False)).total == 0
    assert (await service.list_trainers(include_unavailable=True, is_available=False)).total == 1
    with pytest.raises(TrainerNotFoundError):
        await service.get_trainer(bob.id)
    assert (await service.get_trainer(bob.id, include_unavailable=True)).user_id == bob.id
