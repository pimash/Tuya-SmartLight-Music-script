"""LSC DJ Sync: make LSC Smart Connect (Tuya) lamps move with your DJ set, live."""
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")     # numpy: extra threads would only get in the way of the audio

__version__ = "3.2.1"
