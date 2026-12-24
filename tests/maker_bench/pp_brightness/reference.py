"""Mean and max brightness of every frame of a Typhon run: brightness.csv
(frame, mean, max), and the brightest frame."""
import csv
from pathlib import Path

import numpy as np
from PIL import Image

NAME = "Brightness"
NEEDS = ["numpy", "pillow"]
INPUT = "frames"
SETTINGS = {"skip": 0}
SETTINGS_HELP = {"skip": "frames to skip at the start"}


def process(recording, output, settings, report=print):
    files = sorted(Path(recording).glob("*_frame_*.png"))[settings["skip"]:]
    best = (None, -1.0)
    with open(Path(output) / "brightness.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "mean", "max"])
        for path in files:
            img = np.asarray(Image.open(path).convert("L"), dtype=np.float64)
            mean = img.mean()
            w.writerow([path.name, round(mean, 3), int(img.max())])
            if mean > best[1]:
                best = (path.name, mean)
    report(f"brightest: {best[0]} {round(best[1], 3)}")
    return {"brightest": best[0]}


if __name__ == "__main__":
    import sys
    process(sys.argv[1], sys.argv[2], SETTINGS)
