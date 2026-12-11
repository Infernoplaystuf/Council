"""
The PLC plugin's sums: its settings, what counts as an event (a count
going up, a bit turning on or off, a register changing or crossing a
value, a timer while a bit is on), the delay from the event to the
picture (none, a time, a distance at a speed, encoder counts), the
camera's trigger delay (wire mode) or Typhon's wait (network mode), the
correction "Centre the object" makes, and the events counted against the
frames saved. Pure Python, no I/O: each piece is tested on its own.

ANY SETUP (Andy, 11 December 2026: "it should not work solely for bottles
on a belt")
The plugin was written for bottles on a belt; the bottle is now any
"part" (the `item` word, typed by the user: bottle, blade, layer ...),
and the old behaviour is the default: trigger "A count goes up", delay
"Distance at a speed" in mm. Every older setting keeps its key and
meaning; `distance_mm` and `speed_mm_s` hold the distance and speed in
the chosen `units` (mm and mm/s, inches and in/s, or degrees and rpm).

THE TIMING (both modes)
An event happens (a part crosses the sensor, a bit turns on). The picture
should come `wait` seconds later:

  None                 0
  Time                 delay_ms
  Distance at a speed  distance / speed (degrees at rpm: deg / (6 x rpm))
  Counts               the PLC (wire) or Typhon (network) waits until an
                       encoder register has gone up delay_counts

Between the event and the camera's exposure there are fixed delays Typhon
cannot see: the PLC's scan, its output switching, the camera's own
trigger latency (and in network mode the network). `fixed_latency_ms` is
their sum, and `offset_ms` the correction calibration or the nudge
buttons found (positive: fire later).

  wire     the PLC's output goes to the camera at once; the camera waits
           TriggerDelay = wait - fixed + offset (timed in the camera, to
           the microsecond)
  network  Typhon sees the event when it next reads the PLC; it guesses
           it happened half a poll and half a round trip earlier, waits
           until then + wait - fixed + offset, then fires (software
           trigger: a few ms of spread on Windows)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Dict, List, Mapping, Optional

MODE_WIRE = "Wire (PLC output to camera)"
MODE_NETWORK = "Network (Typhon fires)"
MODES = (MODE_WIRE, MODE_NETWORK)

LINK_TCP = "Ethernet (Modbus TCP)"
LINK_SERIAL = "Serial (Modbus RTU)"
LINKS = (LINK_TCP, LINK_SERIAL)
PARITIES = ("None", "Even", "Odd")
BAUDS = (9600, 19200, 38400, 57600, 115200)

SPEED_FIXED = "Fixed"
SPEED_PLC = "From PLC register"
SPEEDS = (SPEED_FIXED, SPEED_PLC)

DIR_RIGHT = "Left to right"
DIR_LEFT = "Right to left"
DIR_DOWN = "Top to bottom"
DIR_UP = "Bottom to top"
DIRECTIONS = (DIR_RIGHT, DIR_LEFT, DIR_DOWN, DIR_UP)

#: What tells Typhon an event happened (the general trigger)
TRIG_COUNT = "A count goes up"
TRIG_BIT = "A bit turns on or off"
TRIG_VALUE = "A register changes or crosses a value"
TRIG_TIMER = "A timer while a bit is on"
TRIGGERS = (TRIG_COUNT, TRIG_BIT, TRIG_VALUE, TRIG_TIMER)

EDGE_ON = "Turns on"
EDGE_OFF = "Turns off"
EDGE_BOTH = "Either"
EDGES = (EDGE_ON, EDGE_OFF, EDGE_BOTH)

VALUE_CHANGES = "Changes"
VALUE_EQUALS = "Becomes equal to"
VALUE_ABOVE = "Goes above"
VALUE_BELOW = "Goes below"
VALUE_TESTS = (VALUE_CHANGES, VALUE_EQUALS, VALUE_ABOVE, VALUE_BELOW)

#: The delay from the event to the picture
DELAY_NONE = "None"
DELAY_TIME = "Time"
DELAY_DISTANCE = "Distance at a speed"
DELAY_COUNTS = "Encoder counts"
DELAYS = (DELAY_NONE, DELAY_TIME, DELAY_DISTANCE, DELAY_COUNTS)

UNIT_MM = "mm"
UNIT_INCH = "inches"
UNIT_DEG = "degrees"
UNITS = (UNIT_MM, UNIT_INCH, UNIT_DEG)
#: the speed's unit for each distance unit
SPEED_UNITS = {UNIT_MM: "mm/s", UNIT_INCH: "in/s", UNIT_DEG: "rpm"}

#: The word for what is pictured when none is typed
DEFAULT_ITEM = "part"

#: Longest wait the plugin will set or keep (a bottle 60 s away is a
#: wrong distance or a stopped belt, not a plan).
MAX_WAIT_S = 60.0


@dataclass
class PlcSettings:
    link: str = LINK_TCP
    host: str = ""
    port: int = 502
    #: the PLC's Modbus station (unit) number: over Ethernet Do-More
    #: answers any; over serial it must match the port's station number
    unit: int = 1
    serial_port: str = ""
    baud: int = 115200
    parity: str = "None"
    stop_bits: int = 1
    mode: str = MODE_WIRE
    #: what is pictured, one word for every message (bottle, blade ...)
    item: str = DEFAULT_ITEM
    #: what tells Typhon an event happened (TRIGGERS)
    trigger: str = TRIG_COUNT
    #: a bit trigger's (and the gated timer's) coil, input or MHR8:3
    bit_register: str = "MC1"
    edge: str = EDGE_ON
    #: a value trigger's register, its test and the value it tests against
    value_register: str = "MHR8"
    value_test: str = VALUE_CHANGES
    value_target: int = 0
    #: the gated timer: a picture every timer_ms while the bit is on
    timer_ms: float = 100.0
    #: only every Nth event makes a picture
    every_nth: int = 1
    #: the delay from the event to the picture (DELAYS)
    delay_kind: str = DELAY_DISTANCE
    delay_ms: float = 0.0
    #: the distance and speed's units (distance_mm and speed_mm_s hold
    #: them in these units; the names are kept for saved projects)
    units: str = UNIT_MM
    #: encoder counts from the event to the picture, the register the
    #: encoder counts in (network mode), the register Typhon writes the
    #: counts to for the ladder (wire mode), and the distance one count
    #: is (Centre the object; 0: unknown)
    delay_counts: int = 0
    encoder_register: str = "MHR9"
    preset_register: str = "MHR10"
    count_units: float = 0.0
    #: wire mode: where Typhon writes every_nth for the ladder ("": none)
    nth_register: str = ""
    #: the nudge buttons' step
    nudge_ms: float = 1.0
    #: the register the ladder adds 1 to per event (the count trigger's,
    #: and the missed-event check's in every trigger)
    count_register: str = "MHR1"
    #: "Fire camera via PLC": Typhon writes 1 here; the ladder pulses the
    #: camera's output and writes 0 back (docs/typhon_plc_trigger.md 3.4b)
    fire_register: str = "MHR3"
    #: who triggers the camera: Typhon writes 0 (the PLC's timer) or 1 (the
    #: computer: the timer stops); docs/typhon_plc_trigger.md 9.4
    timer_register: str = "MHR5"
    speed_source: str = SPEED_FIXED
    speed_mm_s: float = 500.0
    speed_register: str = "MHR2"
    #: register units per mm/s (10: the PLC keeps 0.1 mm/s)
    speed_scale: float = 1.0
    distance_mm: float = 100.0
    fixed_latency_ms: float = 0.0
    offset_ms: float = 0.0
    poll_ms: float = 2.0
    #: wire mode: keep the camera's TriggerDelay matched between runs
    follow_speed: bool = True
    #: calibration: the camera's view along the belt, in mm
    view_mm: float = 0.0
    direction: str = DIR_RIGHT
    calibrate_frames: int = 10
    #: the built-in simulated PLC instead of a real one
    simulated: bool = False

    @classmethod
    def from_values(cls, values: Optional[Mapping[str, Any]]) -> "PlcSettings":
        out = cls()
        for f in fields(cls):
            if not values or f.name not in values:
                continue
            raw = values[f.name]
            try:
                if f.type in ("bool", bool):
                    value: Any = bool(raw)
                elif f.type in ("int", int):
                    value = int(raw)
                elif f.type in ("float", float):
                    value = float(raw)
                else:
                    value = str(raw)
            except (TypeError, ValueError):
                continue
            setattr(out, f.name, value)
        if out.link not in LINKS:
            out.link = LINK_TCP
        if out.parity not in PARITIES:
            out.parity = "None"
        out.stop_bits = 2 if out.stop_bits == 2 else 1
        out.unit = min(max(out.unit, 0), 247)
        if out.mode not in MODES:
            out.mode = MODE_WIRE
        if out.speed_source not in SPEEDS:
            out.speed_source = SPEED_FIXED
        if out.direction not in DIRECTIONS:
            out.direction = DIR_RIGHT
        out.item = " ".join(out.item.split())[:40] or DEFAULT_ITEM
        if out.trigger not in TRIGGERS:
            out.trigger = TRIG_COUNT
        if out.edge not in EDGES:
            out.edge = EDGE_ON
        if out.value_test not in VALUE_TESTS:
            out.value_test = VALUE_CHANGES
        out.value_target = min(max(out.value_target, 0), 65535)
        out.timer_ms = min(max(out.timer_ms, 1.0), 3_600_000.0)
        out.every_nth = min(max(out.every_nth, 1), 65535)
        if out.delay_kind not in DELAYS:
            out.delay_kind = DELAY_DISTANCE
        out.delay_ms = min(max(out.delay_ms, 0.0), MAX_WAIT_S * 1000.0)
        if out.units not in UNITS:
            out.units = UNIT_MM
        out.delay_counts = min(max(out.delay_counts, 0), 65535)
        out.count_units = max(out.count_units, 0.0)
        out.nudge_ms = min(max(out.nudge_ms, 0.001), 1000.0)
        out.poll_ms = min(max(out.poll_ms, 0.5), 100.0)
        out.calibrate_frames = min(max(out.calibrate_frames, 1), 200)
        if out.speed_scale <= 0:
            out.speed_scale = 1.0
        return out

    def values(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def speed_unit(self) -> str:
        return SPEED_UNITS.get(self.units, "mm/s")

    def watched(self) -> str:
        """The register (or bit) the trigger reads."""
        if self.trigger == TRIG_COUNT:
            return self.count_register
        if self.trigger == TRIG_VALUE:
            return self.value_register
        return self.bit_register

    def items(self, n: Any = None) -> str:
        """The item word for `n` of them ("1 bottle", "3 bottles",
        "bottle(s)" when n is None)."""
        word = self.item or DEFAULT_ITEM
        if n is None:
            return f"{word}(s)"
        return f"{n} {word}" if n == 1 else f"{n} {_plural(word)}"


def _plural(word: str) -> str:
    if word.endswith(("s", "x", "ch", "sh")):
        return word + "es"
    if len(word) > 1 and word.endswith("y") and word[-2] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


def per_second(settings: PlcSettings, speed: Optional[float]
               ) -> Optional[float]:
    """The speed in the distance's units per second (rpm: degrees / s)."""
    if speed is None:
        return None
    if settings.units == UNIT_DEG:
        return float(speed) * 6.0
    return float(speed)


def base_wait_s(settings: PlcSettings, speed: Optional[float]
                ) -> Optional[float]:
    """Seconds from the event to the picture, before latency and offset;
    None when it depends on a speed that is unknown or zero. Encoder
    counts are waited for apart (the ladder or the network source): 0."""
    kind = settings.delay_kind
    if kind == DELAY_NONE or kind == DELAY_COUNTS:
        return 0.0
    if kind == DELAY_TIME:
        return max(0.0, settings.delay_ms) / 1000.0
    return travel_s(settings.distance_mm, per_second(settings, speed))


def uses_speed(settings: PlcSettings) -> bool:
    return settings.delay_kind == DELAY_DISTANCE


def travel_s(distance_mm: float, speed_mm_s: Optional[float]
             ) -> Optional[float]:
    """Seconds from the photo-eye to the middle of the view, or None when
    the belt is stopped or the speed unknown."""
    if speed_mm_s is None or speed_mm_s <= 0:
        return None
    return max(0.0, float(distance_mm)) / float(speed_mm_s)


def camera_delay_us(settings: PlcSettings, speed_mm_s: Optional[float]
                    ) -> Optional[float]:
    """Wire mode: the camera's TriggerDelay in microseconds (never below 0;
    None while the speed is unknown or the wait absurd)."""
    t = base_wait_s(settings, speed_mm_s)
    if t is None:
        return None
    wait = t - settings.fixed_latency_ms / 1000.0 + settings.offset_ms / 1000.0
    if wait > MAX_WAIT_S:
        return None
    return max(0.0, wait) * 1e6


def fire_at(settings: PlcSettings, speed_mm_s: Optional[float],
            seen_at: float, poll_s: float, rtt_s: float) -> Optional[float]:
    """Network mode: when to fire (the clock of `seen_at`) for a bottle
    whose count rise was read back at `seen_at`, polling every `poll_s`
    with round trips of `rtt_s`. None while the speed is unknown."""
    t = base_wait_s(settings, speed_mm_s)
    if t is None or t > MAX_WAIT_S:
        return None
    crossed = seen_at - poll_s / 2.0 - rtt_s / 2.0
    return (crossed + t - settings.fixed_latency_ms / 1000.0
            + settings.offset_ms / 1000.0)


def speed_from_register(raw: int, scale: float) -> float:
    return float(raw) / float(scale or 1.0)


def count_step(before: Optional[int], now: int, limit: int = 1000) -> int:
    """New bottles between two reads of a 16-bit count: wraps at 65535; a
    count that went back (the PLC reset it) or jumped absurdly is 0."""
    if before is None:
        return 0
    step = (int(now) - int(before)) & 0xFFFF
    return step if step <= limit else 0


def correction_counts(offset_px: float, units_per_px: float,
                      units_per_count: float) -> Optional[float]:
    """Centre the object with an encoder-count delay: the counts to add to
    delay_counts for an object seen `offset_px` past the middle (negative:
    fewer counts). None when a scale is unknown."""
    if units_per_px <= 0 or units_per_count <= 0:
        return None
    return -(offset_px * units_per_px) / units_per_count


def correction_ms(offset_px: float, mm_per_px: float,
                  speed_mm_s: Optional[float]) -> Optional[float]:
    """Auto-calibration: a bottle seen `offset_px` past the middle of the
    view (positive: further along the belt's direction) was taken that
    much LATE; the milliseconds to add to offset_ms (negative: fire
    sooner). None when the speed or scale is unknown."""
    if not speed_mm_s or speed_mm_s <= 0 or mm_per_px <= 0:
        return None
    return -(offset_px * mm_per_px) / speed_mm_s * 1000.0


class EventWatch:
    """Turns successive reads of the watched register (or bit) into events:
    the trigger's test, then "every Nth". The first read only sets the
    baseline. The gated timer's ticks are the network source's; here its
    bit's state is `gate_on`."""

    def __init__(self, settings: PlcSettings) -> None:
        self.settings = settings
        self.last: Optional[int] = None
        self.raw = 0             # events before every Nth
        self.gate_on = False

    def step(self, value: int) -> int:
        """Events (after every Nth) between the last read and this one."""
        raw = self.raw_step(value)
        return self.nth(raw)

    def nth(self, raw: int) -> int:
        """Of `raw` more events, how many are an Nth."""
        n = max(1, int(self.settings.every_nth))
        before = self.raw
        self.raw += raw
        return self.raw // n - before // n

    def raw_step(self, value: int) -> int:
        s = self.settings
        value = int(value)
        last, self.last = self.last, value
        if s.trigger == TRIG_TIMER:
            self.gate_on = bool(value)
            return 0
        if last is None:
            return 0
        if s.trigger == TRIG_COUNT:
            return count_step(last, value)
        if s.trigger == TRIG_BIT:
            on, was = bool(value), bool(last)
            if on == was:
                return 0
            if s.edge == EDGE_BOTH:
                return 1
            return int(on if s.edge == EDGE_ON else not on)
        target = int(s.value_target)
        test = s.value_test
        if test == VALUE_CHANGES:
            return int(value != last)
        if test == VALUE_EQUALS:
            return int(value == target and last != target)
        if test == VALUE_ABOVE:
            return int(last <= target < value)
        return int(last >= target > value)


def describe_trigger(settings: PlcSettings) -> str:
    """The trigger in words ("MHR1 goes up", "MC1 turns on" ...)."""
    s = settings
    if s.trigger == TRIG_COUNT:
        text = f"{s.count_register} goes up"
    elif s.trigger == TRIG_BIT:
        text = {EDGE_ON: f"{s.bit_register} turns on",
                EDGE_OFF: f"{s.bit_register} turns off"}.get(
            s.edge, f"{s.bit_register} turns on or off")
    elif s.trigger == TRIG_VALUE:
        text = (f"{s.value_register} changes" if s.value_test ==
                VALUE_CHANGES else f"{s.value_register} "
                f"{s.value_test.lower()} {s.value_target}")
    else:
        text = f"every {s.timer_ms:g} ms while {s.bit_register} is on"
    if s.every_nth > 1:
        text += f" (every {s.every_nth}th)"
    return text


def event_check(events: Optional[int], triggers: Optional[int],
                frames: Mapping[str, Optional[int]], per_trigger: int = 1,
                presses: int = 0, item: str = DEFAULT_ITEM
                ) -> Dict[str, Any]:
    """The run's events (from the PLC's count, or the ones the network
    source saw) against the triggers Typhon fired (network mode) and each
    camera's frames saved: the block written into the run's end record,
    with `missed` per camera (frames short of (events + presses) x
    per_trigger; 0 when none or unknown). `presses`: "Fire camera via
    PLC" presses the PLC took during the run, each one more picture on
    the same wire. "events" and, for older readers, "bottles" hold the
    same number."""
    words_of = PlcSettings(item=item or DEFAULT_ITEM)
    per = max(1, int(per_trigger or 1))
    presses = max(0, int(presses or 0))
    out: Dict[str, Any] = {"events": events, "bottles": events,
                           "item": words_of.item, "triggers": triggers,
                           "presses": presses,
                           "frames_saved": dict(frames), "missed": {}}
    words: List[str] = []
    for cam, saved in frames.items():
        if events is None or saved is None:
            out["missed"][cam] = None
            continue
        missed = max(0, (events + presses) * per - int(saved))
        out["missed"][cam] = missed
        if missed:
            extra = f" and {presses} press(es)" if presses else ""
            words.append(f"{cam}: {missed} frame(s) short of "
                         f"{words_of.items(events)}{extra}")
    if events is not None and triggers is not None and triggers < events:
        words.append(f"Typhon fired {triggers} of {words_of.items(events)}")
    out["ok"] = not words and events is not None
    out["words"] = "; ".join(words) if words else (
        f"{words_of.items(events)}, every one pictured" if events is not None
        else "the PLC's count could not be read")
    return out


def bottle_check(bottles: Optional[int], triggers: Optional[int],
                 frames: Mapping[str, Optional[int]], per_trigger: int = 1,
                 presses: int = 0) -> Dict[str, Any]:
    """The check as it was, in bottles (kept for older callers)."""
    return event_check(bottles, triggers, frames, per_trigger, presses,
                       item="bottle")
