from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.membership import MembershipReadSchema


class MembershipFreezeCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days_count: int = Field(ge=1, le=2_147_483_647, strict=True)


class MembershipFreezeReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    membership_id: UUID
    starts_at: datetime
    ends_at: datetime
    days_count: int
    created_at: datetime


class MembershipFreezeListSchema(BaseModel):
    items: list[MembershipFreezeReadSchema]
    total: int
    limit: int
    offset: int


class MembershipFreezeResultSchema(BaseModel):
    membership: MembershipReadSchema
    freeze: MembershipFreezeReadSchema
