from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Visit(Base):
    __tablename__ = "visits"

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    booking_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("class_bookings.id", ondelete="RESTRICT"), nullable=False, unique=True)
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    checked_in_by: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)

    booking: Mapped[ClassBooking] = relationship(back_populates="visit", lazy="selectin")
    checked_in_by_user: Mapped[User] = relationship(back_populates="checked_in_visits", lazy="selectin")
