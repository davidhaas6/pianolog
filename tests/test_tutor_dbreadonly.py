from __future__ import annotations

import sqlite3

import pytest

from src.tutor.db import (
    DatabaseNotFound,
    ReadOnlyViolation,
    assert_read_only_sql,
    clamp_max_rows,
    open_readonly,
    run_query,
)


def make_db(tmp_path):
    db_path = tmp_path / "practice.sqlite3"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, note_count INTEGER)")
        conn.executemany(
            "INSERT INTO sessions (id, note_count) VALUES (?, ?)",
            [(f"s{index}", index) for index in range(5)],
        )
    return db_path


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM sessions",
        "select id from sessions",
        "  \n\tSELECT id FROM sessions",
        "WITH recent AS (SELECT id FROM sessions) SELECT * FROM recent",
        "SELECT id FROM sessions;",
        "SELECT id FROM sessions;   ",
        "-- leading comment\nSELECT id FROM sessions",
        "/* block comment */ SELECT id FROM sessions",
        "SELECT id /* inline */ FROM sessions -- trailing",
    ],
)
def test_assert_read_only_sql_accepts_select_and_with(sql):
    assert_read_only_sql(sql)


@pytest.mark.parametrize(
    "keyword",
    [
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "ATTACH",
        "DETACH",
        "PRAGMA",
        "REPLACE",
        "VACUUM",
        "BEGIN",
        "COMMIT",
    ],
)
def test_assert_read_only_sql_rejects_forbidden_keywords(keyword):
    with pytest.raises(ReadOnlyViolation):
        assert_read_only_sql(f"SELECT 1; {keyword} something")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM sessions; DROP TABLE sessions",
        "SELECT id FROM sessions; SELECT id FROM sessions",
        ";",
        "",
        "   ",
        "-- only a comment",
        "EXPLAIN SELECT id FROM sessions",
    ],
)
def test_assert_read_only_sql_rejects_unsafe_input(sql):
    with pytest.raises(ReadOnlyViolation):
        assert_read_only_sql(sql)


def test_open_readonly_refuses_writes(tmp_path):
    db_path = make_db(tmp_path)
    conn = open_readonly(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 5
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE sessions SET note_count = 0")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM sessions")
    finally:
        conn.close()
    assert sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM sessions").fetchone()[
        0
    ] == 5


def test_open_readonly_missing_file_raises(tmp_path):
    with pytest.raises(DatabaseNotFound):
        open_readonly(tmp_path / "missing.sqlite3")


def test_run_query_caps_rows_and_reports_truncation(tmp_path):
    db_path = make_db(tmp_path)
    conn = open_readonly(db_path)
    try:
        result = run_query(conn, "SELECT id FROM sessions ORDER BY id", max_rows=2)
    finally:
        conn.close()
    assert result["row_count"] == 2
    assert result["max_rows"] == 2
    assert result["truncated"] is True
    assert result["columns"] == ["id"]
    assert [row["id"] for row in result["rows"]] == ["s0", "s1"]


def test_run_query_reports_no_truncation_when_fewer_rows(tmp_path):
    db_path = make_db(tmp_path)
    conn = open_readonly(db_path)
    try:
        result = run_query(conn, "SELECT id FROM sessions", max_rows=10)
    finally:
        conn.close()
    assert result["row_count"] == 5
    assert result["truncated"] is False


def test_clamp_max_rows_defaults_and_hard_cap():
    assert clamp_max_rows(None) == 200
    assert clamp_max_rows(5) == 5
    assert clamp_max_rows(99999) == 1000
    with pytest.raises(ValueError):
        clamp_max_rows(0)
