"""Take a picture when the printer drops a flag file.

The printer's PC writes go.flag into the shared folder when a layer is
done. This script fires the Basler, saves nothing itself (the camera's own
software saves), and deletes the flag.
"""
import os
import time

from pypylon import pylon

FLAG = "go.flag"
POLL_S = 0.05

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing()

layers = 0
while True:
    if os.path.exists(FLAG):
        cam.ExecuteSoftwareTrigger()
        res = cam.RetrieveResult(5000, pylon.TimeoutHandling_ThrowException)
        res.Release()
        os.remove(FLAG)
        layers += 1
        print("layer", layers)
    time.sleep(POLL_S)
