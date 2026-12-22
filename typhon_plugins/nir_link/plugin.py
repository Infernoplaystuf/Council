"""
typhon.nir_link — NIR trigger helper (Andy, 17 December 2026): link the
triggers of the rig's cameras to a NIR camera. A trigger of one camera
starts the NIR camera's acquisition window, a trigger of another (or the
same) camera stops it; every NIR frame in between is added into a max and
a sum, saved when the window closes. With the same camera for start and
stop each of its triggers toggles the window (X starts, O stops:
XOXOXO). The other cameras' triggers stay ordinary triggers: those cameras
save what they would without this plugin.

OPTIONAL
Built in, off in a new project (council_core/plugin_host.OPTIONAL_BUILTINS):
tick "NIR trigger helper" in Plugins… and its button opens its window.

PLUGIN-ONLY (Andy, 24 November 2026: new Typhon features are plugins)
It sees every triggered camera's books through Triggering's gate wrappers
(typhon_plugins/trigger/gate_wraps.py): a source camera's books are only
read (their trigger count, core.Watch), never changed; a NIR camera's gate
is Buffer and pick's BufferGate (core.NirGate), which returns what the
books' own tag returns, so the run saves exactly what it would have.
Typhon's core is touched only to list the plugin as built-in and optional.

THE NIR CAMERA keeps streaming in a triggered run ("Triggered: snapshot"
from Software is the usual choice: nothing else of it is saved). Its
stream is never started or stopped: the window is which of its frames go
into the max and sum. Each window: <camera folder>/<run>_nir/window_0001/
with max.png, sum.tif (32-bit) and sum_preview.png (and every frame, if
ticked), plus a row of <run>_nir/windows.csv naming the trigger that
started and the one that stopped it.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Mapping, Optional

import typhon_plugin_api as api

from . import core
from ..buffer_pick import core as bp
from ..trigger import gate_wraps

PLUGIN_ID = "typhon.nir_link"
LOG_LINES = 300
#: Seconds "after a stop" windows are finished on time by this ticker.
TICK_S = 0.1


class NirLinkPlugin:
    """NIR trigger helper (feature plugin, rig scope, a window, run
    hooks)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.settings = core.NirSettings()
        self.saver = bp.Saver()
        self.log: Deque[str] = deque(maxlen=LOG_LINES)
        self._lock = threading.Lock()
        self.run = ""
        #: this run's NIR gates, by camera
        self.gates: Dict[str, core.NirGate] = {}
        #: this run's links (the settings it started with)
        self.links: List[core.Link] = []
        #: the open window's number per NIR camera (absent or 0: shut)
        self.open: Dict[str, int] = {}
        #: windows started per NIR camera this run
        self.windows: Dict[str, int] = {}
        #: triggers seen per source camera, and ones that did nothing
        self.triggers: Dict[str, int] = {}
        self.ignored = 0
        self.watch: Optional[core.Watch] = None
        self.active = False
        self.last_said = ""
        self._tick_stop = threading.Event()
        #: Its windows' panels, told of settings a set-up changed.
        self._panels: List[Any] = []
        self._ticker: Optional[threading.Thread] = None

    # -- life ---------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            self.settings = core.NirSettings.from_values(ctx.settings())
        except Exception:                                 # noqa: BLE001
            self.settings = core.NirSettings()
        gate_wraps.register(PLUGIN_ID, self.wrap)

    def deactivate(self) -> None:
        gate_wraps.unregister(PLUGIN_ID)
        self._end_run("the plugin was switched off")
        self.ctx = None

    # -- settings -----------------------------------------------------------
    def update_settings(self, values: Dict[str, Any]) -> str:
        """New settings from the window, kept in the project. What went
        wrong, or "". A run in progress keeps the ones it started with."""
        merged = self.settings.values()
        merged.update(values)
        self.settings = core.NirSettings.from_values(merged)
        if self.ctx is None:
            return ""
        try:
            self.ctx.save_settings(self.settings.values())
        except Exception as exc:                          # noqa: BLE001
            return str(exc)
        return ""

    def settings_changed(self, values: Mapping[str, Any]) -> None:
        """Its settings, changed in the project by a set-up (plugin API
        1.3): used from the next run, and shown in its window."""
        self.settings = core.NirSettings.from_values(dict(values))
        for panel in list(self._panels):
            try:
                panel.show_settings(self.settings)
            except RuntimeError:                  # its window was closed
                self._panels.remove(panel)

    def frame_cameras(self) -> List[str]:
        """The rig's frame camera slots now (cam1, cam2 ...). Event cameras
        (an EVK4) have no triggered run's books."""
        if self.ctx is None:
            return []
        try:
            handles = dict(self.ctx.cameras())
        except Exception:                                 # noqa: BLE001
            return []
        return [name for name, h in handles.items()
                if getattr(h, "kind", "frame") != "event"
                and getattr(h, "connected", True)]

    # -- the gate (Triggering's gate_wraps) ------------------------------------
    def wrap(self, camera: str, books: Any, run: str, folder: Any,
             rate: float) -> Any:
        """A source camera's books are watched (returned unchanged); a NIR
        camera's gate is a NirGate around them."""
        s = self.settings
        if not s.enabled or s.problem():
            return books
        camera = str(camera)
        with self._lock:
            if run != self.run:
                self._new_run(run)
            if camera in s.sources():
                if self.watch is None:
                    self.watch = core.Watch(self._trigger)
                self.watch.add(camera, books)
        if camera not in s.nir_cameras():
            return books
        made = core.NirGate(camera, books, run, folder, s.pick_settings(),
                            self.saver)
        with self._lock:
            self.gates[camera] = made
        return made

    def _new_run(self, run: str) -> None:
        """Under the lock: this run's state, fresh."""
        old = self.watch
        if old is not None:
            old.stop()
        self.run = str(run)
        self.gates = {}
        self.links = self.settings.link_list()
        self.open = {}
        self.windows = {}
        self.triggers = {}
        self.ignored = 0
        self.watch = None

    # -- a trigger of a watched camera ----------------------------------------
    def _trigger(self, camera: str, number: int, t: float) -> None:
        """The Watch's thread: trigger `number` of `camera` came at `t`."""
        with self._lock:
            self.triggers[camera] = self.triggers.get(camera, 0) + 1
            links = list(self.links)
        word = f"{camera} trigger {number}"
        did: List[str] = []
        for link in links:
            if camera not in (link.start, link.stop):
                continue
            is_open = bool(self.open.get(link.nir))
            what = core.action(link, camera, is_open)
            if what == core.OPEN:
                n = self.open_window(link.nir, word, t)
                if n:
                    did.append(f"{link.nir} window {n} started")
            elif what == core.CLOSE:
                n = self.close_window(link.nir, word, t)
                if n:
                    did.append(f"{link.nir} window {n} stopped")
            else:
                with self._lock:
                    self.ignored += 1
                did.append(f"{link.nir} {'already open' if is_open else 'not open'}: "
                           f"nothing to do")
        if did:
            self.log.append(f"{time.strftime('%H:%M:%S')}  {word} -> "
                            f"{'; '.join(did)}")

    def open_window(self, nir: str, message: str,
                    t: Optional[float] = None) -> int:
        """A window opened on `nir`. Its number (0: no gate for it this
        run, or one is open already)."""
        t = time.perf_counter() if t is None else t
        with self._lock:
            gate = self.gates.get(nir)
            if gate is None or gate.closed or self.open.get(nir):
                return 0
            number = self.windows.get(nir, 0) + 1
            self.windows[nir] = number
            self.open[nir] = number
        gate.open_window(number, message, t)
        return number

    def close_window(self, nir: str, message: str,
                     t: Optional[float] = None) -> int:
        """`nir`'s open window stopped. Its number (0: none was open)."""
        t = time.perf_counter() if t is None else t
        with self._lock:
            number = self.open.pop(nir, 0)
            gate = self.gates.get(nir)
        if not number or gate is None:
            return 0
        gate.close_window(message, t)
        return number

    def window_now(self, start: bool) -> str:
        """The window's Start now / Stop now: every NIR camera of the
        run."""
        if not self.active:
            return self._said("no run is linked: start a triggered run with "
                              "\"Use in runs\" ticked")
        word = "(Start now)" if start else "(Stop now)"
        with self._lock:
            nirs = list(self.gates)
        did = []
        for nir in nirs:
            n = (self.open_window(nir, word) if start
                 else self.close_window(nir, word))
            if n:
                did.append(f"{nir} window {n} {'started' if start else 'stopped'}")
        if not did:
            return self._said("every window is open already" if start
                              else "no window is open")
        text = "; ".join(did)
        self.log.append(f"{time.strftime('%H:%M:%S')}  {word} -> {text}")
        return self._said(text)

    # -- run hooks --------------------------------------------------------------
    def check_start(self, plan: Any) -> str:
        """Refuse a Start the links cannot serve: no link, a linked camera
        not in the run, an event camera, or one not triggered."""
        s = self.settings
        if not s.enabled:
            return ""
        why = s.problem()
        if why:
            return f"NIR trigger helper: {why}"
        cameras = dict(getattr(plan, "cameras", {}) or {})
        for link in s.link_list():
            for name, role in ((link.nir, "NIR camera"),
                               (link.start, "start camera"),
                               (link.stop, "stop camera")):
                cam = cameras.get(name)
                if cam is None:
                    return (f"NIR trigger helper: {name} ({role} of a link) "
                            f"is not in this run: connect it, or change the "
                            f"link")
                if getattr(cam, "kind", "frame") == "event":
                    return (f"NIR trigger helper: {name} is an event camera; "
                            f"links take frame cameras only")
                mode = str(dict(getattr(cam, "capture", {}) or {}).get(
                    "mode", api.MODE_CONTINUOUS))
                if mode == api.MODE_CONTINUOUS:
                    if role == "NIR camera":
                        return (f"NIR trigger helper: the NIR camera {name} "
                                f"is on Continuous. In Triggering set it to "
                                f"\"Triggered: snapshot\" from Software (it "
                                f"keeps streaming; only its windows are "
                                f"saved)")
                    return (f"NIR trigger helper: {name} ({role}) is on "
                            f"Continuous, so it makes no triggers. In "
                            f"Triggering give it a trigger (Software, Timer, "
                            f"PLC, a line ...)")
        return ""

    def on_run_started(self, run: api.RunInfo) -> None:
        if not self.settings.enabled:
            return
        with self._lock:
            if run.run != self.run:
                self._new_run(run.run)
            watch = self.watch
            gates = list(self.gates)
        if not gates and watch is None:
            return
        self.active = True
        self.log.append(f"(run {run.run}: {self.settings.words()})")
        if watch is not None:
            watch.start()
        self._tick_stop.clear()
        self._ticker = threading.Thread(target=self._tick, daemon=True,
                                        name="nir-link-tick")
        self._ticker.start()

    def _tick(self) -> None:
        """Windows with seconds after their stop finish on time."""
        while not self._tick_stop.wait(TICK_S):
            with self._lock:
                gates = list(self.gates.values())
            for gate in gates:
                if not gate.closed:
                    gate.expire()

    def on_run_finished(self, run: api.RunInfo) -> Optional[Dict[str, Any]]:
        with self._lock:
            ours = run.run == self.run and (bool(self.gates) or
                                            self.watch is not None)
        if not ours:
            self._end_run("the run ended")
            return None
        watch = self.watch
        if watch is not None:
            watch.poll()            # a trigger of the last millisecond
        with self._lock:
            gates = dict(self.gates)
            windows = dict(self.windows)
            open_at_end = {k: v for k, v in self.open.items() if v}
            triggers = dict(self.triggers)
            ignored = self.ignored
        cut = self._end_run("the run ended")
        out: Dict[str, Any] = {
            "settings": self.settings.values(),
            "links": [l.text() for l in self.links],
            "windows": windows,
            "triggers_seen": triggers,
            "triggers_that_did_nothing": ignored,
            "open_at_end": open_at_end,
            "cut_short": cut,
            "watch_error": getattr(watch, "error", "") if watch else "",
            "folders": {c: str(g.picked_folder() or "")
                        for c, g in gates.items()},
            "still_saving": self.saver.pending,
        }
        total = sum(windows.values())
        words = f"NIR trigger helper: {total} window(s) in {run.run}"
        if open_at_end:
            words += (f", {', '.join(open_at_end)} had no stop: closed by "
                      f"the end of the run")
        if self.saver.pending:
            words += f"; still saving {self.saver.pending}"
        out["words"] = words
        self._said(words)
        return out

    def _end_run(self, why: str) -> int:
        self._tick_stop.set()
        self.active = False
        with self._lock:
            watch, self.watch = self.watch, None
            gates = list(self.gates.values())
            self.open = {}
        if watch is not None:
            watch.stop()
        return sum(g.close(why) for g in gates if not g.closed)

    # -- the window -------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        """What the window shows, read twice a second."""
        with self._lock:
            return {"running": self.active, "run": self.run,
                    "windows": dict(self.windows),
                    "open": {k: v for k, v in self.open.items() if v},
                    "triggers": dict(self.triggers),
                    "ignored": self.ignored,
                    "saved": self.saver.saved,
                    "pending": self.saver.pending,
                    "failed": self.saver.failed,
                    "last_error": self.saver.last_error,
                    "rows": list(self.saver.rows)[-5:]}

    def _said(self, text: str) -> str:
        self.last_said = text
        if self.ctx is not None:
            try:
                self.ctx.say(text)
            except Exception:                             # noqa: BLE001
                pass
        return text

    def panel(self, parent: Any = None) -> Any:
        from .panel import NirLinkPanel
        made = NirLinkPanel(self, parent)
        self._panels.append(made)
        return made
