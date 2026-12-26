"""Управление специализациями по UUID тренера и идентификатору вида занятия."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.trainer_specialization import get_trainer_specialization_service
from app.exceptions.class_type import ClassTypeNotFoundError
from app.exceptions.trainer import InactiveTrainerAccountError, TrainerNotFoundError
from app.exceptions.trainer_specialization import (
    InactiveClassTypeError,
    TrainerSpecializationAlreadyExistsError,
    TrainerSpecializationInUseError,
    TrainerSpecializationNotFoundError,
)
from app.models import User
from app.schemas.trainer_specialization import (
    TrainerSpecializationCreateSchema,
    TrainerSpecializationListSchema,
    TrainerSpecializationReadSchema,
)
from app.services.trainer_specialization_service import TrainerSpecializationService

router = APIRouter(prefix="/trainers", tags=["trainer-specializations"])
require_admin = require_roles("admin")
ServiceDep = Annotated[TrainerSpecializationService, Depends(get_trainer_specialization_service)]
ClassTypeId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("/{trainer_id}/specializations", response_model=TrainerSpecializationListSchema)
async def list_trainer_specializations(
    trainer_id: UUID,
    service: ServiceDep,
    user: Annotated[User, Depends(get_current_user)],
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
) -> TrainerSpecializationListSchema:
    try:
        return await service.list_specializations(
            trainer_id, include_inactive=user.role == "admin",
            search=search, limit=limit, offset=offset,
        )
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error


@router.post(
    "/{trainer_id}/specializations",
    response_model=TrainerSpecializationReadSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def add_trainer_specialization(
    trainer_id: UUID,
    data: TrainerSpecializationCreateSchema,
    service: ServiceDep,
) -> TrainerSpecializationReadSchema:
    try:
        return await service.add_specialization(trainer_id, data)
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error
    except ClassTypeNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Class type not found") from error
    except InactiveTrainerAccountError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trainer account is inactive") from error
    except InactiveClassTypeError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Class type is inactive") from error
    except TrainerSpecializationAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Trainer specialization already exists") from error


@router.delete(
    "/{trainer_id}/specializations/{class_type_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_admin)],
)
async def remove_trainer_specialization(
    trainer_id: UUID,
    class_type_id: ClassTypeId,
    service: ServiceDep,
) -> None:
    try:
        await service.remove_specialization(trainer_id, class_type_id)
    except TrainerNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer not found") from error
    except TrainerSpecializationNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trainer specialization not found") from error
    except TrainerSpecializationInUseError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Trainer specialization is referenced by scheduled or historical sessions",
        ) from error
