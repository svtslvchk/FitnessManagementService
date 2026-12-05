from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class LoginSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=1, repr=False)

    @field_validator("email", mode="before")
    @classmethod
    def strip_email(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()


class TokenSchema(BaseModel):
    access_token: str
    token_type: Literal["bearer"]


class TokenPayloadSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sub: UUID
    iat: int = Field(strict=True)
    exp: int = Field(strict=True)
    iss: str
    aud: str
    token_type: Literal["access"]
