import argparse
import asyncio
import os
import sys
from getpass import getpass
from uuid import UUID

from dotenv import load_dotenv
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.security import hash_password
from app.db.uow import UnitOfWork
from app.exceptions.user import UserAlreadyExistsError
from app.schemas.user import UserCreateSchema


class AdminAlreadyExistsError(Exception):
    pass


async def create_first_admin(database_url: str, data: UserCreateSchema) -> UUID:
    url = make_url(database_url)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+asyncpg")
    if url.username == "fitness_app":
        raise ValueError("Use the database owner credentials for this command")
    password_hash = await asyncio.to_thread(hash_password, data.password)
    engine = create_async_engine(url, hide_parameters=True)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        async with UnitOfWork(factory) as uow:
            assert uow.session is not None and uow.users is not None
            await uow.session.execute(text("LOCK TABLE public.users IN SHARE ROW EXCLUSIVE MODE"))
            if await uow.users.count(role="admin"):
                raise AdminAlreadyExistsError()
            if await uow.users.get_by_email(data.email) is not None:
                raise UserAlreadyExistsError(data.email)
            admin = await uow.users.create(
                full_name=data.full_name,
                email=data.email,
                password_hash=password_hash,
                role="admin",
            )
            await uow.commit()
            return admin.id
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the first administrator")
    parser.add_argument("--full-name", required=True)
    parser.add_argument("--email", required=True)
    args = parser.parse_args()
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url or make_url(database_url).username == "fitness_app":
        parser.error("Set DATABASE_URL for the database owner")
    if not sys.stdin.isatty():
        parser.error("Run this command in an interactive terminal")
    password = getpass("Password: ")
    if password != getpass("Confirm password: "):
        parser.error("Passwords do not match")
    try:
        data = UserCreateSchema(full_name=args.full_name, email=args.email, password=password)
    except ValidationError as error:
        fields = ", ".join(str(issue["loc"][0]) for issue in error.errors(include_input=False))
        parser.error(f"Invalid fields: {fields}")
    try:
        admin_id = asyncio.run(create_first_admin(database_url, data))
    except AdminAlreadyExistsError:
        parser.exit(1, "An administrator already exists.\n")
    except UserAlreadyExistsError:
        parser.exit(1, "Email is already registered.\n")
    print(f"Administrator created: {admin_id}")


if __name__ == "__main__":
    main()
