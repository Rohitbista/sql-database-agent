"""Graph state + the input/output contracts between the service layer and the agent.

NOTE: no `from __future__ import annotations` here on purpose: LangGraph resolves the
TypedDict annotations at runtime (to find the `Annotated[..., reducer]` channels).
"""
import operator
from dataclasses import dataclass
from typing import Annotated, Literal, TypedDict

AttemptStatus = Literal["success", "error", "blocked", "timeout"]  # mirrors QueryRunStatus
FinalStatus = Literal["answered", "no_query", "failed"]


class Turn(TypedDict):
    """One earlier exchange, used to resolve follow-ups ("and for last month?")."""
    question: str
    sql: str | None   # final successful SQL of that turn, if any
    answer: str       # (shortened) natural-language answer


class QueryAttempt(TypedDict):
    """One SQL attempt. Maps 1:1 onto a `query_runs` row."""
    attempt: int
    sql: str
    status: AttemptStatus
    error: str | None
    columns: list[dict] | None        # [{"name":..., "type":...}]
    rows_preview: list[list] | None   # first N rows only
    row_count: int | None             # rows returned (capped by row_limit)
    truncated: bool
    duration_ms: int | None


class AgentState(TypedDict, total=False):
    # ── inputs (set once by run_agent) ──
    question: str
    history: list[Turn]
    dialect: str                      # "postgresql" | "mysql"
    schema_snapshot: dict             # database_connections.schema_snapshot
    db_description: str | None
    row_limit: int
    max_attempts: int

    # ── derived once by prepare_context ──
    schema_text: str
    history_text: str

    # ── the generate → validate → execute loop ──
    route: Literal["query", "respond"]
    sql: str | None
    validation_error: str | None
    attempts: Annotated[list[QueryAttempt], operator.add]   # nodes return [new_attempt]; LangGraph appends

    # ── outputs ──
    answer: str
    status: FinalStatus


@dataclass(frozen=True)
class AgentInput:
    question: str
    history: list[Turn]
    dialect: str
    schema_snapshot: dict
    db_description: str | None
    row_limit: int
    max_attempts: int = 3


@dataclass(frozen=True)
class AgentResult:
    answer: str
    status: FinalStatus
    attempts: list[QueryAttempt]
