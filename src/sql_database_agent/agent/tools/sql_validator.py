"""Static safety check for LLM-generated SQL, run BEFORE anything touches the user's database.

Defence in depth (the executor additionally opens a READ ONLY transaction with a statement timeout):
  1. exactly one statement, and it must be a SELECT / set-operation (CTEs allowed)
  2. no DML / DDL / SET / COPY / SELECT INTO / FOR UPDATE anywhere in the tree (e.g. inside a CTE)
  3. no dangerous functions (pg_sleep, pg_read_file, dblink, load_file, ...)
  4. every table must exist in the cached schema snapshot, so the model can't read system catalogs
     or schemas the user didn't allow

Error messages are written for the LLM: they are fed back verbatim on the next attempt.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

_SQLGLOT_DIALECT = {"postgresql": "postgres", "mysql": "mysql"}
_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except)

_FORBIDDEN_NODE_NAMES = (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "AlterTable", "TruncateTable",
    "Command", "Copy", "Set", "Use", "Into", "Lock", "Grant", "Revoke",
)
_FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NODE_NAMES if hasattr(exp, n))

_BLOCKED_FUNCTIONS = {
    # PostgreSQL
    "pg_sleep", "pg_sleep_for", "pg_sleep_until", "pg_read_file", "pg_read_binary_file", "pg_ls_dir",
    "pg_stat_file", "lo_import", "lo_export", "lo_get", "dblink", "dblink_exec", "dblink_connect",
    "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_reload_conf",
    "pg_advisory_lock", "pg_try_advisory_lock", "query_to_xml", "table_to_xml", "database_to_xml",
    # MySQL
    "sleep", "benchmark", "load_file", "get_lock", "release_lock", "sys_exec", "sys_eval",
}
_SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "mysql", "performance_schema", "sys"}


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    error: str | None = None


def _fail(msg: str) -> ValidationResult:
    return ValidationResult(False, msg)


def _known_tables(snapshot: dict) -> tuple[set[tuple[str, str]], set[str], set[str]]:
    qualified: set[tuple[str, str]] = set()
    bare: set[str] = set()
    schemas: set[str] = set()
    for schema, sdata in (snapshot.get("schemas") or {}).items():
        schemas.add(schema.lower())
        for table in (sdata.get("tables") or {}):
            qualified.add((schema.lower(), table.lower()))
            bare.add(table.lower())
    return qualified, bare, schemas


def _func_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return type(node).sql_name().lower()


def validate_readonly_sql(sql: str, dialect: str, snapshot: dict) -> ValidationResult:
    sql = (sql or "").strip()
    if not sql:
        return _fail("The query is empty.")

    try:
        statements = [s for s in sqlglot.parse(sql, read=_SQLGLOT_DIALECT.get(dialect)) if s is not None]
    except SqlglotError as exc:
        first = (str(exc).splitlines() or [""])[0]
        return _fail(f"SQL syntax error: {first[:200]}")

    if len(statements) != 1:
        return _fail("Exactly one SQL statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, _ROOT_TYPES):
        return _fail("Only read-only SELECT queries are allowed.")
    bad = tree.find(*_FORBIDDEN_NODES) if _FORBIDDEN_NODES else None
    if bad is not None:
        return _fail(f"Only read-only SELECT queries are allowed (found {type(bad).__name__.upper()}).")

    for fn in tree.find_all(exp.Func):
        name = _func_name(fn)
        if name in _BLOCKED_FUNCTIONS:
            return _fail(f"The function {name}() is not allowed.")

    qualified, bare, schemas = _known_tables(snapshot)
    snapshot_truncated = bool(snapshot.get("truncated"))
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}

    for table in tree.find_all(exp.Table):
        name = table.name
        if not name:  # table-valued function, e.g. generate_series(...)
            continue
        low = name.lower()
        schema = (table.db or "").lower()

        if table.args.get("catalog"):
            return _fail("Don't use database-qualified names; use schema.table or just table.")
        if not schema and low in cte_names:
            continue
        if schema in _SYSTEM_SCHEMAS or (not schema and low.startswith("pg_")):
            return _fail("System catalogs are not accessible. Use only the tables listed in the schema.")

        if schema:
            if schema not in schemas:
                return _fail(f"Schema '{table.db}' is not available. Available schemas: {', '.join(sorted(schemas))}.")
            if not snapshot_truncated and (schema, low) not in qualified:
                return _fail(_unknown_table_msg(f"{table.db}.{name}", low, {t for s, t in qualified if s == schema}))
        elif not snapshot_truncated and low not in bare:
            return _fail(_unknown_table_msg(name, low, bare))

    return ValidationResult(True)


def _unknown_table_msg(shown: str, low: str, candidates: set[str]) -> str:
    msg = f"Table '{shown}' does not exist in the schema."
    close = difflib.get_close_matches(low, sorted(candidates), n=3)
    if close:
        msg += f" Did you mean: {', '.join(close)}?"
    return msg + " Use only the tables listed in the schema."
