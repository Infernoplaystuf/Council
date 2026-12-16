"""Fire a Basler camera when the rig's controller sends GO.

The controller writes a line "GO" on COM3 at 9600 baud each time a part is
in place. A second GO within half a second is a bounce and is ignored.
"""
import time

import serial
from pypylon import pylon

PORT = "COM3"
BAUD = 9600
MIN_GAP_S = 0.5

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerSelector.SetValue("FrameStart")
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing(pylon.GrabStrategy_OneByOne)

port = serial.Serial(PORT, BAUD, timeout=1)
last = -1e9
count = 0
try:
    while True:
        line = port.readline().decode(errors="ignore").strip()
        if line != "GO":
            continue
        now = time.monotonic()
        if now - last < MIN_GAP_S:
            print("bounce, ignored")
            continue
        last = now
        cam.ExecuteSoftwareTrigger()
        res = cam.RetrieveResult(5000, pylon.TimeoutHandling_ThrowException)
        count += 1
        print("picture", count, res.GrabSucceeded())
        res.Release()
except KeyboardInterrupt:
    pass
finally:
    port.close()
    cam.StopGrabbing()
    cam.Close()
