"""Parses the model's reply to the SQL-generation prompt. Tolerant on purpose: models wrap JSON in
markdown fences, add prose, or ignore the format and just answer with a bare query."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

_FENCE_RE = re.compile(r"```(?:sql|json)?\s*(.*?)```", re.S | re.I)
_SQL_START_RE = re.compile(r"^\s*(?:with\b|select\b|\()", re.I)


@dataclass(frozen=True)
class Generation:
    action: Literal["query", "respond"]
    sql: str | None = None
    message: str | None = None


def clean_sql(sql: str) -> str:
    return sql.strip().rstrip(";").strip()


def _extract_json(text: str) -> dict | None:
    candidates = [text]
    m = _FENCE_RE.search(text)
    if m:
        candidates.insert(0, m.group(1))
    for cand in candidates:
        start, end = cand.find("{"), cand.rfind("}")
        if start == -1 or end <= start:
            continue
        try:
            data = json.loads(cand[start:end + 1])
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _looks_like_sql(text: str) -> bool:
    return bool(_SQL_START_RE.match(text))


def parse_generation(raw: str) -> Generation:
    text = (raw or "").strip()

    data = _extract_json(text)
    if data is not None:
        sql, msg = data.get("sql"), data.get("message")
        action = str(data.get("action", "")).lower()
        if action != "respond" and isinstance(sql, str) and sql.strip():
            return Generation("query", sql=clean_sql(sql))
        if isinstance(msg, str) and msg.strip():
            return Generation("respond", message=msg.strip())

    m = _FENCE_RE.search(text)
    if m and _looks_like_sql(m.group(1)):
        return Generation("query", sql=clean_sql(m.group(1)))
    if _looks_like_sql(text):
        return Generation("query", sql=clean_sql(text))

    return Generation("respond", message=text or "I couldn't work out how to answer that. Could you rephrase?")
