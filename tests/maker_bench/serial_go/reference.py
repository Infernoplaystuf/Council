"""Serial GO trigger.

One trigger each time the controller sends the line GO; a second GO within
the bounce time is ignored.
"""
import time

NEEDS = ["pyserial"]
SOURCE = "Serial GO"
SETTINGS = {"port": "COM3", "baud": 9600, "word": "GO", "min_gap_s": 0.5}
SETTINGS_HELP = {"min_gap_s": "A second GO sooner than this is a bounce"}


def check(settings):
    import serial.tools.list_ports
    ports = [p.device for p in serial.tools.list_ports.comports()]
    return "" if settings["port"] in ports else \
        f"{settings['port']} is not there (found: {', '.join(ports)})"


def watch(settings, fire, stopping, report=print):
    import serial
    last = -1e9
    with serial.Serial(settings["port"], settings["baud"],
                       timeout=0.1) as port:
        while not stopping():
            line = port.readline().decode(errors="ignore").strip()
            if line != settings["word"]:
                continue
            now = time.monotonic()
            if now - last < settings["min_gap_s"]:
                report("bounce, ignored")
                continue
            last = now
            fire(line)


if __name__ == "__main__":
    watch(dict(SETTINGS), lambda note="": print("fire", note), lambda: False)
