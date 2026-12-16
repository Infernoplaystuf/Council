"""Bright pixels in each picture of a run, and the frames where more than
area percent of the picture is bright."""
import csv
from pathlib import Path

import numpy as np
from PIL import Image

NAME = "Bright pixels"
NEEDS = ["numpy", "pillow"]
INPUT = "frames"
SETTINGS = {"level": 128, "area": 8.0}
SETTINGS_HELP = {"level": "grey level that counts as bright",
                 "area": "percent of the picture for an event"}


def process(recording, output, settings, report=print):
    rows = []
    for p in sorted(Path(recording).glob("*.png")):
        a = np.array(Image.open(p).convert("L"))
        bright = int((a > settings["level"]).sum())
        rows.append((p.name, bright, 100.0 * bright / a.size))
    out = Path(output)
    with open(out / "bright_pixels.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "bright_pixels", "percent"])
        for n, b, pc in rows:
            w.writerow([n, b, f"{pc:.2f}"])
    with open(out / "events.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["file", "percent"])
        for n, b, pc in rows:
            if pc > settings["area"]:
                w.writerow([n, f"{pc:.2f}"])
    events = sum(1 for r in rows if r[2] > settings["area"])
    report(f"{len(rows)} pictures, {events} events")
    return {"pictures": len(rows), "events": events}


if __name__ == "__main__":
    import sys
    process(sys.argv[1], sys.argv[2], SETTINGS)
