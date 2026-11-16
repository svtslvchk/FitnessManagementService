from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import Boolean, CheckConstraint, DateTime, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('client', 'trainer', 'admin')"),
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
    )

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    trainer: Mapped[Trainer | None] = relationship(back_populates="user", uselist=False, lazy="selectin")
    memberships: Mapped[list[Membership]] = relationship(back_populates="user", lazy="selectin")
    bookings: Mapped[list[ClassBooking]] = relationship(back_populates="user", lazy="selectin")
    checked_in_visits: Mapped[list[Visit]] = relationship(back_populates="checked_in_by_user", lazy="selectin")
    price_changes: Mapped[list[PlanPriceHistory]] = relationship(back_populates="changed_by_user", lazy="selectin")
    audit_logs: Mapped[list[AuditLog]] = relationship(back_populates="changed_by_user", lazy="selectin")
