from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.user import get_user_service
from app.exceptions.user import UserAlreadyExistsError
from app.schemas.user import UserCreateSchema, UserSchema
from app.services.user import UserService


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserSchema,
             status_code=status.HTTP_201_CREATED)
async def register_client(
    data: UserCreateSchema,
    service: UserService = Depends(get_user_service),
) -> UserSchema:
    try:
        return UserSchema.model_validate(await service.register_client(data))
    except UserAlreadyExistsError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered") from error
