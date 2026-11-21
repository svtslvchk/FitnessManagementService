from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID as PyUUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("operation IN ('purchase', 'refund')"),
        CheckConstraint("amount > 0"),
        CheckConstraint("method IN ('cash', 'card')"),
        CheckConstraint("status IN ('succeeded', 'failed')"),
        Index("ux_successful_purchase_per_membership", "membership_id", unique=True, postgresql_where=text("operation = 'purchase' AND status = 'succeeded'")),
        Index("ux_successful_refund_per_membership", "membership_id", unique=True, postgresql_where=text("operation = 'refund' AND status = 'succeeded'")),
        Index("ix_payments_created_status", "created_at", "status"),
    )

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    membership_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("memberships.id", ondelete="RESTRICT"), nullable=False)
    operation: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    membership: Mapped[Membership] = relationship(back_populates="payments", lazy="selectin")
