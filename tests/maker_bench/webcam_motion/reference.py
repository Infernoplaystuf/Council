"""Motion trigger.

Fires when enough of the picture changed since the last one, at most once
per cooldown.
"""
import time

import cv2

NEEDS = ["opencv-python", "numpy"]
SOURCE = "Motion"
PICTURE_SIZE = 320
PICTURE_RATE = 10
SETTINGS = {"min_area": 500, "cooldown_s": 2.0, "thresh": 25}
_STATE = {"prev": None, "last": 0.0}


def look(picture, settings, report=print):
    frame = picture
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (21, 21), 0)
    if _STATE["prev"] is None:
        _STATE["prev"] = gray
        return None
    delta = cv2.absdiff(_STATE["prev"], gray)
    mask = cv2.threshold(delta, settings["thresh"], 255,
                         cv2.THRESH_BINARY)[1]
    _STATE["prev"] = gray
    if cv2.countNonZero(mask) > settings["min_area"] and \
            time.time() - _STATE["last"] > settings["cooldown_s"]:
        _STATE["last"] = time.time()
        return "motion"
    return None
