"""
typhon.cxp_layers's working parts, none of them Qt: the settings, the
CoaXPress frame grabber's trigger input (its pulse counter), the pulse
toggle (start, stop, start …) and the layer writer.

STANDARD LIBRARY ONLY, AS EVERY BUILT-IN PLUGIN'S FOLDER. Frames are numpy
arrays, but nothing here imports numpy: the PNG and TIFF are written by
Buffer and pick's writers (typhon_plugins/buffer_pick/core.py: zlib and
struct), and the grabber is reached through the node map of the camera
Typhon already holds open (no pypylon import), as council_core/
basler_lines.py reaches the camera's.

THE GRABBER (Andy's script cxp_db15_io_exemplar.py, 16 December 2026). A
Basler CXP camera on a Basler CXP-12 frame grabber: the camera's
transport-layer node map (InstantCamera.GetTLNodeMap) is the grabber's
side of that camera. The pulse cable goes into the grabber's DB15 I/O
(FrontGPI2 by default). The script sets, there:

    TriggerInStatisticsSource = TriggerInSourceFrontGPI2
    TriggerInSource           = TriggerInSourceFrontGPI2
    AreaTriggerMode           = External
    TriggerState              = Active
    TriggerInDebounce         = 200 ms

and then reads TriggerInStatisticsPulseCount: the grabber counts every
pulse, however short, so polling the count never misses one. This plugin
does the same, keeps each node's old value and puts it back when it is
disarmed. The last two (area trigger) are a tick box, on by default as in
the script: with the camera free-running (TriggerMode Off) they change
nothing the camera does.
"""
from __future__ import annotations

import csv
import queue
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from ..buffer_pick import core as files

# ======================================================================
# Settings
# ======================================================================
#: The grabber's input the script uses.
DEFAULT_INPUT = "TriggerInSourceFrontGPI2"
FORMATS: Tuple[str, ...] = ("png", "tiff")
DEFAULTS: Dict[str, Any] = {
    "camera": "",
    "folder": "",
    "input": DEFAULT_INPUT,
    "debounce_ms": 200.0,
    "cooldown_s": 1.5,
    "area_trigger": True,
    "max_fps": 1.0,
    "format": "png",
}
#: How often the grabber's pulse count is read, seconds.
POLL_S = 0.005
#: Frames waiting to be written before more are dropped (and counted).
QUEUE_FRAMES = 6
LAYERS_CSV = "layers.csv"
LAYERS_COLUMNS = ("layer", "folder", "started", "stopped", "seconds",
                  "frames_saved", "frames_dropped", "start_pulse",
                  "stop_pulse", "hw_pulses_start", "hw_pulses_stop", "how")
_LAYER_DIR = re.compile(r"^Layer(\d{4,})$")


def clean(values: Mapping[str, Any]) -> Dict[str, Any]:
    """The settings, each checked and in range; a bad one is its default."""
    out = dict(DEFAULTS)
    for key in ("camera", "folder", "input"):
        if isinstance(values.get(key), str):
            out[key] = values[key].strip()
    if not out["input"]:
        out["input"] = DEFAULT_INPUT
    if "area_trigger" in values:
        out["area_trigger"] = bool(values["area_trigger"])
    if values.get("format") in FORMATS:
        out["format"] = values["format"]
    for key, low, high in (("debounce_ms", 0.0, 10000.0),
                           ("cooldown_s", 0.0, 3600.0),
                           ("max_fps", 0.0, 1000.0)):
        try:
            number = float(values.get(key, out[key]))
        except (TypeError, ValueError):
            continue
        if number != number:                              # NaN
            continue
        out[key] = max(low, min(high, number))
    return out


# ======================================================================
# GenICam nodes, whichever way the node map gives them
# ======================================================================
def node(node_map: Any, name: str) -> Any:
    """The node `name`, or None where the map has none."""
    try:
        found = node_map.GetNode(name)
    except Exception:                                     # noqa: BLE001
        return None
    return found


def read(found: Any) -> Any:
    getter = getattr(found, "GetValue", None)
    if callable(getter):
        return getter()
    return found.Value


def write(found: Any, value: Any) -> None:
    setter = getattr(found, "SetValue", None)
    if callable(setter):
        setter(value)
    else:
        found.Value = value


def text(found: Any) -> str:
    try:
        to_string = getattr(found, "ToString", None)
        return str(to_string() if callable(to_string) else read(found))
    except Exception:                                     # noqa: BLE001
        return "?"


def choices(found: Any) -> Tuple[str, ...]:
    """An enumeration's entries, by name."""
    for name in ("GetSymbolics", "Symbolics"):
        got = getattr(found, name, None)
        try:
            got = got() if callable(got) else got
        except Exception:                                 # noqa: BLE001
            got = None
        if got:
            return tuple(str(s) for s in got)
    return ()


class GrabberError(Exception):
    """The grabber's trigger input could not be set."""


class Grabber:
    """The CXP frame grabber's trigger input of one camera."""

    #: The nodes set, in the script's order (debounce last, a number).
    COUNTER = "TriggerInStatisticsPulseCount"

    def __init__(self, node_map: Any) -> None:
        self.node_map = node_map
        #: (name, old value) of every node set, to put back.
        self._old: List[Tuple[str, Any]] = []
        self.lines: List[str] = []

    def has_counter(self) -> bool:
        return node(self.node_map, self.COUNTER) is not None

    def inputs(self) -> Tuple[str, ...]:
        """The trigger inputs the grabber lists (FrontGPI0 …)."""
        found = node(self.node_map, "TriggerInSource")
        return choices(found) if found is not None else ()

    def count(self) -> int:
        """The grabber's pulse count now."""
        found = node(self.node_map, self.COUNTER)
        if found is None:
            raise GrabberError(f"the grabber has no {self.COUNTER}")
        return int(read(found))

    def _set(self, name: str, value: Any) -> None:
        found = node(self.node_map, name)
        if found is None:
            raise GrabberError(f"the grabber has no {name}: is this camera "
                               f"on a Basler CXP frame grabber?")
        try:
            old = read(found)
        except Exception:                                 # noqa: BLE001
            old = None
        try:
            write(found, value)
        except Exception as exc:                          # noqa: BLE001
            raise GrabberError(f"Cannot set '{name}' to '{value}': "
                               f"{exc}") from exc
        if old is not None:
            self._old.append((name, old))
        self.lines.append(f"[ok] {name} -> {text(found)}")

    def configure(self, source: str, debounce_ms: float,
                  area_trigger: bool = True) -> List[str]:
        """Count pulses on `source` (the script's settings); what was set,
        line by line. Anything set is put back if a later step fails."""
        self.lines = []
        try:
            self._set("TriggerInStatisticsSource", source)
            self._set("TriggerInSource", source)
            if area_trigger:
                self._set("AreaTriggerMode", "External")
                self._set("TriggerState", "Active")
            self._set("TriggerInDebounce", float(debounce_ms))
            if not self.has_counter():
                raise GrabberError(f"the grabber has no {self.COUNTER}")
        except Exception:
            self.restore()
            raise
        return list(self.lines)

    def restore(self) -> List[str]:
        """Every node set put back as it was (last first)."""
        said = []
        while self._old:
            name, value = self._old.pop()
            found = node(self.node_map, name)
            try:
                write(found, value)
                said.append(f"[ok] {name} put back -> {text(found)}")
            except Exception as exc:                      # noqa: BLE001
                said.append(f"[warn] {name} not put back: {exc}")
        return said


def grabber_of(device: Any) -> Optional[Grabber]:
    """The frame grabber of an open Basler device (cameras.BaslerDevice's
    InstantCamera), or None: not a Basler, or no grabber pulse counter
    (USB, GigE, a CXP camera on another grabber)."""
    camera = getattr(device, "_cam", None)
    get = getattr(camera, "GetTLNodeMap", None)
    if not callable(get):
        return None
    try:
        grabber = Grabber(get())
    except Exception:                                     # noqa: BLE001
        return None
    return grabber if grabber.has_counter() else None


# ======================================================================
# Start, stop, start …
# ======================================================================
class Toggle:
    """Pulse 1 starts a layer, pulse 2 stops it, pulse 3 starts the next
    (the script). A pulse sooner than `cooldown_s` after the last one used
    is ignored; the count is followed either way."""

    def __init__(self, cooldown_s: float, first_count: int = 0) -> None:
        self.cooldown_s = float(cooldown_s)
        self.last_count = int(first_count)
        self.last_used: Optional[float] = None
        self.actions = 0
        self.ignored = 0

    def seen(self, count: int, now: float) -> Optional[str]:
        """"start", "stop" or None for the grabber's count at `now`."""
        count = int(count)
        if count < self.last_count:                       # counter reset
            self.last_count = count
            return None
        if count == self.last_count:
            return None
        self.last_count = count
        return self.pulse(now)

    def pulse(self, now: float) -> Optional[str]:
        if (self.last_used is not None
                and now - self.last_used < self.cooldown_s):
            self.ignored += 1
            return None
        self.last_used = now
        self.actions += 1
        return "start" if self.actions % 2 == 1 else "stop"


# ======================================================================
# The layers
# ======================================================================
def next_layer(root: Path) -> int:
    """The first layer number after every LayerNNNN already in `root`
    (nothing is ever written over)."""
    biggest = -1
    try:
        for entry in Path(root).iterdir():
            m = _LAYER_DIR.match(entry.name)
            if m and entry.is_dir():
                biggest = max(biggest, int(m.group(1)))
    except OSError:
        pass
    return biggest + 1


@dataclass
class Layer:
    index: int
    folder: Path
    started: float
    started_wall: float
    start_pulse: int
    hw_start: Optional[int]
    how: str
    saved: int = 0
    dropped: int = 0
    queued: int = 0
    last_saved: Optional[float] = None


def _stamp(wall: float) -> str:
    whole = time.localtime(wall)
    return time.strftime("%Y-%m-%d %H:%M:%S", whole) + \
        f".{int((wall % 1) * 1000):03d}"


class LayerWriter:
    """Frames of the open layer into <root>/LayerNNNN/frame_NNNNNN.png
    (the script's names), at most `max_fps` a second (0: every frame), on
    a writer thread of its own. The grab thread only queues a reference."""

    def __init__(self, root: Path, max_fps: float = 1.0, fmt: str = "png",
                 say: Callable[[str], None] = print) -> None:
        self.root = Path(root)
        self.max_fps = float(max_fps)
        self.fmt = fmt if fmt in FORMATS else "png"
        self.say = say
        self.layer: Optional[Layer] = None
        self.next_index = next_layer(self.root)
        self.total_saved = 0
        self.failed = ""
        self.done: List[Dict[str, Any]] = []
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Any]" = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=False,
                                        name="cxp-layers-writer")
        self._thread.start()

    # -- the poll thread -----------------------------------------------------
    def start(self, pulse: int, hw: Optional[int], how: str) -> Layer:
        with self._lock:
            index = max(self.next_index, next_layer(self.root))
            folder = self.root / f"Layer{index:04d}"
            folder.mkdir(parents=True, exist_ok=True)
            self.next_index = index + 1
            self.layer = Layer(index, folder, time.monotonic(), time.time(),
                               pulse, hw, how)
            return self.layer

    def stop(self, pulse: int, hw: Optional[int]) -> Optional[Layer]:
        with self._lock:
            layer, self.layer = self.layer, None
        if layer is None:
            return None
        self._queue.put(("row", layer, pulse, hw, time.time()))
        return layer

    # -- the grab thread -----------------------------------------------------
    def offer(self, frame: Any) -> bool:
        """Queue `frame` for the open layer (True), or not: no layer open,
        too soon for the rate, or the writer behind (counted as dropped)."""
        with self._lock:
            layer = self.layer
            if layer is None:
                return False
            now = time.monotonic()
            if self.max_fps > 0 and layer.last_saved is not None:
                if now - layer.last_saved < 0.98 / self.max_fps:
                    return False
            if self._queue.qsize() >= QUEUE_FRAMES:
                layer.dropped += 1
                return False
            number = layer.queued
            layer.queued += 1
            layer.last_saved = now
        self._queue.put(("frame", layer, number, frame))
        return True

    # -- the writer ----------------------------------------------------------
    def _run(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            try:
                if job[0] == "frame":
                    self._write(job[1], job[2], job[3])
                else:
                    self._row(*job[1:])
            except Exception as exc:                      # noqa: BLE001
                self.failed = f"{type(exc).__name__}: {exc}"
                self.say(f"[error] {self.failed}")

    def _write(self, layer: Layer, number: int, frame: Any) -> None:
        image = getattr(frame, "image", frame)
        if self.fmt == "tiff":
            data, ext = files.tiff_bytes(image), "tif"
        else:
            data, ext = files.png_bytes(image), "png"
        path = layer.folder / f"frame_{number:06d}.{ext}"
        files.write_new(path, data)
        layer.saved += 1
        self.total_saved += 1

    def _row(self, layer: Layer, pulse: int, hw: Optional[int],
             wall: float) -> None:
        row = {"layer": layer.index, "folder": layer.folder.name,
               "started": _stamp(layer.started_wall), "stopped": _stamp(wall),
               "seconds": f"{wall - layer.started_wall:.3f}",
               "frames_saved": layer.saved, "frames_dropped": layer.dropped,
               "start_pulse": layer.start_pulse, "stop_pulse": pulse,
               "hw_pulses_start": "" if layer.hw_start is None
               else layer.hw_start,
               "hw_pulses_stop": "" if hw is None else hw, "how": layer.how}
        path = self.root / LAYERS_CSV
        new = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as handle:
            out = csv.DictWriter(handle, fieldnames=LAYERS_COLUMNS)
            if new:
                out.writeheader()
            out.writerow(row)
        self.done.append(row)
        self.say(f"STOP {layer.folder.name} (saved {layer.saved} frames"
                 + (f", {layer.dropped} dropped: the disk was behind"
                    if layer.dropped else "") + ")")

    def pending(self) -> int:
        return self._queue.qsize()

    def close(self, timeout: float = 30.0) -> None:
        """Stop the open layer, write what is queued, end the thread."""
        self._queue.put(None)
        self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()
