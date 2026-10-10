# TKT-006 — Closed-loop drill tracking and recheck

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | blocked — [TKT-004](TKT-004-scheduled-daily-brief.md) is deferred (2026-10-10) |
| Depends on | [TKT-003](TKT-003-coaching-artifact-store.md), [TKT-004](TKT-004-scheduled-daily-brief.md) |
| Blocks | [TKT-007](TKT-007-tutor-docs-and-agents-contract.md) |
| Suggested order | 3 |
| Primary paths | `src/tutor/drills.py`, `tests/test_tutor_drills.py`, `docs/tutor-tools.md` |

## Context

This ticket closes the learning loop that makes Pi a tutor rather than a
dashboard. Assigning a drill is not enough; the system must:

1. record the drill and its measurable success condition,
2. find later playing of the **same material**,
3. decide whether the condition was met,
4. and, when repetition is high but progress is flat, recommend changing
   strategy instead of repeating harder.

This is where deliberate practice lives: play → rebuild → match → diagnose →
drill → play again → compare the same phrase fingerprint.

Depends on TKT-003 (`drills`, `drill_observations`) and TKT-004 (the brief that
proposes drills). TKT-005 enriches matching with named score spans but is not
required.

## Goal

Add `src/tutor/drills.py` with a drill lifecycle and two Pi tools:

| Tool | Purpose |
| --- | --- |
| `drill_assign` | Persist a drill with a target metric and success condition |
| `drill_review` | Match new attempts to open drills, evaluate success, detect plateaus |

## Matching later playing to a drill

A drill identifies material by (in priority order):

1. `work_id` + score beat range, when TKT-005 artifacts exist;
2. `attempt_fingerprint` equality in `phrase_attempts`;
3. otherwise the drill is **unmatchable** and `drill_review` must say so.

Matching rules, stated explicitly because fingerprints are pitch-interval
summaries, not verified identities:

- A matched `phrase_attempt` must start after the drill was created.
- Prefer attempts inside the same session family / closest in time, but never
  exclude a later valid match.
- Record every observation with its `source_rebuild_id` and `confidence`.
- A low-confidence match may be recorded but must not mark a drill `met` on its
  own.

## Success evaluation

`success_condition` is human-readable and paired with machine fields
`target_metric`, `target_value`, and `target_tier`. Supported metrics initially:

- `steadiness_score` (higher is better; Tier B)
- `hesitation_count` (lower is better; Tier B)
- `estimated_bpm` (reached target while steadiness stays above a floor; Tier B)
- `missing_note_rate` (from TKT-005; lower is better; Tier C)
- `user_reported` (the player confirms; Tier A by definition)

Because the analyzer is **experimental and not yet trusted**, a drill may always
be confirmed manually. Derived metrics are advisory: they can suggest that a
drill succeeded, but the user can mark it met or not regardless.

Evaluation:

- A drill is `met` when at least `min_attempts` qualifying observations meet the
  condition; a single good attempt is not enough.
- Never mark `met` from observations whose `confidence` is below a threshold
  (default `0.5`); those observations are stored but flagged.
- `estimated_bpm` success requires a companion steadiness floor so "faster and
  messier" does not count as success.
- Always store the raw metric values, not just the boolean.
- Every observation records `data_tier` and `source`. A verdict is presented as
  advisory ("the analyzer suggests…") and never overrides a manual confirmation.
- If the only evidence is Tier B/C and confidence is low, report the drill as
  **inconclusive**, not met and not failed.

## Plateau detection

`detect_plateau(drill, observations) -> bool` reports a **possible** plateau:

- true when `attempt_count >= 6`, the metric delta between the first and last
  third of observations is within a small tolerance, and repetition is high;
- when true, `drill_review` must recommend a **strategy change** (fewer reps,
  slower tempo, hands separate, rhythm variation, shorter segment) rather than
  more volume;
- because the underlying metric is experimental, phrase the finding as
  "possible plateau" and include the confidence and tier that drove it. Never
  assert stagnation as fact.

Thresholds live in a module-level `PARAMS` dict so tests can pin them.

## Deliverables

- `src/tutor/drills.py` — matching, evaluation, plateau detection, CLI helpers
- `drill_assign` and `drill_review` added to `src/tutor/tools.py` and registered
  as adapters in `piano-tutor/tutor/extensions/piano-practice.ts` (TKT-008)
- `tests/test_tutor_drills.py`
- `docs/tutor-tools.md` — drill tool reference
- Update `docs/tutor-usage.md` with the assign → practice → review loop

## Suggested API

```python
def assign_drill(conn, *, label, attempt_fingerprint=None, work_id=None,
                 score_start_beat=None, score_end_beat=None,
                 target_metric, target_value, success_condition,
                 target_bpm=None, min_attempts=3, source_rebuild_id=None,
                 notes=None) -> dict

def review_drills(conn, practice_db, *, since=None, strategy=None) -> list[dict]
```

`review_drills` returns one dict per open drill: matched observations, whether it
met the condition, plateau flag, evidence, and a plain-language verdict.

## Tests (`tests/test_tutor_drills.py`)

- Assign → observe improving metrics → drill becomes `met` after
  `min_attempts` qualifying observations.
- Observations below the confidence threshold are stored but cannot alone mark
  `met`.
- Fast-but-unsteady `estimated_bpm` observations do not satisfy the condition.
- Plateau: six flat observations → `detect_plateau` true and the verdict
  recommends a strategy change.
- Unmatchable drill (no fingerprint, no score span) reports that it cannot be
  evaluated rather than guessing.
- Matching ignores attempts recorded before the drill was created.
- All tests use fixture stores and fixture `practice.sqlite3`; no hardware.

## Acceptance criteria

- [ ] Drill lifecycle `open → met | abandoned` is implemented and validated.
- [ ] Every observation records metric, confidence, and `source_rebuild_id`.
- [ ] `met` requires `min_attempts` qualifying, sufficiently confident
      observations.
- [ ] `drill_review` never over-claims a match; unmatched drills are reported as
      unmatched.
- [ ] Plateau detection is parameterized, tested, and produces strategy-change
      advice phrased as a "possible plateau" with tier and confidence.
- [ ] Every drill and observation carries `target_tier`/`data_tier` and
      `source`; a manual (`user`) confirmation always succeeds without relying
      on Tier B/C analysis.
- [ ] The coaching store validates after every write.
- [ ] `practice.sqlite3` is opened read-only.
- [ ] `docs/tutor-tools.md` and `docs/tutor-usage.md` updated.
- [ ] `uv run pytest` passes.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_drills.py -v
uv run python -m src.tutor.tools drill-assign --label "mm.12-16 @ 84" \
  --attempt-fingerprint <fp> --target-metric steadiness_score --target-value 0.8 \
  --success-condition "median steadiness >= 0.8 over 3 attempts" --min-attempts 3
uv run python -m src.tutor.tools drill-review --since 2026-09-01
uv run pytest
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Automatic drill generation (the brief in TKT-004 proposes; a human or Pi
  assigns).
- Spaced-repetition scheduling algorithms.
- Promoting new analyzers into the production schema.
- Notifications.

## References

- `src/analyzer/analyzer.py` — `steadiness_score`, `hesitation_count`,
  `confidence`, `_fingerprint`.
- `src/tutor/store.py` — `drills`, `drill_observations` (TKT-003).
- `src/tutor/score_aware.py` — `missing_note_rate` and labels (TKT-005).
- `docs/design-docs/analytics_handoff.md` — productive vs stuck repetitions and
  plateau framing.

## Work log

<!-- Agents: append dated entries here. -->
