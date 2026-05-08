import dataclasses
import logging
import sys
import time
import uuid
from queue import Queue

import mido
import rtmidi

import constants
from models import MidiEvent

logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)


@dataclasses.dataclass
class RecorderCtx:
    queue: Queue[MidiEvent]
    recorder_id: str


class MidiInputHandler:
    def __init__(self):
        pass

    def __call__(self, event, context: RecorderCtx):
        if not event:
            return

        message, dt = event
        timestamp = time.time()
        if dt > 1_000:  # TODO: refine
            logging.warning(f"Large dt: {dt}")
            ticks = 0
        else:
            ticks = mido.second2tick(dt, 480, mido.bpm2tempo(constants.RECORDING_TEMPO))
        mido_msg = mido.Message.from_bytes(message)
        mido_msg.time = ticks
        event = MidiEvent(
            mido_msg, round(dt, 6), timestamp, context.recorder_id, uuid.uuid4().hex
        )
        context.queue.put(event)


class Recorder:
    def __init__(self):
        self.midiin = rtmidi.MidiIn()
        self.recorder_id = str(uuid.uuid4().hex)[:16]
        self.t_last_message = None
        self.queue = Queue[MidiEvent]()

    def open(self):
        if self.midiin.is_port_open():
            logging.warning("Port already open")
            return True
        ports = self.midiin.get_ports()
        if not ports:
            # logging.warning("No ports to open.")
            return False
        logging.info(f"Opening port in {ports}")
        try:
            self.midiin.open_port()
        except rtmidi.RtMidiError as e:
            logging.error(f"Exception when opening port: {e}")
            return False
        return True

    def stop(self):
        self.midiin.cancel_callback()
        self.midiin.close_port()

    def start(self):
        if not self.open():
            # logging.warning("Could not open midi port.")
            return False
        handler = MidiInputHandler()
        self.midiin.set_callback(
            handler, RecorderCtx(queue=self.queue, recorder_id=self.recorder_id)
        )
        logging.info(f"Recording with ID {self.recorder_id}")
        return True


if __name__ == "__main__":
    r = Recorder()
    r.start()
    r.stop()
