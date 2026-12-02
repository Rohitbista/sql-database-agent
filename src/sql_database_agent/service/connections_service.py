"""Saved databases: CRUD, test connection, schema refresh. Passwords are Fernet-encrypted at rest."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sql_database_agent.database import connections_repo as repo
from sql_database_agent.database.models import DatabaseConnection
from sql_database_agent.service import security, target_db

# Changing any of these invalidates the last test result and the cached schema.
_CONNECTION_FIELDS = {"dialect", "host", "port", "database_name", "username", "password", "ssl_mode"}


class ConnectionNotFoundError(Exception):
    pass


class DuplicateConnectionNameError(Exception):
    pass


@dataclass(frozen=True)
class TestOutcome:
    ok: bool
    error: str | None = None
    server_version: str | None = None
    latency_ms: int | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def list_connections(db: AsyncSession, user_id: uuid.UUID) -> list[DatabaseConnection]:
    return await repo.list_for_user(db, user_id)


async def get_connection(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID) -> DatabaseConnection:
    row = await repo.get_for_user(db, user_id, connection_id)
    if row is None:
        raise ConnectionNotFoundError()
    return row


def build_params(row: DatabaseConnection) -> target_db.ConnectionParams:
    """Decrypts the password. Used here and by the agent pipeline later. Raises ValueError if undecryptable."""
    password = security.decrypt_secret(row.password_encrypted) if row.password_encrypted else None
    return target_db.ConnectionParams(
        dialect=row.dialect, host=row.host, port=row.port, database_name=row.database_name,
        username=row.username, password=password, ssl_mode=row.ssl_mode,
        query_timeout_seconds=row.query_timeout_seconds,
    )


async def create_connection(db: AsyncSession, user_id: uuid.UUID, *, password: str | None, **fields) -> DatabaseConnection:
    await target_db.assert_host_allowed(fields["host"])  # raises TargetDBError
    row = DatabaseConnection(
        user_id=user_id,
        password_encrypted=security.encrypt_secret(password) if password else None,
        **fields,
    )
    repo.add(db, row)
    try:
        await db.commit()
    except IntegrityError:  # uq_database_connections_user_name_lower
        await db.rollback()
        raise DuplicateConnectionNameError(fields["name"])
    await db.refresh(row)
    return row


async def update_connection(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID,
                            changes: dict) -> DatabaseConnection:
    """`changes` holds only the fields the client sent. password: omitted = keep, null/"" = clear."""
    row = await get_connection(db, user_id, connection_id)
    if "host" in changes:
        await target_db.assert_host_allowed(changes["host"])

    invalidate = False
    for key, value in changes.items():
        if key == "password":
            row.password_encrypted = security.encrypt_secret(value) if value else None
        else:
            setattr(row, key, value)
        if key in _CONNECTION_FIELDS or key == "allowed_schemas":
            invalidate = True

    if invalidate:
        row.schema_snapshot = None
        row.schema_refreshed_at = None
        row.last_tested_at = None
        row.last_test_ok = None
        row.last_test_error = None

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise DuplicateConnectionNameError(changes.get("name", ""))
    await db.refresh(row)
    return row


async def delete_connection(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID) -> None:
    row = await get_connection(db, user_id, connection_id)
    await repo.delete(db, row)  # conversations cascade (see models.py)
    await db.commit()


async def test_connection(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID) -> TestOutcome:
    row = await get_connection(db, user_id, connection_id)
    try:
        result = await target_db.test_connection(build_params(row))
        outcome = TestOutcome(True, None, result.server_version, result.latency_ms)
    except (target_db.TargetDBError, ValueError) as exc:  # ValueError: stored password undecryptable
        outcome = TestOutcome(False, str(exc))

    row.last_tested_at = _now()
    row.last_test_ok = outcome.ok
    row.last_test_error = outcome.error
    await db.commit()
    return outcome


async def refresh_schema(db: AsyncSession, user_id: uuid.UUID, connection_id: uuid.UUID) -> DatabaseConnection:
    """Raises TargetDBError / ValueError on failure; the cached snapshot is left untouched."""
    row = await get_connection(db, user_id, connection_id)
    schemas = row.allowed_schemas or target_db.default_schemas(row.dialect, row.database_name)
    snapshot = await target_db.introspect(build_params(row), schemas)
    row.schema_snapshot = snapshot
    row.schema_refreshed_at = _now()
    await db.commit()
    await db.refresh(row)
    return row
