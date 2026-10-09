# TKT-008 — Pi tool adapter and mode isolation

| Field | Value |
| --- | --- |
| Epic | [EPIC-001](EPIC-piano-tutor.md) |
| Status | done |
| Depends on | [TKT-000](TKT-000-scaffold-piano-tutor-workspace.md), [TKT-002](TKT-002-read-only-practice-tools.md) |
| Blocks | [TKT-004](TKT-004-scheduled-daily-brief.md) (headless tool use), [TKT-005](TKT-005-score-aware-coaching.md), [TKT-006](TKT-006-closed-loop-drill-tracking.md) |
| Suggested order | 2 (after TKT-002) |
| Primary paths | `/Users/ops/projects/piano-tutor/tutor/extensions/piano-practice.ts`, `/Users/ops/projects/piano-tutor/scripts/lib.sh` |

## Context

TKT-002 builds the Python tools in `midi-sink/src/tutor/`. This ticket exposes
them to Pi as registered tools **from the tutor workspace**, and enforces the
mode boundary so a tutor session cannot act like a coding session.

The extension lives in `piano-tutor`, not `midi-sink/.pi/extensions/`. That is
deliberate: an extension in the code repo's discovery path would register
practice tools in every coding session there.

## Goal

1. An extension at `piano-tutor/tutor/extensions/piano-practice.ts` that
   registers the four TKT-002 tools as thin adapters over
   `python -m src.tutor.tools`.
2. Wire the launcher (`scripts/lib.sh` / `scripts/piano-pi`) to load it
   explicitly with `-e` and add the tool names to the allowlist.
3. A defense-in-depth guard so tutor sessions cannot write files even if the
   launcher is misconfigured.

## Deliverables

- `piano-tutor/tutor/extensions/piano-practice.ts`
- Updated `piano-tutor/scripts/lib.sh` and `scripts/piano-pi` to include the
  extension and its tools when the extension file exists.
- `piano-tutor/README.md` note on the extension and the guard.
- Optional: `piano-tutor/package.json` (dev-only) for editor types. No build
  step; Pi loads the TypeScript directly via jiti.

## Tool adapters

Register with `pi.registerTool`, schema via `typebox` `Type.Object`:

| Tool | Invokes |
| --- | --- |
| `practice_query` | `python -m src.tutor.tools query --sql <sql>` |
| `practice_stats` | `python -m src.tutor.tools stats --scope <scope> [...]` |
| `phrase_compare` | `python -m src.tutor.tools phrase-compare [--since ...] [--min-attempts N]` |
| `rebuild_practice_db` | `python -m src.tutor.tools rebuild [--gap-sec N]` |

Adapter rules:

- Resolve the interpreter once: prefer `$MIDI_SINK_ROOT/.venv/bin/python`, fall
  back to `uv run python`.
- Run with cwd `$MIDI_SINK_ROOT` so `-m src.tutor.tools` resolves.
- Pass arguments as an argv array; never build a shell string.
- Time out long calls (e.g. 120 s) and surface stderr on non-zero exit.
- Return the CLI's JSON stdout as tool text. Do not reinterpret or summarize it;
  the model must see `evidence_tier`, `provisional`, and `confidence`.
- Do not start long-lived processes in the extension factory.

Later tickets add `passage_progress` (TKT-005) and `drill_assign` /
`drill_review` (TKT-006) as additional adapters in this same file.

## Mode isolation (defense in depth)

The launcher already excludes `bash`, `edit`, and `write` via `--tools`. Add a
guard for the case where it is bypassed:

- Register a `tool_call` handler that blocks `edit`, `write`, and destructive
  `bash` (e.g. redirects, `rm`, `mv`, `git` write verbs) when tutor mode is
  active.
- Determine tutor mode from an environment variable the launcher exports, e.g.
  `PIANO_TUTOR_MODE=1`. Do not infer it from the presence of the skill.
- Return a clear block reason so the model reports it rather than retrying.
- Keep the guard small and independent of the tool adapters so it can be tested
  or disabled separately.

## Acceptance criteria

- [ ] The four tools register and return the exact JSON from the Python CLI.
- [ ] The extension loads via `scripts/piano-pi` and never via a plain `pi`
      session in `midi-sink`.
- [ ] `scripts/piano-pi --dry-run` shows `-e .../piano-practice.ts` and a
      `--tools` list with the four tools and **without** `bash`, `edit`, `write`.
- [ ] With `PIANO_TUTOR_MODE=1` set, an `edit`/`write`/destructive-`bash` call is
      blocked with a clear reason.
- [ ] Adapters never build shell strings and never mutate
      `practice.sqlite3`.
- [ ] `rebuild_practice_db` still goes through `src.sessionizer.rebuild`.

## Verification

```bash
cd /Users/ops/projects/piano-tutor
bash -n scripts/lib.sh scripts/piano-pi
./scripts/piano-pi --dry-run
# interactive smoke test:
./scripts/piano-pi          # then ask: "list your tools" / "run practice_stats lifetime"
```

From `midi-sink`, confirm the extension is not discovered:

```bash
cd /Users/ops/projects/midi-sink
pi --verbose 2>&1 | grep -i piano-practice && echo "UNEXPECTED" || echo "not discovered (expected)"
```

## Definition of done

- [ ] All deliverables committed (in `piano-tutor`).
- [ ] Acceptance criteria met with evidence.
- [ ] `## Work log` appended below.
- [ ] Ticket `Status` set to `done`.

## Out of scope

- The Python tool implementations (TKT-002).
- Adding `passage_progress` / drill tools (TKT-005, TKT-006 add their adapters
  here).
- The headless orchestrator (TKT-004) beyond loading these tools.
- Changing `midi-sink` discovery paths.

## References

- Pi docs: `extensions.md`, `cli.md` (resource/tool/trust flags),
  `configuration.md` (resource locations, working-directory scoping).
- `examples/extensions/` — `registerTool`, `tool_call` guard, and `typebox`
  schema patterns.
- `tickets/TKT-002-read-only-practice-tools.md` — CLI contract.
- `tickets/TKT-000-scaffold-piano-tutor-workspace.md` — launcher and layout.

## Work log

### 2026-10-09 — TKT-008 Pi tool adapter and mode isolation

Committed in `piano-tutor` (9d3c33a):

- `tutor/extensions/piano-practice.ts`: registers `practice_query`,
  `practice_stats`, `phrase_compare`, and `rebuild_practice_db` as thin
  adapters over `python -m src.tutor.tools`. Interpreter resolved once
  (`$MIDI_SINK_ROOT/.venv/bin/python`, else `uv run python`), argv arrays only,
  120 s timeout, stderr surfaced on non-zero exit, CLI JSON returned verbatim.
- `tutor/extensions/guard.ts`: pure `isTutorMode` / `destructiveBashReason`
  helpers plus `registerReadOnlyGuard`, which blocks `edit`, `write`, and
  destructive `bash` only while `PIANO_TUTOR_MODE=1` is exported.
- `scripts/lib.sh`: exports `PIANO_TUTOR_MODE=1` and adds
  `rebuild_practice_db` to the conditional allowlist (four tools, never
  `bash`/`edit`/`write`).
- `README.md`: documents the adapter and guard.

The extension lives in `piano-tutor/tutor/extensions/`, not a `.pi/` discovery
path, and is loaded only by `scripts/piano-pi` via `-e`.

Commands run and results:

```
cd /Users/ops/projects/piano-tutor
bash -n scripts/lib.sh scripts/piano-pi                                  # OK
./scripts/piano-pi --dry-run                                             # -e .../piano-practice.ts; --tools read,practice_query,practice_stats,phrase_compare,rebuild_practice_db
node --input-type=module -e '... guard.ts ...'                           # rm/mv/git commit/redirect/sed -i blocked; ls/cat/git status allowed
./scripts/piano-pi -p "Call practice_stats lifetime ..."             # tool returned exact CLI JSON (evidence_tier=fact, source_rebuild_id=...)
PIANO_TUTOR_MODE=1 pi -e .../piano-practice.ts -t read,bash -p "run rm -rf"  # bash blocked: "Tutor sessions are read-only: file deletion is not allowed."
cd /Users/ops/projects/midi-sink
pi --verbose --no-session -p "Reply OK" | grep -i piano-practice          # not discovered (expected)
```

Notes / follow-ups:

- Re-run the `/daily-brief`, `/drill-plan`, `/deep-review`, `/avoidance-audit`
  real-data verification now that `practice_*` tools exist (the TKT-001
  deferred item). That grounding pass is the remaining follow-up.
- TKT-005 and TKT-006 add `passage_progress`, `drill_assign`, and `drill_review`
  adapters in this same file.

