from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload

from app.models import User
from app.schemas.user import UserRole, UserSortField, UserSortOrder


_SORT_COLUMNS = {
    "id": User.id,
    "full_name": User.full_name,
    "email": User.email,
    "role": User.role,
    "is_active": User.is_active,
    "created_at": User.created_at,
}


def _user_filters(
    role: UserRole | None, is_active: bool | None, search: str | None
) -> list[ColumnElement[bool]]:
    filters = []
    if role is not None:
        filters.append(User.role == role)
    if is_active is not None:
        filters.append(User.is_active == is_active)
    if search and (term := search.strip()):
        filters.append(or_(
            User.full_name.icontains(term, autoescape=True),
            User.email.icontains(term, autoescape=True),
        ))
    return filters


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_all(
        self,
        *,
        role: UserRole | None = None,
        is_active: bool | None = None,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: UserSortField = "created_at",
        sort_order: UserSortOrder = "desc",
    ) -> list[User]:
        column = _SORT_COLUMNS[sort_by]
        order = column.asc() if sort_order == "asc" else column.desc()
        ordering = (order,) if sort_by == "id" else (order, User.id.asc())
        result = await self.session.scalars(
            select(User)
            .options(raiseload("*"))
            .where(*_user_filters(role, is_active, search))
            .order_by(*ordering)
            .limit(limit)
            .offset(offset)
        )
        return list(result.all())

    async def count(
        self,
        *,
        role: UserRole | None = None,
        is_active: bool | None = None,
        search: str | None = None,
    ) -> int:
        result = await self.session.execute(
            select(func.count()).select_from(User)
            .where(*_user_filters(role, is_active, search))
        )
        return result.scalar_one()

    async def get_by_id(self, user_id: UUID) -> User | None:
        return await self.session.scalar(
            select(User).options(raiseload("*")).where(User.id == user_id)
        )

    async def get_by_id_for_update(self, user_id: UUID) -> User | None:
        return await self.session.scalar(
            select(User).options(raiseload("*")).where(User.id == user_id)
            .with_for_update().execution_options(populate_existing=True)
        )

    async def update(
        self,
        user: User,
        *,
        full_name: str | None = None,
        is_active: bool | None = None,
    ) -> User:
        if full_name is not None:
            user.full_name = full_name
        if is_active is not None:
            user.is_active = is_active
        await self.session.flush()
        return user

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
