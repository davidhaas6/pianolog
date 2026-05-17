from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from statistics import median

ANALYSIS_VERSION = "tempo-v1"

DEFAULT_PARAMS = {
    "onset_group_window_sec": 0.06,
    "break_gap_floor_sec": 2.0,
    "break_gap_pulse_multiple": 2.5,
    "rest_multiple_limit": 4,
    "rest_tolerance": 0.18,
    "window_onset_count": 8,
    "min_window_onset_count": 5,
}


def _stable_id(*parts: object) -> str:
    text = ":".join(str(part) for part in parts)
    return hashlib.sha1(text.encode()).hexdigest()


def _group_onsets(notes: list[dict], window_sec: float) -> list[dict]:
    groups: list[dict] = []
    for note in sorted(notes, key=lambda row: (row["started_at"], row["note"], row["id"])):
        started_at = float(note["started_at"])
        if groups and started_at - groups[-1]["started_at"] <= window_sec:
            groups[-1]["notes"].append(note)
            continue
        groups.append({"started_at": started_at, "notes": [note]})
    return groups


def _nearby_pulse(gaps: list[float], index: int) -> float | None:
    nearby = [
        gap
        for gap in gaps[max(0, index - 4) : index]
        + gaps[index + 1 : index + 5]
        if 0.05 <= gap <= 2.0
    ]
    return median(nearby) if nearby else None


def _looks_like_rest(gap: float, pulse: float | None, next_gap: float | None, params: dict) -> bool:
    if pulse is None or pulse <= 0:
        return False
    multiple = round(gap / pulse)
    if not 2 <= multiple <= params["rest_multiple_limit"]:
        return False
    close_to_grid = abs(gap - multiple * pulse) / pulse <= params["rest_tolerance"]
    resumes_in_phase = next_gap is None or abs(next_gap - pulse) / pulse <= 0.35
    return close_to_grid and resumes_in_phase


def _phrase_slices(onsets: list[dict], params: dict) -> list[tuple[int, int, float | None, float | None]]:
    if not onsets:
        return []
    gaps = [
        float(onsets[index + 1]["started_at"] - onsets[index]["started_at"])
        for index in range(len(onsets) - 1)
    ]
    boundaries: list[tuple[int, float]] = []
    for index, gap in enumerate(gaps):
        pulse = _nearby_pulse(gaps, index)
        next_gap = gaps[index + 1] if index + 1 < len(gaps) else None
        threshold = max(
            params["break_gap_floor_sec"],
            (pulse or 0) * params["break_gap_pulse_multiple"],
        )
        if gap > threshold and not _looks_like_rest(gap, pulse, next_gap, params):
            boundaries.append((index + 1, gap))

    starts = [0] + [index for index, _ in boundaries]
    ends = [index for index, _ in boundaries] + [len(onsets)]
    boundary_gaps = {index: gap for index, gap in boundaries}
    slices = []
    for start, end in zip(starts, ends):
        before = boundary_gaps.get(start)
        after = boundary_gaps.get(end)
        slices.append((start, end, before, after))
    return slices


def _fingerprint(notes: list[dict]) -> str:
    pitches = [int(note["note"]) for note in notes[:12]]
    if not pitches:
        return _stable_id("empty")
    root = pitches[0]
    intervals = ",".join(str(pitch - root) for pitch in pitches)
    return _stable_id("attempt", intervals, len(notes))


def _window_metrics(onsets: list[float]) -> dict | None:
    if len(onsets) < DEFAULT_PARAMS["min_window_onset_count"]:
        return None
    gaps = [right - left for left, right in zip(onsets, onsets[1:]) if right > left]
    if len(gaps) < DEFAULT_PARAMS["min_window_onset_count"] - 1:
        return None
    beat_period = median(gaps)
    if beat_period <= 0:
        return None
    residuals = []
    normalized = []
    hesitation_count = 0
    for gap in gaps:
        multiple = max(1, round(gap / beat_period))
        expected = multiple * beat_period
        residual = gap - expected
        residuals.append(residual)
        normalized.append(residual / beat_period)
        if gap > 1.5 * beat_period and abs(residual) / beat_period > 0.2:
            hesitation_count += 1
    timing_variance = sum(value * value for value in residuals) / len(residuals)
    normalized_variance = sum(value * value for value in normalized) / len(normalized)
    x_mean = (len(normalized) - 1) / 2
    denominator = sum((index - x_mean) ** 2 for index in range(len(normalized)))
    slope = (
        sum((index - x_mean) * value for index, value in enumerate(normalized)) / denominator
        if denominator
        else 0.0
    )
    steadiness = max(0.0, min(1.0, 1.0 / (1.0 + 12 * normalized_variance + hesitation_count)))
    confidence = max(0.0, min(1.0, len(gaps) / 7))
    return {
        "estimated_bpm": 60 / beat_period,
        "beat_period_sec": beat_period,
        "steadiness_score": steadiness,
        "timing_variance": timing_variance,
        "normalized_timing_variance": normalized_variance,
        "rush_drag_slope": slope,
        "hesitation_count": hesitation_count,
        "confidence": confidence,
    }


def analyze(
    notes: list[dict],
    sessions: list[dict],
    daily_rows: list[dict],
    source_rebuild_id: str,
    params: dict | None = None,
) -> tuple[dict, list[dict], list[dict], list[dict]]:
    params = {**DEFAULT_PARAMS, **(params or {})}
    analysis_run = {
        "id": _stable_id("analysis-run", source_rebuild_id, ANALYSIS_VERSION),
        "analysis_version": ANALYSIS_VERSION,
        "rebuilt_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_rebuild_id": source_rebuild_id,
        "params_json": json.dumps(params, sort_keys=True),
    }

    notes_by_session: dict[str, list[dict]] = defaultdict(list)
    for note in notes:
        notes_by_session[note["session_id"]].append(note)

    phrase_attempts: list[dict] = []
    tempo_windows: list[dict] = []
    for session in sessions:
        session_notes = notes_by_session.get(session["id"], [])
        onsets = _group_onsets(session_notes, params["onset_group_window_sec"])
        for start, end, gap_before, gap_after in _phrase_slices(onsets, params):
            phrase_onsets = onsets[start:end]
            phrase_notes = [
                note
                for onset in phrase_onsets
                for note in onset["notes"]
            ]
            if not phrase_notes:
                continue
            onset_times = [float(onset["started_at"]) for onset in phrase_onsets]
            started_at = onset_times[0]
            ended_at = max(
                float(note["ended_at"]) if note["ended_at"] is not None else float(note["started_at"])
                for note in phrase_notes
            )
            full_metrics = _window_metrics(onset_times)
            phrase_id = _stable_id("phrase", analysis_run["id"], session["id"], started_at, ended_at)
            phrase_attempts.append(
                {
                    "id": phrase_id,
                    "session_id": session["id"],
                    "analysis_run_id": analysis_run["id"],
                    "started_at": started_at,
                    "ended_at": ended_at,
                    "duration_sec": max(0.0, ended_at - started_at),
                    "note_count": len(phrase_notes),
                    "pitch_min": min(int(note["note"]) for note in phrase_notes),
                    "pitch_max": max(int(note["note"]) for note in phrase_notes),
                    "inferred_bpm": full_metrics["estimated_bpm"] if full_metrics else None,
                    "confidence": full_metrics["confidence"] if full_metrics else 0.0,
                    "attempt_fingerprint": _fingerprint(phrase_notes),
                    "attempt_kind": "unknown",
                    "excluded_boundary_gap_before_sec": gap_before,
                    "excluded_boundary_gap_after_sec": gap_after,
                }
            )
            window_size = params["window_onset_count"]
            if len(onset_times) < params["min_window_onset_count"]:
                continue
            starts = (
                range(0, len(onset_times) - window_size + 1)
                if len(onset_times) >= window_size
                else [0]
            )
            for window_start in starts:
                window_onsets = onset_times[window_start : window_start + window_size]
                metrics = _window_metrics(window_onsets)
                if not metrics:
                    continue
                tempo_windows.append(
                    {
                        "id": _stable_id("window", phrase_id, window_start),
                        "phrase_attempt_id": phrase_id,
                        "analysis_run_id": analysis_run["id"],
                        "started_at": window_onsets[0],
                        "ended_at": window_onsets[-1],
                        **metrics,
                    }
                )

    windows_by_phrase: dict[str, list[dict]] = defaultdict(list)
    for window in tempo_windows:
        windows_by_phrase[window["phrase_attempt_id"]].append(window)
    phrases_by_date: dict[str, list[dict]] = defaultdict(list)
    for phrase in phrase_attempts:
        # Daily rows already encode the repository's calendar policy.
        matching_date = next(
            (
                row["practice_date"]
                for row in daily_rows
                if row["first_session_at"] is not None
                and float(row["first_session_at"]) <= phrase["started_at"] <= float(row["last_session_at"])
            ),
            None,
        )
        if matching_date:
            phrases_by_date[matching_date].append(phrase)

    daily_quality = []
    for row in daily_rows:
        phrases = phrases_by_date.get(row["practice_date"], [])
        phrase_windows = [
            window
            for phrase in phrases
            for window in windows_by_phrase.get(phrase["id"], [])
        ]
        scores = [window["steadiness_score"] for window in phrase_windows]
        scorable_phrase_ids = {window["phrase_attempt_id"] for window in phrase_windows}
        daily_quality.append(
            {
                "practice_date": row["practice_date"],
                "analysis_run_id": analysis_run["id"],
                "raw_practice_time_sec": row["total_session_time_sec"],
                "active_playing_time_sec": sum(phrase["duration_sec"] for phrase in phrases),
                "scorable_practice_time_sec": sum(
                    phrase["duration_sec"] for phrase in phrases if phrase["id"] in scorable_phrase_ids
                ),
                "phrase_attempt_count": len(phrases),
                "median_tempo_steadiness": median(scores) if scores else None,
                "productive_repetition_count": 0,
                "stuck_repetition_count": 0,
                "drill_time_sec": 0.0,
                "run_time_sec": 0.0,
            }
        )
    return analysis_run, phrase_attempts, tempo_windows, daily_quality
