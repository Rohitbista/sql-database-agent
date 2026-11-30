"""
SQLAlchemy 2.0 models (PostgreSQL) for sql-database-agent.

Location: sql_database_agent/database/models.py

Design notes
- UUID primary keys (gen_random_uuid(), built into PostgreSQL 13+).
- Enum-like columns are plain VARCHAR + CHECK constraints (cheap to extend later).
- Emails are unique case-insensitively (unique index on lower(email)).
- Verification / reset tokens: only the SHA-256 hash is stored.
- Secrets (LLM API key, saved-database passwords) are Fernet-encrypted.

Domain overview
    users
     ├─ user_llm_settings        1:1   one provider + one model + one API key
     ├─ database_connections     1:N   the SQL databases the user has saved
     └─ conversations            1:N   a chat thread bound to ONE saved database
          └─ messages            1:N   user question / assistant answer
               └─ query_runs     1:N   every SQL attempt made for an assistant answer
                                       (the last one is what the user sees; earlier
                                       ones are self-correction retries)
"""
from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from sql_database_agent.database.base import Base


# ───────────────────────── enums (used in app code) ─────────────────────────

class UserRole(str, enum.Enum):
    USER = "user"
    ADMIN = "admin"


class LLMProvider(str, enum.Enum):
    GROQ = "groq"
    GEMINI = "gemini"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"


class DbDialect(str, enum.Enum):
    # NOTE: asyncpg only speaks PostgreSQL. MySQL would need aiomysql/asyncmy.
    POSTGRESQL = "postgresql"
    MYSQL = "mysql"


class SSLMode(str, enum.Enum):
    DISABLE = "disable"
    PREFER = "prefer"
    REQUIRE = "require"
    VERIFY_FULL = "verify-full"


class MessageRole(str, enum.Enum):
    USER = "user"
    ASSISTANT = "assistant"


class QueryRunStatus(str, enum.Enum):
    SUCCESS = "success"
    ERROR = "error"      # database returned an error (syntax, missing column, ...)
    BLOCKED = "blocked"  # rejected by our validator (not read-only, multi-statement, ...)
    TIMEOUT = "timeout"  # exceeded the connection's query_timeout_seconds


def _in_list(column: str, enum_cls: type[enum.Enum]) -> str:
    values = ", ".join(f"'{e.value}'" for e in enum_cls)
    return f"{column} IN ({values})"


# ───────────────────────── mixins ─────────────────────────

class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )


# ───────────────────────── users ─────────────────────────

class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in_list("role", UserRole), name="ck_users_role"),
        Index("uq_users_email_lower", func.lower(text("email")), unique=True),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    role: Mapped[str] = mapped_column(
        String(20), default=UserRole.USER.value, server_default=UserRole.USER.value, nullable=False
    )

    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"), nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    llm_settings: Mapped["UserLLMSettings | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan", passive_deletes=True
    )
    database_connections: Mapped[list["DatabaseConnection"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    verification_tokens: Mapped[list["EmailVerificationToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    password_reset_tokens: Mapped[list["PasswordResetToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN.value


# ───────────────────────── one-time tokens ─────────────────────────

class _TokenMixin:
    id: Mapped[uuid.UUID] = _uuid_pk()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class EmailVerificationToken(_TokenMixin, Base):
    __tablename__ = "email_verification_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user: Mapped[User] = relationship(back_populates="verification_tokens")


class PasswordResetToken(_TokenMixin, Base):
    __tablename__ = "password_reset_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user: Mapped[User] = relationship(back_populates="password_reset_tokens")


# ───────────────────────── per-user LLM settings ─────────────────────────

class UserLLMSettings(TimestampMixin, Base):
    """One row per user: a single provider, a single model, and their API key."""
    __tablename__ = "user_llm_settings"
    __table_args__ = (
        CheckConstraint(_in_list("provider", LLMProvider), name="ck_user_llm_settings_provider"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    provider: Mapped[str] = mapped_column(String(30), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)

    # Fernet token. Never returned by the API.
    api_key_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    # So the UI can show "••••abcd" without decrypting.
    api_key_last4: Mapped[str] = mapped_column(String(4), nullable=False)

    user: Mapped[User] = relationship(back_populates="llm_settings")


# ───────────────────────── saved databases ─────────────────────────

class DatabaseConnection(TimestampMixin, Base):
    """A SQL database the user has saved and can chat with."""
    __tablename__ = "database_connections"
    __table_args__ = (
        CheckConstraint(_in_list("dialect", DbDialect), name="ck_database_connections_dialect"),
        CheckConstraint(_in_list("ssl_mode", SSLMode), name="ck_database_connections_ssl_mode"),
        CheckConstraint("port BETWEEN 1 AND 65535", name="ck_database_connections_port"),
        CheckConstraint("row_limit > 0", name="ck_database_connections_row_limit"),
        CheckConstraint("query_timeout_seconds > 0", name="ck_database_connections_timeout"),
        # a user can't have two saved databases with the same name (case-insensitive)
        Index("uq_database_connections_user_name_lower", "user_id", func.lower(text("name")), unique=True),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False)  # display name, e.g. "Prod analytics"
    # Free-text business context the user can add ("orders.status 3 = refunded"). Fed to the LLM.
    description: Mapped[str | None] = mapped_column(Text)

    # --- connection details (password is Fernet-encrypted, never returned by the API) ---
    dialect: Mapped[str] = mapped_column(
        String(20), default=DbDialect.POSTGRESQL.value, server_default=DbDialect.POSTGRESQL.value, nullable=False
    )
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=5432, server_default=text("5432"), nullable=False)
    database_name: Mapped[str] = mapped_column(String(255), nullable=False)
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    password_encrypted: Mapped[str | None] = mapped_column(Text)
    ssl_mode: Mapped[str] = mapped_column(
        String(20), default=SSLMode.PREFER.value, server_default=SSLMode.PREFER.value, nullable=False
    )

    # --- safety / behaviour knobs ---
    # Only these schemas are introspected and exposed to the LLM. Empty list => app default ("public").
    allowed_schemas: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    row_limit: Mapped[int] = mapped_column(Integer, default=1000, server_default=text("1000"), nullable=False)
    query_timeout_seconds: Mapped[int] = mapped_column(Integer, default=30, server_default=text("30"), nullable=False)

    # --- cached introspection (avoids re-reading information_schema on every question) ---
    # {"schemas": {"public": {"tables": {"orders": {"columns": [{"name":..., "type":..., "nullable":...}],
    #   "primary_key": [...], "foreign_keys": [...]}}}}}
    schema_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    schema_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # --- last "Test connection" result, so the UI can show a status badge ---
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_error: Mapped[str | None] = mapped_column(Text)

    user: Mapped[User] = relationship(back_populates="database_connections")
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="database", cascade="all, delete-orphan", passive_deletes=True
    )


# ───────────────────────── conversations ─────────────────────────

class Conversation(TimestampMixin, Base):
    """A chat thread (one sidebar entry), bound to exactly one saved database."""
    __tablename__ = "conversations"
    __table_args__ = (
        # sidebar: "my conversations, most recently active first"
        Index("ix_conversations_user_updated", "user_id", text("updated_at DESC")),
        Index("ix_conversations_database_id", "database_id"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    # Deleting a saved database deletes its conversations: the history references tables
    # that may no longer be reachable, and it avoids leaving result previews orphaned.
    database_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("database_connections.id", ondelete="CASCADE"), nullable=False
    )
    # Generated from the first question (fallback: truncated question); user can rename.
    title: Mapped[str | None] = mapped_column(String(200))

    user: Mapped[User] = relationship(back_populates="conversations")
    database: Mapped[DatabaseConnection] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", passive_deletes=True,
        order_by="Message.created_at",
    )


class Message(Base):
    """One turn in a conversation.

    role=user      -> content is the natural-language question.
    role=assistant -> content is the natural-language answer; the SQL and the data live in
                      `query_runs`. Rebuild follow-up context from the last N turns as
                      (question, final SQL, short result summary).
    """
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint(_in_list("role", MessageRole), name="ck_messages_role"),
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Assistant only: set when the pipeline failed outright (llm_auth, llm_rate_limit,
    # db_connection, internal, ...) so the UI can show the right action.
    error_code: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    query_runs: Mapped[list["QueryRun"]] = relationship(
        back_populates="message", cascade="all, delete-orphan", passive_deletes=True,
        order_by="QueryRun.attempt",
    )


class QueryRun(Base):
    """One SQL execution attempt for an assistant message.

    If the first attempt errors, the agent can feed the error back to the LLM and retry;
    each try is a separate row (attempt = 1, 2, 3...). The highest attempt is the final one.
    """
    __tablename__ = "query_runs"
    __table_args__ = (
        CheckConstraint(_in_list("status", QueryRunStatus), name="ck_query_runs_status"),
        CheckConstraint("attempt >= 1", name="ck_query_runs_attempt"),
        UniqueConstraint("message_id", "attempt", name="uq_query_runs_message_attempt"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    attempt: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)

    sql: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error: Mapped[str | None] = mapped_column(Text)  # DB / validator message when status != success

    # [{"name": str, "type": str}, ...]
    columns: Mapped[list[dict] | None] = mapped_column(JSONB)
    # First N rows only (as lists of JSON-safe values, same order as `columns`).
    # The full result is never stored; re-run `sql` if the user wants everything.
    rows_preview: Mapped[list[list] | None] = mapped_column(JSONB)
    row_count: Mapped[int | None] = mapped_column(Integer)  # rows returned (capped by row_limit)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    message: Mapped[Message] = relationship(back_populates="query_runs")