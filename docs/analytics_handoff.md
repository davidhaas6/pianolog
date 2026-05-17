# Musical Analytics Handoff

## Goal

Extend `midi-sink` from a passive recorder plus practice-rollup pipeline into a local-first musical practice analyst that can eventually answer:

1. What did I practice?
2. What got better?
3. What am I avoiding?
4. What should I work on next?

The highest-priority musical problem is **tempo steadiness**. The user specifically struggles with tempo and wants the system to distinguish real slow-downs from valid rests or breaks between repeated attempts while drilling a passage.

## Current Architecture

The project already follows a good separation of concerns:

```text
raw MIDI capture -> daily JSONL -> rebuildable SQLite analytics DB -> website / serving layer
```

Important existing pieces:

- `src/daemon.py`: records append-only raw MIDI JSONL.
- `src/sessionizer/sessionizer.py`: rebuilds normalized SQLite tables from JSONL.
- `data/practice.sqlite3`: current derived analytics artifact.
- `README.md` and `docs/architecture.md`: document the raw-capture-first design.
- Current DB tables:
  - normalized facts: `sessions`, `notes`, `midi_events`
  - rollups: `daily_practice`, `weekly_practice`, `practice_summary`
  - rebuild metadata: `rebuild_status`, `rebuild_sources`

The raw JSONL files remain the source of truth. Everything downstream is derived and should stay rebuildable.

## Architectural Direction

Do **not** move analysis into the browser and do **not** overload `sessions` with all musical interpretation.

Add a new rebuild-time analysis layer:

```text
capture        recorder daemon
interpret      sessionizer
understand     analyzer
serve          SQLite artifact -> Datasette / future API -> website
```

Recommended new module:

```text
src/analyzer/
```

The analyzer should read normalized facts from SQLite or in-memory derived note rows, compute musical interpretations in Python, and persist the results back into SQLite as derived tables.

Reasons to persist analysis results in SQLite:

- website remains fast and simple
- analysis can be tested deterministically in Python
- repeated-song / historical comparison needs stored history
- derived rows are inspectable with SQL and Datasette
- algorithm changes can be versioned explicitly

## Data-Layer Shape

Keep three conceptual strata in the database:

```text
base facts
  sessions
  notes
  midi_events

analysis primitives
  phrase_attempts
  tempo_windows
  motif_fingerprints
  key_windows

user-facing rollups
  daily_practice_quality
  practice_insights
  piece_history
```

The exact schema can evolve, but the split is important:

- base facts = durable interpretation of captured events
- analysis primitives = algorithmic musical objects
- rollups = convenient material for the site

Also add:

```text
analysis_runs
```

Suggested columns:

- `id`
- `analysis_version`
- `rebuilt_at_utc`
- `source_rebuild_id`
- `params_json`

Derived analysis rows should reference the analysis run that produced them. The meaning of “steady,” “phrase,” and “same piece” will evolve; the artifact should say which algorithm version generated it.

## Highest-Priority Feature: Tempo Steadiness

### Design Principle

Do **not** measure tempo over whole sessions or across pauses between repeated attempts.

Measure tempo inside continuous musical units:

```text
active phrase attempt -> pause / restart -> active phrase attempt
```

Pauses between attempts are structure, not tempo error.

### Required distinction

Separate:

- valid musical rests
- expressive or accidental slow-downs
- hard breaks / restarts / thinking pauses

### Suggested first-pass logic

1. Infer a local pulse from nearby note onsets.
2. Compare each gap to the local pulse rather than to a fixed duration.
3. Treat a gap as a possible musical rest only if it is close to an integer multiple of the pulse and the surrounding phrase resumes in phase.
4. Treat a large irregular gap as a phrase boundary, especially when accompanied by restart-like evidence.
5. Score steadiness only within phrase attempts.

Useful signals for phrase boundaries:

- gap much larger than local pulse
- restart of a previously seen opening fragment
- abrupt reset in register or hand position
- repetition of a short phrase after the gap
- first few notes after gap look exploratory or slower than the preceding phrase

### Suggested persisted tables

#### `phrase_attempts`

One row per continuous musical attempt.

Candidate columns:

- `id`
- `session_id`
- `analysis_run_id`
- `started_at`
- `ended_at`
- `duration_sec`
- `note_count`
- `pitch_min`
- `pitch_max`
- `inferred_bpm`
- `confidence`
- `attempt_fingerprint`
- `attempt_kind` (`drill`, `run`, `scale`, `unknown`, etc.)
- `excluded_boundary_gap_before_sec`
- `excluded_boundary_gap_after_sec`

#### `tempo_windows`

One row per short analyzable window within a phrase attempt.

Candidate columns:

- `id`
- `phrase_attempt_id`
- `analysis_run_id`
- `started_at`
- `ended_at`
- `estimated_bpm`
- `beat_period_sec`
- `steadiness_score`
- `timing_variance`
- `normalized_timing_variance`
- `rush_drag_slope`
- `hesitation_count`
- `confidence`

### User-facing tempo outputs to support later

- “Your pulse inside this repeated measure became steadier across attempts.”
- “You tend to rush after easy runs and drag before chord changes.”
- “This passage is stable below roughly X bpm and degrades above Y bpm.”
- “The last N repetitions were more even than the first N.”

## Quality vs Quantity

Avoid making raw duration the main metric. Distinguish:

```text
quantity
  raw session time
  note count
  repetitions

quality
  active playing time
  scorable playing time
  tempo steadiness
  continuity
  successful repeated attempts
```

Important derived concepts:

- `raw_duration`: total session length
- `active_playing_time`: time spent inside phrase attempts
- `scorable_practice_time`: active time with enough rhythmic coherence to assess
- `productive_repetitions`: repeated attempts whose relevant metric improved
- `stuck_repetitions`: repeated attempts with lots of repetition but no measurable improvement

Potential rollup table:

#### `daily_practice_quality`

Candidate columns:

- `practice_date`
- `analysis_run_id`
- `raw_practice_time_sec`
- `active_playing_time_sec`
- `scorable_practice_time_sec`
- `phrase_attempt_count`
- `median_tempo_steadiness`
- `productive_repetition_count`
- `stuck_repetition_count`
- `drill_time_sec`
- `run_time_sec`

## Other Analysis Goals

### What did I practice?

Likely derived from:

- phrase fingerprints
- repeated motif matching
- drill vs run classification
- scale / exercise detection
- key estimates

### What got better?

Track over repeated material:

- steadiness improvement
- fewer hesitations
- wider controllable tempo range
- smoother velocity control
- fewer broken attempts

### What am I avoiding?

Compare historical exposure across:

- keys
- registers
- tempos
- note ranges
- chord densities
- practice modes (`drill`, `run`, `scale`, etc.)

### What should I work on next?

This should eventually be recommendation logic over the stored features, not a hand-authored static rule list.

Good first recommendations are small and concrete:

- revisit a passage with high repetition but weak steadiness gains
- practice a known passage slightly below unstable tempo
- spend time in underrepresented keys
- alternate full runs with isolated passage work when one mode dominates

## Website / Serving Guidance

Near-term:

- continue generating `practice.sqlite3`
- continue serving through Datasette if convenient
- have the future site read precomputed analysis tables

Do not ask the browser to infer phrase segmentation, tempo windows, or historical similarity from scratch. The browser should present and filter; Python should interpret.

The website can eventually expose:

- daily summary card answering the four core questions
- phrase-attempt detail views
- tempo steadiness over time
- repeated-passage comparisons
- quality-vs-quantity trends

## Current Dataset Notes

The present SQLite dataset already contains enough signal to justify this direction:

- 20 practice days
- 85 sessions
- 62,450 notes
- many short sessions, so `session != piece`
- strong repeated note-pattern structure, so drill / repetition analysis is feasible
- enough velocity and pitch data for later dynamics and key work

This argues for phrase-level analysis rather than session-level-only analysis.

## Recommended First Implementation Slice

Build the narrowest end-to-end feature that proves the architecture:

1. Add `src/analyzer/`.
2. Add `analysis_runs`, `phrase_attempts`, and `tempo_windows`.
3. Implement phrase segmentation with explicit exclusion of large boundary gaps.
4. Implement a first-pass local tempo estimator and steadiness score.
5. Rebuild the database from existing JSONL.
6. Add validation/tests for:
   - phrase segmentation around drill pauses
   - rests vs breaks
   - stable vs unstable pulse examples
   - derived-table consistency
7. Expose one small report:
   - active playing time
   - scorable playing time
   - median steadiness
   - most improved repeated phrase, if available

That slice is enough to validate the musical thesis before building wider analytics.

## Important Constraints

- Preserve raw capture as the durable source of truth.
- Keep analysis rebuildable and versioned.
- Avoid broad refactors to recorder behavior.
- Do not treat existing inactivity-based `sessions` as the final musical unit.
- Prefer interpretable heuristics and confidence scores over opaque overclaiming.
- Build for inspectability first; the user values understanding what the system thinks and why.

## Open Questions For The Next Agent

- Should analysis run inside the existing sessionizer rebuild command or as a separate chained command?
- Should phrase segmentation operate from `notes` only, or use `midi_events` as well for pedal/context features?
- What tempo representation is best for early versions: onset-grid fitting, interval clustering, or beat-tracking over grouped note attacks?
- How should “same phrase” fingerprints normalize for transposition, octave, and expressive rhythm?

The central product judgment is already clear: this should become less of a dashboard and more of an observant practice partner.
