import mido
from typing import List
import constants

class Exporter:
    def __init__(self, filepath):
        self.mid = mido.MidiFile()
        self.track = mido.MidiTrack()
        self.mid.tracks.append(self.track)
        self.track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(constants.RECORDING_TEMPO)))
        self.filepath = filepath
    
    def load(self, messages: List[mido.Message]):
        for m in messages:
            self.track.append(m)
    
    def save(self):
        self.mid.save(self.filepath)
