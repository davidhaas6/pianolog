# Debugging the analytics pipeline

## Recorder sanity checks

Before debugging stale or strange analytics, make sure raw capture itself is sane. Only one recorder daemon should be running at a time:

```bash
ps aux | grep '[d]aemon.py'
```

Expected: at most one `uv run src/daemon.py` parent plus its paired Python child.

The daemon holds `data/daemon.lock` while it is alive. If a second recorder is launched, it should log:

```text
Recorder already running; exiting.
```

That guard exists because concurrent recorder instances can write duplicate events into the same daily JSONL file and poison everything downstream.

If you intentionally need to stop all recorder processes before restarting cleanly:

```bash
pkill -f 'src/daemon.py'
```

Then start one fresh instance:

```bash
uv run src/daemon.py
```

The pipeline has four useful checkpoints:

```text
raw JSONL -> candidate SQLite DB -> validation -> published SQLite DB
```

When the frontend looks stale or surprising, start with the published database:

```bash
sqlite3 data/practice.sqlite3 "
SELECT
  rebuilt_at_utc,
  source_file_count,
  source_line_count,
  accepted_event_count,
  skipped_invalid_event_count,
  first_source_event_at,
  last_source_event_at,
  session_count,
  note_count,
  event_count
FROM rebuild_status;
"
```

Interpret the two time signals separately:

- `rebuilt_at_utc`: when the analytics database was last successfully produced
- `last_source_event_at`: newest accepted MIDI event included in that rebuild

If `rebuilt_at_utc` is recent but `last_source_event_at` is old, the pipeline ran and there may simply be no newer recordings. If both are old, the rebuild path is probably stale.

To see exactly which JSONL files were included:

```bash
sqlite3 data/practice.sqlite3 "
SELECT
  source_file,
  source_line_count,
  accepted_event_count,
  skipped_invalid_event_count,
  first_event_at,
  last_event_at
FROM rebuild_sources
ORDER BY source_file;
"
```

Useful follow-up checks:

```bash
# Rebuild manually
uv run python src/sessionizer/sessionizer.py --input data/sessions --db data/practice.sqlite3

# Run the repo's validation and regression tests
uv run pytest

# Inspect top-level analytics output
sqlite3 data/practice.sqlite3 "SELECT * FROM practice_summary;"
```

## What failures usually mean

- Nonzero `skipped_invalid_event_count`: the rebuild succeeded, but some non-empty input rows were malformed and ignored.
- Expected JSONL file missing from `rebuild_sources`: it was not discovered from the input path used for that rebuild.
- New raw recordings exist, but `rebuilt_at_utc` is old: the rebuild job has not run successfully.
- Rebuild command fails but the published DB still looks old: expected safety behavior. Rebuilds are created as candidates and only replace the published DB after validation passes.

The raw JSONL files remain the source of truth. The SQLite database is a derived artifact; debug by first asking whether the artifact is fresh, then whether it included the source files you expected, then whether the raw files themselves contain the events you expected.
