# SQLite API Guide

This guide describes the stable core tables in the rebuilt `midi-sink`
SQLite database for SQL question-answering agents. The database is a derived
artifact built from append-only JSONL MIDI captures. Treat it as read-only for
querying; rebuild it from source recordings when data needs to change.

Analysis tables such as `phrase_attempts`, `tempo_windows`, and
`daily_practice_quality` are still under review. Prefer the core tables below
for user-facing answers.

## Querying Rules

- Use `sessions`, `notes`, and `midi_events` as normalized fact tables.
- Use `daily_practice`, `weekly_practice`, and `practice_summary` for common
  totals, streaks, calendar rollups, and dashboard-style answers.
- Do not infer local dates directly from Unix timestamps unless needed.
  `daily_practice.practice_date` is already the canonical practice date.
- Unix timestamp columns are seconds since epoch as `REAL` values.
- Calendar dates are ISO `YYYY-MM-DD` text.
- Daily and weekly rollups use the `America/New_York` calendar.
- Weeks start on Monday. `weekly_practice.week_start_date` is the Monday of the
  week, and `week_end_date` is the following Sunday.
- The first and most recent weekly rows may be partial weeks if the tracked
  range starts after Monday or the rebuild date is before Sunday. Filter for
  complete weeks when answering "typical week" questions where partial boundary
  weeks would distort the result.
- Durations are seconds as `REAL` values.
- Boolean fields are stored as integers: `0` for false and `1` for true.
- `practice_summary` should contain exactly one row with `id = 'summary'`.
- Empty rebuilds are valid: the summary row exists, while daily and weekly
  rollup tables may have zero rows.

## Core Data Model

```text
sessions 1---* notes
sessions 1---* midi_events

sessions -> daily_practice -> weekly_practice
sessions -> practice_summary
```

`sessions` are practice periods split by inactivity. `notes` are matched note
spans derived from MIDI note-on and note-off events. `midi_events` preserves the
normalized event stream linked back to source JSONL file and line. Rollup tables
summarize sessions by day, week, and all time.

## Table Reference

### `sessions`

One row per inactivity-delimited practice session.

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | `TEXT PRIMARY KEY` | Stable session identifier. |
| `started_at` | `REAL NOT NULL` | Unix timestamp of the first event in the session. |
| `ended_at` | `REAL NOT NULL` | Unix timestamp of the last event in the session. |
| `duration_sec` | `REAL NOT NULL` | `ended_at - started_at`, rounded during rebuild. |
| `recorder_id` | `TEXT` | Recorder identifier from capture, if present. |
| `event_count` | `INTEGER NOT NULL` | Number of MIDI events assigned to the session. |
| `note_count` | `INTEGER NOT NULL` | Number of derived notes assigned to the session. |
| `created_at` | `TEXT NOT NULL` | UTC ISO timestamp when the row was rebuilt. |

Indexes:

```sql
CREATE INDEX idx_sessions_started_at ON sessions(started_at);
```

Use this table for session lists, session duration questions, and joining notes
or raw events to a session. Sessions are split by inactivity, so they are a
practice-period unit rather than a guaranteed musical piece, phrase, or exercise.

### `notes`

One row per derived note span.

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | `TEXT PRIMARY KEY` | Stable note identifier. |
| `session_id` | `TEXT NOT NULL` | Parent session. Cascades on session delete. |
| `note` | `INTEGER NOT NULL` | MIDI note number, usually `0` to `127`. |
| `channel` | `INTEGER` | MIDI channel, if present. |
| `velocity` | `INTEGER` | Note-on velocity, if present. |
| `started_at` | `REAL NOT NULL` | Unix timestamp of the note-on event. |
| `ended_at` | `REAL` | Unix timestamp of the matching note-off event, if any. |
| `duration_sec` | `REAL` | Note duration in seconds, or `NULL` for unclosed notes. |
| `start_event_uuid` | `TEXT NOT NULL` | UUID of the note-on event. |
| `end_event_uuid` | `TEXT` | UUID of the note-off event, or `NULL` for unclosed notes. |

Indexes:

```sql
CREATE INDEX idx_notes_session_id ON notes(session_id);
CREATE INDEX idx_notes_started_at ON notes(started_at);
```

Notes with `ended_at IS NULL` are open/unclosed notes that never received a
matching note-off before the session ended.

### `midi_events`

One row per accepted raw MIDI event, normalized and linked to a session.

| Column | Type | Meaning |
| --- | --- | --- |
| `uuid` | `TEXT PRIMARY KEY` | Event UUID from capture, or a stable generated ID. |
| `session_id` | `TEXT NOT NULL` | Parent session. Cascades on session delete. |
| `source_file` | `TEXT NOT NULL` | JSONL source file path. |
| `source_line` | `INTEGER NOT NULL` | Non-empty source line number within `source_file`. |
| `recorder_id` | `TEXT` | Recorder identifier from capture, if present. |
| `unix_time` | `REAL NOT NULL` | Unix timestamp for the event. |
| `delta_sec` | `REAL NOT NULL` | Delta seconds recorded by capture. |
| `message_type` | `TEXT NOT NULL` | Mido message type, such as `note_on` or `note_off`. |
| `channel` | `INTEGER` | MIDI channel, if the message has one. |
| `note` | `INTEGER` | MIDI note number, if the message has one. |
| `velocity` | `INTEGER` | MIDI velocity, if the message has one. |
| `raw_message` | `TEXT NOT NULL` | Original Mido message string. |
| `raw_json` | `TEXT NOT NULL` | Original JSONL event payload. |

Constraints and indexes:

```sql
UNIQUE(source_file, source_line);
CREATE INDEX idx_events_session_id ON midi_events(session_id);
CREATE INDEX idx_events_unix_time ON midi_events(unix_time);
```

Use this table when the user asks about raw event counts, message types, source
files, or auditing a note back to its source event.

### `daily_practice`

One row per tracked calendar day from the first practice date through the
rebuild date. Days with no practice are represented explicitly.

| Column | Type | Meaning |
| --- | --- | --- |
| `practice_date` | `TEXT PRIMARY KEY` | Eastern calendar date, `YYYY-MM-DD`. |
| `week_start_date` | `TEXT NOT NULL` | Monday date for the containing week. |
| `weekday` | `TEXT NOT NULL` | English weekday name. |
| `has_practice` | `INTEGER NOT NULL` | `1` if any sessions started that day, else `0`. |
| `session_count` | `INTEGER NOT NULL` | Sessions that started on this date. |
| `total_session_time_sec` | `REAL NOT NULL` | Sum of session durations for this date. |
| `note_count` | `INTEGER NOT NULL` | Sum of session note counts for this date. |
| `event_count` | `INTEGER NOT NULL` | Sum of session event counts for this date. |
| `longest_session_sec` | `REAL` | Longest session duration for this date, or `NULL`. |
| `avg_session_sec` | `REAL` | Average session duration for this date, or `NULL`. |
| `first_session_at` | `REAL` | First session start timestamp for this date, or `NULL`. |
| `last_session_at` | `REAL` | Last session end timestamp for this date, or `NULL`. |

Indexes:

```sql
CREATE INDEX idx_daily_practice_week_start_date
    ON daily_practice(week_start_date);
```

Use this table for day-level answers. It is usually better than grouping
`sessions` manually because it includes zero-practice days.

### `weekly_practice`

One row per Monday-based week covered by `daily_practice`.

| Column | Type | Meaning |
| --- | --- | --- |
| `week_start_date` | `TEXT PRIMARY KEY` | Monday date, `YYYY-MM-DD`. |
| `week_end_date` | `TEXT NOT NULL` | Sunday date, `YYYY-MM-DD`. |
| `session_count` | `INTEGER NOT NULL` | Sum of daily session counts in the week. |
| `practice_days` | `INTEGER NOT NULL` | Number of days with `has_practice = 1`. |
| `total_session_time_sec` | `REAL NOT NULL` | Sum of session durations in the week. |
| `note_count` | `INTEGER NOT NULL` | Sum of daily note counts in the week. |
| `event_count` | `INTEGER NOT NULL` | Sum of daily event counts in the week. |
| `longest_session_sec` | `REAL` | Longest session in the week, or `NULL`. |
| `avg_session_sec` | `REAL` | Average duration across sessions in the week, or `NULL`. |
| `avg_daily_time_sec` | `REAL` | Weekly total divided by 7, including non-practice days. |

Use this table for week-over-week questions and weekly summaries.

### `practice_summary`

Single all-time summary row.

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | `TEXT PRIMARY KEY` | Always `summary`. |
| `total_days_tracked` | `INTEGER NOT NULL` | Number of rows in `daily_practice`. |
| `total_practice_days` | `INTEGER NOT NULL` | Days where practice occurred. |
| `total_sessions` | `INTEGER NOT NULL` | Total session count. |
| `total_notes` | `INTEGER NOT NULL` | Total derived note count. |
| `total_practice_time_sec` | `REAL NOT NULL` | Sum of all session durations. |
| `avg_session_length_sec` | `REAL` | Average duration across all sessions. |
| `median_session_length_sec` | `REAL` | Median duration across all sessions. |
| `avg_practice_day_time_sec` | `REAL` | Average practice time across practice days only. |
| `median_practice_day_time_sec` | `REAL` | Median practice time across practice days only. |
| `current_streak_days` | `INTEGER NOT NULL` | Current practice streak ending today or yesterday. |
| `longest_streak_days` | `INTEGER NOT NULL` | Longest practice-day streak in tracked rows. |
| `longest_session_sec` | `REAL` | Longest session duration. |
| `best_day_date` | `TEXT` | Date with highest total practice time. |
| `best_day_time_sec` | `REAL` | Practice time on `best_day_date`. |
| `last_practice_date` | `TEXT` | Most recent date with practice. |

Use this table for all-time summary answers. Do not aggregate other tables when
this row already answers the question.

## Common Question And Answer Patterns

### How much did I practice today?

Bind `:today_eastern` to today's `America/New_York` date as `YYYY-MM-DD`.

```sql
SELECT
    practice_date,
    total_session_time_sec,
    session_count,
    note_count
FROM daily_practice
WHERE practice_date = :today_eastern;
```

If no row is returned, the database may be empty or the requested date is before
the tracked date range.

### How much did I practice on a specific date?

```sql
SELECT
    practice_date,
    has_practice,
    total_session_time_sec,
    session_count,
    note_count,
    event_count
FROM daily_practice
WHERE practice_date = '2024-03-07';
```

### What was my best practice day?

```sql
SELECT
    best_day_date,
    best_day_time_sec
FROM practice_summary
WHERE id = 'summary';
```

### What is my current streak?

```sql
SELECT
    current_streak_days,
    longest_streak_days,
    last_practice_date
FROM practice_summary
WHERE id = 'summary';
```

### Show weekly practice totals.

```sql
SELECT
    week_start_date,
    week_end_date,
    practice_days,
    session_count,
    total_session_time_sec,
    note_count
FROM weekly_practice
ORDER BY week_start_date;
```

### Which weeks had the most practice time?

```sql
SELECT
    week_start_date,
    week_end_date,
    total_session_time_sec,
    practice_days,
    session_count
FROM weekly_practice
ORDER BY total_session_time_sec DESC, week_start_date DESC
LIMIT 5;
```

### Which weeks had the most sessions?

Use `RANK()` when ties matter.

```sql
WITH ranked AS (
    SELECT
        week_start_date,
        week_end_date,
        session_count,
        practice_days,
        total_session_time_sec,
        note_count,
        RANK() OVER (ORDER BY session_count DESC) AS session_rank
    FROM weekly_practice
)
SELECT
    week_start_date,
    week_end_date,
    session_count,
    practice_days,
    total_session_time_sec,
    note_count
FROM ranked
WHERE session_rank = 1
ORDER BY week_start_date;
```

### What is my median number of sessions per week?

This includes every row in `weekly_practice`, including partial boundary weeks.
For a "typical full week" answer, filter to complete weeks first.

```sql
WITH ordered AS (
    SELECT
        session_count,
        ROW_NUMBER() OVER (ORDER BY session_count) AS row_num,
        COUNT(*) OVER () AS row_count
    FROM weekly_practice
),
median_rows AS (
    SELECT
        row_count,
        session_count
    FROM ordered
    WHERE row_num IN ((row_count + 1) / 2, (row_count + 2) / 2)
)
SELECT
    MAX(row_count) AS weeks_counted,
    AVG(session_count) AS median_sessions_per_week
FROM median_rows;
```

To restrict the median to complete Monday-Sunday weeks, require seven
`daily_practice` rows per weekly row:

```sql
WITH complete_weeks AS (
    SELECT
        w.week_start_date,
        w.session_count
    FROM weekly_practice AS w
    JOIN daily_practice AS d
        ON d.week_start_date = w.week_start_date
    GROUP BY w.week_start_date, w.session_count
    HAVING COUNT(d.practice_date) = 7
),
ordered AS (
    SELECT
        session_count,
        ROW_NUMBER() OVER (ORDER BY session_count) AS row_num,
        COUNT(*) OVER () AS row_count
    FROM complete_weeks
),
median_rows AS (
    SELECT
        row_count,
        session_count
    FROM ordered
    WHERE row_num IN ((row_count + 1) / 2, (row_count + 2) / 2)
)
SELECT
    MAX(row_count) AS weeks_counted,
    AVG(session_count) AS median_sessions_per_week
FROM median_rows;
```

### List recent sessions.

```sql
SELECT
    id,
    started_at,
    ended_at,
    duration_sec,
    note_count,
    event_count
FROM sessions
ORDER BY started_at DESC
LIMIT 20;
```

### What notes did I play most often?

```sql
SELECT
    note,
    COUNT(*) AS play_count
FROM notes
GROUP BY note
ORDER BY play_count DESC, note
LIMIT 12;
```

### How dense is my playing by session length?

Use note density as a descriptive signal only: `notes_per_min` is derived from
MIDI note count and session duration, not a musical tempo estimate.

```sql
SELECT
    CASE
        WHEN duration_sec < 300 THEN '<5 min'
        WHEN duration_sec < 900 THEN '5-15 min'
        WHEN duration_sec < 1800 THEN '15-30 min'
        ELSE '30+ min'
    END AS session_length_bucket,
    COUNT(*) AS sessions,
    SUM(note_count) AS notes,
    SUM(duration_sec) AS total_duration_sec,
    SUM(note_count) / (SUM(duration_sec) / 60.0) AS notes_per_min
FROM sessions
WHERE duration_sec > 0
GROUP BY session_length_bucket
ORDER BY MIN(duration_sec);
```

Median density by bucket is safer when a few unusually dense sessions could
skew the average:

```sql
WITH bucketed AS (
    SELECT
        CASE
            WHEN duration_sec < 300 THEN '<5 min'
            WHEN duration_sec < 900 THEN '5-15 min'
            WHEN duration_sec < 1800 THEN '15-30 min'
            ELSE '30+ min'
        END AS session_length_bucket,
        CASE
            WHEN duration_sec < 300 THEN 1
            WHEN duration_sec < 900 THEN 2
            WHEN duration_sec < 1800 THEN 3
            ELSE 4
        END AS bucket_order,
        note_count / (duration_sec / 60.0) AS notes_per_min
    FROM sessions
    WHERE duration_sec > 0
),
ordered AS (
    SELECT
        session_length_bucket,
        bucket_order,
        notes_per_min,
        ROW_NUMBER() OVER (
            PARTITION BY session_length_bucket
            ORDER BY notes_per_min
        ) AS row_num,
        COUNT(*) OVER (
            PARTITION BY session_length_bucket
        ) AS row_count
    FROM bucketed
),
median_rows AS (
    SELECT
        session_length_bucket,
        bucket_order,
        notes_per_min
    FROM ordered
    WHERE row_num IN ((row_count + 1) / 2, (row_count + 2) / 2)
)
SELECT
    session_length_bucket,
    AVG(notes_per_min) AS median_notes_per_min
FROM median_rows
GROUP BY session_length_bucket, bucket_order
ORDER BY bucket_order;
```

### How many unclosed notes are there?

```sql
SELECT
    COUNT(*) AS unclosed_note_count
FROM notes
WHERE ended_at IS NULL;
```

### Which sessions contain unclosed notes?

```sql
SELECT
    s.id,
    s.started_at,
    s.duration_sec,
    COUNT(n.id) AS unclosed_note_count
FROM sessions AS s
JOIN notes AS n ON n.session_id = s.id
WHERE n.ended_at IS NULL
GROUP BY s.id
ORDER BY s.started_at DESC;
```

### Show raw events for a session.

```sql
SELECT
    unix_time,
    message_type,
    channel,
    note,
    velocity,
    raw_message,
    source_file,
    source_line
FROM midi_events
WHERE session_id = :session_id
ORDER BY unix_time, source_file, source_line;
```

### Audit a derived note back to its source events.

```sql
SELECT
    n.id AS note_id,
    n.note,
    start_event.raw_message AS start_message,
    start_event.source_file AS start_source_file,
    start_event.source_line AS start_source_line,
    end_event.raw_message AS end_message,
    end_event.source_file AS end_source_file,
    end_event.source_line AS end_source_line
FROM notes AS n
JOIN midi_events AS start_event
    ON start_event.uuid = n.start_event_uuid
LEFT JOIN midi_events AS end_event
    ON end_event.uuid = n.end_event_uuid
WHERE n.id = :note_id;
```

## Answering Guidance For AI SQL QA Agents

- Prefer a rollup table when the user asks a rollup question. For example, use
  `daily_practice` for "by day" and `weekly_practice` for "by week".
- Clarify whether a weekly answer includes partial boundary weeks. The first
  and current weekly rows can be incomplete even though `week_end_date` is the
  Sunday for that week.
- Include units when presenting durations. Values ending in `_sec` are seconds.
- Convert seconds to minutes or hours in the final natural-language answer when
  that is easier to read.
- Treat notes-per-minute as note density, not tempo.
- If a query returns `NULL` for averages or longest-session fields, explain that
  there were no sessions in that period.
- If a date row has `has_practice = 0`, answer that the day is tracked and had
  no practice, not that the data is missing.
- Use `notes.duration_sec IS NULL` to identify unclosed notes.
- Avoid analysis tables unless the user explicitly asks for phrase or tempo
  analysis and accepts that those contracts are still under review.
