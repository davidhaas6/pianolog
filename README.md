# Passive MIDI Recorder

A small Python MIDI logger for passively recording piano/keyboard MIDI events.

The recorder listens to a connected MIDI input device, captures incoming MIDI messages, and writes them to daily JSONL files for later sessionization, visualization, and analysis.

## What it does

- Opens the first available MIDI input port.
- Receives MIDI events using an RtMidi callback.
- Converts raw MIDI bytes into `mido.Message` objects.
- Adds timestamps and a recorder ID to each event.
- Pushes events into a queue.
- Writes queued events to daily `.jsonl` files.
- Rolls over to a new file each day.
- Stops cleanly on `Ctrl-C`.

## Project shape

- `record.py` contains the MIDI recorder, callback handler, and event queue.
- The runner script starts the recorder and writes queued events to disk.
- `models.py` defines the `MidiEvent` data model.
- `constants.py` stores shared configuration, such as the default session directory and recording tempo.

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

Useful SQLite checks after a rebuild:

```bash
sqlite3 data/practice.sqlite3 "SELECT * FROM practice_summary;"
sqlite3 data/practice.sqlite3 "SELECT practice_date, has_practice, session_count, total_session_time_sec FROM daily_practice ORDER BY practice_date;"
sqlite3 data/practice.sqlite3 "SELECT week_start_date, practice_days, session_count, total_session_time_sec FROM weekly_practice ORDER BY week_start_date;"
```

Verify roll-up behavior with tests:

```bash
uv run pytest
```

## Notes

This project focuses on reliable raw capture first. Session detection, analytics, visualization, and musical interpretation should remain separate processing steps.
