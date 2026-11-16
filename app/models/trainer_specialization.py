from __future__ import annotations

from uuid import UUID as PyUUID

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class TrainerSpecialization(Base):
    __tablename__ = "trainer_specializations"

    trainer_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trainers.user_id", ondelete="RESTRICT"), primary_key=True)
    class_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("class_types.id", ondelete="RESTRICT"), primary_key=True)

    trainer: Mapped[Trainer] = relationship(back_populates="specializations", lazy="selectin")
    class_type: Mapped[ClassType] = relationship(back_populates="specializations", lazy="selectin")
