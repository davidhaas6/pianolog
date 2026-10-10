# TKT-007 — Tutor docs and AGENTS contract

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | blocked — cannot land until [TKT-004](TKT-004-scheduled-daily-brief.md) / [TKT-006](TKT-006-closed-loop-drill-tracking.md) resolve (2026-10-10) |
| Depends on | TKT-000 … TKT-008 |
| Blocks | — |
| Suggested order | 4 (last) |
| Primary paths | `midi-sink/AGENTS.md`, `piano-tutor/AGENTS.md`, `README.md`, `docs/architecture.md`, `docs/tutor-usage.md`, `tests/test_tutor_guardrails.py` |

## Context

The tutor layer adds a new concern and a new boundary to a repo whose `AGENTS.md`
is explicit about pipeline separation: capture, sessionization, analytics,
validation, and export are distinct concerns, and raw capture is the durable
source of truth. Once `src/tutor/` and the coaching store exist, future agents
need the same clarity: what the tutor may and may not do, where its state lives,
and how it relates to the analytics database.

There are now **two repos with two different `AGENTS.md` files**:
`midi-sink` (code + data) and `piano-tutor` (Pi runtime surface). Future agents
must land in the right one and not conflate the tutor with a coding assistant.
That separation is part of the contract this ticket documents.

This ticket consolidates documentation and adds a small guardrail test suite so
the boundary is enforced, not just described.

## Goal

1. Document the tutor layer, its commands, and its data contract.
2. Extend both `AGENTS.md` files with the tutor boundary and the two-repo split.
3. Add deterministic guardrail tests that fail if a future change crosses the
   boundary.

## Deliverables

- `docs/tutor-usage.md` — complete user/agent guide (may exist from earlier
  tickets; this ticket finalizes it).
- `docs/tutor-tools.md` — tool reference (finalized).
- `docs/tutor-coaching-store.md` — store reference (finalized).
- `docs/architecture.md` — add `src/tutor/` to the module map and the data-flow
  diagram, clearly marked as a read-only consumer that writes a separate store.
- `README.md` — a short "Pi as a piano tutor" section linking the docs and
  tickets.
- `AGENTS.md` (midi-sink) — a new "Tutor boundary" subsection under the
  pipeline-boundary guidance and the Agent-Specific Instructions, including the
  two-repo split.
- `piano-tutor/AGENTS.md` — finalize the workspace guide created in TKT-000.
- `tests/test_tutor_guardrails.py` — deterministic boundary tests.

## Required `AGENTS.md` additions

Under the existing pipeline-boundary guidance, add words to this effect:

- `src/tutor/` is the Pi tutoring layer. It **reads** `practice.sqlite3`
  read-only, may invoke `sessionizer.rebuild()` (which validates), and writes
  only to `data/coaching/`.
- Tutor code must never add tables to `practice.sqlite3`, never re-implement
  `validate_database()`, and never change capture or sessionizer behavior.
- Coaching artifacts store opaque ids plus metric snapshots and a
  `source_rebuild_id`; they must not assume session/phrase ids survive a
  rebuild.
- Higher-order analysis is **not trusted yet**. Encode the Tier A/B/C table
  from the epic: facts are trustworthy; `phrase_attempts`/`tempo_windows`/
  `daily_practice_quality` and `phrase_map` output are experimental/prototype
  hypotheses. Presentations must include the tier and a confidence value, and
  the tutor must stay useful using only Tier A.
- New tutor work follows the tickets in `tickets/`.
- **Two-repo split.** Code and data live in `midi-sink` (`src/tutor/`, tests,
  `data/practice.sqlite3`, `data/coaching/`, `tickets/`). The Pi runtime surface
  (skill, prompts, extension, launchers) lives in `piano-tutor` under `tutor/`,
  loaded only by `scripts/piano-pi`. Never place tutor resources in a `.pi/`
  discovery path: that would make every coding session a piano tutor.
- **Where to code.** Coding sessions run in `midi-sink`. Running plain `pi` in
  `piano-tutor` is only for editing its config and must not auto-load the tutor
  persona.

Update the `Agent-Specific Instructions` bullet list to name the tutor boundary
alongside the existing capture/sessionization/analytics/validation/export split.

## Guardrail tests (`tests/test_tutor_guardrails.py`)

Keep these cheap and deterministic:

- **No writes to the practice DB.** Build a fixture `practice.sqlite3`, compute
  its bytes, run the tutor read paths (`practice_stats`, `phrase_compare`,
  `passage_progress`, `drill_review`), and assert the bytes are unchanged.
- **Import boundary.** Assert that `src/tutor/**` does not import
  `src.phrase_map.matching`, `src.analyzer.scales`, or other prototype internals
  (allow-consumed JSON only).
- **Rebuild goes through the sessionizer.** Assert tutor rebuild code paths call
  `src.sessionizer.rebuild` / `validate_database` and do not issue DDL or DML
  against `practice.sqlite3` (e.g. scan `src/tutor/` for forbidden SQL verbs
  outside comments).
- **Store isolation.** Assert the coaching store has no foreign keys referencing
  practice tables and that ids are `TEXT`.
- **Confidence and tier presence.** Assert `phrase_compare`, `passage_progress`,
  and `drill_review` results include a confidence value and an `evidence_tier`
  on every Tier B/C claim, and that no result presents a derived value as
  `fact`.
- **Facts stand alone.** Assert `practice_stats` succeeds and returns useful
  output when Tier B/C tables are empty or absent.
- **Gitignore.** Assert `git check-ignore data/coaching/x` succeeds.
- **No tutor discovery in the code repo.** Assert there is no
  `midi-sink/.pi/skills/piano-tutor` and no `midi-sink/.pi/extensions/
  piano-practice.ts`; the tutor resources exist only in `piano-tutor/tutor/`.
- **Launcher excludes coding tools.** Run `piano-tutor/scripts/piano-pi
  --dry-run` and assert the `--tools` list contains none of `bash`, `edit`,
  `write`.

## Acceptance criteria

- [ ] `AGENTS.md` documents the tutor boundary and links the tickets.
- [ ] `README.md` has a tutor section with the loop and links.
- [ ] `docs/architecture.md` shows `src/tutor/` as a consumer + separate store,
      with no arrow writing back into `practice.sqlite3`.
- [ ] The three `docs/tutor-*.md` files are complete and cross-linked.
- [ ] Guardrail tests exist and pass, including confidence/tier labeling and
      the Tier-A-only path.
- [ ] `AGENTS.md` documents the trust tiers, so future agents treat experimental
      analysis as hypotheses.
- [ ] `uv run pytest` passes.
- [ ] `practice.sqlite3` checksum is unchanged after running the full suite.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_guardrails.py -v
shasum -a 256 data/practice.sqlite3 > /tmp/db.before
uv run pytest
shasum -a 256 data/practice.sqlite3 > /tmp/db.after
diff /tmp/db.before /tmp/db.after
grep -n "src/tutor" AGENTS.md README.md docs/architecture.md
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.
- [ ] Epic `EPIC-001` marked `done` if all tickets are `done`.

## Out of scope

- Behavior changes to any earlier ticket's implementation.
- Promoting prototype analyzers into production.
- Changing the existing pipeline's documented contracts.

## References

- `AGENTS.md` — pipeline boundary and agent-specific instructions.
- `docs/architecture.md` — current data-flow diagrams.
- All tickets TKT-000 … TKT-008 and `EPIC-001`.

## Work log

<!-- Agents: append dated entries here. -->
