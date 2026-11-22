from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.core.jwt import decode_access_token
from app.db.uow import UnitOfWork
from app.dependencies.user import get_uow_factory, get_user_service
from app.exceptions.auth import (
    InactiveUserError,
    InsufficientPermissionsError,
    InvalidTokenError,
)
from app.exceptions.user import UserNotFoundError
from app.models import User
from app.services.auth_service import AuthService
from app.services.user import UserService


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login")


def get_auth_service(
    uow_factory: Callable[[], UnitOfWork] = Depends(get_uow_factory),
) -> AuthService:
    return AuthService(uow_factory)


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    user_service: UserService = Depends(get_user_service),
) -> User:
    try:
        payload = decode_access_token(token)
    except InvalidTokenError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error
    try:
        user = await user_service.get_user(payload.sub)
    except UserNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Inactive account",
        ) from InactiveUserError()
    return user


def require_roles(*allowed_roles: str) -> Callable[..., Awaitable[User]]:
    if not allowed_roles:
        raise ValueError("At least one role is required")

    async def check_role(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            ) from InsufficientPermissionsError()
        return user

    return check_role
