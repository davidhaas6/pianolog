"""Validated, rebuildable store for tutor-owned coaching artifacts.

The practice analytics database (``data/practice.sqlite3``) is destroyed and
rebuilt by the sessionizer, so tutor state cannot live there. Coaching briefs,
assigned drills, and drill observations live in a separate SQLite store,
``data/coaching/coaching.sqlite3`` by default.

Lineage rules:

* All ids are opaque ``TEXT``. There are no foreign keys into
  ``practice.sqlite3``; the practice database may be replaced at any time.
* Metrics used to create a drill or observation are snapshotted. History is
  never reinterpreted by re-reading a possibly-rebuilt analyzer row.
* ``drills.target_tier`` and ``drill_observations.data_tier`` record metric
  provenance. Analyzer metrics (``steadiness_score``, ``estimated_bpm``,
  ``inferred_bpm``, ``hesitation_count``, ...) are experimental and are refused
  if stored as ``fact``. Self-reported confirmation (``source = 'user'``) is
  always allowed and does not depend on Tier B/C trust.

Every write runs in one transaction: a failed write leaves the store unchanged.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping

from src.constants import PROJECT_ROOT

SCHEMA_VERSION = 1

DEFAULT_COACHING_DB = (
    PROJECT_ROOT / "data" / "coaching" / "coaching.sqlite3"
).resolve()
COACHING_DB_ENV = "MIDI_SINK_COACHING_DB"

REQUIRED_TABLES = {
    "tutor_runs",
    "briefs",
    "drills",
    "drill_observations",
    "coaching_meta",
}

VALID_TIERS = frozenset({"fact", "experimental", "prototype"})
VALID_SOURCES = frozenset({"analyzer", "prototype", "user"})
VALID_DRILL_STATUSES = frozenset({"open", "met", "abandoned"})
CLOSED_DRILL_STATUSES = frozenset({"met", "abandoned"})

# Metrics that come from the experimental analyzer (`tempo-v1`) and must never
# be recorded as facts.
ANALYZER_METRICS = frozenset(
    {
        "steadiness_score",
        "estimated_bpm",
        "inferred_bpm",
        "hesitation_count",
        "rush_drag_slope",
        "median_tempo_steadiness",
        "confidence",
    }
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tutor_runs (
    id                  TEXT PRIMARY KEY,
    created_at_utc      TEXT NOT NULL,
    mode                TEXT NOT NULL,
    model               TEXT,
    source_rebuild_id   TEXT,
    source_analysis_run TEXT,
    input_json          TEXT NOT NULL,
    output_path         TEXT
);

CREATE TABLE IF NOT EXISTS briefs (
    id                  TEXT PRIMARY KEY,
    tutor_run_id        TEXT NOT NULL REFERENCES tutor_runs(id) ON DELETE CASCADE,
    practice_date       TEXT NOT NULL,
    created_at_utc      TEXT NOT NULL,
    source_rebuild_id   TEXT,
    body_md             TEXT NOT NULL,
    UNIQUE (practice_date)
);

CREATE TABLE IF NOT EXISTS drills (
    id                  TEXT PRIMARY KEY,
    created_at_utc      TEXT NOT NULL,
    status              TEXT NOT NULL,
    label               TEXT NOT NULL,
    work_id             TEXT,
    score_start_beat    REAL,
    score_end_beat      REAL,
    attempt_fingerprint TEXT,
    target_bpm          REAL,
    success_condition   TEXT NOT NULL,
    target_metric       TEXT NOT NULL,
    target_value        REAL,
    target_tier         TEXT NOT NULL DEFAULT 'experimental',
    min_attempts        INTEGER NOT NULL DEFAULT 3,
    source_rebuild_id   TEXT,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS drill_observations (
    id                  TEXT PRIMARY KEY,
    drill_id            TEXT NOT NULL REFERENCES drills(id) ON DELETE CASCADE,
    observed_at_utc     TEXT NOT NULL,
    session_id          TEXT,
    phrase_attempt_id   TEXT,
    attempt_fingerprint TEXT,
    estimated_bpm       REAL,
    steadiness          REAL,
    hesitation_count    INTEGER,
    confidence          REAL,
    data_tier           TEXT NOT NULL DEFAULT 'experimental',
    source              TEXT NOT NULL DEFAULT 'analyzer',
    met_success         INTEGER NOT NULL DEFAULT 0,
    source_rebuild_id   TEXT,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS coaching_meta (
    id             TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_briefs_practice_date
    ON briefs(practice_date);
CREATE INDEX IF NOT EXISTS idx_drills_status
    ON drills(status);
CREATE INDEX IF NOT EXISTS idx_drill_observations_drill_id
    ON drill_observations(drill_id);
"""


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


def resolve_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve the coaching store path from an argument, env var, or default."""
    if db_path is not None:
        return Path(db_path)
    override = os.environ.get(COACHING_DB_ENV)
    if override:
        return Path(override)
    return DEFAULT_COACHING_DB


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _write_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = _connect(db_path)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _coerce_json(value: Mapping[str, Any] | str | None) -> str:
    if value is None:
        return "{}"
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True)


def _assert_choice(value: str, allowed: frozenset[str], field: str) -> None:
    if value not in allowed:
        raise ValueError(
            f"{field} must be one of {', '.join(sorted(allowed))}; got {value!r}"
        )


def _assert_metric_tier(metric: str | None, tier: str) -> None:
    _assert_choice(tier, VALID_TIERS, "target_tier")
    if tier == "fact" and metric in ANALYZER_METRICS:
        raise ValueError(
            f"analyzer metric {metric!r} cannot be stored as a fact; "
            "use tier 'experimental'"
        )


def init_store(db_path: Path | str | None = None) -> Path:
    """Create the schema if needed and refresh the ``coaching_meta`` singleton.

    Idempotent: running twice keeps the original ``created_at_utc`` and only
    rewrites ``schema_version`` when it changes.
    """
    path = resolve_db_path(db_path)
    with _write_connection(path) as conn:
        conn.executescript(SCHEMA)
        conn.execute(
            """
            INSERT INTO coaching_meta (id, schema_version, created_at_utc)
            VALUES ('current', ?, ?)
            ON CONFLICT(id) DO UPDATE SET schema_version = excluded.schema_version
            """,
            (SCHEMA_VERSION, _now_utc()),
        )
    return path


def validate_coaching_store(conn: sqlite3.Connection) -> None:
    """Raise ValueError when a coaching store is not safe to read or write."""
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

    meta_rows = conn.execute(
        "SELECT id FROM coaching_meta WHERE id = 'current'"
    ).fetchall()
    if len(meta_rows) != 1:
        raise ValueError("coaching_meta must contain exactly one id = 'current' row")

    orphaned = conn.execute(
        """
        SELECT COUNT(*)
        FROM drill_observations AS o
        LEFT JOIN drills AS d ON d.id = o.drill_id
        WHERE d.id IS NULL
        """
    ).fetchone()[0]
    if orphaned:
        raise ValueError(f"orphaned drill_observations: {orphaned}")

    bad_met_success = conn.execute(
        "SELECT COUNT(*) FROM drill_observations WHERE met_success NOT IN (0, 1)"
    ).fetchone()[0]
    if bad_met_success:
        raise ValueError(f"met_success must be 0 or 1: {bad_met_success} bad rows")


def record_run(
    db_path: Path | str | None = None,
    *,
    mode: str,
    model: str | None = None,
    source_rebuild_id: str | None = None,
    source_analysis_run: str | None = None,
    input_json: Mapping[str, Any] | str | None = None,
    output_path: str | None = None,
    run_id: str | None = None,
    created_at_utc: str | None = None,
) -> str:
    """Insert a tutor run row and return its id."""
    if not mode:
        raise ValueError("mode is required")
    path = resolve_db_path(db_path)
    run_id = run_id or _new_id()
    with _write_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO tutor_runs (
                id, created_at_utc, mode, model, source_rebuild_id,
                source_analysis_run, input_json, output_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                created_at_utc or _now_utc(),
                mode,
                model,
                source_rebuild_id,
                source_analysis_run,
                _coerce_json(input_json),
                output_path,
            ),
        )
    return run_id


def record_brief(
    db_path: Path | str | None = None,
    *,
    tutor_run_id: str,
    practice_date: str,
    body_md: str,
    source_rebuild_id: str | None = None,
    brief_id: str | None = None,
    created_at_utc: str | None = None,
) -> str:
    """Insert a brief for ``practice_date``, superseding any existing brief.

    ``briefs`` is unique by ``practice_date``: re-running a brief replaces the
    previous body and tutor run instead of adding a second row.
    """
    if not practice_date:
        raise ValueError("practice_date is required")
    if not body_md:
        raise ValueError("body_md is required")
    path = resolve_db_path(db_path)
    brief_id = brief_id or _new_id()
    with _write_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO briefs (
                id, tutor_run_id, practice_date, created_at_utc,
                source_rebuild_id, body_md
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(practice_date) DO UPDATE SET
                id = excluded.id,
                tutor_run_id = excluded.tutor_run_id,
                created_at_utc = excluded.created_at_utc,
                source_rebuild_id = excluded.source_rebuild_id,
                body_md = excluded.body_md
            """,
            (
                brief_id,
                tutor_run_id,
                practice_date,
                created_at_utc or _now_utc(),
                source_rebuild_id,
                body_md,
            ),
        )
    return brief_id


def create_drill(
    db_path: Path | str | None = None,
    *,
    label: str,
    success_condition: str,
    target_metric: str,
    status: str = "open",
    work_id: str | None = None,
    score_start_beat: float | None = None,
    score_end_beat: float | None = None,
    attempt_fingerprint: str | None = None,
    target_bpm: float | None = None,
    target_value: float | None = None,
    target_tier: str = "experimental",
    min_attempts: int = 3,
    source_rebuild_id: str | None = None,
    notes: str | None = None,
    drill_id: str | None = None,
    created_at_utc: str | None = None,
) -> str:
    """Insert a drill and return its id.

    ``target_metric`` is an analyzer/B-tier metric unless it is a plain fact
    such as practice time or session count. Analyzer metrics cannot be stored
    with ``target_tier = 'fact'``.
    """
    if not label:
        raise ValueError("label is required")
    if not success_condition:
        raise ValueError("success_condition is required")
    if not target_metric:
        raise ValueError("target_metric is required")
    _assert_choice(status, VALID_DRILL_STATUSES, "status")
    _assert_metric_tier(target_metric, target_tier)
    if min_attempts < 1:
        raise ValueError("min_attempts must be at least 1")

    path = resolve_db_path(db_path)
    drill_id = drill_id or _new_id()
    with _write_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO drills (
                id, created_at_utc, status, label, work_id, score_start_beat,
                score_end_beat, attempt_fingerprint, target_bpm,
                success_condition, target_metric, target_value, target_tier,
                min_attempts, source_rebuild_id, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                drill_id,
                created_at_utc or _now_utc(),
                status,
                label,
                work_id,
                score_start_beat,
                score_end_beat,
                attempt_fingerprint,
                target_bpm,
                success_condition,
                target_metric,
                target_value,
                target_tier,
                min_attempts,
                source_rebuild_id,
                notes,
            ),
        )
    return drill_id


def open_drills(
    db_path: Path | str | None = None,
    *,
    status: str = "open",
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Return drills with ``status`` (default ``open``), newest last."""
    _assert_choice(status, VALID_DRILL_STATUSES, "status")
    path = resolve_db_path(db_path)
    conn = _connect(path)
    try:
        validate_coaching_store(conn)
        sql = "SELECT * FROM drills WHERE status = ? ORDER BY created_at_utc, id"
        params: list[Any] = [status]
        if limit is not None:
            if limit < 1:
                raise ValueError("limit must be at least 1")
            sql += " LIMIT ?"
            params.append(limit)
        return [dict(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def record_observation(
    db_path: Path | str | None = None,
    *,
    drill_id: str,
    session_id: str | None = None,
    phrase_attempt_id: str | None = None,
    attempt_fingerprint: str | None = None,
    estimated_bpm: float | None = None,
    steadiness: float | None = None,
    hesitation_count: int | None = None,
    confidence: float | None = None,
    data_tier: str = "experimental",
    source: str = "analyzer",
    met_success: int = 0,
    source_rebuild_id: str | None = None,
    notes: str | None = None,
    observation_id: str | None = None,
    observed_at_utc: str | None = None,
) -> str:
    """Insert an observation for a drill and return its id.

    A confidence value is required whenever an estimated BPM or steadiness is
    recorded, mirroring the epic's trust contract. Analyzer-sourced rows cannot
    be stored as facts.
    """
    if not drill_id:
        raise ValueError("drill_id is required")
    _assert_choice(data_tier, VALID_TIERS, "data_tier")
    _assert_choice(source, VALID_SOURCES, "source")
    if data_tier == "fact" and source == "analyzer":
        raise ValueError("analyzer-sourced observations cannot be data_tier 'fact'")
    has_metric = estimated_bpm is not None or steadiness is not None
    if has_metric and confidence is None:
        raise ValueError("confidence is required when recording a tempo/steadiness metric")
    if met_success not in (0, 1):
        raise ValueError("met_success must be 0 or 1")

    path = resolve_db_path(db_path)
    observation_id = observation_id or _new_id()
    with _write_connection(path) as conn:
        conn.execute(
            """
            INSERT INTO drill_observations (
                id, drill_id, observed_at_utc, session_id, phrase_attempt_id,
                attempt_fingerprint, estimated_bpm, steadiness,
                hesitation_count, confidence, data_tier, source, met_success,
                source_rebuild_id, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                observation_id,
                drill_id,
                observed_at_utc or _now_utc(),
                session_id,
                phrase_attempt_id,
                attempt_fingerprint,
                estimated_bpm,
                steadiness,
                hesitation_count,
                confidence,
                data_tier,
                source,
                met_success,
                source_rebuild_id,
                notes,
            ),
        )
    return observation_id


def close_drill(
    db_path: Path | str | None = None,
    *,
    drill_id: str,
    status: str,
    notes: str | None = None,
) -> dict[str, Any] | None:
    """Set a drill's terminal status and return the updated row, or None.

    Only ``met`` and ``abandoned`` are accepted here; ``status='open'`` on a
    new drill is handled by :func:`create_drill`.
    """
    if not drill_id:
        raise ValueError("drill_id is required")
    _assert_choice(status, CLOSED_DRILL_STATUSES, "status")
    path = resolve_db_path(db_path)
    with _write_connection(path) as conn:
        cursor = conn.execute(
            """
            UPDATE drills
            SET status = ?, notes = COALESCE(?, notes)
            WHERE id = ?
            """,
            (status, notes, drill_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM drills WHERE id = ?", (drill_id,)).fetchone()
        return dict(row) if row is not None else None


_EXPORT_QUERIES: dict[str, str] = {
    "coaching_meta": "SELECT * FROM coaching_meta ORDER BY id",
    "tutor_runs": "SELECT * FROM tutor_runs ORDER BY created_at_utc, id",
    "briefs": "SELECT * FROM briefs ORDER BY practice_date",
    "drills": "SELECT * FROM drills ORDER BY created_at_utc, id",
    "drill_observations": (
        "SELECT * FROM drill_observations ORDER BY observed_at_utc, id"
    ),
}


def export_store(
    db_path: Path | str | None = None,
    output_json: Path | str | None = None,
) -> dict[str, Any]:
    """Write a deterministic JSON snapshot of the store and return it.

    Identical content produces byte-identical JSON: keys are sorted and every
    table is read in a stable order.
    """
    path = resolve_db_path(db_path)
    conn = _connect(path)
    try:
        validate_coaching_store(conn)
        payload: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "tables": {
                table: [dict(row) for row in conn.execute(sql)]
                for table, sql in _EXPORT_QUERIES.items()
            },
        }
    finally:
        conn.close()

    if output_json is not None:
        output_path = Path(output_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


def _cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    path = init_store(args.db)
    return {"initialized": str(path), "schema_version": SCHEMA_VERSION}


def _cmd_validate(args: argparse.Namespace) -> dict[str, Any]:
    path = resolve_db_path(args.db)
    if not path.exists():
        raise FileNotFoundError(f"coaching store not found: {path}")
    conn = _connect(path)
    try:
        validate_coaching_store(conn)
    finally:
        conn.close()
    return {"valid": True, "db_path": str(path)}


def _cmd_export(args: argparse.Namespace) -> dict[str, Any]:
    path = resolve_db_path(args.db)
    if not path.exists():
        raise FileNotFoundError(f"coaching store not found: {path}")
    payload = export_store(path, args.export)
    return {
        "exported": str(Path(args.export)),
        "db_path": str(path),
        "tables": {name: len(rows) for name, rows in payload["tables"].items()},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m src.tutor.store",
        description="Coaching artifact store for the piano tutor.",
    )
    parser.add_argument("--db", default=None, help="coaching store path")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--init", action="store_true")
    actions.add_argument("--validate", action="store_true")
    actions.add_argument("--export", metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.init:
            payload = _cmd_init(args)
        elif args.validate:
            payload = _cmd_validate(args)
        else:
            payload = _cmd_export(args)
    except Exception as error:  # noqa: BLE001 - CLI boundary
        print(f"error: {error}", file=sys.stderr)
        return 1
    json.dump(payload, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
