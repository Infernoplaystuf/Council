"""Take pictures with any Basler ace on a timer.

A lab script: opens the first Basler ace it finds (USB 3, GigE, ace 2 or
ace classic), puts it in software trigger mode, then fires it every
--interval seconds, --count times, after a --delay. Each picture is saved
as a PNG. A shot is skipped while a "pause" file exists in the output
folder, so someone at the rig can hold the run without stopping it.
"""
import argparse
import os
import time

from pypylon import pylon
from PIL import Image


def set_exposure(cam, microseconds):
    # ace 2 / ace USB call it ExposureTime; the GigE ace classic calls it
    # ExposureTimeAbs.
    if hasattr(cam, "ExposureTime") and pylon.IsWritable(cam.ExposureTime.Node):
        cam.ExposureTime.SetValue(float(microseconds))
    else:
        cam.ExposureTimeAbs.SetValue(float(microseconds))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--interval", type=float, default=2.0,
                    help="seconds between pictures")
    ap.add_argument("--count", type=int, default=10,
                    help="pictures to take (0 = until Ctrl+C)")
    ap.add_argument("--delay", type=float, default=0.0,
                    help="seconds to wait before the first picture")
    ap.add_argument("--exposure", type=float, default=5000.0,
                    help="exposure in microseconds")
    ap.add_argument("--out", default="ace_shots", help="folder for PNGs")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    pause_file = os.path.join(args.out, "pause")

    cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
    cam.Open()
    print("Using", cam.GetDeviceInfo().GetModelName())
    set_exposure(cam, args.exposure)
    cam.TriggerSelector.SetValue("FrameStart")
    cam.TriggerMode.SetValue("On")
    cam.TriggerSource.SetValue("Software")
    cam.StartGrabbing(pylon.GrabStrategy_OneByOne)
    converter = pylon.ImageFormatConverter()
    converter.OutputPixelFormat = pylon.PixelType_Mono8

    time.sleep(args.delay)
    taken = 0
    next_shot = time.monotonic()
    try:
        while args.count == 0 or taken < args.count:
            now = time.monotonic()
            if now < next_shot:
                time.sleep(min(0.05, next_shot - now))
                continue
            next_shot += args.interval
            if os.path.exists(pause_file):
                print("paused, skipping a shot")
                continue
            if cam.WaitForFrameTriggerReady(1000, pylon.TimeoutHandling_ThrowException):
                cam.ExecuteSoftwareTrigger()
            res = cam.RetrieveResult(5000, pylon.TimeoutHandling_ThrowException)
            if res.GrabSucceeded():
                img = converter.Convert(res).GetArray()
                Image.fromarray(img).save(os.path.join(args.out, f"shot_{taken:04d}.png"))
                taken += 1
                print(f"shot {taken}")
            res.Release()
    except KeyboardInterrupt:
        pass
    finally:
        cam.StopGrabbing()
        cam.Close()
    print("done,", taken, "pictures")


if __name__ == "__main__":
    main()
