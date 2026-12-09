"""Conversation queries. Every lookup is scoped by user_id, so one user can never reach another's rows."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database.models import Conversation


async def list_for_user(db: AsyncSession, user_id: uuid.UUID,
                        database_id: uuid.UUID | None = None) -> list[Conversation]:
    stmt = select(Conversation).where(Conversation.user_id == user_id)
    if database_id is not None:
        stmt = stmt.where(Conversation.database_id == database_id)
    res = await db.execute(stmt.order_by(Conversation.updated_at.desc()))  # matches ix_conversations_user_updated
    return list(res.scalars())


async def get_for_user(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation | None:
    res = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user_id)
    )
    return res.scalar_one_or_none()


def add(db: AsyncSession, row: Conversation) -> None:
    db.add(row)


async def delete(db: AsyncSession, row: Conversation) -> None:
    await db.delete(row)  # messages + query_runs cascade
