"""Saved databases the user can chat with. Passwords are write-only: never returned."""
from __future__ import annotations

import re
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator

from sql_database_agent.app.deps import CurrentUser, DbSession, get_current_user
from sql_database_agent.database.models import DatabaseConnection, DbDialect, SSLMode
from sql_database_agent.service import connections_service as svc
from sql_database_agent.service.target_db import TargetDBError

router = APIRouter(prefix="/databases", tags=["databases"], dependencies=[Depends(get_current_user)])

_HOST_RE = re.compile(r"^[A-Za-z0-9._\-:]+$")           # hostname, IPv4 or IPv6 (no scheme, no path)
_SCHEMA_RE = re.compile(r"^[A-Za-z0-9_$\-]{1,63}$")
_DEFAULT_PORT = {"postgresql": 5432, "mysql": 3306}
_NOT_NULLABLE = {"name", "dialect", "host", "port", "database_name", "username",
                 "ssl_mode", "allowed_schemas", "row_limit", "query_timeout_seconds"}


# ───────────────────────── validators (shared by create + update) ─────────────────────────

def _clean_name(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("name can't be blank")
    return v


def _clean_host(v: str) -> str:
    v = v.strip()
    if not _HOST_RE.match(v):
        raise ValueError("host must be a bare hostname or IP (no scheme, path or port)")
    return v


def _clean_schemas(v: list[str]) -> list[str]:
    out: list[str] = []
    for s in v:
        s = s.strip()
        if not _SCHEMA_RE.match(s):
            raise ValueError(f"invalid schema name: {s!r}")
        if s not in out:
            out.append(s)
    return out


# ───────────────────────── schemas ─────────────────────────

class DatabaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000,
                                    description="Business context fed to the LLM, e.g. 'orders.status 3 = refunded'.")
    dialect: DbDialect = DbDialect.POSTGRESQL
    host: str = Field(min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535, description="Defaults to 5432 (postgresql) / 3306 (mysql).")
    database_name: str = Field(min_length=1, max_length=255)
    username: str = Field(min_length=1, max_length=255)
    password: str | None = Field(default=None, max_length=500)
    ssl_mode: SSLMode = SSLMode.PREFER
    allowed_schemas: list[str] = Field(default_factory=list, max_length=50,
                                       description="Empty = default ('public' for postgresql, the database for mysql).")
    row_limit: int = Field(default=1000, ge=1, le=10_000)
    query_timeout_seconds: int = Field(default=30, ge=1, le=120)

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        return _clean_name(v)

    @field_validator("host")
    @classmethod
    def _v_host(cls, v: str) -> str:
        return _clean_host(v)

    @field_validator("allowed_schemas")
    @classmethod
    def _v_schemas(cls, v: list[str]) -> list[str]:
        return _clean_schemas(v)

    @model_validator(mode="after")
    def _default_port(self):
        if self.port is None:
            self.port = _DEFAULT_PORT[self.dialect.value]
        return self


class DatabaseUpdate(BaseModel):
    """PATCH semantics: only fields you send change. password: omit = keep, null = remove."""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    dialect: DbDialect | None = None
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database_name: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, max_length=500)
    ssl_mode: SSLMode | None = None
    allowed_schemas: list[str] | None = Field(default=None, max_length=50)
    row_limit: int | None = Field(default=None, ge=1, le=10_000)
    query_timeout_seconds: int | None = Field(default=None, ge=1, le=120)

    @model_validator(mode="after")
    def _validate(self):
        for f in self.model_fields_set & _NOT_NULLABLE:
            if getattr(self, f) is None:
                raise ValueError(f"{f} can't be null")
        if "name" in self.model_fields_set:
            self.name = _clean_name(self.name)
        if "host" in self.model_fields_set:
            self.host = _clean_host(self.host)
        if "allowed_schemas" in self.model_fields_set:
            self.allowed_schemas = _clean_schemas(self.allowed_schemas)
        return self


class DatabaseResponse(BaseModel):
    id: str
    name: str
    description: str | None
    dialect: str
    host: str
    port: int
    database_name: str
    username: str
    has_password: bool
    ssl_mode: str
    allowed_schemas: list[str]
    row_limit: int
    query_timeout_seconds: int
    schema_refreshed_at: datetime | None
    last_tested_at: datetime | None
    last_test_ok: bool | None
    last_test_error: str | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, r: DatabaseConnection) -> "DatabaseResponse":
        return cls(
            id=str(r.id), name=r.name, description=r.description, dialect=r.dialect, host=r.host,
            port=r.port, database_name=r.database_name, username=r.username,
            has_password=r.password_encrypted is not None, ssl_mode=r.ssl_mode,
            allowed_schemas=r.allowed_schemas or [], row_limit=r.row_limit,
            query_timeout_seconds=r.query_timeout_seconds, schema_refreshed_at=r.schema_refreshed_at,
            last_tested_at=r.last_tested_at, last_test_ok=r.last_test_ok, last_test_error=r.last_test_error,
            created_at=r.created_at, updated_at=r.updated_at,
        )


class TestResponse(BaseModel):
    ok: bool
    error: str | None = None
    server_version: str | None = None
    latency_ms: int | None = None


class SchemaResponse(BaseModel):
    refreshed_at: datetime
    snapshot: dict


# ───────────────────────── routes ─────────────────────────

def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Database not found.")


def _duplicate(name: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, "You already have a database with that name.")


@router.get("", response_model=list[DatabaseResponse])
async def list_databases(user: CurrentUser, db: DbSession):
    return [DatabaseResponse.from_row(r) for r in await svc.list_connections(db, user.id)]


@router.post("", response_model=DatabaseResponse, status_code=status.HTTP_201_CREATED)
async def create_database(body: DatabaseCreate, user: CurrentUser, db: DbSession):
    try:
        row = await svc.create_connection(db, user.id, **body.model_dump(mode="json"))
    except svc.DuplicateConnectionNameError:
        raise _duplicate(body.name)
    except TargetDBError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    return DatabaseResponse.from_row(row)


@router.get("/{connection_id}", response_model=DatabaseResponse)
async def get_database(connection_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        return DatabaseResponse.from_row(await svc.get_connection(db, user.id, connection_id))
    except svc.ConnectionNotFoundError:
        raise _not_found()


@router.patch("/{connection_id}", response_model=DatabaseResponse)
async def update_database(connection_id: uuid.UUID, body: DatabaseUpdate, user: CurrentUser, db: DbSession):
    changes = body.model_dump(mode="json", exclude_unset=True)
    try:
        row = await svc.update_connection(db, user.id, connection_id, changes)
    except svc.ConnectionNotFoundError:
        raise _not_found()
    except svc.DuplicateConnectionNameError:
        raise _duplicate(changes.get("name", ""))
    except TargetDBError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    return DatabaseResponse.from_row(row)


@router.delete("/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_database(connection_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        await svc.delete_connection(db, user.id, connection_id)
    except svc.ConnectionNotFoundError:
        raise _not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{connection_id}/test", response_model=TestResponse)
async def test_database(connection_id: uuid.UUID, user: CurrentUser, db: DbSession):
    """Always 200: a failed connection is a normal result (ok=false + error), not a server error."""
    try:
        out = await svc.test_connection(db, user.id, connection_id)
    except svc.ConnectionNotFoundError:
        raise _not_found()
    return TestResponse(ok=out.ok, error=out.error, server_version=out.server_version, latency_ms=out.latency_ms)


@router.post("/{connection_id}/refresh-schema", response_model=DatabaseResponse)
async def refresh_database_schema(connection_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        row = await svc.refresh_schema(db, user.id, connection_id)
    except svc.ConnectionNotFoundError:
        raise _not_found()
    except (TargetDBError, ValueError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))
    return DatabaseResponse.from_row(row)


@router.get("/{connection_id}/schema", response_model=SchemaResponse)
async def get_database_schema(connection_id: uuid.UUID, user: CurrentUser, db: DbSession):
    try:
        row = await svc.get_connection(db, user.id, connection_id)
    except svc.ConnectionNotFoundError:
        raise _not_found()
    if row.schema_snapshot is None or row.schema_refreshed_at is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Schema hasn't been loaded yet. Call refresh-schema first.")
    return SchemaResponse(refreshed_at=row.schema_refreshed_at, snapshot=row.schema_snapshot)
