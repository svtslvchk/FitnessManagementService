from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator
from pydantic.json_schema import SkipJsonSchema


UserRole = Literal["client", "trainer", "admin"]
UserSortField = Literal["id", "full_name", "email", "role", "is_active", "created_at"]
UserSortOrder = Literal["asc", "desc"]


def _normalize_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Full name cannot be empty")
    if "\x00" in value:
        raise ValueError("Full name cannot contain null characters")
    return value.strip()


class UserCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128, repr=False)

    @field_validator("full_name", mode="before")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_name(value)

    @field_validator("email", mode="before")
    @classmethod
    def strip_email(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()


class UserReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: EmailStr
    role: str
    is_active: bool
    created_at: datetime


class UserUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | SkipJsonSchema[None] = Field(
        default_factory=lambda: None, min_length=1, max_length=200
    )

    @field_validator("full_name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> str:
        return _normalize_name(value)


class UserStatusUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool = Field(strict=True)


class UserListSchema(BaseModel):
    items: list[UserReadSchema]
    total: int
    limit: int
    offset: int


class TrainerAccountCreateSchema(UserCreateSchema):
    pass
