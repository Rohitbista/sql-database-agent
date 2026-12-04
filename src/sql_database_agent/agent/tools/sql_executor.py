"""The agent's only door to the user's database. Everything goes through `target_db`
(host SSRF check, short-lived engine, read-only transaction, statement timeout)."""
from __future__ import annotations

from dataclasses import dataclass

from sql_database_agent.service import target_db
from sql_database_agent.service.target_db import ConnectionParams, QueryExecutionError  # noqa: F401  (re-export)

PREVIEW_ROWS = 100  # rows kept in state / stored in query_runs.rows_preview


@dataclass(frozen=True)
class ExecutionOutput:
    columns: list[dict]
    rows_preview: list[list]
    row_count: int          # rows returned, capped at row_limit
    truncated: bool         # more rows existed than row_limit
    duration_ms: int


async def run_sql(params: ConnectionParams, sql: str, *, row_limit: int, schemas: list[str]) -> ExecutionOutput:
    """Raises QueryExecutionError (DB rejected the query: retryable) or TargetDBError (can't reach the DB)."""
    res = await target_db.execute_readonly(params, sql, row_limit=row_limit, schemas=schemas)
    return ExecutionOutput(
        columns=res.columns,
        rows_preview=res.rows[:PREVIEW_ROWS],
        row_count=len(res.rows),
        truncated=res.truncated,
        duration_ms=res.duration_ms,
    )
