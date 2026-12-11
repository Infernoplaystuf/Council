"""
A simulated Do-More PLC on a conveyor, for trying the plugin without
hardware and for its tests: a Modbus TCP server on this PC (127.0.0.1)
whose registers a pretend conveyor updates.

THE PRETEND CONVEYOR
Bottles pass the photo-eye every `pitch_mm / speed_mm_s` seconds. At each
one the "ladder" adds 1 to the bottle count (MHR1 by default, wrapping at
65535, as INC on an MHR does) after `scan_ms` (the PLC's scan), and keeps
the belt speed in MHR2 (mm/s). `detections` lists when each bottle really
crossed the photo-eye (time.perf_counter()), so a test can check when the
camera fired against when the bottle reached the camera.

Only on 127.0.0.1, only while it runs; nothing is written to disk.
"""
from __future__ import annotations

import socket
import struct
import threading
import time
from typing import List, Optional

REGISTERS = 2048


class SimulatedPlc:
    def __init__(self, speed_mm_s: float = 500.0, pitch_mm: float = 200.0,
                 scan_ms: float = 1.0, count_offset: int = 0,
                 speed_offset: int = 1, running: bool = True) -> None:
        self.holding: List[int] = [0] * REGISTERS
        self.inputs: List[int] = [0] * REGISTERS
        #: coils (MC) and discrete inputs (MI), 0 or 1: the general
        #: trigger's "a bit turns on" (a test sets them)
        self.coils: List[int] = [0] * REGISTERS
        self.discretes: List[int] = [0] * REGISTERS
        self.speed_mm_s = float(speed_mm_s)
        self.pitch_mm = float(pitch_mm)
        self.scan_ms = float(scan_ms)
        self.count_offset = int(count_offset)
        self.speed_offset = int(speed_offset)
        self.belt_running = bool(running)
        self.detections: List[float] = []
        self.requests = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._server: Optional[socket.socket] = None
        self._threads: List[threading.Thread] = []
        self.port = 0
        #: the serial port's station number and speed (Modbus RTU)
        self.station = 1
        self.baud = 115200
        #: the "fire" rung (docs 3.4b): a 1 written here pulses the camera's
        #: output, and the ladder writes 0 back and counts the press
        self.fire_offset = 2
        self.presses_offset = 3
        #: when the camera's output (Y0) pulsed: bottles and presses alike
        self.pulses: List[float] = []
        self.press_pulses: List[float] = []
        #: the timer rung (docs 9.4): while the timer register (MHR5) is 0
        #: the PLC's own timer pulses the camera every timer_s; 1 stops it
        self.timer_offset = 4
        self.timer_s = 1.0
        self.timer_pulses: List[float] = []
        #: the exposure counts (docs 10): the ladder adds 1 to MHR6 when an
        #: exposure starts and 1 to MHR7 when it stops
        self.start_offset = 5
        self.stop_offset = 6
        self.exposure_starts: List[float] = []
        self.exposure_stops: List[float] = []

    # -- life -------------------------------------------------------------
    def start(self) -> "SimulatedPlc":
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        server.settimeout(0.1)
        self._server = server
        self.port = server.getsockname()[1]
        self._set_speed_register()
        for target in (self._accept, self._conveyor, self._scan):
            t = threading.Thread(target=target, daemon=True,
                                 name=f"sim-plc-{target.__name__}")
            t.start()
            self._threads.append(t)
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(1.0)

    def __enter__(self) -> "SimulatedPlc":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- the conveyor -----------------------------------------------------
    def set_speed(self, mm_s: float) -> None:
        with self._lock:
            self.speed_mm_s = float(mm_s)
            self._set_speed_register()

    def _set_speed_register(self) -> None:
        self.holding[self.speed_offset] = int(round(self.speed_mm_s)) & 0xFFFF

    @property
    def count(self) -> int:
        return self.holding[self.count_offset]

    def bottle(self) -> None:
        """One bottle crosses the photo-eye now."""
        crossed = time.perf_counter()
        with self._lock:
            self.detections.append(crossed)
            self.pulses.append(crossed)
        delay = self.scan_ms / 1000.0
        if delay > 0:
            time.sleep(delay)
        with self._lock:
            off = self.count_offset
            self.holding[off] = (self.holding[off] + 1) & 0xFFFF

    def set_bit(self, offset: int, on: bool, table: str = "coil") -> None:
        """Turn a coil (MC) or discrete input (MI) on or off now."""
        with self._lock:
            bits = self.coils if table == "coil" else self.discretes
            bits[int(offset)] = 1 if on else 0

    def set_register(self, offset: int, value: int) -> None:
        """Put a value in a holding register now (a step number, an
        encoder's count)."""
        with self._lock:
            self.holding[int(offset)] = int(value) & 0xFFFF

    def exposure_start(self) -> float:
        """An exposure starts now (the start count goes up)."""
        with self._lock:
            now = time.perf_counter()
            at = self.start_offset
            self.holding[at] = (self.holding[at] + 1) & 0xFFFF
            self.exposure_starts.append(now)
            return now

    def exposure_stop(self) -> float:
        """The exposure stops now (the stop count goes up)."""
        with self._lock:
            now = time.perf_counter()
            at = self.stop_offset
            self.holding[at] = (self.holding[at] + 1) & 0xFFFF
            self.exposure_stops.append(now)
            return now

    def _scan(self) -> None:
        """The ladder's fire rung, once a scan: a request in the fire
        register pulses the output, is cleared and counted."""
        period = max(self.scan_ms, 0.2) / 1000.0
        last_timer = time.perf_counter()
        while not self._stop.is_set():
            time.sleep(period)
            with self._lock:
                now = time.perf_counter()
                if self.holding[self.timer_offset]:
                    last_timer = now
                elif self.timer_s > 0 and now - last_timer >= self.timer_s:
                    last_timer = now
                    self.timer_pulses.append(now)
                if self.holding[self.fire_offset]:
                    now = time.perf_counter()
                    self.holding[self.fire_offset] = 0
                    at = self.presses_offset
                    self.holding[at] = (self.holding[at] + 1) & 0xFFFF
                    self.pulses.append(now)
                    self.press_pulses.append(now)

    def _conveyor(self) -> None:
        next_at = time.perf_counter() + 0.05
        while not self._stop.is_set():
            with self._lock:
                speed, pitch = self.speed_mm_s, self.pitch_mm
                running = self.belt_running
            if not running or speed <= 0 or pitch <= 0:
                next_at = time.perf_counter() + 0.05
                self._stop.wait(0.02)
                continue
            wait = next_at - time.perf_counter()
            if wait > 0.02:
                self._stop.wait(min(wait - 0.02, 0.05))
                continue
            if wait > 0:
                time.sleep(min(wait, 0.001))
                continue
            self.bottle()
            next_at += pitch / speed

    # -- the Modbus server ------------------------------------------------
    def _accept(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._server.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                return
            t = threading.Thread(target=self._serve, args=(conn,),
                                 daemon=True, name="sim-plc-conn")
            t.start()

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(0.2)
        buf = b""
        with conn:
            while not self._stop.is_set():
                try:
                    part = conn.recv(512)
                except socket.timeout:
                    continue
                except OSError:
                    return
                if not part:
                    return
                buf += part
                while len(buf) >= 7:
                    tid, proto, length, unit = struct.unpack(">HHHB", buf[:7])
                    if len(buf) < 6 + length:
                        break
                    pdu, buf = buf[7:6 + length], buf[6 + length:]
                    reply = self._answer(pdu)
                    try:
                        conn.sendall(struct.pack(">HHHB", tid, proto,
                                                 len(reply) + 1, unit) + reply)
                    except OSError:
                        return

    # -- the serial port (Modbus RTU) ---------------------------------------
    def rtu_port(self) -> "SimulatedSerialPort":
        """A stand-in for a serial port wired to this PLC (what pyserial's
        Serial gives the RTU client): each request written is answered as
        the PLC's serial port would, at `baud`."""
        return SimulatedSerialPort(self)

    def _answer(self, pdu: bytes) -> bytes:
        self.requests += 1
        fn = pdu[0] if pdu else 0

        def error(code: int) -> bytes:
            return bytes([fn | 0x80, code])

        with self._lock:
            if fn in (1, 2) and len(pdu) >= 5:
                start, count = struct.unpack(">HH", pdu[1:5])
                table = self.coils if fn == 1 else self.discretes
                if count < 1 or start + count > len(table):
                    return error(2)
                bits = table[start:start + count]
                data = bytearray((count + 7) // 8)
                for i, bit in enumerate(bits):
                    if bit:
                        data[i // 8] |= 1 << (i % 8)
                return bytes([fn, len(data)]) + bytes(data)
            if fn in (3, 4) and len(pdu) >= 5:
                start, count = struct.unpack(">HH", pdu[1:5])
                table = self.holding if fn == 3 else self.inputs
                if count < 1 or start + count > len(table):
                    return error(2)
                values = table[start:start + count]
                return bytes([fn, 2 * count]) + struct.pack(
                    f">{count}H", *values)
            if fn == 6 and len(pdu) >= 5:
                at, value = struct.unpack(">HH", pdu[1:5])
                if at >= len(self.holding):
                    return error(2)
                self.holding[at] = value
                return pdu[:5]
            if fn == 16 and len(pdu) >= 6:
                start, count, nbytes = struct.unpack(">HHB", pdu[1:6])
                if start + count > len(self.holding) or nbytes != 2 * count:
                    return error(2)
                values = struct.unpack(f">{count}H", pdu[6:6 + nbytes])
                self.holding[start:start + count] = list(values)
                return pdu[:5]
        return error(1)




class SimulatedSerialPort:
    """A serial port to a SimulatedPlc: write() a Modbus RTU request, read()
    its reply after the time the bytes take at the PLC's baud rate. A
    request for another station, or with a bad CRC, gets no reply (as on
    the wire: the read times out)."""

    def __init__(self, plc: SimulatedPlc, timeout_s: float = 0.5) -> None:
        self.plc = plc
        self.timeout_s = timeout_s
        self._reply = b""
        self.closed = False
        self.garble = False         # tests: the next reply's CRC is wrong

    def reset_input_buffer(self) -> None:
        self._reply = b""

    def write(self, frame: bytes) -> int:
        from .modbus import crc16, rtu_frame

        if self.closed:
            raise OSError("the port is closed")
        frame = bytes(frame)
        self._reply = b""
        if len(frame) < 4 or crc16(frame[:-2]) != struct.unpack(
                "<H", frame[-2:])[0] or frame[0] != self.plc.station:
            return len(frame)
        reply = rtu_frame(frame[0], self.plc._answer(frame[1:-2]))
        if self.garble:
            self.garble = False
            reply = reply[:-1] + bytes([reply[-1] ^ 0xFF])
        # 10 bits a byte (start, 8 data, stop) both ways
        time.sleep((len(frame) + len(reply)) * 10.0 / self.plc.baud)
        self._reply = reply
        return len(frame)

    def read(self, n: int) -> bytes:
        if not self._reply:
            time.sleep(self.timeout_s)
        out, self._reply = self._reply[:n], self._reply[n:]
        return out

    def close(self) -> None:
        self.closed = True
