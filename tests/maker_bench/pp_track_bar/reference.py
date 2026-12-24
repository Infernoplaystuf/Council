"""Track the bright bar across a run: its centre x in each frame and how
far it moved since the frame before."""
import csv
from pathlib import Path

import cv2

NAME = "Track bar"
NEEDS = ["opencv-python"]
INPUT = "frames"
SETTINGS = {"thresh": 100, "pixel_mm": 0.25}
SETTINGS_HELP = {"thresh": "grey level for the bar",
                 "pixel_mm": "mm per pixel"}


def centre_x(path, thresh):
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    _, mask = cv2.threshold(img, thresh, 255, cv2.THRESH_BINARY)
    m = cv2.moments(mask, binaryImage=True)
    if m["m00"] == 0:
        return None
    return m["m10"] / m["m00"]


def process(recording, output, settings, report=print):
    frames = sorted(Path(recording).glob("*_frame_*.png"))
    mm = settings["pixel_mm"]
    last = None
    with open(Path(output) / "track.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "x_px", "x_mm", "moved_mm"])
        for i, p in enumerate(frames):
            x = centre_x(p, settings["thresh"])
            if x is None:
                w.writerow([i, "", "", ""])
                continue
            moved = "" if last is None else round((x - last) * mm, 3)
            w.writerow([i, round(x, 2), round(x * mm, 3), moved])
            last = x
    return {"frames": len(frames)}


if __name__ == "__main__":
    import sys
    process(sys.argv[1], sys.argv[2], SETTINGS)
