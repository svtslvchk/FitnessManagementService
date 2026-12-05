"""HTTP endpoints for training rooms."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.room import get_room_service
from app.exceptions.room import (
    RoomAlreadyExistsError, RoomCapacityConflictError, RoomNotFoundError,
)
from app.models import User
from app.schemas.room import (
    RoomCreateSchema, RoomListSchema, RoomReadSchema, RoomSortField,
    RoomSortOrder, RoomStatusSchema, RoomUpdateSchema,
)
from app.services.room_service import RoomService

router = APIRouter(prefix="/rooms", tags=["rooms"])
require_admin = require_roles("admin")
RoomServiceDep = Annotated[RoomService, Depends(get_room_service)]
RoomId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("", response_model=RoomListSchema)
async def get_rooms(
    service: RoomServiceDep,
    user: Annotated[User, Depends(get_current_user)],
    is_active: bool | None = None,
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
    sort_by: RoomSortField = "id",
    sort_order: RoomSortOrder = "asc",
) -> RoomListSchema:
    return await service.list_rooms(
        include_inactive=user.role == "admin", is_active=is_active,
        search=search, limit=limit, offset=offset,
        sort_by=sort_by, sort_order=sort_order,
    )


@router.get("/{room_id}", response_model=RoomReadSchema)
async def get_room(
    room_id: RoomId,
    service: RoomServiceDep,
    user: Annotated[User, Depends(get_current_user)],
) -> RoomReadSchema:
    try:
        return await service.get_room(room_id, include_inactive=user.role == "admin")
    except RoomNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room not found") from error


@router.post(
    "", response_model=RoomReadSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_room(data: RoomCreateSchema, service: RoomServiceDep) -> RoomReadSchema:
    try:
        return await service.create_room(data)
    except RoomAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Room name is already in use") from error


@router.patch(
    "/{room_id}", response_model=RoomReadSchema,
    dependencies=[Depends(require_admin)],
)
async def update_room(
    room_id: RoomId, data: RoomUpdateSchema, service: RoomServiceDep,
) -> RoomReadSchema:
    try:
        return await service.update_room(room_id, data)
    except RoomNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room not found") from error
    except RoomAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Room name is already in use") from error
    except RoomCapacityConflictError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Capacity conflicts with future scheduled classes"
        ) from error


@router.patch(
    "/{room_id}/status", response_model=RoomReadSchema,
    dependencies=[Depends(require_admin)],
)
async def change_room_status(
    room_id: RoomId, data: RoomStatusSchema, service: RoomServiceDep,
) -> RoomReadSchema:
    try:
        return await service.set_room_status(room_id, is_active=data.is_active)
    except RoomNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Room not found") from error
