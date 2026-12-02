"""Auth queries. No commits here: the service layer owns the transaction."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database.models import EmailVerificationToken, PasswordResetToken, User

TokenModel = type[EmailVerificationToken] | type[PasswordResetToken]


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    res = await db.execute(select(User).where(func.lower(User.email) == email.lower()))
    return res.scalar_one_or_none()


async def get_user_by_id(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def create_user(db: AsyncSession, email: str, password_hash: str) -> User:
    user = User(email=email, password_hash=password_hash)
    db.add(user)
    await db.flush()  # may raise IntegrityError on a duplicate email (unique lower(email) index)
    return user


# ───────────── one-time tokens ─────────────

async def create_token(db: AsyncSession, model: TokenModel, user_id: uuid.UUID,
                       token_hash: str, expires_at: datetime):
    tok = model(user_id=user_id, token_hash=token_hash, expires_at=expires_at)
    db.add(tok)
    await db.flush()
    return tok


async def get_token(db: AsyncSession, model: TokenModel, token_hash: str):
    res = await db.execute(select(model).where(model.token_hash == token_hash))
    return res.scalar_one_or_none()


async def invalidate_unused_tokens(db: AsyncSession, model: TokenModel, user_id: uuid.UUID) -> None:
    await db.execute(
        update(model)
        .where(model.user_id == user_id, model.used_at.is_(None))
        .values(used_at=datetime.now(timezone.utc))
    )


async def consume_token(db: AsyncSession, model: TokenModel, token_hash: str) -> uuid.UUID | None:
    """Atomically mark a valid, unused, unexpired token as used. Returns its user_id, or None.

    A single UPDATE ... WHERE used_at IS NULL, so two concurrent requests can't both use one token."""
    now = datetime.now(timezone.utc)
    res = await db.execute(
        update(model)
        .where(model.token_hash == token_hash, model.used_at.is_(None), model.expires_at > now)
        .values(used_at=now)
        .returning(model.user_id)
    )
    return res.scalar_one_or_none()


async def latest_token_created_at(db: AsyncSession, model: TokenModel, user_id: uuid.UUID) -> datetime | None:
    res = await db.execute(select(func.max(model.created_at)).where(model.user_id == user_id))
    return res.scalar_one_or_none()
