import logging
import os
import queue
import sys
import time
from datetime import datetime
from pathlib import Path

import constants
from record import Recorder

logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)


def get_event_file_path(session_dir: Path) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d")
    return session_dir / f"{timestamp}.jsonl"


def run(session_dir: Path = constants.DEFAULT_SESSION_DIR):
    os.makedirs(session_dir, exist_ok=True)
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
