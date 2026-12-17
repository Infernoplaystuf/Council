"""
typhon.nir_link's working parts, none of them Qt: the settings and the
links, which camera's trigger opens or closes which NIR window, how a
trigger of another camera is seen, and the NIR camera's gate.

A LINK names a NIR camera, the camera whose triggers START its window and
the camera whose triggers STOP it. The same camera for both is a toggle:
every trigger of it flips the window (X starts, O stops: XOXOXO). A start
while the window is open, or a stop while it is shut, does nothing (it is
counted).

HOW A TRIGGER OF ANOTHER CAMERA IS SEEN. Every triggered run has books
(council_core/triggered.TriggerRun) that count each trigger in
`counts["triggers"]`, whatever fired it: Software (Capture now), the
Timer, a trigger-source plugin (PLC, a trigger script), a camera line in a
snapshot or record run (when Typhon sees the edge) and, in an exact run
from the camera's own line, each trigger's first frame as it arrives.
Triggering hands those books to this plugin through its gate wrappers
(typhon_plugins/trigger/gate_wraps.py); a Watch reads the count every
millisecond on a thread of its own, so the camera's grab thread does no
extra work, and each new trigger is told once, in order.

THE NIR CAMERA'S FRAMES go through Buffer and pick's BufferGate (a window
from a start to a stop, streamed to disk; max and sum built one frame at a
time: typhon_plugins/buffer_pick/core.py). Its folder is `<run>_nir` and
its CSV `windows.csv`.

STANDARD LIBRARY ONLY, as every built-in plugin's folder.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from ..buffer_pick import core as bp

UNITS = bp.UNITS
UNIT_FRAMES = bp.UNIT_FRAMES
#: The most links the window offers.
MAX_LINKS = 4
#: The folder beside each NIR camera's run files, and its CSV.
FOLDER_SUFFIX = "_nir"
WINDOWS_CSV = "windows.csv"
#: How often the Watch reads the trigger counts, in seconds.
POLL_S = 0.001

#: What a trigger does to a NIR window.
OPEN = "start"
CLOSE = "stop"
TOGGLE = "toggle"


@dataclass(frozen=True)
class Link:
    """One NIR camera and the cameras whose triggers start and stop its
    window (the same camera: each trigger toggles it)."""
    nir: str
    start: str
    stop: str

    @property
    def toggle(self) -> bool:
        return self.start == self.stop

    def text(self) -> str:
        return f"{self.nir}:{self.start}:{self.stop}"

    def words(self) -> str:
        if self.toggle:
            return (f"each trigger of {self.start} starts or stops "
                    f"{self.nir} in turn")
        return (f"a trigger of {self.start} starts {self.nir}, one of "
                f"{self.stop} stops it")


def parse_links(text: Any) -> List[Link]:
    """The links kept as "nir:start:stop" separated by commas; a part left
    blank or a NIR camera twice is dropped (the first kept)."""
    out: List[Link] = []
    seen = set()
    for part in str(text or "").split(","):
        bits = [b.strip() for b in part.split(":")]
        if len(bits) != 3 or not all(bits):
            continue
        link = Link(*bits)
        if link.nir in seen:
            continue
        seen.add(link.nir)
        out.append(link)
    return out[:MAX_LINKS]


def links_text(links: List[Link]) -> str:
    return ",".join(l.text() for l in links)


@dataclass
class NirSettings:
    """Everything the window sets, kept in the project as plain values.
    `enabled` ("Use in runs") starts off."""
    enabled: bool = False
    #: "nir:start:stop,..." (see parse_links)
    links: str = ""
    save_frames: bool = False
    save_max: bool = True
    save_sum: bool = True
    unit: str = UNIT_FRAMES
    #: Also kept: frames (or seconds) before a start, from the buffer, and
    #: after a stop.
    pad_before: float = 0.0
    pad_after: float = 0.0
    memory_gb: float = 4.0

    @classmethod
    def from_values(cls, values: Mapping[str, Any]) -> "NirSettings":
        made = cls()
        for f in fields(cls):
            if f.name not in values or values[f.name] is None:
                continue
            value = values[f.name]
            kind = type(getattr(made, f.name))
            try:
                if kind is bool:
                    value = (value if isinstance(value, bool) else
                             str(value).strip().lower() in
                             ("1", "true", "yes", "on"))
                else:
                    value = kind(value)
            except (TypeError, ValueError):
                continue
            setattr(made, f.name, value)
        if made.unit not in UNITS:
            made.unit = UNIT_FRAMES
        made.links = links_text(parse_links(made.links))
        made.pad_before = max(0.0, made.pad_before)
        made.pad_after = max(0.0, made.pad_after)
        made.memory_gb = max(0.05, made.memory_gb)
        return made

    def values(self) -> Dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def link_list(self) -> List[Link]:
        return parse_links(self.links)

    def nir_cameras(self) -> Tuple[str, ...]:
        return tuple(l.nir for l in self.link_list())

    def sources(self) -> Tuple[str, ...]:
        """The cameras whose triggers are watched."""
        out: List[str] = []
        for l in self.link_list():
            for name in (l.start, l.stop):
                if name not in out:
                    out.append(name)
        return tuple(out)

    def problem(self) -> str:
        """Why runs cannot use these settings, or ""."""
        if not self.link_list():
            return ("no link set: choose a NIR camera and the cameras whose "
                    "triggers start and stop it")
        if not (self.save_frames or self.save_max or self.save_sum):
            return "nothing to save: tick frames, max or sum"
        return ""

    def pick_settings(self) -> bp.PickSettings:
        """Buffer and pick's settings for a NIR camera's gate: a window
        from a start to a stop, as ticked here."""
        return bp.PickSettings.from_values({
            "enabled": True, "port": bp.SIMULATED_PORT,
            "mode": bp.MODE_WINDOW, "window_from": bp.FROM_SERIAL,
            "save_frames": self.save_frames, "save_max": self.save_max,
            "save_sum": self.save_sum, "unit": self.unit,
            "pad_before": self.pad_before, "pad_after": self.pad_after,
            "memory_gb": self.memory_gb})

    def words(self) -> str:
        saves = [w for on, w in ((self.save_frames, "every frame"),
                                 (self.save_max, "max"),
                                 (self.save_sum, "sum")) if on]
        links = "; ".join(l.words() for l in self.link_list()) or "no link"
        return f"{links}; saves {', '.join(saves) or 'nothing'}"


def action(link: Link, camera: str, is_open: bool) -> str:
    """What a trigger of `camera` does to `link`'s NIR window: OPEN, CLOSE
    or "" (nothing: not its camera, a start while open, a stop while
    shut)."""
    if link.toggle:
        if camera != link.start:
            return ""
        return CLOSE if is_open else OPEN
    if camera == link.start and not is_open:
        return OPEN
    if camera == link.stop and is_open:
        return CLOSE
    return ""


# ======================================================================
# The NIR camera's gate: Buffer and pick's window, in <run>_nir
# ======================================================================
class NirGate(bp.BufferGate):
    """A NIR camera's frames for one run (see bp.BufferGate)."""

    csv_name = WINDOWS_CSV

    def picked_folder(self) -> Optional[Path]:
        if self.folder is None:
            return None
        return self.folder / f"{self.run}{FOLDER_SUFFIX}"


# ======================================================================
# The Watch: each camera's trigger count, read every millisecond
# ======================================================================
class Watch:
    """Reads the trigger count of each watched camera's books on a thread
    of its own and tells `on_trigger(camera, number, t)` (t: this PC's
    time.perf_counter()) of each new trigger, in order. A camera added
    later (its books made after the run started) starts from its count
    then."""

    def __init__(self, on_trigger: Callable[[str, int, float], Any],
                 clock: Callable[[], float] = time.perf_counter,
                 every_s: float = POLL_S) -> None:
        self.on_trigger = on_trigger
        self._clock = clock
        self.every_s = float(every_s)
        self._lock = threading.Lock()
        #: camera -> [books, the count told so far]
        self._books: Dict[str, List[Any]] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.told = 0
        self.error = ""

    def add(self, camera: str, books: Any) -> None:
        with self._lock:
            self._books[str(camera)] = [books, _count(books)]

    def cameras(self) -> Tuple[str, ...]:
        with self._lock:
            return tuple(self._books)

    def start(self) -> "Watch":
        self._stop.clear()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="nir-link-watch")
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def poll(self) -> int:
        """Read every count once; tell each new trigger. How many."""
        with self._lock:
            items = [(c, entry) for c, entry in self._books.items()]
        new: List[Tuple[str, int]] = []
        for camera, entry in items:
            now = _count(entry[0])
            if now is None:
                continue
            last = entry[1] if entry[1] is not None else 0
            if now > last:
                new.extend((camera, n) for n in range(last + 1, now + 1))
                entry[1] = now
        if not new:
            return 0
        t = self._clock()
        for camera, number in new:
            try:
                self.on_trigger(camera, number, t)
            except Exception as exc:                      # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"
            self.told += 1
        return len(new)

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            self.poll()


def _count(books: Any) -> Optional[int]:
    """The books' trigger count, or None when they keep none."""
    counts = getattr(books, "counts", None)
    if not isinstance(counts, Mapping):
        return None
    try:
        return int(counts.get("triggers", 0))
    except (TypeError, ValueError):
        return None
