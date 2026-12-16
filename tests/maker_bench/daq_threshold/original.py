"""Take a picture when the photodiode on the NI DAQ goes over 2.5 V."""
import time

import nidaqmx
from pypylon import pylon

CHANNEL = "Dev1/ai0"
LEVEL_V = 2.5
REARM_V = 2.0

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing()

armed = True
with nidaqmx.Task() as task:
    task.ai_channels.add_ai_voltage_chan(CHANNEL)
    while True:
        v = task.read()
        if armed and v > LEVEL_V:
            cam.ExecuteSoftwareTrigger()
            cam.RetrieveResult(5000).Release()
            armed = False
            print(f"fired at {v:.2f} V")
        elif not armed and v < REARM_V:
            armed = True
        time.sleep(0.002)
