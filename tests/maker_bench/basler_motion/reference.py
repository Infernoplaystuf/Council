"""ace motion trigger.

Fires when more than area percent of the pixels differ from a slowly
updated background by more than threshold grey levels, at most once per
holdoff.
"""
import time

import cv2
import numpy as np

NEEDS = ["numpy", "opencv-python"]
SOURCE = "ace motion"
PICTURE_SIZE = 320
PICTURE_RATE = 10
SETTINGS = {"threshold": 25, "area": 2.0, "holdoff": 1.0, "learn": 0.05}
_STATE = {"background": None, "last": 0.0}


def look(picture, settings, report=print):
    frame = picture
    if frame.ndim == 3:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    grey = frame.astype(np.float32)
    if frame.dtype == np.uint16:
        grey /= 256.0
    if _STATE["background"] is None:
        _STATE["background"] = grey.copy()
        return None
    background = _STATE["background"]
    changed = np.abs(grey - background) > settings["threshold"]
    percent = 100.0 * changed.mean()
    background += settings["learn"] * (grey - background)
    now = time.monotonic()
    if percent > settings["area"] and now - _STATE["last"] > \
            settings["holdoff"]:
        _STATE["last"] = now
        return f"{percent:.1f}% changed"
    return None
