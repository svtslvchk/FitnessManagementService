from http import HTTPStatus
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import AwareDatetime

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.payment import get_payment_service
from app.exceptions.payment import PaymentAccessDeniedError, PaymentNotFoundError
from app.models import User
from app.schemas.payment import PaymentListSchema, PaymentOperation, PaymentReadSchema, PaymentStatus
from app.services.payment_service import PaymentService


router = APIRouter(prefix="/payments", tags=["payments"])
require_client = require_roles("client")
Service = Annotated[PaymentService, Depends(get_payment_service)]


@router.get("/me", response_model=PaymentListSchema)
async def get_user_payments(
    user: Annotated[User, Depends(require_client)],
    service: Service,
    operation: PaymentOperation | None = None, status: PaymentStatus | None = None,
    created_from: AwareDatetime | None = None, created_to: AwareDatetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
) -> PaymentListSchema:
    if created_from is not None and created_to is not None and created_from > created_to:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, "created_from exceeds created_to")
    return await service.get_user_payments(
        user.id, operation=operation, status=status, created_from=created_from,
        created_to=created_to, limit=limit, offset=offset,
    )


@router.get("/{payment_id}", response_model=PaymentReadSchema)
async def get_payment(
    payment_id: UUID, user: Annotated[User, Depends(get_current_user)], service: Service,
) -> PaymentReadSchema:
    try:
        return await service.get_payment(payment_id, user_id=user.id, is_admin=user.role == "admin")
    except PaymentNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Payment not found") from error
    except PaymentAccessDeniedError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Payment access denied") from error
