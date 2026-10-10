# TKT-004 — Scheduled daily coaching brief

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | backlog (deferred 2026-10-10 — owner does not want a scheduled brief until the tutor's advice quality improves) |
| Depends on | [TKT-001](TKT-001-piano-tutor-skill-and-prompts.md), [TKT-003](TKT-003-coaching-artifact-store.md), [TKT-008](TKT-008-pi-adapter-and-mode-isolation.md) |
| Blocks | [TKT-006](TKT-006-closed-loop-drill-tracking.md) |
| Suggested order | 2 |
| Primary paths | `src/tutor/daily_brief.py`, `scripts/tutor-daily-brief`, `launchd/com.midi-sink.tutor.plist`, `docs/launchd-services.md`, `tests/test_tutor_daily_brief.py` |

## Context

This is the Level 2 slice of the epic. The repo already runs three `launchd`
agents: recorder, sessionizer, and Datasette. Adding a fourth that runs once
after a typical practice day turns Pi from an on-demand assistant into an
**observant practice partner**: it produces a brief you read before the next
session.

The brief is generated headlessly with `pi --print`, written to the coaching
store from TKT-003, and must never corrupt or depend on writing the practice
database.

## Goal

A scheduled job that:

1. ensures the practice database is fresh (rebuilds if needed),
2. gathers the day's facts plus the weakest repeated passages,
3. invokes Pi with the `daily-brief` prompt from TKT-001,
4. stores the resulting brief and an audit row in the coaching store,
5. logs the outcome and exits cleanly.

## Deliverables

- `src/tutor/daily_brief.py` — orchestrator, importable and testable
- `scripts/tutor-daily-brief` — tracked shell entry point
- `launchd/com.midi-sink.tutor.plist` — local install artifact (see note)
- `docs/launchd-services.md` — new section for the tutor job
- `tests/test_tutor_daily_brief.py` — deterministic tests with a fake Pi runner
- `docs/tutor-usage.md` — how to read and regenerate a brief

## Pipeline

```text
scripts/tutor-daily-brief
  └─ python -m src.tutor.daily_brief
       ├─ 1. rebuild practice.sqlite3 via sessionizer.rebuild()   (validated)
       ├─ 2. read facts: daily_practice, practice_summary, phrase_compare
       ├─ 3. build the daily-brief prompt (TKT-001 template)
       ├─ 4. run `pi --print` with the prompt
       ├─ 5. upsert brief + tutor_run into data/coaching/coaching.sqlite3
       └─ 6. append a line to data/logs/tutor.log
```

## Design

### Rebuild step

- Call `sessionizer.rebuild(DEFAULT_SESSION_DIR, DEFAULT_DB_PATH, gap_sec)` —
  never write SQL. `gap_sec` defaults to `DEFAULT_SESSION_GAP_SEC` and is
  configurable via `--gap-sec`.
- Add `--no-rebuild` to trust an already-fresh database (useful for tests and
  manual runs). When used, still read `rebuild_status` and record the rebuild id.
- If the rebuild fails, log the error and exit non-zero **without** writing a
  brief. Do not fall back to stale data silently.

### Input gathering

Reuse TKT-002's Python functions directly (import, not subprocess):
`practice_stats(scope="day", ...)`, `practice_summary`, and
`phrase_compare(since=..., min_attempts=3)`.

The prompt must include:

- the target `practice_date` (default: today Eastern, or the latest practiced day);
- total time / session / note counts, and `active_playing_time_sec` /
  `scorable_practice_time_sec` from `daily_practice_quality` when present;
- streak vs median from `practice_summary`;
- the top three repeated fingerprints by attempt count, each with mean
  confidence, `evidence_tier`, and `provisional`;
- the `source_rebuild_id` and `analysis_run_id`.

The brief must **separate facts from hypotheses**: practice time, counts, and
streaks are stated plainly; anything from `phrase_attempts`/`tempo_windows` or
prototype matching is written as a labeled experimental hypothesis with its
confidence. A day with only facts must still produce a useful brief.

### Pi invocation

- Command: `piano-tutor/scripts/piano-pi --print <prompt>` (single source of
  truth for the tutor's Pi invocation: `-na -nc -ns -np -ne`, explicit
  `--skill` / `--prompt-template` / `-e`, and a `--tools` allowlist).
- Restrict tools: `practice_query,practice_stats,phrase_compare,read` (plus
  `passage_progress` / `drill_*` once TKT-005/TKT-006 land). Do **not** grant
  `bash`, `edit`, or `write`, so the headless brief cannot touch code or the
  database.
- Timeout the subprocess (e.g. `--timeout-sec 180`, default 180); on timeout,
  log and exit non-zero without writing a partially generated brief.
- Capture stdout as the brief body; treat empty stdout as a failure.
- Make the Pi command injectable (a `runner` callable or `--pi-command`) so tests
  do not invoke a real model.

### Storage

- Upsert by `practice_date` into `briefs` (one brief per day; a re-run
  supersedes). Write a `tutor_runs` row with `mode='daily-brief'`, the model
  name if known, and the input JSON.
- Also write `data/coaching/<practice_date>-brief.md` for easy reading.
  `data/coaching/` is gitignored by TKT-003.
- Validate the store before writing and after writing.

### launchd job

- Create `launchd/com.midi-sink.tutor.plist` mirrored on
  `com.midi-sink.sessionizer.plist`: `ProgramArguments` point at
  `scripts/tutor-daily-brief`, `WorkingDirectory` at the repo root, logs to
  `data/logs/tutor.log` and `data/logs/tutor.error.log`.
- `RunAtLoad` false; `KeepAlive` false; `StartCalendarInterval` around 22:30
  local. This is an interval job, not a watchdog.
- `launchd/` is gitignored, matching the three existing services. Do not add
  ignore exceptions. Document installation in tracked
  `docs/launchd-services.md`.

### Logging and idempotency

- Append one structured line per run to `data/logs/tutor.log`: timestamp,
  `practice_date`, rebuild id, brief id, status, duration.
- Running twice for the same day replaces the brief and appends a new
  `tutor_runs` row. No duplicates in `briefs`.
- Exit codes: `0` success, `1` rebuild failure, `2` Pi failure/timeout,
  `3` store validation failure.

## Tests (`tests/test_tutor_daily_brief.py`)

- Happy path with a fake runner and `--no-rebuild` against a fixture database:
  asserts a `briefs` row, a `tutor_runs` row, and the markdown file.
- Re-run for the same day supersedes the brief and does not duplicate.
- Rebuild failure → no brief written, exit code `1`.
- Pi runner failure or timeout → no brief written, exit code `2`.
- Empty day (valid empty database) → still produces a brief with a clear
  "no practice recorded" framing.
- Prompt assembly includes the rebuild id, the top fingerprints, and confidence.
- All tests use `tmp_path`, a fixture SQLite, and a fake runner; no network or
  model calls.

## Acceptance criteria

- [ ] Orchestrator is importable and has no side effects on import.
- [ ] Rebuild is only ever performed through `sessionizer.rebuild()`.
- [ ] `practice.sqlite3` is opened read-only for fact gathering and is never
      modified by tutor code.
- [ ] A brief is produced for the requested day and stored in the coaching
      store and as markdown.
- [ ] Every Tier B/C statement in the brief is labeled with its tier and
      confidence; no derived claim is presented as fact.
- [ ] Re-running supersedes rather than duplicates.
- [ ] Failures never write a partial brief and never leave the previous brief
      corrupted.
- [ ] `launchd/com.midi-sink.tutor.plist` lints with `plutil -lint`.
- [ ] `docs/launchd-services.md` documents install, kickstart, and logs.
- [ ] `uv run pytest` passes.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_daily_brief.py -v
uv run python -m src.tutor.daily_brief --no-rebuild --date 2026-09-10 --dry-run
uv run python -m src.tutor.daily_brief --no-rebuild --date 2026-09-10
sqlite3 data/coaching/coaching.sqlite3 "SELECT practice_date, length(body_md) FROM briefs;"
plutil -lint launchd/com.midi-sink.tutor.plist
uv run pytest
```

Manual launchd install (macOS GUI session only):

```bash
cp launchd/com.midi-sink.tutor.plist "$HOME/Library/LaunchAgents/"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.tutor.plist"
launchctl kickstart -k gui/$(id -u)/com.midi-sink.tutor
launchctl print gui/$(id -u)/com.midi-sink.tutor
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Deciding whether a drill succeeded (TKT-006).
- Score-aware passage naming (TKT-005).
- Notifications, email, or phone delivery.
- Changing existing launchd services.

## References

- `docs/launchd-services.md` — existing service model, locks, logging, recovery.
- `launchd/com.midi-sink.sessionizer.plist` — plist template to mirror.
- `src/service_status.py`, `scripts/status-services` — service health dashboard.
- `piano-tutor/tutor/prompts/daily-brief.md` — the prompt produced by TKT-001.
- Pi docs: `cli.md` (`--print`, `--tools`), `cli-integration.md`.

## Work log

### 2026-10-10 — deferred by owner

TKT-004 was `ready` with all dependencies done, but the owner deferred it:
a scheduled headless brief adds automation on top of a tutoring layer whose
advice is not yet landing. Rationale recorded in the epic ticket map.

Consequences recorded:

- [TKT-006](TKT-006-closed-loop-drill-tracking.md) and
  [TKT-007](TKT-007-tutor-docs-and-agents-contract.md) are now `blocked`.
- `src/tutor/daily_brief.py`, `scripts/tutor-daily-brief`, and
  `launchd/com.midi-sink.tutor.plist` were **not** created; the fourth launchd
  agent does not exist.
- No code, tests, or docs in this ticket changed. This entry is status only.

Resume trigger: the tutor's responses are judged musically useful in an
interactive session, at which point revisit this ticket as written.
