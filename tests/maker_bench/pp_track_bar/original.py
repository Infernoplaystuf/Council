"""Track the bright bar across a run: its centre x in each frame and how
far it moved since the frame before. OpenCV threshold + moments."""
import sys
import csv
from pathlib import Path

import cv2

THRESH = 100
PIXEL_MM = 0.25          # mm per pixel


def centre_x(path):
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    _, mask = cv2.threshold(img, THRESH, 255, cv2.THRESH_BINARY)
    m = cv2.moments(mask, binaryImage=True)
    if m["m00"] == 0:
        return None
    return m["m10"] / m["m00"]


def main(run_folder, out_folder):
    out = Path(out_folder)
    out.mkdir(parents=True, exist_ok=True)
    frames = sorted(Path(run_folder).glob("*_frame_*.png"))
    last = None
    with open(out / "track.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "x_px", "x_mm", "moved_mm"])
        for i, p in enumerate(frames):
            x = centre_x(p)
            if x is None:
                w.writerow([i, "", "", ""])
                continue
            moved = "" if last is None else round((x - last) * PIXEL_MM, 3)
            w.writerow([i, round(x, 2), round(x * PIXEL_MM, 3), moved])
            last = x
            cv2.imshow("frame", cv2.imread(str(p)))
            cv2.waitKey(1)
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "track_out")
