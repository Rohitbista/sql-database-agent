from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.deps import get_deps
from sql_database_agent.agent.prompts.sql_generation import build_system_prompt, build_user_prompt
from sql_database_agent.agent.state import AgentState
from sql_database_agent.agent.tools.output_parser import parse_generation


async def generate_sql(state: AgentState, config: RunnableConfig) -> dict:
    """Ask the LLM for a query (or a plain-language reply). On a retry, the failed attempts and their
    errors are included so the model can fix them. Raises LLMCallError on provider failures."""
    deps = get_deps(config)
    failures = [a for a in state.get("attempts", []) if a["status"] != "success"]

    system = build_system_prompt(
        dialect=state["dialect"], schema_text=state["schema_text"],
        db_description=state.get("db_description"), row_limit=state["row_limit"],
    )
    user = build_user_prompt(question=state["question"], history_text=state.get("history_text", ""),
                             failures=failures)
    decision = parse_generation(await deps.llm.complete(system, user))

    if decision.action == "respond":
        return {"route": "respond", "sql": None, "answer": decision.message, "status": "no_query"}
    return {"route": "query", "sql": decision.sql, "validation_error": None}
