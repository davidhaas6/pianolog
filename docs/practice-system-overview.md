# MIDI practice system: technical and workflow reference

This document describes the source trees inspected on 2026-09-10. It is intended as a handoff to an AI system that needs to understand responsibilities, user workflows, data contracts, operational assumptions, and safe extension points across three repositories.

The requested `../sesion-explorer` directory does not exist; the actual repository is `../session-explorer`. Paths below use that name. Findings come from local source, manifests, tests, and repository documentation. Running services, browser rendering, physical MIDI capture, and deployed proxy configuration were not verified. No private `.env` files or captured practice records were needed for this overview.

## 1. What the projects form collectively

Together these projects form a local-first piano practice recording and review system. Playing a connected MIDI keyboard generates a durable event history automatically. A rebuildable analytics database turns that history into sessions and practice statistics. Two independent browser applications provide complementary views: a garden calendar for habit and progress awareness, and a session explorer for detailed listening, inspection, selection, and export.

| Repository | Responsibility | Main technologies | Persistent output/state |
| --- | --- | --- | --- |
| `midi-sink` | Capture MIDI; normalize events; derive analytics; validate and publish SQLite | Python 3.11.14+, RtMidi, mido, SQLite, Datasette, uv | Append-only JSONL; derived SQLite; logs and experimental analysis artifacts |
| `cozy-pixel-practice-calendar` | Show practice frequency and duration; navigate from a day to detailed review | React 18, JavaScript, Vite 6, Tailwind CSS 3, Vitest | No practice-data writes; fixture data is bundled for demonstration |
| `session-explorer` | Browse days/sessions; inspect piano rolls; play, save selections, export | React 19, TypeScript, Vite 7, Web Audio, smplr, Vitest | Browser `localStorage` segment definitions; downloaded JSON/MIDI |

```text
MIDI keyboard
    |
    v
midi-sink recorder --> data/sessions/YYYY-MM-DD.jsonl
                                      |
                                      v
                         full rebuild + derived analysis
                                      |
                                      v
                         candidate SQLite --> validation
                                      |
                                      v
                         published data/practice.sqlite3
                                      |
                                      v
                              Datasette HTTP API
                               /             \
                              v               v
                     Practice Calendar   Session Explorer
                              |               |
                              +-- day link -->+
                                              |
                                 listen / select / save locally
                                              |
                                       JSON or MIDI download
```

There is no shared frontend package or direct Python import into either browser app. Their integration contract is the SQLite schema exposed through Datasette, plus URL query parameters for navigation. Datasette runs as part of the backend operating setup; it is not a custom API implemented in either frontend. The sibling `piano-practice-api` directory was outside this review and is not required by the inspected clients' source paths.

This system records MIDI instructions, not acoustic audio. Browser playback synthesizes sound from normalized notes. Neither frontend currently provides server-side editing, account management, synchronized annotations, or an implemented score-aware coaching workflow.

## 2. End-to-end user workflow

1. **Play normally.** With the recorder running, connect a MIDI input and play. There is no required manual start/stop action for each practice session. The recorder initially waits for an available device.
2. **Let analysis catch up.** A separate worker periodically rebuilds all discovered capture files into SQLite. A validated candidate becomes the served database. Recording continues independently.
3. **Review the habit.** Open the calendar in API mode to see days as garden tiles, week totals, the current streak, and lifetime practice time. Fixture mode instead shows bundled demonstration records.
4. **Choose a day.** Single-click a calendar tile to select it. Double-click a practiced day to navigate to `https://sessions.home.arpa/?day=YYYY-MM-DD`.
5. **Inspect a session.** The explorer loads practiced days, sessions for the selected day, and then notes for the selected session. Its timeline preserves silence gaps in proportion to elapsed session time.
6. **Listen and isolate a passage.** Play the session or select a time interval by dragging on the timeline or editing numeric bounds. Playback uses a sampled piano when ready and a basic synth as fallback.
7. **Keep or transfer the passage.** Save a labeled segment locally, reopen/rename/delete it later, or download full-session/segment JSON or MIDI. These actions do not update SQLite or the capture files.

The feedback loop is therefore automatic capture → habit overview → detailed review → user-directed practice. Automatic musical diagnosis is limited to the backend heuristics described below.

## 3. `midi-sink`: capture and analytics backend

### Source map

| Path | Role |
| --- | --- |
| `src/daemon.py` | Recorder lifecycle, single-instance lock, daily append, signal shutdown and queue drain |
| `src/record.py` | RtMidi initialization/probe, input callback, MIDI decoding and in-memory queue |
| `src/models.py` | Serialized `MidiEvent` dataclass |
| `src/constants.py` | Project-relative capture directory and fixed MIDI encoding tempo |
| `src/sessionizer/sessionizer.py` | Input discovery/parsing, schema, session/note normalization, rollups, validation, candidate publishing, CLI/watch loop |
| `src/analyzer/analyzer.py` | Versioned phrase and tempo derivations from normalized notes |
| `src/service_status.py`, `scripts/status-services` | Compare launchd jobs with resource owners and database/API health |
| `src/exporter.py` | Small mido-based MIDI-file writer; separate from browser export |
| `src/phrase_map/` | Independent experimental reference-score matching and review pipeline |
| `tests/` | Deterministic recorder, rebuild, rollup, analyzer, validation, service-status and prototype tests |
| `launchd/` | Three macOS per-user service definitions |

### Capture semantics

`Recorder` probes RtMidi in a subprocess before constructing its own input object, isolating initialization failures that could abort the process. It opens the first available input port; there is no UI for choosing or combining devices. The callback converts raw bytes into `mido.Message`, adds a wall-clock timestamp, and queues a `MidiEvent`.

Each JSONL event has `msg` (a mido message string), `delta_sec`, `unix_time`, `recorder_id`, and `uuid`. The recorder ID identifies a recorder instance; the UUID identifies an event. The message's tick timing uses a fixed 120 BPM/480 ticks-per-quarter conversion for encoding. That constant is not a measured performance tempo. Downstream timing is based on Unix seconds.

The daemon writes one JSON object per line under `data/sessions/`. The filename uses the host's local date at write time, not a downstream Eastern-calendar session date. Each append opens and closes the file. A permanent `data/daemon.lock` file is protected by a nonblocking advisory `flock`; stale PID text alone does not establish that recording is active. On SIGINT/SIGTERM, the daemon stops callbacks, closes the device, then drains queued events.

Capture is append-only by design, but the queue is in memory and this is not a crash-proof transactional capture service. Source establishes initial device waiting, not a comprehensive hot-unplug/reconnect state machine. Do not assume every MIDI hardware event type or reconnect scenario has been exercised physically.

### Rebuild and session semantics

`rebuild(input_path, db_path, session_gap_sec)` reads one file or a directory's immediate `*.jsonl` files. It reads the full corpus into memory and sorts events by `(unix_time, source_file, source_line)`. Watch mode performs another full rebuild after each interval; it is not an incremental tailer.

Blank lines are ignored. Common malformed rows are skipped with warnings and counted in provenance. Legacy rows lacking UUIDs receive deterministic IDs derived from source path, line number and content. Moving such files can therefore change those event identities.

A new session begins when the gap between consecutive events is **strictly greater than 300 seconds** by default. File boundaries, midnight, and recorder-ID changes do not independently split sessions. All accepted events influence session bounds, including non-note messages.

A session's `duration_sec` is last event time minus first event time, including shorter pauses. A one-event session can have zero duration. The session ID is derived from its first event's recorder ID and timestamp; it is stable for equivalent boundaries, but changes to input history or gap policy can change session identity. Creation/rebuild timestamps mean repeated database artifacts are not byte-identical.

Note-on messages with positive velocity open notes; note-off or zero-velocity note-on messages close them. Matching is FIFO within `(channel, pitch)`. Unmatched starts remain rows with null end time and duration. Unmatched note-offs do not invent notes. Sustain/controller messages remain in `midi_events`, but normalization does not extend note durations to model pedal acoustics.

### Database contract

The schema is defined in `init_db()` in `src/sessionizer/sessionizer.py`; consult that code for exact columns, nullability, indexes and constraints.

| Table | Meaning and important fields | Current browser consumer |
| --- | --- | --- |
| `sessions` | `id`, Unix-second `started_at`/`ended_at`, `duration_sec`, recorder provenance, event/note counts | Explorer |
| `notes` | Session FK, MIDI pitch/channel/velocity, start/end/duration, start/end event UUIDs; open-note ends nullable | Explorer |
| `midi_events` | Event UUID, session FK, source file/line, timing, parsed message fields, `raw_message`, `raw_json` | Explorer JSON export |
| `daily_practice` | `practice_date`, Monday week key, practice flag, counts, durations, first/last session bounds | Both |
| `weekly_practice` | Monday/Sunday bounds, practice-day/session/note/event counts and time aggregates | Calendar |
| `practice_summary` | Singleton `id='summary'`; lifetime counts, averages, medians, streaks, best/last day | Calendar |
| `rebuild_status` | Singleton `id='current'`; rebuild ID/time, input/gap configuration, source and normalized counts | Operations/provenance |
| `rebuild_sources` | Per-file attempted/accepted/invalid line counts and event-time bounds | Operations/provenance |
| `analysis_runs` | Analyzer version, parameters and source rebuild ID | Analysis provenance |
| `phrase_attempts` | Within-session attempt bounds, counts, fingerprint, kind, excluded boundary gaps | No current frontend loader |
| `tempo_windows` | Attempt/run links, local estimated tempo, timing variance, steadiness, hesitation/confidence | No current frontend loader |
| `daily_practice_quality` | Raw/active/scorable time, attempt count, median steadiness and reserved metrics | No current frontend loader |

Calendar rollups use `America/New_York`, including DST, and assign the **whole session to its start date**. A session spanning midnight is not split between days. Daily rows cover the first practice date through the rebuild's current Eastern date, including days with no practice. Empty input has no daily rows but still produces a valid zero summary. Weeks start Monday; weekly average daily time uses seven days. The current streak can end yesterday if today has not yet had practice.

`first_session_at` is the day's earliest session start and `last_session_at` its latest session end. The explorer uses those Unix-time bounds to retrieve sessions, avoiding its own timezone-to-day SQL conversion. Browser display clocks use the browser timezone, which can differ from the backend's calendar policy.

### Derived musical analytics

The production analyzer version is `tempo-v1`. It groups near-simultaneous onsets within 60 ms, identifies attempt boundaries using local pulse estimates and gaps, and tries to preserve plausible integer-multiple rests. The default break threshold combines a 2-second floor with 2.5 times nearby pulse. Tempo windows use up to eight onsets and require at least five.

Estimated BPM comes from onset-gap statistics, not a score or a metronome reference. Steadiness measures timing consistency under that heuristic; it is not a musical accuracy grade. Fingerprints summarize pitch intervals and note count; they do not establish a named piece or verified repetition identity.

`active_playing_time_sec` sums derived attempt durations. `scorable_practice_time_sec` sums durations of attempts with tempo windows. Neither is identical to elapsed session time or summed key-down durations. `productive_repetition_count`, `stuck_repetition_count`, `drill_time_sec`, and `run_time_sec` are currently assigned zero placeholders, so consumers must not present them as implemented classifiers.

### Validation and publication

The rebuild writes a uniquely named candidate database next to the destination, derives analytics, closes it, and calls `validate_database()` before publication. Validation checks required tables, SQLite integrity, foreign keys, singleton rows, and cross-table aggregate/provenance consistency. It does not judge musical correctness.

On initial publication the candidate is renamed into place. When a published file already exists, SQLite's backup API copies the candidate into the existing database so long-lived readers remain attached to current data. Failed candidate creation/validation cleans up temporary artifacts and preserves the previous published database. This distinction is important: replacing an already-served database by filesystem rename can strand readers on an old inode.

### Experimental functionality

`src/phrase_map/` reads reference MIDI and normalized practice notes without writing to the production database. It compares alignment approaches, proposes repeatedly practiced score passages, and generates a self-contained review page with A/B playback, piano rolls and label export. Modules separate import/model boundaries, practice-stream loading, matching, passage proposals, evaluation and review generation.

Its reference import uses one-indexed MIDI channels 3/4 as left/right hands, retains channel 5 as separate melody evidence, and preserves absolute pitch. Matching uses session-length note chunks rather than assuming production `phrase_attempts` are ground truth. Commands include `import`, `match`, `benchmark`, and `gate`. See [phrase-map-prototype.md](phrase-map-prototype.md) for command examples and the human evaluation gate before production promotion.

At inspection, `src/analyzer/scales.py` was an **untracked local script**, separate from the production analyzer. It reads completed notes from a hard-coded local database, detects scale interval patterns, and calculates timing statistics. It imports NumPy and pretty_midi, neither declared in the project's current dependency manifest. Treat it as local experimental work, not an installed or integrated production capability. Existing unrelated `.gitignore` changes and an untracked `docs/sqlite-api-guide.md` were also present and were preserved.

## 4. `cozy-pixel-practice-calendar`: habit and progress view

The calendar uses a deliberately cozy garden metaphor: pixel textures, chunky borders, monospace labels and plant symbols. The rendered app has a top progress band, a month calendar with weekly context, navigation controls, tile details and a legend. `Inspector.jsx` exists but is not imported/rendered by the current `App.jsx`; do not infer a live inspector panel merely from that file.

The top band shows current streak, selected-week time (with best-week fallback), and lifetime time/practiced-day counts. Day tiles include session counts and duration. Day growth levels use session time: below 10 minutes seed, 10–24 sprout, 25–44 flower, 45–59 tree, and 60+ glow. Weekly states prioritize seven practice days, then at least two hours, then at least three days. These are visual habit thresholds, not scores for musical quality.

`useCalendarSelection.js` chooses the latest practiced day/week/month initially and keeps selection behavior separate from rendering. Month navigation is bounded by available daily data. Week selection favors a practiced day visible in the current month. Date-only strings are parsed as local calendar dates rather than as UTC instants.

### Data loading and configuration

`src/data/practiceData.js` owns API loading and normalization. Default `VITE_DATA_MODE` is `fixture`; only `api` activates network loading. Bundled fixtures provide Datasette-style `columns` plus array `rows` for daily, weekly and summary data.

| Build-time variable | Purpose |
| --- | --- |
| `VITE_DATA_MODE` | `fixture` by default; use `api` for real data |
| `VITE_DAILY_URL` | Daily table endpoint |
| `VITE_WEEKLY_URL` | Weekly table endpoint |
| `VITE_SUMMARY_URL` | Lifetime summary table endpoint |

Source fallback endpoints are under `http://davlab.local:8001/practice/`. The loader follows `next_url` pagination, rejects repeated page URLs, and fetches with `cache: 'no-store'`. Unlike the explorer's normalizer, this parser specifically expects `columns` and array rows. Avoid switching these endpoints to `_shape=array` without adapting it.

API mode refreshes every 30 seconds and avoids overlapping refreshes. An initial failure shows an error; a later failure retains the last successful data. This can leave a plausible but stale calendar visible. The three table requests are separate, so a rebuild between requests is not a guaranteed shared snapshot.

Normalization sorts days/weeks and builds lookup maps and best-week context. If the summary row is absent, the client derives a fallback. Its session median and streak approximations are not equivalent to backend calculations; the real `practice_summary` is authoritative.

The explorer destination is hard-coded in `App.jsx` as `https://sessions.home.arpa/`, independently of API configuration. Deployment elsewhere requires updating that target. No backend quality/phrase/tempo tables are currently loaded.

### Files to start with

- `src/App.jsx`: data refresh hook, garden components, thresholds and day-link behavior.
- `src/data/practiceData.js`, `src/data/fixtures.js`: network/data contract and demonstration source.
- `src/calendarUtils.js`, `src/useCalendarSelection.js`: date/month/week and selection logic.
- `src/Butterfly.jsx`, `src/index.css`: decoration and global styling.
- Adjacent `*.test.js`/`*.test.jsx`: pagination, month helper and selection regression coverage.

## 5. `session-explorer`: detailed review utility

The explorer is a separate read-only application with compact gray/ivory utility styling, beveled controls, restrained accent colors, day/session lists, session statistics, a proportional piano roll, playback controls, a segment editor and saved selections.

`src/main.tsx` composes the interface. Stateful responsibilities have been extracted into hooks: `usePracticeBrowser`, `usePlaybackController`, `useSegmentSelection`, `useSavedSegmentsController`, and `useSessionExports`. Pure behavior lives in `src/lib/`; explicit contracts live in `src/types.ts`.

### Datasette contract and lazy loading

`src/lib/datasette.ts` uses `VITE_DATASETTE_BASE_URL`, defaulting to `http://davlab.local:8001/practice`. It converts database snake_case fields into typed camelCase client objects, including numeric/null conversions. Row normalization accepts bare object arrays and Datasette envelopes containing array or object rows.

| User action | Request/data behavior |
| --- | --- |
| Open app | Fetch all pages of `daily_practice`; retain only practiced days, newest first |
| Select day | SQL query `sessions` within the daily row's first/last timestamp bounds |
| Select session | SQL query `notes` by session ID, paged in batches of 1,000 |
| Request JSON export | Lazily fetch `midi_events` in batches of 1,000; cache by session in memory |
| Open session not already loaded | SQL lookup by session ID |

Table endpoints use `/practice/TABLE.json`; SQL requests use `/practice.json?sql=...&_shape=array` with named parameter values. Daily pagination follows `next_url`; session note/event queries use limit/offset. The day-session query itself has no explicit pagination loop. The app does not preload all notes/events and does not poll automatically like the calendar. Reloading is relevant when the capture database has changed; an export can otherwise reuse cached events.

Links accept `?day=YYYY-MM-DD` and `?day=YYYY-MM-DD&session=SESSION_ID`; code also attempts to resolve a session-only request to a day. Missing/unresolved selections fall back to available data. Selection updates the URL with `history.replaceState`. The detail view can copy the session ID, day link and session link.

### Timeline, playback and segment coordinates

Database timestamps are absolute Unix seconds. Timeline selection bounds are seconds from the session start. For segment audio, notes are shifted to seconds from the selected segment start. The visual cursor converts that position back to the full-session coordinate system. Preserve those distinctions when editing playback or selection code.

The piano roll uses full-session proportions, so long silence gaps remain visible. Playback clips overlapping notes to selected bounds. Missing durations use a 0.18-second fallback; playback notes have a minimum 0.03-second duration, and unclosed notes are flagged for display. The browser uses smplr's `SplendidGrandPiano`, falling back to Web Audio triangle oscillators while the instrument is unavailable. The piano's sample loading is another runtime dependency; local practice storage alone does not imply sampled playback is fully offline.

Stopping sampled playback must cancel every returned per-note stop function as well as active sound. Merely calling the instrument's stop method does not cancel all queued future notes. Existing tests specifically exercise cancellation and fallback behavior.

### Saved segments

`src/lib/segments.ts` stores definitions under `midi-session-explorer:saved-segments:v1` in `localStorage`. A record includes ID, session ID, label, session-relative start/end seconds, absolute timestamps, creation time and display summaries. The user can save, reopen, rename and delete definitions.

These are pointers into session data, not copied recordings. They are scoped to browser profile and origin, do not synchronize across devices, and can be lost when browser data is cleared. Reopening resolves the original session ID; absolute timestamps are stored but do not implement automatic recovery if a rebuild changes that ID. Preserve session identity assumptions when changing the backend.

### Export behavior

JSON export includes export time, session metadata, relative/absolute selection bounds, overlapping normalized notes and raw event records within the interval. Notes retain their original normalized fields rather than being rewritten into segment-relative notes. The JSON overlap predicate differs from playback's open-note fallback behavior; do not assume identical treatment of unclosed notes at boundaries.

MIDI export is generated entirely in `src/lib/exporters.ts` from normalized playback notes. It writes a format-0, single-track Standard MIDI file at 480 ticks per quarter and fixed 120 BPM, translating observed seconds into ticks. Note-offs precede note-ons at the same tick. The fixed tempo preserves elapsed timing; it does not assert the player performed at 120 BPM.

This export reconstructs note messages and does not reproduce the full captured controller, pedal, program-change or raw-event stream. JSON is the richer diagnostic export. The Python `src/exporter.py` in midi-sink is a separate helper and is not called by the browser.

## 6. Operating and developing the system

### Backend commands

Run from `midi-sink`:

```sh
uv sync
uv run src/daemon.py
uv run python src/sessionizer/sessionizer.py --input data/sessions --db data/practice.sqlite3
uv run python src/sessionizer/sessionizer.py --watch --interval-sec 30
uv run python -m src.repertoire.nightly
uv run datasette serve data/practice.sqlite3 data/repertoire.sqlite3 --host 127.0.0.1 --port 8001
./scripts/status-services
uv run pytest
```

The recorder, watch worker and Datasette are separate long-running processes; the commands above are alternatives/individual process entry points, not a single sequential startup script. Avoid starting a manual duplicate of a loaded service.

After a reboot, log in to the DAVLAB desktop as `ops`. The installed recorder, sessionizer and Datasette agents start in that GUI session. Datasette serves both published databases on port 8001 immediately. The fourth agent, `com.midi-sink.repertoire`, registers a 03:15 local schedule and exits after each matching run. Logs live under `data/logs/`. [LaunchAgent guide](launchd-services.md)

`./scripts/status-services` checks the three persistent processes. To check the nightly schedule, use `launchctl print "gui/$(id -u)/com.midi-sink.repertoire"`. To check the last publication, query `repertoire_runs`. [Run ledger and rollout](nightly-repertoire.md#running-the-job)

See [launchd-services.md](launchd-services.md), [debugging.md](debugging.md), and [smoke-testing.md](smoke-testing.md) for installation, shutdown, ownership, logging and recovery procedures. The status utility checks resource ownership as well as job state; a PID or existing lock file alone is insufficient evidence of health.

### Frontend commands and hosting

| Repository | Install | Checks | Build output |
| --- | --- | --- | --- |
| Calendar | `npm install` | `npm run test:run` and `npm run build` | `dist/` |
| Explorer | `npm install` | `npm test` and `npm run build` | `dist/`; build runs TypeScript checking first |

Both expose Vite development/preview scripts, but their `AGENTS.md` instructions explicitly prohibit agents from launching the dev servers in this environment. Use builds/unit tests for changes and the user's normal browser setup for visual checks. This documentation task did not run application tests or builds.

`VITE_` settings are public build-time values. Rebuild static assets after changing them. Generated `dist/` is not source. Fixture mode can make the calendar appear functional even when the backend is absent; check mode before diagnosing data discrepancies.

The explorer documentation describes Caddy serving static files and proxying Datasette on the same origin. `VITE_DATASETTE_BASE_URL=/practice` supports this arrangement. Both proxy routes are required:

```text
/practice.json  -> Datasette SQL API
/practice/*    -> Datasette table endpoints
```

These routes avoid browser cross-origin/mixed-content problems in an HTTPS deployment. The calendar needs its own `/repertoire/*` proxy on `piano.home.arpa` to fetch monthly rankings. [Calendar route and smoke checks](nightly-repertoire.md#davlab-rollout) The explorer README's sample static root uses `midi-session-explorer/dist`, while the inspected checkout is named `session-explorer`; verify the real deployment path before reusing that sample. The calendar's direct HTTP source defaults likewise require appropriate browser access or deployment overrides.

Freshness has multiple layers: capture queue persistence, rebuild duration plus watch delay, Datasette visibility, then frontend fetching. The calendar adds a 30-second polling interval; the explorer loads on navigation/startup and caches exported raw events. Neither is a live MIDI monitor.

## 7. Guidance for an AI extending or diagnosing the system

| Desired change/question | Start here | Preserve/check |
| --- | --- | --- |
| Missing MIDI input or lost capture | `record.py`, `daemon.py`, service docs/status | Hardware isolation, exclusive lock, append-only source, shutdown drain |
| Unexpected session counts/durations | `Sessionizer`, rollup builders | Strict inactivity gap, all-event bounds, start-date attribution, stable IDs |
| Wrong streak/week totals | Backend daily/weekly/summary builders | Eastern dates, explicit zero days, Monday weeks, yesterday-ended streak |
| Add musical metrics | `src/analyzer/`, schema and analyzer tests | Derive from normalized notes; version/provenance; distinguish heuristics from validated outcomes |
| Database stale or candidate rejected | Rebuild metadata, validator, publish path, service status | Last valid artifact; SQLite backup publication; actual worker ownership |
| Calendar wrong/stale | Data mode/endpoints, loader, polling, selection helpers | Datasette envelope shape/pagination, authoritative summary, visual thresholds |
| Calendar-to-explorer navigation | `sessionsBaseUrl` and explorer URL handling | Day format, actual origin, session identity |
| Explorer timing or export issue | `playback.ts`, `timeline.ts`, `exporters.ts`, controller hooks | Absolute/session/segment coordinates, clipping, queued-note cancellation, controller omission |
| Saved passage missing | `segments.ts`, saved-segment controller | Browser origin/storage and original session ID; no backend synchronization |
| Monthly repertoire rankings | `src/repertoire/`, `src/phrase_map/` and [nightly repertoire](nightly-repertoire.md) | Check the latest publication, candidate evidence, and credited spans in `repertoire.sqlite3` |

Read each repository's `AGENTS.md` before editing. Keep capture, normalization, analysis, validation and serving separate. Do not manually modify generated SQLite to add durable knowledge: rebuilds regenerate it. Do not commit recordings, databases, caches, local environment files or browser storage dumps. Preserve existing local/untracked work.

Backend regression coverage includes malformed/empty rebuilds, source metadata, validation failure preservation, existing-reader refresh, signal handling and mocked recorder operations. Frontend coverage concentrates on deterministic data, selection, playback, export and storage behavior. Hardware, browser audio and deployed routing remain separate verification concerns.

For exact implementation details, prioritize the source maps above and the current code over older prose. Useful companion documents are [architecture.md](architecture.md), [phrase-map-prototype.md](phrase-map-prototype.md), the [calendar README](../../cozy-pixel-practice-calendar/README.md), and the [explorer README](../../session-explorer/README.md).
