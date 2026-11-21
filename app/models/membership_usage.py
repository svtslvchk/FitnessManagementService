from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, SmallInteger, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class MembershipUsage(Base):
    __tablename__ = "membership_usage"
    __table_args__ = (
        CheckConstraint("delta IN (-1, 1)"),
        CheckConstraint("reason IN ('check_in', 'no_show', 'admin_correction')"),
        CheckConstraint("(reason IN ('check_in', 'no_show') AND delta = -1 AND compensates_usage_id IS NULL) OR (reason = 'admin_correction' AND delta = 1 AND compensates_usage_id IS NOT NULL)", name="ck_usage_reason_delta"),
        ForeignKeyConstraint(
            ["booking_id", "membership_id"], ["class_bookings.id", "class_bookings.membership_id"],
            name="fk_usage_booking_membership", ondelete="RESTRICT",
        ),
        UniqueConstraint("booking_id", "reason", name="uq_usage_booking_reason"),
        Index("ux_usage_one_debit_per_booking", "booking_id", unique=True, postgresql_where=text("delta = -1")),
        Index("ix_usage_membership_time", "membership_id", "created_at"),
    )

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    membership_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("memberships.id", ondelete="RESTRICT"), nullable=False)
    booking_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("class_bookings.id", ondelete="RESTRICT"), nullable=False)
    delta: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    reason: Mapped[str] = mapped_column(String(30), nullable=False)
    compensates_usage_id: Mapped[PyUUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("membership_usage.id", ondelete="RESTRICT"), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    membership: Mapped[Membership] = relationship(back_populates="usage_records", foreign_keys=[membership_id], lazy="selectin")
    booking: Mapped[ClassBooking] = relationship(
        back_populates="usage_records",
        primaryjoin="and_(MembershipUsage.booking_id == ClassBooking.id, MembershipUsage.membership_id == ClassBooking.membership_id)",
        foreign_keys=[booking_id],
        lazy="selectin",
    )
    compensates: Mapped[MembershipUsage | None] = relationship(
        back_populates="compensated_by", remote_side=[id], foreign_keys=[compensates_usage_id], lazy="selectin",
    )
    compensated_by: Mapped[MembershipUsage | None] = relationship(
        back_populates="compensates", uselist=False, foreign_keys=[compensates_usage_id], lazy="selectin",
    )
