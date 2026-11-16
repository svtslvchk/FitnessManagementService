from __future__ import annotations

from datetime import datetime
from uuid import UUID as PyUUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import ExcludeConstraint, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ClassSession(Base):
    __tablename__ = "class_sessions"

    id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    class_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("class_types.id", ondelete="RESTRICT"), nullable=False)
    trainer_id: Mapped[PyUUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trainers.user_id", ondelete="RESTRICT"), nullable=False)
    room_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default=text("'scheduled'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("capacity > 0"),
        CheckConstraint("status IN ('scheduled', 'completed', 'cancelled')"),
        CheckConstraint("ends_at > starts_at", name="ck_session_period"),
        ForeignKeyConstraint(
            ["trainer_id", "class_type_id"],
            ["trainer_specializations.trainer_id", "trainer_specializations.class_type_id"],
            name="fk_session_trainer_specialization",
            ondelete="RESTRICT",
        ),
        ExcludeConstraint(
            (trainer_id, "="),
            (func.tstzrange(starts_at, ends_at, text("'[)'")), "&&"),
            where=text("status <> 'cancelled'"),
            name="ex_trainer_session_overlap",
            using="gist",
        ),
        ExcludeConstraint(
            (room_id, "="),
            (func.tstzrange(starts_at, ends_at, text("'[)'")), "&&"),
            where=text("status <> 'cancelled'"),
            name="ex_room_session_overlap",
            using="gist",
        ),
        Index("ix_sessions_start_status", "starts_at", "status"),
    )

    class_type: Mapped[ClassType] = relationship(back_populates="sessions", foreign_keys=[class_type_id], lazy="selectin")
    trainer: Mapped[Trainer] = relationship(back_populates="sessions", foreign_keys=[trainer_id], lazy="selectin")
    room: Mapped[Room] = relationship(back_populates="sessions", lazy="selectin")
    bookings: Mapped[list[ClassBooking]] = relationship(back_populates="session", lazy="selectin")
