from app.schemas.attendance_analytics import (
    AttendancePoint, ClientAttendance, AttendanceSlot, GroupMetrics, ScheduleSlot,
    SessionFill, BookingTotals, BookingPoint, UsageTotals, SessionMetrics, BookingOutcomePoint,
)


class AttendanceAnalyticsService:
    def __init__(self, uow_factory):
        self.uow_factory = uow_factory

    async def timeline(self, start, end, grain, filters):
        async with self.uow_factory() as uow:
            return [AttendancePoint(**r) for r in await uow.analytics.attendance_timeline(start,end,grain,**filters)]

    async def clients(self,start,end,user_id,limit,offset,filters):
        async with self.uow_factory() as uow:
            return [ClientAttendance(**r) for r in await uow.analytics.attendance_clients(start,end,user_id,limit,offset,**filters)]

    async def slots(self,start,end,filters):
        async with self.uow_factory() as uow:
            return [AttendanceSlot(**r) for r in await uow.analytics.attendance_slots(start,end,**filters)]

    async def groups(self,start,end,dimension,filters):
        async with self.uow_factory() as uow:
            return [GroupMetrics(**r) for r in await uow.analytics.session_groups(start,end,dimension,**filters)]

    async def schedule_slots(self,start,end,filters):
        async with self.uow_factory() as uow:
            return [ScheduleSlot(**r) for r in await uow.analytics.schedule_slots(start,end,**filters)]

    async def fill(self,start,end,limit,offset,filters):
        async with self.uow_factory() as uow:
            return [SessionFill(**r) for r in await uow.analytics.session_fill(start,end,limit,offset,**filters)]

    async def bookings(self,start,end,filters):
        async with self.uow_factory() as uow:
            return BookingTotals(**await uow.analytics.booking_summary(start,end,**filters))

    async def booking_timeline(self,start,end,grain,filters):
        async with self.uow_factory() as uow:
            return [BookingPoint(**r) for r in await uow.analytics.booking_timeline(start,end,grain,**filters)]

    async def usage(self,start,end,filters):
        async with self.uow_factory() as uow:
            return UsageTotals(**await uow.analytics.usage_summary(start,end,**filters))

    async def attendance_summary(self,start,end,filters):
        async with self.uow_factory() as uow:
            return SessionMetrics(**await uow.analytics.attendance_summary(start,end,**filters))

    async def booking_outcomes(self,start,end,grain,filters):
        async with self.uow_factory() as uow:
            return [BookingOutcomePoint(**r) for r in await uow.analytics.booking_outcomes(start,end,grain,**filters)]
