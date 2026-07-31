from __future__ import annotations

import os
import queue
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import daemon  # noqa: E402


class ControlledEvent:
    def __init__(self):
        self.set_value = False
        self.waits: list[float] = []

    def is_set(self):
        return self.set_value

    def wait(self, timeout):
        self.waits.append(timeout)
        self.set_value = True
        return True


class FakeRecorder:
    def __init__(self, starts: bool, actions: list[str] | None = None):
        self.starts = starts
        self.actions = actions if actions is not None else []
        self.queue = queue.Queue()
        self.start_calls = 0

    def start(self):
        self.start_calls += 1
        return self.starts

    def stop(self):
        self.actions.append("stop")


def test_lock_contention_preserves_holder_pid_and_lock_file(tmp_path: Path):
    lock_path = tmp_path / "daemon.lock"
    lock_path.write_text("old stale pid")

    with daemon.single_instance_lock(lock_path) as acquired:
        assert acquired is True
        holder_text = lock_path.read_text()
        assert holder_text == str(os.getpid())

        with daemon.single_instance_lock(lock_path) as contender_acquired:
            assert contender_acquired is False
            assert lock_path.read_text() == holder_text

    assert lock_path.exists()
    assert lock_path.read_text() == str(os.getpid())


def test_shutdown_wait_is_interruptible_while_waiting_for_device(tmp_path: Path):
    termination = ControlledEvent()
    recorder = FakeRecorder(starts=False)

    daemon.run(tmp_path / "sessions", termination, lambda: recorder)

    assert recorder.start_calls == 1
    assert termination.waits == [1]
    assert recorder.actions == ["stop"]


def test_shutdown_wait_is_interruptible_while_recording(tmp_path: Path):
    termination = ControlledEvent()
    recorder = FakeRecorder(starts=True)

    daemon.run(tmp_path / "sessions", termination, lambda: recorder)

    assert recorder.start_calls == 1
    assert termination.waits == [0.1]
    assert recorder.actions == ["stop"]


def test_recorder_stops_callbacks_before_draining_queue(tmp_path: Path):
    actions: list[str] = []
    termination = ControlledEvent()
    termination.set_value = True
    recorder = FakeRecorder(starts=True, actions=actions)

    class QueuedEvent:
        def json(self):
            actions.append("persist")
            return '{"event": true}'

    recorder.queue.put(QueuedEvent())
    session_dir = tmp_path / "sessions"

    daemon.run(session_dir, termination, lambda: recorder)

    assert actions == ["stop", "persist"]
    assert list(session_dir.glob("*.jsonl"))[0].read_text() == '{"event": true}\n'
