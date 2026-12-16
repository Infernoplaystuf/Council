"""New file trigger.

One trigger each time a new file appears in a folder: another program's
output, a test rig's log, a file a PLC's PC writes. Files there before
Start are not counted.
"""
import os
import sys
import time
from pathlib import Path

NEEDS = []
SOURCE = "New file in folder"
SETTINGS = {
    "folder": Path(""),
    "pattern": "*",
    "poll_ms": 20,
    "every_nth": 1,
}
SETTINGS_HELP = {
    "folder": "The folder to watch",
    "pattern": "Only files whose name matches this (*.txt, done_*)",
    "poll_ms": "How often the folder is looked at, in milliseconds",
    "every_nth": "Fire on every Nth new file only",
}


def check(settings):
    folder = str(settings["folder"])
    if folder in ("", "."):
        return "pick the folder to watch in its window"
    if not Path(folder).is_dir():
        return f"the folder to watch ({folder}) is not there"
    return ""


def _names(folder, pattern):
    try:
        return {p.name for p in Path(folder).glob(pattern) if p.is_file()}
    except OSError:
        return set()


def watch(settings, fire, stopping, report=print):
    folder, pattern = settings["folder"], settings["pattern"] or "*"
    seen = _names(folder, pattern)
    wait = max(1, int(settings["poll_ms"])) / 1000.0
    nth = max(1, int(settings["every_nth"]))
    count = 0
    report(f"watching {folder} ({len(seen)} files there already)")
    while not stopping():
        now = _names(folder, pattern)
        for name in sorted(now - seen):
            count += 1
            if count % nth == 0:
                fire(name)
        seen = now
        time.sleep(wait)


if __name__ == "__main__":
    # On its own: python script.py <folder> prints each new file.
    def show(note=""):
        print("fire", note)
    watch({"folder": sys.argv[1], "pattern": "*", "poll_ms": 20,
           "every_nth": 1}, show, lambda: False)
