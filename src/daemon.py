from datetime import datetime
from pathlib import Path
import time
from record import Recorder
import constants
import logging
import sys
import queue
import os

logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)


def get_event_file_path(session_dir) -> Path:
    timestamp = datetime.now().strftime("%Y-%m-%d")
    return session_dir / f"{timestamp}.jsonl"

def run(session_dir: Path = constants.DEFAULT_SESSION_DIR):
    os.makedirs(session_dir, exist_ok=True)
    r = Recorder()
    started = r.start()
    if not started:
        # TODO
        logging.error("Could not start recorder")
        return

    # write midi events to db
    try:
        while True:
            try:
                item = r.queue.get_nowait()
                file_path = get_event_file_path(session_dir)
                with open(file_path, "a") as f:
                    f.write(item.json() + "\n")
            except queue.Empty:
                time.sleep(0.2)
    except KeyboardInterrupt:
        logging.info("Stop signal recieved from keyboard")
    except Exception as e:
        logging.error(f"Unexpected error: {e}")
    finally:
        r.stop()

if __name__ == "__main__":
    run()