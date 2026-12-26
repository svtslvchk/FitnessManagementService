"""HTTP API профилей тренеров; учётные записи управляются через /users/trainers."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.trainer import get_trainer_service
from app.exceptions.trainer import (
    InactiveTrainerAccountError, InvalidTrainerAccountError,
    TrainerAlreadyExistsError, TrainerNotFoundError,
)
from app.exceptions.user import UserNotFoundError
from app.models import User
from app.schemas.trainer import (
    TrainerAvailabilitySchema, TrainerCreateSchema, TrainerListSchema,
    TrainerReadSchema, TrainerSortField, TrainerSortOrder, TrainerUpdateSchema,
)
from app.services.trainer_service import TrainerService

router = APIRouter(prefix="/trainers", tags=["trainers"])
require_admin = require_roles("admin")
TrainerServiceDep = Annotated[TrainerService, Depends(get_trainer_service)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("", response_model=TrainerListSchema)
async def list_trainers(
    service: TrainerServiceDep,
    user: Annotated[User, Depends(get_current_user)],
    is_available: bool | None = None,
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
    sort_by: TrainerSortField = "full_name",
    sort_order: TrainerSortOrder = "asc",
) -> TrainerListSchema:
    return await service.list_trainers(
        include_unavailable=user.role == "admin",
        is_available=is_available,
        search=search, limit=limit, offset=offset,
        sort_by=sort_by, sort_order=sort_order,
    )


@router.get("/{user_id}", response_model=TrainerReadSchema)
async def get_trainer(
    user_id: UUID, service: TrainerServiceDep,
    user: Annotated[User, Depends(get_current_user)],
) -> TrainerReadSchema:
    try:
        return await service.get_trainer(user_id, include_unavailable=user.role == "admin")
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error


@router.post(
    "", response_model=TrainerReadSchema, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_trainer(
    data: TrainerCreateSchema, service: TrainerServiceDep,
) -> TrainerReadSchema:
    try:
        return await service.create_trainer(data)
    except UserNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User account not found") from error
    except TrainerAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trainer profile already exists") from error
    except InvalidTrainerAccountError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "User role must be trainer") from error
    except InactiveTrainerAccountError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trainer account is inactive") from error


@router.patch(
    "/{user_id}", response_model=TrainerReadSchema,
    dependencies=[Depends(require_admin)],
)
async def update_trainer(
    user_id: UUID, data: TrainerUpdateSchema, service: TrainerServiceDep,
) -> TrainerReadSchema:
    try:
        return await service.update_trainer(user_id, data)
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error


@router.patch(
    "/{user_id}/availability", response_model=TrainerReadSchema,
    dependencies=[Depends(require_admin)],
)
async def change_trainer_availability(
    user_id: UUID, data: TrainerAvailabilitySchema, service: TrainerServiceDep,
) -> TrainerReadSchema:
    try:
        return await service.set_trainer_availability(user_id, is_available=data.is_available)
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error
    except InactiveTrainerAccountError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trainer account is inactive") from error
