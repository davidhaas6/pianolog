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

The LaunchAgents must be installed in an active macOS GUI login session. Load
the sessionizer first, then verify its first rebuild before loading consumers:

```bash
mkdir -p data/logs "$HOME/Library/LaunchAgents"
cp launchd/com.midi-sink.*.plist "$HOME/Library/LaunchAgents/"
plutil -lint "$HOME/Library/LaunchAgents/"com.midi-sink.*.plist
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.sessionizer.plist"
uv run python -c 'import sqlite3; from src.sessionizer import validate_database; conn = sqlite3.connect("data/practice.sqlite3"); validate_database(conn); conn.close()'
uv run python -m src.repertoire.nightly
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.datasette.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.recorder.plist"
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.repertoire.plist"
./scripts/status-services
```

Verify the nightly schedule with `launchctl print gui/$(id -u)/com.midi-sink.repertoire` and fetch `http://127.0.0.1:8001/repertoire/monthly_top_song.json`. The scheduled job can be idle between runs.

Confirm that all three persistent services are `running`, each resource owner PID matches
its launchd PID, the database is valid, and Datasette is healthy at
`http://127.0.0.1:8001/`.

Test restart supervision on one worker and confirm that its PID changes:

```bash
old_pid="$(launchctl print gui/$(id -u)/com.midi-sink.datasette | awk '/^[[:space:]]*pid = / {print $3}')"
launchctl kickstart -k gui/$(id -u)/com.midi-sink.datasette
sleep 11
new_pid="$(launchctl print gui/$(id -u)/com.midi-sink.datasette | awk '/^[[:space:]]*pid = / {print $3}')"
printf 'old PID: %s; new PID: %s\n' "$old_pid" "$new_pid"
./scripts/status-services
```

Finally, prove that unloading—not process exit—is what stops restarts:

```bash
launchctl bootout gui/$(id -u)/com.midi-sink.datasette
sleep 11
./scripts/status-services
```

Datasette should be `unloaded`, port 8001 should have no owner, and HTTP should
be unavailable. Reload it when the test is complete:

```bash
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.midi-sink.datasette.plist"
```
