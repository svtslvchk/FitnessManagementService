from datetime import datetime, timezone
from uuid import UUID

import jwt
from pydantic import ValidationError

from app.core.config import settings
from app.exceptions.auth import InvalidTokenError
from app.schemas.auth import TokenPayloadSchema


_REQUIRED_CLAIMS = ("sub", "iat", "exp", "iss", "aud", "token_type")


def create_access_token(user_id: UUID) -> str:
    issued_at = int(datetime.now(timezone.utc).timestamp())
    payload = {
        "sub": str(user_id),
        "iat": issued_at,
        "exp": issued_at + settings.jwt_access_token_expire_minutes * 60,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "token_type": "access",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> TokenPayloadSchema:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": _REQUIRED_CLAIMS},
        )
        return TokenPayloadSchema.model_validate(payload)
    except (jwt.PyJWTError, ValidationError, TypeError, ValueError) as error:
        raise InvalidTokenError() from error
