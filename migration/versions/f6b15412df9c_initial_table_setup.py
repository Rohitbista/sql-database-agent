"""Initial table setup

Revision ID: f6b15412df9c
Revises: 
Create Date: 2026-12-02 14:20:51.088793

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f6b15412df9c'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# ── helpers ──────────────────────────────────────────────────────────────

def _uuid_pk() -> sa.Column:
    return sa.Column(
        "id", postgresql.UUID(as_uuid=True), primary_key=True,
        server_default=sa.text("gen_random_uuid()"), nullable=False,
    )


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _updated_at() -> sa.Column:
    return sa.Column(
        "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _fk_user() -> sa.Column:
    return sa.Column(
        "user_id", postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False,
    )


def _token_columns() -> list[sa.Column]:
    return [
        _uuid_pk(),
        _fk_user(),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        _created_at(),
    ]


# ── upgrade ──────────────────────────────────────────────────────────────

def upgrade() -> None:
    # users
    op.create_table(
        "users",
        _uuid_pk(),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(20), server_default="user", nullable=False),
        sa.Column("is_verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
    )
    op.create_index("uq_users_email_lower", "users", [sa.text("lower(email)")], unique=True)

    # one-time tokens
    op.create_table("email_verification_tokens", *_token_columns())
    op.create_index(
        "ix_email_verification_tokens_user_id", "email_verification_tokens", ["user_id"]
    )
    op.create_table("password_reset_tokens", *_token_columns())
    op.create_index("ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"])

    # per-user LLM settings (single provider + single model)
    op.create_table(
        "user_llm_settings",
        _uuid_pk(),
        sa.Column(
            "user_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True,
        ),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False),
        sa.Column("api_key_last4", sa.String(4), nullable=False),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint(
            "provider IN ('groq', 'gemini', 'anthropic', 'openai')",
            name="ck_user_llm_settings_provider",
        ),
    )

    # saved databases
    op.create_table(
        "database_connections",
        _uuid_pk(),
        _fk_user(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("dialect", sa.String(20), server_default="postgresql", nullable=False),
        sa.Column("host", sa.String(255), nullable=False),
        sa.Column("port", sa.Integer(), server_default=sa.text("5432"), nullable=False),
        sa.Column("database_name", sa.String(255), nullable=False),
        sa.Column("username", sa.String(255), nullable=False),
        sa.Column("password_encrypted", sa.Text()),
        sa.Column("ssl_mode", sa.String(20), server_default="prefer", nullable=False),
        sa.Column(
            "allowed_schemas", postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"), nullable=False,
        ),
        sa.Column("row_limit", sa.Integer(), server_default=sa.text("1000"), nullable=False),
        sa.Column(
            "query_timeout_seconds", sa.Integer(), server_default=sa.text("30"), nullable=False
        ),
        sa.Column("schema_snapshot", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("schema_refreshed_at", sa.DateTime(timezone=True)),
        sa.Column("last_tested_at", sa.DateTime(timezone=True)),
        sa.Column("last_test_ok", sa.Boolean()),
        sa.Column("last_test_error", sa.Text()),
        _created_at(),
        _updated_at(),
        sa.CheckConstraint("dialect IN ('postgresql', 'mysql')", name="ck_database_connections_dialect"),
        sa.CheckConstraint(
            "ssl_mode IN ('disable', 'prefer', 'require', 'verify-full')",
            name="ck_database_connections_ssl_mode",
        ),
        sa.CheckConstraint("port BETWEEN 1 AND 65535", name="ck_database_connections_port"),
        sa.CheckConstraint("row_limit > 0", name="ck_database_connections_row_limit"),
        sa.CheckConstraint("query_timeout_seconds > 0", name="ck_database_connections_timeout"),
    )
    op.create_index("ix_database_connections_user_id", "database_connections", ["user_id"])
    op.create_index(
        "uq_database_connections_user_name_lower",
        "database_connections",
        ["user_id", sa.text("lower(name)")],
        unique=True,
    )

    # conversations
    op.create_table(
        "conversations",
        _uuid_pk(),
        _fk_user(),
        sa.Column(
            "database_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("database_connections.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("title", sa.String(200)),
        _created_at(),
        _updated_at(),
    )
    op.create_index(
        "ix_conversations_user_updated", "conversations", ["user_id", sa.text("updated_at DESC")]
    )
    op.create_index("ix_conversations_database_id", "conversations", ["database_id"])

    # messages
    op.create_table(
        "messages",
        _uuid_pk(),
        sa.Column(
            "conversation_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("error_code", sa.String(40)),
        _created_at(),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_messages_role"),
    )
    op.create_index(
        "ix_messages_conversation_created", "messages", ["conversation_id", "created_at"]
    )

    # query runs
    op.create_table(
        "query_runs",
        _uuid_pk(),
        sa.Column(
            "message_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messages.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error", sa.Text()),
        sa.Column("columns", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("rows_preview", postgresql.JSONB(astext_type=sa.Text())),
        sa.Column("row_count", sa.Integer()),
        sa.Column("truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("duration_ms", sa.Integer()),
        _created_at(),
        sa.CheckConstraint(
            "status IN ('success', 'error', 'blocked', 'timeout')", name="ck_query_runs_status"
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_query_runs_attempt"),
        sa.UniqueConstraint("message_id", "attempt", name="uq_query_runs_message_attempt"),
    )


# ── downgrade (exact reverse order of upgrade) ───────────────────────────

def downgrade() -> None:
    op.drop_table("query_runs")

    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_table("messages")

    op.drop_index("ix_conversations_database_id", table_name="conversations")
    op.drop_index("ix_conversations_user_updated", table_name="conversations")
    op.drop_table("conversations")

    op.drop_index("uq_database_connections_user_name_lower", table_name="database_connections")
    op.drop_index("ix_database_connections_user_id", table_name="database_connections")
    op.drop_table("database_connections")

    op.drop_table("user_llm_settings")

    op.drop_index("ix_password_reset_tokens_user_id", table_name="password_reset_tokens")
    op.drop_table("password_reset_tokens")
    op.drop_index("ix_email_verification_tokens_user_id", table_name="email_verification_tokens")
    op.drop_table("email_verification_tokens")

    op.drop_index("uq_users_email_lower", table_name="users")
    op.drop_table("users")
