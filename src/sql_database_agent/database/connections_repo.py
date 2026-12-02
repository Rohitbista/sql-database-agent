"""Saved-database queries. Every lookup is scoped by user_id, so one user can never reach another's rows."""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database.models import DatabaseConnection


async def list_for_user(db: AsyncSession, user_id: uuid.UUID) -> list[DatabaseConnection]:
    res = await db.execute(
        select(DatabaseConnection)
        .where(DatabaseConnection.user_id == user_id)
        .order_by(DatabaseConnection.created_at)
    )
    return list(res.scalars())


async def get_for_user(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID) -> DatabaseConnection | None:
    res = await db.execute(
        select(DatabaseConnection).where(
            DatabaseConnection.id == connection_id, DatabaseConnection.user_id == user_id)
    )
    return res.scalar_one_or_none()


def add(db: AsyncSession, row: DatabaseConnection) -> None:
    db.add(row)


async def delete(db: AsyncSession, row: DatabaseConnection) -> None:
    await db.delete(row)
