"""
A stand-in for pyserial in a shadow run (council_core.trigger_shadow):
every port replays the sample the user gave, _shadow.SERIAL: [t, text]
lines, each sent at its time on the virtual clock. Reads wait (on that
clock) up to their timeout. What is written is recorded, never sent.
"""
import _shadow

PARITY_NONE, PARITY_EVEN, PARITY_ODD = "N", "E", "O"
STOPBITS_ONE, STOPBITS_TWO = 1, 2
EIGHTBITS, SEVENBITS = 8, 7
__version__ = "shadow"


class SerialException(IOError):
    pass


class SerialTimeoutException(SerialException):
    pass


class Serial:
    def __init__(self, port=None, baudrate=9600, *a, timeout=None, **k):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.is_open = port is not None
        self._next = 0
        self._buf = b""

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def __enter__(self):
        self.is_open = True
        return self

    def __exit__(self, *a):
        self.close()
        return False

    def _due(self):
        while self._next < len(_shadow.SERIAL) and \
                _shadow.SERIAL[self._next][0] <= _shadow.NOW[0]:
            text = str(_shadow.SERIAL[self._next][1])
            self._buf += text.encode() + b"\n"
            self._next += 1

    def _wait(self, want):
        self._due()
        if want(self._buf):
            return
        limit = None if self.timeout is None else \
            _shadow.NOW[0] + float(self.timeout)
        while not want(self._buf):
            nxt = _shadow.SERIAL[self._next][0] if \
                self._next < len(_shadow.SERIAL) else None
            if nxt is None:
                _shadow.advance(self.timeout if self.timeout is not None
                                else 0.1)
                return
            target = nxt if limit is None else min(nxt, limit)
            _shadow.advance(max(0.0, target - _shadow.NOW[0]))
            self._due()
            if limit is not None and _shadow.NOW[0] >= limit:
                return

    def readline(self, *a):
        self._wait(lambda b: b"\n" in b)
        if b"\n" in self._buf:
            line, _, self._buf = self._buf.partition(b"\n")
            return line + b"\n"
        out, self._buf = self._buf, b""
        return out

    def read_until(self, expected=b"\n", *a):
        return self.readline()

    def read(self, size=1):
        self._wait(lambda b: len(b) >= size)
        out, self._buf = self._buf[:size], self._buf[size:]
        return out

    @property
    def in_waiting(self):
        self._due()
        return len(self._buf)

    def inWaiting(self):
        return self.in_waiting

    def write(self, data):
        _shadow.record("serial_write", text=repr(data))
        return len(data)

    def flush(self):
        pass

    def reset_input_buffer(self):
        self._due()
        self._buf = b""

    flushInput = reset_input_buffer

    def reset_output_buffer(self):
        pass

    flushOutput = reset_output_buffer
