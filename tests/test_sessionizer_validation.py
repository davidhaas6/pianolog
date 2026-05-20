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
        status = conn.execute(
            """
            SELECT
                id,
                source_file_count,
                source_line_count,
                accepted_event_count,
                skipped_invalid_event_count,
                session_count,
                note_count,
                event_count
            FROM rebuild_status
            """
        ).fetchone()
        assert status == ("current", 1, 4, 4, 0, 2, 2, 4)
        assert conn.execute("SELECT COUNT(*) FROM rebuild_sources").fetchone()[0] == 1


def test_empty_rebuild_passes_validation(tmp_path: Path):
    input_path = tmp_path / "empty"
    input_path.mkdir()
    db_path = tmp_path / "practice.sqlite3"

    assert rebuild(input_path, db_path, session_gap_sec=600) == (0, 0, 0)

    with sqlite3.connect(db_path) as conn:
        validate_database(conn)
        assert conn.execute(
            """
            SELECT source_file_count, source_line_count, accepted_event_count,
                   skipped_invalid_event_count, first_source_event_at, last_source_event_at
            FROM rebuild_status
            """
        ).fetchone() == (0, 0, 0, 0, None, None)
        assert conn.execute("SELECT COUNT(*) FROM rebuild_sources").fetchone()[0] == 0


def test_rebuild_metadata_counts_attempted_non_empty_rows(tmp_path: Path):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    valid_line = json.dumps(
        {
            "uuid": stable_id("event", 1),
            "msg": "note_on channel=0 note=60 velocity=64 time=0",
            "delta_sec": 0,
            "unix_time": 1_710_000_000,
            "recorder_id": "recorder",
        }
    )
    input_path.write_text(f"\n{valid_line}\nnot-json\n\n")

    assert rebuild(input_path, db_path, session_gap_sec=600) == (1, 1, 1)

    with sqlite3.connect(db_path) as conn:
        assert conn.execute(
            """
            SELECT source_line_count, accepted_event_count, skipped_invalid_event_count
            FROM rebuild_status
            """
        ).fetchone() == (2, 1, 1)
        assert conn.execute(
            """
            SELECT source_line_count, accepted_event_count, skipped_invalid_event_count
            FROM rebuild_sources
            """
        ).fetchone() == (2, 1, 1)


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


def test_rebuild_refreshes_existing_live_readers(tmp_path: Path):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)
    rebuild(input_path, db_path, session_gap_sec=600)

    with sqlite3.connect(db_path) as live_reader:
        assert live_reader.execute(
            "SELECT total_notes FROM practice_summary"
        ).fetchone() == (2,)

        input_path.write_text("")
        rebuild(input_path, db_path, session_gap_sec=600)

        assert live_reader.execute(
            "SELECT total_notes FROM practice_summary"
        ).fetchone() == (0,)

    assert candidate_paths(db_path) == []


def test_write_failure_cleans_up_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    input_path = tmp_path / "recording.jsonl"
    db_path = tmp_path / "practice.sqlite3"
    write_recording(input_path)

    def fail_write(
        conn: sqlite3.Connection,
        sessions: list[dict],
        notes: list[dict],
        events: list[dict],
        rebuild_status: dict,
        source_metadata: list,
    ) -> None:
        raise RuntimeError("write failed")

    monkeypatch.setattr(sessionizer, "write_database", fail_write)

    with pytest.raises(RuntimeError, match="write failed"):
        rebuild(input_path, db_path, session_gap_sec=600)

    assert not db_path.exists()
    assert candidate_paths(db_path) == []


@pytest.mark.parametrize(
    "table",
    ["midi_events", "rebuild_sources", "analysis_runs", "phrase_attempts", "tempo_windows"],
)
def test_validation_rejects_missing_required_table(table: str):
    conn = sqlite3.connect(":memory:")
    write_database(conn, [], [], [])
    conn.execute(f"DROP TABLE {table}")

    with pytest.raises(ValueError, match=f"missing required tables: {table}"):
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


def test_rebuild_writes_analysis_artifacts(tmp_path: Path):
    with rebuilt_connection(tmp_path) as conn:
        rebuild_id = conn.execute("SELECT rebuild_id FROM rebuild_status").fetchone()[0]
        assert conn.execute(
            "SELECT source_rebuild_id FROM analysis_runs"
        ).fetchone() == (rebuild_id,)
        assert conn.execute("SELECT COUNT(*) FROM phrase_attempts").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM daily_practice_quality").fetchone()[0] >= 1


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ("DELETE FROM rebuild_status", "rebuild_status must contain exactly one"),
        (
            "UPDATE rebuild_status SET source_line_count = source_line_count + 1",
            "rebuild_status source line totals",
        ),
        (
            "UPDATE rebuild_status SET accepted_event_count = accepted_event_count + 1",
            "rebuild_status source line totals",
        ),
        (
            "UPDATE rebuild_sources SET skipped_invalid_event_count = skipped_invalid_event_count + 1",
            "rebuild_sources totals",
        ),
        (
            "UPDATE rebuild_status SET event_count = event_count + 1",
            "rebuild_status totals",
        ),
    ],
)
def test_validation_rejects_rebuild_metadata_mismatches(
    tmp_path: Path, mutation: str, message: str
):
    with rebuilt_connection(tmp_path) as conn:
        conn.execute(mutation)

        with pytest.raises(ValueError, match=message):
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
        (
            """
            UPDATE daily_practice SET event_count = event_count + 1 WHERE has_practice = 1;
            UPDATE weekly_practice SET event_count = event_count + 1;
            """,
            "daily_practice totals",
        ),
    ],
)
def test_validation_rejects_rollup_aggregate_mismatches(
    tmp_path: Path, mutation: str, message: str
):
    with rebuilt_connection(tmp_path) as conn:
        conn.executescript(mutation)

        with pytest.raises(ValueError, match=message):
            validate_database(conn)
