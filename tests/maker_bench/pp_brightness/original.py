"""Mean and max brightness of every frame of a Typhon run.

Usage: python brightness.py --folder D:/runs/run_0042 --out D:/results
Writes brightness.csv (frame, mean, max) and prints the brightest frame.
"""
import argparse
import csv
import glob
import os

import numpy as np
from PIL import Image


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", required=True, help="the run folder")
    ap.add_argument("--out", default="results", help="where to write")
    ap.add_argument("--skip", type=int, default=0,
                    help="frames to skip at the start")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.folder, "*_frame_*.png")))
    files = files[args.skip:]
    os.makedirs(args.out, exist_ok=True)
    best = (None, -1.0)
    with open(os.path.join(args.out, "brightness.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "mean", "max"])
        for path in files:
            img = np.asarray(Image.open(path).convert("L"), dtype=np.float64)
            mean = img.mean()
            w.writerow([os.path.basename(path), round(mean, 3), int(img.max())])
            if mean > best[1]:
                best = (os.path.basename(path), mean)
    print("brightest:", best[0], round(best[1], 3))


if __name__ == "__main__":
    main()
