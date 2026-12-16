"""Save a picture when something moves in front of a Basler ace.

Runs any Basler ace free (continuous grabbing, low resolution preview by
binning when the camera has it) and compares each frame with a slowly
updated background. When more than --area percent of the pixels changed
by more than --threshold grey levels, it saves the frame as "an event".
After an event it waits --holdoff seconds before it can fire again.
"""
import argparse
import os
import time

import numpy as np
from pypylon import pylon
import cv2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=int, default=25)
    ap.add_argument("--area", type=float, default=2.0,
                    help="percent of the picture that must change")
    ap.add_argument("--holdoff", type=float, default=1.0)
    ap.add_argument("--learn", type=float, default=0.05,
                    help="how fast the background follows the scene (0-1)")
    ap.add_argument("--out", default="events")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
    cam.Open()
    cam.TriggerMode.SetValue("Off")
    if hasattr(cam, "BinningHorizontal"):
        cam.BinningHorizontal.SetValue(2)
        cam.BinningVertical.SetValue(2)
    cam.StartGrabbing(pylon.GrabStrategy_LatestImageOnly)

    background = None
    last_event = 0.0
    events = 0
    while cam.IsGrabbing():
        res = cam.RetrieveResult(2000, pylon.TimeoutHandling_ThrowException)
        if not res.GrabSucceeded():
            res.Release()
            continue
        frame = res.GetArray()
        res.Release()
        if frame.ndim == 3:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        grey = frame.astype(np.float32)
        if frame.dtype == np.uint16:
            grey /= 256.0
        if background is None:
            background = grey.copy()
            continue
        changed = np.abs(grey - background) > args.threshold
        percent = 100.0 * changed.mean()
        background += args.learn * (grey - background)
        now = time.monotonic()
        if percent > args.area and now - last_event > args.holdoff:
            last_event = now
            events += 1
            cv2.imwrite(os.path.join(args.out, f"event_{events:04d}.png"), frame)
            print(f"event {events}: {percent:.1f}% changed")
        cv2.imshow("ace", frame)
        if cv2.waitKey(1) == 27:
            break
    cam.StopGrabbing()
    cam.Close()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
