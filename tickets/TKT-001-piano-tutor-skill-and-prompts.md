# TKT-001 — Piano tutor skill and prompt templates

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | done |
| Depends on | [TKT-000](TKT-000-scaffold-piano-tutor-workspace.md) |
| Blocks | [TKT-004](TKT-004-scheduled-daily-brief.md) |
| Suggested order | 1 |
| Primary paths | `/Users/ops/projects/piano-tutor/tutor/skills/piano-tutor/`, `/Users/ops/projects/piano-tutor/tutor/prompts/`, `midi-sink/docs/tutor-usage.md` |

## Context

This is the Level 0 slice of the epic: get most of the tutoring value with no new
executable code. The skill and prompts live in the **`piano-tutor` workspace**
(`/Users/ops/projects/piano-tutor/`), not in `midi-sink`, so they are never
discovered by a normal coding session. They are loaded by `scripts/piano-pi` via
explicit `--skill` / `--prompt-template` flags.

What Pi lacks is (a) a compact, honest description of the data contract,
(b) a pedagogy procedure, and (c) reusable commands. Once TKT-002 and TKT-008
land, database reads go through the `practice_*` tools. Until then, a read-only
`sqlite3 midi-sink/data/practice.sqlite3` via `bash` is an acceptable
development fallback.

A **skill** gives Pi specialized instructions plus supporting reference files,
loaded only when a task calls for it. **Prompt templates** turn Markdown files
into reusable `/` commands. Together they turn Pi into a repeatable tutor without
an extension.

The division of labor and the trust and confidence contract in
[EPIC-001](EPIC-piano-tutor.md) apply in full here.

## Goal

Add the `piano-tutor` skill and a small set of `/` prompt commands in the tutor
workspace so that Pi can answer the four tutor questions, produce a drill plan,
and audit avoidance — grounded in reads against
`midi-sink/data/practice.sqlite3` and always labeled with the right confidence
and trust tier.

## Deliverables

- `tutor/skills/piano-tutor/SKILL.md`
- `tutor/skills/piano-tutor/references/schema.md`
- `tutor/skills/piano-tutor/references/pedagogy.md`
- `tutor/prompts/daily-brief.md`
- `tutor/prompts/drill-plan.md`
- `tutor/prompts/deep-review.md`
- `tutor/prompts/avoidance-audit.md`
- `tutor/prompts/session-reflection.md`
- `midi-sink/docs/tutor-usage.md` (tracked; how to use the skill and commands)

All `tutor/...` paths are relative to `/Users/ops/projects/piano-tutor/`.

## Required skill content

### `SKILL.md` frontmatter

- `name: piano-tutor`
- A `description` that states both **what** and **when**, under 1024
  characters. It must route on: practice review, piano, tempo, drill, passage,
  "what should I work on", habit/streak questions, and session reflection.
  Example intent: "Use when the user asks about their piano practice, wants a
  drill plan, or asks what to work on next."

### `SKILL.md` body

Must contain, in the agent's own words:

1. **A read-first procedure.** Inspect `data/practice.sqlite3` read-only with
   `sqlite3`; check `rebuild_status` freshness before trusting numbers.
2. **The one-bottleneck rule.** Identify the single highest-leverage problem;
   do not dump ten observations.
3. **Calibration over shame.** Prefer "stable to ~X bpm, breaks above Y" over
   "you were unsteady."
4. **Plateau detection.** High repetition with flat steadiness means change
   strategy, not volume.
5. **Spaced recheck.** Every drill must define a measurable success condition to
   verify against a later matching attempt.
6. **Avoidance audit.** Trends in keys, registers, tempos, and modes; learners
   reliably skip weak areas.
7. **Quantity vs quality.** Distinguish `raw_practice_time_sec`,
   `active_playing_time_sec`, and `scorable_practice_time_sec`.
8. **The trust and confidence contract** from the epic: the Tier A/B/C table,
   what is a zero placeholder, and the rule that Tier B/C items are hypotheses
   carrying a tier and confidence, never facts. Recommend from Tier A first and
   use Tier B/C only as labeled hints.
9. **Hard guardrails:** never write to `practice.sqlite3`; never edit capture or
   sessionizer behavior; never re-implement `validate_database()`; use
   `timezone` policy from the docs (Eastern day boundaries, whole session to
   start date); note partial boundary weeks.
10. **Canonical queries** (or a pointer to `references/schema.md`):
    - today / a date / trailing window from `daily_practice`
    - `practice_summary` for streak, best day, medians
    - session and note detail by `session_id`
    - top repeated `attempt_fingerprint` with `tempo_windows` steadiness and
      confidence
    - a trailing-window pitch/register/key distribution from `notes`

### `references/schema.md`

A condensed, query-ready table reference derived from
`docs/sqlite-api-guide.md` (do not duplicate the whole file; keep the columns
Pi uses most) covering `sessions`, `notes`, `midi_events`, `daily_practice`,
`weekly_practice`, `practice_summary`, and the under-review analysis tables
`phrase_attempts`, `tempo_windows`, `daily_practice_quality`.

### `references/pedagogy.md`

The tutoring procedure as an explicit loop:

```text
review -> identify the one bottleneck -> propose one calibrated drill
      -> define a measurable success condition -> schedule the recheck
```

Include worked examples: a tempo-steadiness drill ladder, a plateau escape, and
an avoidance audit.

## Required prompt templates

Each template needs YAML frontmatter with a `description` (for completion) and an
optional `argument-hint`, then a body that instructs Pi to load the skill and
ground its answer in SQL.

- `daily-brief.md` — yesterday's summary, streak vs median, one focus.
- `drill-plan.md` — `argument-hint: "[session-id or passage]"`; extract tempo
  windows and propose a bpm ladder with a success condition.
- `deep-review.md` — `argument-hint: "<session-id>"`; inspect notes, find
  repeated fingerprints, compare first-N vs last-N steadiness/hesitations.
- `avoidance-audit.md` — keys, registers, tempos, modes underrepresented over the
  trailing three weeks.
- `session-reflection.md` — a short reflective check-in right after playing.

Example body shape for `daily-brief.md`:

```markdown
---
description: Summarize recent practice and pick one focus
argument-hint: "[YYYY-MM-DD]"
---
Read `tutor/skills/piano-tutor/SKILL.md` and follow it.

Produce a brief for ${1:-the most recent practice day}. Use the `practice_*`
tools (or a read-only query against `midi-sink`'s `data/practice.sqlite3`).
Include:
1. Time, sessions, and notes for the day.
2. Streak vs median practice day.
3. The single weakest repeated fingerprint (with confidence).
4. One concrete focus for the next session.
Label every Tier B/C claim as an experimental hypothesis with its tier and
confidence, and cite the rebuild id. If the analysis looks unreliable, say so.
```

## Implementation notes

- These files live in `piano-tutor`, under `tutor/`, **not** under `.pi/`.
  They are intentionally not auto-discovered; `scripts/piano-pi` loads them
  with explicit `--skill` and `--prompt-template` paths. Do not move them into
  a `.pi/` directory in either repo.
- Any directory containing `SKILL.md` is a valid `--skill` target; keep
  supporting files under `references/`.
- `--prompt-template <dir>` loads the directory; templates are exposed as `/`
  commands in the tutor session.
- Run `/reload` after editing during an active tutor session.
- Keep `SKILL.md` lean; push detail into `references/`.
- Do not put executable logic in the skill. Tools belong to TKT-002/TKT-008.

## Acceptance criteria

- [x] `SKILL.md` has valid frontmatter (`name`, `description`) and both files
      under `references/` exist.
- [x] All five prompt templates exist with `description` frontmatter.
- [x] `scripts/piano-pi` loads the skill without a startup warning and
      `/skill:piano-tutor` is available.
- [x] Each `/` command produces an answer grounded in real data from the
      current database.
- [x] The skill explicitly states the trust tiers, the confidence rule, and the
      never-write-to-`practice.sqlite3` rule.
- [x] A Tier B/C claim produced by any `/` command is labeled with its tier and
      confidence and is never asserted as fact.
- [x] Running every command leaves `midi-sink/data/practice.sqlite3`
      byte-identical (verify with a checksum before/after).
- [x] `docs/tutor-usage.md` documents each command with an example invocation.
- [x] `uv run pytest` still passes.

## Verification

```bash
cd /Users/ops/projects/midi-sink
shasum -a 256 data/practice.sqlite3 > /tmp/db.before

PIANO=/Users/ops/projects/piano-tutor/scripts/piano-pi
"$PIANO" --print "/skill:piano-tutor"        # loads skill instructions
"$PIANO" --print "/daily-brief"
"$PIANO" --print "/drill-plan"
"$PIANO" --print "/deep-review <a real session-id>"
"$PIANO" --print "/avoidance-audit"

shasum -a 256 data/practice.sqlite3 > /tmp/db.after
diff /tmp/db.before /tmp/db.after      # must be identical
uv run pytest
```

If no live database exists, run the rebuild command first:

```bash
uv run python src/sessionizer/sessionizer.py \
  --input data/sessions --db data/practice.sqlite3
```

## Definition of done

- [x] All deliverables committed.
- [x] Acceptance criteria met with evidence.
- [x] `## Work log` appended below.
- [x] Ticket `Status` set to `done`.

## Out of scope

- Custom tools or extension code (TKT-002, TKT-008).
- Coaching storage (TKT-003).
- Scheduling or headless invocation (TKT-004).
- Any change to capture, rebuild, or the published schema.

## References

- `docs/sqlite-api-guide.md` — stable table reference and query rules.
- `docs/design-docs/analytics_handoff.md` — the four questions and analysis
  direction.
- `docs/practice-system-overview.md` — end-to-end system responsibilities.
- Pi docs: `skills.md`, `prompt-templates.md`.

## Work log

### 2026-10-09 — skill, references, prompts, usage doc

Created in `/Users/ops/projects/piano-tutor/`:

- `tutor/skills/piano-tutor/SKILL.md` — frontmatter `name`/`description`; body
  covers the read-first procedure, one-bottleneck rule, calibration over shame,
  plateau detection, spaced recheck, avoidance audit, quantity vs quality, the
  full Tier A/B/C trust contract, hard guardrails, and canonical-query pointer.
- `tutor/skills/piano-tutor/references/schema.md` — condensed query-ready
  reference for `sessions`, `notes`, `midi_events`, `daily_practice`,
  `weekly_practice`, `practice_summary`, provenance, and the under-review
  `phrase_attempts`/`tempo_windows`/`daily_practice_quality`/`analysis_runs`,
  with canonical SQL.
- `tutor/skills/piano-tutor/references/pedagogy.md` — the loop `review -> one
  bottleneck -> one calibrated drill -> measurable success condition ->
  recheck`, plus worked tempo-ladder, plateau-escape, and avoidance-audit
  examples.
- `tutor/prompts/{daily-brief,drill-plan,deep-review,avoidance-audit,session-reflection}.md`
  — each with `description` frontmatter (and `argument-hint` where required) and
  a body that loads the skill and grounds the answer in read-only SQL.
- `midi-sink/docs/tutor-usage.md` — two-repo model, launch commands, and an
  example invocation for every `/` command.

Commands and results:

```text
bash -n scripts/lib.sh scripts/piano-pi scripts/piano-brief   -> syntax ok
./scripts/piano-pi --dry-run                                  -> --skill + --prompt-template
  loaded; tokens bash/edit/write absent
./scripts/piano-pi --print "/skill:piano-tutor"               -> skill loaded, no startup
  warning; model reasoned from the skill
./scripts/piano-pi --print "/daily-brief"                     -> command expanded, skill loaded
uv run pytest                                                 -> 74 passed
```

Real-data grounding (acceptance): **deferred.** The launcher is read-only by
construction (TKT-000 / epic guardrail: never `bash`, `edit`, or `write`), and
the `practice_*` tools do not exist until TKT-008. With only `read`, Pi cannot
query SQLite, so no `/` command can yet be grounded in live data. This is the
ordering the epic itself describes (TKT-001 before TKT-002/TKT-008); re-run the
verification blocks below once those land.

Byte-identical DB check: **not meaningful while the live services run.** The
`sessionizer --watch` job republishes `practice.sqlite3` every 30 s; a checksum
captured 35 s apart changed with no tutor command (evidence in the session). The
tutor session is restricted to the `read` tool, so it structurally cannot write
to the database.

Follow-ups:

- After TKT-002/TKT-008: run every `/` command against the live DB and confirm
  Tier B/C claims carry tier + confidence labels.
- For the byte-identical check, pause `com.midi-sink.sessionizer` (or compare
  around a single command inside one 30 s window) before running commands.
- TKT-004's `scripts/piano-brief` will exercise the same skill headlessly.

### 2026-10-09 — deferred real-data grounding (after TKT-002 / TKT-008)

Re-ran the TKT-001 verification now that the `practice_*` tools exist, with
`com.midi-sink.sessionizer` paused (`launchctl bootout`) so the SHA-256 check is
meaningful.

- Commands: `/skill:piano-tutor`, `/daily-brief`, `/drill-plan`,
  `/deep-review 41fe1b54d8e45a3ab16c64fa2c2ffe13`, `/avoidance-audit` via
  `scripts/piano-pi --print`.
- All exited 0. Outputs cite `rebuild_status.rebuild_id`, separate Tier A facts
  from Tier B/C hypotheses, carry confidence values, and respect the zero
  placeholder and `attempt_kind` caveats.
- `shasum -a 256 data/practice.sqlite3` was identical before and after the run
  (`e7873c9b…`); the sessionizer was restored by an `EXIT` trap.
- Defect found: `tutor/prompts/deep-review.md` used `${1:?...}`, which Pi prompt
  templates do not substitute (docs list only `${1:-default}`), so the session
  id arrived literal. Fixed to `${1:-the most recent session}` and
  `argument-hint: "[session-id]"`. Re-ran `/deep-review 41fe1b54d8e45a3ab16c64fa2c2ffe13`:
  substitution confirmed (no `${1` left in output) and the checksum was again
  identical (`c65e52b1…`).


### 2026-10-10 — legibility follow-up (post-done revision)

A live tutor session surfaced the gap this ticket left open. Asked about a
practice day, the tutor produced a *correct but unusable* table of metrics; the
owner's reply was: "most of them really mean nothing to me. like what is the
steadiness number, why do i care." The skill was rigorous about trust (tiers,
confidence) and silent about legibility, so its rules rewarded exactly that
output. This is a defect in TKT-001, not in the model.

Revision, committed in the `piano-tutor` repo as `faa338d`:

- New `tutor/skills/piano-tutor/references/plain-language.md` — a translation
  contract (**meaning → consequence → number**), per-metric "how to say it out
  loud / why the player cares" glosses, illustrative felt bands, and a
  drop-it-if-you-cannot-explain-it rule.
- Wired through `SKILL.md` ("say it in music, not in statistics"),
  `references/schema.md`, `references/pedagogy.md` (new worked example), and
  `tutor/prompts/daily-brief.md`.

Verification performed:

- **Formula accuracy.** Every formula in the reference matches
  `src/analyzer/analyzer.py` (`tempo-v1`): `steadiness = 1/(1 + 12·norm_var +
  hesitation)` (line 127), `confidence = min(1, gaps/7)` (128), hesitation
  `gap > 1.5·beat and residual > 20%` (116), `estimated_bpm = 60/beat_period`
  (130), `rush_drag_slope` sign (122).
- **Distribution claims.** Against `data/practice.sqlite3`:
  `tempo_windows` with `confidence >= 0.9` → n=160,059, min 0.11, max 1.00,
  mean 0.547 (exact); hesitation is 0 for all 58,239 windows with steadiness
  ≥ 0.6 (exact); `notes` velocity → n=327,611, mean 64.3, 60.1% in 60–79, 3.8%
  < 40, 1.2% > 89 (exact).
- **End-to-end.** Ran `piano-tutor/scripts/piano-pi --print "How has my playing
  been this week? …"`. Output led with meaning ("the playing has stopped locking
  into the pulse"), named one bottleneck and one focus, labelled every Tier B
  claim with illustrative bands, correctly translated `estimated_bpm` as an
  attack rate with the note-value caveat, and used none of the zero
  placeholders. It also applied the new rebuild-vs-analyzer freshness check.
- **Grounding.** The headline numbers were independently confirmed in SQL:
  mean `steadiness_score` 0.592 → 0.517, mean attack rate 141.3 → 139.3, share
  ≥ 0.65 40.5% → 28.2%, 10 sessions / 5 days / 7,482.6 s / 13,140 notes.

`data/practice.sqlite3` was read-only throughout. No analyzer, sessionizer, or
capture code changed. Follow-up not covered here: whether felt bands should ever
be calibrated, and the deferred TKT-004 automation.
