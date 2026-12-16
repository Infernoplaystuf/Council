# Count bright pixels in each picture of a run, and list the frames where
# more than AREA percent of the picture is bright.
import os
import csv
import numpy as np
from PIL import Image

FOLDER = r"C:\Users\lab\typhon_runs\run_0007"
OUT = r"C:\Users\lab\typhon_runs\run_0007_bright"
LEVEL = 128        # grey level that counts as bright
AREA = 8.0         # percent of the picture

os.makedirs(OUT, exist_ok=True)
names = sorted(n for n in os.listdir(FOLDER) if n.endswith(".png"))
rows = []
for n in names:
    a = np.array(Image.open(os.path.join(FOLDER, n)).convert("L"))
    bright = int((a > LEVEL).sum())
    rows.append((n, bright, 100.0 * bright / a.size))

with open(os.path.join(OUT, "bright_pixels.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["file", "bright_pixels", "percent"])
    for n, b, p in rows:
        w.writerow([n, b, f"{p:.2f}"])

with open(os.path.join(OUT, "events.csv"), "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["file", "percent"])
    for n, b, p in rows:
        if p > AREA:
            w.writerow([n, f"{p:.2f}"])
print(len(rows), "pictures,", sum(1 for r in rows if r[2] > AREA), "events")
