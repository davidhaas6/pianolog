# Passive MIDI Piano Log

A local-first practice recorder for MIDI keyboards.

It listens quietly while you play, preserves the raw event stream, and rebuilds richer practice analytics later without muddying the source data.

```text
MIDI device -> daily JSONL capture -> rebuildable SQLite analytics -> validation
```

The central idea is simple: record facts first; interpret them later. Raw MIDI capture stays append-only and durable, while sessions, notes, streaks, phrase attempts, and tempo metrics can evolve as the analysis gets smarter.

## What it does

- Passively records events from the first available MIDI input port.
- Writes daily newline-delimited JSON logs under `data/sessions/`.
- Prevents two recorder instances from writing into the same files at once.
- Rebuilds normalized sessions, notes, and MIDI events into SQLite.
- Produces daily, weekly, lifetime, and practice-quality rollups.
- Validates rebuilt databases before downstream tools trust them.

## Quick start

Install dependencies, connect a MIDI keyboard, and start recording:

```bash
uv sync
uv run src/daemon.py
```

Press `Ctrl-C` to stop.

To rebuild the practice database from captured sessions:

```bash
uv run python src/sessionizer/sessionizer.py --input data/sessions --db data/practice.sqlite3
```

To serve practice history and monthly repertoire rankings manually, run the matcher with the reference MIDI files in `data/faber-adult-2-midi/`, then start Datasette:

```bash
uv run python -m src.repertoire.nightly
uv run datasette serve data/practice.sqlite3 data/repertoire.sqlite3 --host 127.0.0.1 --port 8001
```

## Run local services

For a fresh installation, complete the [first repertoire backfill](docs/nightly-repertoire.md#running-the-job) before loading Datasette. Install the four per-user LaunchAgents from the repository root:

```bash
mkdir -p data/logs "$HOME/Library/LaunchAgents"
cp launchd/com.midi-sink.*.plist "$HOME/Library/LaunchAgents/"
plutil -lint "$HOME/Library/LaunchAgents/"com.midi-sink.*.plist
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.sessionizer.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.datasette.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.recorder.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.repertoire.plist"
```

These jobs run in the active `ops` macOS GUI login domain. An SSH-only login
does not create that domain. The recorder, sessionizer, and Datasette use `KeepAlive`. Datasette serves the last published rankings as soon as it starts. Login registers the repertoire schedule. The matcher runs at 03:15 local time and exits after publication.

Use the dashboard to compare launchd's process IDs with the resources each
worker is supposed to own:

```bash
./scripts/status-services
```

Use `launchctl`, not wrapper scripts, for lifecycle control:

```bash
launchctl print gui/$(id -u)/com.midi-sink.recorder
launchctl kickstart -k gui/$(id -u)/com.midi-sink.recorder
launchctl bootout gui/$(id -u)/com.midi-sink.recorder
```

See [`docs/launchd-services.md`](docs/launchd-services.md) for the complete,
project-specific model, including shutdown, locks, logging, rotation, and
recovery.

## How it works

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

### Capture

- `src/daemon.py` waits for a MIDI device and appends queued events to daily JSONL files.
- `src/record.py` owns RtMidi setup, callbacks, and queueing.
- `src/models.py` defines the serialized `MidiEvent` shape.

The recorder takes an exclusive lock at `data/daemon.lock` while it is running. If you accidentally launch it twice, the second process exits with:

```text
Recorder already running; exiting.
```

That guardrail matters: two recorders writing to the same logs can duplicate events and poison later analytics.
The file itself is permanent. Its PID text is replaced only after the advisory
flock is acquired and intentionally remains stale after shutdown; only the
kernel-held flock proves ownership.

### Rebuild and analysis

- `src/sessionizer/` rebuilds normalized sessions, notes, events, and practice rollups into SQLite.
- `src/analyzer/` derives phrase attempts, tempo windows, and daily practice-quality metrics from normalized notes.
- `src/sessionizer.validate_database()` checks whether a rebuilt artifact is internally consistent and safe to serve.

For the full data flow and table responsibilities, see [`docs/architecture.md`](docs/architecture.md).

## Output

Capture files are newline-delimited JSON. Each line is one observed MIDI event:

```json
{"msg": "note_on channel=0 note=72 velocity=62 time=111", "delta_sec": 0.116003, "unix_time": 1777416190.726801, "recorder_id": "84276585b61c4465"}
{"msg": "note_off channel=0 note=67 velocity=64 time=152", "delta_sec": 0.157993, "unix_time": 1777416190.884825, "recorder_id": "84276585b61c4465"}
{"msg": "note_off channel=0 note=72 velocity=64 time=609", "delta_sec": 0.63398, "unix_time": 1777416191.518822, "recorder_id": "84276585b61c4465"}
```

## The rebuilt database

The SQLite artifact contains three layers.

### Normalized data

- `sessions`: one row per practice session, split by inactivity gaps.
- `notes`: completed note spans with pitch, velocity, start time, end time, and duration.
- `midi_events`: normalized raw events for deeper analysis.

### Practice rollups

- `daily_practice`: one row per Eastern calendar day from the first recorded practice date through today, including zero-practice days.
- `weekly_practice`: one row per Eastern week, keyed by Monday `week_start_date`.
- `practice_summary`: one lifetime summary row with totals, averages, medians, streaks, best day, and last practice date.
- `daily_practice_quality`: daily active time, scorable time, phrase-attempt count, and median tempo steadiness.

### Analysis and provenance

- `analysis_runs`: analyzer version and source rebuild metadata.
- `phrase_attempts`: continuous musical attempts segmented apart from drill pauses and restarts.
- `tempo_windows`: local tempo and steadiness measurements inside phrase attempts.
- `rebuild_status`: one row describing the published artifact, including UTC rebuild time and processed counts.
- `rebuild_sources`: one row per discovered JSONL input file.

`source_line_count` means non-empty JSONL lines attempted as event rows. Blank lines are ignored; malformed non-empty rows increment `skipped_invalid_event_count`.

## Useful commands

Rebuild with a custom session gap:

```bash
uv run python src/sessionizer/sessionizer.py \
    --input data/sessions \
    --db data/practice.sqlite3 \
    --gap-sec 300
```

Run continuous rebuilds while developing local consumers:

```bash
uv run python src/sessionizer/sessionizer.py --watch --interval-sec 30
```

Inspect the generated database:

```bash
sqlite3 data/practice.sqlite3 "SELECT * FROM practice_summary;"
sqlite3 data/practice.sqlite3 "SELECT * FROM rebuild_status;"
sqlite3 data/practice.sqlite3 "SELECT source_file, source_line_count, accepted_event_count, skipped_invalid_event_count FROM rebuild_sources ORDER BY source_file;"
sqlite3 data/practice.sqlite3 "SELECT practice_date, has_practice, session_count, total_session_time_sec FROM daily_practice ORDER BY practice_date;"
sqlite3 data/practice.sqlite3 "SELECT week_start_date, practice_days, session_count, total_session_time_sec FROM weekly_practice ORDER BY week_start_date;"
```

Validate a rebuilt database from Python:

```python
import sqlite3

from src.sessionizer import validate_database

with sqlite3.connect("data/practice.sqlite3") as conn:
    validate_database(conn)
```

Run the test suite:

```bash
uv run pytest
```

## Design notes

This project deliberately keeps capture, sessionization, analytics, validation, and serving as separate steps. The validator checks durable artifact invariants—required tables, SQLite health, foreign keys, singleton summary rows, and cross-table totals—without pretending to judge musical correctness.

The result is a recorder with a small, reliable heart and an analysis layer that can keep learning over time.
