from __future__ import annotations

import argparse
import json
import logging
import math
import signal
import sqlite3
import sys
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Iterable
from zoneinfo import ZoneInfo

import mido

try:
    import constants
except ModuleNotFoundError:
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    import constants

try:
    from src.analyzer import analyze
except ModuleNotFoundError:
    sys.path.append(str(Path(__file__).resolve().parents[2]))
    from src.analyzer import analyze

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = (constants.PROJECT_ROOT / "data" / "practice.sqlite3").resolve()
DEFAULT_SESSION_GAP_SEC = 5 * 60
EASTERN = ZoneInfo("America/New_York")
REQUIRED_TABLES = {
    "sessions",
    "notes",
    "midi_events",
    "daily_practice",
    "weekly_practice",
    "practice_summary",
    "rebuild_status",
    "rebuild_sources",
    "analysis_runs",
    "phrase_attempts",
    "tempo_windows",
    "daily_practice_quality",
}


@dataclass(frozen=True)
class RecordedEvent:
    uuid: str
    msg: mido.Message
    delta_sec: float
    unix_time: float
    recorder_id: str | None
    source_file: str
    source_line: int
    raw_json: str

    @classmethod
    def from_json_line(cls, line: str, source_file: Path, source_line: int):
        data = json.loads(line)
        raw_uuid = data.get("uuid")
        event_uuid = raw_uuid or stable_id(source_file, source_line, line)
        return cls(
            uuid=event_uuid,
            msg=mido.Message.from_str(data["msg"]),
            delta_sec=float(data.get("delta_sec", 0)),
            unix_time=float(data["unix_time"]),
            recorder_id=data.get("recorder_id"),
            source_file=str(source_file),
            source_line=source_line,
            raw_json=line,
        )


@dataclass
class SourceMetadata:
    source_file: str
    source_line_count: int = 0
    accepted_event_count: int = 0
    skipped_invalid_event_count: int = 0
    first_event_at: float | None = None
    last_event_at: float | None = None

    def record_event(self, event: RecordedEvent) -> None:
        self.accepted_event_count += 1
        self.first_event_at = (
            event.unix_time
            if self.first_event_at is None
            else min(self.first_event_at, event.unix_time)
        )
        self.last_event_at = (
            event.unix_time
            if self.last_event_at is None
            else max(self.last_event_at, event.unix_time)
        )

    def as_row(self) -> dict:
        return {
            "source_file": self.source_file,
            "source_line_count": self.source_line_count,
            "accepted_event_count": self.accepted_event_count,
            "skipped_invalid_event_count": self.skipped_invalid_event_count,
            "first_event_at": self.first_event_at,
            "last_event_at": self.last_event_at,
        }


def stable_id(*parts: object) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, ":".join(str(part) for part in parts)).hex


def iter_events(paths: Iterable[Path]) -> Iterable[RecordedEvent]:
    for path in paths:
        with path.open() as f:
            for line_number, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    yield RecordedEvent.from_json_line(line, path, line_number)
                except (KeyError, ValueError, json.JSONDecodeError) as e:
                    log.warning(
                        "Skipping invalid event in %s:%s: %s", path, line_number, e
                    )


def load_events(
    paths: Iterable[Path],
) -> tuple[list[RecordedEvent], list[SourceMetadata]]:
    events = []
    source_metadata = []
    for path in paths:
        metadata = SourceMetadata(source_file=str(path))
        with path.open() as f:
            for line_number, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                metadata.source_line_count += 1
                try:
                    event = RecordedEvent.from_json_line(line, path, line_number)
                except (KeyError, ValueError, json.JSONDecodeError) as e:
                    metadata.skipped_invalid_event_count += 1
                    log.warning(
                        "Skipping invalid event in %s:%s: %s", path, line_number, e
                    )
                    continue
                events.append(event)
                metadata.record_event(event)
        source_metadata.append(metadata)
    return events, source_metadata


def discover_jsonl(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    return sorted(input_path.glob("*.jsonl"))


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            started_at REAL NOT NULL,
            ended_at REAL NOT NULL,
            duration_sec REAL NOT NULL,
            recorder_id TEXT,
            event_count INTEGER NOT NULL,
            note_count INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            note INTEGER NOT NULL,
            channel INTEGER,
            velocity INTEGER,
            started_at REAL NOT NULL,
            ended_at REAL,
            duration_sec REAL,
            start_event_uuid TEXT NOT NULL,
            end_event_uuid TEXT
        );

        CREATE TABLE IF NOT EXISTS midi_events (
            uuid TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            source_file TEXT NOT NULL,
            source_line INTEGER NOT NULL,
            recorder_id TEXT,
            unix_time REAL NOT NULL,
            delta_sec REAL NOT NULL,
            message_type TEXT NOT NULL,
            channel INTEGER,
            note INTEGER,
            velocity INTEGER,
            raw_message TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            UNIQUE(source_file, source_line)
        );

        CREATE TABLE IF NOT EXISTS daily_practice (
            practice_date TEXT PRIMARY KEY,
            week_start_date TEXT NOT NULL,
            weekday TEXT NOT NULL,
            has_practice INTEGER NOT NULL,
            session_count INTEGER NOT NULL,
            total_session_time_sec REAL NOT NULL,
            note_count INTEGER NOT NULL,
            event_count INTEGER NOT NULL,
            longest_session_sec REAL,
            avg_session_sec REAL,
            first_session_at REAL,
            last_session_at REAL
        );

        CREATE TABLE IF NOT EXISTS weekly_practice (
            week_start_date TEXT PRIMARY KEY,
            week_end_date TEXT NOT NULL,
            session_count INTEGER NOT NULL,
            practice_days INTEGER NOT NULL,
            total_session_time_sec REAL NOT NULL,
            note_count INTEGER NOT NULL,
            event_count INTEGER NOT NULL,
            longest_session_sec REAL,
            avg_session_sec REAL,
            avg_daily_time_sec REAL
        );

        CREATE TABLE IF NOT EXISTS practice_summary (
            id TEXT PRIMARY KEY,
            total_days_tracked INTEGER NOT NULL,
            total_practice_days INTEGER NOT NULL,
            total_sessions INTEGER NOT NULL,
            total_notes INTEGER NOT NULL,
            total_practice_time_sec REAL NOT NULL,
            avg_session_length_sec REAL,
            median_session_length_sec REAL,
            avg_practice_day_time_sec REAL,
            median_practice_day_time_sec REAL,
            current_streak_days INTEGER NOT NULL,
            longest_streak_days INTEGER NOT NULL,
            longest_session_sec REAL,
            best_day_date TEXT,
            best_day_time_sec REAL,
            last_practice_date TEXT
        );

        CREATE TABLE IF NOT EXISTS rebuild_status (
            id TEXT PRIMARY KEY,
            rebuild_id TEXT NOT NULL,
            rebuilt_at_utc TEXT NOT NULL,
            input_path TEXT NOT NULL,
            session_gap_sec REAL NOT NULL,
            source_file_count INTEGER NOT NULL,
            source_line_count INTEGER NOT NULL,
            accepted_event_count INTEGER NOT NULL,
            skipped_invalid_event_count INTEGER NOT NULL,
            first_source_event_at REAL,
            last_source_event_at REAL,
            session_count INTEGER NOT NULL,
            note_count INTEGER NOT NULL,
            event_count INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS rebuild_sources (
            source_file TEXT PRIMARY KEY,
            source_line_count INTEGER NOT NULL,
            accepted_event_count INTEGER NOT NULL,
            skipped_invalid_event_count INTEGER NOT NULL,
            first_event_at REAL,
            last_event_at REAL
        );

        CREATE TABLE IF NOT EXISTS analysis_runs (
            id TEXT PRIMARY KEY,
            analysis_version TEXT NOT NULL,
            rebuilt_at_utc TEXT NOT NULL,
            source_rebuild_id TEXT NOT NULL,
            params_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS phrase_attempts (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
            analysis_run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
            started_at REAL NOT NULL,
            ended_at REAL NOT NULL,
            duration_sec REAL NOT NULL,
            note_count INTEGER NOT NULL,
            pitch_min INTEGER NOT NULL,
            pitch_max INTEGER NOT NULL,
            inferred_bpm REAL,
            confidence REAL NOT NULL,
            attempt_fingerprint TEXT NOT NULL,
            attempt_kind TEXT NOT NULL,
            excluded_boundary_gap_before_sec REAL,
            excluded_boundary_gap_after_sec REAL
        );

        CREATE TABLE IF NOT EXISTS tempo_windows (
            id TEXT PRIMARY KEY,
            phrase_attempt_id TEXT NOT NULL REFERENCES phrase_attempts(id) ON DELETE CASCADE,
            analysis_run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
            started_at REAL NOT NULL,
            ended_at REAL NOT NULL,
            estimated_bpm REAL NOT NULL,
            beat_period_sec REAL NOT NULL,
            steadiness_score REAL NOT NULL,
            timing_variance REAL NOT NULL,
            normalized_timing_variance REAL NOT NULL,
            rush_drag_slope REAL NOT NULL,
            hesitation_count INTEGER NOT NULL,
            confidence REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS daily_practice_quality (
            practice_date TEXT NOT NULL,
            analysis_run_id TEXT NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
            raw_practice_time_sec REAL NOT NULL,
            active_playing_time_sec REAL NOT NULL,
            scorable_practice_time_sec REAL NOT NULL,
            phrase_attempt_count INTEGER NOT NULL,
            median_tempo_steadiness REAL,
            productive_repetition_count INTEGER NOT NULL,
            stuck_repetition_count INTEGER NOT NULL,
            drill_time_sec REAL NOT NULL,
            run_time_sec REAL NOT NULL,
            PRIMARY KEY (practice_date, analysis_run_id)
        );

        CREATE INDEX IF NOT EXISTS idx_sessions_started_at ON sessions(started_at);
        CREATE INDEX IF NOT EXISTS idx_notes_session_id ON notes(session_id);
        CREATE INDEX IF NOT EXISTS idx_notes_started_at ON notes(started_at);
        CREATE INDEX IF NOT EXISTS idx_events_session_id ON midi_events(session_id);
        CREATE INDEX IF NOT EXISTS idx_events_unix_time ON midi_events(unix_time);
        CREATE INDEX IF NOT EXISTS idx_daily_practice_week_start_date
            ON daily_practice(week_start_date);
        CREATE INDEX IF NOT EXISTS idx_phrase_attempts_session_id
            ON phrase_attempts(session_id);
        CREATE INDEX IF NOT EXISTS idx_tempo_windows_phrase_attempt_id
            ON tempo_windows(phrase_attempt_id);
        """
    )


def reset_db(conn: sqlite3.Connection):
    conn.executescript(
        """
        DELETE FROM practice_summary;
        DELETE FROM daily_practice_quality;
        DELETE FROM tempo_windows;
        DELETE FROM phrase_attempts;
        DELETE FROM analysis_runs;
        DELETE FROM rebuild_status;
        DELETE FROM rebuild_sources;
        DELETE FROM weekly_practice;
        DELETE FROM daily_practice;
        DELETE FROM midi_events;
        DELETE FROM notes;
        DELETE FROM sessions;
        """
    )


def validate_database(conn: sqlite3.Connection) -> None:
    """Raise ValueError when a rebuilt analytics database is not safe to serve."""
    existing_tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    missing_tables = REQUIRED_TABLES - existing_tables
    if missing_tables:
        raise ValueError(
            f"missing required tables: {', '.join(sorted(missing_tables))}"
        )

    integrity_rows = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    if integrity_rows != ["ok"]:
        raise ValueError(f"integrity check failed: {integrity_rows!r}")

    foreign_key_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_violations:
        raise ValueError(f"foreign key check failed: {foreign_key_violations!r}")

    summary_rows = conn.execute(
        """
        SELECT
            id,
            total_days_tracked,
            total_practice_days,
            total_sessions,
            total_notes,
            total_practice_time_sec
        FROM practice_summary
        """
    ).fetchall()
    if len(summary_rows) != 1 or summary_rows[0][0] != "summary":
        raise ValueError("practice_summary must contain exactly one id = 'summary' row")

    (
        _,
        summary_days_tracked,
        summary_practice_days,
        summary_sessions,
        summary_notes,
        summary_time,
    ) = summary_rows[0]
    session_count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    note_count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    event_count = conn.execute("SELECT COUNT(*) FROM midi_events").fetchone()[0]
    if summary_sessions != session_count or summary_notes != note_count:
        raise ValueError("practice_summary totals do not match base tables")

    (
        daily_days_tracked,
        daily_practice_days,
        daily_sessions,
        daily_notes,
        daily_events,
        daily_time,
    ) = conn.execute(
        """
        SELECT
            COUNT(*),
            COALESCE(SUM(has_practice), 0),
            COALESCE(SUM(session_count), 0),
            COALESCE(SUM(note_count), 0),
            COALESCE(SUM(event_count), 0),
            COALESCE(SUM(total_session_time_sec), 0)
        FROM daily_practice
        """
    ).fetchone()
    if (
        daily_days_tracked != summary_days_tracked
        or daily_practice_days != summary_practice_days
        or daily_sessions != summary_sessions
        or daily_notes != summary_notes
        or daily_events != event_count
        or not math.isclose(daily_time, summary_time)
    ):
        raise ValueError("daily_practice totals do not match practice_summary")

    (
        weekly_practice_days,
        weekly_sessions,
        weekly_notes,
        weekly_events,
        weekly_time,
    ) = conn.execute(
        """
        SELECT
            COALESCE(SUM(practice_days), 0),
            COALESCE(SUM(session_count), 0),
            COALESCE(SUM(note_count), 0),
            COALESCE(SUM(event_count), 0),
            COALESCE(SUM(total_session_time_sec), 0)
        FROM weekly_practice
        """
    ).fetchone()
    if (
        weekly_practice_days != daily_practice_days
        or weekly_sessions != daily_sessions
        or weekly_notes != daily_notes
        or weekly_events != daily_events
        or not math.isclose(weekly_time, daily_time)
    ):
        raise ValueError("weekly_practice totals do not match daily_practice")

    status_rows = conn.execute(
        """
        SELECT
            id,
            rebuild_id,
            source_file_count,
            source_line_count,
            accepted_event_count,
            skipped_invalid_event_count,
            first_source_event_at,
            last_source_event_at,
            session_count,
            note_count,
            event_count
        FROM rebuild_status
        """
    ).fetchall()
    if len(status_rows) != 1 or status_rows[0][0] != "current":
        raise ValueError("rebuild_status must contain exactly one id = 'current' row")

    (
        _,
        status_rebuild_id,
        status_source_files,
        status_source_lines,
        status_accepted_events,
        status_skipped_events,
        status_first_event,
        status_last_event,
        status_sessions,
        status_notes,
        status_events,
    ) = status_rows[0]
    if status_source_lines != status_accepted_events + status_skipped_events:
        raise ValueError("rebuild_status source line totals are inconsistent")
    if (
        status_sessions != session_count
        or status_notes != note_count
        or status_events != status_accepted_events
        or status_events != event_count
    ):
        raise ValueError("rebuild_status totals do not match base tables")

    analysis_rows = conn.execute(
        "SELECT id, source_rebuild_id FROM analysis_runs"
    ).fetchall()
    if len(analysis_rows) != 1 or analysis_rows[0][1] != status_rebuild_id:
        raise ValueError("analysis_runs must contain exactly one current rebuild row")

    orphaned_windows = conn.execute(
        """
        SELECT COUNT(*)
        FROM tempo_windows tw
        LEFT JOIN phrase_attempts pa ON pa.id = tw.phrase_attempt_id
        WHERE pa.id IS NULL OR tw.analysis_run_id != pa.analysis_run_id
        """
    ).fetchone()[0]
    if orphaned_windows:
        raise ValueError("tempo_windows are not linked to phrase_attempts consistently")

    quality_count = conn.execute(
        "SELECT COUNT(*) FROM daily_practice_quality"
    ).fetchone()[0]
    daily_count = conn.execute("SELECT COUNT(*) FROM daily_practice").fetchone()[0]
    if quality_count != daily_count:
        raise ValueError("daily_practice_quality rows do not match daily_practice")

    (
        manifest_source_files,
        manifest_source_lines,
        manifest_accepted_events,
        manifest_skipped_events,
        manifest_first_event,
        manifest_last_event,
    ) = conn.execute(
        """
        SELECT
            COUNT(*),
            COALESCE(SUM(source_line_count), 0),
            COALESCE(SUM(accepted_event_count), 0),
            COALESCE(SUM(skipped_invalid_event_count), 0),
            MIN(first_event_at),
            MAX(last_event_at)
        FROM rebuild_sources
        """
    ).fetchone()
    if (
        manifest_source_files != status_source_files
        or manifest_source_lines != status_source_lines
        or manifest_accepted_events != status_accepted_events
        or manifest_skipped_events != status_skipped_events
        or manifest_first_event != status_first_event
        or manifest_last_event != status_last_event
    ):
        raise ValueError("rebuild_sources totals do not match rebuild_status")


def is_note_start(msg: mido.Message) -> bool:
    return msg.type == "note_on" and getattr(msg, "velocity", 0) > 0


def is_note_end(msg: mido.Message) -> bool:
    return msg.type == "note_off" or (
        msg.type == "note_on" and getattr(msg, "velocity", 0) == 0
    )


class Sessionizer:
    def __init__(self, session_gap_sec: float = DEFAULT_SESSION_GAP_SEC):
        self.session_gap_sec = session_gap_sec

    def build(
        self, events: Iterable[RecordedEvent]
    ) -> tuple[list[dict], list[dict], list[dict]]:
        sessions = []
        notes = []
        midi_events = []
        current = None
        active_notes = {}
        previous_event = None

        for event in sorted(
            events, key=lambda e: (e.unix_time, e.source_file, e.source_line)
        ):
            if self._starts_new_session(previous_event, event):
                if current:
                    self._flush_active_notes(current["id"], active_notes, notes)
                    self._finish_session(current, notes)
                    sessions.append(current)
                current = self._new_session(event)
                active_notes = {}

            current["ended_at"] = event.unix_time
            current["event_count"] += 1
            midi_events.append(self._event_row(event, current["id"]))
            self._track_note(event, current["id"], active_notes, notes)
            previous_event = event

        if current:
            self._flush_active_notes(current["id"], active_notes, notes)
            self._finish_session(current, notes)
            sessions.append(current)

        return sessions, notes, midi_events

    def _starts_new_session(
        self, previous: RecordedEvent | None, event: RecordedEvent
    ) -> bool:
        if previous is None:
            return True
        return event.unix_time - previous.unix_time > self.session_gap_sec

    def _new_session(self, event: RecordedEvent) -> dict:
        return {
            "id": stable_id("session", event.recorder_id, event.unix_time),
            "started_at": event.unix_time,
            "ended_at": event.unix_time,
            "duration_sec": 0,
            "recorder_id": event.recorder_id,
            "event_count": 0,
            "note_count": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    def _finish_session(self, session: dict, notes: list[dict]):
        session["duration_sec"] = round(session["ended_at"] - session["started_at"], 6)
        session["note_count"] = sum(
            1 for note in notes if note["session_id"] == session["id"]
        )

    def _event_row(self, event: RecordedEvent, session_id: str) -> dict:
        return {
            "uuid": event.uuid,
            "session_id": session_id,
            "source_file": event.source_file,
            "source_line": event.source_line,
            "recorder_id": event.recorder_id,
            "unix_time": event.unix_time,
            "delta_sec": event.delta_sec,
            "message_type": event.msg.type,
            "channel": getattr(event.msg, "channel", None),
            "note": getattr(event.msg, "note", None),
            "velocity": getattr(event.msg, "velocity", None),
            "raw_message": str(event.msg),
            "raw_json": event.raw_json,
        }

    def _track_note(
        self,
        event: RecordedEvent,
        session_id: str,
        active_notes: dict,
        notes: list[dict],
    ):
        key = (getattr(event.msg, "channel", None), getattr(event.msg, "note", None))
        if is_note_start(event.msg):
            active_notes.setdefault(key, []).append(event)
            return

        if (
            not is_note_end(event.msg)
            or key not in active_notes
            or not active_notes[key]
        ):
            return

        start = active_notes[key].pop(0)
        duration = event.unix_time - start.unix_time
        notes.append(
            {
                "id": stable_id("note", session_id, start.uuid, event.uuid),
                "session_id": session_id,
                "note": start.msg.note,
                "channel": getattr(start.msg, "channel", None),
                "velocity": getattr(start.msg, "velocity", None),
                "started_at": start.unix_time,
                "ended_at": event.unix_time,
                "duration_sec": round(duration, 6),
                "start_event_uuid": start.uuid,
                "end_event_uuid": event.uuid,
            }
        )

    def _flush_active_notes(
        self, session_id: str, active_notes: dict, notes: list[dict]
    ):
        for pending_events in active_notes.values():
            for start in pending_events:
                notes.append(
                    {
                        "id": stable_id("note", session_id, start.uuid, "open"),
                        "session_id": session_id,
                        "note": start.msg.note,
                        "channel": getattr(start.msg, "channel", None),
                        "velocity": getattr(start.msg, "velocity", None),
                        "started_at": start.unix_time,
                        "ended_at": None,
                        "duration_sec": None,
                        "start_event_uuid": start.uuid,
                        "end_event_uuid": None,
                    }
                )
        active_notes.clear()


def eastern_date(unix_time: float) -> date:
    return datetime.fromtimestamp(unix_time, EASTERN).date()


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def date_range(start: date, end: date) -> Iterable[date]:
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def average(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def streak_lengths(daily_rows: list[dict], today: date) -> tuple[int, int]:
    longest = 0
    running = 0
    by_date = {date.fromisoformat(row["practice_date"]): row for row in daily_rows}

    for row in daily_rows:
        if row["has_practice"]:
            running += 1
            longest = max(longest, running)
        else:
            running = 0

    if by_date.get(today, {}).get("has_practice"):
        streak_end = today
    else:
        streak_end = today - timedelta(days=1)
    current = 0
    while by_date.get(streak_end, {}).get("has_practice"):
        current += 1
        streak_end -= timedelta(days=1)

    return current, longest


def build_daily_practice(sessions: list[dict], today: date | None = None) -> list[dict]:
    if not sessions:
        return []

    today = today or datetime.now(EASTERN).date()
    sessions_by_date: dict[date, list[dict]] = {}
    for session in sessions:
        sessions_by_date.setdefault(eastern_date(session["started_at"]), []).append(
            session
        )

    first_practice_date = min(sessions_by_date)
    rows = []
    for practice_day in date_range(first_practice_date, today):
        day_sessions = sessions_by_date.get(practice_day, [])
        durations = [float(session["duration_sec"]) for session in day_sessions]
        row = {
            "practice_date": practice_day.isoformat(),
            "week_start_date": week_start(practice_day).isoformat(),
            "weekday": practice_day.strftime("%A"),
            "has_practice": 1 if day_sessions else 0,
            "session_count": len(day_sessions),
            "total_session_time_sec": sum(durations),
            "note_count": sum(int(session["note_count"]) for session in day_sessions),
            "event_count": sum(int(session["event_count"]) for session in day_sessions),
            "longest_session_sec": max(durations) if durations else None,
            "avg_session_sec": average(durations),
            "first_session_at": min(
                (float(session["started_at"]) for session in day_sessions),
                default=None,
            ),
            "last_session_at": max(
                (float(session["ended_at"]) for session in day_sessions),
                default=None,
            ),
        }
        rows.append(row)
    return rows


def build_weekly_practice(daily_rows: list[dict]) -> list[dict]:
    weeks: dict[str, list[dict]] = {}
    for row in daily_rows:
        weeks.setdefault(row["week_start_date"], []).append(row)

    weekly_rows = []
    for week_start_date, rows in sorted(weeks.items()):
        longest_sessions = [
            float(row["longest_session_sec"])
            for row in rows
            if row["longest_session_sec"] is not None
        ]
        session_count = sum(int(row["session_count"]) for row in rows)
        total_session_time = sum(float(row["total_session_time_sec"]) for row in rows)
        weekly_rows.append(
            {
                "week_start_date": week_start_date,
                "week_end_date": (
                    date.fromisoformat(week_start_date) + timedelta(days=6)
                ).isoformat(),
                "session_count": session_count,
                "practice_days": sum(int(row["has_practice"]) for row in rows),
                "total_session_time_sec": total_session_time,
                "note_count": sum(int(row["note_count"]) for row in rows),
                "event_count": sum(int(row["event_count"]) for row in rows),
                "longest_session_sec": max(longest_sessions)
                if longest_sessions
                else None,
                "avg_session_sec": (
                    total_session_time / session_count if session_count else None
                ),
                "avg_daily_time_sec": total_session_time / 7,
            }
        )
    return weekly_rows


def build_practice_summary(
    sessions: list[dict], daily_rows: list[dict], today: date | None = None
) -> dict:
    today = today or datetime.now(EASTERN).date()
    session_durations = [float(session["duration_sec"]) for session in sessions]
    practice_day_totals = [
        float(row["total_session_time_sec"])
        for row in daily_rows
        if row["has_practice"]
    ]
    current_streak, longest_streak = streak_lengths(daily_rows, today)
    best_day = max(
        (row for row in daily_rows if row["has_practice"]),
        key=lambda row: row["total_session_time_sec"],
        default=None,
    )
    last_practice_date = max(
        (row["practice_date"] for row in daily_rows if row["has_practice"]),
        default=None,
    )

    return {
        "id": "summary",
        "total_days_tracked": len(daily_rows),
        "total_practice_days": len(practice_day_totals),
        "total_sessions": len(sessions),
        "total_notes": sum(int(session["note_count"]) for session in sessions),
        "total_practice_time_sec": sum(session_durations),
        "avg_session_length_sec": average(session_durations),
        "median_session_length_sec": median(session_durations)
        if session_durations
        else None,
        "avg_practice_day_time_sec": average(practice_day_totals),
        "median_practice_day_time_sec": (
            median(practice_day_totals) if practice_day_totals else None
        ),
        "current_streak_days": current_streak,
        "longest_streak_days": longest_streak,
        "longest_session_sec": max(session_durations) if session_durations else None,
        "best_day_date": best_day["practice_date"] if best_day else None,
        "best_day_time_sec": best_day["total_session_time_sec"] if best_day else None,
        "last_practice_date": last_practice_date,
    }


def build_rollups(
    sessions: list[dict], today: date | None = None
) -> tuple[list[dict], list[dict], dict]:
    daily_rows = build_daily_practice(sessions, today)
    weekly_rows = build_weekly_practice(daily_rows)
    summary_row = build_practice_summary(sessions, daily_rows, today)
    return daily_rows, weekly_rows, summary_row


def build_rebuild_status(
    input_path: Path,
    session_gap_sec: float,
    source_metadata: list[SourceMetadata],
    sessions: list[dict],
    notes: list[dict],
    events: list[dict],
) -> dict:
    first_event_times = [
        metadata.first_event_at
        for metadata in source_metadata
        if metadata.first_event_at is not None
    ]
    last_event_times = [
        metadata.last_event_at
        for metadata in source_metadata
        if metadata.last_event_at is not None
    ]
    return {
        "id": "current",
        "rebuild_id": uuid.uuid4().hex,
        "rebuilt_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_path": str(input_path),
        "session_gap_sec": session_gap_sec,
        "source_file_count": len(source_metadata),
        "source_line_count": sum(
            metadata.source_line_count for metadata in source_metadata
        ),
        "accepted_event_count": sum(
            metadata.accepted_event_count for metadata in source_metadata
        ),
        "skipped_invalid_event_count": sum(
            metadata.skipped_invalid_event_count for metadata in source_metadata
        ),
        "first_source_event_at": min(first_event_times) if first_event_times else None,
        "last_source_event_at": max(last_event_times) if last_event_times else None,
        "session_count": len(sessions),
        "note_count": len(notes),
        "event_count": len(events),
    }


def write_database(
    conn: sqlite3.Connection,
    sessions: list[dict],
    notes: list[dict],
    events: list[dict],
    rebuild_status: dict | None = None,
    source_metadata: list[SourceMetadata] | None = None,
):
    init_db(conn)
    daily_rows, weekly_rows, summary_row = build_rollups(sessions)
    source_metadata = source_metadata or []
    rebuild_status = rebuild_status or build_rebuild_status(
        Path(""),
        DEFAULT_SESSION_GAP_SEC,
        source_metadata,
        sessions,
        notes,
        events,
    )
    analysis_run, phrase_attempt_rows, tempo_window_rows, daily_quality_rows = analyze(
        notes,
        sessions,
        daily_rows,
        rebuild_status["rebuild_id"],
    )
    with conn:
        reset_db(conn)
        conn.executemany(
            """
            INSERT INTO sessions (
                id, started_at, ended_at, duration_sec, recorder_id, event_count,
                note_count, created_at
            )
            VALUES (
                :id, :started_at, :ended_at, :duration_sec, :recorder_id,
                :event_count, :note_count, :created_at
            )
            """,
            sessions,
        )
        conn.executemany(
            """
            INSERT INTO notes (
                id, session_id, note, channel, velocity, started_at, ended_at,
                duration_sec, start_event_uuid, end_event_uuid
            )
            VALUES (
                :id, :session_id, :note, :channel, :velocity, :started_at,
                :ended_at, :duration_sec, :start_event_uuid, :end_event_uuid
            )
            """,
            notes,
        )
        conn.executemany(
            """
            INSERT INTO midi_events (
                uuid, session_id, source_file, source_line, recorder_id, unix_time,
                delta_sec, message_type, channel, note, velocity, raw_message, raw_json
            )
            VALUES (
                :uuid, :session_id, :source_file, :source_line, :recorder_id,
                :unix_time, :delta_sec, :message_type, :channel, :note, :velocity,
                :raw_message, :raw_json
            )
            """,
            events,
        )
        conn.executemany(
            """
            INSERT INTO daily_practice (
                practice_date, week_start_date, weekday, has_practice, session_count,
                total_session_time_sec, note_count, event_count, longest_session_sec,
                avg_session_sec, first_session_at, last_session_at
            )
            VALUES (
                :practice_date, :week_start_date, :weekday, :has_practice,
                :session_count, :total_session_time_sec, :note_count, :event_count,
                :longest_session_sec, :avg_session_sec, :first_session_at,
                :last_session_at
            )
            """,
            daily_rows,
        )
        conn.executemany(
            """
            INSERT INTO weekly_practice (
                week_start_date, week_end_date, session_count, practice_days,
                total_session_time_sec, note_count, event_count, longest_session_sec,
                avg_session_sec, avg_daily_time_sec
            )
            VALUES (
                :week_start_date, :week_end_date, :session_count, :practice_days,
                :total_session_time_sec, :note_count, :event_count,
                :longest_session_sec, :avg_session_sec, :avg_daily_time_sec
            )
            """,
            weekly_rows,
        )
        conn.execute(
            """
            INSERT INTO practice_summary (
                id, total_days_tracked, total_practice_days, total_sessions,
                total_notes, total_practice_time_sec, avg_session_length_sec,
                median_session_length_sec, avg_practice_day_time_sec,
                median_practice_day_time_sec, current_streak_days,
                longest_streak_days, longest_session_sec, best_day_date,
                best_day_time_sec, last_practice_date
            )
            VALUES (
                :id, :total_days_tracked, :total_practice_days, :total_sessions,
                :total_notes, :total_practice_time_sec, :avg_session_length_sec,
                :median_session_length_sec, :avg_practice_day_time_sec,
                :median_practice_day_time_sec, :current_streak_days,
                :longest_streak_days, :longest_session_sec, :best_day_date,
                :best_day_time_sec, :last_practice_date
            )
            """,
            summary_row,
        )
        conn.execute(
            """
            INSERT INTO rebuild_status (
                id, rebuild_id, rebuilt_at_utc, input_path, session_gap_sec, source_file_count,
                source_line_count, accepted_event_count, skipped_invalid_event_count,
                first_source_event_at, last_source_event_at, session_count, note_count,
                event_count
            )
            VALUES (
                :id, :rebuild_id, :rebuilt_at_utc, :input_path, :session_gap_sec, :source_file_count,
                :source_line_count, :accepted_event_count, :skipped_invalid_event_count,
                :first_source_event_at, :last_source_event_at, :session_count,
                :note_count, :event_count
            )
            """,
            rebuild_status,
        )
        conn.executemany(
            """
            INSERT INTO rebuild_sources (
                source_file, source_line_count, accepted_event_count,
                skipped_invalid_event_count, first_event_at, last_event_at
            )
            VALUES (
                :source_file, :source_line_count, :accepted_event_count,
                :skipped_invalid_event_count, :first_event_at, :last_event_at
            )
            """,
            [metadata.as_row() for metadata in source_metadata],
        )
        conn.execute(
            """
            INSERT INTO analysis_runs (
                id, analysis_version, rebuilt_at_utc, source_rebuild_id, params_json
            )
            VALUES (
                :id, :analysis_version, :rebuilt_at_utc, :source_rebuild_id, :params_json
            )
            """,
            analysis_run,
        )
        conn.executemany(
            """
            INSERT INTO phrase_attempts (
                id, session_id, analysis_run_id, started_at, ended_at, duration_sec,
                note_count, pitch_min, pitch_max, inferred_bpm, confidence,
                attempt_fingerprint, attempt_kind, excluded_boundary_gap_before_sec,
                excluded_boundary_gap_after_sec
            )
            VALUES (
                :id, :session_id, :analysis_run_id, :started_at, :ended_at, :duration_sec,
                :note_count, :pitch_min, :pitch_max, :inferred_bpm, :confidence,
                :attempt_fingerprint, :attempt_kind, :excluded_boundary_gap_before_sec,
                :excluded_boundary_gap_after_sec
            )
            """,
            phrase_attempt_rows,
        )
        conn.executemany(
            """
            INSERT INTO tempo_windows (
                id, phrase_attempt_id, analysis_run_id, started_at, ended_at,
                estimated_bpm, beat_period_sec, steadiness_score, timing_variance,
                normalized_timing_variance, rush_drag_slope, hesitation_count, confidence
            )
            VALUES (
                :id, :phrase_attempt_id, :analysis_run_id, :started_at, :ended_at,
                :estimated_bpm, :beat_period_sec, :steadiness_score, :timing_variance,
                :normalized_timing_variance, :rush_drag_slope, :hesitation_count, :confidence
            )
            """,
            tempo_window_rows,
        )
        conn.executemany(
            """
            INSERT INTO daily_practice_quality (
                practice_date, analysis_run_id, raw_practice_time_sec,
                active_playing_time_sec, scorable_practice_time_sec, phrase_attempt_count,
                median_tempo_steadiness, productive_repetition_count,
                stuck_repetition_count, drill_time_sec, run_time_sec
            )
            VALUES (
                :practice_date, :analysis_run_id, :raw_practice_time_sec,
                :active_playing_time_sec, :scorable_practice_time_sec, :phrase_attempt_count,
                :median_tempo_steadiness, :productive_repetition_count,
                :stuck_repetition_count, :drill_time_sec, :run_time_sec
            )
            """,
            daily_quality_rows,
        )


def rebuild(
    input_path: Path, db_path: Path, session_gap_sec: float
) -> tuple[int, int, int]:
    paths = discover_jsonl(input_path)
    events, source_metadata = load_events(paths)
    sessions, notes, midi_events = Sessionizer(session_gap_sec).build(events)
    rebuild_status = build_rebuild_status(
        input_path,
        session_gap_sec,
        source_metadata,
        sessions,
        notes,
        midi_events,
    )
    db_path.parent.mkdir(parents=True, exist_ok=True)
    candidate_path = db_path.with_name(f".{db_path.name}.{uuid.uuid4().hex}.tmp")
    published = False
    try:
        with connect(candidate_path) as conn:
            write_database(
                conn,
                sessions,
                notes,
                midi_events,
                rebuild_status,
                source_metadata,
            )
        with connect(candidate_path) as conn:
            validate_database(conn)
        publish_candidate(candidate_path, db_path)
        published = True
    finally:
        if not published:
            cleanup_candidate(candidate_path)
    return len(sessions), len(notes), len(midi_events)


def cleanup_candidate(candidate_path: Path) -> None:
    for path in candidate_path.parent.glob(f"{candidate_path.name}*"):
        path.unlink(missing_ok=True)


def publish_candidate(candidate_path: Path, db_path: Path) -> None:
    """Publish a validated candidate without stranding long-lived readers."""
    if not db_path.exists():
        candidate_path.replace(db_path)
        return

    with connect(candidate_path) as source_conn, connect(db_path) as published_conn:
        source_conn.backup(published_conn)
    cleanup_candidate(candidate_path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a SQLite practice database from MIDI JSONL recordings."
    )
    parser.add_argument("--input", type=Path, default=constants.DEFAULT_SESSION_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--gap-sec", type=float, default=DEFAULT_SESSION_GAP_SEC)
    parser.add_argument(
        "--watch", action="store_true", help="rebuild continuously for local services"
    )
    parser.add_argument("--interval-sec", type=float, default=30)
    return parser.parse_args()


def install_signal_handlers(termination_event: threading.Event) -> None:
    def request_termination(_signum, _frame):
        termination_event.set()

    signal.signal(signal.SIGINT, request_termination)
    signal.signal(signal.SIGTERM, request_termination)


def run_loop(args: argparse.Namespace, termination_event: threading.Event) -> None:
    while not termination_event.is_set():
        session_count, note_count, event_count = rebuild(
            args.input, args.db, args.gap_sec
        )
        log.info(
            "Wrote %s sessions, %s notes, and %s events to %s",
            session_count,
            note_count,
            event_count,
            args.db,
        )
        if not args.watch:
            return
        # If termination arrived during rebuild, do not begin another iteration.
        if termination_event.wait(args.interval_sec):
            return


def main():
    logging.basicConfig(stream=sys.stdout, level=logging.INFO)
    args = parse_args()
    termination_event = threading.Event()
    install_signal_handlers(termination_event)
    run_loop(args, termination_event)


if __name__ == "__main__":
    main()
