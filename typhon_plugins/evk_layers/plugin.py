"""
typhon.evk_layers — EVK4 layers (Andy, 14 December 2026: "Does Typhon
support turning on and off event based cameras to get videos for individual
layers"; he picked "EVK4 Trigger In, then split").

WHAT IT IS
A window (the toolbar's "EVK4 layers" button) with:
  * "Record the layer signal": every open EVK4's Trigger In switched on, so
    the edges of a layer signal wired there (the printer's or the PLC's)
    are recorded in the .raw on the camera's own clock. Each EVK4's edges
    are counted live, to check the wiring before a build;
  * how the signal marks a layer: a PULSE as each layer starts, or a GATE
    that is on while a layer prints (then what is recorded between layers
    is in no layer: the camera "off" between layers without stopping it);
    which edge starts one; the bounce time; the shortest layer kept;
  * "Cut each run into layers when it stops", and "Cut a recording…" for
    any .raw, from its own edges or from a layer CSV (time_s, layer_id);
  * what each layer gets: its events (a .raw of its own, else .npz) and a
    video (MP4: one picture per window of events, at the frames a second
    chosen).
The layers go into `<run>_layers/` beside the .raw (numbered if one is
there), with layers.csv, which the Event analysis Melt-Pool tab takes as
its layer trigger CSV. The .raw itself is never changed.

WHY NOT STOP AND START THE CAMERA PER LAYER
One EVK4 connection cannot restart its stream (cameras.EvkDevice), a
plugin cannot start or stop a run, and a reconnect would lose the start of
each layer. Recording everything with the edges in it and cutting after is
exact to the camera's microsecond clock and loses nothing.

OPTIONAL, PLUGIN ONLY
Built in, off in a new project (OPTIONAL_BUILTINS): tick "EVK4 layers" in
Plugins…. Trigger In is switched by the Prophesee camera plugin
(typhon_plugins/prophesee/layers.py), which follows the devices it opened;
this plugin sets the shared state, as EVK4 view does for Density. The
cutting is council_core/event_layers.py (numpy, OpenCV and the SDK, which a
plugin's folder may not import), reached through typhon_plugin_api.builtin.
Switched off, Trigger In goes off.
"""
from __future__ import annotations

import os
import queue
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import typhon_plugin_api as api
from typhon_plugin_api import builtin

from ..prophesee import layers as trigger_in
from ..prophesee import plugin as prophesee

RAW_SUFFIX = "_events.raw"
#: Lines of the window's log kept.
LOG_LINES = 200
#: A run's .raw is cut once its size has not changed for this long (the
#: camera's last buffers are flushed after the end record).
SETTLE_SECONDS = 1.0
SETTLE_LIMIT_SECONDS = 30.0

DEFAULTS: Dict[str, Any] = {
    "record_signal": False,
    "signal": "pulse",
    "starts_on": "rising",
    "debounce_ms": 2.0,
    "min_layer_s": 0.0,
    "auto_split": True,
    "events": "auto",
    "video": True,
    "window_ms": 10.0,
    "fps": 30,
}


def clean(values: Mapping[str, Any]) -> Dict[str, Any]:
    """The settings, each checked and in range; a bad one is its default."""
    out = dict(DEFAULTS)
    for key in ("record_signal", "auto_split", "video"):
        if key in values:
            out[key] = bool(values[key])
    if values.get("signal") in ("pulse", "gate"):
        out["signal"] = values["signal"]
    if values.get("starts_on") in ("rising", "falling"):
        out["starts_on"] = values["starts_on"]
    if values.get("events") in ("auto", "raw", "npz", "none"):
        out["events"] = values["events"]
    for key, low, high in (("debounce_ms", 0.0, 1000.0),
                           ("min_layer_s", 0.0, 3600.0),
                           ("window_ms", 0.1, 1000.0),
                           ("fps", 1, 240)):
        try:
            number = float(values.get(key, out[key]))
        except (TypeError, ValueError):
            continue
        if number != number:                              # NaN
            continue
        number = max(low, min(high, number))
        out[key] = int(number) if key == "fps" else number
    return out


class Job:
    """One recording being cut: where, from what, how it ended."""

    def __init__(self, path: Path, layer_csv: Optional[Path] = None,
                 folder: Optional[Path] = None) -> None:
        self.path = Path(path)
        self.layer_csv = Path(layer_csv) if layer_csv else None
        self.folder = Path(folder) if folder else None
        self.result: Any = None
        self.error = ""
        self.done = threading.Event()


class EvkLayersPlugin:
    """EVK4 layers (feature plugin, rig scope)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.state = trigger_in.STATE
        self.values: Dict[str, Any] = dict(DEFAULTS)
        self.log_lines: deque = deque(maxlen=LOG_LINES)
        self.logged = 0
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Optional[Job]]" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self.current: Optional[Job] = None
        #: Hooks for a test: the SDK and writers event_layers uses.
        self.split_options: Dict[str, Any] = {}

    # -- life ------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            saved = dict(ctx.settings() or {})
        except Exception:                                 # noqa: BLE001
            saved = {}
        self.values = clean(saved)
        self.state.on = bool(self.values["record_signal"])
        trigger_in.apply_all()

    def deactivate(self) -> None:
        self.state.on = False
        trigger_in.apply_all()
        self._stop.set()
        self._queue.put(None)
        self.ctx = None

    def _say(self, text: str) -> None:
        self.log(text)
        ctx = self.ctx
        if ctx is not None:
            try:
                ctx.say(text)
            except Exception:                             # noqa: BLE001
                pass

    def log(self, text: str) -> None:
        with self._lock:
            self.log_lines.append(str(text))
            self.logged += 1

    def new_lines(self, seen: int) -> Tuple[List[str], int]:
        """The log lines after the first `seen`, and the count now."""
        with self._lock:
            lines, logged = list(self.log_lines), self.logged
        fresh = logged - seen
        return (lines[-fresh:] if fresh > 0 else []), logged

    # -- the settings ------------------------------------------------------
    def set_values(self, values: Mapping[str, Any]) -> List[str]:
        """New settings, kept in the project's settings; Trigger In
        switched on every open EVK4. The cameras' problems, if any."""
        merged = dict(self.values)
        merged.update(values)
        self.values = clean(merged)
        if self.ctx is not None:
            try:
                self.ctx.save_settings(dict(self.values))
            except Exception as exc:                      # noqa: BLE001
                self.log(f"(the settings were not kept: {exc})")
        self.state.on = bool(self.values["record_signal"])
        problems = trigger_in.apply_all()
        for problem in problems:
            self._say(f"EVK4 layers: {problem}")
        return problems

    def settings(self) -> Any:
        v = self.values
        return builtin.event_layers().LayerSettings(
            signal=v["signal"], starts_on=v["starts_on"],
            debounce_us=int(round(float(v["debounce_ms"]) * 1000)),
            min_layer_us=int(round(float(v["min_layer_s"]) * 1e6)))

    def lines(self) -> List[str]:
        """One line per open EVK4: Trigger In and the edges seen."""
        handles = self.ctx.cameras() if self.ctx is not None else {}
        return trigger_in.lines(handles, prophesee._same_camera)

    # -- the runs ------------------------------------------------------------
    def check_start(self, plan: Any) -> str:
        """Never refuses a Start: a camera whose Trigger In could not be
        switched records without layer edges, and the Prophesee plugin
        says so."""
        return ""

    def on_run_started(self, run: api.RunInfo) -> None:
        """Nothing: Trigger In is switched by the camera plugin."""
        return None

    def on_run_finished(self, run: api.RunInfo) -> Optional[Dict[str, Any]]:
        """Each EVK4 run file of the run is queued to be cut (on this
        plugin's own thread: the hook returns at once)."""
        if not (self.values["record_signal"] and self.values["auto_split"]):
            return None
        queued = []
        for name, folder in dict(run.folders).items():
            path = Path(folder) / f"{run.run}{RAW_SUFFIX}"
            if path.is_file():
                self.split(path, settle=True)
                queued.append(name)
        return {"cut_into_layers": queued} if queued else None

    # -- cutting -------------------------------------------------------------
    def split(self, path: Any, layer_csv: Any = None, folder: Any = None,
              settle: bool = False) -> Job:
        """Queue `path` to be cut into layers; the job, done when its
        `done` is set."""
        job = Job(Path(path), layer_csv, folder)
        job.settle = settle                               # type: ignore
        self._queue.put(job)
        self._start_worker()
        return job

    def busy(self) -> bool:
        return self.current is not None or not self._queue.empty()

    def stop(self) -> None:
        """Stop the cut running now (what it finished is kept); the queue
        is emptied."""
        try:
            while True:
                job = self._queue.get_nowait()
                if job is not None:
                    job.error = "not started: stopped"
                    job.done.set()
        except queue.Empty:
            pass
        self._stop.set()

    def _start_worker(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._work, daemon=True,
                                            name="evk-layers")
            self._worker.start()

    def _work(self) -> None:
        while True:
            try:
                job = self._queue.get(timeout=1.0)
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        self._worker = None
                        return
                continue
            if job is None:
                with self._lock:
                    self._worker = None
                return
            self._stop.clear()
            self.current = job
            try:
                self._cut(job)
            except Exception as exc:                      # noqa: BLE001
                job.error = str(exc) or type(exc).__name__
                self._say(f"EVK4 layers: {job.path.name}: {job.error}")
            finally:
                self.current = None
                job.done.set()

    def _settle(self, path: Path) -> None:
        """Wait until the .raw stops growing (or the limit passes)."""
        deadline = time.monotonic() + SETTLE_LIMIT_SECONDS
        last = -1
        while time.monotonic() < deadline and not self._stop.is_set():
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            if size == last:
                return
            last = size
            time.sleep(SETTLE_SECONDS)

    def _cut(self, job: Job) -> None:
        if getattr(job, "settle", False):
            self._settle(job.path)
        layers = builtin.event_layers()
        v = self.values
        self._say(f"EVK4 layers: cutting {job.path.name}…")
        job.result = layers.split_recording(
            job.path, self.settings(), layer_csv=job.layer_csv,
            folder=job.folder, events=v["events"], video=v["video"],
            window_ms=v["window_ms"], fps=v["fps"],
            stop=self._stop.is_set, log=self.log, **self.split_options)
        self._say(f"EVK4 layers: {job.path.name}: "
                  f"{job.result.summary()}")

    # -- its window ----------------------------------------------------------
    def capture_folder(self) -> Optional[Path]:
        ctx = self.ctx
        if ctx is None:
            return None
        try:
            folder = ctx.capture_folder(ctx.active_camera())
        except Exception:                                 # noqa: BLE001
            folder = None
        return Path(folder) if folder else None

    def latest_raw(self) -> Optional[Path]:
        """The newest `<run>_events.raw` under the capture folder."""
        base = self.capture_folder()
        if base is None or not base.is_dir():
            return None
        best: Optional[Tuple[float, Path]] = None
        for root, dirs, files in os.walk(base):
            if len(Path(root).relative_to(base).parts) >= 3:
                dirs[:] = []
            dirs[:] = [d for d in dirs if not d.endswith(("_layers",
                                                          "_analysis"))]
            for name in files:
                if name.endswith(RAW_SUFFIX):
                    path = Path(root) / name
                    try:
                        when = path.stat().st_mtime
                    except OSError:
                        continue
                    if best is None or when > best[0]:
                        best = (when, path)
        return best[1] if best else None

    def panel(self, parent: Any = None) -> Any:
        from .panel import EvkLayersPanel
        return EvkLayersPanel(self, parent)
