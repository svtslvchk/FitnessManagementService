"""Схемы бронирований клиентов: запись резервирует посещение, но не списывает его."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


BookingStatus = Literal["booked", "attended", "no_show", "cancelled", "cancelled_by_club"]


class ClassBookingCreateSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: UUID


class ClassBookingReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    user_id: UUID
    membership_id: UUID
    status: BookingStatus
    booked_at: datetime
    cancelled_at: datetime | None


class ClassBookingListSchema(BaseModel):
    items: list[ClassBookingReadSchema]
    total: int
    limit: int
    offset: int
