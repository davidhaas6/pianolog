from __future__ import annotations

import threading
from argparse import Namespace
from pathlib import Path

from src.sessionizer import sessionizer


def watch_args(tmp_path: Path) -> Namespace:
    return Namespace(
        input=tmp_path / "sessions",
        db=tmp_path / "practice.sqlite3",
        gap_sec=300,
        watch=True,
        interval_sec=30,
    )


class IntervalTermination:
    def __init__(self):
        self.waits = []

    def is_set(self):
        return False

    def wait(self, timeout):
        self.waits.append(timeout)
        return True


def test_sessionizer_termination_interrupts_interval_wait(tmp_path, monkeypatch):
    termination = IntervalTermination()
    rebuild_calls = []
    monkeypatch.setattr(
        sessionizer,
        "rebuild",
        lambda *args: rebuild_calls.append(args) or (1, 2, 3),
    )

    sessionizer.run_loop(watch_args(tmp_path), termination)

    assert len(rebuild_calls) == 1
    assert termination.waits == [30]


def test_sessionizer_termination_during_rebuild_skips_next_iteration(
    tmp_path, monkeypatch
):
    termination = threading.Event()
    rebuild_calls = []

    def terminate_during_rebuild(*args):
        rebuild_calls.append(args)
        termination.set()
        return 1, 2, 3

    monkeypatch.setattr(sessionizer, "rebuild", terminate_during_rebuild)

    sessionizer.run_loop(watch_args(tmp_path), termination)

    assert len(rebuild_calls) == 1
