from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.scalar(
            select(User).options(raiseload("*")).where(User.id == user_id)
        )

    async def get_by_email(self, email: str) -> User | None:
        return await self.session.scalar(
            select(User).options(raiseload("*"))
            .where(User.email == email.strip().lower())
        )

    async def create(
        self,
        *,
        full_name: str,
        email: str,
        password_hash: str,
        role: str,
    ) -> User:
        user = User(
            full_name=full_name,
            email=email,
            password_hash=password_hash,
            role=role,
        )
        self.session.add(user)
        await self.session.flush()
        return user
