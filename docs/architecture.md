# Architecture

`midi-sink` is a small local-first data pipeline:

```text
MIDI device
   |
   v
RtMidi callback -> in-memory queue -> daily JSONL files
                                           |
                                           v
                           normalize sessions / notes / events
                                           |
                                           v
                           build rollups + phrase / tempo analysis
                                           |
                                           v
                              write candidate SQLite database
                                           |
                                           v
                              validate -> publish SQLite
                                           |
                                           v
                                        Datasette
                                       /         \
                                      v           v
                             Practice Calendar  Session Explorer
```

A second path starts at the published `practice.sqlite3`. The nightly repertoire job snapshots eligible sessions and normalized notes, releases the source database, and matches against the reference MIDI corpus. It publishes candidates and credited spans to `repertoire.sqlite3` in one transaction. Datasette serves both files, including the `monthly_top_song` view for calendar readers. [Nightly repertoire matching](nightly-repertoire.md)

This document focuses on backend boundaries and guarantees. See the
[practice system overview](practice-system-overview.md) for the three-project
workflow, frontend contracts, playback/export behavior, and deployment details.

## Design rule

Raw capture is the durable source of truth. Everything after JSONL is derived and can be rebuilt. That keeps recording simple, lets analytics evolve, and prevents later interpretation mistakes from corrupting the original event stream.

## Capture path

- `src/record.py` opens the first available MIDI input port, converts incoming bytes to `mido.Message` objects, stamps each event with wall-clock time and a recorder ID, then pushes `MidiEvent` objects onto a queue.
- `src/daemon.py` waits for a device, drains that queue, and appends newline-delimited JSON into `data/sessions/YYYY-MM-DD.jsonl`.
- `src/models.py` defines the serialized event model: MIDI message, delta seconds, Unix timestamp, recorder ID, and event UUID.

The capture side does not decide sessions, notes, or analytics. It records observations quickly and append-only.

## Rebuild path

`src/sessionizer/sessionizer.py` reads one JSONL file or a directory of files, tolerates malformed lines by skipping them with warnings, orders events deterministically, and derives:

1. `sessions` — inactivity-delimited practice sessions
2. `notes` — matched note spans, including open notes when a note never closes
3. `midi_events` — normalized raw events linked to sessions
4. `daily_practice` — Eastern-calendar daily rollups
5. `weekly_practice` — Monday-based weekly rollups
6. `practice_summary` — one lifetime summary row
7. `rebuild_status` — one row describing rebuild freshness and aggregate source provenance
8. `rebuild_sources` — one row per discovered JSONL input file
9. `analysis_runs` — analyzer provenance for the rebuilt artifact
10. `phrase_attempts` — continuous musical attempts inside sessions
11. `tempo_windows` — local tempo/steadiness measurements inside attempts
12. `daily_practice_quality` — daily quality rollups built from phrase analysis

`rebuild(input_path, db_path, session_gap_sec)` performs the full JSONL → SQLite
refresh. It writes normalized data, rollups, analysis, and provenance to a
separate candidate database, validates that candidate, then publishes it. Failed
candidate creation or validation leaves the previously published database intact
and cleans up candidate files. Schema creation is idempotent.

Each rebuild loads and sorts the full discovered event corpus. Watch mode repeats
that full rebuild; it does not incrementally tail new events.

## Data contract

The normalized tables are the lowest derived layer:

```text
sessions 1---* notes
sessions 1---* midi_events
```

The rollups sit above them:

```text
sessions -> daily_practice -> weekly_practice
    \---------------------> practice_summary
notes -> phrase_attempts -> tempo_windows
daily_practice + phrase_attempts -> daily_practice_quality
```

The metadata tables describe the published artifact itself:

```text
rebuild_sources -> rebuild_status
```

`source_line_count` means non-empty JSONL lines attempted as event rows. Blank lines are ignored; malformed non-empty rows are counted in `skipped_invalid_event_count`.

Sessions split when the gap between consecutive events is strictly greater than
the configured threshold, five minutes by default. All accepted MIDI events
contribute to session bounds. Midnight, capture-file boundaries, and recorder-ID
changes do not independently split sessions. Session duration is the time from
first to last event, including pauses within that interval; it is not a measure
of continuous playing time.

Calendar rollups use `America/New_York` and attribute the entire session to its
start date, including sessions crossing midnight. Daily rows include
zero-practice days from the first practice date through the rebuild date, so
streaks and tracked-day totals are explicit rather than inferred. Weeks start
Monday. The current streak can end yesterday when today has no practice yet.

## Analysis scope

`src/analyzer/analyzer.py` derives the versioned `tempo-v1` analysis from
normalized notes during the rebuild. It groups nearby onsets, segments attempts
using pause and local-pulse heuristics, and estimates tempo and steadiness within
onset windows. These are timing heuristics, not score-based accuracy assessments
or reliable identification of named pieces.

Daily active time sums attempt durations; scorable time sums durations of
attempts with tempo windows. Both differ from raw session time. The quality
fields `productive_repetition_count`, `stuck_repetition_count`, `drill_time_sec`,
and `run_time_sec` currently contain zero placeholders, not implemented
classifications.

The separate [score-guided phrase-map prototype](phrase-map-prototype.md) reads
normalized practice notes and reference MIDI without writing to the production
database. Its matching and human-review workflow is experimental and is not
part of the production rebuild.

## Validation boundary

`validate_database(conn)` is the “safe to serve” contract for rebuilt analytics databases. It raises if:

- any required table is missing
- `PRAGMA integrity_check` fails
- `PRAGMA foreign_key_check` reports violations
- `practice_summary` is not exactly one `id = 'summary'` row
- `rebuild_status` is not exactly one `id = 'current'` row
- summary counts disagree with base tables
- daily aggregates disagree with the summary or normalized event count
- weekly aggregates disagree with daily aggregates
- rebuild source-manifest aggregates disagree with rebuild status or base event totals

An empty rebuild is valid when the schema is complete and the summary is the expected all-zero row. The validator checks artifact consistency, not musical correctness; sessionization and rollup behavior stay covered by focused tests.

## Operating model

- Run capture continuously with `uv run src/daemon.py`.
- Rebuild analytics on demand or in watch mode with `uv run python src/sessionizer/sessionizer.py ...`.
- Watch mode waits `--interval-sec` seconds after each completed rebuild (30 by default), then rebuilds again. Capture, rebuilding, and Datasette serving are separate processes.
- The rebuild validates its candidate before publication. For the first publication, it renames the candidate to the destination. If the published database already exists, it uses SQLite's backup API to copy into that existing file so long-running readers such as Datasette stay attached to current data instead of an orphaned pre-rebuild inode.
- Datasette exposes the published tables and SQL queries to read-only browser consumers. The calendar reads daily, weekly, and lifetime rollups; the explorer loads days, sessions, notes, and raw events as needed. Browser-saved segments do not write back to this database.
- Keep generated recordings and SQLite outputs out of source control; they are runtime data, not source.

See [launchd-services.md](launchd-services.md) for the macOS service lifecycle,
resource ownership checks, logs, and recovery procedures.

## Extension points

- New analytics should usually be derived from normalized tables rather than raw JSONL.
- New serving or publishing code should depend on the validator, not duplicate its checks.
- Hardware-dependent behavior belongs at the capture edge; tests should prefer deterministic JSONL fixtures and SQLite assertions.
