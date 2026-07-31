from __future__ import annotations

import os
import shlex
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

try:
    from src.sessionizer.sessionizer import validate_database
except ModuleNotFoundError:
    from sessionizer.sessionizer import validate_database

LABEL_PREFIX = "com.midi-sink"
LOG_WARNING_BYTES = 50 * 1024 * 1024
HTTP_URL = "http://127.0.0.1:8001/"


@dataclass(frozen=True)
class LaunchInfo:
    loaded: bool | None
    state: str | None = None
    pid: int | None = None
    last_exit_code: int | None = None
    last_terminating_signal: str | None = None


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    label: str
    resource_name: str
    log_paths: tuple[Path, ...]


def parse_launchctl_print(output: str) -> LaunchInfo:
    values: dict[str, str] = {}
    expected = {
        "state",
        "pid",
        "last exit code",
        "last terminating signal",
    }
    candidates: list[tuple[int, str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if " = " not in line:
            continue
        key, value = line.split(" = ", 1)
        if key in expected:
            indentation = len(raw_line) - len(raw_line.lstrip())
            candidates.append((indentation, key, value.strip()))

    # launchctl prints nested dictionaries that can contain their own `state`
    # fields. Only parse fields at the service dictionary's outer indentation.
    if candidates:
        outer_indentation = min(item[0] for item in candidates)
        values = {
            key: value
            for indentation, key, value in candidates
            if indentation == outer_indentation
        }

    def parse_int(key: str) -> int | None:
        try:
            return int(values[key])
        except (KeyError, ValueError):
            return None

    return LaunchInfo(
        loaded=True,
        state=values.get("state"),
        pid=parse_int("pid"),
        last_exit_code=parse_int("last exit code"),
        last_terminating_signal=values.get("last terminating signal"),
    )


def inspect_launch_agent(
    label: str,
    uid: int,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> LaunchInfo:
    target = f"gui/{uid}/{label}"
    try:
        result = runner(
            ["launchctl", "print", target],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return LaunchInfo(loaded=None)
    if result.returncode == 0:
        return parse_launchctl_print(result.stdout)
    error = f"{result.stdout}\n{result.stderr}".lower()
    if "could not find service" in error or "service cannot be found" in error:
        return LaunchInfo(loaded=False)
    return LaunchInfo(loaded=None)


def parse_lsof_lock_holders(output: str) -> list[int]:
    holders: set[int] = set()
    current_pid: int | None = None
    for line in output.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            current_pid = int(line[1:])
        elif line.startswith("l") and len(line) > 1 and current_pid is not None:
            # lsof reports advisory lock modes such as r/R or w/W. An absent
            # lock field means the process merely has the file open.
            if line[1:] != "N":
                holders.add(current_pid)
    return sorted(holders)


def parse_lsof_pids(output: str) -> list[int]:
    return sorted(
        {
            int(line[1:])
            for line in output.splitlines()
            if line.startswith("p") and line[1:].isdigit()
        }
    )


def parse_exact_processes(
    output: str, expected_argv: Sequence[str], excluded_pid: int
) -> list[int]:
    matches = []
    expected = list(expected_argv)
    for line in output.splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2 or not fields[0].isdigit():
            continue
        pid = int(fields[0])
        if pid == excluded_pid:
            continue
        try:
            argv = shlex.split(fields[1])
        except ValueError:
            continue
        if argv == expected:
            matches.append(pid)
    return sorted(set(matches))


def run_resource_command(
    command: list[str],
    parser: Callable[[str], list[int]],
    runner: Callable[..., subprocess.CompletedProcess],
) -> list[int] | None:
    try:
        result = runner(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode not in (0, 1):
        return None
    return parser(result.stdout)


def recorder_lock_holders(
    lock_path: Path,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[int] | None:
    return run_resource_command(
        ["lsof", "-F", "pfnl", "--", str(lock_path)],
        parse_lsof_lock_holders,
        runner,
    )


def datasette_listener_pids(
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> list[int] | None:
    return run_resource_command(
        ["lsof", "-nP", "-iTCP:8001", "-sTCP:LISTEN", "-Fp"],
        parse_lsof_pids,
        runner,
    )


def sessionizer_worker_pids(
    expected_argv: Sequence[str],
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    excluded_pid: int | None = None,
) -> list[int] | None:
    try:
        result = runner(
            ["ps", "-axo", "pid=,args="],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return parse_exact_processes(result.stdout, expected_argv, excluded_pid or os.getpid())


def service_state(launch: LaunchInfo, resource_pids: list[int] | None) -> str:
    if launch.loaded is None or resource_pids is None:
        return "unknown"
    if not launch.loaded:
        return "unloaded" if not resource_pids else "unmanaged"
    if len(resource_pids) != 1:
        return "conflict"
    if launch.state is None or launch.pid is None:
        return "unknown"
    if launch.state not in {"active", "running"} or resource_pids[0] != launch.pid:
        return "conflict"
    return "running"


def human_size(size: int) -> str:
    units = ("B", "KiB", "MiB", "GiB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")


def format_value(value: object | None) -> str:
    return "unknown" if value is None else str(value)


def read_lock_pid(lock_path: Path) -> str | None:
    try:
        value = lock_path.read_text().strip()
    except OSError:
        return None
    return value or None


def print_log(log_path: Path, out: Callable[[str], None]) -> None:
    try:
        size = log_path.stat().st_size
    except OSError:
        out(f"  log: not created ({log_path})")
        return
    warning = " WARNING: exceeds 50 MiB" if size > LOG_WARNING_BYTES else ""
    out(f"  log: {human_size(size)} {log_path}{warning}")
    try:
        tail = log_path.read_text(errors="replace").splitlines()[-3:]
    except OSError as exc:
        out(f"  | unable to read log: {exc}")
        return
    for line in tail:
        out(f"  | {line}")


def http_health(opener=urlopen) -> str:
    try:
        with opener(HTTP_URL, timeout=2) as response:
            status = getattr(response, "status", None)
            return "healthy" if status is not None and 200 <= status < 400 else "unhealthy"
    except (HTTPError, URLError, OSError, TimeoutError):
        return "unavailable"


def latest_recording(session_dir: Path) -> str:
    recordings = list(session_dir.glob("*.jsonl"))
    if not recordings:
        return "none"
    try:
        latest = max(recordings, key=lambda path: path.stat().st_mtime)
    except OSError:
        return "unknown"
    try:
        stat = latest.stat()
    except OSError:
        return f"unknown ({latest})"
    modified = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
    return f"{human_size(stat.st_size)} {latest} (modified {modified})"


def rebuild_status(db_path: Path) -> str:
    if not db_path.exists():
        return "database not created"
    try:
        with sqlite3.connect(db_path) as conn:
            validate_database(conn)
            row = conn.execute(
                """
                SELECT rebuilt_at_utc, last_source_event_at, accepted_event_count,
                       skipped_invalid_event_count
                FROM rebuild_status
                WHERE id = 'current'
                """
            ).fetchone()
    except (sqlite3.Error, ValueError) as exc:
        return f"invalid: {exc}"
    if row is None:
        return "invalid: current rebuild metadata is missing"
    rebuilt_at, last_event, accepted, skipped = row
    return (
        f"valid; rebuilt_at_utc={rebuilt_at}; last_source_event_at={last_event}; "
        f"accepted={accepted}; skipped={skipped}"
    )


def print_service(
    spec: ServiceSpec,
    launch: LaunchInfo,
    resource_pids: list[int] | None,
    out: Callable[[str], None],
) -> None:
    out(f"{spec.name}: {service_state(launch, resource_pids)}")
    out(
        "  launchd: "
        f"state={format_value(launch.state)} pid={format_value(launch.pid)} "
        f"last_exit_code={format_value(launch.last_exit_code)} "
        f"last_terminating_signal={format_value(launch.last_terminating_signal)}"
    )
    owners = (
        "unknown"
        if resource_pids is None
        else ", ".join(map(str, resource_pids)) or "none"
    )
    out(f"  {spec.resource_name}: {owners}")
    for log_path in spec.log_paths:
        print_log(log_path, out)


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    logs = project_root / "data" / "logs"
    uid = os.getuid()
    python = project_root / ".venv" / "bin" / "python"
    sessionizer_argv = (
        str(python),
        str(project_root / "src" / "sessionizer" / "sessionizer.py"),
        "--input",
        str(project_root / "data" / "sessions"),
        "--db",
        str(project_root / "data" / "practice.sqlite3"),
        "--watch",
        "--interval-sec",
        "30",
    )
    specs = (
        ServiceSpec(
            "Recorder",
            f"{LABEL_PREFIX}.recorder",
            "flock holder PIDs",
            (logs / "recorder.log", logs / "recorder.error.log"),
        ),
        ServiceSpec(
            "Sessionizer",
            f"{LABEL_PREFIX}.sessionizer",
            "exact worker PIDs",
            (logs / "sessionizer.log", logs / "sessionizer.error.log"),
        ),
        ServiceSpec(
            "Datasette",
            f"{LABEL_PREFIX}.datasette",
            "TCP 8001 listener PIDs",
            (logs / "datasette.log", logs / "datasette.error.log"),
        ),
    )
    resources = (
        recorder_lock_holders(project_root / "data" / "daemon.lock"),
        sessionizer_worker_pids(sessionizer_argv),
        datasette_listener_pids(),
    )
    for spec, resource_pids in zip(specs, resources):
        print_service(spec, inspect_launch_agent(spec.label, uid), resource_pids, print)
        if spec.name == "Recorder":
            print(
                "  lock PID text (diagnostic, possibly stale): "
                f"{format_value(read_lock_pid(project_root / 'data' / 'daemon.lock'))}"
            )
        print()

    print(f"Datasette HTTP: {http_health()} at {HTTP_URL}")
    print(f"Latest recording: {latest_recording(project_root / 'data' / 'sessions')}")
    print(f"Rebuild status: {rebuild_status(project_root / 'data' / 'practice.sqlite3')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
