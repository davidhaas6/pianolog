import sys
from pathlib import Path

# midi uses this to convert ticks to seconds.
# needs to be consistent, doesn't need to match actual tempo
RECORDING_TEMPO = 120  


PROJECT_ROOT =  Path(__file__).resolve().parent.parent
DEFAULT_SESSION_DIR = (PROJECT_ROOT / "data" / "sessions").resolve()
