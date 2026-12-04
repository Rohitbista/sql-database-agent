from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.nodes._common import make_attempt
from sql_database_agent.agent.state import AgentState
from sql_database_agent.agent.tools.sql_validator import validate_readonly_sql


async def validate_sql(state: AgentState, config: RunnableConfig) -> dict:
    """Static safety check. A rejected query is recorded as a 'blocked' attempt and never reaches the database."""
    result = validate_readonly_sql(state["sql"] or "", state["dialect"], state["schema_snapshot"])
    if result.ok:
        return {"validation_error": None}
    return {"validation_error": result.error, "attempts": [make_attempt(state, status="blocked", error=result.error)]}
