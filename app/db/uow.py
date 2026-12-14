from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.membership_freeze_repository import MembershipFreezeRepository
from app.repositories.membership_plan_repository import MembershipPlanRepository
from app.repositories.membership_repository import MembershipRepository
from app.repositories.membership_usage_repository import MembershipUsageRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.plan_price_history_repository import PlanPriceHistoryRepository
from app.repositories.user import UserRepository
from app.repositories.room_repository import RoomRepository
from app.repositories.class_type_repository import ClassTypeRepository
from app.repositories.trainer_repository import TrainerRepository
from app.repositories.trainer_specialization_repository import TrainerSpecializationRepository
from app.repositories.class_session_repository import ClassSessionRepository
from app.repositories.class_booking_repository import ClassBookingRepository


class UnitOfWork:
    def __init__(
            self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        self.session_factory = session_factory
        self.session: AsyncSession | None = None
        self.analytics: AnalyticsRepository | None = None
        self.users: UserRepository | None = None
        self.membership_plans: MembershipPlanRepository | None = None
        self.plan_price_history: PlanPriceHistoryRepository | None = None
        self.memberships: MembershipRepository | None = None
        self.membership_freezes: MembershipFreezeRepository | None = None
        self.membership_usage: MembershipUsageRepository | None = None
        self.payments: PaymentRepository | None = None
        self.rooms: RoomRepository | None = None
        self.class_types: ClassTypeRepository | None = None
        self.trainers: TrainerRepository | None = None
        self.trainer_specializations: TrainerSpecializationRepository | None = None
        self.class_sessions: ClassSessionRepository | None = None
        self.class_bookings: ClassBookingRepository | None = None

    async def __aenter__(self) -> "UnitOfWork":
        self.session = self.session_factory()
        self.analytics = AnalyticsRepository(self.session)
        self.users = UserRepository(self.session)
        self.membership_plans = MembershipPlanRepository(self.session)
        self.plan_price_history = PlanPriceHistoryRepository(self.session)
        self.memberships = MembershipRepository(self.session)
        self.membership_freezes = MembershipFreezeRepository(self.session)
        self.membership_usage = MembershipUsageRepository(self.session)
        self.payments = PaymentRepository(self.session)
        self.rooms = RoomRepository(self.session)
        self.class_types = ClassTypeRepository(self.session)
        self.trainers = TrainerRepository(self.session)
        self.trainer_specializations = TrainerSpecializationRepository(self.session)
        self.class_sessions = ClassSessionRepository(self.session)
        self.class_bookings = ClassBookingRepository(self.session)
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        if self.session is None:
            return
        try:
            if self.session.in_transaction():
                await self.session.rollback()
        finally:
            await self.session.close()
            self.session = None
            self.analytics = None
            self.users = None
            self.membership_plans = None
            self.plan_price_history = None
            self.memberships = None
            self.membership_freezes = None
            self.membership_usage = None
            self.payments = None
            self.rooms = None
            self.class_types = None
            self.trainers = None
            self.trainer_specializations = None
            self.class_sessions = None
            self.class_bookings = None

    async def commit(self) -> None:
        if self.session is None:
            raise RuntimeError("Unit of Work is not active")
        await self.session.commit()

    async def rollback(self) -> None:
        if self.session is None:
            raise RuntimeError("Unit of Work is not active")
        await self.session.rollback()

    def detach(self, entity: object) -> None:
        if self.session is None:
            raise RuntimeError("Unit of Work is not active")
        self.session.expunge(entity)
