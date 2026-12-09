"""Message / query-run queries. Callers must have verified conversation ownership first
(see chat_service), these functions are scoped by conversation_id only."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from sql_database_agent.database.models import Message


async def list_for_conversation(db: AsyncSession, conversation_id: uuid.UUID) -> list[Message]:
    """All messages oldest-first, each with its query_runs loaded (async code can't lazy-load them later)."""
    res = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .options(selectinload(Message.query_runs))
        .order_by(Message.created_at, Message.id)
    )
    return list(res.scalars())


async def recent_for_conversation(db: AsyncSession, conversation_id: uuid.UUID, limit: int) -> list[Message]:
    """The last `limit` messages, returned oldest-first (used to build follow-up context)."""
    res = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .options(selectinload(Message.query_runs))
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit)
    )
    return list(reversed(list(res.scalars())))


def add(db: AsyncSession, row: Message) -> None:
    db.add(row)  # QueryRun rows are saved through Message.query_runs (cascade)
