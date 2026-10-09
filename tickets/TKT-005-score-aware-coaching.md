# TKT-005 — Score-aware coaching via phrase_map

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | backlog (optional — deferred until the human gate passes) |
| Depends on | [TKT-002](TKT-002-read-only-practice-tools.md), [TKT-003](TKT-003-coaching-artifact-store.md) |
| Blocks | — (enriches [TKT-006](TKT-006-closed-loop-drill-tracking.md)) |
| Suggested order | 3 |
| Primary paths | `src/tutor/score_aware.py`, `tests/test_tutor_score_aware.py`, `docs/phrase-map-prototype.md`, `docs/tutor-tools.md` |

## Context

This is the Level 3 slice of the epic. Without a reference score, Pi can only
talk about anonymous `attempt_fingerprint`s and heuristic steadiness. The
`src/phrase_map/` prototype already matches captured practice against reference
MIDI (Faber Adult 2 in `data/faber-adult-2-midi`), proposes repeatedly practiced
score passages, and emits a human evaluation gate. With that, Pi can name the
passage ("measures 12–16 of <title>"), distinguish **accuracy** (missed/extra
notes) from **steadiness**, and track per-measure progress.

Guardrail: `docs/phrase-map-prototype.md` requires a human gate before any
winning approach is promoted into the versioned analyzer and production rebuild
schema. **This ticket does not promote anything.** It is a read-only consumer of
prototype artifacts. Promotion is a separate epic.

This ticket is **optional**. Do not start it until TKT-001 through TKT-004 are
done and the human gate has passed. It must never block the rest of the epic,
and the tutor must remain fully useful without it. All output is provisional
(Tier C) until the gate passes.

## Goal

Add `src/tutor/score_aware.py` and a `passage_progress` tool that join
`phrase_map` outputs to normalized notes and `phrase_attempts`, so Pi can:

- label a repeated passage with its work title and measure range,
- report aligned/missed/extra note counts and tempo ratio as accuracy evidence,
- track progress across attempts of the same score span.

## Inputs

All under `data/phrase-map-prototype/` (gitignored, rebuildable):

- `matches.json` — `MatchResult` rows (score span, capture span, confidence,
  aligned/missed/extra counts, tempo ratio).
- `passage-proposals.json` — `PassageProposal` rows (repeated score ranges).
- `gate-scores.json` — the human-gate result, when present.
- `import-report.json`, `references.json` — provenance.

If the directory or a required file is missing, the tool must return a clear,
actionable message:

```text
No phrase_map artifacts found. Run:
  uv run python -m src.phrase_map.cli import --references data/faber-adult-2-midi --output data/phrase-map-prototype
  uv run python -m src.phrase_map.cli match  --references data/faber-adult-2-midi --database data/practice.sqlite3 --output data/phrase-map-prototype
```

## Design

### `passage_progress(work_id=None, since=None, min_attempts=2)`

1. Load `matches.json`; filter by `work_id` and `captured_start_time >= since`.
2. Group matches by `(work_id, score_start_beat, score_end_beat)`.
3. For each group compute:
   - `title`, measure range (derive measures from the work's time signature if
     available; otherwise report beats and say so),
   - `match_count`, first/last captured time,
   - mean `confidence`,
   - aligned/missed/extra totals and per-match missing-note rate,
   - `estimated_tempo_ratio` trend (last vs first) when present.
4. Join to `phrase_attempts` / `tempo_windows` by capture time overlap to attach
   steadiness alongside accuracy, clearly labeled as a separate metric.
5. Return groups sorted by a "worth practicing" score: high repetition, low
   confidence, high missing-note rate. Keep the heuristic explicit in the output
   (include the inputs used).

### Gate handling

- If `gate-scores.json` exists and indicates the gate has not passed, mark all
  output `provisional: true` and require the caller to phrase claims as
  provisional.
- If it is absent, treat as not passed.
- Never read or write the prototype analyzer's internals; consume JSON only.

### Optional CLI

```bash
uv run python -m src.tutor.tools passage-progress --since 2026-09-01 --min-attempts 2
```

Add `passage_progress` to the `src/tutor/tools.py` CLI (TKT-002) and register it
as an adapter in `piano-tutor/tutor/extensions/piano-practice.ts` (TKT-008).

### Naming helper

`label_for_match(match, work_title, time_signatures)` → human string like
`"<title>, mm. 12–16"`, or `"<title>, beats 48–64"` when no time signature is
available. Must never invent a title or measure number; fall back to beats.

## Tests (`tests/test_tutor_score_aware.py`)

- Fixture `matches.json`/`passage-proposals.json` with two works and repeated
  spans: assert grouping, measure labeling, and sorting.
- Missing-artifact path returns the actionable message and does not raise.
- Gate absent → `provisional: true`; gate failed → `provisional: true`; gate
  passed → `provisional: false`.
- Tempo-ratio trend computed only when present; otherwise `null`, not zero.
- No time signature → beats fallback with a flag.
- All tests use fixture JSON in `tmp_path`; no dependency on real corpus files.

## Acceptance criteria

- [ ] `passage_progress` names passages using real work titles and score
      positions, or falls back to beats without inventing data.
- [ ] Accuracy (aligned/missed/extra) and steadiness are reported as separate
      metrics and never conflated.
- [ ] Output always includes `provisional`, `confidence`, and a `source` field
      pointing at the prototype artifacts.
- [ ] Missing artifacts produce an actionable message, not a traceback.
- [ ] No mutation of `data/phrase-map-prototype/`, `practice.sqlite3`, or the
      coaching store.
- [ ] `docs/phrase-map-prototype.md` documents the read-only tutor consumption
      and re-states the human gate.
- [ ] `docs/tutor-tools.md` documents the new tool.
- [ ] This ticket stayed optional: no other ticket and no part of the tutor's
      core loop depends on it.
- [ ] `uv run pytest` passes.

## Verification

```bash
cd /Users/ops/projects/midi-sink
uv run pytest tests/test_tutor_score_aware.py -v
uv run python -m src.tutor.tools passage-progress --since 2026-09-01 --min-attempts 2
# with artifacts absent, confirm the actionable message:
mv data/phrase-map-prototype /tmp/pm-backup && \
  uv run python -m src.tutor.tools passage-progress --min-attempts 2 ; \
  mv /tmp/pm-backup data/phrase-map-prototype
uv run pytest
```

## Definition of done

- [ ] All deliverables committed.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Promoting phrase_map into the production rebuild schema (requires its own
  human gate and epic).
- Running `import`/`match` automatically or on a schedule.
- Generating notation, MusicXML, or new reference content.
- Changing `src/phrase_map/` algorithms.

## References

- `docs/phrase-map-prototype.md` — prototype workflow, commands, and the human
  gate.
- `src/phrase_map/models.py` — `MatchResult`, `PassageProposal`, `ScoreWork`,
  `OnsetToken`.
- `src/phrase_map/cli.py` — `import`, `match`, `benchmark`, `gate`.
- `src/analyzer/analyzer.py` — steadiness semantics to keep separate from
  accuracy.

## Work log

<!-- Agents: append dated entries here. -->
