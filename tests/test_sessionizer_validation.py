from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from src.sessionizer import validate_database
from src.sessionizer import sessionizer
from src.sessionizer.sessionizer import rebuild, stable_id, write_database


def write_recording(path: Path) -> None:
    lines = [
        {
            "uuid": stable_id("event", 1),
            "msg": "note_on channel=0 note=60 velocity=64 time=0",
            "delta_sec": 0,
            "unix_time": 1_710_000_000,
            "recorder_id": "recorder",
        },
        {
            "uuid": stable_id("event", 2),
            "msg": "note_off channel=0 note=60 velocity=0 time=0",
            "delta_sec": 1.5,
            "unix_time": 1_710_000_001.5,
            "recorder_id": "recorder",
        },
        {
            "uuid": stable_id("event", 3),
            "msg": "note_on channel=0 note=64 velocity=64 time=0",
            "delta_sec": 700,
            "unix_time": 1_710_000_701.5,
            "recorder_id": "recorder",
        },
        {
            "uuid": stable_id("event", 4),
            "msg": "note_off channel=0 note=64 velocity=0 time=0",
            "delta_sec": 2,
            "unix_time": 1_710_000_703.5,
            "recorder_id": "recorder",
        },
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines))


def rebuilt_connection(tmp_path: Path) -> sqlite3.Connection:
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)
    rebuild(input_path, db_path, session_gap_sec=600)
    return sqlite3.connect(db_path)


def candidate_paths(db_path: Path) -> list[Path]:
    return list(db_path.parent.glob(f".{db_path.name}.*.tmp"))


def test_rebuilt_database_passes_validation(tmp_path: Path):
    with rebuilt_connection(tmp_path) as conn:
        validate_database(conn)


def test_rebuild_publishes_valid_database_at_requested_path(tmp_path: Path):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)

    assert rebuild(input_path, db_path, session_gap_sec=600) == (2, 2, 4)
    assert db_path.exists()
    assert candidate_paths(db_path) == []

    with sqlite3.connect(db_path) as conn:
        validate_database(conn)


def test_empty_rebuild_passes_validation(tmp_path: Path):
    input_path = tmp_path / "empty"
    input_path.mkdir()
    db_path = tmp_path / "practice.sqlite3"

    assert rebuild(input_path, db_path, session_gap_sec=600) == (0, 0, 0)

    with sqlite3.connect(db_path) as conn:
        validate_database(conn)


def test_failed_candidate_validation_preserves_published_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)
    rebuild(input_path, db_path, session_gap_sec=600)

    with sqlite3.connect(db_path) as conn:
        prior_counts = conn.execute(
            "SELECT total_sessions, total_notes FROM practice_summary"
        ).fetchone()

    input_path.write_text("")

    def reject_candidate(conn: sqlite3.Connection) -> None:
        raise ValueError("candidate is unhealthy")

    monkeypatch.setattr(sessionizer, "validate_database", reject_candidate)

    with pytest.raises(ValueError, match="candidate is unhealthy"):
        rebuild(input_path, db_path, session_gap_sec=600)

    assert db_path.exists()
    assert candidate_paths(db_path) == []
    with sqlite3.connect(db_path) as conn:
        validate_database(conn)
        assert conn.execute(
            "SELECT total_sessions, total_notes FROM practice_summary"
        ).fetchone() == prior_counts


def test_write_failure_cleans_up_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)

    def fail_write(
        conn: sqlite3.Connection,
        sessions: list[dict],
        notes: list[dict],
        events: list[dict],
    ) -> None:
        raise RuntimeError("write failed")

    monkeypatch.setattr(sessionizer, "write_database", fail_write)

    with pytest.raises(RuntimeError, match="write failed"):
        rebuild(input_path, db_path, session_gap_sec=600)

    assert not db_path.exists()
    assert candidate_paths(db_path) == []


def test_validation_rejects_missing_required_table():
    conn = sqlite3.connect(":memory:")
    write_database(conn, [], [], [])
    conn.execute("DROP TABLE midi_events")

    with pytest.raises(ValueError, match="missing required tables: midi_events"):
        validate_database(conn)


@pytest.mark.parametrize(
    "mutation",
    [
        "DELETE FROM practice_summary",
        """
        CREATE TABLE duplicate_summary AS SELECT * FROM practice_summary;
        DROP TABLE practice_summary;
        ALTER TABLE duplicate_summary RENAME TO practice_summary;
        INSERT INTO practice_summary SELECT * FROM practice_summary;
        """,
    ],
)
def test_validation_rejects_missing_or_duplicate_summary_row(mutation: str):
    conn = sqlite3.connect(":memory:")
    write_database(conn, [], [], [])
    conn.executescript(mutation)

    with pytest.raises(ValueError, match="practice_summary must contain exactly one"):
        validate_database(conn)


def test_validation_rejects_summary_totals_that_do_not_match_base_tables(tmp_path: Path):
    with rebuilt_connection(tmp_path) as conn:
        conn.execute("UPDATE practice_summary SET total_notes = total_notes + 1")

        with pytest.raises(ValueError, match="practice_summary totals"):
            validate_database(conn)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            "UPDATE daily_practice SET note_count = note_count + 1 WHERE has_practice = 1",
            "daily_practice totals",
        ),
        (
            "UPDATE weekly_practice SET note_count = note_count + 1",
            "weekly_practice totals",
        ),
    ],
)
def test_validation_rejects_rollup_aggregate_mismatches(
    tmp_path: Path, mutation: str, message: str
):
    with rebuilt_connection(tmp_path) as conn:
        conn.execute(mutation)

        with pytest.raises(ValueError, match=message):
            validate_database(conn)
