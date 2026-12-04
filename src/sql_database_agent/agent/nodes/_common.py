from __future__ import annotations

from sql_database_agent.agent.state import AgentState, AttemptStatus, QueryAttempt


def next_attempt_no(state: AgentState) -> int:
    return len(state.get("attempts", [])) + 1


def make_attempt(state: AgentState, *, status: AttemptStatus, error: str | None = None,
                 columns=None, rows_preview=None, row_count=None, truncated=False, duration_ms=None) -> QueryAttempt:
    return {
        "attempt": next_attempt_no(state), "sql": state["sql"] or "", "status": status, "error": error,
        "columns": columns, "rows_preview": rows_preview, "row_count": row_count,
        "truncated": truncated, "duration_ms": duration_ms,
    }
