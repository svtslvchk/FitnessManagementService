"""Request and response contracts for the room catalogue."""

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


RoomName = Annotated[
    str,
    Field(min_length=1, max_length=100),
    BeforeValidator(_strip_name),
    AfterValidator(_reject_nul),
]
RoomCapacity = Annotated[int, Field(gt=0, le=2_147_483_647, strict=True)]
RoomDescription = Annotated[str, AfterValidator(_reject_nul)]
RoomSortField = Literal["id", "name", "capacity"]
RoomSortOrder = Literal["asc", "desc"]


class RoomCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: RoomName
    capacity: RoomCapacity
    description: RoomDescription | None = None


class RoomUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[RoomName | SkipJsonSchema[None], BeforeValidator(_reject_none)] = None
    capacity: Annotated[RoomCapacity | SkipJsonSchema[None], BeforeValidator(_reject_none)] = None
    description: RoomDescription | None = None


class RoomStatusSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: bool = Field(strict=True)


class RoomReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    capacity: int
    description: str | None
    is_active: bool


class RoomListSchema(BaseModel):
    items: list[RoomReadSchema]
    total: int
    limit: int
    offset: int
