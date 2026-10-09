"""Derived, read-only queries for the piano tutor.

Two families of tools live here:

* :func:`practice_stats` reads the Tier A rollup tables
  (``daily_practice``, ``weekly_practice``, ``practice_summary``) and labels the
  result as a fact. Any ``daily_practice_quality`` slice is labeled
  ``experimental`` because that table is under review.
* :func:`phrase_compare` reads the Tier B tables (``phrase_attempts``,
  ``tempo_windows``) and always labels its output ``experimental`` and
  ``provisional`` with an explicit confidence value.

Nothing here writes to the database; every connection is opened read-only.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from .db import connect_readonly

EASTERN = ZoneInfo("America/New_York")

FACT = "fact"
EXPERIMENTAL = "experimental"

STEADINESS_EPSILON = 0.02

_STAT_SCOPES = ("day", "week", "lifetime", "trailing")


def _utc_iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(float(timestamp), tz=timezone.utc).isoformat()


def _source_rebuild_id(conn) -> str | None:
    row = conn.execute(
        "SELECT rebuild_id FROM rebuild_status WHERE id = 'current'"
    ).fetchone()
    return row[0] if row else None


def _parse_iso_date(value: str | None, *, field: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO date (YYYY-MM-DD): {value!r}") from error


def _quality_for_date(conn, practice_date: str | None) -> dict[str, Any] | None:
    if practice_date is None:
        return None
    row = conn.execute(
        """
        SELECT *
        FROM daily_practice_quality
        WHERE practice_date = ?
        ORDER BY analysis_run_id
        LIMIT 1
        """,
        (practice_date,),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["evidence_tier"] = EXPERIMENTAL
    result["provisional"] = True
    return result


def _median_or_none(values: Iterable[float]) -> float | None:
    values = list(values)
    return median(values) if values else None


def _stats_day(conn, since: str | None, until: str | None, rebuild_id: str | None) -> dict:
    target = since or until
    if target is not None:
        _parse_iso_date(target, field="since/until")
        row = conn.execute(
            "SELECT * FROM daily_practice WHERE practice_date = ?", (target,)
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT * FROM daily_practice
            WHERE has_practice = 1
            ORDER BY practice_date DESC
            LIMIT 1
            """
        ).fetchone()
    practice_date = row["practice_date"] if row is not None else None
    return {
        "scope": "day",
        "found": row is not None,
        "practice_date": practice_date,
        "evidence_tier": FACT,
        "source_rebuild_id": rebuild_id,
        "row": dict(row) if row is not None else None,
        "quality": _quality_for_date(conn, practice_date),
    }


def _stats_week(conn, since: str | None, until: str | None, rebuild_id: str | None) -> dict:
    anchor = since or until
    if anchor is not None:
        _parse_iso_date(anchor, field="since/until")
        row = conn.execute(
            """
            SELECT * FROM weekly_practice
            WHERE week_start_date <= ?
            ORDER BY week_start_date DESC
            LIMIT 1
            """,
            (anchor,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM weekly_practice ORDER BY week_start_date DESC LIMIT 1"
        ).fetchone()
    return {
        "scope": "week",
        "found": row is not None,
        "week_start_date": row["week_start_date"] if row is not None else None,
        "evidence_tier": FACT,
        "source_rebuild_id": rebuild_id,
        "row": dict(row) if row is not None else None,
    }


def _stats_lifetime(conn, rebuild_id: str | None) -> dict:
    row = conn.execute(
        "SELECT * FROM practice_summary WHERE id = 'summary'"
    ).fetchone()
    return {
        "scope": "lifetime",
        "found": row is not None,
        "evidence_tier": FACT,
        "source_rebuild_id": rebuild_id,
        "row": dict(row) if row is not None else None,
    }


def _stats_trailing(
    conn,
    until: str | None,
    trailing_days: int,
    rebuild_id: str | None,
) -> dict:
    if trailing_days < 1:
        raise ValueError("trailing_days must be at least 1")
    anchor = _parse_iso_date(until, field="until") or datetime.now(EASTERN).date()
    start = anchor - timedelta(days=trailing_days - 1)

    rows = conn.execute(
        """
        SELECT * FROM daily_practice
        WHERE practice_date BETWEEN ? AND ?
        ORDER BY practice_date
        """,
        (start.isoformat(), anchor.isoformat()),
    ).fetchall()
    by_date = {row["practice_date"]: dict(row) for row in rows}

    days: list[dict[str, Any]] = []
    for offset in range(trailing_days):
        current = (start + timedelta(days=offset)).isoformat()
        if current in by_date:
            days.append(by_date[current])
        else:
            days.append(
                {
                    "practice_date": current,
                    "has_practice": 0,
                    "session_count": 0,
                    "total_session_time_sec": 0.0,
                    "note_count": 0,
                    "event_count": 0,
                    "longest_session_sec": None,
                    "avg_session_sec": None,
                    "first_session_at": None,
                    "last_session_at": None,
                }
            )

    daily_times = [float(day["total_session_time_sec"]) for day in days]
    practice_days = [day for day in days if day["has_practice"]]
    practice_times = [float(day["total_session_time_sec"]) for day in practice_days]

    summary = {
        "window_start": start.isoformat(),
        "window_end": anchor.isoformat(),
        "trailing_days": trailing_days,
        "calendar_days": trailing_days,
        "practice_days": len(practice_days),
        "session_count": sum(int(day["session_count"]) for day in days),
        "total_session_time_sec": sum(daily_times),
        "median_daily_time_sec": _median_or_none(daily_times),
        "median_practice_day_time_sec": _median_or_none(practice_times),
        "note_count": sum(int(day["note_count"]) for day in days),
        "event_count": sum(int(day["event_count"]) for day in days),
    }

    streak_row = conn.execute(
        """
        SELECT current_streak_days, longest_streak_days, last_practice_date
        FROM practice_summary
        WHERE id = 'summary'
        """
    ).fetchone()
    streak = dict(streak_row) if streak_row is not None else None

    return {
        "scope": "trailing",
        "found": bool(practice_days),
        "evidence_tier": FACT,
        "source_rebuild_id": rebuild_id,
        "summary": summary,
        "streak": streak,
        "days": days,
    }


def practice_stats(
    db_path: Path,
    scope: str,
    *,
    since: str | None = None,
    until: str | None = None,
    trailing_days: int = 14,
) -> dict[str, Any]:
    """Return Tier A rollup facts for one of four scopes.

    Scopes: ``day`` (default: most recent practiced day), ``week`` (default:
    latest week), ``lifetime`` (the ``practice_summary`` singleton), and
    ``trailing`` (a live window of ``trailing_days`` days, zero days included).
    """
    if scope not in _STAT_SCOPES:
        raise ValueError(
            f"scope must be one of {', '.join(_STAT_SCOPES)}; got {scope!r}"
        )
    with connect_readonly(db_path) as conn:
        rebuild_id = _source_rebuild_id(conn)
        if scope == "day":
            return _stats_day(conn, since, until, rebuild_id)
        if scope == "week":
            return _stats_week(conn, since, until, rebuild_id)
        if scope == "lifetime":
            return _stats_lifetime(conn, rebuild_id)
        return _stats_trailing(conn, until, trailing_days, rebuild_id)


def _halves(values: Sequence[Any]) -> tuple[list[Any], list[Any]]:
    """Split a sequence into first/last halves, duplicating a single element."""
    count = len(values)
    if count == 0:
        return [], []
    if count == 1:
        return list(values), list(values)
    midpoint = count // 2
    return list(values[:midpoint]), list(values[midpoint:])


def _trend(steadiness_delta: float | None, hesitation_delta: float | None) -> str:
    if steadiness_delta is None:
        return "insufficient_data"
    if steadiness_delta > STEADINESS_EPSILON:
        return "improving"
    if steadiness_delta < -STEADINESS_EPSILON:
        return "regressing"
    if hesitation_delta is not None and hesitation_delta < 0:
        return "improving"
    if hesitation_delta is not None and hesitation_delta > 0:
        return "regressing"
    return "flat"


def phrase_compare(
    db_path: Path,
    *,
    since: str | None = None,
    min_attempts: int = 3,
    limit: int = 20,
) -> dict[str, Any]:
    """Compare repeated phrase-attempt fingerprints and their steadiness trend.

    This is a Tier B tool. Every group is returned with ``evidence_tier:
    "experimental"`` and ``provisional: true``; ``mean_confidence`` is always
    present. Groups without ``tempo_windows`` rows are kept with
    ``trend = "insufficient_data"`` and ``mean_confidence = 0``.
    """
    if min_attempts < 1:
        raise ValueError("min_attempts must be at least 1")
    if limit < 1:
        raise ValueError("limit must be at least 1")
    since_date = _parse_iso_date(since, field="since")

    with connect_readonly(db_path) as conn:
        attempt_sql = """
            SELECT
                pa.id,
                pa.session_id,
                pa.analysis_run_id,
                pa.started_at,
                pa.ended_at,
                pa.note_count,
                pa.pitch_min,
                pa.pitch_max,
                pa.inferred_bpm,
                pa.confidence,
                pa.attempt_fingerprint
            FROM phrase_attempts AS pa
        """
        params: list[Any] = []
        if since_date is not None:
            start_ts = datetime.combine(
                since_date, datetime.min.time(), tzinfo=EASTERN
            ).timestamp()
            attempt_sql += " WHERE pa.started_at >= ?"
            params.append(start_ts)
        attempt_sql += " ORDER BY pa.started_at, pa.id"
        attempt_rows = conn.execute(attempt_sql, params).fetchall()

        window_sql = """
            SELECT
                tw.phrase_attempt_id,
                tw.started_at,
                tw.estimated_bpm,
                tw.steadiness_score,
                tw.hesitation_count,
                tw.confidence
            FROM tempo_windows AS tw
            JOIN phrase_attempts AS pa ON pa.id = tw.phrase_attempt_id
        """
        window_params: list[Any] = []
        if since_date is not None:
            window_sql += " WHERE pa.started_at >= ?"
            window_params.append(params[0])
        window_sql += " ORDER BY tw.started_at, tw.id"
        window_rows = conn.execute(window_sql, window_params).fetchall()

    windows_by_attempt: dict[str, list[dict[str, Any]]] = {}
    for row in window_rows:
        windows_by_attempt.setdefault(row["phrase_attempt_id"], []).append(dict(row))

    groups_by_fingerprint: dict[str, list[dict[str, Any]]] = {}
    for row in attempt_rows:
        groups_by_fingerprint.setdefault(row["attempt_fingerprint"], []).append(
            dict(row)
        )

    groups: list[dict[str, Any]] = []
    for fingerprint, attempts in groups_by_fingerprint.items():
        if len(attempts) < min_attempts:
            continue
        attempts.sort(key=lambda item: (item["started_at"], item["id"]))

        group_windows = [
            window
            for attempt in attempts
            for window in windows_by_attempt.get(attempt["id"], [])
        ]
        group_windows.sort(key=lambda item: item["started_at"])

        result: dict[str, Any] = {
            "attempt_fingerprint": fingerprint,
            "attempt_count": len(attempts),
            "first_started_at": _utc_iso(attempts[0]["started_at"]),
            "last_started_at": _utc_iso(attempts[-1]["started_at"]),
            "note_count": int(attempts[0]["note_count"]),
            "pitch_min": min(int(item["pitch_min"]) for item in attempts),
            "pitch_max": max(int(item["pitch_max"]) for item in attempts),
            "evidence_tier": EXPERIMENTAL,
            "provisional": True,
        }

        if group_windows:
            first_windows, last_windows = _halves(group_windows)
            first_steadiness = _median_or_none(
                window["steadiness_score"] for window in first_windows
            )
            last_steadiness = _median_or_none(
                window["steadiness_score"] for window in last_windows
            )
            first_hesitation = _median_or_none(
                window["hesitation_count"] for window in first_windows
            )
            last_hesitation = _median_or_none(
                window["hesitation_count"] for window in last_windows
            )
            steadiness_delta = (
                last_steadiness - first_steadiness
                if first_steadiness is not None and last_steadiness is not None
                else None
            )
            hesitation_delta = (
                last_hesitation - first_hesitation
                if first_hesitation is not None and last_hesitation is not None
                else None
            )
            result.update(
                {
                    "median_steadiness_first": first_steadiness,
                    "median_steadiness_last": last_steadiness,
                    "steadiness_delta": steadiness_delta,
                    "median_estimated_bpm_first": _median_or_none(
                        window["estimated_bpm"] for window in first_windows
                    ),
                    "median_estimated_bpm_last": _median_or_none(
                        window["estimated_bpm"] for window in last_windows
                    ),
                    "hesitation_delta": hesitation_delta,
                    "mean_confidence": sum(
                        float(window["confidence"]) for window in group_windows
                    )
                    / len(group_windows),
                    "trend": _trend(steadiness_delta, hesitation_delta),
                }
            )
        else:
            first_attempts, last_attempts = _halves(attempts)
            result.update(
                {
                    "median_steadiness_first": None,
                    "median_steadiness_last": None,
                    "steadiness_delta": None,
                    "median_estimated_bpm_first": _median_or_none(
                        item["inferred_bpm"]
                        for item in first_attempts
                        if item["inferred_bpm"] is not None
                    ),
                    "median_estimated_bpm_last": _median_or_none(
                        item["inferred_bpm"]
                        for item in last_attempts
                        if item["inferred_bpm"] is not None
                    ),
                    "hesitation_delta": None,
                    "mean_confidence": 0.0,
                    "trend": "insufficient_data",
                }
            )

        groups.append(result)

    groups.sort(
        key=lambda item: (
            -item["attempt_count"],
            -abs(item["steadiness_delta"] or 0.0),
            item["attempt_fingerprint"],
        )
    )
    groups = groups[:limit]

    return {
        "tool": "phrase_compare",
        "evidence_tier": EXPERIMENTAL,
        "provisional": True,
        "since": since_date.isoformat() if since_date else None,
        "min_attempts": min_attempts,
        "limit": limit,
        "group_count": len(groups),
        "groups": groups,
    }
