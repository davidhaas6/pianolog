# Tutor practice tools

Read-only, typed access to the `midi-sink` practice analytics database for the
Pi piano tutor. The Python implementation lives in `src/tutor/` and is exposed
to Pi through a JSON CLI:

```bash
uv run python -m src.tutor.tools <command> [options]
```

The Pi tool adapter in the `piano-tutor` workspace (TKT-008) calls these
subcommands and returns their JSON stdout unchanged. Command names and JSON
shapes are therefore a stable contract.

## Safety model

- The database is opened with SQLite's `mode=ro` URI, so the OS rejects writes
  even if the SQL guard is bypassed.
- `assert_read_only_sql` accepts only a single `SELECT` or `WITH` statement.
  Comments are stripped, multiple statements are rejected, and forbidden
  keywords (`ATTACH`, `PRAGMA`, `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`,
  `CREATE`, `REPLACE`, `VACUUM`, and the transaction verbs) are rejected
  anywhere in the statement.
- The guard is conservative: it rejects forbidden keywords even inside string
  literals and treats semicolons inside literals as statement separators.
- Row caps are applied in Python by fetching one extra row. The caller's SQL is
  never rewritten with a `LIMIT`.
- Nothing in `src/tutor/` opens `practice.sqlite3` for writing. Rebuilds go
  through `src.sessionizer.rebuild`, which validates a candidate before
  publishing.

Tutor-owned state is stored separately in `data/coaching/` (TKT-003). It never
lives in `practice.sqlite3`, which the sessionizer destructively rebuilds.

## Trust contract

- **Tier A / facts:** `practice_stats` reads `daily_practice`,
  `weekly_practice`, and `practice_summary`. Results carry
  `"evidence_tier": "fact"` and a `source_rebuild_id` from `rebuild_status`.
- **Tier B / experimental:** `phrase_compare` reads `phrase_attempts` and
  `tempo_windows`. Results carry `"evidence_tier": "experimental"` and
  `"provisional": true`, and every group includes `mean_confidence`.
- A `daily_practice_quality` slice returned by `practice_stats` is labeled
  `"evidence_tier": "experimental"` with `"provisional": true`.
- Never present Tier B output as fact. The fingerprint is an opaque id, not a
  named piece or a verified repetition.

## `practice_query`

Run a guarded read-only query. Returns the column names, up to `--max-rows`
rows, and whether the result was truncated (default 200, hard max 1000).

```bash
uv run python -m src.tutor.tools query \
  --sql "SELECT practice_date, total_session_time_sec FROM daily_practice ORDER BY practice_date DESC"
```

Output:

```json
{
  "columns": ["practice_date", "total_session_time_sec"],
  "rows": [{"practice_date": "2026-09-03", "total_session_time_sec": 600.0}],
  "row_count": 1,
  "max_rows": 200,
  "truncated": false
}
```

Rejected input exits non-zero with a message on stderr:

```bash
uv run python -m src.tutor.tools query --sql "DELETE FROM sessions"
# error: only SELECT or WITH statements are allowed, got: 'DELETE'
```

## `practice_stats`

Tier A rollups.

| Scope | Source | Default |
| --- | --- | --- |
| `day` | `daily_practice` | most recent practiced day |
| `week` | `weekly_practice` | latest week |
| `lifetime` | `practice_summary` | the `id = 'summary'` row |
| `trailing` | `daily_practice` window | last 14 days, zero days included |

```bash
uv run python -m src.tutor.tools stats --scope trailing --trailing-days 14
uv run python -m src.tutor.tools stats --scope day --since 2026-09-01
uv run python -m src.tutor.tools stats --scope week --since 2026-09-01
uv run python -m src.tutor.tools stats --scope lifetime
```

Every result includes `"evidence_tier": "fact"` and `source_rebuild_id`. The
`day` result may include a `quality` object sourced from
`daily_practice_quality`; it is labeled `"evidence_tier": "experimental"`. The
`trailing` result contains a synthesized `days` list so zero-practice days are
visible, plus `summary` and `streak` context.

## `phrase_compare`

Group repeated `attempt_fingerprint` values and compare their steadiness over
time. This is a Tier B tool.

```bash
uv run python -m src.tutor.tools phrase-compare --min-attempts 3
uv run python -m src.tutor.tools phrase-compare --since 2026-09-01 --limit 10
```

Options:

- `--since YYYY-MM-DD` — include attempts on or after that Eastern date.
- `--min-attempts N` — minimum attempts per fingerprint (default 3).
- `--limit N` — maximum groups returned (default 20).

Each group contains:

- `attempt_fingerprint` (verbatim), `attempt_count`, `first_started_at`,
  `last_started_at`, `note_count`, `pitch_min`, `pitch_max`;
- median steadiness and estimated BPM over the first and last halves of the
  group's `tempo_windows`, plus `steadiness_delta` and `hesitation_delta`;
- `mean_confidence`;
- `trend` — `improving`, `flat`, `regressing`, or `insufficient_data`;
- `evidence_tier: "experimental"` and `provisional: true`.

A group with no `tempo_windows` rows is kept, not dropped, with
`trend: "insufficient_data"` and `mean_confidence: 0`. In that case the BPM
medians fall back to per-attempt `inferred_bpm`.

## `rebuild_practice_db`

Run the validated sessionizer rebuild on demand.

```bash
uv run python -m src.tutor.tools rebuild --gap-sec 300
```

Options: `--gap-sec`, `--input`, and `--db` (defaults: the repository's
`data/sessions/` and `data/practice.sqlite3`).

The sessionizer writes a candidate database, runs `validate_database()`, and
only publishes if validation passes. A validation or parse error is returned as
structured JSON with `"ok": false` and leaves the previous database untouched.
The tool never issues SQL writes itself.

## Error behavior

- Success: one JSON document on stdout, exit code 0.
- Failure: message on stderr, exit code 1, no partial JSON on stdout.
- A missing database raises a clear "practice database not found" error.
