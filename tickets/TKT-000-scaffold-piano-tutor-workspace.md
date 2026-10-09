# TKT-000 — Scaffold the `piano-tutor` workspace

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | done |
| Depends on | — |
| Blocks | [TKT-001](TKT-001-piano-tutor-skill-and-prompts.md), [TKT-008](TKT-008-pi-adapter-and-mode-isolation.md), [TKT-004](TKT-004-scheduled-daily-brief.md) |
| Suggested order | 0 (first) |
| Primary paths | `/Users/ops/projects/piano-tutor/` (its own git repo); this ticket is tracked in `midi-sink/tickets/` |

## Context

The tutor has two halves that must not bleed into each other:

- **Code + data** live in `midi-sink` (`src/tutor/`, `tests/`, `data/`). The
  tutor code imports `src.sessionizer` to run the validated rebuild and shares
  the existing pytest suite and `data/practice.sqlite3`. Keeping it in
  `midi-sink` avoids adding a package/build step the repo deliberately lacks.
- **Pi runtime surface** (skill, prompts, extension, launchers) lives in a
  separate workspace, `piano-tutor`. These are agent-configuration artifacts,
  not pipeline code, and they must not be discoverable during a normal coding
  session in `midi-sink`.

Pi's working directory controls project configuration, resource discovery, and
session grouping. So a dedicated workspace is the strongest isolation: coding
sessions run in `midi-sink`; tutor sessions run in `piano-tutor`; neither
discovers the other's resources.

The directory `/Users/ops/projects/piano-tutor/` already exists and is empty.

## Target layout

```text
/Users/ops/projects/piano-tutor/          # this ticket scaffolds this repo
├── AGENTS.md                             # guidance for editing THIS workspace
├── README.md                             # what this is + the two-repo model
├── .gitignore
├── tutor/                                # tutor-only Pi resources (NOT under .pi/)
│   ├── skills/piano-tutor/               # TKT-001
│   │   ├── SKILL.md
│   │   └── references/
│   ├── prompts/                          # TKT-001
│   └── extensions/                       # TKT-008
└── scripts/
    ├── lib.sh                            # shared env + flag assembly
    ├── piano-pi                          # interactive tutor launcher
    └── piano-brief                       # headless daily-brief launcher
```

Deliberately **no `.pi/` directory** in `piano-tutor`. Resources under `tutor/`
are loaded only through explicit `--skill` / `--prompt-template` / `-e` flags,
so a plain `pi` session in this workspace (e.g. to edit the skill) is a normal
coding session and never becomes the piano tutor.

## The two halves

| Half | Repo | Contents | Coding sessions |
| --- | --- | --- | --- |
| Code + data | `midi-sink` | `src/tutor/`, `tests/test_tutor_*.py`, `data/practice.sqlite3`, `data/coaching/`, `tickets/` | Yes — this is the code repo |
| Tutor surface | `piano-tutor` | skill, prompts, extension, launchers | Rarely; config edits only |

Recommended workflow: build and test everything from `midi-sink`; run the tutor
by invoking `piano-tutor/scripts/piano-pi`.

## Deliverables

### Git repo

- `git init` in `/Users/ops/projects/piano-tutor/`.
- `.gitignore` covering `sessions/`, `logs/`, `*.sqlite3`, `.DS_Store`, and
  `node_modules/`.

### `AGENTS.md`

A short workspace guide stating:

- This is the Pi tutor **runtime surface**, not the pipeline code repo.
- Code lives in `midi-sink` `src/tutor/`; work is tracked in
  `midi-sink/tickets/`.
- Resources under `tutor/` are loaded only by `scripts/piano-pi`; they are
  intentionally not in `.pi/`, so a coding session here stays a coding session.
- Never write to `midi-sink/data/practice.sqlite3`.
- Prefer narrow changes; this workspace is configuration, not application code.

### `README.md`

- The two-repo model from the table above.
- How to launch the tutor and the daily brief.
- Where to code and where to run.

### `scripts/lib.sh`

Shared, sourced by both launchers:

- Resolve `MIDI_SINK_ROOT` (default `/Users/ops/projects/midi-sink`, override via
  environment) and `PIANO_TUTOR_ROOT` (this repo).
- Build the isolation flag array:
  `-na -nc -ns -np -ne --no-mcp`.
- Build resource flags conditionally: include `--skill`, `--prompt-template`,
  and `-e` only if those paths exist, so the launcher works before TKT-001 and
  TKT-008 land.
- Build the tool allowlist conditionally: start from `read`; add
  `practice_query,practice_stats,phrase_compare` only when the extension exists.
- Never include `bash`, `edit`, or `write`.

### `scripts/piano-pi`

Interactive tutor launcher:

- `cd` to `PIANO_TUTOR_ROOT` (so project config and session grouping are the
  tutor workspace).
- Pass `--session-dir "$MIDI_SINK_ROOT/data/coaching/sessions"` and
  `--name piano`.
- `exec pi <isolation flags> <resource flags> --tools <allowlist> "$@"`.
- Support `--dry-run`: print the fully resolved command with one argument per
  line (or shell-quoted) and exit without launching Pi.
- Pass all other arguments through to Pi.

### `scripts/piano-brief`

Headless launcher skeleton:

- `exec "$MIDI_SINK_ROOT/.venv/bin/python" -m src.tutor.daily_brief "$@"` with
  cwd `$MIDI_SINK_ROOT`.
- TKT-004 owns the Python module; this script is only the entry point.
- Document that it exists so a scheduler or shell alias never needs the long
  path.

## Constraints

- Do **not** create `.pi/` in `piano-tutor`; that would make the tutor
  auto-discoverable in coding sessions.
- Do **not** add any tutor resource to `midi-sink` discovery paths
  (`midi-sink/.pi/`). The existing repo has none; keep it that way.
- Do **not** move `src/tutor/` or the tests out of `midi-sink`.
- No third-party runtime dependencies for the launchers; Bash + coreutils only.

## Acceptance criteria

- [ ] `/Users/ops/projects/piano-tutor/` is a git repo with the layout above.
- [ ] `AGENTS.md` and `README.md` document the two-repo split.
- [ ] `scripts/piano-pi` and `scripts/piano-brief` are executable and pass
      `bash -n`.
- [ ] `scripts/piano-pi --dry-run` prints a command containing the isolation
      flags and absolute paths, and containing none of `bash`, `edit`, `write`.
- [ ] Running `scripts/piano-pi` before TKT-001/TKT-008 land starts a plain Pi
      session: no errors, no coding context, no tutor resources.
- [ ] A normal `pi` session in `midi-sink` discovers zero tutor resources.
- [ ] The tutor workspace is not a Python project and has no build step.

## Verification

```bash
cd /Users/ops/projects/piano-tutor
bash -n scripts/lib.sh scripts/piano-pi scripts/piano-brief
./scripts/piano-pi --dry-run
git status --short
# isolation: no tutor resources are discoverable from the code repo
cd /Users/ops/projects/midi-sink
ls .pi 2>/dev/null && echo "UNEXPECTED .pi" || echo "no .pi (expected)"
pi --verbose 2>&1 | grep -i piano-tutor && echo "UNEXPECTED discovery" || echo "no tutor discovery (expected)"
```

## Definition of done

- [ ] All deliverables committed in the new repo.
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- Writing the skill or prompts (TKT-001).
- The Pi tool adapter extension (TKT-008).
- The Python tools, store, drills, or score-aware code (TKT-002, 003, 005, 006).
- Consuming the extension from `midi-sink`.

## References

- Pi docs: `configuration.md` (working directory governs config, resources,
  sessions), `cli.md` (resource and trust flags), `skills.md`,
  `prompt-templates.md`, `extensions.md`.
- `tickets/EPIC-piano-tutor.md` — trust contract and guardrails.
- `AGENTS.md` (midi-sink) — pipeline boundaries; unchanged by this ticket.

## Work log

### 2026-10-09 — scaffolded `piano-tutor`

Created `/Users/ops/projects/piano-tutor/` as its own git repo with the target
layout:

- `git init`; `.gitignore` for `sessions/`, `logs/`, `*.sqlite3`, `.DS_Store`,
  `node_modules/`.
- `AGENTS.md` (runtime-surface guidance, no `.pi/`, read-only DB rule) and
  `README.md` (two-repo model, launch instructions).
- `scripts/lib.sh`: resolves `MIDI_SINK_ROOT` (default
  `/Users/ops/projects/midi-sink`, env-overridable) and `PIANO_TUTOR_ROOT`;
  builds isolation flags `-na -nc -ns -np -ne --no-mcp`; conditionally adds
  `--skill`, `--prompt-template`, and `-e`; tool allowlist starts at `read` and
  adds `practice_query,practice_stats,phrase_compare` only when the extension
  exists. Never `bash`/`edit`/`write`.
- `scripts/piano-pi`: cds to the tutor root, uses
  `--session-dir "$MIDI_SINK_ROOT/data/coaching/sessions" --name piano`, passes
  arguments through, and supports `--dry-run` (one shell-quoted arg per line).
- `scripts/piano-brief`: cds to `midi-sink` and execs
  `.venv/bin/python -m src.tutor.daily_brief` (module owned by TKT-004).

Commands and results:

```text
bash -n scripts/lib.sh scripts/piano-pi scripts/piano-brief   -> syntax ok
./scripts/piano-pi --dry-run                                  -> isolation flags,
  absolute skill/prompt/session paths, --tools read; no bash/edit/write tokens
ls .pi (in midi-sink)                                         -> no .pi (expected)
find ~/.pi ~/.agents -iname '*piano*'                         -> none
uv run pytest                                                 -> 74 passed
```

Notes / follow-ups:

- macOS ships Bash 3.2, where `"${empty[@]}"` trips `set -u`; the launcher
  guards optional arrays with `${arr[@]+"${arr[@]}"}`.
- The `--dry-run` output showed no resource flags before TKT-001 landed and
  includes `--skill`/`--prompt-template` after, confirming the conditional
  assembly. TKT-008 will add the extension and the `practice_*` tools.
- Added `data/coaching/` to `midi-sink/.gitignore` (runtime artifacts, not
  source).

