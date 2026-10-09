# TKT-002 — Read-only practice data tools

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | done |
| Depends on | — |
| Blocks | [TKT-005](TKT-005-score-aware-coaching.md) |
| Suggested order | 1 (parallel with TKT-001 and TKT-003) |
| Primary paths | `src/tutor/`, `tests/test_tutor_*.py`, `docs/tutor-tools.md` |

## Context

This is the Level 1 slice of the epic. At Level 0 (TKT-001) Pi shells out to
`sqlite3` and writes ad-hoc SQL. That works, but it is easy for a model to
accidentally request a write, fetch unbounded rows, or misframe the analysis
tables. This ticket gives Pi **typed, safe, testable access** to practice data.

Two design choices keep this consistent with the repo:

1. **Logic lives in Python** under `src/tutor/`, tested with the existing
   `pytest` suite. The repo is Python-first and hardware-free tests are a stated
   convention.
2. **The Pi extension is a thin adapter** (built in TKT-008, living in the
   `piano-tutor` workspace) that registers tools and invokes the Python CLI,
   returning JSON. It contains no analysis logic of its own.

The division of labor and trust and confidence contract in [EPIC-001](EPIC-piano-tutor.md)
apply in full. In particular: the tools read `practice.sqlite3` **read-only**,
and the rebuild tool calls the sessionizer so `validate_database()` still gates
publication.

## Goal

Provide Pi with four tools:

| Tool | Purpose |
| --- | --- |
| `practice_query` | Execute a guarded read-only SELECT/WITH and return rows |
| `practice_stats` | Convenience rollups from `daily_practice`/`weekly_practice`/`practice_summary` |
| `phrase_compare` | Group repeated `attempt_fingerprint`s and report steadiness trend + confidence |
| `rebuild_practice_db` | Run the validated sessionizer rebuild on demand |

## Deliverables

- `src/tutor/__init__.py`
- `src/tutor/db.py` — read-only connection + SQL guard
- `src/tutor/queries.py` — `practice_stats`, `phrase_compare`
- `src/tutor/tools.py` — CLI exposing the four operations as JSON
- (deferred) the Pi-facing tool adapter lives in `piano-tutor` and is built in
  [TKT-008](TKT-008-pi-adapter-and-mode-isolation.md)
- `tests/test_tutor_dbreadonly.py` — guard and read-only behavior
- `tests/test_tutor_queries.py` — stats and phrase comparison on fixtures
- `docs/tutor-tools.md` — tool reference and examples

## Design

### Read-only connection (`src/tutor/db.py`)

- `open_readonly(db_path: Path) -> sqlite3.Connection` opens
  `file:{path}?mode=ro` with `uri=True`, so the OS enforces read-only even if the
  guard is bypassed.
- `assert_read_only_sql(sql: str) -> None`:
  - strip leading whitespace, `--` line comments, and `/* */` block comments;
  - accept only statements beginning with `SELECT` or `WITH`;
  - reject multiple statements (a `;` anywhere other than one optional trailing
    `;`);
  - reject forbidden keywords anywhere: `ATTACH`, `DETACH`, `PRAGMA`,
    `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `REPLACE`,
    `VACUUM`, `REINDEX`, `BEGIN`, `COMMIT`, `ROLLBACK`, `SAVEPOINT`, `RELEASE`;
  - raise a typed `ReadOnlyViolation` with a clear message.
- Row cap: default `200`, hard max `1000`. Apply `LIMIT` in Python by fetching
  `max_rows + 1` and reporting truncation, never by rewriting the user's SQL.
- Open the DB read-only and fail with a clear message if it does not exist.

### `practice_stats`

Input: `scope` in `{day, week, lifetime, trailing}`, optional `since`/`until`
(ISO dates), optional `trailing_days`.

- `day` → one `daily_practice` row (default: most recent practiced day).
- `week` → one `weekly_practice` row (default: latest).
- `lifetime` → the `practice_summary` singleton.
- `trailing` → aggregate `daily_practice` over `trailing_days` (default 14),
  including zero days, with practice days, total/median time, notes, and streak
  context from `practice_summary`.

Return a plain dict, including `evidence_tier: "fact"` and `source_rebuild_id`
from `rebuild_status` so the caller can cite provenance. When a scope reads
`daily_practice_quality`, mark that portion `evidence_tier: "experimental"`.

### `phrase_compare`

Input: optional `since` (ISO date), `min_attempts` (default 3), `limit`
(default 20).

Logic:

1. Select `phrase_attempts` in range, joined to their `session_id`.
2. Group by `attempt_fingerprint`.
3. Keep groups with at least `min_attempts` attempts.
4. For each group, order attempts by `started_at` and compute:
   - `attempt_count`, first/last `started_at`, `note_count`, `pitch_min/max`;
   - median `steadiness_score` and median `estimated_bpm` over the **first
     half** vs **last half** of `tempo_windows` (fall back to per-attempt
     `inferred_bpm` when windows are absent);
   - `steadiness_delta` (last − first) and `hesitation_delta`;
   - `mean_confidence`;
   - a `trend` label: `improving`, `flat`, `regressing`, or `insufficient_data`.
5. Sort by `attempt_count` descending, then by absolute delta.

Rules:

- A group with no `tempo_windows` rows must still appear with
  `trend = "insufficient_data"` and `mean_confidence = 0`, never dropped.
- Never claim a named piece or a verified identity. Report fingerprint ids
  verbatim.
- Every result includes `evidence_tier: "experimental"` and `provisional: true`.
  The caller must surface both and must not present the result as fact.
- Always include `mean_confidence`; the caller must surface it.

### `rebuild_practice_db`

- Signature: `rebuild_practice_db(gap_sec: float | None = None) -> dict`.
- Calls `from src.sessionizer import rebuild` with `DEFAULT_SESSION_DB_PATH`
  (`data/practice.sqlite3`), `DEFAULT_SESSION_DIR` (`data/sessions`), and
  `gap_sec or DEFAULT_SESSION_GAP_SEC`.
- Returns `{sessions, notes, events, rebuilt_at_utc}` and the path.
- Never writes SQL itself. Never publishes on validation failure (the
  sessionizer already guarantees this).
- If the rebuild raises, return a structured error; do not swallow it.

### CLI (`src/tutor/tools.py`)

Expose subcommands with JSON stdout so the extension and tests share one entry
point:

```bash
uv run python -m src.tutor.tools query --sql "SELECT ..."
uv run python -m src.tutor.tools stats --scope trailing --trailing-days 14
uv run python -m src.tutor.tools phrase-compare --since 2026-09-01 --min-attempts 3
uv run python -m src.tutor.tools rebuild --gap-sec 300
```

- Errors go to stderr and exit non-zero; stdout stays parseable JSON on success.
- No third-party dependencies; standard library only.

### Pi tool adapter (deferred to TKT-008)

This ticket stops at the JSON CLI. The Pi-facing adapter lives in the
`piano-tutor` workspace as `tutor/extensions/piano-practice.ts` and is built by
[TKT-008](TKT-008-pi-adapter-and-mode-isolation.md). Keeping it out of
`midi-sink/.pi/` prevents the practice tools from registering in normal coding
sessions.

This ticket's contract for that adapter: stable subcommands and JSON stdout as
described above.

## Acceptance criteria

- [ ] `assert_read_only_sql` rejects `INSERT`, `UPDATE`, `DELETE`, `DROP`,
      `ALTER`, `CREATE`, `ATTACH`, `PRAGMA`, and multi-statement input.
- [ ] `open_readonly` refuses to write even when handed an update statement
      (URI `mode=ro`).
- [ ] `practice_query` caps rows, reports truncation, and errors clearly when the
      database is missing.
- [ ] `practice_stats` handles all four scopes and an empty database.
- [ ] `phrase_compare` returns `insufficient_data` entries instead of dropping
      them, and always includes `mean_confidence`, `evidence_tier`, and
      `provisional`.
- [ ] Every value sourced from Tier B tables is labeled `experimental`; facts
      are labeled `fact`. No output conflates the two.
- [ ] `rebuild_practice_db` publishes only validated output (assert by injecting
      invalid input and confirming the prior good DB is preserved).
- [ ] Each CLI subcommand returns valid JSON on success, and non-zero with
      stderr on failure (the TKT-008 adapter depends on this contract).
- [ ] `uv run pytest` passes; new tests are deterministic and need no hardware.
- [ ] `docs/tutor-tools.md` documents each tool and the safety rules.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_dbreadonly.py tests/test_tutor_queries.py -v
uv run python -m src.tutor.tools stats --scope lifetime
uv run python -m src.tutor.tools phrase-compare --min-attempts 3 | head
uv run python -m src.tutor.tools query --sql "DELETE FROM sessions"   # must fail
# adapter/registration is verified in TKT-008 via scripts/piano-pi
uv run pytest
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Coaching storage (TKT-003).
- Score-aware matching (TKT-005).
- Drill lifecycle (TKT-006).
- Adding tables to `practice.sqlite3` or changing the sessionizer.

## References

- `src/sessionizer/sessionizer.py` — `rebuild`, `validate_database`,
  `DEFAULT_DB_PATH`, `DEFAULT_SESSION_GAP_SEC`.
- `src/analyzer/analyzer.py` — `ANALYSIS_VERSION`, `tempo_windows` math, and the
  meaning of `steadiness_score`.
- `docs/sqlite-api-guide.md` — stable tables and under-review caveats.
- Pi docs: `extensions.md`, examples under `examples/extensions/`.

## Work log

### 2026-10-09 — TKT-002 read-only practice tools

Added `src/tutor/`:

- `db.py`: `open_readonly` (SQLite `mode=ro` URI), `connect_readonly`,
  `assert_read_only_sql` (comment stripping, single-statement check, forbidden
  keyword check), `run_query` with Python-side row cap (default 200, hard max
  1000) and truncation reporting, plus `ReadOnlyViolation` / `DatabaseNotFound`.
- `queries.py`: `practice_stats` (`day`/`week`/`lifetime`/`trailing`, Tier A
  facts, experimental `daily_practice_quality` slice, zero-day synthesis) and
  `phrase_compare` (fingerprint grouping, first/last-half steadiness and BPM,
  hesitation delta, `mean_confidence`, trend label, `insufficient_data` kept).
- `tools.py`: JSON CLI (`query`, `stats`, `phrase-compare`, `rebuild`) and
  `rebuild_practice_db`, which calls `src.sessionizer.rebuild` (validated
  candidate before publish) and returns structured errors.
- `docs/tutor-tools.md`: tool reference, safety model, and trust contract.

Tests: `tests/test_tutor_dbreadonly.py` (guard, read-only enforcement, cap) and
`tests/test_tutor_queries.py` (all stats scopes incl. empty DB, phrase
comparison incl. no-window groups, rebuild publish/preserve semantics, CLI JSON
and failure contracts).

Commands run:

```
uv run pytest tests/test_tutor_dbreadonly.py tests/test_tutor_queries.py -q   # 50 passed
uv run python -m src.tutor.tools stats --scope lifetime                      # valid JSON, evidence_tier=fact
uv run python -m src.tutor.tools phrase-compare --min-attempts 3 | head      # valid JSON, evidence_tier=experimental
uv run python -m src.tutor.tools query --sql "DELETE FROM sessions"          # exit 1, stderr error
uv run pytest -q                                                             # 124 passed
```

Notes / follow-ups:

- `practice.sqlite3` is large (~590 MB); `phrase-compare` scans all attempts on
  an unfiltered call. Fine for now; consider a date-window default if latency
  becomes a problem.
- The Pi-facing adapter for these subcommands is still TKT-008.

