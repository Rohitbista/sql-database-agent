"""Turns the cached `schema_snapshot` JSON into a compact text block for the prompt."""
from __future__ import annotations

from sql_database_agent.agent.state import Turn

MAX_SCHEMA_CHARS = 60_000
MAX_HISTORY_SQL_CHARS = 800


def format_schema(snapshot: dict, max_chars: int = MAX_SCHEMA_CHARS) -> str:
    lines: list[str] = []
    for schema, sdata in (snapshot.get("schemas") or {}).items():
        for table, t in (sdata.get("tables") or {}).items():
            pk = set(t.get("primary_key") or [])
            fk_by_col: dict[str, str] = {}
            for fk in t.get("foreign_keys") or []:
                refs = fk.get("ref_columns") or []
                for i, col in enumerate(fk.get("columns") or []):
                    ref_col = refs[i] if i < len(refs) else "?"
                    fk_by_col[col] = f"{fk.get('ref_schema')}.{fk.get('ref_table')}.{ref_col}"
            kind = "VIEW" if t.get("kind") == "view" else "TABLE"
            lines.append(f"{kind} {schema}.{table}")
            for c in t.get("columns") or []:
                bits = [c["name"], str(c["type"])]
                if c["name"] in pk:
                    bits.append("PK")
                elif not c.get("nullable", True):
                    bits.append("NOT NULL")
                if c["name"] in fk_by_col:
                    bits.append(f"-> {fk_by_col[c['name']]}")
                lines.append("  " + " ".join(bits))
            lines.append("")

    text = "\n".join(lines).strip()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit("\n", 1)[0] + "\n... (schema truncated)"
    elif snapshot.get("truncated"):
        text += "\n... (only the first tables are listed; the database has more)"
    return text or "(no tables found)"


def format_history(history: list[Turn]) -> str:
    blocks: list[str] = []
    for turn in history:
        parts = [f"Q: {turn['question']}"]
        if turn.get("sql"):
            parts.append(f"SQL: {turn['sql'][:MAX_HISTORY_SQL_CHARS]}")
        parts.append(f"A: {turn['answer']}")
        blocks.append("\n".join(parts))
    return "\n\n".join(blocks)
