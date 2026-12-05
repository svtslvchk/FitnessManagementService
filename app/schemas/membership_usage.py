from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


DebitReason = Literal["check_in", "no_show"]
UsageReason = Literal["check_in", "no_show", "admin_correction"]


class MembershipUsageReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    membership_id: UUID
    booking_id: UUID
    delta: Literal[-1, 1]
    reason: UsageReason
    compensates_usage_id: UUID | None
    created_at: datetime


class MembershipVisitBalanceSchema(BaseModel):
    visits_left: int
    reserved_visits: int
    available_visits: int


class MembershipUsageListSchema(BaseModel):
    items: list[MembershipUsageReadSchema]
    total: int
    limit: int
    offset: int


class MembershipUsageCompensationSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
