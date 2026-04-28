import mido
import rtmidi
import logging
import time
import json
import uuid
import sys
from models import MidiEvent
import constants

logging.basicConfig(stream=sys.stdout, level=logging.DEBUG)

class Recorder:
    def __init__(self, logfile):
        self.midiin = rtmidi.MidiIn()
        self.recorder_id = str(uuid.uuid4().hex)[:16]
        self.filepath = logfile
        self.t_last_message = None

        logging.info(f"Recording with ID {self.recorder_id}")

    def open(self):
        if self.midiin.is_port_open():
            logging.warning("Port already open")
            return True
        ports = self.midiin.get_ports()
        if not ports:
            logging.warning("No ports to open.")
            return False
        logging.info(f"Opening port: {ports}")
        try:
            self.midiin.open_port()
        except rtmidi.RtMidiError as e:
            logging.error(f"Exception when opening port: {e}")
            return False
        return True

    def start(self):
        if not self.open():
            logging.warning("Could not open midi port.")
            return
        try:
            while True:
                msg = self.midiin.get_message()
                self._process_message(msg)
                time.sleep(0.001)
        except KeyboardInterrupt:
            self.midiin.close_port()
    
    def _process_message(self, msg):
        if not msg:
            return False
        
        message, dt = msg
        timestamp = time.time()
        if dt > 1_000_000:
            logging.warning(f"Large dt: {dt}")
            ticks = 0
        else:
            ticks = mido.second2tick(dt, 480, mido.bpm2tempo(constants.RECORDING_TEMPO))
        mido_msg = mido.Message.from_bytes(message)
        mido_msg.time = ticks
        self._save_event(MidiEvent(
            mido_msg,
            dt,
            timestamp,
            self.recorder_id
        ))
        self.t_last_message = timestamp
        logging.debug(f"dt: {dt:.3f}s -> ticks: {ticks}")
        return True
    
    def _save_event(self, event: MidiEvent):
        with open(self.filepath, "a") as f:
            f.write("\n" + event.json())
        


if __name__ == "__main__":
    r = Recorder('data/sessions/sesh2.jsonl')
    r.start()
