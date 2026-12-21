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
#: What a pick is (Andy, 15 December 2026): the frames around one message
#: (before and after it), or every frame from a start to a stop.
MODE_AROUND = "Frames around one message"
MODE_WINDOW = "Everything from a start to a stop"
#: Pulse codes on one wire (Andy, 21 December 2026): an RTC card's layer
#: signals into a camera's input line, told apart by how long each pulse
#: is: "capture now" (a pick of the frames at the pulse), "start
#: acquisition" (a window opens) and "end acquisition" (it closes).
MODE_PULSES = "Pulse codes from a line (capture / start / end)"
MODES: Tuple[str, ...] = (MODE_AROUND, MODE_WINDOW, MODE_PULSES)
#: What a pulse code does.
CODE_CAPTURE = "capture"
CODE_START = "start"
CODE_END = "end"
CODES: Tuple[str, ...] = (CODE_CAPTURE, CODE_START, CODE_END)
CODE_WORDS: Dict[str, str] = {CODE_CAPTURE: "Capture now",
                              CODE_START: "Start acquisition",
                              CODE_END: "End acquisition"}
#: The shortest pulse length (ms) a code may have, and the shortest a
#: code's range may reach down to: the line is read every millisecond or
#: two over the camera's cable, so shorter pulses cannot be timed.
MIN_CODE_MS = 5.0
MIN_RANGE_MS = 2.0
#: Codes' lengths must be at least this far apart (ms).
MIN_CODE_APART_MS = 3.0
#: Added to the longest code's longest length to get how long a frame
#: waits before it is offered to picks and windows (pulse mode): time for
#: the pulse to end and be read.
DECIDE_MARGIN_S = 0.05
#: Where a window's start and stop come from: two serial messages, or one
#: of a camera's input lines going on and then off.
FROM_SERIAL = "Serial: a start message, then a stop message"
FROM_LINE = "Camera input line: on, then off"
WINDOW_SOURCES: Tuple[str, ...] = (FROM_SERIAL, FROM_LINE)
#: Which level of the line is "on" (opens the window).
LINE_HIGH = "High"
LINE_LOW = "Low"
LINE_ACTIVE: Tuple[str, ...] = (LINE_HIGH, LINE_LOW)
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
    #: Start to stop (15 December 2026): MODE_WINDOW saves every frame
    #: from the start to the stop, streamed to disk as they come.
    mode: str = MODE_AROUND
    window_from: str = FROM_SERIAL
    #: Serial: a message containing start_text opens the window, one
    #: containing stop_text closes it (case ignored; the same text for both
    #: makes each message toggle).
    start_text: str = "START"
    stop_text: str = "STOP"
    #: Line: the camera slot whose input line is watched ("" = the first
    #: buffered camera of the run), the line, and which level is "on".
    line_camera: str = ""
    line: str = "Line1"
    line_active: str = LINE_HIGH
    #: Also kept around a window: frames before its start (from the
    #: buffer) and after its stop, in `unit`.
    pad_before: float = 0.0
    pad_after: float = 0.0
    #: Pulse codes (MODE_PULSES): each code's length in ms and how far a
    #: pulse may be from it in per cent; the least time between one pulse
    #: ending and the next starting (closer pulses are ignored, 0: no
    #: limit); and what "capture now" saves, in `unit` (before: frames
    #: handed over up to the pulse's start; after: from it on).
    capture_ms: float = 5.0
    capture_tol: float = 40.0
    start_ms: float = 20.0
    start_tol: float = 25.0
    end_ms: float = 50.0
    end_tol: float = 20.0
    min_gap_ms: float = 10.0
    capture_before: float = 0.0
    capture_after: float = 1.0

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
        if made.mode not in MODES:
            made.mode = MODE_AROUND
        if made.window_from not in WINDOW_SOURCES:
            made.window_from = FROM_SERIAL
        if made.line_active not in LINE_ACTIVE:
            made.line_active = LINE_HIGH
        for name in ("capture_ms", "start_ms", "end_ms", "min_gap_ms",
                     "capture_before", "capture_after"):
            setattr(made, name, max(0.0, getattr(made, name)))
        for name in ("capture_tol", "start_tol", "end_tol"):
            setattr(made, name, min(95.0, max(0.0, getattr(made, name))))
        made.pad_before = max(0.0, made.pad_before)
        made.pad_after = max(0.0, made.pad_after)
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

    @property
    def window(self) -> bool:
        """Start to stop, rather than around one message."""
        return self.mode == MODE_WINDOW

    @property
    def pulses(self) -> bool:
        """Pulse codes on a camera's input line."""
        return self.mode == MODE_PULSES

    @property
    def from_line(self) -> bool:
        """A camera's input line drives the run (a window opened and
        closed by it, or pulse codes)."""
        return self.pulses or (self.window and self.window_from == FROM_LINE)

    def code_ranges(self) -> List[Tuple[str, float, float]]:
        """(code, shortest, longest) in seconds, shortest code first."""
        out = []
        for code in CODES:
            ms = float(getattr(self, f"{code}_ms"))
            tol = float(getattr(self, f"{code}_tol")) / 100.0
            out.append((code, ms * (1 - tol) / 1000.0,
                        ms * (1 + tol) / 1000.0))
        return sorted(out, key=lambda r: r[1])

    def classify(self, width_s: float) -> str:
        """The code whose range holds a pulse `width_s` long, or ""."""
        for code, lo, hi in self.code_ranges():
            if lo - EPS <= width_s <= hi + EPS:
                return code
        return ""

    def decision_lag(self) -> float:
        """Pulse mode: how long (s) a frame waits before picks and windows
        see it — the longest code's longest length plus a margin, so a
        pulse is known before the frames after its start are handed on.
        0 in the other modes."""
        if not self.pulses:
            return 0.0
        return max(hi for _, _, hi in self.code_ranges()) + DECIDE_MARGIN_S

    def codes_problem(self) -> str:
        """Why the pulse codes cannot be told apart, or ""."""
        named = {c: CODE_WORDS[c] for c in CODES}
        for code in CODES:
            ms = float(getattr(self, f"{code}_ms"))
            if ms < MIN_CODE_MS:
                return (f"{named[code]} is {_num(ms)} ms: a code must be at "
                        f"least {_num(MIN_CODE_MS)} ms long")
        ranges = self.code_ranges()
        for code, lo, _ in ranges:
            if lo * 1000.0 < MIN_RANGE_MS - EPS:
                return (f"{named[code]}'s tolerance reaches down to "
                        f"{lo * 1000:.1f} ms: keep it above "
                        f"{_num(MIN_RANGE_MS)} ms (a smaller tolerance)")
        for (a, alo, ahi), (b, blo, bhi) in zip(ranges, ranges[1:]):
            a_ms = float(getattr(self, f"{a}_ms"))
            b_ms = float(getattr(self, f"{b}_ms"))
            if abs(b_ms - a_ms) < MIN_CODE_APART_MS - EPS:
                return (f"{named[a]} and {named[b]} are less than "
                        f"{_num(MIN_CODE_APART_MS)} ms apart")
            if blo <= ahi + EPS:
                return (f"{named[a]} ({alo * 1000:.1f}-{ahi * 1000:.1f} ms) "
                        f"and {named[b]} ({blo * 1000:.1f}-"
                        f"{bhi * 1000:.1f} ms) overlap: make the lengths "
                        f"further apart or the tolerances smaller")
        return ""

    @property
    def uses_serial(self) -> bool:
        """Whether runs open the serial port."""
        return not self.from_line

    def problem(self) -> str:
        """Why runs cannot use these settings, or ""."""
        if self.uses_serial:
            if not str(self.port).strip():
                return "no serial port chosen (pick one, or (simulated))"
            if self.ending == ENDING_CUSTOM:
                try:
                    parse_ending(self.custom_ending)
                except ValueError as exc:
                    return str(exc)
        if not (self.save_frames or self.save_max or self.save_sum):
            return "nothing to save: tick frames, max or sum"
        if self.pulses:
            if not str(self.line).strip():
                return "no input line chosen (Line1, Line2 ...)"
            why = self.codes_problem()
            if why:
                return why
            if self.capture_before <= 0 and self.capture_after <= 0:
                return ("capture now keeps 0 frames before and 0 after: "
                        "it would save nothing")
            return ""
        if self.window:
            if self.from_line:
                if not str(self.line).strip():
                    return "no input line chosen (Line1, Line2 ...)"
            elif not (self.start_text.strip() and self.stop_text.strip()):
                return "a window needs both a start text and a stop text"
            return ""
        if self.match == MATCH_TEXT and not self.match_text.strip():
            return "\"Message contains\" needs the text to look for"
        if self.before <= 0 and self.after <= 0:
            return "before and after are both 0: a pick would hold no frame"
        return ""

    def whole_frames(self) -> Tuple[int, int]:
        """(before, after) in frames, for the Frames unit."""
        return int(math.ceil(self.before)), int(math.ceil(self.after))

    def keep_before(self) -> float:
        """How much the buffer holds back: a pick's "before", or a
        window's frames before its start."""
        if self.pulses:
            return max(self.pad_before, self.capture_before)
        return self.pad_before if self.window else self.before

    def simulated_texts(self) -> Tuple[str, ...]:
        """What (simulated) sends, in turn: the start and stop texts in a
        serial window, else the simulated message."""
        if self.window and not self.from_line:
            return (self.start_text, self.stop_text)
        return (self.simulated_text,)

    def words(self) -> str:
        unit = "frames" if self.unit == UNIT_FRAMES else "s"
        saves = [w for on, w in ((self.save_frames, "frames"),
                                 (self.save_max, "max"),
                                 (self.save_sum, "sum")) if on]
        if self.pulses:
            cam = self.line_camera or "the first buffered camera"
            codes = ", ".join(
                f"{CODE_WORDS[c].lower()} {_num(getattr(self, c + '_ms'))} "
                f"ms ±{_num(getattr(self, c + '_tol'))}%" for c in CODES)
            return (f"pulses on {cam}'s {self.line} ({codes}); capture "
                    f"keeps {_num(self.capture_before)} {unit} before, "
                    f"{_num(self.capture_after)} {unit} after; saves "
                    f"{', '.join(saves)}")
        if self.window:
            if self.from_line:
                cam = self.line_camera or "the first buffered camera"
                rule = (f"{cam}'s {self.line} {self.line_active.lower()} "
                        f"to {('low' if self.line_active == LINE_HIGH else 'high')}")
            else:
                rule = (f"a message containing {self.start_text!r} to one "
                        f"containing {self.stop_text!r}")
            pads = ""
            if self.pad_before > 0 or self.pad_after > 0:
                pads = (f" (and {_num(self.pad_before)} {unit} before, "
                        f"{_num(self.pad_after)} {unit} after)")
            return (f"every frame from {rule}{pads}; saves "
                    f"{', '.join(saves)}")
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


#: What a message does to a window.
OPEN = "start"
CLOSE = "stop"


def window_action(settings: PickSettings, message: str, is_open: bool
                  ) -> str:
    """OPEN, CLOSE or "" for `message` in a serial window, given whether a
    window is open now (case ignored). A stop with no window open, or a
    start while one is, does nothing — so the same text for both toggles."""
    text = message.lower()
    start = settings.start_text.strip().lower()
    stop = settings.stop_text.strip().lower()
    if is_open and stop and stop in text:
        return CLOSE
    if not is_open and start and start in text:
        return OPEN
    return ""


@dataclass
class Pulse:
    """One pulse on the line: when it started and ended (this PC's
    perf_counter, as the frames' times), its length, the code it was
    taken as ("" for none) and why it was ignored, if it was."""
    t_start: float
    t_end: float
    code: str = ""
    ignored: str = ""

    @property
    def width_s(self) -> float:
        return self.t_end - self.t_start

    def words(self) -> str:
        ms = f"{self.width_s * 1000:.1f} ms pulse"
        if self.ignored:
            return f"{ms}: ignored ({self.ignored})"
        return f"{ms}: {CODE_WORDS.get(self.code, self.code)}"


class PulseDecoder:
    """A line's levels into pulses. `feed(t, on)` with each level read (or
    each edge) and its time; a pulse is given back when it ends, with its
    code. A pulse that was already on when watching began is ignored, as
    is one that starts sooner than `min_gap_ms` after the last one ended
    (counted from the last pulse that ended, kept or not)."""

    def __init__(self, settings: PickSettings, on_at_start: bool = False,
                 t0: float = 0.0) -> None:
        self.settings = settings
        self.on = bool(on_at_start)
        self._rise: Optional[float] = None
        self._was_on_at_start = bool(on_at_start)
        self._last_fall: Optional[float] = None
        self.started = t0
        self.counts: Dict[str, int] = {c: 0 for c in CODES}
        self.ignored = 0

    def feed(self, t: float, on: bool) -> Optional[Pulse]:
        on = bool(on)
        if on == self.on:
            return None
        self.on = on
        if on:
            self._rise = float(t)
            self._was_on_at_start = False
            return None
        rise, self._rise = self._rise, None
        fall_before, self._last_fall = self._last_fall, float(t)
        if rise is None:
            if self._was_on_at_start:
                self._was_on_at_start = False
                pulse = Pulse(self.started, float(t), "",
                              "the line was already on when watching began")
                self.ignored += 1
                return pulse
            return None
        pulse = Pulse(rise, float(t))
        gap = self.settings.min_gap_ms / 1000.0
        if fall_before is not None and gap > 0 and \
                rise - fall_before < gap - EPS:
            pulse.ignored = (f"{(rise - fall_before) * 1000:.1f} ms after "
                             f"the last pulse, under the "
                             f"{_num(self.settings.min_gap_ms)} ms gap")
            self.ignored += 1
            return pulse
        pulse.code = self.settings.classify(pulse.width_s)
        if not pulse.code:
            pulse.ignored = "matches no code"
            self.ignored += 1
        else:
            self.counts[pulse.code] += 1
        return pulse

    @property
    def rising_at(self) -> Optional[float]:
        """When the pulse now on started (None: the line is off)."""
        return self._rise


#: Pulses within this share of each other's length are one group when
#: lengths are learned.
LEARN_SPLIT = 0.2


def learn_groups(widths_s: List[float]) -> List[Dict[str, float]]:
    """Pulse lengths (s) seen on the line, grouped: each group's middle
    length, shortest, longest (ms) and how many, shortest group first. A
    new group starts where the next length is more than LEARN_SPLIT (and
    more than 1.5 ms) longer than the one before."""
    ms = sorted(w * 1000.0 for w in widths_s if w > 0)
    groups: List[List[float]] = []
    for value in ms:
        if groups and value - groups[-1][-1] <= max(
                1.5, groups[-1][-1] * LEARN_SPLIT):
            groups[-1].append(value)
        else:
            groups.append([value])
    out = []
    for g in groups:
        out.append({"ms": round(g[len(g) // 2], 1), "shortest": round(g[0], 1),
                    "longest": round(g[-1], 1), "count": len(g)})
    return out


def learned_settings(groups: List[Dict[str, float]]) -> Dict[str, float]:
    """Settings from three learned groups (shortest is capture, then
    start, then end): each length the group's middle, each tolerance
    wide enough for what was seen plus half again (at least 10%), cut back
    so neighbours do not overlap. {} unless exactly three groups."""
    if len(groups) != 3:
        return {}
    out: Dict[str, float] = {}
    tols = []
    for g in groups:
        spread = max(g["ms"] - g["shortest"], g["longest"] - g["ms"])
        tols.append(max(10.0, 150.0 * spread / g["ms"]))
    # Neighbours: each range may reach at most 45% of the way to the next.
    for i in range(3):
        ms = groups[i]["ms"]
        room = []
        if i > 0:
            room.append(0.45 * (ms - groups[i - 1]["ms"]) / ms * 100.0)
        if i < 2:
            room.append(0.45 * (groups[i + 1]["ms"] - ms) / ms * 100.0)
        tols[i] = min([tols[i]] + room)
    for code, g, tol in zip(CODES, groups, tols):
        out[f"{code}_ms"] = float(g["ms"])
        out[f"{code}_tol"] = float(round(tol, 1))
    return out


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
    `text` and the ending every `every_s` seconds (`text` a list: each in
    turn — a window's start, then its stop); `send(text)` sends one at once
    (the tests, and "Send a test message")."""

    def __init__(self, every_s: float, text: Any, ending: bytes,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.every_s = max(0.05, float(every_s))
        texts = ([str(t) for t in text if str(t)]
                 if isinstance(text, (list, tuple)) else [str(text or "")])
        self.texts = [t for t in texts if t] or ["TRIG"]
        self._turn = 0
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
                text = self.texts[self._turn % len(self.texts)]
                self._turn += 1
                return text.encode("utf-8") + self.ending
            if now >= end:
                return b""
            time.sleep(min(0.01, max(0.0, end - now)))
        return b""

    def send_next(self) -> str:
        """Sends, at once, what it would have sent next on its own; that."""
        with self._lock:
            text = self.texts[self._turn % len(self.texts)]
            self._turn += 1
        self.send(text)
        return text

    @property
    def text(self) -> str:
        """The next message it will send on its own."""
        return self.texts[self._turn % len(self.texts)]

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
    #: "around" (a message's pick) or "capture" (a capture pulse's)
    kind: str = "around"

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


@dataclass
class Window:
    """One start-to-stop window on one camera (15 December 2026). Its
    frames are not held: each goes to the saver as it comes, which writes
    it and adds it to the max and sum at once, so a window may be as long
    as the disk allows."""
    number: int
    camera: str
    message: str
    t: float
    wall: float
    unit: str
    want_before: float
    want_after: float
    #: when the stop came (None: still open), its message and wall time
    t_stop: Optional[float] = None
    stop_message: str = ""
    stop_wall: float = 0.0
    before_got: int = 0
    between_got: int = 0
    after_got: int = 0
    #: frames not saved because the saver was too far behind (more than
    #: the memory limit waiting to be written)
    lost: int = 0
    short_before: int = 0
    done: bool = False
    status: str = ""
    job: Any = None

    @property
    def open(self) -> bool:
        return self.t_stop is None

    def after_full(self, held: Optional["Held"], now: float) -> bool:
        """Once stopped: whether its "after" frames are all in (`held`,
        the frame offered, or None: just the time)."""
        if self.t_stop is None:
            return False
        if self.unit == UNIT_SECONDS:
            t = held.t if held is not None else now
            return t - self.t_stop > self.want_after + EPS
        return self.after_got >= int(math.ceil(self.want_after))


class Stacker:
    """Max and sum built one frame at a time, as stack() does for a list:
    frames of another size or type than the first are skipped (counted)."""

    def __init__(self, want_max: bool, want_sum: bool) -> None:
        self.want_max, self.want_sum = want_max, want_sum
        self.first: Any = None
        self.top: Any = None
        self.total: Any = None
        self.used = 0
        self.skipped = 0

    def add(self, image: Any) -> bool:
        if image is None:
            return False
        if self.first is None:
            self.first = (image.shape, image.dtype)
            if self.want_max:
                self.top = image.copy()
            if self.want_sum:
                self.total = image.astype("uint64")
            self.used = 1
            return True
        if (image.shape, image.dtype) != self.first:
            self.skipped += 1
            return False
        self.used += 1
        if self.want_max:
            higher = image > self.top
            self.top[higher] = image[higher]
        if self.want_sum:
            self.total += image
        return True

    def result(self) -> Tuple[Any, Any]:
        """(max, sum): the sum as unsigned 32-bit while it fits, else
        64-bit float."""
        total = self.total
        if total is not None:
            biggest = int(total.max()) if total.size else 0
            total = (total.astype("uint32") if biggest <= UINT32_MAX
                     else total.astype("float64"))
        return self.top, total


# ======================================================================
# The buffer: a triggered run's gate, wrapped
# ======================================================================
class BufferGate:
    """One camera's buffer for one run: the run's gate as Triggering makes
    it (gate_wraps), with every frame kept a while.

    `tag(frame)` (the grab thread, every frame): the frame goes into the
    buffer and into every pick still waiting for its "after" frames; then
    the books' own tag answers, so the run saves exactly what it would
    have. Every other call reaches the books unchanged.

    Another built-in may reuse it (the NIR trigger helper,
    typhon_plugins/nir_link): `csv_name` names the CSV beside the windows
    and `picked_folder()` may be overridden."""

    #: The CSV of picks and windows, in picked_folder().
    csv_name = "picks.csv"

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
        self._windows: List[Window] = []
        #: bytes of window frames handed to the saver and not yet written
        self._queued = 0
        self.frames_seen = 0
        #: frames let go early because of the memory limit
        self.trimmed = 0
        self.picks = 0
        self.closed = False
        self.started = clock()
        #: Pulse mode: a frame waits this long (s) in `_pending` before
        #: picks and windows see it, so that a pulse known only when it
        #: ends can still act from the moment it started. 0: at once.
        self.lag = float(settings.decision_lag())
        self._pending: Deque[Held] = deque()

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
        ended: List[Window] = []
        with self._lock:
            self.frames_seen += 1
            if self.lag <= 0:
                self._offer(held, done, ended)
                self._ring.append(held)
                self._bytes += held.nbytes
            else:
                # The buffer has it at once (a pulse's "before" frames);
                # picks and windows once it is `lag` old.
                self._ring.append(held)
                self._bytes += held.nbytes
                self._pending.append(held)
                self._release(held.t - self.lag, done, ended)
            self._trim(held.t)
        for pick in done:
            self._finish(pick, "ok")
        for win in ended:
            self._finish_window(win, "ok")

    def _release(self, upto: float, done: List[Pick],
                 ended: List[Window]) -> None:
        """Pending frames handed over at or before `upto` offered to the
        picks and windows (under the lock)."""
        while self._pending and self._pending[0].t <= upto:
            self._offer(self._pending.popleft(), done, ended)

    def _offer(self, held: Held, done: List[Pick],
               ended: List[Window]) -> None:
        """`held` to every waiting pick and window (under the lock). With a
        lag, a pick or window started at a time in the past takes only the
        frames after that time (the earlier ones were its "before"), and a
        window stopped in the past takes the frames up to its stop as
        "between"."""
        lagged = self.lag > 0
        for pick in list(self._waiting):
            if lagged and held.t <= pick.t:
                continue
            if pick.take(held):
                self._waiting.remove(pick)
                done.append(pick)
        for win in list(self._windows):
            if win in ended or (lagged and held.t <= win.t):
                continue
            if win.open or (lagged and win.t_stop is not None
                            and held.t <= win.t_stop):
                self._send(win, held, "between")
            elif win.after_full(held, held.t):
                ended.append(win)
                self._windows.remove(win)
            else:
                self._send(win, held, "after")
                if win.after_full(None, held.t):
                    ended.append(win)
                    self._windows.remove(win)

    def _trim(self, now: float) -> None:
        s = self.settings
        before = s.keep_before()
        if s.unit == UNIT_FRAMES:
            keep = max(0, int(math.ceil(before)))
            if self.lag > 0:
                # and every frame young enough that a pulse still being
                # timed may have started before it
                # (twice the lag: a pulse read late is still served)
                young = 0
                for held in reversed(self._ring):
                    if now - held.t > 2 * self.lag:
                        break
                    young += 1
                keep += young + 1
            while len(self._ring) > keep:
                self._drop()
        else:
            while self._ring and now - self._ring[0].t > \
                    before + 2 * self.lag + 0.05:
                self._drop()
        while self._ring and self._bytes > self._limit:
            self._drop()
            self.trimmed += 1

    def _drop(self) -> None:
        old = self._ring.popleft()
        self._bytes -= old.nbytes

    # -- picks ---------------------------------------------------------------
    def pick(self, number: int, message: str,
             t: Optional[float] = None, before: Optional[float] = None,
             after: Optional[float] = None, kind: str = "around") -> Pick:
        """A pick of the frames around `t` (now): `before` and `after` in
        the settings' unit (default: the settings' own). Its "before"
        frames are taken at once; it completes as its "after" frames
        arrive. With a lag, `t` may be in the past (a pulse's start)."""
        s = self.settings
        t = self._clock() if t is None else float(t)
        want_b = s.before if before is None else max(0.0, float(before))
        want_a = s.after if after is None else max(0.0, float(after))
        made = Pick(number=int(number), camera=self.camera,
                    message=str(message), t=t, wall=time.time(),
                    unit=s.unit, want_before=want_b, want_after=want_a,
                    kind=str(kind))
        done: List[Pick] = []
        with self._lock:
            ring = [h for h in self._ring if h.t <= t]
            if s.unit == UNIT_FRAMES:
                want = int(math.ceil(want_b))
                made.before = ring[-want:] if want > 0 else []
                made.short_before = max(0, want - len(made.before))
            else:
                made.before = [h for h in ring if t - h.t <= want_b + EPS]
                if self.trimmed and t - self.started > want_b and (
                        not ring or ring[0].t > t - want_b + 0.001):
                    made.short_before = 1     # the memory limit let go
            self.picks += 1
            finished = made.complete_now(t) and s.unit == UNIT_FRAMES
            if not finished and self.lag > 0:
                # frames after `t` already offered (the pulse was known
                # late): they are its "after" frames now
                pending = {id(h) for h in self._pending}
                for held in self._ring:
                    if held.t > t and id(held) not in pending:
                        if made.take(held):
                            finished = True
                            break
            if not finished:
                self._waiting.append(made)
        if finished:
            self._finish(made, "ok")
        return made

    # -- windows (start to stop) ------------------------------------------------
    def _before(self, t: float, want: float, unit: str
                ) -> Tuple[List[Held], int]:
        """The buffer's frames up to `t`: the last `want` frames or seconds
        of them, and whether some were missing (1) or not (0). Under the
        lock."""
        ring = [h for h in self._ring if h.t <= t]
        if want <= 0:
            return [], 0
        if unit == UNIT_FRAMES:
            n = int(math.ceil(want))
            got = ring[-n:]
            return got, max(0, n - len(got))
        got = [h for h in ring if t - h.t <= want + EPS]
        short = int(bool(self.trimmed and t - self.started > want and (
            not ring or ring[0].t > t - want + 0.001)))
        return got, short

    def open_window(self, number: int, message: str,
                    t: Optional[float] = None) -> Window:
        """A window opened at `t` (now): the frames from here until
        close_window go to disk as they come, and the "before" ones from
        the buffer at once."""
        s = self.settings
        t = self._clock() if t is None else float(t)
        made = Window(number=int(number), camera=self.camera,
                      message=str(message), t=t, wall=time.time(),
                      unit=s.unit, want_before=s.pad_before,
                      want_after=s.pad_after)
        made.job = WindowJob(self, made)
        with self._lock:
            before, made.short_before = self._before(t, s.pad_before, s.unit)
            for held in before:
                self._send(made, held, "before")
            if self.lag > 0:
                pending = {id(h) for h in self._pending}
                for held in self._ring:
                    if held.t > t and id(held) not in pending:
                        self._send(made, held, "between")
            self._windows.append(made)
            self.picks += 1
        return made

    def close_window(self, message: str = "", t: Optional[float] = None
                     ) -> List[Window]:
        """The open windows stopped at `t` (now): finished at once when no
        frames are kept after the stop, else as those come. The windows."""
        t = self._clock() if t is None else float(t)
        done: List[Window] = []
        with self._lock:
            stopped = [w for w in self._windows if w.open]
            # With a lag, frames up to the stop may still be waiting.
            waiting = any(h.t <= t for h in self._pending)
            for win in stopped:
                win.t_stop = t
                win.stop_message = str(message)
                win.stop_wall = time.time()
                if not waiting and win.after_full(None, t):
                    self._windows.remove(win)
                    done.append(win)
        for win in done:
            self._finish_window(win, "ok")
        return stopped

    def _send(self, win: Window, held: Held, part: str) -> None:
        """`held` to the saver for `win` (under the lock): counted in its
        part, or lost when the saver is more than the memory limit
        behind."""
        if self._queued + held.nbytes > self._limit and self._queued:
            win.lost += 1
            return
        self._queued += held.nbytes
        setattr(win, f"{part}_got", getattr(win, f"{part}_got") + 1)
        job = win.job
        self.saver.put_call(lambda: job.write(held))

    def written(self, nbytes: int) -> None:
        """A window frame is written (the saver's thread)."""
        with self._lock:
            self._queued = max(0, self._queued - int(nbytes))

    def _finish_window(self, win: Window, status: str) -> None:
        win.done = True
        if win.short_before and status == "ok":
            status = "ok, fewer before than asked"
        win.status = status
        job = win.job
        self.saver.put_call(job.close)

    @property
    def windows_open(self) -> int:
        with self._lock:
            return sum(1 for w in self._windows if w.open)

    def expire(self) -> int:
        """Seconds picks (and stopped windows) whose time is over though no
        frame came after it (the camera stopped sending): finished now. How
        many."""
        now = self._clock()
        done: List[Pick] = []
        ended_now: List[Window] = []
        with self._lock:
            if self.lag > 0:
                # the camera slowed or stopped: waiting frames go on anyway
                self._release(now - self.lag, done, ended_now)
                if not self._pending:
                    for w in [w for w in self._windows if not w.open
                              and w.after_full(None, now)]:
                        self._windows.remove(w)
                        ended_now.append(w)
            over = [p for p in self._waiting if p.unit == UNIT_SECONDS
                    and p.complete_now(now)]
            for p in over:
                self._waiting.remove(p)
            ended = [w for w in self._windows if not w.open
                     and w.unit == UNIT_SECONDS and w.after_full(None, now)]
            for w in ended:
                self._windows.remove(w)
        for p in done + over:
            self._finish(p, "ok")
        for w in ended_now + ended:
            self._finish_window(w, "ok")
        return len(done) + len(over) + len(ended_now) + len(ended)

    def close(self, why: str = "the run ended") -> int:
        """No more frames: picks still waiting are saved with what they
        have, marked cut short; the buffer lets go. How many were cut."""
        done: List[Pick] = []
        ended: List[Window] = []
        with self._lock:
            self.closed = True
            # every frame still waiting goes to its picks and windows first
            self._release(float("inf"), done, ended)
            waiting, self._waiting = self._waiting, []
            windows, self._windows = self._windows, []
            self._ring.clear()
            self._bytes = 0
        now = self._clock()
        cut = 0
        for p in done:
            self._finish(p, "ok")
        for w in ended:
            self._finish_window(w, "ok")
        for p in waiting:
            if p.complete_now(now):
                self._finish(p, "ok")
            else:
                cut += 1
                self._finish(p, f"cut short: {why}")
        for w in windows:
            if w.open:
                cut += 1
                self._finish_window(w, f"no stop came: {why}")
            elif w.after_full(None, now):
                self._finish_window(w, "ok")
            else:
                cut += 1
                self._finish_window(w, f"cut short: {why}")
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
    stacker = Stacker(want_max, want_sum)
    for image in images:
        stacker.add(image)
    top, total = stacker.result()
    used, skipped = stacker.used, stacker.skipped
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
                 "sum_file", "sum_type", "folder", "status", "note",
                 # 15 December 2026: start-to-stop windows ("kind" is
                 # "around" for a pick around one message, "window" for
                 # one; the rest are a window's)
                 "kind", "between_got", "stop_message", "stopped",
                 "window_s", "frames_lost")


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
        "folder": "", "status": pick.status, "note": "", "kind": pick.kind}
    notes = []
    top_folder = gate.picked_folder()
    if top_folder is None:
        row["status"] = "not saved: the run has no folder"
        return row
    if not frames:
        row["status"] = "nothing to save: no frames in the buffer"
        return row
    prefix = "capture" if pick.kind == "capture" else "pick"
    folder = free_folder(top_folder, f"{prefix}_{pick.number:04d}")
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
        _save_stacks(folder, top, total, row, notes)
    row["note"] = "; ".join(notes)
    _append_row(top_folder / gate.csv_name, row)
    return row


def _save_stacks(folder: Path, top: Any, total: Any, row: Dict[str, Any],
                 notes: List[str]) -> None:
    """max.png (max.tif past 16 bits), sum.tif and sum_preview.png into
    `folder`; their names into `row`."""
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


class WindowJob:
    """A window's files, written on the saver's thread as its frames come:
    `<camera folder>/<run>_picked/window_NNNN/` with each frame (if
    ticked) and, at the end, max.png, sum.tif and sum_preview.png of every
    frame of the window, and its row of picks.csv. Nothing but the max and
    the sum is held between frames."""

    def __init__(self, gate: "BufferGate", window: Window) -> None:
        self.gate = gate
        self.window = window
        s = gate.settings
        self.stacker = Stacker(s.save_max, s.save_sum)
        self.folder: Optional[Path] = None
        self.frames_saved = 0
        self.first: Any = ""
        self.last: Any = ""
        self.seen = 0
        self.notes: List[str] = []
        self._no_folder = False

    def _make_folder(self) -> Optional[Path]:
        if self.folder is None and not self._no_folder:
            top = self.gate.picked_folder()
            if top is None:
                self._no_folder = True
            else:
                self.folder = free_folder(
                    top, f"window_{self.window.number:04d}")
        return self.folder

    def write(self, held: Held) -> None:
        """One frame of the window: into the max and sum, and saved."""
        try:
            s = self.gate.settings
            image = held.frame.image
            index = _index(held.frame)
            self.seen += 1
            if self.first == "":
                self.first = index
            self.last = index
            if s.save_max or s.save_sum:
                self.stacker.add(image)
            folder = self._make_folder()
            if s.save_frames and folder is not None:
                name = (f"frame_{index}.png" if index != "" else
                        f"frame_n{self.seen:05d}.png")
                try:
                    try:
                        write_new(folder / name, png_bytes(image))
                    except FileExistsError:
                        write_new(folder / f"frame_n{self.seen:05d}.png",
                                  png_bytes(image))
                    self.frames_saved += 1
                except (ValueError, OSError) as exc:
                    if len(self.notes) < 5:
                        self.notes.append(f"frame {index}: {exc}")
        finally:
            self.gate.written(held.nbytes)

    def close(self) -> Dict[str, Any]:
        """The max and sum saved and the row written (after every frame:
        the saver keeps the order). The row."""
        win = self.window
        top_folder = self.gate.picked_folder()
        span = ((win.t_stop - win.t) if win.t_stop is not None else None)
        row: Dict[str, Any] = {
            "pick": win.number, "camera": win.camera, "kind": "window",
            "received": _stamp(win.wall), "message": win.message,
            "unit": win.unit, "before_asked": _num(win.want_before),
            "before_got": win.before_got,
            "after_asked": _num(win.want_after), "after_got": win.after_got,
            "between_got": win.between_got,
            "stop_message": win.stop_message,
            "stopped": _stamp(win.stop_wall) if win.stop_wall else "",
            "window_s": f"{span:.3f}" if span is not None else "",
            "frames_lost": win.lost,
            "first_frame": self.first, "last_frame": self.last,
            "frames_saved": self.frames_saved, "max_file": "",
            "sum_file": "", "sum_type": "", "folder": "",
            "status": win.status, "note": ""}
        notes = list(self.notes)
        if win.lost:
            notes.append(f"{win.lost} frames not saved: the disk was more "
                         f"than the memory limit behind")
        if top_folder is None:
            row["status"] = "not saved: the run has no folder"
            return row
        if not self.seen:
            row["status"] = "nothing to save: no frames came in the window"
            _append_row(top_folder / self.gate.csv_name, row)
            return row
        folder = self._make_folder()
        row["folder"] = folder.name if folder is not None else ""
        if self.stacker.skipped:
            notes.append(f"{self.stacker.skipped} frames of another size or "
                         f"type were left out of max and sum")
        top, total = self.stacker.result()
        if folder is not None:
            _save_stacks(folder, top, total, row, notes)
        self.stacker = Stacker(False, False)     # let the arrays go
        row["note"] = "; ".join(notes)
        _append_row(top_folder / self.gate.csv_name, row)
        return row


def _index(frame: Any) -> Any:
    index = getattr(frame, "index", None)
    return int(index) if isinstance(index, int) else ""


_CSV_LOCK = threading.Lock()

#: pulses.csv (pulse mode): one row per pulse on the line.
PULSES_CSV = "pulses.csv"
PULSES_COLUMNS = ("pulse", "started", "length_ms", "taken_as", "did",
                  "ignored", "line")


def pulse_row(number: int, pulse: Pulse, wall: float, did: str,
              line: str) -> Dict[str, Any]:
    """A row of pulses.csv for `pulse` (`wall`: this PC's clock at its
    start)."""
    return {"pulse": int(number), "started": _stamp(wall),
            "length_ms": f"{pulse.width_s * 1000:.2f}",
            "taken_as": CODE_WORDS.get(pulse.code, ""), "did": did,
            "ignored": pulse.ignored, "line": line}


def append_pulse_row(folder: Path, row: Mapping[str, Any]) -> None:
    """`row` added to `folder`/pulses.csv (the folder made if need be)."""
    with _CSV_LOCK:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / PULSES_CSV
        new = not path.exists()
        with open(path, "a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=PULSES_COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in PULSES_COLUMNS})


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

    def _ensure(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, daemon=True, name="buffer-pick-saver")
                self._thread.start()

    def put(self, gate: BufferGate, pick: Pick) -> None:
        self._ensure()
        self._queue.put((gate, pick))

    def put_call(self, fn: Callable[[], Any]) -> None:
        """`fn()` on the saver's thread, in turn with the picks (a window's
        frame, or its end: a dict it gives back is a saved row)."""
        self._ensure()
        self._queue.put(("call", fn))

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
            if item[0] == "call":
                self.busy = True
                try:
                    row = item[1]()
                    if isinstance(row, dict):
                        self.rows.append(row)
                        self.saved += 1
                except Exception as exc:                  # noqa: BLE001
                    self.failed += 1
                    self.last_error = f"window: {exc}"
                finally:
                    self.busy = False
                continue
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
        if row.get("kind") == "window":
            got = (f"{row.get('before_got', 0)}+{row.get('between_got', 0)}"
                   f"+{row.get('after_got', 0)}")
        what = {"window": "window", "capture": "capture"}.get(
            str(row.get("kind")), "pick")
        out.write(f"{what} {row.get('pick')} ({row.get('camera')}): {got} "
                  f"frames, {row.get('status', '')}"
                  f"{' - ' + row['note'] if row.get('note') else ''}\n")
    return out.getvalue()
