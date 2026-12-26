"""Просмотр расписания и управление будущими групповыми занятиями."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.class_session import get_class_session_service
from app.dependencies.class_booking import get_class_booking_service
from app.exceptions.class_booking import BookingRetryError
from app.services.class_booking_service import ClassBookingService
from app.exceptions.class_session import (
    ClassSessionNotFoundError, SessionCapacityError, SessionHasBookingsError,
    SessionInvalidScheduleError, SessionOverlapError, SessionStatusConflictError,
    SessionUnavailableResourceError,
)
from app.models import User
from app.schemas.class_session import (
    ClassSessionCreateSchema, ClassSessionListSchema, ClassSessionReadSchema,
    ClassSessionUpdateSchema, SessionSortOrder, SessionStatus,
)
from app.services.class_session_service import ClassSessionService

router = APIRouter(prefix="/class-sessions", tags=["class-sessions"])
require_admin = require_roles("admin")
ServiceDep = Annotated[ClassSessionService, Depends(get_class_session_service)]
BookingsDep = Annotated[ClassBookingService, Depends(get_class_booking_service)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]
PositiveId = Annotated[int, Query(ge=1, le=9_223_372_036_854_775_807)]


def _to_http(error: Exception) -> HTTPException:
    if isinstance(error, ClassSessionNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    if isinstance(error, SessionInvalidScheduleError):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error))
    if isinstance(error, SessionOverlapError):
        return HTTPException(status.HTTP_409_CONFLICT, "Room or trainer is already scheduled at that time")
    if isinstance(error, SessionCapacityError):
        return HTTPException(status.HTTP_409_CONFLICT, "Session capacity exceeds room capacity")
    if isinstance(error, SessionUnavailableResourceError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    if isinstance(error, SessionHasBookingsError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    if isinstance(error, SessionStatusConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    raise error


_HANDLED = (
    ClassSessionNotFoundError, SessionInvalidScheduleError, SessionOverlapError,
    SessionCapacityError, SessionUnavailableResourceError,
    SessionHasBookingsError, SessionStatusConflictError,
)


@router.get("", response_model=ClassSessionListSchema)
async def list_class_sessions(
    service: ServiceDep,
    user: Annotated[User, Depends(get_current_user)],
    trainer_id: UUID | None = None,
    room_id: PositiveId | None = None,
    class_type_id: PositiveId | None = None,
    starts_from: AwareDatetime | None = None,
    starts_before: AwareDatetime | None = None,
    session_status: Annotated[SessionStatus | None, Query(alias="status")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
    sort_order: SessionSortOrder = "asc",
) -> ClassSessionListSchema:
    return await service.list_sessions(
        include_history=user.role == "admin", status=session_status,
        trainer_id=trainer_id, room_id=room_id, class_type_id=class_type_id,
        starts_from=starts_from, starts_before=starts_before,
        limit=limit, offset=offset, sort_order=sort_order,
    )


@router.get("/{session_id}", response_model=ClassSessionReadSchema)
async def get_class_session(
    session_id: UUID, service: ServiceDep,
    user: Annotated[User, Depends(get_current_user)],
) -> ClassSessionReadSchema:
    try:
        return await service.get_session(session_id, include_history=user.role == "admin")
    except _HANDLED as error:
        raise _to_http(error) from error


@router.post(
    "", response_model=ClassSessionReadSchema, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_class_session(
    data: ClassSessionCreateSchema, service: ServiceDep,
) -> ClassSessionReadSchema:
    try:
        return await service.create_session(data)
    except _HANDLED as error:
        raise _to_http(error) from error


@router.patch(
    "/{session_id}", response_model=ClassSessionReadSchema,
    dependencies=[Depends(require_admin)],
)
async def update_class_session(
    session_id: UUID, data: ClassSessionUpdateSchema, service: ServiceDep,
) -> ClassSessionReadSchema:
    try:
        return await service.update_session(session_id, data)
    except _HANDLED as error:
        raise _to_http(error) from error


@router.post(
    "/{session_id}/cancel", response_model=ClassSessionReadSchema,
    dependencies=[Depends(require_admin)],
)
async def cancel_class_session(session_id: UUID, service: BookingsDep) -> ClassSessionReadSchema:
    """Отмена занятия и его активных бронирований в одной транзакции БД."""
    try:
        return await service.cancel_session_by_club(session_id)
    except BookingRetryError as error:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error
    except _HANDLED as error:
        raise _to_http(error) from error
