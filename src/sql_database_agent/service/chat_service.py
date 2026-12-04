"""Conversations + the ask pipeline.

    route → chat_service.ask → conversations_repo / messages_repo   (history, persistence)
                             → connections_service / llm_settings_service   (user's DB + LLM config)
                             → agent.run_agent → (LLM, tools → target_db → user's database)

Failure policy
- Problems BEFORE anything is saved (unknown conversation, LLM not configured) raise to the route.
- Once the user's question is saved, pipeline failures (bad API key, DB unreachable, ...) are stored as an
  assistant message with `error_code` set, so the history stays consistent and the UI can show the right action.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.agent import AgentDeps, AgentInput, LLMCallError, LLMClient, Turn, run_agent
from sql_database_agent.agent.state import QueryAttempt
from sql_database_agent.database import conversations_repo as conv_repo
from sql_database_agent.database import messages_repo as msg_repo
from sql_database_agent.database.models import Conversation, Message, MessageRole, QueryRun
from sql_database_agent.service import connections_service, llm_settings_service
from sql_database_agent.service.target_db import TargetDBError

log = logging.getLogger(__name__)

HISTORY_TURNS = 6             # previous question/answer pairs given to the LLM
HISTORY_ANSWER_CHARS = 400
MAX_ATTEMPTS = 3              # SQL generation tries per question
TITLE_MAX_CHARS = 60


class ConversationNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class AskOutcome:
    user_message: Message
    assistant_message: Message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _title_from(question: str) -> str:
    t = " ".join(question.split())
    return t if len(t) <= TITLE_MAX_CHARS else t[:TITLE_MAX_CHARS - 1].rstrip() + "…"


# ───────────────────────── conversations ─────────────────────────

async def list_conversations(db: AsyncSession, user_id: uuid.UUID,
                             database_id: uuid.UUID | None = None) -> list[Conversation]:
    return await conv_repo.list_for_user(db, user_id, database_id)


async def get_conversation(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation:
    row = await conv_repo.get_for_user(db, user_id, conversation_id)
    if row is None:
        raise ConversationNotFoundError()
    return row


async def create_conversation(db: AsyncSession, user_id: uuid.UUID, database_id: uuid.UUID,
                              title: str | None) -> Conversation:
    # Ownership check: raises ConnectionNotFoundError if the database isn't this user's.
    await connections_service.get_connection(db, user_id, database_id)
    row = Conversation(user_id=user_id, database_id=database_id, title=title)
    conv_repo.add(db, row)
    await db.commit()
    await db.refresh(row)
    return row


async def rename_conversation(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID,
                              title: str) -> Conversation:
    row = await get_conversation(db, user_id, conversation_id)
    row.title = title
    await db.commit()
    await db.refresh(row)
    return row


async def delete_conversation(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
    row = await get_conversation(db, user_id, conversation_id)
    await conv_repo.delete(db, row)
    await db.commit()


async def list_messages(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID) -> list[Message]:
    await get_conversation(db, user_id, conversation_id)  # ownership check
    return await msg_repo.list_for_conversation(db, conversation_id)


# ───────────────────────── asking ─────────────────────────

def _build_history(messages: list[Message]) -> list[Turn]:
    """(question, final successful SQL, short answer) for the last few completed turns."""
    turns: list[Turn] = []
    pending: str | None = None
    for m in messages:
        if m.role == MessageRole.USER.value:
            pending = m.content
        elif m.role == MessageRole.ASSISTANT.value and pending is not None:
            if m.error_code is None:
                ok = [r for r in m.query_runs if r.status == "success"]
                turns.append({"question": pending, "sql": ok[-1].sql if ok else None,
                              "answer": m.content[:HISTORY_ANSWER_CHARS]})
            pending = None
    return turns[-HISTORY_TURNS:]


async def _run_pipeline(db: AsyncSession, user_id: uuid.UUID, conn, cfg, question: str,
                        history: list[Turn]) -> tuple[str, str | None, list[QueryAttempt]]:
    """Returns (answer_text, error_code, attempts). Never raises for expected failures."""
    try:
        if conn.schema_snapshot is None:  # first question on this database: load the schema now
            conn = await connections_service.refresh_schema(db, user_id, conn.id)
        params = connections_service.build_params(conn)   # ValueError if the stored password can't be decrypted
        deps = AgentDeps(
            llm=LLMClient.create(provider=cfg.provider, model=cfg.model, api_key=cfg.api_key),
            db=params,
        )
        result = await run_agent(AgentInput(
            question=question, history=history, dialect=conn.dialect, schema_snapshot=conn.schema_snapshot,
            db_description=conn.description, row_limit=conn.row_limit, max_attempts=MAX_ATTEMPTS,
        ), deps)
        return result.answer, None, result.attempts
    except LLMCallError as exc:
        return str(exc), exc.code, []
    except (TargetDBError, ValueError) as exc:
        return f"I couldn't use your database: {exc}", "db_connection", []
    except Exception:
        log.exception("agent pipeline failed")
        return "Something went wrong while answering. Please try again.", "internal", []


async def ask(db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID, content: str) -> AskOutcome:
    # 1) everything that can fail "cleanly" before we save anything
    conv = await get_conversation(db, user_id, conversation_id)
    cfg = await llm_settings_service.load_llm_config(db, user_id)   # raises LLMNotConfiguredError
    conn = await connections_service.get_connection(db, user_id, conv.database_id)
    history = _build_history(await msg_repo.recent_for_conversation(db, conv.id, HISTORY_TURNS * 2 + 2))

    # 2) save the question first, so it survives any later failure
    now = _now()
    # query_runs=[] marks the collection as loaded; otherwise reading it later would lazy-load (not allowed in async)
    user_msg = Message(conversation_id=conv.id, role=MessageRole.USER.value, content=content,
                       created_at=now, query_runs=[])
    msg_repo.add(db, user_msg)
    if not conv.title:
        conv.title = _title_from(content)
    conv.updated_at = now
    await db.commit()   # releases the DB connection while the (slow) LLM / user-DB work runs

    # 3) run the agent
    answer, error_code, attempts = await _run_pipeline(db, user_id, conn, cfg, content, history)

    # 4) save the answer + every SQL attempt
    assistant_msg = Message(
        conversation_id=conv.id, role=MessageRole.ASSISTANT.value, content=answer, error_code=error_code,
        created_at=_now(),
        query_runs=[QueryRun(
            attempt=a["attempt"], sql=a["sql"], status=a["status"], error=a["error"], columns=a["columns"],
            rows_preview=a["rows_preview"], row_count=a["row_count"], truncated=a["truncated"],
            duration_ms=a["duration_ms"],
        ) for a in attempts],
    )
    msg_repo.add(db, assistant_msg)
    conv.updated_at = assistant_msg.created_at
    await db.commit()
    return AskOutcome(user_message=user_msg, assistant_message=assistant_msg)
