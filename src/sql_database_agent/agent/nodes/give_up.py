from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.state import AgentState


async def give_up(state: AgentState, config: RunnableConfig) -> dict:
    """Out of attempts. Deterministic message (no LLM call): the last error usually says what went wrong."""
    attempts = state.get("attempts", [])
    last_error = attempts[-1]["error"] if attempts else None
    msg = f"I wasn't able to produce a working query after {len(attempts)} attempt{'s' if len(attempts) != 1 else ''}."
    if last_error:
        msg += f" The last problem was: {last_error.rstrip('.')}."
    msg += " Try rephrasing the question, or add more detail about your tables to the database description."
    return {"answer": msg, "status": "failed"}
