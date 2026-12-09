from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel


class AttendancePoint(BaseModel):
    period: date
    visits: int
    unique_clients: int


class ClientAttendance(BaseModel):
    user_id: UUID
    full_name: str
    visits: int


class AttendanceSlot(BaseModel):
    weekday: int
    hour: int
    visits: int


class SessionMetrics(BaseModel):
    sessions: int
    completed_sessions: int
    scheduled_minutes: Decimal
    reserved: int
    capacity: int
    visits: int
    average_attendance: Decimal | None
    attendance_percent: Decimal | None
    reservation_percent: Decimal | None


class GroupMetrics(SessionMetrics):
    entity_id: UUID | int
    name: str
    rank: int


class ScheduleSlot(SessionMetrics):
    weekday: int
    hour: int


class SessionFill(BaseModel):
    session_id: UUID
    starts_at: datetime
    status: str
    trainer_id: UUID
    room_id: int
    class_type_id: int
    capacity: int
    reserved: int
    attended: int
    reservation_percent: Decimal
    attendance_percent: Decimal | None


class BookingTotals(BaseModel):
    bookings: int
    booked: int
    attended: int
    no_show: int
    cancelled: int
    cancelled_by_club: int
    cancellation_percent: Decimal | None
    no_show_percent: Decimal | None


class BookingPoint(BookingTotals):
    period: date


class UsageTotals(BaseModel):
    check_in_debits: int
    no_show_debits: int
    debits: int
    compensations: int
    net_visits_used: int


class BookingOutcomePoint(BaseModel):
    period: date
    cancellations: int
    no_shows: int
