from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


PaymentMethod = Literal["cash", "card"]
PaymentOperation = Literal["purchase", "refund"]
PaymentStatus = Literal["succeeded", "failed"]


class PaymentReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    membership_id: UUID
    operation: PaymentOperation
    amount: Decimal
    method: PaymentMethod
    status: PaymentStatus
    created_at: datetime


class PaymentListSchema(BaseModel):
    items: list[PaymentReadSchema]
    total: int
    limit: int
    offset: int
