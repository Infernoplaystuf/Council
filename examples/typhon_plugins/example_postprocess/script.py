"""Brightness over time.

The brightness of every picture of a run, as brightness.csv: the mean,
the largest value and how many pixels are at or above a threshold.
A plain Python script: run it on its own with
    python script.py <run folder> <output folder>
or from Typhon as a post-processing plugin.
"""
import csv
import sys
from pathlib import Path

NEEDS = ["numpy", "pillow"]
INPUT = "frames"

SETTINGS = {
    "statistic": ["mean", "median", "max"],
    "threshold": 128,
    "every_nth": 1,
    "scale": 1.0,
    "dark_frame": Path(""),
    "write_csv": True,
    "label": "",
}
SETTINGS_HELP = {
    "statistic": "Which number goes in the 'brightness' column",
    "threshold": "Pixels at or above this level are counted as bright",
    "every_nth": "Use every Nth picture (1: all of them)",
    "scale": "Multiply the brightness by this (1: grey levels)",
    "dark_frame": "A picture subtracted from every frame first (optional)",
    "write_csv": "Write brightness.csv into the output folder",
    "label": "Text put in the CSV's label column",
}


def frames_of(recording):
    """The run's pictures: Typhon gives a Recording that knows them; run
    on its own, every picture in the folder."""
    frames = getattr(recording, "frames", None)
    if frames is not None:
        return list(frames)
    folder = Path(recording)
    return sorted(p for p in folder.iterdir()
                  if p.suffix.lower() in (".png", ".tif", ".tiff"))


def process(recording, output, settings, report=print):
    import numpy as np
    from PIL import Image

    frames = frames_of(recording)[::max(1, int(settings["every_nth"]))]
    dark = None
    if str(settings["dark_frame"]) not in ("", "."):
        dark = np.asarray(Image.open(settings["dark_frame"]).convert("L"),
                          dtype=np.float64)
    rows = []
    for i, path in enumerate(frames):
        grey = np.asarray(Image.open(path).convert("L"), dtype=np.float64)
        if dark is not None and dark.shape == grey.shape:
            grey = np.clip(grey - dark, 0, None)
        value = {"mean": grey.mean, "median": lambda: np.median(grey),
                 "max": grey.max}[settings["statistic"]]()
        rows.append({"frame": path.name,
                     "brightness": round(float(value) * settings["scale"], 4),
                     "max": int(grey.max()),
                     "bright_pixels": int((grey >= settings["threshold"]).sum()),
                     "label": settings["label"]})
        report(f"{i + 1}/{len(frames)} pictures", (i + 1) / max(1, len(frames)))
    if settings["write_csv"] and rows:
        with open(Path(output) / "brightness.csv", "w", newline="",
                  encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    values = [r["brightness"] for r in rows]
    print(f"{len(rows)} pictures, brightness {min(values, default=0)} to "
          f"{max(values, default=0)}")
    return {"pictures": len(rows),
            "brightest": max(rows, key=lambda r: r["brightness"])["frame"]
            if rows else None}


if __name__ == "__main__":
    defaults = {k: (v[0] if isinstance(v, list) else v)
                for k, v in SETTINGS.items()}
    process(sys.argv[1], sys.argv[2], defaults)
