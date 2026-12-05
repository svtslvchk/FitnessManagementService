from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies.auth import get_current_user, require_roles
from app.dependencies.user import get_user_service
from app.exceptions.auth import InactiveUserError
from app.exceptions.user import (
    SelfDeactivationError,
    UserAlreadyExistsError,
    UserNotFoundError,
)
from app.models import User
from app.schemas.user import (
    TrainerAccountCreateSchema,
    UserCreateSchema,
    UserListSchema,
    UserReadSchema,
    UserRole,
    UserSortField,
    UserSortOrder,
    UserStatusUpdateSchema,
    UserUpdateSchema,
)
from app.services.user import UserService


router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])
require_admin = require_roles("admin")


@router.post("/register", response_model=UserReadSchema,
             status_code=status.HTTP_201_CREATED)
async def register_client(
    data: UserCreateSchema,
    service: UserService = Depends(get_user_service),
) -> UserReadSchema:
    try:
        return UserReadSchema.model_validate(await service.register_client(data))
    except UserAlreadyExistsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered") from error


@users_router.get("/me", response_model=UserReadSchema)
async def get_me(user: User = Depends(get_current_user)) -> UserReadSchema:
    return UserReadSchema.model_validate(user)


@users_router.patch("/me", response_model=UserReadSchema)
async def update_me(
    data: UserUpdateSchema,
    user: User = Depends(get_current_user),
    service: UserService = Depends(get_user_service),
) -> UserReadSchema:
    try:
        updated = await service.update_current_user(user.id, data)
    except UserNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from error
    except InactiveUserError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Inactive account") from error
    return UserReadSchema.model_validate(updated)


@users_router.get("", response_model=UserListSchema, dependencies=[Depends(require_admin)])
async def get_users(
    service: UserService = Depends(get_user_service),
    role: UserRole | None = None,
    is_active: bool | None = None,
    search: Annotated[str | None, Query(pattern=r"^[^\x00]*$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    sort_by: UserSortField = "created_at",
    sort_order: UserSortOrder = "desc",
) -> UserListSchema:
    return await service.get_users(
        role=role, is_active=is_active, search=search, limit=limit,
        offset=offset, sort_by=sort_by, sort_order=sort_order,
    )


@users_router.post(
    "/trainers",
    response_model=UserReadSchema,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_trainer_account(
    data: TrainerAccountCreateSchema,
    service: UserService = Depends(get_user_service),
) -> UserReadSchema:
    try:
        user = await service.create_trainer_account(data)
    except UserAlreadyExistsError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, "Email is already registered") from error
    return UserReadSchema.model_validate(user)


@users_router.get(
    "/{user_id}", response_model=UserReadSchema, dependencies=[Depends(require_admin)]
)
async def get_user(
    user_id: UUID,
    service: UserService = Depends(get_user_service),
) -> UserReadSchema:
    try:
        user = await service.get_user(user_id)
    except UserNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from error
    return UserReadSchema.model_validate(user)


@users_router.patch("/{user_id}/status", response_model=UserReadSchema)
async def update_user_status(
    user_id: UUID,
    data: UserStatusUpdateSchema,
    admin: User = Depends(require_admin),
    service: UserService = Depends(get_user_service),
) -> UserReadSchema:
    try:
        user = await service.update_user_status(admin.id, user_id, data.is_active)
    except UserNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from error
    except SelfDeactivationError as error:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Administrators cannot deactivate their own account"
        ) from error
    return UserReadSchema.model_validate(user)
