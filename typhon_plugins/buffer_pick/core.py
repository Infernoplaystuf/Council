"""
typhon.buffer_pick's working parts, none of them Qt: the settings, the
serial message splitter, the rolling buffer of a run's frames (one per
camera), the picks, the max and sum frames and the files they are saved in.

STANDARD LIBRARY ONLY, AS EVERY BUILT-IN PLUGIN'S FOLDER. The frames are
numpy arrays, but nothing here imports numpy: it uses the arrays' own
methods (astype, copy, max, tobytes, comparison and +=), and writes PNG and
TIFF with zlib and struct.

THE BUFFER HOLDS THE FRAMES, NOT COPIES. A frame's array comes from the
camera's FramePool, which hands an array out again only when nothing else
refers to it; the buffer's reference keeps it from being reused, so holding
a frame costs no copy and its pixels never change underneath. The memory
limit bounds what the buffer keeps (the oldest goes first).

TIMES are this PC's time.perf_counter() when Typhon handed the frame to the
gate and when the message's last byte was read: "before" is the frames
handed over up to the message, "after" those handed over after it. The
serial line's own delay (a few ms at 115200 baud) is not taken off.
"""
from __future__ import annotations

import csv
import io
import math
import os
import queue
import struct
import threading
import time
import zlib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple
from collections import deque

# ======================================================================
# Settings
# ======================================================================
#: The baud rates offered; any other whole number can be typed.
BAUD_RATES: Tuple[int, ...] = (1200, 2400, 4800, 9600, 19200, 38400, 57600,
                               115200, 230400, 460800, 921600)
DATA_BITS: Tuple[int, ...] = (8, 7)
PARITIES: Tuple[str, ...] = ("None", "Even", "Odd")
STOP_BITS: Tuple[int, ...] = (1, 2)
#: What ends one message.
ENDINGS: Dict[str, bytes] = {"Newline (\\n)": b"\n",
                             "Carriage return (\\r)": b"\r",
                             "Both (\\r\\n)": b"\r\n"}
ENDING_CUSTOM = "Custom"
MATCH_ANY = "Any message"
MATCH_TEXT = "Message contains"
MATCHES: Tuple[str, ...] = (MATCH_ANY, MATCH_TEXT)
UNIT_FRAMES = "Frames"
UNIT_SECONDS = "Seconds"
UNITS: Tuple[str, ...] = (UNIT_FRAMES, UNIT_SECONDS)
#: The port that is not a port: a pretend device sending a message every
#: few seconds, for trying the plugin with no hardware.
SIMULATED_PORT = "(simulated)"
#: A message longer than this with no ending is cut and used as it is.
MAX_MESSAGE = 4096
#: Sum frames: kept as 32-bit whole numbers while they fit.
UINT32_MAX = 2 ** 32 - 1
#: Times closer than this are the same time (sums of float seconds).
EPS = 1e-9


def parse_baud(value: Any) -> int:
    """A baud rate from the box: a whole number from 50 to 20,000,000,
    else ValueError with what is wrong."""
    text = str(value if value is not None else "").strip().replace(",", "")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(f"the baud rate {value!r} is not a number") \
            from None
    if number != int(number) or not 50 <= number <= 20_000_000:
        raise ValueError(f"the baud rate {value!r} must be a whole number "
                         f"from 50 to 20,000,000")
    return int(number)


def parse_ending(text: Any) -> bytes:
    """A custom ending typed as text: \\n, \\r, \\t, \\xHH and ordinary
    characters (ETX is \\x03). ValueError for nothing."""
    raw = str(text or "")
    out = bytearray()
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt in "nrt\\":
                out += {"n": b"\n", "r": b"\r", "t": b"\t",
                        "\\": b"\\"}[nxt]
                i += 2
                continue
            if nxt == "x" and i + 4 <= len(raw):
                try:
                    out.append(int(raw[i + 2:i + 4], 16))
                    i += 4
                    continue
                except ValueError:
                    pass
        out += ch.encode("utf-8")
        i += 1
    if not out:
        raise ValueError("the custom ending is empty")
    return bytes(out)


@dataclass
class PickSettings:
    """Everything the window sets, kept in the project as plain values.
    `enabled` ("Use in runs") starts off: ticking the plugin in Plugins…
    changes no run until its window is set up and this is ticked."""
    enabled: bool = False
    port: str = ""
    baud: int = 115200
    data_bits: int = 8
    parity: str = "None"
    stop_bits: int = 1
    ending: str = "Newline (\\n)"
    custom_ending: str = "\\x03"
    match: str = MATCH_ANY
    match_text: str = ""
    before: float = 10.0
    after: float = 10.0
    unit: str = UNIT_FRAMES
    save_frames: bool = True
    save_max: bool = True
    save_sum: bool = True
    memory_gb: float = 4.0
    simulated_every_s: float = 3.0
    simulated_text: str = "TRIG"
    #: The cameras buffered, by slot name (cam1, cam2 ...), comma
    #: separated; "" buffers every triggered frame camera (Andy, 30
    #: November 2026: one Basler picked by serial while another takes the
    #: PLC's triggers and an EVK4 records).
    cameras: str = ""

    def chosen(self) -> Tuple[str, ...]:
        """The cameras ticked, or () for every one."""
        return tuple(n.strip() for n in str(self.cameras or "").split(",")
                     if n.strip())

    def buffers(self, camera: str) -> bool:
        """Whether `camera` is buffered."""
        chosen = self.chosen()
        return not chosen or str(camera) in chosen

    @classmethod
    def from_values(cls, values: Mapping[str, Any]) -> "PickSettings":
        made = cls()
        kinds = {f.name: type(getattr(made, f.name)) for f in fields(cls)}
        for name, kind in kinds.items():
            if name not in values or values[name] is None:
                continue
            value = values[name]
            try:
                if kind is bool:
                    value = (value if isinstance(value, bool) else
                             str(value).strip().lower() in
                             ("1", "true", "yes", "on"))
                elif name == "baud":
                    value = parse_baud(value)
                else:
                    value = kind(value)
            except (TypeError, ValueError):
                continue
            setattr(made, name, value)
        if made.data_bits not in DATA_BITS:
            made.data_bits = 8
        if made.parity not in PARITIES:
            made.parity = "None"
        if made.stop_bits not in STOP_BITS:
            made.stop_bits = 1
        if made.ending not in ENDINGS and made.ending != ENDING_CUSTOM:
            made.ending = "Newline (\\n)"
        if made.match not in MATCHES:
            made.match = MATCH_ANY
        if made.unit not in UNITS:
            made.unit = UNIT_FRAMES
        made.before = max(0.0, made.before)
        made.after = max(0.0, made.after)
        made.memory_gb = max(0.05, made.memory_gb)
        made.simulated_every_s = max(0.1, made.simulated_every_s)
        return made

    def values(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def ending_bytes(self) -> bytes:
        if self.ending == ENDING_CUSTOM:
            return parse_ending(self.custom_ending)
        return ENDINGS.get(self.ending, b"\n")

    @property
    def simulated(self) -> bool:
        return self.port == SIMULATED_PORT

    def problem(self) -> str:
        """Why runs cannot use these settings, or ""."""
        if not str(self.port).strip():
            return "no serial port chosen (pick one, or (simulated))"
        if self.ending == ENDING_CUSTOM:
            try:
                parse_ending(self.custom_ending)
            except ValueError as exc:
                return str(exc)
        if self.match == MATCH_TEXT and not self.match_text.strip():
            return "\"Message contains\" needs the text to look for"
        if not (self.save_frames or self.save_max or self.save_sum):
            return "nothing to save: tick frames, max or sum"
        if self.before <= 0 and self.after <= 0:
            return "before and after are both 0: a pick would hold no frame"
        return ""

    def whole_frames(self) -> Tuple[int, int]:
        """(before, after) in frames, for the Frames unit."""
        return int(math.ceil(self.before)), int(math.ceil(self.after))

    def words(self) -> str:
        unit = "frames" if self.unit == UNIT_FRAMES else "s"
        saves = [w for on, w in ((self.save_frames, "frames"),
                                 (self.save_max, "max"),
                                 (self.save_sum, "sum")) if on]
        rule = ("any message" if self.match == MATCH_ANY
                else f"messages containing {self.match_text!r}")
        return (f"{_num(self.before)} {unit} before, {_num(self.after)} "
                f"{unit} after {rule}; saves {', '.join(saves)}")


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def matches(settings: PickSettings, message: str) -> bool:
    """Whether `message` picks frames (case is ignored)."""
    if settings.match == MATCH_ANY:
        return bool(message.strip())
    want = settings.match_text.strip().lower()
    return bool(want) and want in message.lower()


class Splitter:
    """Bytes from the port into messages, each ended by `ending` (not part
    of the message). Text is UTF-8 with anything else shown as \\xHH."""

    def __init__(self, ending: bytes) -> None:
        self.ending = bytes(ending) or b"\n"
        self._held = bytearray()

    def feed(self, data: bytes) -> List[str]:
        self._held += data
        out = []
        while True:
            at = self._held.find(self.ending)
            if at < 0:
                break
            out.append(_text(bytes(self._held[:at])))
            del self._held[:at + len(self.ending)]
        if len(self._held) > MAX_MESSAGE:
            out.append(_text(bytes(self._held)))
            self._held.clear()
        return out


def _text(data: bytes) -> str:
    text = data.decode("utf-8", errors="backslashreplace")
    return text.strip("\r\n\0")


# ======================================================================
# Pretend serial port
# ======================================================================
class SimulatedPort:
    """What `(simulated)` opens: pyserial's read(n) and close(), sending
    `text` and the ending every `every_s` seconds; `send(text)` sends one
    at once (the tests, and "Send a test message")."""

    def __init__(self, every_s: float, text: str, ending: bytes,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.every_s = max(0.05, float(every_s))
        self.text = str(text or "TRIG")
        self.ending = ending
        self._clock = clock
        self._next = clock() + self.every_s
        self._extra: Deque[bytes] = deque()
        self._lock = threading.Lock()
        self.closed = False
        self.timeout = 0.1

    def send(self, text: str) -> None:
        with self._lock:
            self._extra.append(str(text).encode("utf-8") + self.ending)

    def read(self, size: int = 1) -> bytes:
        end = self._clock() + self.timeout
        while not self.closed:
            with self._lock:
                if self._extra:
                    return self._extra.popleft()
            now = self._clock()
            if now >= self._next:
                self._next = now + self.every_s
                return self.text.encode("utf-8") + self.ending
            if now >= end:
                return b""
            time.sleep(min(0.01, max(0.0, end - now)))
        return b""

    def close(self) -> None:
        self.closed = True


# ======================================================================
# One pick
# ======================================================================
@dataclass
class Held:
    """One frame in the buffer: the frame, when it was handed over, and the
    bytes its picture holds."""
    frame: Any
    t: float
    nbytes: int


@dataclass
class Pick:
    """One message's frames on one camera."""
    number: int
    camera: str
    message: str
    t: float
    wall: float
    unit: str
    want_before: float
    want_after: float
    before: List[Held] = field(default_factory=list)
    after: List[Held] = field(default_factory=list)
    #: the "before" frames the buffer no longer had (memory limit, or the
    #: run had only just started)
    short_before: int = 0
    done: bool = False
    status: str = ""

    def take(self, held: Held) -> bool:
        """`held` is offered as an "after" frame; True once complete (the
        frame that completes a Seconds pick by coming too late is not
        kept)."""
        if self.unit == UNIT_SECONDS:
            if held.t - self.t > self.want_after + EPS:
                return True
            self.after.append(held)
            return False
        self.after.append(held)
        return len(self.after) >= int(math.ceil(self.want_after))

    def complete_now(self, now: float) -> bool:
        """A Seconds pick whose time is over, though no later frame came."""
        if self.unit == UNIT_SECONDS:
            return now - self.t > self.want_after + EPS
        return int(math.ceil(self.want_after)) <= len(self.after)

    @property
    def frames(self) -> List[Held]:
        return self.before + self.after


# ======================================================================
# The buffer: a triggered run's gate, wrapped
# ======================================================================
class BufferGate:
    """One camera's buffer for one run: the run's gate as Triggering makes
    it (gate_wraps), with every frame kept a while.

    `tag(frame)` (the grab thread, every frame): the frame goes into the
    buffer and into every pick still waiting for its "after" frames; then
    the books' own tag answers, so the run saves exactly what it would
    have. Every other call reaches the books unchanged."""

    def __init__(self, camera: str, books: Any, run: str, folder: Any,
                 settings: PickSettings, saver: "Saver",
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.camera = str(camera)
        self.books = books
        self.run = str(run)
        self.folder = Path(str(folder)) if folder is not None else None
        self.settings = settings
        self.saver = saver
        self._clock = clock
        self._lock = threading.Lock()
        self._ring: Deque[Held] = deque()
        self._bytes = 0
        self._limit = int(settings.memory_gb * (1 << 30))
        self._waiting: List[Pick] = []
        self.frames_seen = 0
        #: frames let go early because of the memory limit
        self.trimmed = 0
        self.picks = 0
        self.closed = False
        self.started = clock()

    # -- the gate ----------------------------------------------------------
    def tag(self, frame: Any) -> Any:
        if not self.closed:
            try:
                self._keep(frame)
            except Exception:                             # noqa: BLE001
                pass            # never in the way of the run's own saving
        books = self.books
        return books.tag(frame) if books is not None else None

    def __getattr__(self, name: str) -> Any:
        books = self.__dict__.get("books")
        if books is None:
            raise AttributeError(name)
        return getattr(books, name)

    def _keep(self, frame: Any) -> None:
        image = getattr(frame, "image", None)
        if image is None:
            return
        held = Held(frame, self._clock(), int(getattr(image, "nbytes", 0)))
        done: List[Pick] = []
        with self._lock:
            self.frames_seen += 1
            for pick in list(self._waiting):
                if pick.take(held):
                    self._waiting.remove(pick)
                    done.append(pick)
            self._ring.append(held)
            self._bytes += held.nbytes
            self._trim(held.t)
        for pick in done:
            self._finish(pick, "ok")

    def _trim(self, now: float) -> None:
        s = self.settings
        if s.unit == UNIT_FRAMES:
            keep = max(0, s.whole_frames()[0])
            while len(self._ring) > keep:
                self._drop()
        else:
            while self._ring and now - self._ring[0].t > s.before + 0.05:
                self._drop()
        while self._ring and self._bytes > self._limit:
            self._drop()
            self.trimmed += 1

    def _drop(self) -> None:
        old = self._ring.popleft()
        self._bytes -= old.nbytes

    # -- picks ---------------------------------------------------------------
    def pick(self, number: int, message: str,
             t: Optional[float] = None) -> Pick:
        """A pick of the frames around `t` (now). Its "before" frames are
        taken at once; it completes as its "after" frames arrive."""
        s = self.settings
        t = self._clock() if t is None else float(t)
        made = Pick(number=int(number), camera=self.camera,
                    message=str(message), t=t, wall=time.time(),
                    unit=s.unit, want_before=s.before, want_after=s.after)
        with self._lock:
            ring = [h for h in self._ring if h.t <= t]
            if s.unit == UNIT_FRAMES:
                want = s.whole_frames()[0]
                made.before = ring[-want:] if want > 0 else []
                made.short_before = max(0, want - len(made.before))
            else:
                made.before = [h for h in ring if t - h.t <= s.before + EPS]
                if self.trimmed and t - self.started > s.before and (
                        not ring or ring[0].t > t - s.before + 0.001):
                    made.short_before = 1     # the memory limit let go
            self.picks += 1
            finished = made.complete_now(t) and s.unit == UNIT_FRAMES
            if not finished:
                self._waiting.append(made)
        if finished:
            self._finish(made, "ok")
        return made

    def expire(self) -> int:
        """Seconds picks whose time is over though no frame came after it
        (the camera stopped sending): finished now. How many."""
        now = self._clock()
        with self._lock:
            over = [p for p in self._waiting if p.unit == UNIT_SECONDS
                    and p.complete_now(now)]
            for p in over:
                self._waiting.remove(p)
        for p in over:
            self._finish(p, "ok")
        return len(over)

    def close(self, why: str = "the run ended") -> int:
        """No more frames: picks still waiting are saved with what they
        have, marked cut short; the buffer lets go. How many were cut."""
        with self._lock:
            self.closed = True
            waiting, self._waiting = self._waiting, []
            self._ring.clear()
            self._bytes = 0
        now = self._clock()
        cut = 0
        for p in waiting:
            if p.complete_now(now):
                self._finish(p, "ok")
            else:
                cut += 1
                self._finish(p, f"cut short: {why}")
        return cut

    def _finish(self, pick: Pick, status: str) -> None:
        pick.done = True
        if pick.short_before and status == "ok":
            status = "ok, fewer before than asked"
        pick.status = status
        self.saver.put(self, pick)

    @property
    def waiting(self) -> int:
        with self._lock:
            return len(self._waiting)

    def held(self) -> Tuple[int, int]:
        """(frames, bytes) in the buffer now."""
        with self._lock:
            return len(self._ring), self._bytes

    def picked_folder(self) -> Optional[Path]:
        if self.folder is None:
            return None
        return self.folder / f"{self.run}_picked"


# ======================================================================
# Max and sum
# ======================================================================
def stack(images: List[Any], want_max: bool, want_sum: bool
          ) -> Tuple[Any, Any, int, int]:
    """(max picture, sum picture, frames used, frames skipped): pixel by
    pixel over `images`, which must share the first one's size and type
    (others are skipped and counted). The max keeps the frames' type; the
    sum is added up in 64 bits and given back as unsigned 32-bit while it
    fits, else 64-bit float."""
    first = None
    top = total = None
    used = skipped = 0
    for image in images:
        if image is None:
            continue
        if first is None:
            first = image
            if want_max:
                top = image.copy()
            if want_sum:
                total = image.astype("uint64")
            used = 1
            continue
        if image.shape != first.shape or image.dtype != first.dtype:
            skipped += 1
            continue
        used += 1
        if want_max:
            higher = image > top
            top[higher] = image[higher]
        if want_sum:
            total += image
    if total is not None:
        biggest = int(total.max()) if total.size else 0
        total = (total.astype("uint32") if biggest <= UINT32_MAX
                 else total.astype("float64"))
    return top, total, used, skipped


def scaled_16(image: Any) -> Any:
    """`image` stretched so its largest value is 65535 (a picture of a sum
    any viewer opens; the TIFF beside it has the real numbers)."""
    biggest = float(image.max()) if image.size else 0.0
    if biggest <= 0:
        return image.astype("uint16")
    return (image.astype("float64") * (65535.0 / biggest)).round(
        ).astype("uint16")


# ======================================================================
# Files (exclusive: never over anything)
# ======================================================================
def _layout(image: Any) -> Tuple[int, int, int]:
    """(height, width, channels) for a 2-D grey or H x W x 3 picture."""
    shape = tuple(image.shape)
    if len(shape) == 2:
        return shape[0], shape[1], 1
    if len(shape) == 3 and shape[2] in (1, 3, 4):
        return shape[0], shape[1], shape[2]
    raise ValueError(f"a picture of shape {shape} cannot be saved")


def png_bytes(image: Any, level: int = 1) -> bytes:
    """A standard PNG of an 8- or 16-bit grey, RGB or RGBA picture."""
    height, width, channels = _layout(image)
    kind = image.dtype.kind
    size = image.dtype.itemsize
    if kind not in "ub" or size not in (1, 2):
        if kind in "ui" and size > 2:
            raise ValueError("a PNG holds 8 or 16 bits; use the TIFF")
        image = image.astype("uint8")
        size = 1
    depth = 8 * size
    colour = {1: 0, 3: 2, 4: 6}[channels]
    big = image.astype(">u2") if size == 2 else image.astype("uint8")
    rows = big.reshape(height, width * channels)
    body = b"".join(b"\x00" + rows[r].tobytes() for r in range(height))

    def chunk(kind_: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind_ + data
                + struct.pack(">I", zlib.crc32(kind_ + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(body, level))
            + chunk(b"IEND", b""))


def tiff_bytes(image: Any) -> bytes:
    """An uncompressed little-endian TIFF of a grey or RGB picture of
    unsigned whole numbers (8, 16, 32 bits) or floats (32, 64 bits), one
    strip — what ImageJ / Fiji, Python's tifffile and most viewers read."""
    height, width, channels = _layout(image)
    if channels == 4:
        raise ValueError("an RGBA sum is not saved")
    kind, size = image.dtype.kind, image.dtype.itemsize
    if kind == "u" and size in (1, 2, 4):
        fmt = 1
    elif kind == "f" and size in (4, 8):
        fmt = 3
    else:
        raise ValueError(f"a TIFF of {image.dtype} is not written here")
    data = image.astype(f"<{kind}{size}").tobytes()
    bits = 8 * size
    entries = []
    extra = bytearray()
    base = 8 + len(data)
    base += base % 2
    count = 12
    ifd_size = 2 + count * 12 + 4
    extra_at = base + ifd_size

    def shorts(values: List[int]) -> Tuple[int, int, int]:
        """(type, count, value or offset) for SHORT values."""
        if len(values) <= 2:
            packed = struct.pack("<" + "H" * len(values), *values)
            return 3, len(values), struct.unpack(
                "<I", packed.ljust(4, b"\0"))[0]
        offset = extra_at + len(extra)
        extra.extend(struct.pack("<" + "H" * len(values), *values))
        return 3, len(values), offset

    per = [bits] * channels
    entries.append((256, 4, 1, width))
    entries.append((257, 4, 1, height))
    entries.append((258, *shorts(per)))
    entries.append((259, 3, 1, 1))
    entries.append((262, 3, 1, 2 if channels == 3 else 1))
    entries.append((273, 4, 1, 8))
    entries.append((277, 3, 1, channels))
    entries.append((278, 4, 1, height))
    entries.append((279, 4, 1, len(data)))
    entries.append((284, 3, 1, 1))
    entries.append((339, *shorts([fmt] * channels)))
    software = b"Typhon Buffer and pick\0"
    entries.append((305, 2, len(software), extra_at + len(extra)))
    extra.extend(software)
    assert len(entries) == count
    out = bytearray(b"II*\x00" + struct.pack("<I", base))
    out += data
    if len(out) % 2:
        out += b"\0"
    out += struct.pack("<H", count)
    for tag, typ, n, value in sorted(entries):
        if typ == 3 and n == 1:
            out += struct.pack("<HHIHH", tag, typ, n, value, 0)
        else:
            out += struct.pack("<HHII", tag, typ, n, value)
    out += struct.pack("<I", 0)
    out += extra
    return bytes(out)


def read_tiff(data: bytes) -> Tuple[Tuple[int, int, int], int, int, bytes]:
    """((height, width, channels), bits per sample, sample format, pixel
    bytes) of a TIFF tiff_bytes wrote: for the tests and a quick check."""
    if data[:4] != b"II*\x00":
        raise ValueError("not a little-endian TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    count = struct.unpack_from("<H", data, ifd)[0]
    tags: Dict[int, Tuple[int, int, int]] = {}
    for i in range(count):
        tag, typ, n, value = struct.unpack_from("<HHII", data,
                                                ifd + 2 + 12 * i)
        if typ == 3 and n == 1:
            value &= 0xFFFF
        tags[tag] = (typ, n, value)

    def first_short(tag: int) -> int:
        typ, n, value = tags[tag]
        if n <= 2:
            return value & 0xFFFF
        return struct.unpack_from("<H", data, value)[0]

    width, height = tags[256][2], tags[257][2]
    channels = tags[277][2]
    start, length = tags[273][2], tags[279][2]
    return ((height, width, channels), first_short(258), first_short(339),
            data[start:start + length])


def write_new(path: Path, data: bytes) -> Path:
    """`data` into a NEW file at `path` (made exclusively; a file already
    there is never touched: FileExistsError). A write that fails part-way
    removes the file it made."""
    handle = open(path, "xb")
    try:
        with handle:
            handle.write(data)
    except BaseException:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    return path


def free_folder(parent: Path, name: str) -> Path:
    """`parent/name`, made new — "name_2", "_3" ... when it is there."""
    parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        candidate = parent / (name if n == 1 else f"{name}_{n}")
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            n += 1


PICKS_CSV = "picks.csv"
PICKS_COLUMNS = ("pick", "camera", "received", "message", "unit",
                 "before_asked", "before_got", "after_asked", "after_got",
                 "first_frame", "last_frame", "frames_saved", "max_file",
                 "sum_file", "sum_type", "folder", "status", "note")


def _stamp(wall: float) -> str:
    whole = time.localtime(wall)
    return time.strftime("%Y-%m-%d %H:%M:%S", whole) + \
        f".{int((wall % 1) * 1000):03d}"


def save_pick(gate: BufferGate, pick: Pick) -> Dict[str, Any]:
    """The pick's files under `<camera folder>/<run>_picked/pick_NNNN/`:
    its frames (frame_<camera's frame number>.png, as captured, the
    camera's own bit depth), max.png, sum.tif (the real sums) and
    sum_preview.png (stretched to 16 bits); and its row of picks.csv beside
    them. The row (a dict of PICKS_COLUMNS)."""
    s = gate.settings
    frames = pick.frames
    row: Dict[str, Any] = {
        "pick": pick.number, "camera": pick.camera,
        "received": _stamp(pick.wall), "message": pick.message,
        "unit": pick.unit, "before_asked": _num(pick.want_before),
        "before_got": len(pick.before), "after_asked": _num(pick.want_after),
        "after_got": len(pick.after),
        "first_frame": _index(frames[0].frame) if frames else "",
        "last_frame": _index(frames[-1].frame) if frames else "",
        "frames_saved": 0, "max_file": "", "sum_file": "", "sum_type": "",
        "folder": "", "status": pick.status, "note": ""}
    notes = []
    top_folder = gate.picked_folder()
    if top_folder is None:
        row["status"] = "not saved: the run has no folder"
        return row
    if not frames:
        row["status"] = "nothing to save: no frames in the buffer"
        return row
    folder = free_folder(top_folder, f"pick_{pick.number:04d}")
    row["folder"] = folder.name
    images = [h.frame.image for h in frames]
    if s.save_frames:
        for n, held in enumerate(frames, 1):
            index = _index(held.frame)
            name = (f"frame_{index}.png" if index != "" else
                    f"frame_n{n:05d}.png")
            try:
                write_new(folder / name, png_bytes(held.frame.image))
                row["frames_saved"] += 1
            except FileExistsError:
                write_new(folder / f"frame_n{n:05d}.png",
                          png_bytes(held.frame.image))
                row["frames_saved"] += 1
            except (ValueError, OSError) as exc:
                notes.append(f"frame {index}: {exc}")
    if s.save_max or s.save_sum:
        top, total, used, skipped = stack(images, s.save_max, s.save_sum)
        if skipped:
            notes.append(f"{skipped} frames of another size or type were "
                         f"left out of max and sum")
        if top is not None:
            try:
                write_new(folder / "max.png", png_bytes(top))
                row["max_file"] = "max.png"
            except ValueError:
                write_new(folder / "max.tif", tiff_bytes(top))
                row["max_file"] = "max.tif"
            except OSError as exc:
                notes.append(f"max: {exc}")
        if total is not None:
            try:
                write_new(folder / "sum.tif", tiff_bytes(total))
                row["sum_file"] = "sum.tif"
                row["sum_type"] = str(total.dtype)
                if str(total.dtype) != "uint32":
                    notes.append("the sum passed 32 bits: saved as 64-bit "
                                 "float")
                write_new(folder / "sum_preview.png",
                          png_bytes(scaled_16(total)))
            except (ValueError, OSError) as exc:
                notes.append(f"sum: {exc}")
    row["note"] = "; ".join(notes)
    _append_row(top_folder / PICKS_CSV, row)
    return row


def _index(frame: Any) -> Any:
    index = getattr(frame, "index", None)
    return int(index) if isinstance(index, int) else ""


_CSV_LOCK = threading.Lock()


def _append_row(path: Path, row: Mapping[str, Any]) -> None:
    with _CSV_LOCK:
        new = not path.exists()
        with open(path, "a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=PICKS_COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in PICKS_COLUMNS})


# ======================================================================
# The saver: one thread, so picks never slow the camera
# ======================================================================
class Saver:
    """Saves finished picks, one after another, on a thread of its own."""

    def __init__(self, save: Callable[[BufferGate, Pick], Dict[str, Any]]
                 = save_pick) -> None:
        self._save = save
        self._queue: "queue.Queue[Optional[Tuple[BufferGate, Pick]]]" = \
            queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.rows: Deque[Dict[str, Any]] = deque(maxlen=500)
        self.saved = 0
        self.failed = 0
        self.busy = False
        self.last_error = ""

    def put(self, gate: BufferGate, pick: Pick) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, daemon=True, name="buffer-pick-saver")
                self._thread.start()
        self._queue.put((gate, pick))

    @property
    def pending(self) -> int:
        return self._queue.qsize() + (1 if self.busy else 0)

    def wait(self, timeout: float) -> bool:
        """True once everything queued is saved (or `timeout` passed)."""
        end = time.monotonic() + timeout
        while self.pending and time.monotonic() < end:
            time.sleep(0.01)
        return not self.pending

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=5.0)
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        self._thread = None
                        return
                continue
            if item is None:
                return
            gate, pick = item
            self.busy = True
            try:
                row = self._save(gate, pick)
                self.rows.append(row)
                self.saved += 1
            except Exception as exc:                      # noqa: BLE001
                self.failed += 1
                self.last_error = f"pick {pick.number}: {exc}"
                self.rows.append({"pick": pick.number, "camera": pick.camera,
                                  "status": f"not saved: {exc}"})
            finally:
                # The pictures are let go once saved: the pool may reuse
                # their arrays.
                pick.before = []
                pick.after = []
                self.busy = False


def rows_text(rows: List[Mapping[str, Any]]) -> str:
    """A few rows of picks as the window's lines."""
    out = io.StringIO()
    for row in rows:
        got = f"{row.get('before_got', '?')}+{row.get('after_got', '?')}"
        out.write(f"pick {row.get('pick')} ({row.get('camera')}): {got} "
                  f"frames, {row.get('status', '')}"
                  f"{' - ' + row['note'] if row.get('note') else ''}\n")
    return out.getvalue()
