# Tutor coaching artifact store

`src/tutor/store.py` is the durable home for tutor-owned state: coaching briefs,
assigned drills, and drill observations. It is a small SQLite database, separate
from `practice.sqlite3`, and it is **never** touched by the sessionizer rebuild.

- Default path: `data/coaching/coaching.sqlite3`.
- Override with `--db` or the `MIDI_SINK_COACHING_DB` environment variable.
- `data/coaching/` is gitignored; briefs, exports, and SQLite files stay out of
  version control.

## Why it is separate

`practice.sqlite3` is a derived artifact. The sessionizer performs a destructive
full rebuild, so any tutor row stored there would be wiped on the next `--watch`
cycle, and adding tutor tables would break the epic's "keep the published schema
stable" rule.

Rebuilds also regenerate session and `phrase_attempts` ids. A drill must not
hold a foreign key into a database that gets replaced. Instead it stores opaque
ids plus a snapshot of the metrics and a `source_rebuild_id` /
`source_analysis_run` so a later agent can tell what was true when the drill was
created.

## Schema

| Table | Purpose |
| --- | --- |
| `tutor_runs` | One row per interactive, brief, or other tutor run. Records mode, model, provenance, and the run's input/output. |
| `briefs` | A coaching brief per practice date. `UNIQUE(practice_date)` makes re-runs supersede. |
| `drills` | An assigned drill with a success condition and target metric. |
| `drill_observations` | Snapshotted metric readings and self-reports against a drill. |
| `coaching_meta` | Singleton (`id = 'current'`) recording `schema_version`. |

Full DDL is in `src/tutor/store.py` (`SCHEMA`). Key columns:

```sql
CREATE TABLE IF NOT EXISTS drills (
    id                  TEXT PRIMARY KEY,
    created_at_utc      TEXT NOT NULL,
    status              TEXT NOT NULL,           -- 'open' | 'met' | 'abandoned'
    label               TEXT NOT NULL,
    work_id             TEXT,
    score_start_beat    REAL,
    score_end_beat      REAL,
    attempt_fingerprint TEXT,                    -- opaque, from phrase_attempts
    target_bpm          REAL,
    success_condition   TEXT NOT NULL,
    target_metric       TEXT NOT NULL,           -- e.g. 'steadiness_score'
    target_value        REAL,
    target_tier         TEXT NOT NULL DEFAULT 'experimental',
    min_attempts        INTEGER NOT NULL DEFAULT 3,
    source_rebuild_id   TEXT,
    notes               TEXT
);
```

All ids are opaque `TEXT`. There are no cross-database foreign keys.

## Lineage and trust rules

- Snapshot the metric values used to create a drill or observation. Never
  re-read a possibly-rebuilt analyzer row to reinterpret history.
- `drills.target_tier` and `drill_observations.data_tier` record where a metric
  came from. Valid tiers are `fact`, `experimental`, and `prototype`.
- Analyzer metrics (`steadiness_score`, `estimated_bpm`, `inferred_bpm`,
  `hesitation_count`, `rush_drag_slope`, `median_tempo_steadiness`,
  `confidence`) are `experimental`. `create_drill` refuses to store one with
  `target_tier = 'fact'`, and `record_observation` refuses an analyzer-sourced
  row with `data_tier = 'fact'`.
- `drill_observations.confidence` must be populated whenever `estimated_bpm` or
  `steadiness` is recorded, mirroring the epic's trust contract.
- `drill_observations.source` records provenance (`analyzer`, `prototype`, or
  `user`). Self-reported confirmation is always allowed and never depends on
  Tier B/C trust.

## API

| Function | Behavior |
| --- | --- |
| `init_store(db_path)` | Idempotent schema creation; refreshes the `coaching_meta` singleton. |
| `validate_coaching_store(conn)` | Required tables, `integrity_check`, `foreign_key_check`, one `coaching_meta` row, no orphaned observations, `met_success in {0,1}`. Raises `ValueError`. |
| `record_run(db_path, *, mode, ...)` | Insert a tutor run; returns its id. |
| `record_brief(db_path, *, tutor_run_id, practice_date, body_md, ...)` | Insert or supersede the brief for a date; returns its id. |
| `create_drill(db_path, *, label, success_condition, target_metric, ...)` | Insert a drill; returns its id. |
| `open_drills(db_path, *, status="open", limit=None)` | Validated read of drills with a status. |
| `record_observation(db_path, *, drill_id, ...)` | Insert an observation; returns its id. |
| `close_drill(db_path, *, drill_id, status, notes=None)` | Set `met`/`abandoned`; returns the updated row or `None`. |
| `export_store(db_path, output_json=None)` | Deterministic JSON snapshot; returns the payload. |

All writes run inside a single transaction. A failed write raises and leaves the
store unchanged. `open_drills` and `export_store` validate before reading.

## Brief update / supersede semantics

`briefs` has `UNIQUE (practice_date)`. Re-running a brief for the same date
updates the existing row in place (new id, tutor run, body, and provenance)
instead of creating a duplicate. History of old brief bodies is not retained;
export the store before regenerating if you need an audit trail.

## CLI

```bash
# Initialize (idempotent)
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --init

# Validate
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --validate

# Deterministic JSON export
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --export /tmp/coaching.json
```

Success prints JSON and exits 0; errors go to stderr and exit non-zero.
`--init`, `--validate`, and `--export` are mutually exclusive and one is
required. `--db` falls back to `MIDI_SINK_COACHING_DB`, then to
`data/coaching/coaching.sqlite3`.
