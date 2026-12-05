"""Request and response contracts for the class type catalogue."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema


def _strip_name(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _reject_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Text cannot contain null characters")
    return value


def _reject_none(value: object) -> object:
    if value is None:
        raise ValueError("Only description can be null")
    return value


ClassTypeName = Annotated[
    str,
    Field(min_length=1, max_length=100),
    BeforeValidator(_strip_name),
    AfterValidator(_reject_nul),
]
ClassDurationMinutes = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
ClassTypeDescription = Annotated[str, AfterValidator(_reject_nul)]
ClassTypeSortField = Literal["id", "name", "default_duration_minutes"]
ClassTypeSortOrder = Literal["asc", "desc"]


class ClassTypeCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ClassTypeName
    default_duration_minutes: ClassDurationMinutes
    description: ClassTypeDescription | None = None


class ClassTypeUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[ClassTypeName | SkipJsonSchema[None], BeforeValidator(_reject_none)] = None
    default_duration_minutes: Annotated[
        ClassDurationMinutes | SkipJsonSchema[None], BeforeValidator(_reject_none)
    ] = None
    description: ClassTypeDescription | None = None


class ClassTypeStatusSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool = Field(strict=True)


class ClassTypeReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    default_duration_minutes: int
    description: str | None
    is_active: bool


class ClassTypeListSchema(BaseModel):
    items: list[ClassTypeReadSchema]
    total: int
    limit: int
    offset: int
