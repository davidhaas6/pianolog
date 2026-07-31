import logging
import os
import queue
import signal
import sys
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import fcntl

import constants
from record import Recorder

logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)


def get_event_file_path(session_dir: Path) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d")
    return session_dir / f"{timestamp}.jsonl"


@contextmanager
def single_instance_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # Opening in append mode creates the lock without truncating a holder's PID.
    # The contents are replaced only after this process owns the advisory lock.
    with lock_path.open("a+") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.error("Recorder already running; exiting.")
            yield False
            return

        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        try:
            yield True
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def install_signal_handlers(shutdown_event: threading.Event) -> None:
    def request_shutdown(_signum, _frame):
        shutdown_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)


def persist_event(session_dir: Path, item) -> None:
    file_path = get_event_file_path(session_dir)
    with file_path.open("a") as event_file:
        event_file.write(item.json() + "\n")


def drain_events(recorder: Recorder, session_dir: Path) -> int:
    drained = 0
    while True:
        try:
            item = recorder.queue.get_nowait()
        except queue.Empty:
            return drained
        persist_event(session_dir, item)
        drained += 1


def run(
    session_dir: Path = constants.DEFAULT_SESSION_DIR,
    shutdown_event: threading.Event | None = None,
    recorder_factory=Recorder,
):
    shutdown_event = shutdown_event or threading.Event()
    os.makedirs(session_dir, exist_ok=True)
    lock_path = session_dir.parent / "daemon.lock"
    with single_instance_lock(lock_path) as has_lock:
        if not has_lock:
            return

        recorder = recorder_factory()
        count = 0
        try:
            while not shutdown_event.is_set() and not recorder.start():
                if count == 0:
                    logging.debug("No MIDI device found. Waiting for a device.")
                count += 1
                if count % 7200 == 0:
                    logging.debug("No MIDI connection for last 2 hours")
                shutdown_event.wait(1)

            while not shutdown_event.is_set():
                if drain_events(recorder, session_dir) == 0:
                    shutdown_event.wait(0.1)
        except Exception as e:
            logging.exception("Unexpected recorder error: %s", e)
        finally:
            # Cancel callbacks and close the device before the final drain so no
            # producer can enqueue another event after the queue appears empty.
            recorder.stop()
            drain_events(recorder, session_dir)


if __name__ == "__main__":
    termination_event = threading.Event()
    install_signal_handlers(termination_event)
    run(shutdown_event=termination_event)
