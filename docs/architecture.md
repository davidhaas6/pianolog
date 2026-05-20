# Architecture

`midi-sink` is a small local-first data pipeline:

```text
capture path                              rebuild path
------------                              ------------
MIDI device
   |
   v
RtMidi callback -> in-memory queue -> daily JSONL files
                                           |
                                           v
                           sessionizer rebuild -> SQLite analytics DB
                                           |
                                           v
                           analyzer -> phrase / tempo derivations
                                           |
                                           v
                                 database validation
```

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

`rebuild(input_path, db_path, session_gap_sec)` performs the full JSONL → SQLite refresh. Rebuilds replace derived rows in place; schema creation is idempotent.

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

Calendar rollups use `America/New_York`. Daily rows include zero-practice days from the first practice date through the rebuild date, so streaks and tracked-day totals are explicit rather than inferred.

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
- Build metadata into the candidate database and validate it before any future publishing or serving step trusts a rebuilt database.
- Once validated, publish into the existing SQLite file when one already exists so long-running readers such as Datasette stay attached to the current artifact instead of an orphaned pre-rebuild inode.
- Keep generated recordings and SQLite outputs out of source control; they are runtime data, not source.

## Extension points

- New analytics should usually be derived from normalized tables rather than raw JSONL.
- New serving or publishing code should depend on the validator, not duplicate its checks.
- Hardware-dependent behavior belongs at the capture edge; tests should prefer deterministic JSONL fixtures and SQLite assertions.
