from __future__ import annotations

import contextlib
import io
import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.sessionizer import rebuild
from src.sessionizer.sessionizer import init_db, stable_id
from src.tutor.queries import phrase_compare, practice_stats
from src.tutor.tools import main, rebuild_practice_db

EASTERN = ZoneInfo("America/New_York")
REBUILD_ID = "rebuild-test-1"
ANALYSIS_RUN_ID = "analysis-test-1"


def _ts(year, month, day, hour=12, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=EASTERN).timestamp()


def build_analytics_db(tmp_path):
    """Create a small analytics database with Tier A and Tier B rows."""
    db_path = tmp_path / "practice.sqlite3"
    conn = sqlite3.connect(db_path)
    init_db(conn)

    conn.execute(
        """
        INSERT INTO rebuild_status (
            id, rebuild_id, rebuilt_at_utc, input_path, session_gap_sec,
            source_file_count, source_line_count, accepted_event_count,
            skipped_invalid_event_count, first_source_event_at,
            last_source_event_at, session_count, note_count, event_count
        ) VALUES ('current', ?, '2026-09-05T00:00:00+00:00', 'data/sessions', 300.0,
                  1, 10, 10, 0, ?, ?, 1, 3, 10)
        """,
        (REBUILD_ID, _ts(2026, 9, 1), _ts(2026, 9, 4)),
    )
    conn.execute(
        """
        INSERT INTO analysis_runs (
            id, analysis_version, rebuilt_at_utc, source_rebuild_id, params_json
        ) VALUES (?, 'tempo-v1', '2026-09-05T00:00:00+00:00', ?, '{}')
        """,
        (ANALYSIS_RUN_ID, REBUILD_ID),
    )
    conn.execute(
        """
        INSERT INTO sessions (
            id, started_at, ended_at, duration_sec, recorder_id,
            event_count, note_count, created_at
        ) VALUES ('s1', ?, ?, 600.0, 'recorder', 10, 3, '2026-09-05T00:00:00+00:00')
        """,
        (_ts(2026, 9, 1), _ts(2026, 9, 1) + 600),
    )

    _insert_daily(conn, "2026-09-01", "2026-08-31", "Monday", 1, 1, 300.0, 50, 100)
    _insert_daily(conn, "2026-09-02", "2026-08-31", "Tuesday", 0, 0, 0.0, 0, 0)
    _insert_daily(conn, "2026-09-03", "2026-08-31", "Wednesday", 1, 1, 600.0, 70, 140)
    conn.execute(
        """
        INSERT INTO weekly_practice (
            week_start_date, week_end_date, session_count, practice_days,
            total_session_time_sec, note_count, event_count, longest_session_sec,
            avg_session_sec, avg_daily_time_sec
        ) VALUES ('2026-08-31', '2026-09-06', 2, 2, 900.0, 120, 240, 600.0, 450.0, 128.57)
        """
    )
    conn.execute(
        """
        INSERT INTO practice_summary (
            id, total_days_tracked, total_practice_days, total_sessions, total_notes,
            total_practice_time_sec, avg_session_length_sec, median_session_length_sec,
            avg_practice_day_time_sec, median_practice_day_time_sec,
            current_streak_days, longest_streak_days, longest_session_sec,
            best_day_date, best_day_time_sec, last_practice_date
        ) VALUES ('summary', 3, 2, 2, 120, 900.0, 450.0, 450.0, 450.0, 450.0,
                  1, 2, 600.0, '2026-09-03', 600.0, '2026-09-03')
        """
    )
    conn.execute(
        """
        INSERT INTO daily_practice_quality (
            practice_date, analysis_run_id, raw_practice_time_sec,
            active_playing_time_sec, scorable_practice_time_sec,
            phrase_attempt_count, median_tempo_steadiness,
            productive_repetition_count, stuck_repetition_count,
            drill_time_sec, run_time_sec
        ) VALUES ('2026-09-01', ?, 300.0, 250.0, 200.0, 3, 0.6, 0, 0, 0.0, 0.0)
        """,
        (ANALYSIS_RUN_ID,),
    )

    # Fingerprint A: three attempts with tempo windows that improve.
    for index, (offset, steadiness, bpm, hesitation, confidence) in enumerate(
        [
            (0, 0.50, 90.0, 2, 0.70),
            (60, 0.60, 92.0, 1, 0.80),
            (120, 0.80, 95.0, 0, 0.90),
        ]
    ):
        attempt_id = f"pA{index}"
        started = _ts(2026, 9, 1) + offset
        _insert_attempt(
            conn, attempt_id, started, "fp-A", note_count=4, pitch_min=60, pitch_max=67
        )
        _insert_window(
            conn,
            f"{attempt_id}-w",
            attempt_id,
            started,
            steadiness=steadiness,
            bpm=bpm,
            hesitation=hesitation,
            confidence=confidence,
        )

    # Fingerprint B: only two attempts, dropped at the default min_attempts=3.
    for index in range(2):
        _insert_attempt(
            conn,
            f"pB{index}",
            _ts(2026, 9, 2) + index,
            "fp-B",
            note_count=5,
            pitch_min=62,
            pitch_max=69,
        )

    # Fingerprint C: three attempts with no tempo windows.
    for index in range(3):
        _insert_attempt(
            conn,
            f"pC{index}",
            _ts(2026, 9, 4) + index,
            "fp-C",
            note_count=3,
            pitch_min=55,
            pitch_max=60,
        )

    conn.commit()
    conn.close()
    return db_path


def _insert_daily(conn, practice_date, week_start, weekday, has_practice, sessions, time_sec, notes, events):
    conn.execute(
        """
        INSERT INTO daily_practice (
            practice_date, week_start_date, weekday, has_practice, session_count,
            total_session_time_sec, note_count, event_count, longest_session_sec,
            avg_session_sec, first_session_at, last_session_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            practice_date,
            week_start,
            weekday,
            has_practice,
            sessions,
            time_sec,
            notes,
            events,
            time_sec if sessions else None,
            time_sec if sessions else None,
            _ts(2026, 9, 1) if has_practice else None,
            _ts(2026, 9, 1) + time_sec if has_practice else None,
        ),
    )


def _insert_attempt(conn, attempt_id, started, fingerprint, *, note_count, pitch_min, pitch_max):
    conn.execute(
        """
        INSERT INTO phrase_attempts (
            id, session_id, analysis_run_id, started_at, ended_at, duration_sec,
            note_count, pitch_min, pitch_max, inferred_bpm, confidence,
            attempt_fingerprint, attempt_kind,
            excluded_boundary_gap_before_sec, excluded_boundary_gap_after_sec
        ) VALUES (?, 's1', ?, ?, ?, 1.0, ?, ?, ?, 100.0, 0.5, ?, 'unknown', NULL, NULL)
        """,
        (
            attempt_id,
            ANALYSIS_RUN_ID,
            started,
            started + 1.0,
            note_count,
            pitch_min,
            pitch_max,
            fingerprint,
        ),
    )


def _insert_window(conn, window_id, attempt_id, started, *, steadiness, bpm, hesitation, confidence):
    conn.execute(
        """
        INSERT INTO tempo_windows (
            id, phrase_attempt_id, analysis_run_id, started_at, ended_at,
            estimated_bpm, beat_period_sec, steadiness_score, timing_variance,
            normalized_timing_variance, rush_drag_slope, hesitation_count, confidence
        ) VALUES (?, ?, ?, ?, ?, ?, 0.6, ?, 0.01, 0.01, 0.0, ?, ?)
        """,
        (
            window_id,
            attempt_id,
            ANALYSIS_RUN_ID,
            started,
            started + 5.0,
            bpm,
            steadiness,
            hesitation,
            confidence,
        ),
    )


def test_stats_day_defaults_to_most_recent_practiced_day(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = practice_stats(db_path, "day")
    assert result["scope"] == "day"
    assert result["found"] is True
    assert result["practice_date"] == "2026-09-03"
    assert result["evidence_tier"] == "fact"
    assert result["source_rebuild_id"] == REBUILD_ID
    assert result["row"]["note_count"] == 70


def test_stats_day_includes_experimental_quality_slice(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = practice_stats(db_path, "day", since="2026-09-01")
    assert result["practice_date"] == "2026-09-01"
    assert result["quality"]["evidence_tier"] == "experimental"
    assert result["quality"]["provisional"] is True
    assert result["quality"]["phrase_attempt_count"] == 3


def test_stats_week_lifetime_and_trailing(tmp_path):
    db_path = build_analytics_db(tmp_path)

    week = practice_stats(db_path, "week")
    assert week["week_start_date"] == "2026-08-31"
    assert week["row"]["practice_days"] == 2
    assert week["evidence_tier"] == "fact"

    lifetime = practice_stats(db_path, "lifetime")
    assert lifetime["row"]["id"] == "summary"
    assert lifetime["row"]["total_practice_time_sec"] == 900.0

    trailing = practice_stats(
        db_path, "trailing", until="2026-09-03", trailing_days=3
    )
    assert trailing["summary"]["window_start"] == "2026-09-01"
    assert trailing["summary"]["window_end"] == "2026-09-03"
    assert trailing["summary"]["calendar_days"] == 3
    assert trailing["summary"]["practice_days"] == 2
    assert trailing["summary"]["total_session_time_sec"] == 900.0
    assert trailing["summary"]["note_count"] == 120
    assert trailing["summary"]["median_practice_day_time_sec"] == 450.0
    assert trailing["summary"]["median_daily_time_sec"] == 300.0
    assert trailing["streak"]["current_streak_days"] == 1
    assert len(trailing["days"]) == 3


def test_stats_trailing_includes_missing_zero_days(tmp_path):
    db_path = build_analytics_db(tmp_path)
    trailing = practice_stats(
        db_path, "trailing", until="2026-09-06", trailing_days=4
    )
    # 09-04, 09-05, 09-06 are not in daily_practice and must be synthesized.
    dates = [day["practice_date"] for day in trailing["days"]]
    assert dates == ["2026-09-03", "2026-09-04", "2026-09-05", "2026-09-06"]
    assert trailing["days"][1]["has_practice"] == 0


def test_stats_handles_empty_database(tmp_path):
    empty_input = tmp_path / "empty"
    empty_input.mkdir()
    db_path = tmp_path / "practice.sqlite3"
    rebuild(empty_input, db_path, session_gap_sec=300)

    day = practice_stats(db_path, "day")
    assert day["found"] is False
    assert day["row"] is None

    lifetime = practice_stats(db_path, "lifetime")
    assert lifetime["found"] is True
    assert lifetime["row"]["total_practice_days"] == 0

    trailing = practice_stats(
        db_path, "trailing", until="2026-09-03", trailing_days=3
    )
    assert trailing["summary"]["practice_days"] == 0
    assert trailing["summary"]["total_session_time_sec"] == 0.0


def test_stats_rejects_unknown_scope(tmp_path):
    db_path = build_analytics_db(tmp_path)
    with pytest.raises(ValueError):
        practice_stats(db_path, "month")


def test_phrase_compare_groups_and_trends(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = phrase_compare(db_path, min_attempts=3)

    assert result["evidence_tier"] == "experimental"
    assert result["provisional"] is True
    fingerprints = {group["attempt_fingerprint"] for group in result["groups"]}
    assert fingerprints == {"fp-A", "fp-C"}

    group_a = next(g for g in result["groups"] if g["attempt_fingerprint"] == "fp-A")
    assert group_a["attempt_count"] == 3
    assert group_a["trend"] == "improving"
    assert group_a["median_steadiness_first"] == 0.5
    assert group_a["median_steadiness_last"] == 0.7
    assert group_a["steadiness_delta"] == pytest.approx(0.2)
    assert group_a["median_estimated_bpm_first"] == 90.0
    assert group_a["mean_confidence"] == pytest.approx((0.7 + 0.8 + 0.9) / 3)
    assert group_a["evidence_tier"] == "experimental"
    assert group_a["provisional"] is True
    assert group_a["pitch_min"] == 60
    assert group_a["pitch_max"] == 67


def test_phrase_compare_keeps_insufficient_data_group(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = phrase_compare(db_path, min_attempts=3)
    group_c = next(g for g in result["groups"] if g["attempt_fingerprint"] == "fp-C")
    assert group_c["trend"] == "insufficient_data"
    assert group_c["mean_confidence"] == 0.0
    assert group_c["steadiness_delta"] is None
    # Falls back to per-attempt inferred_bpm rather than dropping the group.
    assert group_c["median_estimated_bpm_first"] == 100.0


def test_phrase_compare_min_attempts_and_limit(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = phrase_compare(db_path, min_attempts=2, limit=1)
    assert result["group_count"] == 1
    # Highest attempt_count first; fp-A has 3, fp-C has 3, fp-B has 2.
    assert result["groups"][0]["attempt_count"] == 3


def test_phrase_compare_since_filters_attempts(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = phrase_compare(db_path, since="2026-09-04", min_attempts=3)
    assert [g["attempt_fingerprint"] for g in result["groups"]] == ["fp-C"]


def test_phrase_compare_labels_fingerprint_verbatim(tmp_path):
    db_path = build_analytics_db(tmp_path)
    result = phrase_compare(db_path, min_attempts=3)
    for group in result["groups"]:
        assert group["attempt_fingerprint"] in {"fp-A", "fp-B", "fp-C"}
        assert "mean_confidence" in group


def write_recording(path):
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
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines))


def test_rebuild_practice_db_reports_counts(tmp_path):
    input_dir = tmp_path / "sessions"
    input_dir.mkdir()
    write_recording(input_dir / "recording.jsonl")
    db_path = tmp_path / "practice.sqlite3"

    result = rebuild_practice_db(300, input_path=input_dir, db_path=db_path)
    assert result["ok"] is True
    assert result["sessions"] == 1
    assert result["notes"] == 1
    assert result["events"] == 2
    assert result["db_path"] == str(db_path)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_rebuild_practice_db_preserves_prior_db_on_validation_failure(
    tmp_path, monkeypatch
):
    input_dir = tmp_path / "sessions"
    input_dir.mkdir()
    write_recording(input_dir / "recording.jsonl")
    db_path = tmp_path / "practice.sqlite3"
    rebuild(input_dir, db_path, 300)
    before = db_path.read_bytes()

    def fail_validation(conn):
        raise ValueError("injected validation failure")

    monkeypatch.setattr(
        "src.sessionizer.sessionizer.validate_database", fail_validation
    )

    result = rebuild_practice_db(300, input_path=input_dir, db_path=db_path)
    assert result["ok"] is False
    assert result["error_type"] == "ValueError"
    assert "injected validation failure" in result["error"]
    assert db_path.read_bytes() == before
    assert list(tmp_path.glob(".practice.sqlite3.*.tmp")) == []


def _run_cli(argv):
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def test_cli_query_returns_json(tmp_path):
    db_path = build_analytics_db(tmp_path)
    code, out, err = _run_cli(
        ["query", "--db", str(db_path), "--sql", "SELECT id FROM sessions"]
    )
    assert code == 0
    assert err == ""
    payload = json.loads(out)
    assert payload["columns"] == ["id"]
    assert payload["rows"] == [{"id": "s1"}]


def test_cli_query_rejects_write(tmp_path):
    db_path = build_analytics_db(tmp_path)
    code, out, err = _run_cli(
        ["query", "--db", str(db_path), "--sql", "DELETE FROM sessions"]
    )
    assert code == 1
    assert out == ""
    assert "only SELECT or WITH" in err


def test_cli_stats_and_phrase_compare_return_json(tmp_path):
    db_path = build_analytics_db(tmp_path)
    code, out, _ = _run_cli(["stats", "--db", str(db_path), "--scope", "lifetime"])
    assert code == 0
    assert json.loads(out)["evidence_tier"] == "fact"

    code, out, _ = _run_cli(
        ["phrase-compare", "--db", str(db_path), "--min-attempts", "3"]
    )
    assert code == 0
    assert json.loads(out)["evidence_tier"] == "experimental"
