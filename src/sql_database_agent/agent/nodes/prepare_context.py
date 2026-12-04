from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.state import AgentState
from sql_database_agent.agent.tools.schema_formatter import format_history, format_schema


async def prepare_context(state: AgentState, config: RunnableConfig) -> dict:
    """Render the schema snapshot and the chat history into prompt text (no LLM, no DB)."""
    return {
        "schema_text": format_schema(state["schema_snapshot"]),
        "history_text": format_history(state.get("history", [])),
    }
