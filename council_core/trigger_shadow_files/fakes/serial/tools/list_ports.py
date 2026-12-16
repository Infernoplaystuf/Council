"""A stand-in for serial.tools.list_ports: every port asked about is there."""


class _Port:
    def __init__(self, device):
        self.device = device
        self.name = device
        self.description = "shadow port"
        self.hwid = "SHADOW"

    def __iter__(self):
        return iter((self.device, self.description, self.hwid))


def comports(*a, **k):
    return [_Port(p) for p in ("COM1", "COM2", "COM3", "COM4", "COM5",
                               "COM6", "COM7", "COM8", "/dev/ttyUSB0",
                               "/dev/ttyACM0")]
