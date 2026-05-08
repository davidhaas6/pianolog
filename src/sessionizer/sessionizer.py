from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import mido

try:
    import constants
except ModuleNotFoundError:
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    import constants

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = (constants.PROJECT_ROOT / "data" / "practice.sqlite3").resolve()
DEFAULT_SESSION_GAP_SEC = 10 * 60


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
                    log.warning("Skipping invalid event in %s:%s: %s", path, line_number, e)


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

        CREATE INDEX IF NOT EXISTS idx_sessions_started_at ON sessions(started_at);
        CREATE INDEX IF NOT EXISTS idx_notes_session_id ON notes(session_id);
        CREATE INDEX IF NOT EXISTS idx_notes_started_at ON notes(started_at);
        CREATE INDEX IF NOT EXISTS idx_events_session_id ON midi_events(session_id);
        CREATE INDEX IF NOT EXISTS idx_events_unix_time ON midi_events(unix_time);
        """
    )


def reset_db(conn: sqlite3.Connection):
    conn.executescript(
        """
        DELETE FROM midi_events;
        DELETE FROM notes;
        DELETE FROM sessions;
        """
    )


def is_note_start(msg: mido.Message) -> bool:
    return msg.type == "note_on" and getattr(msg, "velocity", 0) > 0


def is_note_end(msg: mido.Message) -> bool:
    return msg.type == "note_off" or (
        msg.type == "note_on" and getattr(msg, "velocity", 0) == 0
    )


class Sessionizer:
    def __init__(self, session_gap_sec: float = DEFAULT_SESSION_GAP_SEC):
        self.session_gap_sec = session_gap_sec

    def build(self, events: Iterable[RecordedEvent]) -> tuple[list[dict], list[dict], list[dict]]:
        sessions = []
        notes = []
        midi_events = []
        current = None
        active_notes = {}
        previous_event = None

        for event in sorted(events, key=lambda e: (e.unix_time, e.source_file, e.source_line)):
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

    def _starts_new_session(self, previous: RecordedEvent | None, event: RecordedEvent) -> bool:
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
        session["note_count"] = sum(1 for note in notes if note["session_id"] == session["id"])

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

    def _track_note(self, event: RecordedEvent, session_id: str, active_notes: dict, notes: list[dict]):
        key = (getattr(event.msg, "channel", None), getattr(event.msg, "note", None))
        if is_note_start(event.msg):
            active_notes.setdefault(key, []).append(event)
            return

        if not is_note_end(event.msg) or key not in active_notes or not active_notes[key]:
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

    def _flush_active_notes(self, session_id: str, active_notes: dict, notes: list[dict]):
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


def write_database(conn: sqlite3.Connection, sessions: list[dict], notes: list[dict], events: list[dict]):
    init_db(conn)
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


def rebuild(input_path: Path, db_path: Path, session_gap_sec: float) -> tuple[int, int, int]:
    paths = discover_jsonl(input_path)
    events = list(iter_events(paths))
    sessions, notes, midi_events = Sessionizer(session_gap_sec).build(events)
    with connect(db_path) as conn:
        write_database(conn, sessions, notes, midi_events)
    return len(sessions), len(notes), len(midi_events)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a SQLite practice database from MIDI JSONL recordings.")
    parser.add_argument("--input", type=Path, default=constants.DEFAULT_SESSION_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--gap-sec", type=float, default=DEFAULT_SESSION_GAP_SEC)
    parser.add_argument("--watch", action="store_true", help="rebuild continuously for local services")
    parser.add_argument("--interval-sec", type=float, default=30)
    return parser.parse_args()


def main():
    logging.basicConfig(stream=sys.stdout, level=logging.INFO)
    args = parse_args()
    while True:
        session_count, note_count, event_count = rebuild(args.input, args.db, args.gap_sec)
        log.info(
            "Wrote %s sessions, %s notes, and %s events to %s",
            session_count,
            note_count,
            event_count,
            args.db,
        )
        if not args.watch:
            return
        time.sleep(args.interval_sec)


if __name__ == "__main__":
    main()
