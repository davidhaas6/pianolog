# Smoke testing

Use this when you want a quick answer to two questions:

1. Can this machine still record MIDI input?
2. Can the recorded JSONL still rebuild into a valid analytics database?

## 1. Check MIDI visibility

Connect the keyboard, then run:

```bash
./check-device.sh
```

You should see at least one input port listed after `IN:`.

## 2. Smoke test the recorder

Start the daemon:

```bash
uv run src/daemon.py
```

Play a few notes, then stop with `Ctrl-C`.

Confirm that today's JSONL file exists and has fresh rows:

```bash
ls -lh data/sessions
tail -n 5 "data/sessions/$(date +%F).jsonl"
```

Each row should be one JSON object with fields like `msg`, `delta_sec`, `unix_time`, `recorder_id`, and `uuid`.

## 3. Smoke test the sessionizer

Rebuild the analytics database:

```bash
uv run python src/sessionizer/sessionizer.py \
  --input data/sessions \
  --db data/practice.sqlite3
```

Then run the repo tests:

```bash
uv run pytest
```

Inspect the rebuilt artifact:

```bash
sqlite3 data/practice.sqlite3 "SELECT * FROM practice_summary;"
sqlite3 data/practice.sqlite3 "
SELECT rebuilt_at_utc, last_source_event_at, source_file_count,
       accepted_event_count, skipped_invalid_event_count
FROM rebuild_status;
"
```

Expected signs of life:

- `practice_summary` returns one row
- `rebuild_status` returns one row
- `rebuilt_at_utc` is recent
- `last_source_event_at` is at least as recent as the notes you just played
- `accepted_event_count` increases after new recordings are included

## 4. If something fails

- No MIDI ports: check the cable, keyboard power, and OS MIDI visibility first.
- Recorder runs but today's JSONL does not grow: verify the input port shown by `./check-device.sh`, then restart the daemon.
- Rebuild fails: the previously published SQLite DB should remain intact; see `docs/debugging.md`.
- Rebuild succeeds but analytics look stale: compare `rebuilt_at_utc` with `last_source_event_at`, then inspect `rebuild_sources`.

This smoke test is intentionally small. It proves the main path works end to end without trying to replace the full regression suite.

## 5. Smoke test managed services

Start the recorder, sessionizer watch loop, and local Datasette:

```bash
./scripts/start-services
./scripts/status-services
```

Confirm that `midi-recorder`, `midi-sessionizer`, and `midi-datasette` are
running, and that Datasette is healthy at `http://127.0.0.1:8001/`. Run
`./scripts/start-services` a second time to confirm it does not create
duplicate sessions. When finished, stop all managed services:

```bash
./scripts/stop-services
```

To inspect a service interactively, attach with `screen -r midi-recorder` and
detach with `Ctrl-a d`.

After stopping, run `./scripts/status-services`; all three services should be
reported as stopped and Datasette should be unavailable.
