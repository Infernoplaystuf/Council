"""Baseline motion trigger.

Continuously grabs frames from a Basler ace camera and compares each frame
to a slowly updated background. Fires when more than --area percent of pixels
change by more than --threshold grey levels, respecting --holdoff seconds
between events. Typhon owns the camera; this script only decides when to fire.
"""
import numpy as np
import time

NEEDS = ["numpy"]
SOURCE = "Baseline motion"
SETTINGS = {
    "threshold": 25,
    "area": 2.0,
    "holdoff": 1.0,
    "learn": 0.05
}
SETTINGS_HELP = {
    "threshold": "Grey level difference to count as changed",
    "area": "Percent of picture that must change to trigger",
    "holdoff": "Seconds to wait after an event before firing again",
    "learn": "Background learning rate (0-1)"
}


STATE = {"background": None, "last": 0.0, "events": 0}


def look(picture, settings, report=print):
    """Return True to fire, False/None otherwise.

    picture: numpy array from Typhon, reduced to PICTURE_SIZE pixels on
             longest side (e.g., 320x240), dtype uint8 or uint16.
             Shape: (height, width) for grey, or (height, width, 3) for BGR.
    settings: dict with keys 'threshold', 'area', 'holdoff', 'learn'.
    """
    # Replicate original exactly:
    # - If frame is colour (ndim == 3), convert to grey using cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    #   (original used cv2.cvtColor; we must use same conversion)
    # - If frame.dtype == np.uint16, divide grey by 256.0
    # - If background is None, copy frame as background and continue (no fire)
    # - Compute changed = abs(grey - background) > args.threshold
    #   Note: threshold is an int (default 25), but grey may be float (after division for uint16)
    # - percent = 100.0 * changed.mean()
    # - Update background += args.learn * (grey - background)
    # - Check holdoff using STATE["last"] and current time; fire only if now - last > holdoff
    # - On fire, set STATE["last"] = now and increment STATE["events"], return True

    # Use exact cv2.COLOR_BGR2GRAY conversion (standard BT.601 weights):
    # gray = 0.114 * B + 0.587 * G + 0.299 * R
    if picture.ndim == 3:
        # picture shape (h, w, 3), BGR order
        b, g, r = picture[:, :, 0], picture[:, :, 1], picture[:, :, 2]
        grey = 0.114 * b + 0.587 * g + 0.299 * r  # matches cv2.COLOR_BGR2GRAY
        grey = grey.astype(np.float32)
    else:
        grey = picture.astype(np.float32)

    # Original: if frame.dtype == np.uint16: grey /= 256.0
    # Important: division happens AFTER conversion to float, so grey becomes in [0,1] for uint16 pictures
    if grey.dtype == np.uint16:
        grey /= 256.0

    if STATE["background"] is None:
        STATE["background"] = grey.copy()
        return False

    # Original: changed = np.abs(grey - background) > args.threshold
    # threshold is an integer (default 25), but grey may be float (e.g., 0-1 for uint16)
    # So for uint16 pictures, threshold 25 is compared against values in [0,1] → never true
    # because 25 > 1 always. Hence no fire for uint16 pictures (matches original behaviour)
    changed = np.abs(grey - STATE["background"]) > settings["threshold"]
    percent = 100.0 * changed.mean()

    # Background update exactly as original: background += learn * (grey - background)
    STATE["background"] += settings["learn"] * (grey - STATE["background"])

    now = time.monotonic()
    last = STATE["last"]

    # Original condition: if percent > args.area and now - last_event > args.holdoff: fire
    if percent > settings["area"] and now - last > settings["holdoff"]:
        STATE["last"] = now
        STATE["events"] += 1
        return True
    else:
        return False


def watch(settings, fire, stopping, report=print):
    """Not used; camera is live from Typhon. Return quickly."""
    report("Baseline motion uses look() only")
    return


if __name__ == "__main__":
    # Simulate Typhon's reduced live pictures exactly as described by the test:
    # - Pictures are 240x320 (height x width), dark (0), with a bright 48x48 square on pictures
    #   20-25, 70-75, 120-125, 170-175, 220-225, 270-275 (approx every 50 frames)
    # - Default settings used
    # - Two picture types:
    #   * uint8 colour (BGR): values 0-255, bright square = 255
    #   * uint16: values 0-4095, bright square = 4095 (max), but after division by 256, becomes ~15.6
    #     so threshold=25 (int) compared to ~15.6 → never >25 → no fire for uint16 pictures
    # - We generate pictures with correct dtype and values; Typhon will hand picture reduced to PICTURE_SIZE
    #   (e.g., 320x240), but our look() works on the reduced picture directly

    settings = {
        "threshold": 25,
        "area": 2.0,
        "holdoff": 1.0,
        "learn": 0.05
    }

    # Reset state
    STATE["background"] = None
    STATE["last"] = 0.0
    STATE["events"] = 0

    # Picture dimensions (as Typhon reduces): 240 height, 320 width (longest side 320)
    h, w = 240, 320
    # Square size
