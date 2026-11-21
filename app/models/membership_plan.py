from __future__ import annotations

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Identity, Integer, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class MembershipPlan(Base):
    __tablename__ = "membership_plans"
    __table_args__ = (
        CheckConstraint("duration_days > 0"),
        CheckConstraint("visit_limit > 0"),
        CheckConstraint("freeze_days_limit >= 0"),
        CheckConstraint("price > 0"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    visit_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    freeze_days_limit: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    memberships: Mapped[list[Membership]] = relationship(back_populates="plan", lazy="selectin")
    price_history: Mapped[list[PlanPriceHistory]] = relationship(back_populates="plan", lazy="selectin")
