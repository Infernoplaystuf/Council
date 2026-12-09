"""
The EVK4 settings log: every setting change while a run records, in
`<run>_evk_settings_log.csv` beside `<run>_events.raw` (Andy, 9 December
2026: "a text document that records what setting was changed and when", so
the exact settings at any moment of a recording can be found again).

WHAT A LOG HOLDS, ONE ROW EACH
  * "start": every setting as the camera has it when the run starts (and
    the area, as "area"), so the log alone says where everything began.
  * "change": one setting written while the run records — its old value,
    what was asked, what the camera now says (new), and whether it took it,
    adjusted it, left it (another setting owns it) or refused it. A preset
    or "Reset" is one row per setting it wrote. A refused change is logged
    too: the camera kept the old value, and the row says so.
  * "area": the crop area (ROI) set while recording, x,y,w,h.
  * "end": every setting again when the run stops.

THE THREE CLOCKS OF A ROW
  * wall_time: the PC's local clock, to the millisecond.
  * run_s: seconds since the run started (Typhon's Start).
  * raw_s: seconds into `<run>_events.raw`, counted from its first event —
    the time a replay of the .raw shows. It is the newest picture window's
    last event plus the time since that window was read, so it is good to
    about one picture window (the "Picture window" setting, 33 ms by
    default). Empty until the .raw has its first event.

HOW IT SEES A CHANGE, WITH NO CHANGE TO TYPHON'S CORE
The plugin API has no "a setting changed" event, and a feature plugin
never gets the camera. This camera plugin opens the camera, so it watches
the one it opened: every write goes through the device's
settings_provider().set(...) (the settings tabs, the pop-outs, presets,
Reset), and the area through device.set_roi(...). Those two methods are
wrapped ON THAT ONE DEVICE OBJECT (never on the class), and the wrapper
only reads and writes down what happened: what the camera is asked, and
what it answers, is unchanged — a log that fails says so once and the
setting is still written. The picture-window and display settings are
plain attributes the grab thread reads, so they are also checked every
POLL_SECONDS while a run records, which catches one set any other way.

ONLY WHILE A RUN RECORDS
Between runs nothing is written; the next run's "start" rows say where
everything was.
"""
from __future__ import annotations

import csv
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

#: The log's run-file ending (the manifest's files declare it; the
#: built-in run-file registry, plugin_manifest.BUILTIN_FILES, names it so no
#: other plugin may claim it).
SUFFIX = "_evk_settings_log.csv"

#: The columns, in order.
COLUMNS = ("wall_time", "run_s", "raw_s", "event", "group", "setting",
           "label", "old", "new", "asked", "result", "note")

#: How often the display attributes are checked while a run records.
POLL_SECONDS = 0.2

#: The EVK4's display settings and the device attributes that hold them
#: (camera_settings.DISPLAY_ATTRIBUTES: this folder may import only the
#: standard library and typhon_plugin_api, so the names are kept here; the
#: tests check the two agree).
DISPLAY_ATTRIBUTES: Dict[str, str] = {
    "window_ms": "accumulate_ms",
    "display.events": "display_events",
    "display.palette": "display_palette",
    "record.pictures": "save_pictures",
}
DISPLAY_GROUP = "Display"

#: The marker left on a device whose methods are wrapped, so a device is
#: never wrapped twice.
_MARK = "_typhon_settings_log"


def plain(value: Any) -> str:
    """A value as one CSV cell: numbers without trailing noise, a list or
    tuple as x,y,... — never a repr of an object."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text if text not in ("", "-0") else "0"
    if isinstance(value, (list, tuple)):
        return ",".join(plain(v) for v in value)
    return str(value)


def area_of(roi: Any) -> Optional[Tuple[int, int, int, int]]:
    """A camera's area as (x, y, w, h), or None when it cannot say."""
    if roi is None:
        return None
    as_tuple = getattr(roi, "as_tuple", None)
    try:
        if callable(as_tuple):
            return tuple(int(v) for v in as_tuple())      # type: ignore
        return tuple(int(getattr(roi, k)) for k in "xywh")  # type: ignore
    except Exception:                                     # noqa: BLE001
        return None


def result_of(change: Any) -> str:
    """took / adjusted / left / refused, from a camera_settings.Change."""
    if not getattr(change, "ok", True):
        return "refused"
    if getattr(change, "skipped", False):
        return "left"
    if getattr(change, "adjusted", False):
        return "adjusted"
    return "took"


class RunLog:
    """One run's log of one camera: the open CSV, the run's start, and what
    each display setting was last seen as. Thread-safe: the UI thread
    writes changes, the poller checks, the run hooks start and end it."""

    def __init__(self, handle: Any, started: float,
                 raw_seconds: Callable[[], Optional[float]],
                 clock: Callable[[], float] = time.time) -> None:
        self.handle = handle
        self.started = float(started or clock())
        self.raw_seconds = raw_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.writer = csv.writer(handle)
        self.closed = False
        self.rows = 0
        #: key -> (group, label), from the start snapshot.
        self.names: Dict[str, Tuple[str, str]] = {}
        #: display key -> the value last written down.
        self.display: Dict[str, Any] = {}
        self.writer.writerow(COLUMNS)

    def name_of(self, key: str) -> Tuple[str, str]:
        if key in self.names:
            return self.names[key]
        if key in DISPLAY_ATTRIBUTES:
            return DISPLAY_GROUP, key
        return "", key

    def row(self, event: str, key: str = "", *, old: Any = None,
            new: Any = None, asked: Any = None, result: str = "",
            note: str = "", group: Optional[str] = None,
            label: Optional[str] = None) -> None:
        now = self.clock()
        raw = None
        try:
            raw = self.raw_seconds()
        except Exception:                                 # noqa: BLE001
            raw = None
        g, lab = self.name_of(key) if key else ("", "")
        cells = (datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
                 f"{max(0.0, now - self.started):.3f}",
                 "" if raw is None else f"{raw:.6f}",
                 event, g if group is None else group, key,
                 lab if label is None else label,
                 plain(old), plain(new), plain(asked), result, note)
        with self.lock:
            if self.closed:
                return
            self.writer.writerow(cells)
            self.rows += 1

    def snapshot(self, event: str, settings: List[Any], area: Any) -> None:
        """Every setting described (camera_settings.Setting) and the area,
        as rows of `event` ("start" or "end")."""
        for s in settings:
            key = str(getattr(s, "key", ""))
            if not key:
                continue
            self.names[key] = (str(getattr(s, "group", "") or ""),
                               str(getattr(s, "label", "") or key))
            value = getattr(s, "value", None)
            if key in DISPLAY_ATTRIBUTES:
                self.display[key] = value
            self.row(event, key, new=value)
        if area is not None:
            self.row(event, "area", new=area, group="Area",
                     label="Area (x, y, w, h)")

    def close(self) -> None:
        with self.lock:
            self.closed = True
            try:
                self.handle.flush()
            except Exception:                             # noqa: BLE001
                pass


class Watch:
    """One opened EVK4 watched: its settings writes and area wrapped, its
    raw clock followed, and the run log it writes into (None between
    runs)."""

    def __init__(self, device: Any,
                 say: Callable[[str], None] = lambda text: None) -> None:
        self.device = device
        self.say = say
        self.log: Optional[RunLog] = None
        self.lock = threading.Lock()
        self.failed = False
        #: (seconds into the .raw of the newest window, monotonic time it
        #: was read), or None.
        self.raw_mark: Optional[Tuple[float, float]] = None
        self._poller: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # -- wrapping the one device -----------------------------------------
    def attach(self) -> "Watch":
        dev = self.device
        if getattr(dev, _MARK, None) is not None:
            return getattr(dev, _MARK)
        inner_provider = dev.settings_provider
        inner_roi = getattr(dev, "set_roi", None)
        inner_read = getattr(dev, "read", None)
        watch = self

        def settings_provider(*args: Any, **kwargs: Any) -> Any:
            provider = inner_provider(*args, **kwargs)
            return watch.wrap_provider(provider)

        def set_roi(roi: Any, *args: Any, **kwargs: Any) -> Any:
            old = watch.area_now()
            got = inner_roi(roi, *args, **kwargs)
            watch.changed_area(old, roi, got)
            return got

        def read(*args: Any, **kwargs: Any) -> Any:
            frame = inner_read(*args, **kwargs)
            watch.saw(frame)
            return frame

        dev.settings_provider = settings_provider
        if inner_roi is not None:
            dev.set_roi = set_roi
        if inner_read is not None:
            dev.read = read
        setattr(dev, _MARK, self)
        return self

    def wrap_provider(self, provider: Any) -> Any:
        """The provider with its `set` wrapped (once)."""
        if getattr(provider, _MARK, None) is not None:
            return provider
        inner_set = provider.set
        watch = self

        def logged_set(key: str, value: Any, batch: Any = None,
                       setting: Any = None) -> Any:
            log = watch.log
            old = None
            if log is not None:
                old = (getattr(setting, "value", None) if setting is not None
                       else watch._read(provider, key))
            change = inner_set(key, value, batch=batch, setting=setting)
            if log is not None:
                watch.changed(log, key, old, value, change, setting)
            return change

        try:
            provider.set = logged_set
            setattr(provider, _MARK, self)
        except Exception:                                 # noqa: BLE001
            pass
        return provider

    @staticmethod
    def _read(provider: Any, key: str) -> Any:
        try:
            return provider.read(key)
        except Exception:                                 # noqa: BLE001
            return None

    def area_now(self) -> Any:
        try:
            return area_of(self.device.roi())
        except Exception:                                 # noqa: BLE001
            return None

    # -- what the camera did ---------------------------------------------
    def changed(self, log: RunLog, key: str, old: Any, asked: Any,
                change: Any, setting: Any) -> None:
        try:
            group = label = None
            if setting is not None and key not in log.names:
                group = str(getattr(setting, "group", "") or "")
                label = str(getattr(setting, "label", "") or key)
            new = getattr(change, "value", None)
            log.row("change", key, old=old, new=new, asked=asked,
                    result=result_of(change),
                    note=str(getattr(change, "note", "") or ""),
                    group=group, label=label)
            if key in DISPLAY_ATTRIBUTES:
                log.display[key] = new if new is not None else asked
        except Exception as exc:                          # noqa: BLE001
            self._failed(exc)

    def changed_area(self, old: Any, asked: Any, got: Any) -> None:
        log = self.log
        if log is None:
            return
        try:
            new = area_of(got) or self.area_now()
            log.row("area", "area", old=old, new=new, asked=area_of(asked),
                    result="took" if new == area_of(asked) else "adjusted",
                    group="Area", label="Area (x, y, w, h)")
        except Exception as exc:                          # noqa: BLE001
            self._failed(exc)

    def saw(self, frame: Any) -> None:
        meta = getattr(frame, "meta", None)
        if isinstance(meta, dict) and "raw_t_us" in meta:
            try:
                self.raw_mark = (int(meta["raw_t_us"]) / 1e6,
                                 time.monotonic())
            except Exception:                             # noqa: BLE001
                pass

    def raw_seconds(self) -> Optional[float]:
        mark = self.raw_mark
        if mark is None:
            return None
        return mark[0] + max(0.0, time.monotonic() - mark[1])

    def _failed(self, exc: BaseException) -> None:
        if not self.failed:
            self.failed = True
            self.say(f"EVK4 settings log: a row could not be written "
                     f"({type(exc).__name__}: {exc}); the setting was still "
                     f"changed")

    # -- a run -------------------------------------------------------------
    def describe(self) -> List[Any]:
        try:
            return list(self.device.settings_provider().describe())
        except Exception:                                 # noqa: BLE001
            return []

    def start(self, handle: Any, started: float) -> RunLog:
        """The run has started: write every setting, then follow changes."""
        self.stop(write_end=False)
        self.raw_mark = None
        log = RunLog(handle, started, self.raw_seconds)
        log.snapshot("start", self.describe(), self.area_now())
        with self.lock:
            self.log = log
        self._stop = threading.Event()
        self._poller = threading.Thread(target=self._poll, args=(log,),
                                        daemon=True,
                                        name="evk-settings-log")
        self._poller.start()
        return log

    def _poll(self, log: RunLog) -> None:
        while not self._stop.wait(POLL_SECONDS):
            self.check_display(log)

    def check_display(self, log: RunLog) -> None:
        """A display attribute set some other way than through the
        provider: written down as a change."""
        for key, attr in DISPLAY_ATTRIBUTES.items():
            if not hasattr(self.device, attr):
                continue
            now = getattr(self.device, attr)
            if key not in log.display:
                log.display[key] = now
                continue
            before = log.display[key]
            if _same(before, now):
                continue
            log.display[key] = now
            try:
                log.row("change", key, old=before, new=now, result="took",
                        note="seen on the camera")
            except Exception as exc:                      # noqa: BLE001
                self._failed(exc)

    def stop(self, write_end: bool = True) -> Optional[RunLog]:
        """The run has ended: every setting again, and the log closed."""
        self._stop.set()
        poller, self._poller = self._poller, None
        if poller is not None and poller is not threading.current_thread():
            poller.join(2.0)
        with self.lock:
            log, self.log = self.log, None
        if log is None:
            return None
        self.check_display(log)
        if write_end:
            log.snapshot("end", self.describe(), self.area_now())
        log.close()
        return log


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
    return a == b
