from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.sessionizer.sessionizer import (
    build_rollups,
    rebuild,
    stable_id,
    write_database,
)


EASTERN = ZoneInfo("America/New_York")


def unix_time(year: int, month: int, day: int, hour: int = 12) -> float:
    return datetime(year, month, day, hour, tzinfo=EASTERN).timestamp()


def session(
    session_id: str,
    started_at: float,
    duration_sec: float,
    note_count: int = 0,
    event_count: int = 1,
) -> dict:
    return {
        "id": session_id,
        "started_at": started_at,
        "ended_at": started_at + duration_sec,
        "duration_sec": duration_sec,
        "recorder_id": "recorder",
        "event_count": event_count,
        "note_count": note_count,
        "created_at": "2024-03-07T00:00:00+00:00",
    }


def test_daily_rows_include_zero_practice_days_and_week_start_dates():
    sessions = [
        session("s1", unix_time(2024, 3, 4), 60, note_count=2, event_count=4),
        session("s2", unix_time(2024, 3, 6), 120, note_count=3, event_count=6),
        session("s3", unix_time(2024, 3, 7), 180, note_count=5, event_count=8),
    ]

    daily_rows, _, _ = build_rollups(sessions, today=date(2024, 3, 7))

    assert [row["practice_date"] for row in daily_rows] == [
        "2024-03-04",
        "2024-03-05",
        "2024-03-06",
        "2024-03-07",
    ]
    assert {row["week_start_date"] for row in daily_rows} == {"2024-03-04"}

    zero_day = daily_rows[1]
    assert zero_day["weekday"] == "Tuesday"
    assert zero_day["has_practice"] == 0
    assert zero_day["session_count"] == 0
    assert zero_day["total_session_time_sec"] == 0
    assert zero_day["longest_session_sec"] is None
    assert zero_day["avg_session_sec"] is None
    assert zero_day["first_session_at"] is None
    assert zero_day["last_session_at"] is None


def test_weekly_rows_aggregate_daily_rows_with_seven_day_average():
    sessions = [
        session("s1", unix_time(2024, 3, 4), 60, note_count=2, event_count=4),
        session("s2", unix_time(2024, 3, 6), 120, note_count=3, event_count=6),
        session("s3", unix_time(2024, 3, 7), 180, note_count=5, event_count=8),
    ]

    _, weekly_rows, _ = build_rollups(sessions, today=date(2024, 3, 7))

    assert weekly_rows == [
        {
            "week_start_date": "2024-03-04",
            "week_end_date": "2024-03-10",
            "session_count": 3,
            "practice_days": 3,
            "total_session_time_sec": 360,
            "note_count": 10,
            "event_count": 18,
            "longest_session_sec": 180,
            "avg_session_sec": 120,
            "avg_daily_time_sec": 360 / 7,
        }
    ]


def test_summary_metrics_include_streaks_medians_and_best_day():
    sessions = [
        session("s1", unix_time(2024, 3, 4), 60, note_count=2),
        session("s2", unix_time(2024, 3, 6), 120, note_count=3),
        session("s3", unix_time(2024, 3, 7), 180, note_count=5),
    ]

    _, _, summary = build_rollups(sessions, today=date(2024, 3, 7))

    assert summary["id"] == "summary"
    assert summary["total_days_tracked"] == 4
    assert summary["total_practice_days"] == 3
    assert summary["total_sessions"] == 3
    assert summary["total_notes"] == 10
    assert summary["total_practice_time_sec"] == 360
    assert summary["avg_session_length_sec"] == 120
    assert summary["median_session_length_sec"] == 120
    assert summary["avg_practice_day_time_sec"] == 120
    assert summary["median_practice_day_time_sec"] == 120
    assert summary["current_streak_days"] == 2
    assert summary["longest_streak_days"] == 2
    assert summary["longest_session_sec"] == 180
    assert summary["best_day_date"] == "2024-03-07"
    assert summary["best_day_time_sec"] == 180
    assert summary["last_practice_date"] == "2024-03-07"


def test_current_streak_can_end_yesterday_when_today_has_no_practice():
    sessions = [
        session("s1", unix_time(2024, 3, 5), 60),
        session("s2", unix_time(2024, 3, 6), 60),
    ]

    _, _, summary = build_rollups(sessions, today=date(2024, 3, 7))

    assert summary["current_streak_days"] == 2
    assert summary["longest_streak_days"] == 2


def test_empty_input_writes_empty_rollups_and_zero_summary():
    conn = sqlite3.connect(":memory:")

    write_database(conn, [], [], [])

    assert conn.execute("SELECT COUNT(*) FROM daily_practice").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM weekly_practice").fetchone()[0] == 0
    summary = conn.execute("SELECT * FROM practice_summary").fetchone()
    columns = [column[0] for column in conn.execute("SELECT * FROM practice_summary").description]
    summary = dict(zip(columns, summary))
    assert summary["id"] == "summary"
    assert summary["total_days_tracked"] == 0
    assert summary["total_practice_days"] == 0
    assert summary["total_sessions"] == 0
    assert summary["total_notes"] == 0
    assert summary["total_practice_time_sec"] == 0
    assert summary["avg_session_length_sec"] is None
    assert summary["median_session_length_sec"] is None
    assert summary["avg_practice_day_time_sec"] is None
    assert summary["median_practice_day_time_sec"] is None
    assert summary["current_streak_days"] == 0
    assert summary["longest_streak_days"] == 0
    assert summary["longest_session_sec"] is None
    assert summary["best_day_date"] is None
    assert summary["best_day_time_sec"] is None
    assert summary["last_practice_date"] is None


def test_rebuild_returns_session_note_event_counts(tmp_path: Path):
    input_path = tmp_path / "recording.jsonl"
    start = unix_time(2024, 3, 7)
    end = start + 1.5
    lines = [
        {
            "uuid": stable_id("event", 1),
            "msg": "note_on channel=0 note=60 velocity=64 time=0",
            "delta_sec": 0,
            "unix_time": start,
            "recorder_id": "recorder",
        },
        {
            "uuid": stable_id("event", 2),
            "msg": "note_off channel=0 note=60 velocity=0 time=0",
            "delta_sec": 1.5,
            "unix_time": end,
            "recorder_id": "recorder",
        },
    ]
    input_path.write_text("\n".join(json.dumps(line) for line in lines))

    assert rebuild(input_path, tmp_path / "practice.sqlite3", session_gap_sec=600) == (1, 1, 2)
