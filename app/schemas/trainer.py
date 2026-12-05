"""Request/response schemas for the trainer profile catalogue.

A trainer first needs a User account with role=trainer, created in /users/trainers.
The profile uses that existing account's UUID as its primary key.
"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text must not contain null characters")
    return value


def _normalize_bio(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _reject_none(value: object) -> object:
    if value is None:
        raise ValueError("Experience years cannot be null")
    return value


TrainerBio = Annotated[
    str, Field(max_length=2000), AfterValidator(_reject_nul),
]
TrainerExperience = Annotated[int, Field(ge=0, le=2_147_483_647, strict=True)]
TrainerSortField = Literal["full_name", "experience_years", "user_id"]
TrainerSortOrder = Literal["asc", "desc"]


class TrainerCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    bio: Annotated[TrainerBio | None, BeforeValidator(_normalize_bio)] = None
    experience_years: TrainerExperience = 0


class TrainerUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bio: Annotated[TrainerBio | None, BeforeValidator(_normalize_bio)] = None
    experience_years: Annotated[
        TrainerExperience | SkipJsonSchema[None], BeforeValidator(_reject_none)
    ] = None


class TrainerAvailabilitySchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_available: bool = Field(strict=True)


class TrainerReadSchema(BaseModel):
    user_id: UUID
    full_name: str
    bio: str | None
    experience_years: int
    is_available: bool
    account_is_active: bool


class TrainerListSchema(BaseModel):
    items: list[TrainerReadSchema]
    total: int
    limit: int
    offset: int
