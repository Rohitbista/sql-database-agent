from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.deps import get_deps
from sql_database_agent.agent.llm import LLMCallError
from sql_database_agent.agent.prompts.summarization import SYSTEM_PROMPT, build_user_prompt
from sql_database_agent.agent.state import AgentState
from sql_database_agent.agent.tools.result_formatter import SUMMARY_MAX_ROWS, format_rows


async def summarize_answer(state: AgentState, config: RunnableConfig) -> dict:
    """Turn the successful result into a natural-language answer. If only this LLM call fails, we still
    return the data with a plain fallback sentence instead of throwing away a good query result."""
    deps = get_deps(config)
    last = state["attempts"][-1]
    rows = last["rows_preview"] or []
    row_count = last["row_count"] or 0

    user = build_user_prompt(
        question=state["question"], sql=last["sql"],
        results_text=format_rows(last["columns"] or [], rows) if rows else "(no rows)",
        row_count=row_count, shown_rows=min(len(rows), SUMMARY_MAX_ROWS), truncated=last["truncated"],
    )
    try:
        answer = (await deps.llm.complete(SYSTEM_PROMPT, user)).strip()
    except LLMCallError:
        answer = (f"The query returned {row_count} row{'s' if row_count != 1 else ''}"
                  f"{' (more exist beyond the row limit)' if last['truncated'] else ''}. "
                  "I couldn't write a summary just now, but the results are shown below.")
    return {"answer": answer, "status": "answered"}
