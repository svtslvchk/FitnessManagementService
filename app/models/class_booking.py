from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ClassBooking(Base):
    __tablename__ = "class_bookings"
    __table_args__ = (
        CheckConstraint("status IN ('booked', 'attended', 'no_show', 'cancelled', 'cancelled_by_club')"),
        CheckConstraint("(status IN ('cancelled', 'cancelled_by_club') AND cancelled_at IS NOT NULL) OR (status NOT IN ('cancelled', 'cancelled_by_club') AND cancelled_at IS NULL)", name="ck_booking_cancel_time"),
        ForeignKeyConstraint(
            ["membership_id", "user_id"], ["memberships.id", "memberships.user_id"],
            name="fk_booking_owned_membership", ondelete="RESTRICT",
        ),
        UniqueConstraint("id", "membership_id", name="uq_booking_id_membership"),
        Index("ux_active_booking_per_user_session", "session_id", "user_id", unique=True, postgresql_where=text("status IN ('booked', 'attended', 'no_show')")),
        Index("ix_bookings_session_status", "session_id", "status"),
        Index("ix_bookings_membership_status", "membership_id", "status"),
    )

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    session_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("class_sessions.id", ondelete="RESTRICT"), nullable=False)
    user_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    membership_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'booked'"))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    session: Mapped[ClassSession] = relationship(back_populates="bookings", lazy="selectin")
    user: Mapped[User] = relationship(back_populates="bookings", foreign_keys=[user_id], lazy="selectin")
    membership: Mapped[Membership] = relationship(
        back_populates="bookings",
        primaryjoin="and_(ClassBooking.membership_id == Membership.id, ClassBooking.user_id == Membership.user_id)",
        foreign_keys=[membership_id],
        lazy="selectin",
    )
    visit: Mapped[Visit | None] = relationship(back_populates="booking", uselist=False, lazy="selectin")
    usage_records: Mapped[list[MembershipUsage]] = relationship(
        back_populates="booking",
        primaryjoin="and_(ClassBooking.id == MembershipUsage.booking_id, ClassBooking.membership_id == MembershipUsage.membership_id)",
        foreign_keys="MembershipUsage.booking_id",
        lazy="selectin",
    )
