"""Read-only practice tools backed by the validated analytics database."""

from __future__ import annotations

from .db import (
    DEFAULT_MAX_ROWS,
    HARD_MAX_ROWS,
    DatabaseNotFound,
    ReadOnlyViolation,
    assert_read_only_sql,
    clamp_max_rows,
    connect_readonly,
    open_readonly,
    run_query,
)

__all__ = [
    "DEFAULT_MAX_ROWS",
    "HARD_MAX_ROWS",
    "DatabaseNotFound",
    "ReadOnlyViolation",
    "assert_read_only_sql",
    "clamp_max_rows",
    "connect_readonly",
    "open_readonly",
    "run_query",
]
