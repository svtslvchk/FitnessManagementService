"""Use cases and business rules for training rooms."""

from collections.abc import Callable

from sqlalchemy.exc import IntegrityError

from app.db.uow import UnitOfWork
from app.exceptions.room import (
    RoomAlreadyExistsError,
    RoomCapacityConflictError,
    RoomNotFoundError,
)
from app.models import Room
from app.schemas.room import (
    RoomCreateSchema, RoomListSchema, RoomReadSchema, RoomSortField,
    RoomSortOrder, RoomUpdateSchema,
)


def _is_room_name_unique_violation(error: IntegrityError) -> bool:
    current: BaseException | None = error.orig
    while current is not None:
        if (
            getattr(current, "sqlstate", None) == "23505"
            and getattr(current, "constraint_name", None) == "rooms_name_key"
        ):
            return True
        current = current.__cause__
    return False


def _existing_room(room: Room | None, room_id: int) -> Room:
    if room is None:
        raise RoomNotFoundError(room_id)
    return room


class RoomService:
    def __init__(self, uow_factory: Callable[[], UnitOfWork]) -> None:
        self.uow_factory = uow_factory

    async def create_room(self, data: RoomCreateSchema) -> RoomReadSchema:
        try:
            async with self.uow_factory() as uow:
                rooms = uow.rooms
                assert rooms is not None
                if await rooms.get_by_name(data.name) is not None:
                    raise RoomAlreadyExistsError(data.name)
                room = await rooms.create(**data.model_dump())
                result = RoomReadSchema.model_validate(room)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_room_name_unique_violation(error):
                raise RoomAlreadyExistsError(data.name) from error
            raise

    async def get_room(self, room_id: int, *, include_inactive: bool = False) -> RoomReadSchema:
        async with self.uow_factory() as uow:
            rooms = uow.rooms
            assert rooms is not None
            room = _existing_room(await rooms.get_by_id(room_id), room_id)
            if not room.is_active and not include_inactive:
                raise RoomNotFoundError(room_id)
            return RoomReadSchema.model_validate(room)

    async def list_rooms(
        self,
        *,
        include_inactive: bool = False,
        is_active: bool | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: RoomSortField = "id",
        sort_order: RoomSortOrder = "asc",
    ) -> RoomListSchema:
        if not include_inactive and is_active is False:
            return RoomListSchema(items=[], total=0, limit=limit, offset=offset)
        active_filter = is_active if include_inactive else True
        async with self.uow_factory() as uow:
            rooms = uow.rooms
            assert rooms is not None
            items = await rooms.get_all(
                is_active=active_filter, search=search, limit=limit, offset=offset,
                sort_by=sort_by, sort_order=sort_order,
            )
            total = await rooms.count(is_active=active_filter, search=search)
            return RoomListSchema(
                items=[RoomReadSchema.model_validate(room) for room in items],
                total=total, limit=limit, offset=offset,
            )

    async def update_room(self, room_id: int, data: RoomUpdateSchema) -> RoomReadSchema:
        changes = data.model_dump(exclude_unset=True)
        try:
            async with self.uow_factory() as uow:
                rooms = uow.rooms
                assert rooms is not None
                room = _existing_room(await rooms.get_by_id_for_update(room_id), room_id)
                name = changes.get("name")
                if name is not None and name != room.name:
                    duplicate = await rooms.get_by_name(name)
                    if duplicate is not None and duplicate.id != room.id:
                        raise RoomAlreadyExistsError(name)
                new_capacity = changes.get("capacity")
                if new_capacity is not None and new_capacity < room.capacity:
                    future_cap = await rooms.max_future_session_capacity(room_id)
                    if future_cap is not None and new_capacity < future_cap:
                        raise RoomCapacityConflictError(room_id)
                if changes:
                    await rooms.update(room, changes)
                result = RoomReadSchema.model_validate(room)
                await uow.commit()
                return result
        except IntegrityError as error:
            if _is_room_name_unique_violation(error):
                raise RoomAlreadyExistsError(changes.get("name")) from error
            raise

    async def set_room_status(self, room_id: int, *, is_active: bool) -> RoomReadSchema:
        async with self.uow_factory() as uow:
            rooms = uow.rooms
            assert rooms is not None
            room = _existing_room(await rooms.get_by_id_for_update(room_id), room_id)
            if room.is_active != is_active:
                await rooms.set_status(room, is_active)
            result = RoomReadSchema.model_validate(room)
            await uow.commit()
            return result
