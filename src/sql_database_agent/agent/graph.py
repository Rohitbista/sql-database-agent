"""
The agent graph.

    START → prepare_context → generate_sql ─┬─ (plain reply / clarification) ───────────────► END
                                ▲           └─ validate_sql ─┬─ ok ─► execute_sql ─┬─ ok ─► summarize_answer ─► END
                                │                            │                     │
                                └────────── retry ◄──────────┴──── error/blocked ──┤
                                                                                   └─ out of attempts ─► give_up ─► END

The graph is compiled once. Per-request things (user's LLM, user's DB credentials) are passed through
`config["configurable"]["deps"]`, see `agent/deps.py`.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from sql_database_agent.agent.deps import AgentDeps
from sql_database_agent.agent.edges import after_execute, after_generate, after_validate
from sql_database_agent.agent.nodes import (
    execute_sql, generate_sql, give_up, prepare_context, summarize_answer, validate_sql,
)
from sql_database_agent.agent.state import AgentInput, AgentResult, AgentState


def build_graph():
    g = StateGraph(AgentState)

    g.add_node("prepare_context", prepare_context)
    g.add_node("generate_sql", generate_sql)
    g.add_node("validate_sql", validate_sql)
    g.add_node("execute_sql", execute_sql)
    g.add_node("summarize_answer", summarize_answer)
    g.add_node("give_up", give_up)

    g.add_edge(START, "prepare_context")
    g.add_edge("prepare_context", "generate_sql")
    g.add_conditional_edges("generate_sql", after_generate, {"validate": "validate_sql", "end": END})
    g.add_conditional_edges("validate_sql", after_validate,
                            {"execute": "execute_sql", "retry": "generate_sql", "give_up": "give_up"})
    g.add_conditional_edges("execute_sql", after_execute,
                            {"summarize": "summarize_answer", "retry": "generate_sql", "give_up": "give_up"})
    g.add_edge("summarize_answer", END)
    g.add_edge("give_up", END)
    return g.compile()


agent_graph = build_graph()


async def run_agent(inp: AgentInput, deps: AgentDeps) -> AgentResult:
    """Entry point for the service layer.

    May raise LLMCallError (provider problem) or TargetDBError (user's database unreachable)."""
    initial: AgentState = {
        "question": inp.question,
        "history": inp.history,
        "dialect": inp.dialect,
        "schema_snapshot": inp.schema_snapshot,
        "db_description": inp.db_description,
        "row_limit": inp.row_limit,
        "max_attempts": inp.max_attempts,
        "attempts": [],
    }
    final = await agent_graph.ainvoke(
        initial,
        config={"configurable": {"deps": deps}, "recursion_limit": 12 + 4 * inp.max_attempts},
    )
    return AgentResult(
        answer=final.get("answer", ""),
        status=final.get("status", "failed"),
        attempts=final.get("attempts", []),
    )
