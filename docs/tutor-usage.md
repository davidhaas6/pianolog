# Piano Tutor Usage

Pi can act as a personal piano tutor on top of the `midi-sink` analytics
database. The pipeline records and measures; Pi reasons, explains, and decides
what to practice next.

For the epic and trust contract, see `tickets/EPIC-piano-tutor.md`.

## Two-repo model

| Half | Repo | Contents |
| --- | --- | --- |
| Code + data | `midi-sink` (this repo) | `src/tutor/`, `tests/test_tutor_*.py`, `data/practice.sqlite3`, `data/coaching/` |
| Tutor surface | `../piano-tutor/` | skill, prompts, extension, launchers |

Tutor resources live in `piano-tutor/tutor/` — deliberately **not** under a
`.pi/` discovery path — so a normal coding session in `midi-sink` never
discovers them. They are loaded only by `piano-tutor/scripts/piano-pi` through
explicit `--skill`, `--prompt-template`, and `-e` flags.

## Launch

```bash
# Interactive tutor session (read-only tools)
../piano-tutor/scripts/piano-pi

# Show the fully resolved command without launching Pi
../piano-tutor/scripts/piano-pi --dry-run

# Run one command non-interactively
../piano-tutor/scripts/piano-pi --print "/daily-brief"
```

`scripts/piano-pi`:

- changes to the `piano-tutor` workspace, stores sessions under
  `midi-sink/data/coaching/sessions`, and names the session `piano`;
- disables project-local trust and all discovery, then loads the tutor skill,
  prompts, and (when present) the extension explicitly;
- allows only read-only tools. It never includes `bash`, `edit`, or `write`.

`MIDI_SINK_ROOT` overrides the default `/Users/ops/projects/midi-sink`.

## Commands

All commands load `tutor/skills/piano-tutor/SKILL.md`, then ground the answer in
read-only SQL against `data/practice.sqlite3`. Data reads go through the
`practice_*` tools once the TKT-008 extension is installed; before that, a
read-only `sqlite3` query is the development fallback.

| Command | Argument | What it does |
| --- | --- | --- |
| `/daily-brief` | `[YYYY-MM-DD]` | Yesterday's/selected day's summary, streak vs median, one focus. |
| `/drill-plan` | `[session-id or passage]` | Extracts tempo windows and proposes a bpm ladder with a success condition. |
| `/deep-review` | `<session-id>` | Inspects notes, repeated fingerprints, first-N vs last-N steadiness. |
| `/avoidance-audit` | `[trailing-days]` | Keys, registers, tempos, and modes underrepresented over the window. |
| `/session-reflection` | `[session-id or notes]` | Short reflective check-in right after playing. |

### Examples

```bash
PIANO=../piano-tutor/scripts/piano-pi

# Load the skill instructions directly
"$PIANO" --print "/skill:piano-tutor"

# A brief for the most recent practice day
"$PIANO" --print "/daily-brief"

# A brief for a specific day
"$PIANO" --print "/daily-brief 2026-10-08"

# Drill plan for a real session id
"$PIANO" --print "/drill-plan 2026-10-08T19-30-00-abcd1234"

# Deep review of one session
"$PIANO" --print "/deep-review 2026-10-08T19-30-00-abcd1234"

# Avoidance over the trailing three weeks
"$PIANO" --print "/avoidance-audit 21"

# Post-practice reflection
"$PIANO" --print "/session-reflection 2026-10-08T19-30-00-abcd1234"
```

Run `/reload` after editing a skill or prompt during an active tutor session.

## Trust and confidence contract

Facts are trustworthy. Derived musical interpretation is experimental.

| Tier | Sources | How Pi may use it |
| --- | --- | --- |
| **A — Facts** | `sessions`, `notes`, `midi_events`, `daily_practice`, `weekly_practice`, `practice_summary`, `rebuild_status`, `rebuild_sources` | State as fact. |
| **B — Experimental** | `phrase_attempts`, `tempo_windows`, `daily_practice_quality` | Hypothesis with confidence. Never the sole basis for advice. |
| **C — Prototype** | `data/phrase-map-prototype/*` | Provisional, and only after the human gate. Optional. |

Every Tier B/C claim carries a tier label and confidence value. `attempt_kind`
is always `"unknown"`; the quality placeholders (`productive_repetition_count`,
`stuck_repetition_count`, `drill_time_sec`, `run_time_sec`) are zeros and are
never presented as classifiers. The tutor stays useful with only Tier A.

## Safety

- `data/practice.sqlite3` is derived and **read-only** to the tutor. Rebuilds are
  destructive full rebuilds owned by the sessionizer and validated by
  `validate_database()` before publishing.
- Tutor-owned state goes under `data/coaching/` (gitignored), never into the
  published database.
- To rebuild from raw capture:

```bash
uv run python src/sessionizer/sessionizer.py \
  --input data/sessions --db data/practice.sqlite3
```
