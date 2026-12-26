"""Схемы API групповых занятий с учётом часовых поясов."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema


def _not_null(value: object) -> object:
    if value is None:
        raise ValueError("An explicitly provided field cannot be null")
    return value


Id = Annotated[int, Field(strict=True, ge=1, le=9_223_372_036_854_775_807)]
Capacity = Annotated[int, Field(strict=True, gt=0, le=2_147_483_647)]
SessionStatus = Literal["scheduled", "completed", "cancelled"]
SessionSortOrder = Literal["asc", "desc"]


class ClassSessionCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_type_id: Id
    trainer_id: UUID
    room_id: Id
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None  # По умолчанию используется длительность вида занятия.
    capacity: Capacity

    @model_validator(mode="after")
    def valid_interval(self):
        if self.ends_at is not None and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be later than starts_at")
        return self


class ClassSessionUpdateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_type_id: Annotated[Id | SkipJsonSchema[None], BeforeValidator(_not_null)] = None
    trainer_id: Annotated[UUID | SkipJsonSchema[None], BeforeValidator(_not_null)] = None
    room_id: Annotated[Id | SkipJsonSchema[None], BeforeValidator(_not_null)] = None
    starts_at: Annotated[AwareDatetime | SkipJsonSchema[None], BeforeValidator(_not_null)] = None
    ends_at: Annotated[AwareDatetime | SkipJsonSchema[None], BeforeValidator(_not_null)] = None
    capacity: Annotated[Capacity | SkipJsonSchema[None], BeforeValidator(_not_null)] = None

    @model_validator(mode="after")
    def valid_interval(self):
        if (self.starts_at is not None and self.ends_at is not None
                and self.ends_at <= self.starts_at):
            raise ValueError("ends_at must be later than starts_at")
        return self


class ClassSessionReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    class_type_id: int
    trainer_id: UUID
    room_id: int
    starts_at: datetime
    ends_at: datetime
    capacity: int
    status: SessionStatus
    created_at: datetime


class ClassSessionListSchema(BaseModel):
    items: list[ClassSessionReadSchema]
    total: int
    limit: int
    offset: int
