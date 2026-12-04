"""Renders query results as compact text for the summarisation prompt."""
from __future__ import annotations

SUMMARY_MAX_ROWS = 20
SUMMARY_MAX_CELL_CHARS = 80


def _cell(v) -> str:
    s = "NULL" if v is None else str(v)
    s = s.replace("\n", " ").replace("|", "/")
    return s if len(s) <= SUMMARY_MAX_CELL_CHARS else s[:SUMMARY_MAX_CELL_CHARS] + "…"


def format_rows(columns: list[dict], rows: list[list], max_rows: int = SUMMARY_MAX_ROWS) -> str:
    header = " | ".join(c["name"] for c in columns)
    body = [" | ".join(_cell(v) for v in row) for row in rows[:max_rows]]
    return "\n".join([header, *body])
