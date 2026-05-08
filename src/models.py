import json
from dataclasses import asdict, dataclass

import mido


@dataclass
class MidiEvent:
    msg: mido.Message
    delta_sec: float
    unix_time: float
    recorder_id: str
    uuid: str

    def json(self):
        d = asdict(self)
        d["msg"] = str(self.msg)
        return json.dumps(d)

    @staticmethod
    def from_json(d: dict):
        d["msg"] = mido.Message.from_str(d["msg"])
        return MidiEvent(**d)
