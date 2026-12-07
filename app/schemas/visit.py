"""A Visit is an actual check-in, not a no-show."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class VisitReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    booking_id: UUID
    checked_in_at: datetime
    checked_in_by: UUID
