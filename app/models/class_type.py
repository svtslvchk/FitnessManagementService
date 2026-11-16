from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Identity, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ClassType(Base):
    __tablename__ = "class_types"
    __table_args__ = (CheckConstraint("default_duration_minutes > 0"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    specializations: Mapped[list[TrainerSpecialization]] = relationship(back_populates="class_type", lazy="selectin")
    sessions: Mapped[list[ClassSession]] = relationship(back_populates="class_type", foreign_keys="ClassSession.class_type_id", lazy="selectin")
