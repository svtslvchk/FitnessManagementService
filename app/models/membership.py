from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID as PyUUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    plan_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("membership_plans.id", ondelete="RESTRICT"), nullable=False)
    purchased_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    purchased_duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    purchased_visit_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    purchased_freeze_days_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    visits_left: Mapped[int] = mapped_column(Integer, nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("purchased_price > 0"),
        CheckConstraint("purchased_duration_days > 0"),
        CheckConstraint("purchased_visit_limit > 0"),
        CheckConstraint("purchased_freeze_days_limit >= 0"),
        CheckConstraint("visits_left >= 0"),
        CheckConstraint("status IN ('active', 'frozen', 'exhausted', 'expired', 'cancelled')"),
        CheckConstraint("expires_at > starts_at", name="ck_memberships_time"),
        CheckConstraint("visits_left <= purchased_visit_limit", name="ck_memberships_visits_limit"),
        UniqueConstraint("id", "user_id", name="uq_memberships_id_user"),
        Index("ux_memberships_one_live_per_user", "user_id", unique=True, postgresql_where=text("status IN ('active', 'frozen')")),
        Index("ix_memberships_user_history", "user_id", starts_at.desc()),
    )

    user: Mapped[User] = relationship(back_populates="memberships", lazy="selectin")
    plan: Mapped[MembershipPlan] = relationship(back_populates="memberships", lazy="selectin")
    freezes: Mapped[list[MembershipFreeze]] = relationship(back_populates="membership", lazy="selectin")
    bookings: Mapped[list[ClassBooking]] = relationship(
        back_populates="membership",
        primaryjoin="and_(Membership.id == ClassBooking.membership_id, Membership.user_id == ClassBooking.user_id)",
        foreign_keys="ClassBooking.membership_id",
        lazy="selectin",
    )
    usage_records: Mapped[list[MembershipUsage]] = relationship(back_populates="membership", foreign_keys="MembershipUsage.membership_id", lazy="selectin")
    payments: Mapped[list[Payment]] = relationship(back_populates="membership", lazy="selectin")
