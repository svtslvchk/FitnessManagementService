from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.payment import PaymentMethod, PaymentReadSchema


MembershipStatus = Literal["active", "frozen", "exhausted", "expired", "cancelled"]


class MembershipPurchaseSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: int = Field(gt=0, le=9_223_372_036_854_775_807, strict=True)
    payment_method: PaymentMethod


class MembershipReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    plan_id: int
    purchased_price: Decimal
    purchased_duration_days: int
    purchased_visit_limit: int
    purchased_freeze_days_limit: int
    visits_left: int
    starts_at: datetime
    expires_at: datetime
    status: MembershipStatus
    created_at: datetime


class MembershipListSchema(BaseModel):
    items: list[MembershipReadSchema]
    total: int
    limit: int
    offset: int


class MembershipPurchaseResultSchema(BaseModel):
    membership: MembershipReadSchema
    payment: PaymentReadSchema


class MembershipRefundSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MembershipRefundResultSchema(BaseModel):
    membership: MembershipReadSchema
    payment: PaymentReadSchema
