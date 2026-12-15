"""
typhon.prophesee — Prophesee event cameras: finds, opens and describes
Prophesee event cameras (EVK4) through OpenEB (docs/typhon_plugins_design.md
2.3).

STAGE P2: AN ADAPTER over code that stays where it is until stage P7 —
council_core/cameras.py (EvkBackend, EvkDevice, identify),
council_core/camera_settings.py (EvkSettings and the display settings,
which the device hands out) and council_core/event_playback.py (the raw
view) — reached through typhon_plugin_api.builtin, so the plugin imports
only typhon_plugin_api (design 7.2).

THE RAW VIEW IS ITS REVIEW SOURCE (design 2.4 item 13, 3.7)
An EVK4's run records every event the sensor sent in `<run>_events.raw`
beside the PNGs, and the slider's PNG / Raw button shows it. That view is
this plugin's `review_source()`: the run file's name, the button's word, and
how it is opened (event_playback.open_raw: one pass, nothing written beside
the file). The slider's live end stays Typhon's.

ITS SET-UP (stage P2 row 4; design 2.3, 2.4 item 15)
The Prophesee family's check box in a "Typhon (plugins)" project's set-up
wizard: the Metavision SDK or OpenEB, the Python versions its bindings are
built for, the EVK4's USB driver, and checks that the SDK imports and finds
a camera (council_core/camera_setup.py's EVK guide and checks, which do not
move). It has no scan page.

THE SETTINGS LOG (Andy, 9 December 2026)
Every camera this plugin opens is watched (settings_log.Watch): while a
run records, `<run>_evk_settings_log.csv` beside `<run>_events.raw` holds
every setting at Start, each change with its old and new value, the PC's
time, the seconds into the run and into the .raw, and every setting at
Stop. Its run hooks (manifest "run_hooks") open and close it; nothing in
Typhon's core changed for it.

THE DENSITY VIEW AND THE EVENT RATE (Andy, 10 December 2026)
Each EVK4 it opens gets a view (view.py): with Density on, each pixel of
the live picture is as bright as its event count, on a fixed scale, so a
bias change shows; and its events per window and kev/s are kept. The
switch and the numbers are in the optional "EVK4 view" plugin's window
(typhon_plugins/evk_view: a camera plugin may not import Qt). The camera check
(evk_check.py: `python -m typhon_plugins.prophesee.evk_check`, or
check_evk.bat in an exported app) tells whether each setting reaches the
camera, by the event rate before and after it.

THE LAYER SIGNAL (Andy, 14 December 2026)
Each EVK4 it opens is followed by layers.py: with "Record the layer
signal" ticked in the optional "EVK4 layers" plugin's window
(typhon_plugins/evk_layers), its Trigger In is switched on, so the edges of
a layer signal are recorded in the .raw, and counted live. Switched again
at each Start, and its state and edge count go in the run's end record.
"""
from __future__ import annotations

import weakref
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

import typhon_plugin_api as api
from typhon_plugin_api import builtin

from . import layers, settings_log, view

#: The settings groups an EVK4 describes (EvkSettings).
GROUPS = ("Biases", "Event rate controller", "Anti-flicker",
          "Event trail filter", "Event rate activity filter", "Display",
          "Status", "Camera")

#: The run file the raw view shows: what Start records beside the PNGs
#: (frame_camera.start, Device.start_raw).
RAW_SUFFIX = "_events.raw"


def open_raw(path: Any, window_us: int, **extra: Any) -> Any:
    """A recorded .raw for the slider (event_playback.open_raw)."""
    return builtin.open_raw(path, window_us=window_us, **extra)


#: The raw view, as the slider takes it.
RAW_VIEW = api.ReviewSource(name="raw", label="Raw", suffix=RAW_SUFFIX,
                            open=open_raw, opens_while_recording=False)


def _same_camera(a: Any, b: Any) -> bool:
    """The same camera: the same object, or the same backend and key (the
    open camera's info gains its model, which the slot's may not have)."""
    if a is None or b is None:
        return False
    if a is b or a == b:
        return True
    key_a = (getattr(a, "backend", None), getattr(a, "key", None)
             or getattr(a, "serial", None))
    key_b = (getattr(b, "backend", None), getattr(b, "key", None)
             or getattr(b, "serial", None))
    return key_a[1] is not None and key_a == key_b


class PropheseePlugin:
    """Prophesee event cameras (camera plugin)."""

    #: Its cameras' backend name, as presets key them (design 3.3).
    backend = "prophesee"

    #: The SDK module to use instead of metavision_hal (a test's fake HAL);
    #: None is metavision_hal itself, imported on first use.
    sdk: Any = None

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        #: Every camera opened, watched for the settings log (weakly: a
        #: closed and dropped camera is forgotten).
        self._watches: "weakref.WeakKeyDictionary[Any, settings_log.Watch]" \
            = weakref.WeakKeyDictionary()
        #: The run's logs: run name -> [Watch].
        self._logging: Dict[str, List[settings_log.Watch]] = {}
        #: The run's layer signal: camera slot -> (its Trigger In, the
        #: edges it had seen at Start).
        self._layer_edges: Dict[str, Tuple[Any, int]] = {}

    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx

    def deactivate(self) -> None:
        for run in list(self._logging):
            self._stop_logs(run)
        self.ctx = None

    def _backend(self) -> Any:
        return builtin.EvkBackend(self.sdk)

    # -- the camera plugin (design 3.3) ------------------------------------
    def available(self) -> Tuple[bool, str]:
        backend = self._backend()
        ok = bool(backend.available())
        return ok, "" if ok else backend.install_hint

    def discover(self) -> List[Any]:
        return self._backend().discover()

    def open(self, info: Any) -> Any:
        if getattr(info, "backend", "") != self.backend:
            raise api.CameraError(f"{getattr(info, 'label', info)} is not a "
                                  f"Prophesee camera")
        device = self._backend().open(info)
        self.watch(device)
        try:
            view.View(device).attach()
        except Exception:                                 # noqa: BLE001
            pass                    # the usual picture: never in the way
        layers.follow(device)       # Trigger In: never in the way either
        return device

    # -- the settings log (settings_log) -------------------------------------
    def _say(self, text: str) -> None:
        ctx = self.ctx
        if ctx is not None:
            try:
                ctx.say(text)
            except Exception:                             # noqa: BLE001
                pass

    def watch(self, device: Any) -> Optional[settings_log.Watch]:
        """Watch `device` for the settings log. A camera that cannot be
        watched is still used: the log is never in the way of a camera."""
        try:
            made = settings_log.Watch(device, self._say).attach()
        except Exception as exc:                          # noqa: BLE001
            self._say(f"EVK4 settings log: cannot follow this camera's "
                      f"settings ({type(exc).__name__}: {exc}); it records "
                      f"without a settings log")
            return None
        try:
            self._watches[device] = made
        except TypeError:
            return None
        return made

    def _devices_by_camera(self, names: Any) -> Dict[str, settings_log.Watch]:
        """The watched cameras among the run's camera slots `names`."""
        ctx = self.ctx
        handles = ctx.cameras() if ctx is not None else {}
        out: Dict[str, settings_log.Watch] = {}
        for name in names:
            handle = handles.get(name)
            info = getattr(handle, "info", None)
            if info is None:
                continue
            for device, made in list(self._watches.items()):
                if _same_camera(getattr(device, "info", None), info):
                    out[name] = made
                    break
        return out

    def on_run_started(self, run: Any) -> None:
        """A run records: each EVK4 of it starts its settings log."""
        if self.ctx is None:
            return
        started: List[settings_log.Watch] = []
        for name, made in self._devices_by_camera(run.folders).items():
            folder = run.folders[name]
            try:
                handle = self.ctx.create_file(
                    folder, f"{run.run}{settings_log.SUFFIX}")
            except Exception as exc:                      # noqa: BLE001
                self._say(f"EVK4 settings log: not written for {name} "
                          f"({exc})")
                continue
            made.start(handle, run.started)
            started.append(made)
        if started:
            self._logging[run.run] = started
        self._start_layer_signal(run)

    def _start_layer_signal(self, run: Any) -> None:
        """Trigger In as the layers window says, on each EVK4 of the run;
        its edges counted from here."""
        if not layers.STATE.on:
            return
        self._layer_edges = {}
        handles = self.ctx.cameras() if self.ctx is not None else {}
        for device, watch in list(layers.WATCHES.items()):
            name = next((slot for slot, handle in dict(handles).items()
                         if slot in run.folders and _same_camera(
                             getattr(device, "info", None),
                             getattr(handle, "info", None))), None)
            if name is None:
                continue
            if not watch.apply():
                self._say(f"EVK4 layer signal ({name}): "
                          f"{watch.problem or 'Trigger In is not on'}; the "
                          f"run records without layer edges")
            self._layer_edges[name] = (watch, watch.edges)

    def on_run_finished(self, run: Any) -> Optional[Dict[str, Any]]:
        """The run has stopped: every setting again, the logs closed; the
        layer signal's state in the end record."""
        self._stop_logs(run.run)
        seen, self._layer_edges = self._layer_edges, {}
        if not seen:
            return None
        return {"layer_signal": {
            name: {"trigger_in": watch.enabled,
                   "edges": max(0, watch.edges - before)}
            for name, (watch, before) in seen.items()}}

    def _stop_logs(self, run: str) -> None:
        for made in self._logging.pop(run, []):
            try:
                made.stop()
            except Exception:                             # noqa: BLE001
                pass

    def capabilities(self, device: Any) -> FrozenSet[str]:
        """What the opened camera says of itself: an event stream drawn as
        windows, its area set live, its own .raw — and never restartable
        on one connection (EvkDevice.restartable). Trigger In, sync and the
        event stream for velocity come later (design 3.4, 11)."""
        return frozenset(api.device_capabilities(device))

    def facet(self, device: Any, name: str) -> Any:
        """None until the facets arrive (stage P3; the event stream with
        velocity)."""
        return None

    def categories(self) -> api.CategoryHints:
        return builtin.hints_for(GROUPS)

    def record_fields(self, device: Any) -> Dict[str, Any]:
        """Nothing beyond today's camera record; wired at stage P3 (the
        sync role and Trigger In state come with multi-camera M2)."""
        return {}

    def review_source(self) -> Optional[api.ReviewSource]:
        return RAW_VIEW

    # -- its set-up (CameraSetup; design 2.4 item 15) ----------------------
    @property
    def setup_label(self) -> str:
        return builtin.setup_label(self.backend)

    def setup_guide(self, python: str) -> api.Guide:
        """The Metavision SDK (installer or OpenEB), the Python versions its
        bindings import under, the EVK4's USB driver, a USB 3 port."""
        return builtin.setup_guide(self.backend, python=python)

    def setup_checks(self) -> api.Readiness:
        """metavision_hal importable, a camera found."""
        return builtin.setup_check(self.backend, evk_sdk=self.sdk)
