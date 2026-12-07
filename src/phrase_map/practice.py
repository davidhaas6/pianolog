from __future__ import annotations

import sqlite3
from collections import defaultdict
from pathlib import Path

from .models import OnsetToken, PracticeStream, stable_id


def _group_notes(rows: list[sqlite3.Row], window_sec: float) -> list[OnsetToken]:
    groups: list[dict] = []
    for row in rows:
        started_at = float(row["started_at"])
        if groups and started_at - groups[-1]["time"] <= window_sec:
            groups[-1]["pitches"].add(int(row["note"]))
        else:
            groups.append({"time": started_at, "pitches": {int(row["note"])}})
    return [OnsetToken(position=g["time"], pitches=tuple(sorted(g["pitches"]))) for g in groups]


def load_practice_streams(
    database: Path,
    *,
    session_ids: set[str] | None = None,
    since: float | None = None,
    until: float | None = None,
    onset_window_sec: float = 0.06,
    min_onsets: int = 6,
    max_onsets: int = 160,
    overlap: int = 24,
) -> list[PracticeStream]:
    """Load long session chunks directly from normalized notes, never phrase_attempts."""
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        clauses = []
        params: list[object] = []
        if session_ids:
            clauses.append(f"n.session_id IN ({','.join('?' for _ in session_ids)})")
            params.extend(sorted(session_ids))
        if since is not None:
            clauses.append("n.started_at >= ?")
            params.append(since)
        if until is not None:
            clauses.append("n.started_at <= ?")
            params.append(until)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = conn.execute(
            f"SELECT n.id, n.session_id, n.note, n.started_at FROM notes n {where} "
            "ORDER BY n.session_id, n.started_at, n.note, n.id",
            params,
        ).fetchall()
    by_session: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        by_session[row["session_id"]].append(row)
    return [
        stream for session_id, rows in sorted(by_session.items())
        for stream in session_streams(session_id, rows, onset_window_sec, min_onsets, max_onsets, overlap)
    ]


def session_streams(session_id, rows, onset_window_sec=0.06, min_onsets=6, max_onsets=160, overlap=24):
    streams: list[PracticeStream] = []
    stride = max(1, max_onsets - overlap)
    tokens = _group_notes(rows, onset_window_sec)
    for start in range(0, len(tokens), stride):
        chunk = tokens[start : start + max_onsets]
        if len(chunk) < min_onsets:
            continue
        chunk_id = stable_id("practice-stream", session_id, start, len(chunk), chunk[0].position, chunk[-1].position)
        streams.append(PracticeStream(chunk_id, session_id, chunk[0].position, chunk[-1].position, chunk))
        if start + max_onsets >= len(tokens):
            break
    return streams
