from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.deps import get_deps
from sql_database_agent.agent.nodes._common import make_attempt
from sql_database_agent.agent.state import AgentState
from sql_database_agent.agent.tools.sql_executor import QueryExecutionError, run_sql


async def execute_sql(state: AgentState, config: RunnableConfig) -> dict:
    """Run the validated query. DB-side failures (bad column, timeout...) become a failed attempt the
    LLM can learn from. TargetDBError (can't reach the database) is NOT caught: it aborts the run."""
    deps = get_deps(config)
    schemas = list(state["schema_snapshot"].get("schemas", {}))
    try:
        out = await run_sql(deps.db, state["sql"], row_limit=state["row_limit"], schemas=schemas)
    except QueryExecutionError as exc:
        return {"attempts": [make_attempt(state, status="timeout" if exc.kind == "timeout" else "error",
                                          error=str(exc))]}
    return {"attempts": [make_attempt(
        state, status="success", columns=out.columns, rows_preview=out.rows_preview,
        row_count=out.row_count, truncated=out.truncated, duration_ms=out.duration_ms)]}
