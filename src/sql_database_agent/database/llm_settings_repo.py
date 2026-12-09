from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database.models import UserLLMSettings


async def get_by_user_id(db: AsyncSession, user_id: uuid.UUID) -> UserLLMSettings | None:
    res = await db.execute(select(UserLLMSettings).where(UserLLMSettings.user_id == user_id))
    return res.scalar_one_or_none()


def add(db: AsyncSession, row: UserLLMSettings) -> None:
    db.add(row)


async def delete(db: AsyncSession, row: UserLLMSettings) -> None:
    await db.delete(row)
