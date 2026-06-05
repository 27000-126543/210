import asyncio
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    create_async_engine,
    async_sessionmaker,
    AsyncEngine,
)
from sqlalchemy.orm import declarative_base
from loguru import logger

from .config import get_config

Base = declarative_base()

_engine: Optional[AsyncEngine] = None
_async_session: Optional[async_sessionmaker[AsyncSession]] = None


def init_database() -> None:
    global _engine, _async_session
    config = get_config()
    
    engine_kwargs = {
        "echo": config.database.echo,
    }
    
    if not config.database.url.startswith("sqlite"):
        engine_kwargs.update({
            "pool_size": config.database.pool_size,
            "max_overflow": config.database.max_overflow,
            "pool_pre_ping": True,
            "pool_recycle": 3600,
        })
    
    _engine = create_async_engine(
        config.database.url,
        **engine_kwargs,
    )
    
    _async_session = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    
    logger.info("Database engine initialized")


async def create_tables() -> None:
    if _engine is None:
        init_database()
    
    assert _engine is not None
    
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    logger.info("Database tables created")


async def drop_tables() -> None:
    if _engine is None:
        init_database()
    
    assert _engine is not None
    
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    
    logger.info("Database tables dropped")


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    if _async_session is None:
        init_database()
    
    assert _async_session is not None
    
    async with _async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def get_engine() -> AsyncEngine:
    if _engine is None:
        init_database()
    assert _engine is not None
    return _engine
