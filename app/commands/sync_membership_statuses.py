import argparse
import asyncio
import os

from dotenv import load_dotenv
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.uow import UnitOfWork
from app.services.membership_service import MembershipService


async def sync_membership_statuses(database_url: str, *, batch_size: int = 100) -> int:
    url = make_url(database_url)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+asyncpg")
    if url.username == "fitness_app":
        raise ValueError("Use the database owner credentials for this command")
    engine = create_async_engine(url, hide_parameters=True)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        return await MembershipService(lambda: UnitOfWork(factory)).synchronize_statuses(
            batch_size=batch_size
        )
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Synchronize membership statuses")
    parser.add_argument("--batch-size", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 1000:
        parser.error("--batch-size must be between 1 and 1000")
    load_dotenv()
    database_url = os.environ.get("DATABASE_URL")
    if not database_url or make_url(database_url).username == "fitness_app":
        parser.error("Set DATABASE_URL for the database owner")
    processed = asyncio.run(sync_membership_statuses(database_url, batch_size=args.batch_size))
    print(f"Memberships updated: {processed}")


if __name__ == "__main__":
    main()
