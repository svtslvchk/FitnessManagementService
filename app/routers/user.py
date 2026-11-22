from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.auth import get_current_user
from app.dependencies.user import get_user_service
from app.exceptions.user import UserAlreadyExistsError
from app.models import User
from app.schemas.user import UserCreateSchema, UserReadSchema
from app.services.user import UserService


router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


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
