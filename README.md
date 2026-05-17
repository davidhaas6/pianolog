# Passive MIDI Recorder

A small local-first Python pipeline for passively recording piano/keyboard MIDI events, rebuilding analytics from the raw log, and checking that a rebuilt database is safe to serve.

The project deliberately keeps raw capture separate from interpretation:

```text
MIDI device -> daily JSONL capture -> rebuildable SQLite analytics -> validation
```

## What it does

- Opens the first available MIDI input port.
- Receives MIDI events using an RtMidi callback.
- Converts raw MIDI bytes into `mido.Message` objects.
- Adds timestamps and a recorder ID to each event.
- Pushes events into a queue.
- Writes queued events to daily `.jsonl` files.
- Rolls over to a new file each day.
- Refuses to start a second recorder instance while one is already running.
- Stops cleanly on `Ctrl-C`.

## Project shape

- `src/daemon.py` waits for a MIDI device and appends queued events to daily JSONL files.
- `src/record.py` owns RtMidi setup, callbacks, and queueing.
- `src/models.py` defines the serialized `MidiEvent` shape.
- `src/sessionizer/` rebuilds normalized sessions, notes, events, and practice rollups into SQLite.
- `src/analyzer/` derives phrase attempts, tempo windows, and daily practice-quality metrics from normalized notes.
- `src/sessionizer.validate_database()` verifies the rebuilt analytics artifact before downstream code trusts it.

For the full flow and table responsibilities, see [`docs/architecture.md`](docs/architecture.md).

## Output

Events are written as newline-delimited JSON. Each line represents one captured MIDI event.

```json
{"msg": "note_on channel=0 note=72 velocity=62 time=111", "delta_sec": 0.116003, "unix_time": 1777416190.726801, "recorder_id": "84276585b61c4465"}
{"msg": "note_off channel=0 note=67 velocity=64 time=152", "delta_sec": 0.157993, "unix_time": 1777416190.884825, "recorder_id": "84276585b61c4465"}
{"msg": "note_off channel=0 note=72 velocity=64 time=609", "delta_sec": 0.63398, "unix_time": 1777416191.518822, "recorder_id": "84276585b61c4465"}
```

## Usage

Install dependencies, connect a MIDI keyboard, then run the recorder:

```bash
uv sync
uv run src/daemon.py
```

Press `Ctrl-C` to stop recording.

The recorder takes an exclusive lock at `data/daemon.lock` while it is running. If you accidentally launch it twice, the second process exits with:

```text
Recorder already running; exiting.
```

This is deliberate: two recorder instances pointed at the same JSONL files can duplicate events and corrupt downstream analytics.

## Sessionizer

Build the SQLite practice database from recorded JSONL files:

```bash
uv run python src/sessionizer/sessionizer.py --input data/sessions --db data/practice.sqlite3
```

or

```bash
uv run python src/sessionizer/sessionizer.py \
    --input data/sessions \
    --db data/practice.sqlite3 \
    --gap-sec 300
```

Run it continuously while developing local consumers:

```bash
uv run python src/sessionizer/sessionizer.py --watch --interval-sec 30
```

The database contains raw normalized tables:

- `sessions`: one row per practice session, split by inactivity gaps.
- `notes`: completed note spans with pitch, velocity, start time, end time, and duration.
- `midi_events`: normalized raw events for advanced analytics.

It also contains Datasette-friendly roll-up tables:

- `daily_practice`: one row per Eastern calendar day from the first recorded practice date through today. Days without practice are included with zero counts and `NULL` session-specific values.
- `weekly_practice`: one row per Eastern week, keyed by Monday `week_start_date`.
- `practice_summary`: one `id = 'summary'` row with lifetime totals, averages, medians, streaks, best day, and last practice date.
- `daily_practice_quality`: one row per tracked day with active playing time, scorable playing time, phrase-attempt count, and median tempo steadiness.

And rebuild-time musical analysis tables:

- `analysis_runs`: one row identifying the analyzer version and source rebuild.
- `phrase_attempts`: continuous musical attempts segmented apart from drill pauses and restarts.
- `tempo_windows`: local tempo and steadiness measurements inside phrase attempts.

And two rebuild-metadata tables:

- `rebuild_status`: one `id = 'current'` row describing the published artifact, including UTC rebuild time, source range, and processed counts.
- `rebuild_sources`: one row per discovered JSONL input file, with the same source counts broken down by file.

`source_line_count` means non-empty JSONL lines attempted as event rows. Blank lines are ignored; malformed non-empty rows increment `skipped_invalid_event_count`.

Useful SQLite checks after a rebuild:

```bash
sqlite3 data/practice.sqlite3 "SELECT * FROM practice_summary;"
sqlite3 data/practice.sqlite3 "SELECT * FROM rebuild_status;"
sqlite3 data/practice.sqlite3 "SELECT source_file, source_line_count, accepted_event_count, skipped_invalid_event_count FROM rebuild_sources ORDER BY source_file;"
sqlite3 data/practice.sqlite3 "SELECT practice_date, has_practice, session_count, total_session_time_sec FROM daily_practice ORDER BY practice_date;"
sqlite3 data/practice.sqlite3 "SELECT week_start_date, practice_days, session_count, total_session_time_sec FROM weekly_practice ORDER BY week_start_date;"
```

Verify roll-up behavior with tests:

```bash
uv run pytest
```

Validate a rebuilt database from Python:

```python
import sqlite3

from src.sessionizer import validate_database

with sqlite3.connect("data/practice.sqlite3") as conn:
    validate_database(conn)
```

The validator is intentionally narrow. It checks durable artifact invariants—required tables, SQLite health, foreign keys, singleton summary and rebuild-status rows, and cross-table totals—without reimplementing the sessionizer’s business logic. Empty but well-formed rebuilds are valid.

## Serving the Session Dataset
This project uses datasette
```bash
uv run datasette serve data/practice.sqlite3 --host 0.0.0.0 --port 8001
```

## Notes

This project focuses on reliable raw capture first. Session detection, analytics, validation, visualization, and musical interpretation should remain separate processing steps.
