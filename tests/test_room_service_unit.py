"""Fast unit tests: no Docker/PostgreSQL required."""

from collections.abc import Mapping

import pytest

from app.exceptions.room import RoomAlreadyExistsError, RoomCapacityConflictError
from app.models import Room
from app.schemas.room import RoomCreateSchema, RoomUpdateSchema
from app.services.room_service import RoomService


class FakeRoomRepository:
    def __init__(self) -> None:
        self.items: dict[int, Room] = {}
        self.future_capacity: int | None = None

    async def get_by_id(self, room_id):
        return self.items.get(room_id)

    async def get_by_id_for_update(self, room_id):
        return await self.get_by_id(room_id)

    async def get_by_name(self, name):
        return next((room for room in self.items.values() if room.name == name), None)

    async def create(self, *, name, capacity, description):
        room = Room(id=max(self.items, default=0) + 1, name=name, capacity=capacity,
                    description=description, is_active=True)
        self.items[room.id] = room
        return room

    async def update(self, room, changes: Mapping[str, object]):
        for field, value in changes.items():
            setattr(room, field, value)

    async def set_status(self, room, is_active):
        room.is_active = is_active

    async def max_future_session_capacity(self, room_id):
        return self.future_capacity

    async def get_all(self, *, is_active, search, limit, offset, sort_by, sort_order):
        matches = [r for r in self.items.values() if
                   (is_active is None or r.is_active == is_active)
                   and (not search or search.lower() in r.name.lower())]
        return sorted(matches, key=lambda r: (getattr(r, sort_by), r.id),
                      reverse=sort_order == "desc")[offset:offset+limit]

    async def count(self, *, is_active, search):
        return len([r for r in self.items.values() if
                    (is_active is None or r.is_active == is_active)
                    and (not search or search.lower() in r.name.lower())])


class FakeUow:
    def __init__(self, repo):
        self.rooms = repo
        self.commits = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, tb):
        return None

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_create_and_duplicate():
    repo = FakeRoomRepository()
    uow = FakeUow(repo)
    service = RoomService(lambda: uow)
    room = await service.create_room(RoomCreateSchema(name="Training Room", capacity=12))
    assert room.id == 1 and room.capacity == 12
    assert uow.commits == 1
    with pytest.raises(RoomAlreadyExistsError):
        await service.create_room(RoomCreateSchema(name="Training Room", capacity=10))
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_capacity_cannot_drop_below_future_session_capacity():
    repo = FakeRoomRepository()
    uow = FakeUow(repo)
    service = RoomService(lambda: uow)
    await service.create_room(RoomCreateSchema(name="Big room", capacity=30))
    repo.future_capacity = 22
    with pytest.raises(RoomCapacityConflictError):
        await service.update_room(1, RoomUpdateSchema(capacity=20))
    assert repo.items[1].capacity == 30
    assert uow.commits == 1


@pytest.mark.asyncio
async def test_nonadmins_only_get_active_rooms():
    repo = FakeRoomRepository()
    service = RoomService(lambda: FakeUow(repo))
    await service.create_room(RoomCreateSchema(name="Active", capacity=5))
    await service.create_room(RoomCreateSchema(name="Inactive", capacity=6))
    await service.set_room_status(2, is_active=False)
    user_view = await service.list_rooms()
    admin_view = await service.list_rooms(include_inactive=True)
    assert user_view.total == 1
    assert admin_view.total == 2
