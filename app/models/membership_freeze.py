from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, func, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class MembershipFreeze(Base):
    __tablename__ = "membership_freezes"
    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    membership_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("memberships.id", ondelete="RESTRICT"), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    days_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("days_count > 0"),
        CheckConstraint("ends_at > starts_at", name="ck_freeze_period"),
        CheckConstraint("ends_at = starts_at + days_count * interval '24 hours'", name="ck_freeze_whole_days"),
        ExcludeConstraint(
            (membership_id, "="),
            (func.tstzrange(starts_at, ends_at, text("'[)'")), "&&"),
            name="ex_freeze_overlap",
            using="gist",
        ),
        Index("ix_freezes_membership_time", "membership_id", "starts_at"),
    )

    membership: Mapped[Membership] = relationship(back_populates="freezes", lazy="selectin")
