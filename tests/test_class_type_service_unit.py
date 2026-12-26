"""Модульные проверки сервиса видов занятий без Docker и PostgreSQL."""

from collections.abc import Mapping

import pytest

from app.exceptions.class_type import (
    ClassTypeAlreadyExistsError, ClassTypeNotFoundError,
)
from app.models import ClassType
from app.schemas.class_type import ClassTypeCreateSchema, ClassTypeUpdateSchema
from app.services.class_type_service import ClassTypeService


class FakeClassTypeRepository:
    def __init__(self) -> None:
        self.items: dict[int, ClassType] = {}

    async def get_by_id(self, class_type_id):
        return self.items.get(class_type_id)

    async def get_by_id_for_update(self, class_type_id):
        return await self.get_by_id(class_type_id)

    async def get_by_name(self, name):
        return next((item for item in self.items.values() if item.name == name), None)

    async def create(self, *, name, default_duration_minutes, description):
        item = ClassType(
            id=max(self.items, default=0) + 1, name=name,
            default_duration_minutes=default_duration_minutes,
            description=description, is_active=True,
        )
        self.items[item.id] = item
        return item

    async def update(self, item, changes: Mapping[str, object]):
        for field, value in changes.items():
            setattr(item, field, value)

    async def set_status(self, item, is_active):
        item.is_active = is_active

    def _filtered(self, *, is_active, search):
        return [item for item in self.items.values() if
                (is_active is None or item.is_active == is_active)
                and (not search or search.lower() in item.name.lower())]

    async def get_all(self, *, is_active, search, limit, offset, sort_by, sort_order):
        items = self._filtered(is_active=is_active, search=search)
        reverse = sort_order == "desc"
        return sorted(items, key=lambda item: getattr(item, sort_by),
                      reverse=reverse)[offset:offset+limit]

    async def count(self, *, is_active, search):
        return len(self._filtered(is_active=is_active, search=search))


class FakeUow:
    def __init__(self, repo):
        self.class_types = repo
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        return None

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_create_and_duplicate():
    repo = FakeClassTypeRepository()
    uow = FakeUow(repo)
    service = ClassTypeService(lambda: uow)
    item = await service.create_class_type(
        ClassTypeCreateSchema(name="Yoga", default_duration_minutes=45)
    )
    assert item.id == 1 and item.default_duration_minutes == 45
    assert uow.commits == 1
    with pytest.raises(ClassTypeAlreadyExistsError):
        await service.create_class_type(
            ClassTypeCreateSchema(name="Yoga", default_duration_minutes=60)
        )
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_get_missing_class_type():
    service = ClassTypeService(lambda: FakeUow(FakeClassTypeRepository()))
    with pytest.raises(ClassTypeNotFoundError):
        await service.get_class_type(100)


@pytest.mark.asyncio
async def test_update_name_and_duration_and_description():
    repo = FakeClassTypeRepository()
    uow = FakeUow(repo)
    service = ClassTypeService(lambda: uow)
    await service.create_class_type(
        ClassTypeCreateSchema(name="Yoga", default_duration_minutes=45, description="Old")
    )
    item = await service.update_class_type(
        1, ClassTypeUpdateSchema(name="Stretching", default_duration_minutes=50, description=None)
    )
    assert item.name == "Stretching"
    assert item.default_duration_minutes == 50
    assert item.description is None
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_update_name_duplicate_rejected():
    repo = FakeClassTypeRepository()
    uow = FakeUow(repo)
    service = ClassTypeService(lambda: uow)
    await service.create_class_type(ClassTypeCreateSchema(name="Yoga", default_duration_minutes=45))
    await service.create_class_type(ClassTypeCreateSchema(name="Pilates", default_duration_minutes=50))
    with pytest.raises(ClassTypeAlreadyExistsError):
        await service.update_class_type(2, ClassTypeUpdateSchema(name="Yoga"))
    assert repo.items[2].name == "Pilates"
    assert uow.commits == 2


@pytest.mark.asyncio
async def test_nonadmins_only_get_active_class_types():
    repo = FakeClassTypeRepository()
    service = ClassTypeService(lambda: FakeUow(repo))
    await service.create_class_type(ClassTypeCreateSchema(name="Yoga", default_duration_minutes=45))
    await service.create_class_type(ClassTypeCreateSchema(name="Pilates", default_duration_minutes=50))
    await service.set_class_type_status(2, is_active=False)
    user_view = await service.list_class_types()
    admin_view = await service.list_class_types(include_inactive=True)
    hidden_view = await service.list_class_types(is_active=False)
    assert user_view.total == 1
    assert admin_view.total == 2
    assert hidden_view.total == 0
    with pytest.raises(ClassTypeNotFoundError):
        await service.get_class_type(2)
    assert (await service.get_class_type(2, include_inactive=True)).id == 2


@pytest.mark.asyncio
async def test_status_changes_are_idempotent():
    repo = FakeClassTypeRepository()
    uow = FakeUow(repo)
    service = ClassTypeService(lambda: uow)
    await service.create_class_type(ClassTypeCreateSchema(name="Yoga", default_duration_minutes=45))
    await service.set_class_type_status(1, is_active=False)
    result = await service.set_class_type_status(1, is_active=False)
    assert result.is_active is False
    assert uow.commits == 3


@pytest.mark.asyncio
async def test_list_filters_search_and_pagination():
    repo = FakeClassTypeRepository()
    service = ClassTypeService(lambda: FakeUow(repo))
    for name in ("Yoga", "Yogilates", "Pilates"):
        await service.create_class_type(
            ClassTypeCreateSchema(name=name, default_duration_minutes=60)
        )
    result = await service.list_class_types(search="yog", sort_by="name", limit=1, offset=1)
    assert result.total == 2
    assert len(result.items) == 1
    assert result.items[0].name == "Yogilates"
