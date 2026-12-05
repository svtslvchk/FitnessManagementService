"""API contracts for the many-to-many trainer/class-type specialization links."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TrainerSpecializationCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    class_type_id: int = Field(strict=True, ge=1, le=9_223_372_036_854_775_807)


class TrainerSpecializationReadSchema(BaseModel):
    trainer_id: UUID
    class_type_id: int
    class_type_name: str
    class_type_is_active: bool


class TrainerSpecializationListSchema(BaseModel):
    items: list[TrainerSpecializationReadSchema]
    total: int
    limit: int
    offset: int
