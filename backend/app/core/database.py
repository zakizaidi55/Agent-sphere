from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

settings = get_settings()

# Runtime engine: connects as the restricted `agentsphere_app` role so that
# row-level-security policies are always enforced for application traffic.
engine = create_async_engine(
    settings.app_database_url,
    pool_pre_ping=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout,
    pool_recycle=settings.db_pool_recycle,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine, expire_on_commit=False, autoflush=False
)

# Admin/owner engine: used only by Alembic migrations and the seed script,
# which need schema-owner privileges (CREATE ROLE, CREATE POLICY, DDL).
# Never used to serve application requests.
admin_engine = create_async_engine(settings.database_url, pool_pre_ping=True)

AdminSessionLocal = async_sessionmaker(
    bind=admin_engine, expire_on_commit=False, autoflush=False
)


class Base(DeclarativeBase):
    """Base class for all ORM models."""


async def get_db() -> AsyncIterator[AsyncSession]:
    """Request-scoped session. A single implicit transaction spans the
    whole request (SQLAlchemy's async session auto-begins on first use);
    it is committed/rolled back when the request's `with` block below
    exits, which also expires any `SET LOCAL` / `set_config(..., true)`
    session variables used for RLS tenant context — so pooled connections
    never retain tenant context across requests."""
    async with AsyncSessionLocal() as session:
        yield session
