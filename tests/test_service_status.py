from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path
from urllib.error import URLError

import pytest

from src import service_status


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_launchctl_parser_uses_only_expected_fields():
    info = service_status.parse_launchctl_print(
        """
        state = running
        pid = 431
        runs = 5
        last exit code = 7
        last terminating signal = Killed: 9
        unrelated = ignored
        """
    )

    assert info == service_status.LaunchInfo(
        loaded=True,
        state="running",
        pid=431,
        last_exit_code=7,
        last_terminating_signal="Killed: 9",
    )


def test_launchctl_parser_leaves_missing_fields_unknown():
    info = service_status.parse_launchctl_print("state = waiting\n")

    assert info.state == "waiting"
    assert info.pid is None
    assert info.last_exit_code is None
    assert info.last_terminating_signal is None


def test_launchctl_parser_ignores_nested_state_fields():
    info = service_status.parse_launchctl_print(
        "\tstate = running\n\tpid = 431\n\tproperties = {\n\t\tstate = active\n\t}"
    )

    assert info.state == "running"
    assert info.pid == 431


def test_launchctl_missing_service_is_unloaded():
    info = service_status.inspect_launch_agent(
        "com.midi-sink.recorder",
        502,
        lambda *args, **kwargs: completed(
            113, stderr='Could not find service "com.midi-sink.recorder"'
        ),
    )

    assert info.loaded is False


def test_lsof_lock_parser_ignores_processes_without_a_lock():
    output = "p100\nf3\np200\nf4\nlW\np300\nf5\nlN\n"

    assert service_status.parse_lsof_lock_holders(output) == [200]


def test_lsof_listener_parser_returns_unique_pids():
    assert service_status.parse_lsof_pids("p100\np100\np200\n") == [100, 200]


def test_sessionizer_matching_requires_exact_argv_and_excludes_status_pid():
    expected = ["/repo/.venv/bin/python", "/repo/sessionizer.py", "--watch"]
    processes = """
      10 /repo/.venv/bin/python /repo/sessionizer.py --watch
      11 /repo/.venv/bin/python /repo/sessionizer.py --watch --extra
      12 /repo/.venv/bin/python /repo/sessionizer.py --watch
      13 python something-else.py
    """

    assert service_status.parse_exact_processes(processes, expected, 12) == [10]


@pytest.mark.parametrize("resource", ["recorder", "sessionizer", "datasette"])
def test_absent_agent_with_resource_owner_is_unmanaged(resource):
    assert (
        service_status.service_state(
            service_status.LaunchInfo(loaded=False), [100]
        )
        == "unmanaged"
    )


@pytest.mark.parametrize("resource", ["recorder", "sessionizer", "datasette"])
@pytest.mark.parametrize("owners", [[], [100, 101], [999]])
def test_loaded_agent_with_missing_duplicate_or_mismatched_owner_is_conflict(
    resource, owners
):
    launch = service_status.LaunchInfo(loaded=True, state="running", pid=100)
    expected = "running" if owners == [100] else "conflict"

    assert service_status.service_state(launch, owners) == expected


def test_unknown_launch_or_resource_state_is_not_guessed():
    assert service_status.service_state(
        service_status.LaunchInfo(loaded=None), []
    ) == "unknown"
    assert service_status.service_state(
        service_status.LaunchInfo(loaded=True, state="running", pid=1), None
    ) == "unknown"


def test_active_launchctl_state_with_matching_owner_is_running():
    launch = service_status.LaunchInfo(loaded=True, state="active", pid=100)

    assert service_status.service_state(launch, [100]) == "running"


class Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_http_health_uses_stubbed_response():
    assert service_status.http_health(lambda *args, **kwargs: Response()) == "healthy"
    assert service_status.http_health(
        lambda *args, **kwargs: (_ for _ in ()).throw(URLError("offline"))
    ) == "unavailable"


def test_rebuild_status_calls_shared_database_validator(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "practice.sqlite3"
    sqlite3.connect(db_path).close()
    calls = []

    def reject(conn):
        calls.append(conn)
        raise ValueError("shared validator rejected database")

    monkeypatch.setattr(service_status, "validate_database", reject)

    assert service_status.rebuild_status(db_path) == (
        "invalid: shared validator rejected database"
    )
    assert len(calls) == 1
