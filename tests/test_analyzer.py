from __future__ import annotations

from src.analyzer.analyzer import analyze


def note(note_id: str, session_id: str, pitch: int, started_at: float, duration: float = 0.2) -> dict:
    return {
        "id": note_id,
        "session_id": session_id,
        "note": pitch,
        "channel": 0,
        "velocity": 64,
        "started_at": started_at,
        "ended_at": started_at + duration,
        "duration_sec": duration,
        "start_event_uuid": f"{note_id}-on",
        "end_event_uuid": f"{note_id}-off",
    }


def session(session_id: str, started_at: float, ended_at: float) -> dict:
    return {
        "id": session_id,
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_sec": ended_at - started_at,
        "recorder_id": "recorder",
        "event_count": 0,
        "note_count": 0,
        "created_at": "2024-03-07T00:00:00+00:00",
    }


def daily_row(started_at: float, ended_at: float, duration: float) -> dict:
    return {
        "practice_date": "2024-03-07",
        "week_start_date": "2024-03-04",
        "weekday": "Thursday",
        "has_practice": 1,
        "session_count": 1,
        "total_session_time_sec": duration,
        "note_count": 0,
        "event_count": 0,
        "longest_session_sec": duration,
        "avg_session_sec": duration,
        "first_session_at": started_at,
        "last_session_at": ended_at,
    }


def analyze_onsets(onsets: list[float]):
    notes = [note(f"n{index}", "s1", 60 + index, onset) for index, onset in enumerate(onsets)]
    return analyze(
        notes,
        [session("s1", onsets[0], onsets[-1] + 0.2)],
        [daily_row(onsets[0], onsets[-1] + 0.2, onsets[-1] + 0.2 - onsets[0])],
        "rebuild-1",
    )


def test_large_irregular_gap_creates_phrase_boundary():
    _, phrases, windows, _ = analyze_onsets([0, 0.5, 1.0, 1.5, 7.2, 7.7, 8.2, 8.7, 9.2])

    assert len(phrases) == 2
    assert phrases[0]["excluded_boundary_gap_after_sec"] == 5.7
    assert phrases[1]["excluded_boundary_gap_before_sec"] == 5.7
    assert all(window["phrase_attempt_id"] in {phrase["id"] for phrase in phrases} for window in windows)


def test_integer_multiple_rest_stays_inside_phrase():
    _, phrases, _, _ = analyze_onsets([0, 0.5, 1.0, 1.5, 3.5, 4.0, 4.5, 5.0])

    assert len(phrases) == 1
    assert phrases[0]["excluded_boundary_gap_after_sec"] is None


def test_stable_pulse_scores_higher_than_unstable_pulse():
    _, _, stable_windows, _ = analyze_onsets([0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5])
    _, _, unstable_windows, _ = analyze_onsets([0, 0.5, 1.1, 1.45, 2.2, 2.55, 3.35, 3.7])

    assert stable_windows[0]["steadiness_score"] > unstable_windows[0]["steadiness_score"]
    assert stable_windows[0]["normalized_timing_variance"] < unstable_windows[0]["normalized_timing_variance"]


def test_daily_quality_tracks_active_and_scorable_time():
    _, phrases, windows, daily_quality = analyze_onsets([0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5])

    assert len(phrases) == 1
    assert len(windows) == 1
    assert daily_quality[0]["phrase_attempt_count"] == 1
    assert daily_quality[0]["active_playing_time_sec"] == phrases[0]["duration_sec"]
    assert daily_quality[0]["scorable_practice_time_sec"] == phrases[0]["duration_sec"]
