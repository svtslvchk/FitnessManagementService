from fastapi import APIRouter, Depends, HTTPException, status

from app.dependencies.user import get_user_service
from app.exceptions.user import UserAlreadyExistsError
from app.schemas.user import UserCreate, UserRead
from app.services.user_service import UserService


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def register_client(
    data: UserCreate,
    service: UserService = Depends(get_user_service),
) -> UserRead:
    try:
        return UserRead.model_validate(await service.register_client(data))
    except UserAlreadyExistsError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email is already registered") from error
