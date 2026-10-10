# EPIC-001 — Pi as a Personal Piano Tutor

| Field | Value |
| --- | --- |
| Status | in-progress — Level 0/1 done; TKT-004 deferred 2026-10-10 |
| Created | 2026-10-09 |
| Depends on | — (additive; does not alter the capture or rebuild paths) |
| Tickets | TKT-000 … TKT-008 |

## Summary

Make Pi act as a personal piano tutor on top of the local-first `midi-sink`
pipeline. The pipeline already captures raw MIDI, rebuilds a validated SQLite
analytics database, derives tempo/phrase analysis, and supports reference-score
matching. What is missing is the reasoning layer that turns those measurements
into explanations, diagnoses, and the next concrete thing to practice.

The core insight:

> The pipeline records and measures. Pi reasons, explains, and decides what you
> should do next.

This epic adds that reasoning layer without touching the recorder, the
sessionizer, or the published analytics contract. Pi reads derived data, asks
good questions, and writes its own coaching artifacts to a separate store.

## The four questions a tutor must answer

From `docs/design-docs/analytics_handoff.md`:

1. What did I practice?
2. What got better?
3. What am I avoiding?
4. What should I work on next?

Every ticket in this epic exists to make Pi answer one or more of these well.

## Architectural principle: division of labor

| Layer | Owns | Must NOT be moved into Pi |
| --- | --- | --- |
| `src/daemon.py` + JSONL | durable append-only raw capture | — |
| `src/sessionizer/` | sessions/notes/events, daily/weekly/summary rollups, validation, publish | — |
| `src/analyzer/` (`tempo-v1`) | `phrase_attempts`, `tempo_windows`, `daily_practice_quality` | — |
| `src/phrase_map/` | reference-score import/match, passage proposals, review + gate | — |
| **Pi + `src/tutor/`** | questions, diagnosis, drill plans, explanation, reflection, scheduling | parsing MIDI, rebuilding tables, re-deriving rollups, grading by ear |
| `piano-tutor` (Pi surface) | skill, prompts, tool adapter, isolated launchers | any pipeline code or data writes |

Pi may call the sessionizer rebuild (which self-validates) and may read the
database read-only. Pi never mutates `practice.sqlite3` and never re-implements
`validate_database()`.

## Target architecture

Two repos, two personas. Code/data in `midi-sink`; Pi runtime surface in
`piano-tutor`.

```text
midi-sink (code + data)                         piano-tutor (Pi runtime surface)
──────────────────────                          ───────────────────────────────
 src/tutor/         ◄── python -m ────────────── tutor/extensions/piano-practice.ts
 tests/test_tutor_*                              tutor/skills/piano-tutor/
 data/practice.sqlite3  ◄── read-only ─────────  tutor/prompts/
 data/coaching/         ◄── read/write ────────  scripts/piano-pi  (isolated launch)
 tickets/                                        scripts/piano-brief

launchd: recorder ──► data/sessions/*.jsonl
launchd: sessionizer --watch ──► data/practice.sqlite3 (validated)
launchd: tutor ──► scripts/piano-brief ──► headless Pi (read-only tools)

coding sessions:  pi in midi-sink    (AGENTS.md, no tutor resources)
tutor sessions:   scripts/piano-pi   (-na -nc -ns -np -ne; read-only tools)
```

### Repository and workspace layout

| Repo | Contains | Coding sessions | Pi discovery |
| --- | --- | --- | --- |
| `midi-sink` | `src/tutor/`, `tests/test_tutor_*.py`, `data/practice.sqlite3`, `data/coaching/`, `tickets/` | Yes — the code repo | No tutor resources |
| `piano-tutor` | `tutor/skills/`, `tutor/prompts/`, `tutor/extensions/`, `scripts/` | Rarely; config edits only | None by default; explicit flags only |

Rules:

- Tutor resources must **never** live in a `.pi/` discovery path in either
  repo. `scripts/piano-pi` loads them with explicit `--skill`,
  `--prompt-template`, and `-e` flags.
- `midi-sink` stays a code repo; `piano-tutor` stays a config/launcher repo
  with no Python package and no build step.
- `src/tutor/` imports `src.sessionizer`, which is why it stays in `midi-sink`.

## Data contracts available today

| Purpose | Tables / artifacts | Tier | Notes |
| --- | --- | --- | --- |
| Habit / consistency | `daily_practice`, `weekly_practice`, `practice_summary` | A | `practice_summary` is authoritative for streaks and medians |
| Musical detail | `sessions`, `notes`, `midi_events` | A | Pi can group onsets, detect chords/scales, compare dynamics in Python |
| Tempo diagnosis | `phrase_attempts`, `tempo_windows`, `daily_practice_quality` | B | Experimental — see trust contract |
| Score-aware | `data/phrase-map-prototype/matches.json`, `passage-proposals.json`, `gate-scores.json`, `review.html` | C | Prototype; never written to the production DB |
| Provenance | `analysis_runs`, `rebuild_status`, `rebuild_sources` | A | Use to cite which rebuild/analysis produced a claim |

## Trust and confidence contract (applies to every ticket)

The user is **not yet confident in the higher-order analysis**. Phrase
segmentation, tempo estimation, fingerprints, and score matching may be wrong.
Treat them as hypotheses to consider, never as measurements of truth. The
guiding principle:

> Facts are trustworthy. Derived musical interpretation is experimental.
> Recommendations may use experiments as hints, but must say so.

### Trust tiers

| Tier | Sources | How Pi may use it |
| --- | --- | --- |
| **A — Facts** | `sessions`, `notes`, `midi_events`, `daily_practice`, `weekly_practice`, `practice_summary`, `rebuild_status`, `rebuild_sources` | State as fact. Counts, times, dates, and rollups are trustworthy. |
| **B — Experimental** | `phrase_attempts`, `tempo_windows`, `daily_practice_quality` | Present as a *hypothesis with confidence*. Never the sole basis for advice. |
| **C — Prototype** | `data/phrase-map-prototype/*` (matches, proposals, gate scores) | Present as *provisional*, and only once the human gate has passed. Optional. |

Rules:

- On conflict, Tier A wins. If derived analysis contradicts the facts, trust the
  facts and say the analysis looks unreliable there.
- Every Tier B/C claim carries a tier label and a confidence value.
- The tutor must stay useful with **only** Tier A. Tier B/C are enrichment.
- Prefer no answer over a confident-sounding answer built on shaky analysis.
- Never promote, rename, or "fix up" Tier B/C data to look like Tier A.

These are hard rules for anything Pi says or writes:

- `phrase_attempts`, `tempo_windows`, and `daily_practice_quality` are marked
  **under review** in `docs/sqlite-api-guide.md`. Prefer core tables when they
  answer the question; label tempo/phrase claims as heuristic.
- `phrase_attempts.attempt_kind` is always `"unknown"` today. Do not present a
  detected kind.
- `daily_practice_quality.productive_repetition_count`,
  `stuck_repetition_count`, `drill_time_sec`, and `run_time_sec` are zero
  placeholders. Never present them as implemented classifiers.
- `estimated_bpm` comes from onset-gap statistics, not a score or metronome.
- `steadiness_score` measures timing consistency under a heuristic; it is not a
  musical accuracy grade.
- `attempt_fingerprint` summarizes pitch intervals and note count. It does not
  establish a named piece or verified repetition identity.
- Sessions are inactivity-delimited practice periods, not pieces or phrases.
- Daily/weekly rollups use `America/New_York` and assign a whole session to its
  start date. A session spanning midnight is not split.
- Empty rebuilds are valid. Zero rows is not an error.
- Always report a confidence value **and trust tier** alongside any Tier B/C
  claim, and say "heuristic"/"experimental" when the source is the analyzer.

## Ticket map

| Ticket | Title | Level | Status | Depends on | Delivers |
| --- | --- | --- | --- | --- | --- |
| [TKT-000](TKT-000-scaffold-piano-tutor-workspace.md) | Scaffold the `piano-tutor` workspace | 0 | done | — | `piano-tutor` repo, launchers, layout |
| [TKT-001](TKT-001-piano-tutor-skill-and-prompts.md) | Piano tutor skill and prompt templates | 0 | done | TKT-000 | `piano-tutor/tutor/skills/`, `tutor/prompts/` |
| [TKT-002](TKT-002-read-only-practice-tools.md) | Read-only practice data tools | 1 | done | — | `src/tutor/` query/stats/compare CLI |
| [TKT-003](TKT-003-coaching-artifact-store.md) | Coaching artifact store | 1 | done | — | `src/tutor/store.py`, `data/coaching/` |
| [TKT-008](TKT-008-pi-adapter-and-mode-isolation.md) | Pi tool adapter and mode isolation | 1 | done | TKT-000, TKT-002 | `piano-tutor/tutor/extensions/`, guard |
| [TKT-004](TKT-004-scheduled-daily-brief.md) | Scheduled daily coaching brief | 2 | **deferred** | TKT-001, TKT-003, TKT-008 | `src/tutor/daily_brief.py`, launchd job |
| [TKT-005](TKT-005-score-aware-coaching.md) | Score-aware coaching via phrase_map **(optional)** | 3 | backlog | TKT-002, TKT-003, TKT-008 | `src/tutor/score_aware.py`, passage progress tool |
| [TKT-006](TKT-006-closed-loop-drill-tracking.md) | Closed-loop drill tracking and recheck | 3 | blocked | TKT-003, TKT-004 | `src/tutor/drills.py`, assign/review tools |
| [TKT-007](TKT-007-tutor-docs-and-agents-contract.md) | Tutor docs and AGENTS contract | 3 | blocked | all | both `AGENTS.md`, `README.md`, `docs/tutor-*.md`, guardrail tests |

Status snapshot (2026-10-10): **5 done, 1 deferred, 1 backlog, 2 blocked.**
The epic's reasoning layer is functional but unproven in use; see the deferral
note below before starting new tickets.

## Recommended execution order

There are now two repos, so "one at a time" still applies, but two independent
threads exist: the **code thread** (`midi-sink`) and the **surface thread**
(`piano-tutor`). TKT-000 unblocks the surface thread.

```text
TKT-000 ──┬─► TKT-001 ────────────────┐
          └─► TKT-008 ◄── TKT-002 ────┤
                        │             ├─► TKT-004 ──► TKT-006 ──┐
TKT-003 ────────────────┴─────────────┘         (deferred)      ├─► TKT-007
                        │                                       │
TKT-002 ──► TKT-005 ─ ─ ┴ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘  (TKT-005 optional)
```

Suggested sequence: **TKT-000 → TKT-001 → TKT-003 → TKT-002 → TKT-008 → TKT-004
→ TKT-006 → TKT-005 → TKT-007**.

That sequence is now paused at TKT-004; see the deferral note below. The
remaining executable order is: land the TKT-001 legibility follow-up, then
optionally TKT-005 after the `phrase_map` human gate.

- TKT-000 first: it creates the workspace the surface tickets write into.
- TKT-001 (skill) and TKT-002/TKT-003 (code) can be done in any order once
  TKT-000 exists. Do not run TKT-002 and TKT-003 concurrently: both create the
  `src/tutor/` package in `midi-sink`.
- TKT-008 needs TKT-000 and TKT-002; it wires the tools into Pi.
- TKT-003 is on the critical path (it blocks TKT-004 and TKT-006).
- TKT-004 needs TKT-001, TKT-003, and TKT-008.
- TKT-005 is optional and gated by the `phrase_map` human gate; it must not gate
  anything else.
- TKT-006 needs TKT-003 and TKT-004; TKT-005 enriches it but is not required.
- TKT-007 comes last and documents both repos.

### Deferral note — 2026-10-10

TKT-004 was `ready` and fully unblocked but was deferred by the owner. A
scheduled daily brief is more automation on top of a tutoring layer whose advice
is not yet landing in practice: an interactive session produced a correct but
illegible table of metrics, and the owner's response was "most of them really
mean nothing to me." Adding a fourth launchd job would not fix that.

What this changes in the graph:

- TKT-006 and TKT-007 are `blocked`; the epic's Level 2/3 work is parked.
- The remaining substantive option is **TKT-005**, which is still gated on the
  `phrase_map` human gate (`data/phrase-map-prototype/gate-scores.json` does not
  exist, so the gate has never been run). It may now be the better next step,
  because naming real passages is what makes coaching actionable — but it needs
  ~40–60 manual labels first and remains optional.
- No ticket may be reordered around the deferral without updating this note.

The active work item between now and any resumption is **TKT-001 follow-up**:
landing and validating the "translate before you quantify" skill revision
(`piano-tutor/tutor/skills/piano-tutor/references/plain-language.md`). That is
what makes the existing tutor usable, and it is a prerequisite for judging
whether any of the deferred automation is worth building.

### Where a ticket's files land

- `midi-sink` tickets always write under `midi-sink/` (paths are repo-relative).
- Surface tickets write under `/Users/ops/projects/piano-tutor/`; their ticket
  bodies use `piano-tutor/...` or `tutor/...` paths and state the repo.
- Cross-repo tickets (TKT-004, TKT-005, TKT-006) touch Python in `midi-sink` and
  the adapter/skill in `piano-tutor`; commit in each repo separately.

## Cross-cutting guardrails

- **Raw capture is the source of truth.** Do not edit `src/record.py`,
  `src/daemon.py`, capture JSONL semantics, or `src/sessionizer/` behavior.
- **Never write to `practice.sqlite3`.** Rebuilds are destructive full rebuilds
  driven by the sessionizer; any tutor-owned state goes in `data/coaching/`.
- **Never bypass validation.** If a rebuild is needed, call
  `sessionizer.rebuild()` (which validates before publishing) rather than
  writing SQL.
- **Keep the published schema stable.** This epic adds no tables to
  `practice.sqlite3`.
- **Prefer `validate_database()`** over duplicating artifact-health checks.
- **Generated data is not source.** Add `data/coaching/` and any new runtime
  artifacts to `.gitignore`; do not commit SQLite files or logs.
- **Hands-off hardware in tests.** MIDI/hardware behavior stays behind fakes or
  mocks so `uv run pytest` stays deterministic.
- **Narrow changes.** One ticket, one branch/PR, one concern. Do not refactor
  the pipeline while adding the tutor.
- **`launchd/` is gitignored.** Existing service plists are local install
  artifacts. Follow the same convention; document installation in tracked
  `docs/launchd-services.md`.
- **Two repos, no conflation.** Code/data in `midi-sink`; Pi surface in
  `piano-tutor`. Tutor resources never live in a `.pi/` discovery path. Tutor
  sessions are launched only via `piano-tutor/scripts/piano-pi`, which excludes
  `bash`, `edit`, and `write`.
- **Where to code.** Coding sessions run in `midi-sink`. `piano-tutor` is
  configuration and launchers, not an application.

## How to work these tickets

1. Pick a ticket whose `Depends on` tickets are `done`.
2. Read the ticket fully, then read every doc it references.
3. Set the ticket `Status` to `in-progress` in its header table.
4. Implement only the stated deliverables. Stay inside the declared paths.
5. Run the ticket's verification commands and `uv run pytest`.
6. Append a short `## Work log` entry: date, what changed, commands run,
   results, and any follow-ups discovered.
7. Set `Status` to `done` (or `blocked` with the reason) and update the epic's
   ticket map if the dependency graph changed.

Status values: `backlog`, `ready`, `in-progress`, `blocked`, `done`.

## Epic definition of done

- [ ] TKT-000 … TKT-008 are `done`.
- [ ] `uv run pytest` passes.
- [ ] A Pi session can answer all four tutor questions grounded in the database,
      citing confidence where relevant.
- [ ] Pi can produce a daily coaching brief that names one focus and one drill.
- [ ] Drill outcomes are tracked and rechecked against later playing.
- [ ] No changes to capture, rebuild, or published-schema behavior.
- [ ] `practice.sqlite3` is never written by tutor code.

## Out of scope

- Audio/acoustic analysis, transcription, or instrument tone grading.
- Automatic score digitization; `phrase_map` consumes existing reference MIDI.
- Cloud sync, accounts, or multi-user support.
- Replacing the calendar or session-explorer frontends.
- Promoting any prototype analyzer into the production rebuild schema (that
  requires its own human gate and a separate epic).
