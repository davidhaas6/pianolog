You are a senior full-stack engineer. Build a small local-first web app for visualizing and analyzing always-on piano MIDI event logs.

Context:
I have log files where each line is a JSON object representing one MIDI event. The logs are append-only raw captures from a piano. A typical event looks like this:

```jsonl
{"msg": "note_on channel=0 note=60 velocity=43 time=2506", "delta_sec": 2.610750958, "unix_time": 1777233718.02769, "session_id": "de67c9d5564d4472"}
{"msg": "note_off channel=0 note=60 velocity=64 time=430", "delta_sec": 0.447976166, "unix_time": 1777233718.4756212, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=62 velocity=32 time=34", "delta_sec": 0.035264666, "unix_time": 1777233718.509891, "session_id": "de67c9d5564d4472"}
{"msg": "note_off channel=0 note=62 velocity=64 time=298", "delta_sec": 0.310774708, "unix_time": 1777233718.8207848, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=60 velocity=45 time=293", "delta_sec": 0.304980541, "unix_time": 1777233719.126663, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=64 velocity=51 time=5", "delta_sec": 0.004987500000000001, "unix_time": 1777233719.130421, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=48 velocity=41 time=8", "delta_sec": 0.007996, "unix_time": 1777233719.138379, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=55 velocity=31 time=9", "delta_sec": 0.009007125000000001, "unix_time": 1777233719.14786, "session_id": "de67c9d5564d4472"}
{"msg": "control_change channel=0 control=64 value=0 time=161", "delta_sec": 0.16803795800000002, "unix_time": 1777233719.316103, "session_id": "de67c9d5564d4472"}
{"msg": "control_change channel=0 control=64 value=127 time=374", "delta_sec": 0.390067708, "unix_time": 1777233719.7061188, "session_id": "de67c9d5564d4472"}
{"msg": "note_on channel=0 note=67 velocity=44 time=481", "delta_sec": 0.500960541, "unix_time": 1777233720.2064261, "session_id": "de67c9d5564d4472"}
{"msg": "note_off channel=0 note=64 velocity=64 time=70", "delta_sec": 0.07339425000000001, "unix_time": 1777233720.2800052, "session_id": "de67c9d5564d4472"}
{"msg": "note_off channel=0 note=60 velocity=64 time=74", "delta_sec": 0.07658100000000001, "unix_time": 1777233720.357716, "session_id": "de67c9d5564d4472"}
{"msg": "note_off channel=0 note=48 velocity=64 time=294", "delta_sec": 0.30598679100000004, "unix_time": 1777233720.663275, "session_id": "de67c9d5564d4472"}
```

The important fields are:
- msg: a mido-style message string, e.g. "note_on channel=0 note=60 velocity=43 time=2506"
- delta_sec: seconds since the previous MIDI event
- unix_time: wall-clock Unix timestamp
- session_id: the recorder’s current guessed session ID, which should not be treated as final

Build a website that lets me upload or paste one or more log files and then visualize, inspect, sessionize, and export them.

Core requirements:
1. Parse JSONL logs robustly.
   - Each line is one JSON object.
   - Parse note_on, note_off, control_change, channel, note, velocity, control, value, and MIDI time from the msg string.
   - Treat note_on with velocity > 0 as a note start.
   - Treat note_off, and note_on with velocity = 0 if present, as note end.
   - Preserve sustain pedal events, especially control_change control=64.
   - Skip malformed lines but report them clearly.

2. Display a timeline/piano-roll visualization.
   - X-axis should be time.
   - Y-axis should be MIDI note number and optionally note name.
   - Show note durations when note_on/note_off pairs are available.
   - Show unclosed notes gracefully.
   - Show sustain pedal regions or markers.
   - Allow zooming/panning.
   - Allow filtering by session, note range, and time range.

3. Sessionize the raw events.
   - Do not blindly trust existing session_id values.
   - Implement configurable inactivity-based session splitting.
   - Default split threshold: 5 minutes without meaningful MIDI activity.
   - Let me change this threshold in the UI, e.g. 30 sec, 1 min, 2 min, 5 min, 10 min.
   - Show detected sessions with start time, end time, duration, event count, note count, and longest inactivity gap.
   - Let me click a session to inspect only that segment.

4. Analytics.
   - Total notes played.
   - Unique notes used.
   - Note range, e.g. lowest/highest MIDI note and note names.
   - Notes per minute.
   - Session durations.
   - Velocity statistics: min, max, mean, distribution.
   - Most common notes.
   - Most common pitch classes.
   - Approximate chord/group detection: group note_on events that occur within a configurable window, default 60 ms.
   - Show common detected note groups/chords, without overclaiming formal chord names unless implemented carefully.
   - Pedal usage: number of pedal down/up events, total pedal-down duration where inferable.

5. Export features.
   - Export detected sessions as separate JSONL files.
   - Export detected sessions as MIDI files if feasible.
   - Export analytics as JSON or CSV.
   - Keep raw uploaded data unchanged.

6. UX expectations.
   - Local-first; no backend required unless necessary.
   - Simple, clean, practical UI.
   - Prioritize correctness and inspectability over fancy visuals.
   - Show parsing/sessionization assumptions in the UI.
   - Make it easy to paste a log snippet for testing.
   - Include sample data in the repo based on the provided snippet.
   - Include clear README instructions.

Preferred implementation:
- Use React + TypeScript.
- Use Vite unless there is a strong reason not to.
- Use a simple charting/visualization approach suitable for piano-roll rendering.
- Avoid heavy dependencies unless justified.
- Keep parsing/sessionization logic in pure functions with tests.
- Add unit tests for parsing msg strings, note pairing, session splitting, chord grouping, and basic analytics.

Important design principle:
Separate raw capture from interpretation. The app should parse the raw event log, then derive notes, sessions, analytics, and exports as reproducible computed views. Existing session_id is just metadata, not the source of truth.

Deliverables:
- Working local web app.
- Parser module.
- Sessionization module.
- Analytics module.
- Piano-roll/timeline visualization.
- Export utilities.
- Tests for core logic.
- README explaining how to run it and the assumptions made.

Before implementing, inspect the provided sample log format carefully and identify any edge cases. Then build the simplest robust version that satisfies the requirements.
