import os
import secrets

from sqlalchemy.engine import make_url


os.environ["JWT_SECRET_KEY"] = secrets.token_urlsafe(48)


test_database_url = os.environ.get("TEST_DATABASE_URL")
if test_database_url:
    url = make_url(test_database_url)
    if not url.database or not url.database.endswith("_test"):
        raise RuntimeError("TEST_DATABASE_URL must point to a dedicated *_test database")
    if url.username != "fitness_app":
        raise RuntimeError("TEST_DATABASE_URL must use fitness_app")
    os.environ["DB_HOST"] = url.host or "localhost"
    os.environ["DB_PORT"] = str(url.port or 5432)
    os.environ["DB_NAME"] = url.database
    os.environ["DB_USER"] = url.username
    os.environ["DB_PASSWORD"] = url.password or ""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from app.db import session as database_session

    database_session.engine = create_async_engine(
        database_session.settings.database_url,
        poolclass=NullPool,
    )
    database_session.session_factory = async_sessionmaker(
        database_session.engine,
        expire_on_commit=False,
        autoflush=False,
    )
else:
    os.environ.setdefault("DB_PASSWORD", "unused_for_unit_tests")
