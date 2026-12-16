"""
typhon.cxp_layers — CXP pulse layers (Andy, 16 December 2026: "Add this as
a plugin", his script cxp_db15_io_exemplar.py).

WHAT THE SCRIPT DID
A Basler CoaXPress camera on a Basler CXP frame grabber, free-running at a
set frame rate. A pulse cable into the grabber's DB15 I/O (FrontGPI2):
pulse 1 starts saving frames into <root>/Layer0000/frame_000000.png …,
pulse 2 stops, pulse 3 starts Layer0001, and so on. The grabber's own
pulse counter (TriggerInStatisticsPulseCount) is read in a loop, so no
pulse is missed; a debounce on the grabber (200 ms) and a cooldown in
software (1.5 s) keep one pulse from counting twice.

WHAT THIS PLUGIN DOES (the same, inside Typhon)
A window (the toolbar's "CXP pulse layers" button): the camera, the save
folder, the grabber input, debounce, cooldown, the most frames a second to
save, PNG or TIFF, then Arm. While armed:
  * the grabber is set as the script set it (core.Grabber.configure); each
    node's old value is put back at Disarm;
  * a poll thread reads the grabber's pulse count every POLL_S and toggles
    start / stop (core.Toggle), with the cooldown;
  * the camera's live frames reach the plugin through the frame tap
    (typhon_plugins/homography/tap.py, watch()) — the very frames Typhon
    shows, not copied — and those of an open layer are queued for the
    writer thread (core.LayerWriter), at most max_fps a second;
  * each layer's row goes into <root>/layers.csv as it stops.
"Pulse now" does what a pulse does, for trying it without the cable (and
the only way on a camera with no CXP grabber, the simulated one).

TYPHON RUNS THE CAMERA. The script set the camera free-running
(TriggerMode Off) at its frame rate; here Typhon's own settings do
(Triggered: Off, Frame rate): this plugin never changes the camera, only
the grabber's trigger input. It saves whether or not Typhon is recording.
A layer still open at Disarm (or when the plugin is switched off) is
stopped and its row written.

OPTIONAL, PLUGIN ONLY
Built in, off in a new project (OPTIONAL_BUILTINS): tick "CXP pulse
layers" in Plugins…. No Typhon core change: the grabber is reached through
the node map of the camera Typhon holds open, the frames through the tap.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Mapping, Optional, Tuple

import typhon_plugin_api as api

from ..homography import tap
from . import core

PLUGIN_ID = "typhon.cxp_layers"
LOG_LINES = 300


def _same_camera(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    if a is b or a == b:
        return True
    key_a = (getattr(a, "backend", None),
             getattr(a, "key", None) or getattr(a, "serial", None))
    key_b = (getattr(b, "backend", None),
             getattr(b, "key", None) or getattr(b, "serial", None))
    return key_a[1] is not None and key_a == key_b


class CxpLayersPlugin:
    """CXP pulse layers (feature plugin, rig scope)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.values: Dict[str, Any] = dict(core.DEFAULTS)
        self._log: Deque[Tuple[int, str]] = deque(maxlen=LOG_LINES)
        self._said = 0
        self._lock = threading.RLock()
        self.armed = False
        self.camera = ""
        self.grabber: Optional[core.Grabber] = None
        self.toggle: Optional[core.Toggle] = None
        self.writer: Optional[core.LayerWriter] = None
        self._tap: Optional[tap.Tap] = None
        self._stop = threading.Event()
        self._poll: Optional[threading.Thread] = None
        self.hw_count: Optional[int] = None
        self.failed = ""

    # -- life ----------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            saved = dict(ctx.settings() or {})
        except Exception:                                 # noqa: BLE001
            saved = {}
        self.values = core.clean(saved)

    def deactivate(self) -> None:
        self.disarm()
        self.ctx = None

    # -- the log -------------------------------------------------------------
    def log(self, text: str) -> None:
        with self._lock:
            self._said += 1
            self._log.append((self._said,
                              time.strftime("%H:%M:%S ") + text))

    def new_lines(self, seen: int) -> Tuple[List[str], int]:
        with self._lock:
            lines = [t for n, t in self._log if n > seen]
            return lines, self._said

    # -- settings ------------------------------------------------------------
    def set_values(self, values: Mapping[str, Any]) -> None:
        merged = dict(self.values)
        merged.update(values)
        self.values = core.clean(merged)
        if self.ctx is not None:
            try:
                self.ctx.save_settings(dict(self.values))
            except Exception:                             # noqa: BLE001
                pass

    # -- cameras -------------------------------------------------------------
    def cameras(self) -> List[str]:
        """The rig's connected cameras that are tapped (Basler, simulated),
        by slot name."""
        if self.ctx is None:
            return []
        try:
            handles = dict(self.ctx.cameras())
        except Exception:                                 # noqa: BLE001
            return []
        return [name for name, h in handles.items()
                if getattr(h, "connected", False)
                and self.tap_for(name) is not None]

    def tap_for(self, camera: str) -> Optional[tap.Tap]:
        if self.ctx is None:
            return None
        handle = dict(self.ctx.cameras()).get(camera)
        info = getattr(handle, "info", None)
        # The newest tap first: a camera connected again is tapped again,
        # and its old device may linger until it is collected.
        for t in reversed(tap.taps()):
            if _same_camera(t.info, info) or _same_camera(
                    getattr(t.device, "info", None), info):
                return t
        return None

    def grabber_for(self, camera: str) -> Optional[core.Grabber]:
        t = self.tap_for(camera)
        return core.grabber_of(t.device) if t is not None else None

    # -- arm / disarm --------------------------------------------------------
    def problem(self, camera: str) -> str:
        """Why Arm would be refused, or ""."""
        if self.ctx is None:
            return "The plugin is off."
        if not camera:
            return "Connect a Basler camera in Typhon first."
        if self.tap_for(camera) is None:
            return (f"{camera} is not a camera this plugin can see (a "
                    f"Basler or the simulated camera, connected).")
        if not str(self.values.get("folder") or "").strip():
            return "Choose the folder the layers are saved in."
        return ""

    def arm(self, camera: Optional[str] = None) -> str:
        """Start watching pulses for `camera` (the chosen one); "" when
        armed, else why not."""
        camera = camera or self.values.get("camera") or ""
        if not camera:
            names = self.cameras()
            camera = names[0] if names else ""
        why = self.problem(camera)
        if why:
            return why
        self.disarm()
        v = self.values
        root = Path(str(v["folder"])).expanduser()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return f"Cannot make {root}: {exc}"
        self.set_values({"camera": camera})
        grabber = self.grabber_for(camera)
        first = 0
        if grabber is not None:
            self.log("Configuring the CXP frame grabber…")
            try:
                for line in grabber.configure(v["input"], v["debounce_ms"],
                                              v["area_trigger"]):
                    self.log("  " + line)
                first = grabber.count()
            except Exception as exc:                      # noqa: BLE001
                self.log(f"[error] {exc}")
                return str(exc)
        else:
            self.log(f"[warn] {camera} has no CXP frame grabber pulse "
                     f"counter: only Pulse now starts and stops layers.")
        self.camera, self.grabber = camera, grabber
        self.hw_count = first if grabber is not None else None
        self.toggle = core.Toggle(v["cooldown_s"], first)
        self.writer = core.LayerWriter(root, v["max_fps"], v["format"],
                                       say=self.log)
        self._tap = self.tap_for(camera)
        tap.watch(self._frame)
        self._stop.clear()
        if grabber is not None:
            self._poll = threading.Thread(target=self._watch, daemon=True,
                                          name="cxp-layers-pulses")
            self._poll.start()
        self.armed = True
        self.failed = ""
        nxt = self.writer.next_index
        self.log(f"Armed on {camera}. Saving root: {root}")
        self.log(f"Pulse 1 -> START Layer{nxt:04d}, Pulse 2 -> STOP, "
                 f"Pulse 3 -> START Layer{nxt + 1:04d} …")
        return ""

    def disarm(self) -> None:
        if not self.armed and self.writer is None:
            return
        self._stop.set()
        poll, self._poll = self._poll, None
        if poll is not None and poll is not threading.current_thread():
            poll.join(timeout=2.0)
        tap.unwatch(self._frame)
        self._tap = None
        writer, self.writer = self.writer, None
        if writer is not None:
            toggle = self.toggle
            writer.stop(toggle.actions if toggle else 0, self.hw_count)
            writer.close()
            self.log(f"Done. Total frames saved: {writer.total_saved}")
        grabber, self.grabber = self.grabber, None
        if grabber is not None:
            for line in grabber.restore():
                self.log("  " + line)
        self.armed = False

    # -- pulses --------------------------------------------------------------
    def _watch(self) -> None:
        grabber = self.grabber
        while not self._stop.is_set() and grabber is not None:
            try:
                count = grabber.count()
                self.hw_count = count
                action = self.toggle.seen(count, time.monotonic()) \
                    if self.toggle else None
                if action:
                    self._act(action, "pulse")
            except Exception as exc:                      # noqa: BLE001
                if not self.failed:
                    self.log(f"[error] reading the pulse count: {exc}")
                self.failed = str(exc)
            self._stop.wait(core.POLL_S)

    def pulse_now(self) -> Optional[str]:
        """What a pulse does, from the window (cooldown included)."""
        if not self.armed or self.toggle is None:
            return None
        action = self.toggle.pulse(time.monotonic())
        if action:
            self._act(action, "Pulse now")
        return action

    def _act(self, action: str, how: str) -> None:
        writer, toggle = self.writer, self.toggle
        if writer is None or toggle is None:
            return
        hw = "" if self.hw_count is None else f" | hw_pulses={self.hw_count}"
        if action == "start":
            layer = writer.start(toggle.actions, self.hw_count, how)
            self.log(f"[PULSE #{toggle.actions}{hw}] START -> "
                     f"{layer.folder}")
        else:
            self.log(f"[PULSE #{toggle.actions}{hw}] STOP")
            writer.stop(toggle.actions, self.hw_count)

    # -- frames (grab thread) ------------------------------------------------
    def _frame(self, t: Any, frame: Any) -> None:
        if t is self._tap and self.writer is not None:
            self.writer.offer(frame)

    # -- the window ----------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        writer, toggle = self.writer, self.toggle
        layer = writer.layer if writer is not None else None
        return {
            "armed": self.armed,
            "camera": self.camera,
            "grabber": self.grabber is not None,
            "hw_pulses": self.hw_count,
            "pulses_used": toggle.actions if toggle else 0,
            "pulses_ignored": toggle.ignored if toggle else 0,
            "layer": layer.folder.name if layer else "",
            "layer_saved": layer.saved if layer else 0,
            "layer_dropped": layer.dropped if layer else 0,
            "total_saved": writer.total_saved if writer else 0,
            "waiting": writer.pending() if writer else 0,
            "next_layer": writer.next_index if writer else None,
        }

    def panel(self, parent: Any = None) -> Any:
        from .panel import CxpLayersPanel
        return CxpLayersPanel(self, parent)
