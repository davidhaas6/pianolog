# TKT-003 — Coaching artifact store

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | done |
| Depends on | — |
| Blocks | [TKT-004](TKT-004-scheduled-daily-brief.md), [TKT-006](TKT-006-closed-loop-drill-tracking.md) |
| Suggested order | 1 (parallel with TKT-001 and TKT-002) |
| Primary paths | `src/tutor/store.py`, `tests/test_tutor_store.py`, `docs/tutor-coaching-store.md`, `.gitignore` |

## Context

The tutoring layer needs durable state: coaching briefs, assigned drills, and the
observations that decide whether a drill worked. It **cannot** live in
`practice.sqlite3`, because the sessionizer performs a destructive full rebuild
of that file. Any tutor-owned row would be wiped on the next `--watch` cycle, and
adding tutor tables there would violate the epic's "keep the published schema
stable" rule.

There is also a lineage problem. `practice.sqlite3` rebuilds mean session ids and
`phrase_attempts` ids are regenerated with each rebuild. A drill cannot hold a
foreign key into a database that gets replaced. It must instead store opaque ids
plus a **snapshot** of the metrics and a `source_rebuild_id` /
`source_analysis_run_id` so a later agent can tell what was true when the drill
was created.

This ticket defines that store. It is the foundation for the scheduled brief
(TKT-004) and the closed-loop recheck (TKT-006).

## Goal

Add `src/tutor/store.py`: a small, validated, rebuildable SQLite store for
coaching artifacts, kept separate from the practice analytics database, with a
read/write API and JSON export.

## Storage location

- Default: `data/coaching/coaching.sqlite3`.
- Override via `--db` / an environment variable (e.g. `MIDI_SINK_COACHING_DB`).
- SQLite files are already ignored by `.gitignore` (`*.sqlite3`), but add
  `data/coaching/` explicitly so briefs, exports, and any markdown also stay out
  of git.

## Schema

```sql
CREATE TABLE IF NOT EXISTS tutor_runs (
    id                  TEXT PRIMARY KEY,
    created_at_utc      TEXT NOT NULL,
    mode                TEXT NOT NULL,          -- 'interactive' | 'daily-brief' | ...
    model               TEXT,
    source_rebuild_id   TEXT,                   -- practice.sqlite3 rebuild_status.rebuild_id
    source_analysis_run TEXT,                   -- analysis_runs.id
    input_json          TEXT NOT NULL,
    output_path         TEXT
);

CREATE TABLE IF NOT EXISTS briefs (
    id                  TEXT PRIMARY KEY,
    tutor_run_id        TEXT NOT NULL REFERENCES tutor_runs(id) ON DELETE CASCADE,
    practice_date       TEXT NOT NULL,          -- Eastern YYYY-MM-DD
    created_at_utc      TEXT NOT NULL,
    source_rebuild_id   TEXT,
    body_md             TEXT NOT NULL,
    UNIQUE (practice_date)                       -- one brief per day; re-run supersedes
);

CREATE TABLE IF NOT EXISTS drills (
    id                  TEXT PRIMARY KEY,
    created_at_utc      TEXT NOT NULL,
    status              TEXT NOT NULL,           -- 'open' | 'met' | 'abandoned'
    label               TEXT NOT NULL,
    work_id             TEXT,                    -- optional phrase_map work
    score_start_beat    REAL,
    score_end_beat      REAL,
    attempt_fingerprint TEXT,                    -- opacity: from phrase_attempts
    target_bpm          REAL,
    success_condition   TEXT NOT NULL,           -- human-readable + machine-usable
    target_metric       TEXT NOT NULL,           -- e.g. 'steadiness_score'
    target_value        REAL,
    target_tier         TEXT NOT NULL DEFAULT 'experimental', -- 'fact'|'experimental'|'prototype'
    min_attempts        INTEGER NOT NULL DEFAULT 3,
    source_rebuild_id   TEXT,
    notes               TEXT
);

CREATE TABLE IF NOT EXISTS drill_observations (
    id                TEXT PRIMARY KEY,
    drill_id          TEXT NOT NULL REFERENCES drills(id) ON DELETE CASCADE,
    observed_at_utc   TEXT NOT NULL,
    session_id        TEXT,                      -- opaque; DB may be rebuilt
    phrase_attempt_id TEXT,
    attempt_fingerprint TEXT,
    estimated_bpm     REAL,
    steadiness        REAL,
    hesitation_count  INTEGER,
    confidence        REAL,
    data_tier         TEXT NOT NULL DEFAULT 'experimental', -- metric provenance
    source            TEXT NOT NULL DEFAULT 'analyzer',     -- 'analyzer'|'prototype'|'user'
    met_success       INTEGER NOT NULL DEFAULT 0, -- 0/1 booleans per repo convention
    source_rebuild_id TEXT,
    notes             TEXT
);

CREATE TABLE IF NOT EXISTS coaching_meta (
    id             TEXT PRIMARY KEY,             -- always 'current'
    schema_version INTEGER NOT NULL,
    created_at_utc TEXT NOT NULL
);
```

Rules:

- Store ids as opaque `TEXT`. **No foreign keys into `practice.sqlite3`** and no
  cross-database assumptions.
- Snapshot the metric values used to create a drill or observation; never re-read
  a possibly-rebuilt row to reinterpret history.
- `drill_observations.confidence` must be populated whenever a tempo/steadiness
  value is recorded, mirroring the epic's trust contract.
- `drills.target_tier` and `drill_observations.data_tier` record where a metric
  came from. All analyzer metrics are `experimental`; only facts are `fact`.
- `drill_observations.source` records provenance (`analyzer`, `prototype`, or
  `user`). Self-reported confirmation is always allowed as a fallback and never
  depends on Tier B/C trust.

## API (`src/tutor/store.py`)

- `init_store(db_path) -> None` — idempotent schema creation, writes/updates the
  `coaching_meta` singleton.
- `validate_coaching_store(conn) -> None` — required tables present, integrity
  and foreign keys OK, `coaching_meta.id = 'current'`, no orphaned
  observations, `met_success` in `{0,1}`. Raises on failure, mirroring the
  spirit of `validate_database()`.
- `record_run(...)`, `record_brief(...)`, `create_drill(...)`,
  `open_drills(...)`, `record_observation(...)`, `close_drill(...)`.
- `export_store(db_path, output_json)` — deterministic JSON snapshot for review
  and tests.
- All writes in a transaction; a failed write must leave the store unchanged.
- CLI:

```bash
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --init
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --validate
uv run python -m src.tutor.store --db data/coaching/coaching.sqlite3 --export /tmp/coaching.json
```

## Tests (`tests/test_tutor_store.py`)

- Schema init is idempotent (run twice).
- Round-trip: create run → brief → drill → observation; validate passes.
- Re-running a brief for the same `practice_date` supersedes the previous body
  and does not create a duplicate row.
- `validate_coaching_store` fails on: missing table, orphaned observation,
  bad `met_success`, missing `coaching_meta`.
- A failed transaction leaves the prior store bytes effectively unchanged
  (row counts and content).
- Export JSON is deterministic for identical content (sorted keys, stable order).

## Acceptance criteria

- [ ] `src/tutor/store.py` implements the schema and API above.
- [ ] `validate_coaching_store` is used by the CLI and by callers before reads
      that matter.
- [ ] No cross-database foreign keys; all ids are opaque text.
- [ ] Drill metrics and observations carry a trust tier and a source; Tier B/C
      metrics are never stored as if they were facts.
- [ ] `data/coaching/` is added to `.gitignore`.
- [ ] Tests are deterministic, use `tmp_path`, and need no hardware.
- [ ] `docs/tutor-coaching-store.md` documents schema, API, lineage rules, and
      the update/supersede semantics.
- [ ] `uv run pytest` passes.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_store.py -v
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --init
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --validate
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --export /tmp/coaching-test.json
git check-ignore -v data/coaching/coaching.sqlite3
uv run pytest
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Generating briefs or drills (TKT-004, TKT-006).
- Any change to `practice.sqlite3` or its schema.
- Cloud sync or multi-user concerns.

## References

- `src/sessionizer/sessionizer.py` — `validate_database`, publish semantics.
- `src/phrase_map/` — precedent for rebuildable local artifacts and JSON output.
- `docs/sqlite-api-guide.md` — boolean-as-integer and provenance conventions.

## Work log

### 2026-10-09 — TKT-003 coaching artifact store

Added `src/tutor/store.py`:

- Separate, validated SQLite store for coaching state at
  `data/coaching/coaching.sqlite3` (override `--db` / `MIDI_SINK_COACHING_DB`).
  No foreign keys into `practice.sqlite3`; all ids opaque `TEXT`.
- Schema and API: `init_store` (idempotent), `validate_coaching_store`,
  `record_run`, `record_brief` (supersede by `practice_date`),
  `create_drill`, `open_drills`, `record_observation`, `close_drill`,
  `export_store` (deterministic JSON). Every write is one transaction.
- Trust enforcement: analyzer metrics cannot be stored as `fact`; a metric
  observation requires `confidence`; `source='user'` self-reports are always
  allowed. `met_success` is restricted to `{0,1}`.
- CLI: `--init`, `--validate`, `--export PATH`.

Also added `docs/tutor-coaching-store.md`, `tests/test_tutor_store.py`, and
`data/coaching/` to `.gitignore` (the ignore change also carries pre-existing
`launchd/`, `docs/design-docs`, and `out/` local-artifact entries).

Commands run and results:

```
uv run pytest tests/test_tutor_store.py -q                                 # 12 passed
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --init    # schema_version 1
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --init    # idempotent
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --validate # valid
uv run python -m src.tutor.store --db /tmp/coaching-test.sqlite3 --export /tmp/coaching-test.json
git check-ignore -v data/coaching/coaching.sqlite3                         # .gitignore:28 data/coaching/
uv run pytest -q                                                           # 136 passed
```

Notes / follow-ups:

- TKT-004 (daily brief) and TKT-006 (drill recheck) build on this store.
- Re-running a brief overwrites the prior body; export first if an audit trail
  is needed.

