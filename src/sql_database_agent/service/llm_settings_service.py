"""Per-user LLM provider / model / API key. The key is encrypted at rest and never returned."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database import llm_settings_repo as repo
from sql_database_agent.database.models import UserLLMSettings
from sql_database_agent.service import llm_client, security

# Suggestions only: the API accepts any model id. Update these as providers release models.
SUGGESTED_MODELS: dict[str, list[str]] = {
    "anthropic": ["claude-sonnet-4-6", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"],
    "openai": ["gpt-4o-mini", "gpt-4.1", "gpt-4o"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    "groq": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"],
}


class LLMNotConfiguredError(Exception):
    pass


@dataclass(frozen=True)
class LLMConfig:
    """Decrypted settings, for the agent pipeline. Never serialize this into a response."""
    provider: str
    model: str
    api_key: str


async def get_settings(db: AsyncSession, user_id: uuid.UUID) -> UserLLMSettings | None:
    return await repo.get_by_user_id(db, user_id)


async def upsert_settings(db: AsyncSession, user_id: uuid.UUID, *, provider: str, model: str,
                          api_key: str | None) -> UserLLMSettings:
    row = await repo.get_by_user_id(db, user_id)

    if row is None or row.provider != provider:
        if not api_key:
            raise ValueError("An API key is required the first time, and whenever you change provider.")

    if row is None:
        row = UserLLMSettings(
            user_id=user_id, provider=provider, model=model,
            api_key_encrypted=security.encrypt_secret(api_key),
            api_key_last4=api_key[-4:],
        )
        repo.add(db, row)
    else:
        row.provider = provider
        row.model = model
        if api_key:
            row.api_key_encrypted = security.encrypt_secret(api_key)
            row.api_key_last4 = api_key[-4:]

    try:
        await db.commit()
    except IntegrityError:  # two first-time saves raced on the unique user_id
        await db.rollback()
        raise ValueError("Settings were saved concurrently. Please try again.")
    await db.refresh(row)
    return row


async def delete_settings(db: AsyncSession, user_id: uuid.UUID) -> bool:
    row = await repo.get_by_user_id(db, user_id)
    if row is None:
        return False
    await repo.delete(db, row)
    await db.commit()
    return True


async def load_llm_config(db: AsyncSession, user_id: uuid.UUID) -> LLMConfig:
    row = await repo.get_by_user_id(db, user_id)
    if row is None:
        raise LLMNotConfiguredError("LLM settings have not been configured yet.")
    try:
        api_key = security.decrypt_secret(row.api_key_encrypted)
    except ValueError as exc:
        raise LLMNotConfiguredError(f"{exc} Please re-enter your API key.") from exc
    return LLMConfig(provider=row.provider, model=row.model, api_key=api_key)


async def test_settings(db: AsyncSession, client: httpx.AsyncClient, user_id: uuid.UUID) -> str | None:
    """Returns None when the key + model work, otherwise a user-safe error string."""
    cfg = await load_llm_config(db, user_id)  # may raise LLMNotConfiguredError
    try:
        await llm_client.ping(client, provider=cfg.provider, model=cfg.model, api_key=cfg.api_key)
    except llm_client.LLMError as exc:
        return str(exc)
    return None
