"""Per-request dependencies, handed to the graph through `config["configurable"]["deps"]`.

The graph is compiled once at import time; everything request-specific (the user's LLM, the user's
database credentials) travels here, so nothing is shared between users."""
from __future__ import annotations

from dataclasses import dataclass

from langchain_core.runnables import RunnableConfig

from sql_database_agent.agent.llm import LLMClient
from sql_database_agent.service.target_db import ConnectionParams


@dataclass(frozen=True)
class AgentDeps:
    llm: LLMClient
    db: ConnectionParams   # decrypted credentials of the user's saved database. Never serialize.


def get_deps(config: RunnableConfig) -> AgentDeps:
    return config["configurable"]["deps"]
