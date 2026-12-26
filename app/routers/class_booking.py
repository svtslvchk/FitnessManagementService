"""API бронирований. Клиенты создают и отменяют свои записи, администраторы видят все."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.class_booking import get_class_booking_service
from app.exceptions.class_booking import BookingConflictError, BookingNotFoundError, BookingRetryError
from app.exceptions.class_session import ClassSessionNotFoundError
from app.models import User
from app.schemas.class_booking import (
    BookingStatus, ClassBookingCreateSchema, ClassBookingListSchema, ClassBookingReadSchema,
)
from app.services.class_booking_service import ClassBookingService

router = APIRouter(prefix="/class-bookings", tags=["class-bookings"])
Client = Annotated[User, Depends(require_roles("client"))]
Admin = Annotated[User, Depends(require_roles("admin"))]
CurrentUser = Annotated[User, Depends(get_current_user)]
Service = Annotated[ClassBookingService, Depends(get_class_booking_service)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


def _translate(error: Exception) -> HTTPException:
    if isinstance(error, (BookingNotFoundError, ClassSessionNotFoundError)):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Booking or session not found")
    if isinstance(error, BookingRetryError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error))
    if isinstance(error, BookingConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    raise error


_ERRORS = (BookingNotFoundError, ClassSessionNotFoundError, BookingConflictError)


@router.post("", response_model=ClassBookingReadSchema, status_code=status.HTTP_201_CREATED)
async def create_booking(data: ClassBookingCreateSchema, user: Client, service: Service) -> ClassBookingReadSchema:
    try:
        return await service.create_booking(user.id, data)
    except _ERRORS as error:
        raise _translate(error) from error


@router.get("/me", response_model=ClassBookingListSchema)
async def list_my_bookings(
    user: Client, service: Service,
    session_id: UUID | None = None,
    booking_status: Annotated[BookingStatus | None, Query(alias="status")] = None,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> ClassBookingListSchema:
    return await service.list_bookings(
        user_id=user.id, session_id=session_id,
        status=booking_status, limit=limit, offset=offset,
    )


@router.get("", response_model=ClassBookingListSchema)
async def list_all_bookings(
    user: Admin, service: Service,
    user_id: UUID | None = None, session_id: UUID | None = None,
    booking_status: Annotated[BookingStatus | None, Query(alias="status")] = None,
    limit: PageLimit = 20, offset: PageOffset = 0,
) -> ClassBookingListSchema:
    return await service.list_bookings(
        user_id=user_id, session_id=session_id, status=booking_status,
        limit=limit, offset=offset,
    )


@router.get("/{booking_id}", response_model=ClassBookingReadSchema)
async def get_booking(
    booking_id: UUID, user: CurrentUser, service: Service,
) -> ClassBookingReadSchema:
    try:
        return await service.get_booking(
            booking_id, actor_id=user.id, is_admin=user.role == "admin",
        )
    except _ERRORS as error:
        raise _translate(error) from error


@router.post("/{booking_id}/cancel", response_model=ClassBookingReadSchema)
async def cancel_booking(
    booking_id: UUID, user: Client, service: Service,
) -> ClassBookingReadSchema:
    try:
        return await service.cancel_booking(user.id, booking_id)
    except _ERRORS as error:
        raise _translate(error) from error
