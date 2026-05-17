import logging
import os
import queue
import sys
import time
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
    with open(lock_path, "w") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logging.error("Recorder already running; exiting.")
            yield False
            return

        lock_file.write(str(os.getpid()))
        lock_file.flush()
        try:
            yield True
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def run(session_dir: Path = constants.DEFAULT_SESSION_DIR):
    os.makedirs(session_dir, exist_ok=True)
    lock_path = session_dir.parent / "daemon.lock"
    with single_instance_lock(lock_path) as has_lock:
        if not has_lock:
            return

        r = Recorder()
        count = 0
        while not r.start():
            if count == 0:
                logging.debug("No MIDI device found. Waiting for a device.")
            count += 1
            time.sleep(1)
            if count % 7200 == 0:
                logging.debug("No MIDI connection for last 2 hours")

        # write midi events to db
        try:
            while True:
                try:
                    item = r.queue.get_nowait()
                    file_path = get_event_file_path(session_dir)
                    with open(file_path, "a") as f:
                        f.write(item.json() + "\n")
                except queue.Empty:
                    time.sleep(0.1)
        except KeyboardInterrupt:
            logging.info("Stop signal recieved from keyboard")
        except Exception as e:
            logging.error(f"Unexpected error: {e}")
        finally:
            r.stop()


if __name__ == "__main__":
    run()
