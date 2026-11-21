from __future__ import annotations

from uuid import UUID as PyUUID

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Trainer(Base):
    __tablename__ = "trainers"
    __table_args__ = (CheckConstraint("experience_years >= 0"),)

    user_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    experience_years: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    user: Mapped[User] = relationship(back_populates="trainer", lazy="selectin")
    specializations: Mapped[list[TrainerSpecialization]] = relationship(back_populates="trainer", lazy="selectin")
    sessions: Mapped[list[ClassSession]] = relationship(back_populates="trainer", foreign_keys="ClassSession.trainer_id", lazy="selectin")
