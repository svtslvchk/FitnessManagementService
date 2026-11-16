from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID as PyUUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Numeric, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class PlanPriceHistory(Base):
    __tablename__ = "plan_price_history"
    __table_args__ = (
        CheckConstraint("old_price > 0"),
        CheckConstraint("new_price > 0"),
        CheckConstraint("old_price <> new_price", name="ck_price_really_changed"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    plan_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("membership_plans.id", ondelete="RESTRICT"), nullable=False)
    old_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    new_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    changed_by: Mapped[PyUUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    plan: Mapped[MembershipPlan] = relationship(back_populates="price_history", lazy="selectin")
    changed_by_user: Mapped[User | None] = relationship(back_populates="price_changes", lazy="selectin")
