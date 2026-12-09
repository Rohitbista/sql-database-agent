"""Conditional edges: pure functions of the state that return the name of the next branch."""
from __future__ import annotations

from typing import Literal

from sql_database_agent.agent.state import AgentState


def after_generate(state: AgentState) -> Literal["validate", "end"]:
    return "validate" if state.get("route") == "query" else "end"


def _can_retry(state: AgentState) -> bool:
    return len(state.get("attempts", [])) < state["max_attempts"]


def after_validate(state: AgentState) -> Literal["execute", "retry", "give_up"]:
    if not state.get("validation_error"):
        return "execute"
    return "retry" if _can_retry(state) else "give_up"


def after_execute(state: AgentState) -> Literal["summarize", "retry", "give_up"]:
    if state["attempts"][-1]["status"] == "success":
        return "summarize"
    return "retry" if _can_retry(state) else "give_up"
