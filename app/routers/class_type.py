"""HTTP endpoints for training class types."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.class_type import get_class_type_service
from app.exceptions.class_type import ClassTypeAlreadyExistsError, ClassTypeNotFoundError
from app.models import User
from app.schemas.class_type import (
    ClassTypeCreateSchema, ClassTypeListSchema, ClassTypeReadSchema,
    ClassTypeSortField, ClassTypeSortOrder, ClassTypeStatusSchema, ClassTypeUpdateSchema,
)
from app.services.class_type_service import ClassTypeService

router = APIRouter(prefix="/class-types", tags=["class-types"])
require_admin = require_roles("admin")
ClassTypeServiceDep = Annotated[ClassTypeService, Depends(get_class_type_service)]
ClassTypeId = Annotated[int, Path(ge=1, le=9_223_372_036_854_775_807)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=2_147_483_647)]


@router.get("", response_model=ClassTypeListSchema)
async def get_class_types(
    service: ClassTypeServiceDep,
    user: Annotated[User, Depends(get_current_user)],
    is_active: bool | None = None,
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
    sort_by: ClassTypeSortField = "id",
    sort_order: ClassTypeSortOrder = "asc",
) -> ClassTypeListSchema:
    return await service.list_class_types(
        include_inactive=user.role == "admin", is_active=is_active,
        search=search, limit=limit, offset=offset,
        sort_by=sort_by, sort_order=sort_order,
    )


@router.get("/{class_type_id}", response_model=ClassTypeReadSchema)
async def get_class_type(
    class_type_id: ClassTypeId,
    service: ClassTypeServiceDep,
    user: Annotated[User, Depends(get_current_user)],
) -> ClassTypeReadSchema:
    try:
        return await service.get_class_type(
            class_type_id, include_inactive=user.role == "admin",
        )
    except ClassTypeNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Class type not found") from error


@router.post(
    "", response_model=ClassTypeReadSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_class_type(
    data: ClassTypeCreateSchema, service: ClassTypeServiceDep,
) -> ClassTypeReadSchema:
    try:
        return await service.create_class_type(data)
    except ClassTypeAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Class type name is already in use") from error


@router.patch(
    "/{class_type_id}", response_model=ClassTypeReadSchema,
    dependencies=[Depends(require_admin)],
)
async def update_class_type(
    class_type_id: ClassTypeId, data: ClassTypeUpdateSchema, service: ClassTypeServiceDep,
) -> ClassTypeReadSchema:
    try:
        return await service.update_class_type(class_type_id, data)
    except ClassTypeNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Class type not found") from error
    except ClassTypeAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Class type name is already in use") from error


@router.patch(
    "/{class_type_id}/status", response_model=ClassTypeReadSchema,
    dependencies=[Depends(require_admin)],
)
async def change_class_type_status(
    class_type_id: ClassTypeId, data: ClassTypeStatusSchema,
    service: ClassTypeServiceDep,
) -> ClassTypeReadSchema:
    try:
        return await service.set_class_type_status(
            class_type_id, is_active=data.is_active,
        )
    except ClassTypeNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Class type not found") from error
