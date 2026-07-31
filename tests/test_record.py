from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import record  # noqa: E402


def completed_probe(returncode: int, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(["python", "-c"], returncode, "", stderr)


def test_recorder_start_returns_false_when_rtmidi_probe_aborts(monkeypatch):
    def fake_run(*args, **kwargs):
        return completed_probe(
            -6,
            "libc++abi: terminating due to unexpected exception of type RtMidiError",
        )

    def fail_midiin():
        pytest.fail("MidiIn should not be constructed after a failed probe")

    monkeypatch.setattr(record.subprocess, "run", fake_run)
    monkeypatch.setattr(record.rtmidi, "MidiIn", fail_midiin)

    recorder = record.Recorder()

    assert recorder.start() is False
    assert recorder.midiin is None


def test_recorder_start_opens_port_after_successful_probe(monkeypatch):
    class FakeMidiIn:
        def __init__(self):
            self.opened = False
            self.callback = None

        def is_port_open(self):
            return self.opened

        def get_ports(self):
            return ["keyboard"]

        def open_port(self):
            self.opened = True

        def set_callback(self, handler, context):
            self.callback = (handler, context)

    monkeypatch.setattr(
        record.subprocess, "run", lambda *args, **kwargs: completed_probe(0)
    )
    monkeypatch.setattr(record.rtmidi, "MidiIn", FakeMidiIn)

    recorder = record.Recorder()

    assert recorder.start() is True
    assert recorder.midiin.opened is True
    assert recorder.midiin.callback is not None


def test_recorder_stop_cancels_callbacks_before_closing_port(monkeypatch):
    actions = []

    class FakeMidiIn:
        def cancel_callback(self):
            actions.append("cancel_callback")

        def close_port(self):
            actions.append("close_port")

    monkeypatch.setattr(
        record.subprocess, "run", lambda *args, **kwargs: completed_probe(0)
    )
    monkeypatch.setattr(record.rtmidi, "MidiIn", FakeMidiIn)

    recorder = record.Recorder()
    recorder.stop()

    assert actions == ["cancel_callback", "close_port"]
