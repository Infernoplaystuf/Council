"""Layer flag trigger.

One trigger each time the printer's flag file appears; the flag is deleted.
"""
import os
import time
from pathlib import Path

SOURCE = "Layer flag"
SETTINGS = {"flag": Path("go.flag"), "poll_s": 0.05}


def watch(settings, fire, stopping, report=print):
    flag = str(settings["flag"])
    layers = 0
    while not stopping():
        if os.path.exists(flag):
            layers += 1
            fire(f"layer {layers}")
            os.remove(flag)
        time.sleep(settings["poll_s"])


if __name__ == "__main__":
    watch(dict(SETTINGS), lambda note="": print("fire", note), lambda: False)
