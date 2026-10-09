"""Read-only access to the validated practice analytics database.

This module is the trust boundary for Pi's practice tools. It never opens the
published ``practice.sqlite3`` for writing: connections use SQLite's ``mode=ro``
URI, and a SQL guard rejects anything that is not a single ``SELECT``/``WITH``
statement before it reaches the database.

Facts come from Tier A tables (``sessions``, ``notes``, ``daily_practice``,
``weekly_practice``, ``practice_summary``, ``rebuild_status``). Experimental
Tier B tables (``phrase_attempts``, ``tempo_windows``,
``daily_practice_quality``) are read-only here too, but callers must label any
values taken from them as experimental.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

DEFAULT_MAX_ROWS = 200
HARD_MAX_ROWS = 1000

FORBIDDEN_KEYWORDS = frozenset(
    {
        "attach",
        "begin",
        "commit",
        "create",
        "delete",
        "detach",
        "drop",
        "insert",
        "pragma",
        "release",
        "reindex",
        "replace",
        "rollback",
        "savepoint",
        "update",
        "vacuum",
        "alter",
    }
)

_ALLOWED_PREFIXES = ("SELECT", "WITH")
_FIRST_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FORBIDDEN_RE = re.compile(
    r"\b(" + "|".join(sorted(FORBIDDEN_KEYWORDS)) + r")\b", re.IGNORECASE
)


class ReadOnlyViolation(ValueError):
    """Raised when a statement is not a single read-only SELECT/WITH query."""


class DatabaseNotFound(FileNotFoundError):
    """Raised when the practice database does not exist."""


def _strip_sql_comments(sql: str) -> str:
    """Remove ``--`` line comments and ``/* */`` block comments.

    Quoted strings are preserved verbatim so the caller's SQL is not rewritten.
    An unterminated comment consumes the remainder of the input.
    """
    out: list[str] = []
    index = 0
    length = len(sql)
    while index < length:
        ch = sql[index]
        pair = sql[index : index + 2]
        if pair == "--":
            newline = sql.find("\n", index)
            if newline == -1:
                break
            out.append(" ")
            index = newline + 1
            continue
        if pair == "/*":
            end = sql.find("*/", index + 2)
            if end == -1:
                break
            out.append(" ")
            index = end + 2
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            index += 1
            while index < length:
                out.append(sql[index])
                if sql[index] == quote:
                    if index + 1 < length and sql[index + 1] == quote:
                        out.append(sql[index + 1])
                        index += 2
                        continue
                    index += 1
                    break
                index += 1
            continue
        out.append(ch)
        index += 1
    return "".join(out)


def assert_read_only_sql(sql: str) -> None:
    """Validate that ``sql`` is a single read-only statement.

    The check is deliberately conservative: forbidden keywords are rejected even
    inside string literals, and semicolons inside literals count as statement
    separators. Prefer no query over a query that might mutate the database.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise ReadOnlyViolation("empty SQL statement")

    cleaned = _strip_sql_comments(sql).strip()
    if not cleaned:
        raise ReadOnlyViolation("SQL statement contains only whitespace or comments")

    if cleaned.endswith(";"):
        cleaned = cleaned[:-1]
    if ";" in cleaned:
        raise ReadOnlyViolation("multiple SQL statements are not allowed")

    body = cleaned.strip()
    match = _FIRST_TOKEN_RE.match(body)
    keyword = match.group(0).upper() if match else ""
    if keyword not in _ALLOWED_PREFIXES:
        raise ReadOnlyViolation(
            "only SELECT or WITH statements are allowed, got: "
            f"{keyword or body[:32]!r}"
        )

    forbidden = sorted(set(m.group(1).lower() for m in _FORBIDDEN_RE.finditer(body)))
    if forbidden:
        raise ReadOnlyViolation(
            "forbidden keyword(s) in read-only query: " + ", ".join(forbidden)
        )


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open ``db_path`` with SQLite's OS-enforced read-only mode."""
    db_path = Path(db_path)
    if not db_path.exists():
        raise DatabaseNotFound(f"practice database not found: {db_path}")
    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def connect_readonly(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Context manager form of :func:`open_readonly` that always closes."""
    conn = open_readonly(db_path)
    try:
        yield conn
    finally:
        conn.close()


def clamp_max_rows(max_rows: int | None) -> int:
    """Clamp a requested row cap into ``[1, HARD_MAX_ROWS]``."""
    if max_rows is None:
        return DEFAULT_MAX_ROWS
    if not isinstance(max_rows, int) or isinstance(max_rows, bool):
        raise ValueError("max_rows must be an integer")
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1")
    return min(max_rows, HARD_MAX_ROWS)


def run_query(
    conn: sqlite3.Connection,
    sql: str,
    params: Mapping[str, Any] | Sequence[Any] | None = None,
    max_rows: int | None = DEFAULT_MAX_ROWS,
) -> dict[str, Any]:
    """Run a guarded read-only query, fetching at most ``max_rows`` rows.

    Truncation is detected by fetching one extra row in Python; the caller's SQL
    is never rewritten with a LIMIT.
    """
    assert_read_only_sql(sql)
    limit = clamp_max_rows(max_rows)
    cursor = conn.execute(sql, params if params is not None else ())
    columns = [description[0] for description in cursor.description or []]
    fetched = cursor.fetchmany(limit + 1)
    truncated = len(fetched) > limit
    rows = [dict(zip(columns, row)) for row in fetched[:limit]]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "max_rows": limit,
        "truncated": truncated,
    }
