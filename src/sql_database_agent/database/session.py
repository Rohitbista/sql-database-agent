from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from sql_database_agent.config.settings import settings

engine = create_async_engine(settings.database_url, pool_pre_ping=True)

# expire_on_commit=False avoids lazy-load errors after commit in async code
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with AsyncSessionLocal() as session:
        yield session