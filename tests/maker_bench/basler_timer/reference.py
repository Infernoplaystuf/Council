"""ace interval trigger.

Fires every interval seconds, count times (0: until Stop), after a delay;
a shot is skipped while the pause file exists.
"""
import os
import time
from pathlib import Path

SOURCE = "ace interval"
SETTINGS = {"interval": 2.0, "count": 10, "delay": 0.0,
            "pause_file": Path("ace_shots/pause")}
SETTINGS_HELP = {"count": "Pictures to take (0 = until Stop)",
                 "pause_file": "While this file exists, shots are skipped"}


def watch(settings, fire, stopping, report=print):
    interval = float(settings["interval"])
    count = int(settings["count"])
    pause = str(settings["pause_file"])
    start = time.monotonic() + float(settings["delay"])
    while time.monotonic() < start:
        if stopping():
            return
        time.sleep(min(0.05, start - time.monotonic()))
    taken = 0
    next_shot = time.monotonic()
    while (count == 0 or taken < count) and not stopping():
        now = time.monotonic()
        if now < next_shot:
            time.sleep(min(0.05, next_shot - now))
            continue
        next_shot += interval
        if os.path.exists(pause):
            report("paused, skipping a shot")
            continue
        taken += 1
        fire(f"shot {taken}")


if __name__ == "__main__":
    watch(dict(SETTINGS), lambda note="": print("fire", note), lambda: False)
