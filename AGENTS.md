# Repository Guidelines

## Project Structure & Module Organization

This is a small Python MIDI recorder. Core source files live in `src/`.
`src/daemon.py` is the long-running entry point that waits for a MIDI device and writes events. `src/record.py` owns RtMidi input setup, callbacks, and event queueing. `src/models.py` defines the `MidiEvent` JSON model, while `src/constants.py` holds shared defaults such as the recording tempo and session directory. Session processing code belongs under `src/sessionizer/`. Example or exploratory scripts live in `examples/`; project notes live in `docs/`; captured runtime data is written under `data/` and should not be treated as source.

## Build, Test, and Development Commands

- `uv sync`: install the pinned Python dependencies from `pyproject.toml` and `uv.lock`.
- `uv run src/daemon.py`: run the passive MIDI recorder locally. Connect a MIDI input device first.
- `./check-device.sh`: inspect whether the system can see MIDI devices.
- `uv run python examples/test_out.py`: run the example output script when checking serialization or generated event data.

There is no package build step yet; treat this as a runnable application repository.

## Coding Style & Naming Conventions

Use Python 3.11-compatible code. Follow standard PEP 8 conventions: 4-space indentation, `snake_case` functions and variables, `PascalCase` classes, and uppercase module constants. Keep modules small and focused on one responsibility. Prefer dataclasses for simple data containers, as in `MidiEvent` and `RecorderCtx`. Use `pathlib.Path` for filesystem paths when adding new file handling. Logging should go through the `logging` module rather than `print` in application code.

## Testing Guidelines

No formal test framework is configured yet. When adding tests, use `pytest`, place tests under `tests/`, and name files `test_*.py`. Focus first on deterministic units: `MidiEvent.json()`, `MidiEvent.from_json()`, sessionizer behavior, file path generation, and queue-to-file writing. Hardware-dependent MIDI tests should be isolated behind fakes or mocks so CI and local runs do not require a connected keyboard.

## Commit & Pull Request Guidelines

Recent commits use short, imperative summaries such as `infra` and `robustify open func`. Keep commit subjects concise and action-oriented, for example `add sessionizer tests` or `handle missing midi ports`.

Pull requests should include a brief description, the commands run for verification, and notes about any hardware-tested behavior. Link related issues when available. Include sample JSONL output only when event schema or recording behavior changes.

## Agent-Specific Instructions

Do not commit generated recordings or local environment files. Avoid broad refactors while changing recorder behavior; MIDI capture, serialization, and sessionization are separate concerns in this repo.
