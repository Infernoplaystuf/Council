"""Take a picture each time the PLC sets coil 10 (Modbus TCP), then clear it."""
import time

from pymodbus.client import ModbusTcpClient
from pypylon import pylon

PLC = "192.168.1.50"
COIL = 10

cam = pylon.InstantCamera(pylon.TlFactory.GetInstance().CreateFirstDevice())
cam.Open()
cam.TriggerMode.SetValue("On")
cam.TriggerSource.SetValue("Software")
cam.StartGrabbing()

client = ModbusTcpClient(PLC)
client.connect()
while True:
    rr = client.read_coils(COIL, 1)
    if not rr.isError() and rr.bits[0]:
        cam.ExecuteSoftwareTrigger()
        cam.RetrieveResult(5000).Release()
        client.write_coil(COIL, False)
        print("picture")
    time.sleep(0.01)
