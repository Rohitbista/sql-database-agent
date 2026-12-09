"""Chat threads and the ask endpoint. Each conversation is bound to one saved database."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from sql_database_agent.app.deps import CurrentUser, DbSession, get_current_user
from sql_database_agent.database.models import Conversation, Message
from sql_database_agent.service import chat_service as svc
from sql_database_agent.service.connections_service import ConnectionNotFoundError
from sql_database_agent.service.llm_settings_service import LLMNotConfiguredError

router = APIRouter(prefix="/conversations", tags=["conversations"], dependencies=[Depends(get_current_user)])


# ───────────────────────── schemas ─────────────────────────

def _clean_title(v: str | None) -> str | None:
    if v is None:
        return None
    v = " ".join(v.split())
    return v or None


class ConversationCreate(BaseModel):
    database_id: uuid.UUID
    title: str | None = Field(default=None, max_length=200)

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str | None) -> str | None:
        return _clean_title(v)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str) -> str:
        v = _clean_title(v)
        if not v:
            raise ValueError("title can't be blank")
        return v


class AskRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000, description="The question, in natural language.")

    @field_validator("content")
    @classmethod
    def _v_content(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("content can't be blank")
        return v


class ConversationResponse(BaseModel):
    id: str
    database_id: str
    title: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, r: Conversation) -> "ConversationResponse":
        return cls(id=str(r.id), database_id=str(r.database_id), title=r.title,
                   created_at=r.created_at, updated_at=r.updated_at)


class QueryRunResponse(BaseModel):
    attempt: int
    sql: str
    status: str                       # success | error | blocked | timeout
    error: str | None
    columns: list[dict] | None
    rows_preview: list[list] | None
    row_count: int | None
    truncated: bool
    duration_ms: int | None


class MessageResponse(BaseModel):
    id: str
    role: str
    content: str
    error_code: str | None            # llm_auth | llm_rate_limit | db_connection | internal | ...
    created_at: datetime
    query_runs: list[QueryRunResponse]  # the highest `attempt` is the final one

    @classmethod
    def from_row(cls, m: Message) -> "MessageResponse":
        return cls(
            id=str(m.id), role=m.role, content=m.content, error_code=m.error_code, created_at=m.created_at,
            query_runs=[QueryRunResponse(
                attempt=q.attempt, sql=q.sql, status=q.status, error=q.error, columns=q.columns,
                rows_preview=q.rows_preview, row_count=q.row_count, truncated=q.truncated,
                duration_ms=q.duration_ms) for q in m.query_runs],
        )


class AskResponse(BaseModel):
    user_message: MessageResponse
    assistant_message: MessageResponse


# ───────────────────────── routes ─────────────────────────

def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(user: CurrentUser, db: DbSession, database_id: uuid.UUID | None = None):
    """Most recently active first. Pass ?database_id= to list one database's threads."""
    return [ConversationResponse.from_row(r) for r in await svc.list_conversations(db, user.id, database_id)]


@router.post("", response_model=ConversationResponse, status_code=status.HTTP_201_CREATED)
async def create_conversation(body: ConversationCreate, user: CurrentUser, db: DbSession):
    try:
        row = await svc.create_conversation(db, user.id, body.database_id, body.title)
    except ConnectionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Database not found.")
    return ConversationResponse.from_row(row)


@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        return ConversationResponse.from_row(await svc.get_conversation(db, user.id, conversation_id))
    except svc.ConversationNotFoundError:
        raise _not_found()


@router.patch("/{conversation_id}", response_model=ConversationResponse)
async def rename_conversation(conversation_id: uuid.UUID, body: ConversationUpdate, user: CurrentUser, db: DbSession):
    try:
        return ConversationResponse.from_row(await svc.rename_conversation(db, user.id, conversation_id, body.title))
    except svc.ConversationNotFoundError:
        raise _not_found()


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        await svc.delete_conversation(db, user.id, conversation_id)
    except svc.ConversationNotFoundError:
        raise _not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{conversation_id}/messages", response_model=list[MessageResponse])
async def list_messages(conversation_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        return [MessageResponse.from_row(m) for m in await svc.list_messages(db, user.id, conversation_id)]
    except svc.ConversationNotFoundError:
        raise _not_found()


@router.post("/{conversation_id}/messages", response_model=AskResponse)
async def ask(conversation_id: uuid.UUID, body: AskRequest, user: CurrentUser, db: DbSession):
    """Ask a question. Always 200 once the question is saved: pipeline failures (bad API key, database
    unreachable, ...) come back as an assistant message with `error_code` set, not as an HTTP error."""
    try:
        out = await svc.ask(db, user.id, conversation_id, body.content)
    except svc.ConversationNotFoundError:
        raise _not_found()
    except ConnectionNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Database not found.")
    except LLMNotConfiguredError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return AskResponse(user_message=MessageResponse.from_row(out.user_message),
                       assistant_message=MessageResponse.from_row(out.assistant_message))
