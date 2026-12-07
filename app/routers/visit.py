"""Record attendance and no-show; membership usage is owned by A."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.visit import get_visit_service
from app.exceptions.visit import (
    VisitAccessDeniedError, VisitConflictError, VisitIntegrityError,
    VisitNotFoundError, VisitRetryError,
)
from app.models import User
from app.schemas.class_booking import ClassBookingReadSchema
from app.schemas.visit import VisitReadSchema
from app.services.visit_service import VisitService

router = APIRouter(prefix="/visits", tags=["visits"])
Staff = Annotated[User, Depends(require_roles("admin", "trainer"))]
CurrentUser = Annotated[User, Depends(get_current_user)]
Service = Annotated[VisitService, Depends(get_visit_service)]


def _http(error: Exception) -> HTTPException:
    if isinstance(error, VisitNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Visit or booking not found")
    if isinstance(error, VisitAccessDeniedError):
        return HTTPException(status.HTTP_403_FORBIDDEN, str(error))
    if isinstance(error, VisitConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(error))
    if isinstance(error, VisitRetryError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error))
    if isinstance(error, VisitIntegrityError):
        return HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Attendance data integrity failure")
    raise error


_HANDLED = (VisitNotFoundError, VisitAccessDeniedError, VisitConflictError,
            VisitRetryError, VisitIntegrityError)


@router.post("/{booking_id}/check-in", response_model=VisitReadSchema)
async def check_in(booking_id: UUID, actor: Staff, service: Service) -> VisitReadSchema:
    try:
        result = await service.record_attendance(booking_id=booking_id, actor=actor, outcome="attended")
        assert isinstance(result, VisitReadSchema)
        return result
    except _HANDLED as error:
        raise _http(error) from error


@router.post("/{booking_id}/no-show", response_model=ClassBookingReadSchema)
async def record_no_show(booking_id: UUID, actor: Staff, service: Service) -> ClassBookingReadSchema:
    try:
        result = await service.record_attendance(booking_id=booking_id, actor=actor, outcome="no_show")
        assert isinstance(result, ClassBookingReadSchema)
        return result
    except _HANDLED as error:
        raise _http(error) from error


@router.get("/{booking_id}", response_model=VisitReadSchema)
async def get_visit(booking_id: UUID, actor: CurrentUser, service: Service) -> VisitReadSchema:
    try:
        return await service.get_visit_by_booking_id(booking_id, actor=actor)
    except _HANDLED as error:
        raise _http(error) from error
