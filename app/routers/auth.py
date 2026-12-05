from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import ValidationError

from app.dependencies.auth import get_auth_service
from app.exceptions.auth import InactiveUserError, InvalidCredentialsError
from app.schemas.auth import LoginSchema, TokenSchema
from app.services.auth_service import AuthService


router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenSchema)
async def login(
    form: OAuth2PasswordRequestForm = Depends(),
    service: AuthService = Depends(get_auth_service),
) -> TokenSchema:
    try:
        data = LoginSchema(email=form.username, password=form.password)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail="Invalid login form",
        ) from error
    try:
        return await service.login(data)
    except InvalidCredentialsError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error
    except InactiveUserError as error:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive account",
        ) from error
