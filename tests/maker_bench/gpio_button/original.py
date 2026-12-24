"""Fire a Basler camera when the foot switch on GPIO 17 is pressed."""
from signal import pause

from gpiozero import Button
from pypylon import pylon

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing()


def shoot():
    cam.ExecuteSoftwareTrigger()
    res = cam.RetrieveResult(5000, pylon.TimeoutHandling_ThrowException)
    print("picture", res.GrabSucceeded())
    res.Release()


button = Button(17, bounce_time=0.05)
button.when_pressed = shoot
pause()
