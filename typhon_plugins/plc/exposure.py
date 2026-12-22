"""
The PLC's exposure modes, one per camera (Andy, 1 December 2026: "the cxp
is just take an image while the Ace is start exposure and then another
signal to stop exposure"; the camera model unsaid, the exposure's length
changing from shot to shot; both modes A and B built, plugin-only).

THREE MODES, PER CAMERA (docs/typhon_plc_trigger.md 10)
  One picture per pulse   what Typhon does without this: the camera's
                          capture set-up as it is (a CXP camera on
                          CxpTrigger0, Triggered: exact). Nothing changes.
  Expose while on (A)     ONE PLC output, wired to the camera, held on for
                          as long as the picture should expose: the camera's
                          own ExposureMode TriggerWidth, so the length is
                          exact and any length. Set in the pylon Viewer and
                          saved as the camera's startup set: Typhon's
                          camera settings do not list ExposureMode, so a
                          plugin can neither set nor read it (a small core
                          change would, not made: plugin-only). Typhon
                          writes Timed back only when the Exposure box beside
                          Start is edited. This plugin checks what it can:
                          the camera is Triggered: exact from one of its
                          hardware inputs, and (with the registers) that
                          each exposure the PLC counted made a picture.
  Start / stop (B)        TWO signals, as counts in two PLC registers read
                          over the network: the camera keeps taking short
                          frames, and the frames between a start and its
                          stop are added up into one picture (sum.tif, 32
                          bits, nothing overflows) with a max frame beside
                          it. Any length; the start and stop are as exact
                          as one frame plus the network (a poll and its
                          round trip, a few ms).

THE PLC SIDE: COUNTS, NOT BITS
The ladder adds 1 to the start register (MHR6) when an exposure starts and
1 to the stop register (MHR7) when it stops, as it counts bottles in MHR1:
a count never misses a short pulse between two polls, and needs no write
back from Typhon, so it works over the serial link as well.

WHEN A START OR STOP WAS
A count is seen to rise at a poll's reply; it rose some time since the
poll before. The start (or stop) is taken as the middle of the two
replies, less half the round trip. A start and its stop in the same poll
(an exposure shorter than a poll) is taken as the whole span between the
two replies.

FRAMES WAIT A MOMENT BEFORE THEY ARE ADDED
A frame is handed to the gate when it arrives, and a start is seen only at
the next poll, so the gate keeps the last HOLD_S of frames: a start seen
late still finds the frames that came after it, and a frame is added only
once no stop seen late can still leave it out. The frames are added on a
worker thread, never the camera's; when it falls behind (a 65 MP sensor at
full rate), frames over the memory limit are let go and counted
("left_out" in the CSV).

SAFETY: MAX TIME
A start whose stop does not come within max_s is closed there, saved, and
said ("no stop within 60 s"). For mode A Typhon cannot end the camera's
exposure: the ladder must (docs 10.3: a timer that turns the output off).

FILES (<camera folder>/<run>_exposures/, made new, never over anything)
  exposure_0001/sum.tif           the frames added (32-bit whole numbers;
                                  64-bit float if a sum ever passes 32 bits)
  exposure_0001/sum_preview.png   the sum stretched to 16 bits, to look at
  exposure_0001/max.png           each pixel's brightest value
  exposure_0001/frame_<n>.png     each frame, when "Save the frames" is on
  exposures.csv                   a row per exposure and camera

Standard library only (a built-in plugin's rule): the frames are numpy
arrays used through their own methods, and the PNG and TIFF writers are
Buffer and pick's (typhon_plugins/buffer_pick/core.py).
"""
from __future__ import annotations

import csv
import queue
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import (Any, Callable, Deque, Dict, List, Mapping, Optional,
                    Tuple)

from typhon_plugin_api import builtin as _builtin

frame_memory = _builtin.frame_memory()

from ..buffer_pick import core as files
from . import timing
from .modbus import ModbusError, parse_address

#: Finished exposures a gate still lists (the newest), for its panel and
#: tests; older ones are let go.
KEEP_DONE = 16

PREFIX = "exp_"

CODE_PULSE = "pulse"
CODE_WIDTH = "width"
CODE_WINDOW = "window"
#: The window's words for each mode, by code.
LABELS: Dict[str, str] = {
    CODE_PULSE: "One picture per pulse",
    CODE_WIDTH: "Expose while the signal is on (A)",
    CODE_WINDOW: "Start / stop: add up the frames (B)",
}
CODES = tuple(LABELS)

#: A frame waits this long before it is added (a start or stop seen late).
HOLD_S = 0.3
#: Folder and CSV.
FOLDER_SUFFIX = "_exposures"
CSV_NAME = "exposures.csv"
COLUMNS = ("exposure", "camera", "mode", "started", "stopped", "seconds",
           "frames", "left_out", "first_frame", "last_frame", "sum_file",
           "sum_type", "max_file", "frames_saved", "folder", "status",
           "note")
#: Statuses.
OK = "ok"
NO_STOP = "no stop within max time"
NEXT_START = "the next start came before a stop"
RUN_ENDED = "the run ended before the stop"
#: Hardware inputs a camera lists as trigger sources (triggered.py's).
HARDWARE_PREFIXES = ("Line", "CxpTrigger", "CC")


# ======================================================================
# Settings
# ======================================================================
@dataclass
class ExposureSettings:
    """The window's "Exposure from the PLC" section, kept in the project
    beside the PLC's settings as "exp_<name>"."""
    #: "cam1=width, cam2=window" (a camera not named: one picture per pulse)
    modes: str = ""
    start_register: str = "MHR6"
    stop_register: str = "MHR7"
    max_s: float = 60.0
    save_frames: bool = False
    save_max: bool = True
    save_sum: bool = True
    memory_gb: float = 1.0

    @classmethod
    def from_values(cls, values: Optional[Mapping[str, Any]]
                    ) -> "ExposureSettings":
        out = cls()
        for f in fields(cls):
            if not values or f.name not in values:
                continue
            raw = values[f.name]
            try:
                if f.type in ("bool", bool):
                    value: Any = bool(raw)
                elif f.type in ("float", float):
                    value = float(raw)
                else:
                    value = str(raw)
            except (TypeError, ValueError):
                continue
            setattr(out, f.name, value)
        out.max_s = max(0.1, out.max_s)
        out.memory_gb = max(0.05, out.memory_gb)
        out.modes = _modes_text(_parse_modes(out.modes))
        return out

    def values(self) -> Dict[str, Any]:
        return asdict(self)

    def flat(self) -> Dict[str, Any]:
        return {f"{PREFIX}{k}": v for k, v in self.values().items()}

    @classmethod
    def from_flat(cls, values: Optional[Mapping[str, Any]]
                  ) -> "ExposureSettings":
        return cls.from_values({k[len(PREFIX):]: v
                                for k, v in (values or {}).items()
                                if str(k).startswith(PREFIX)})

    # -- the modes ------------------------------------------------------------
    def mode_of(self, camera: str) -> str:
        return _parse_modes(self.modes).get(str(camera), CODE_PULSE)

    def with_mode(self, camera: str, code: str) -> "ExposureSettings":
        modes = _parse_modes(self.modes)
        if code == CODE_PULSE or code not in CODES:
            modes.pop(str(camera), None)
        else:
            modes[str(camera)] = code
        out = ExposureSettings.from_values(self.values())
        out.modes = _modes_text(modes)
        return out

    def cameras(self, code: str) -> Tuple[str, ...]:
        return tuple(c for c, m in _parse_modes(self.modes).items()
                     if m == code)

    @property
    def used(self) -> bool:
        return bool(_parse_modes(self.modes))

    def counts_registers(self) -> bool:
        """Both registers given (B needs them; A uses them to check)."""
        return bool(self.start_register.strip()
                    and self.stop_register.strip())

    def problem(self, plc: timing.PlcSettings, need_registers: bool) -> str:
        """What stops a run using these modes, or ""."""
        if not self.counts_registers():
            return ("set the start and stop registers (MHR6 and MHR7)"
                    if need_registers else "")
        try:
            start = parse_address(self.start_register)
            stop = parse_address(self.stop_register)
        except ValueError as exc:
            return f"exposure registers: {exc}"
        if start.text == stop.text:
            return "the start and stop registers must differ"
        for name, text in (("count", plc.count_register),
                           ("fire", plc.fire_register),
                           ("timer", plc.timer_register)):
            try:
                other = parse_address(text).text
            except ValueError:
                continue
            if other in (start.text, stop.text):
                return (f"the exposure registers must not be the {name} "
                        f"register ({other})")
        return ""


def _parse_modes(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in str(text or "").replace(";", ",").split(","):
        if "=" not in part:
            continue
        camera, code = (p.strip() for p in part.split("=", 1))
        if camera and code in CODES and code != CODE_PULSE:
            out[camera] = code
    return out


def _modes_text(modes: Mapping[str, str]) -> str:
    return ", ".join(f"{c}={m}" for c, m in sorted(modes.items()))


def is_hardware(source: Any) -> bool:
    return str(source or "").startswith(HARDWARE_PREFIXES)


# ======================================================================
# When a count rose
# ======================================================================
def event_time(before: float, seen: float, rtt_s: float) -> float:
    """The middle of the two replies, less half the round trip."""
    return (before + seen) / 2.0 - rtt_s / 2.0


# ======================================================================
# One exposure on one camera (mode B)
# ======================================================================
@dataclass
class Window:
    number: int
    camera: str
    start: float
    wall: float
    stop: Optional[float] = None
    status: str = ""
    frames: int = 0
    left_out: int = 0
    first_index: Any = ""
    last_index: Any = ""
    top: Any = None
    total: Any = None
    shape: Any = None
    folder: Optional[Path] = None
    saved_frames: int = 0
    notes: List[str] = field(default_factory=list)
    done: bool = False

    def covers(self, t: float) -> bool:
        return t >= self.start and (self.stop is None or t <= self.stop)


@dataclass
class _Held:
    frame: Any
    t: float
    nbytes: int


class ExposureGate:
    """One camera's frames for one run, as Triggering's gate wrapper
    (typhon_plugins/trigger/gate_wraps.py): `tag(frame)` keeps the frame a
    moment and answers what the books answer, so the run saves, counts and
    writes exactly what it would have. The worker calls `process(now)`."""

    def __init__(self, camera: str, books: Any, run: str, folder: Any,
                 settings: ExposureSettings,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.camera = str(camera)
        self.books = books
        self.run = str(run)
        self.folder = Path(str(folder)) if folder is not None else None
        self.settings = settings
        self._clock = clock
        self._lock = threading.Lock()
        self._queue: Deque[_Held] = deque()
        self._bytes = 0
        # One ceiling for every camera's frames held in RAM
        # (council_core.frame_memory), this camera's Memory limit its ask.
        self._ask = int(settings.memory_gb * (1 << 30))
        frame_memory.claim(self, self._ask)
        self.windows: List[Window] = []
        self.closed = False
        self.frames_seen = 0

    # -- the gate ---------------------------------------------------------
    def tag(self, frame: Any) -> Any:
        if not self.closed:
            try:
                image = getattr(frame, "image", None)
                if image is not None:
                    held = _Held(frame, self._clock(),
                                 int(getattr(image, "nbytes", 0)))
                    with self._lock:
                        self.frames_seen += 1
                        self._queue.append(held)
                        self._bytes += held.nbytes
            except Exception:                             # noqa: BLE001
                pass             # never in the way of the run's own saving
        books = self.books
        return books.tag(frame) if books is not None else None

    def __getattr__(self, name: str) -> Any:
        books = self.__dict__.get("books")
        if books is None:
            raise AttributeError(name)
        return getattr(books, name)

    # -- starts and stops ---------------------------------------------------
    def open(self, number: int, t: float, wall: float) -> Window:
        with self._lock:
            for w in self.windows:
                if w.stop is None:
                    w.stop, w.status = t, NEXT_START
            made = Window(number, self.camera, t, wall)
            self.windows.append(made)
            return made

    def close(self, t: float, status: str = OK) -> Optional[Window]:
        with self._lock:
            for w in self.windows:
                if w.stop is None:
                    w.stop, w.status = max(t, w.start), status
                    return w
        return None

    def open_window(self) -> Optional[Window]:
        with self._lock:
            return next((w for w in self.windows if w.stop is None), None)

    def end(self, t: float) -> None:
        """The run ended: an open window stops here; no new frames."""
        self.close(t, RUN_ENDED)
        self.closed = True
        frame_memory.release(self)

    # -- the worker -----------------------------------------------------------
    def process(self, now: float, add: Callable[[Window, _Held], None]
                ) -> List[Window]:
        """Add the frames that are safe to add; let go of the ones no
        exposure wants; the windows finished now (to save)."""
        safe_until = now - HOLD_S
        while True:
            with self._lock:
                if not self._queue:
                    break
                held = self._queue[0]
                over = self._bytes > self._limit
                window = next((w for w in self.windows
                               if not w.done and w.covers(held.t)), None)
                if window is None:
                    later = any(not w.done and w.start > held.t
                                for w in self.windows)
                    if later or held.t < safe_until or over or self.closed:
                        self._pop()
                        continue
                    break             # a start seen late may still want it
                if window.stop is None and held.t > safe_until \
                        and not over:
                    break             # a stop seen late may leave it out
                self._pop()
            if over:
                # the worker is behind (a big sensor at full rate): the
                # oldest frame is let go, and counted
                window.left_out += 1
                continue
            add(window, held)
        done = []
        with self._lock:
            first_t = self._queue[0].t if self._queue else None
            for w in self.windows:
                if w.done or w.stop is None:
                    continue
                if first_t is None or first_t > w.stop:
                    w.done = True
                    done.append(w)
            finished = [w for w in self.windows if w.done]
            if len(finished) > KEEP_DONE:
                # A finished exposure has gone to the saver; only the last
                # few stay in this list. Every frame looks through it, and
                # over a run of hours it held every exposure ever taken.
                old = set(map(id, finished[:-KEEP_DONE]))
                self.windows = [w for w in self.windows if id(w) not in old]
        return done

    def _pop(self) -> None:
        old = self._queue.popleft()
        self._bytes -= old.nbytes

    @property
    def _limit(self) -> int:
        """Bytes of frames this camera may have waiting: its Memory limit,
        lowered when every frame buffer together would pass the PC's
        ceiling (council_core.frame_memory)."""
        return frame_memory.limit(self, self._ask)

    @_limit.setter
    def _limit(self, nbytes: int) -> None:
        """A new Memory limit for this camera (its ask of the ceiling)."""
        self._ask = int(nbytes)
        if not self.closed:
            frame_memory.claim(self, self._ask)

    def queued(self) -> int:
        with self._lock:
            return len(self._queue)

    def run_folder(self) -> Optional[Path]:
        if self.folder is None:
            return None
        return self.folder / f"{self.run}{FOLDER_SUFFIX}"


# ======================================================================
# Adding a frame, saving an exposure
# ======================================================================
def add_frame(gate: ExposureGate, window: Window, held: _Held) -> None:
    """`held`'s picture into the window's sum and max (and its own PNG
    when the frames are saved)."""
    s = gate.settings
    image = held.frame.image
    if window.shape is None:
        window.shape = (tuple(image.shape), str(image.dtype))
    elif (tuple(image.shape), str(image.dtype)) != window.shape:
        window.left_out += 1
        if "size" not in " ".join(window.notes):
            window.notes.append("frames of another size or type were left "
                                "out")
        return
    if s.save_sum:
        if window.total is None:
            window.total = image.astype("uint64")
        else:
            window.total += image
    if s.save_max:
        if window.top is None:
            window.top = image.copy()
        else:
            higher = image > window.top
            window.top[higher] = image[higher]
    index = getattr(held.frame, "index", None)
    index = int(index) if isinstance(index, int) else ""
    if window.frames == 0:
        window.first_index = index
    window.last_index = index
    window.frames += 1
    if s.save_frames:
        folder = _window_folder(gate, window)
        if folder is not None:
            name = (f"frame_{index}.png" if index != "" else
                    f"frame_n{window.frames:05d}.png")
            try:
                files.write_new(folder / name, files.png_bytes(image))
                window.saved_frames += 1
            except (FileExistsError, ValueError, OSError) as exc:
                window.notes.append(f"frame {index}: {exc}")


def _window_folder(gate: ExposureGate, window: Window) -> Optional[Path]:
    if window.folder is None:
        top = gate.run_folder()
        if top is None:
            return None
        window.folder = files.free_folder(top, f"exposure_{window.number:04d}")
    return window.folder


def save_window(gate: ExposureGate, window: Window) -> Dict[str, Any]:
    """The exposure's files and its row of exposures.csv (the row)."""
    row: Dict[str, Any] = {
        "exposure": window.number, "camera": window.camera,
        "mode": CODE_WINDOW, "started": files._stamp(window.wall),
        "stopped": files._stamp(window.wall + (window.stop or window.start)
                                - window.start),
        "seconds": round((window.stop or window.start) - window.start, 4),
        "frames": window.frames, "left_out": window.left_out,
        "first_frame": window.first_index, "last_frame": window.last_index,
        "sum_file": "", "sum_type": "", "max_file": "",
        "frames_saved": window.saved_frames, "folder": "",
        "status": window.status or OK, "note": ""}
    top = gate.run_folder()
    if top is None:
        row["note"] = "not saved: the run has no folder"
        return row
    if window.frames == 0:
        row["note"] = "no frame came between the start and the stop"
        top.mkdir(parents=True, exist_ok=True)
        append_row(top / CSV_NAME, row)
        return row
    folder = _window_folder(gate, window)
    row["folder"] = folder.name if folder is not None else ""
    notes = list(window.notes)
    total = window.total
    if total is not None:
        biggest = int(total.max()) if total.size else 0
        total = (total.astype("uint32") if biggest <= files.UINT32_MAX
                 else total.astype("float64"))
        try:
            files.write_new(folder / "sum.tif", files.tiff_bytes(total))
            row["sum_file"], row["sum_type"] = "sum.tif", str(total.dtype)
            files.write_new(folder / "sum_preview.png",
                            files.png_bytes(files.scaled_16(total)))
        except (ValueError, OSError) as exc:
            notes.append(f"sum: {exc}")
    if window.top is not None:
        try:
            files.write_new(folder / "max.png", files.png_bytes(window.top))
            row["max_file"] = "max.png"
        except ValueError:
            files.write_new(folder / "max.tif", files.tiff_bytes(window.top))
            row["max_file"] = "max.tif"
        except OSError as exc:
            notes.append(f"max: {exc}")
    if window.left_out:
        notes.append(f"{window.left_out} frame(s) left out (memory limit "
                     f"or another size)")
    row["note"] = "; ".join(dict.fromkeys(notes))
    window.total = window.top = None          # the memory goes now
    append_row(top / CSV_NAME, row)
    return row


_CSV_LOCK = threading.Lock()


def append_row(path: Path, row: Mapping[str, Any]) -> None:
    with _CSV_LOCK:
        new = not path.exists()
        with open(path, "a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            if new:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in COLUMNS})


# ======================================================================
# The PLC's counts, watched
# ======================================================================
class CountWatcher:
    """Reads the start and stop counts every poll; `on_start(t, wall)` and
    `on_stop(t)` at their estimated times (this PC's perf_counter)."""

    def __init__(self, make_link: Callable[[], Any],
                 plc: timing.PlcSettings, settings: ExposureSettings,
                 on_start: Callable[[float, float], None],
                 on_stop: Callable[[float], None],
                 is_open: Callable[[], bool],
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self._make_link = make_link
        self.plc = plc
        self.start_at = parse_address(settings.start_register)
        self.stop_at = parse_address(settings.stop_register)
        self.on_start = on_start
        self.on_stop = on_stop
        self.is_open = is_open
        self._clock = clock
        self._stop = threading.Event()
        self.starts = 0
        self.stops = 0
        self.merged = 0
        self.error = ""
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "CountWatcher":
        link = self._make_link()          # raises: the plugin says why
        self._thread = threading.Thread(target=self._run, args=(link,),
                                        daemon=True, name="plc-exposure-in")
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(1.0)

    def _read(self, link: Any) -> Tuple[int, int, float, float]:
        sent = self._clock()
        a = int(link.client.read_one(self.start_at))
        b = int(link.client.read_one(self.stop_at))
        got = self._clock()
        return a, b, got, got - sent

    def _run(self, link: Any) -> None:
        poll = max(0.0005, self.plc.poll_ms / 1000.0)
        last: Optional[Tuple[int, int]] = None
        before = self._clock()
        try:
            while not self._stop.is_set():
                try:
                    a, b, seen, rtt = self._read(link)
                    self.error = ""
                except (ModbusError, OSError) as exc:
                    self.error = str(exc)
                    self._stop.wait(0.2)
                    continue
                if last is not None:
                    self._step(timing.count_step(last[0], a),
                               timing.count_step(last[1], b),
                               before, seen, rtt)
                last = (a, b)
                before = seen
                self._stop.wait(poll)
        finally:
            try:
                link.close()
            except Exception:                             # noqa: BLE001
                pass

    def _step(self, starts: int, stops: int, before: float, seen: float,
              rtt: float) -> None:
        if not starts and not stops:
            return
        mid = event_time(before, seen, rtt)
        early, late = before - rtt / 2.0, seen - rtt / 2.0
        wall = time.time() - (self._clock() - mid)
        self.merged += max(0, starts - 1) + max(0, stops - 1)
        if starts and stops:
            if self.is_open():
                # the open exposure stopped, and the next one started
                self.stops += 1
                self.on_stop(mid)
                self.starts += 1
                self.on_start(mid, wall)
            else:
                # a whole exposure inside one poll: the span of the poll
                self.starts += 1
                self.on_start(early, wall - (mid - early))
                self.stops += 1
                self.on_stop(late)
        elif starts:
            self.starts += 1
            self.on_start(mid, wall)
        else:
            self.stops += 1
            self.on_stop(mid)

    def summary(self) -> Dict[str, Any]:
        return {"starts": self.starts, "stops": self.stops,
                "merged": self.merged, "error": self.error}


# ======================================================================
# One run's exposures, all cameras
# ======================================================================
class ExposureRun:
    """The gates of one run, the worker that adds their frames and the
    saver that writes them; the PLC's starts and stops reach every gate."""

    def __init__(self, run: str, settings: ExposureSettings,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.run = str(run)
        self.settings = settings
        self._clock = clock
        self.gates: Dict[str, ExposureGate] = {}
        self._lock = threading.Lock()
        self.number = 0
        self.opened: Dict[int, Tuple[float, Optional[float], str]] = {}
        self.rows: List[Dict[str, Any]] = []
        self.watcher: Optional[CountWatcher] = None
        self._stop = threading.Event()
        self._saves: "queue.Queue[Any]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._saver: Optional[threading.Thread] = None

    def add_gate(self, gate: ExposureGate) -> None:
        with self._lock:
            self.gates[gate.camera] = gate
            # an exposure already open when this camera's gate came
            open_now = [(n, v) for n, v in self.opened.items()
                        if v[1] is None]
        for number, (t, _stop, _st) in open_now[-1:]:
            gate.open(number, t, time.time())
        self.start_threads()

    def start_threads(self) -> None:
        if self._worker is None:
            # Not daemons: closing Typhon while the last exposure is still
            # being added up or written waits for it, rather than ending
            # the process under a half-written file.
            self._worker = threading.Thread(target=self._work, daemon=False,
                                            name="plc-exposure-add")
            self._worker.start()
            self._saver = threading.Thread(target=self._save, daemon=False,
                                           name="plc-exposure-save")
            self._saver.start()

    # -- starts and stops -----------------------------------------------------
    def started(self, t: float, wall: float) -> int:
        with self._lock:
            for n, (st, stop, status) in list(self.opened.items()):
                if stop is None:
                    self.opened[n] = (st, t, NEXT_START)
            self.number += 1
            number = self.number
            self.opened[number] = (t, None, "")
            gates = list(self.gates.values())
        for gate in gates:
            gate.open(number, t, wall)
        return number

    def stopped(self, t: float, status: str = OK) -> None:
        with self._lock:
            for n, (st, stop, _s) in self.opened.items():
                if stop is None:
                    self.opened[n] = (st, max(t, st), status)
            gates = list(self.gates.values())
        for gate in gates:
            gate.close(t, status)

    def is_open(self) -> bool:
        with self._lock:
            return any(v[1] is None for v in self.opened.values())

    def check_max(self, now: float) -> None:
        with self._lock:
            late = [st for st, stop, _s in self.opened.values()
                    if stop is None and now - st > self.settings.max_s]
        if late:
            self.stopped(late[0] + self.settings.max_s, NO_STOP)

    # -- threads ----------------------------------------------------------------
    def _work(self) -> None:
        while not self._stop.is_set():
            self.step()
            self._stop.wait(0.02)
        self.step()
        self._saves.put(None)         # the saver ends after the last save

    def step(self) -> None:
        now = self._clock()
        self.check_max(now)
        with self._lock:
            gates = list(self.gates.values())
        for gate in gates:
            try:
                done = gate.process(
                    now, lambda w, h, g=gate: add_frame(g, w, h))
            except Exception:                             # noqa: BLE001
                continue
            for window in done:
                self._saves.put((gate, window))

    def _save(self) -> None:
        while True:
            item = self._saves.get()
            if item is None:
                return
            gate, window = item
            try:
                row = save_window(gate, window)
            except Exception as exc:                      # noqa: BLE001
                row = {"exposure": window.number, "camera": window.camera,
                       "status": "not saved", "note": f"{exc}"}
            with self._lock:
                self.rows.append(row)

    def finish(self, wait_s: float = 1.0) -> None:
        """The run ended: an open exposure stops now; the last frames are
        added and every exposure saved on the threads, waited for up to
        wait_s (a run hook has 2 s: a big sum goes on being written after,
        and `pending` says so)."""
        if self.watcher is not None:
            self.watcher.stop()
        now = self._clock()
        self.stopped(now, RUN_ENDED)
        with self._lock:
            gates = list(self.gates.values())
        for gate in gates:
            gate.end(now)
        self._stop.set()
        if self._worker is None:
            self.step()
            self._saves.put(None)
            self._save()
            return
        self.wait(wait_s)

    def wait(self, timeout: float) -> bool:
        """True once every exposure is added up and saved."""
        deadline = time.monotonic() + max(0.0, timeout)
        for t in (self._worker, self._saver):
            if t is not None and t is not threading.current_thread():
                t.join(max(0.0, deadline - time.monotonic()))
        return self.pending == 0

    @property
    def pending(self) -> int:
        alive = any(t is not None and t.is_alive()
                    for t in (self._worker, self._saver))
        return (self._saves.qsize() + sum(g.queued() for g in
                                          self.gates.values())
                + (1 if alive else 0))

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            rows = list(self.rows)
            opened = dict(self.opened)
        out: Dict[str, Any] = {
            "exposures": len(opened),
            "saved": sum(1 for r in rows if r.get("sum_file")
                         or r.get("max_file")),
            "no_stop": sum(1 for v in opened.values() if v[2] == NO_STOP),
            "cameras": sorted(self.gates),
            "still_saving": self.pending,
            "rows": rows[-20:]}
        if self.watcher is not None:
            out["plc"] = self.watcher.summary()
        return out
