"""Talking to a USER'S database (not ours): host safety check, connect, test, introspect.

Each call builds a short-lived engine (NullPool) and disposes it, so we never hold open
connections to databases we don't own. Drivers: postgresql -> asyncpg, mysql -> asyncmy."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import socket
import ssl
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta
from decimal import Decimal

from sqlalchemy import URL, inspect, text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from sql_database_agent.config.settings import settings

CONNECT_TIMEOUT_SECONDS = 10
TEST_TIMEOUT_SECONDS = 20
INTROSPECT_TIMEOUT_SECONDS = 60
MAX_TABLES = 300  # cap the snapshot so it still fits an LLM prompt later
MAX_CELL_CHARS = 2000
QUERY_OVERHEAD_SECONDS = 15  # connect + session setup, on top of the per-query timeout


class TargetDBError(Exception):
    """Message is safe to show to the user."""


class QueryExecutionError(Exception):
    """The user's database rejected or aborted OUR query (as opposed to TargetDBError: couldn't connect).
    Message is safe to show and is fed back to the LLM so it can fix the SQL. kind: "error" | "timeout"."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class ConnectionParams:
    dialect: str          # "postgresql" | "mysql"
    host: str
    port: int
    database_name: str
    username: str
    password: str | None
    ssl_mode: str         # "disable" | "prefer" | "require" | "verify-full"
    query_timeout_seconds: int = 30


@dataclass(frozen=True)
class TestResult:
    server_version: str
    latency_ms: int


@dataclass(frozen=True)
class QueryResult:
    columns: list[dict]       # [{"name": str, "type": str}]
    rows: list[list]          # JSON-safe values, at most row_limit rows
    truncated: bool           # the query produced more than row_limit rows
    duration_ms: int


def default_schemas(dialect: str, database_name: str) -> list[str]:
    # In MySQL a "schema" is the database itself.
    return ["public"] if dialect == "postgresql" else [database_name]


# ───────────── SSRF guard ─────────────

async def assert_host_allowed(host: str) -> None:
    """Refuse hosts that resolve to private / loopback / link-local / metadata addresses.

    Without this, any user could make the server probe its own network (e.g. 169.254.169.254, localhost).
    Known limitation: DNS could change between this check and the connect (rebinding). For a hard
    guarantee, also firewall the app's egress from internal ranges."""
    if settings.allow_private_db_hosts:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise TargetDBError(f"Could not resolve host '{host}'.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise TargetDBError("That host points to a private or internal address, which isn't allowed.")


# ───────────── engine construction ─────────────

def _mysql_ssl(mode: str) -> ssl.SSLContext | None:
    if mode in ("disable", "prefer"):
        return None
    ctx = ssl.create_default_context()
    if mode == "require":  # encrypt, but don't verify the certificate (matches libpq semantics)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _make_engine(p: ConnectionParams):
    if p.dialect == "postgresql":
        url = URL.create("postgresql+asyncpg", p.username, p.password, p.host, p.port, p.database_name)
        connect_args = {
            "timeout": CONNECT_TIMEOUT_SECONDS,
            "command_timeout": max(p.query_timeout_seconds, 5),
            "ssl": p.ssl_mode,            # asyncpg accepts libpq-style mode strings
            "statement_cache_size": 0,    # keeps PgBouncer / Supabase / Neon poolers happy
        }
    elif p.dialect == "mysql":
        url = URL.create("mysql+asyncmy", p.username, p.password, p.host, p.port, p.database_name)
        connect_args = {"connect_timeout": CONNECT_TIMEOUT_SECONDS}
        ctx = _mysql_ssl(p.ssl_mode)
        if ctx is not None:
            connect_args["ssl"] = ctx
    else:
        raise TargetDBError(f"Unsupported database type: {p.dialect}")
    return create_async_engine(url, poolclass=NullPool, connect_args=connect_args)


def _friendly(exc: Exception, p: ConnectionParams) -> str:
    raw = (str(exc).splitlines() or [""])[0]
    low = raw.lower()
    if "password authentication failed" in low or "access denied" in low:
        return "Authentication failed. Check the username and password."
    if ("database" in low and "does not exist" in low) or "unknown database" in low:
        return "That database doesn't exist on the server."
    if "pg_hba.conf" in low:
        return "The server rejected this connection (no matching access rule for this client / SSL setting)."
    if "name or service not known" in low or "getaddrinfo" in low or "nodename nor servname" in low:
        return f"Could not resolve host '{p.host}'."
    if isinstance(exc, ConnectionRefusedError) or "connection refused" in low or "can't connect" in low:
        return f"Could not connect to {p.host}:{p.port}."
    if "ssl" in low:
        return "SSL/TLS negotiation failed. Try a different SSL mode."
    if p.password:
        raw = raw.replace(p.password, "***")
    return f"Connection failed ({type(exc).__name__}): {raw[:200]}"


async def _with_connection(p: ConnectionParams, work, timeout: int):
    await assert_host_allowed(p.host)
    engine = _make_engine(p)

    async def runner():
        async with engine.connect() as conn:
            return await work(conn)

    try:
        return await asyncio.wait_for(runner(), timeout)
    except (TargetDBError, QueryExecutionError):
        raise
    except TimeoutError:  # asyncio.TimeoutError is an alias on Python 3.11+
        raise TargetDBError(f"Timed out connecting to {p.host}:{p.port}.")
    except Exception as exc:  # driver errors come in many shapes
        raise TargetDBError(_friendly(exc, p)) from exc
    finally:
        await engine.dispose()


# ───────────── public API ─────────────

async def test_connection(p: ConnectionParams) -> TestResult:
    async def work(conn: AsyncConnection) -> TestResult:
        started = time.perf_counter()
        version = (await conn.execute(text("SELECT version()"))).scalar_one()
        return TestResult(str(version)[:200], int((time.perf_counter() - started) * 1000))

    return await _with_connection(p, work, TEST_TIMEOUT_SECONDS)


def _inspect_sync(sync_conn, schemas: list[str], max_tables: int) -> dict:
    insp = inspect(sync_conn)
    existing = set(insp.get_schema_names())
    wanted = [s for s in schemas if s in existing]
    if not wanted:
        raise TargetDBError(f"None of the configured schemas exist: {', '.join(schemas)}.")

    result: dict = {"schemas": {}, "truncated": False}
    count = 0
    for schema in wanted:
        tables: dict = {}
        entries = ([(n, "table") for n in insp.get_table_names(schema=schema)]
                   + [(n, "view") for n in insp.get_view_names(schema=schema)])
        for name, kind in sorted(entries):
            if count >= max_tables:
                result["truncated"] = True
                break
            tables[name] = {
                "kind": kind,
                "columns": [{"name": c["name"], "type": str(c["type"]), "nullable": bool(c.get("nullable", True))}
                            for c in insp.get_columns(name, schema=schema)],
                "primary_key": list(insp.get_pk_constraint(name, schema=schema).get("constrained_columns") or []),
                "foreign_keys": [{"columns": fk["constrained_columns"],
                                  "ref_schema": fk.get("referred_schema") or schema,
                                  "ref_table": fk["referred_table"],
                                  "ref_columns": fk["referred_columns"]}
                                 for fk in insp.get_foreign_keys(name, schema=schema)],
            }
            count += 1
        result["schemas"][schema] = {"tables": tables}
    return result


async def introspect(p: ConnectionParams, schemas: list[str]) -> dict:
    """Returns the snapshot stored in database_connections.schema_snapshot."""
    async def work(conn: AsyncConnection) -> dict:
        return await conn.run_sync(_inspect_sync, schemas, MAX_TABLES)

    return await _with_connection(p, work, INTROSPECT_TIMEOUT_SECONDS)


# ───────────── running the agent's SQL ─────────────

def _quote_pg_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def _enter_read_only(conn: AsyncConnection, p: ConnectionParams, schemas: list[str]) -> None:
    """Server-side guard in addition to the static SQL validator: even a query that slips past it can't write."""
    timeout_ms = p.query_timeout_seconds * 1000
    if p.dialect == "postgresql":
        # Must be the first statements of the transaction. SET LOCAL ends with the transaction.
        await conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        await conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
        if schemas:
            await conn.exec_driver_sql("SET LOCAL search_path TO " + ", ".join(_quote_pg_ident(s) for s in schemas))
    else:
        # MySQL applies SET SESSION TRANSACTION to the NEXT transaction, so end the implicit one first.
        await conn.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
        await conn.exec_driver_sql(f"SET SESSION MAX_EXECUTION_TIME = {int(timeout_ms)}")
        await conn.commit()


def _json_safe(v, depth: int = 0):
    if v is None or isinstance(v, bool) or isinstance(v, int):
        return v
    if isinstance(v, str):
        return v if len(v) <= MAX_CELL_CHARS else v[:MAX_CELL_CHARS] + "…"
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, Decimal):
        return float(v) if v.is_finite() else str(v)
    if isinstance(v, (datetime, date, dt_time)):
        return v.isoformat()
    if isinstance(v, timedelta):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return "\\x" + b[:32].hex() + ("…" if len(b) > 32 else "")
    if isinstance(v, (list, tuple, set)) and depth < 4:
        return [_json_safe(x, depth + 1) for x in v]
    if isinstance(v, dict) and depth < 4:
        return {str(k): _json_safe(x, depth + 1) for k, x in v.items()}
    return _json_safe(str(v), depth)


def _query_error(exc: Exception, p: ConnectionParams) -> QueryExecutionError:
    orig = getattr(exc, "orig", None) or exc
    raw = (str(orig).splitlines() or [""])[0]
    raw = re.sub(r"^<class '[^']+'>:\s*", "", raw)
    low = raw.lower()
    if ("statement timeout" in low or "canceling statement" in low
            or "maximum statement execution time" in low or "max_execution_time" in low):
        return QueryExecutionError("timeout", f"The query exceeded the {p.query_timeout_seconds}s time limit.")
    if p.password:
        raw = raw.replace(p.password, "***")
    return QueryExecutionError("error", raw[:500] or type(orig).__name__)


async def execute_readonly(p: ConnectionParams, sql: str, *, row_limit: int, schemas: list[str]) -> QueryResult:
    """Run ONE already-validated SELECT. Raises QueryExecutionError if the DB rejects/aborts it,
    TargetDBError if the database can't be reached."""
    async def work(conn: AsyncConnection) -> QueryResult:
        await _enter_read_only(conn, p, schemas)
        started = time.perf_counter()

        async def fetch():
            # Escape ':' so SQLAlchemy's text() doesn't read ':name' / '::int' as bind parameters.
            result = await conn.stream(text(sql.replace(":", "\\:")))
            try:
                return list(result.keys()), await result.fetchmany(row_limit + 1)
            finally:
                await result.close()

        try:
            keys, rows = await asyncio.wait_for(fetch(), p.query_timeout_seconds)
        except TimeoutError:
            raise QueryExecutionError("timeout", f"The query exceeded the {p.query_timeout_seconds}s time limit.")
        except Exception as exc:
            raise _query_error(exc, p) from exc

        truncated = len(rows) > row_limit
        rows = rows[:row_limit]
        columns = []
        for i, name in enumerate(keys):
            sample = next((r[i] for r in rows if r[i] is not None), None)
            columns.append({"name": str(name), "type": type(sample).__name__ if sample is not None else "unknown"})
        data = [[_json_safe(v) for v in row] for row in rows]
        return QueryResult(columns, data, truncated, int((time.perf_counter() - started) * 1000))

    return await _with_connection(p, work, p.query_timeout_seconds + QUERY_OVERHEAD_SECONDS)
