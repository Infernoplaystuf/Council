"""
typhon.homography — Basler homography (Andy, 14 December 2026: "The viewer
should show the homography corrected image but saves the raw images. The
homography array should be kept and assigned to a build and then later
applied to the images in dream3d").

WHAT IT DOES
  * CALIBRATE each camera from a dot grid of known spacing (rows, columns,
    centre-to-centre mm): found by itself in a live frame or a saved
    picture, or from four clicked corner dots when part of the grid is
    hidden. A homography JSON made elsewhere (the event analysis's
    "Create Homography" tab, for an EVK4) can be loaded instead. Kept per
    camera in the plugin's data folder of the project.
  * SHOW the corrected picture: in its own window (live, per camera), and
    — with "Show corrected in the main view" ticked — in Typhon's main
    live view, its pop-outs and the Multicam tiles, through the
    display-only view stage of council_core/live_display.py. Saving is
    untouched: the frames go to the writers as the camera gave them
    (tap.py hands back the very frame).
  * KEEP IT WITH THE BUILD: at each Start, every calibrated camera's
    homography goes into `<build>/homography/<camera>_homography.json`,
    made for the pictures the run SAVES (its area, Downsample, binning),
    and `<build>/homography/index.csv` says which file each run used
    (council_core.homography.record_for_build). The build is the folder
    holding the run's camera folders (one camera: its own folder). The
    run's end record gets a "homography" block naming the files.
  * DREAM3D: tools/dream3d/TyphonHomography is a DREAM3D-NX Python plugin
    whose filter "Apply Homography (Typhon)" reads that JSON and warps an
    image geometry onto a grid in mm; `python -m council_core.homography
    <camera folder>` does the same to a folder of pictures (TIFF copies).

OPTIONAL, BUILT IN
Off in a new project (OPTIONAL_BUILTINS): tick "Basler homography" in
Plugins…. Its numpy and OpenCV code is council_core/homography.py, reached
through typhon_plugin_api.builtin.homography().

THREADS
The tap's listener only keeps the newest frame (grab thread). One worker
thread per camera makes the corrected picture from it while someone looks
(the window open, or the main view corrected); the window and the view
stage only take the newest picture made — the UI thread never warps.
Finding a grid runs on a thread of its own; the window polls.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import typhon_plugin_api as api
from typhon_plugin_api import builtin

from . import tap

PLUGIN_ID = "typhon.homography"
#: The corrected picture's long side in the window and the main view.
VIEW_SIDE = 1400
#: The worker's rest between pictures (at most ~8 corrected pictures a
#: second, whatever the camera's rate).
WORK_REST_S = 0.12
#: Settings (plain values; the matrices themselves are files in the
#: plugin's data folder, named by "cal_<camera>").
DEFAULTS: Dict[str, Any] = {"rows": 7, "cols": 9, "spacing_mm": 5.0,
                            "dots": "either", "main_view": False}
DOTS = ("either", "dark", "light")


def engine() -> Any:
    return builtin.homography()


def _same_camera(a: Any, b: Any) -> bool:
    """The same camera: the same object, or the same backend and key."""
    if a is None or b is None:
        return False
    if a is b or a == b:
        return True
    key_a = (getattr(a, "backend", None),
             getattr(a, "key", None) or getattr(a, "serial", None))
    key_b = (getattr(b, "backend", None),
             getattr(b, "key", None) or getattr(b, "serial", None))
    return key_a[1] is not None and key_a == key_b


class Corrector:
    """One camera's corrected picture: the newest frame offered (grab
    thread), the worker that warps it, the newest result."""

    def __init__(self, camera: str) -> None:
        self.camera = camera
        self.calibration: Optional[Dict[str, Any]] = None
        self._H_sensor: Any = None
        self._lock = threading.Lock()
        self._frame: Any = None
        self._new = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        #: The newest corrected picture (uint8) and its grid, or None.
        self.picture: Any = None
        self.grid: Any = None
        self.made = 0
        self.failed = ""
        #: The newest raw frame seen (for "Find grid in live frame").
        self.last_frame: Any = None

    def set_calibration(self, data: Optional[Mapping[str, Any]]) -> None:
        with self._lock:
            self.calibration = dict(data) if data else None
            self._H_sensor = (engine().sensor_of(self.calibration)
                              if self.calibration else None)
            self.picture = None
            self.grid = None
            self.failed = ""

    # -- the grab thread ---------------------------------------------------
    def offer(self, frame: Any) -> None:
        self.last_frame = frame
        if self._thread is not None:
            self._frame = frame
            self._new.set()

    # -- the worker --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._work, daemon=True,
                                        name=f"homography-{self.camera}")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._new.set()
        thread, self._thread = self._thread, None
        self._frame = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _work(self) -> None:
        while not self._stop.is_set():
            self._new.wait(0.5)
            if self._stop.is_set():
                break
            self._new.clear()
            frame, self._frame = self._frame, None
            if frame is None:
                continue
            try:
                self.correct(frame)
            except Exception as exc:                      # noqa: BLE001
                self.failed = f"{type(exc).__name__}: {exc}"
            self._stop.wait(WORK_REST_S)

    def correct(self, frame: Any) -> Any:
        """The corrected picture of `frame` (made now, kept as newest)."""
        with self._lock:
            H_sensor, cal = self._H_sensor, self.calibration
        if H_sensor is None:
            return None
        hg = engine()
        meta = dict(getattr(frame, "meta", None) or {})
        geometry = hg.geometry_of_frame(meta)
        H = hg.for_picture(H_sensor, geometry)
        picture, grid = hg.view_picture(
            frame.image, H, fmt=meta.get("format"), side=VIEW_SIDE,
            fallback=hg.target_box(cal or {}))
        self.picture, self.grid = picture, grid
        self.made += 1
        self.failed = ""
        return picture


class HomographyPlugin:
    """Basler homography (feature plugin, rig scope)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.values: Dict[str, Any] = dict(DEFAULTS)
        self.correctors: Dict[str, Corrector] = {}
        self.window_open = False
        self._plan: Dict[str, Any] = {}
        self._run_files: Dict[str, str] = {}
        self._run_build: Optional[Path] = None
        self._lock = threading.RLock()
        #: The calibration being made in the window (find_* / corners).
        self.found: Optional[Dict[str, Any]] = None
        self._job: Optional[threading.Thread] = None
        self.job_result: Any = None
        self.job_error = ""

    # -- life ----------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            saved = dict(ctx.settings() or {})
        except Exception:                                 # noqa: BLE001
            saved = {}
        for key, default in DEFAULTS.items():
            value = saved.get(key, default)
            try:
                self.values[key] = type(default)(value)
            except (TypeError, ValueError):
                self.values[key] = default
        if self.values["dots"] not in DOTS:
            self.values["dots"] = "either"
        for key, value in saved.items():
            if key.startswith("cal_") and value:
                camera = key[4:]
                try:
                    data = json.loads((ctx.data_dir() / str(value))
                                      .read_text(encoding="utf-8"))
                    engine().check(data)
                except (OSError, ValueError, KeyError):
                    continue
                self.corrector(camera).set_calibration(data)
        builtin.add_view_stage(self.view_stage)
        self._sync()

    def deactivate(self) -> None:
        try:
            builtin.remove_view_stage(self.view_stage)
        except Exception:                                 # noqa: BLE001
            pass
        for t in tap.taps():
            t.listener = None
        for c in self.correctors.values():
            c.stop()
        self.ctx = None

    # -- settings ------------------------------------------------------------
    def save(self, **values: Any) -> None:
        self.values.update(values)
        if self.ctx is not None:
            try:
                self.ctx.save_settings(values)
            except Exception:                             # noqa: BLE001
                pass
        self._sync()

    def set_main_view(self, on: bool) -> None:
        self.save(main_view=bool(on))

    # -- cameras -------------------------------------------------------------
    def corrector(self, camera: str) -> Corrector:
        with self._lock:
            made = self.correctors.get(camera)
            if made is None:
                made = self.correctors[camera] = Corrector(camera)
            return made

    def cameras(self) -> List[str]:
        """The rig's frame and event cameras, by slot name."""
        if self.ctx is None:
            return []
        try:
            return [name for name, h in dict(self.ctx.cameras()).items()
                    if h.connected]
        except Exception:                                 # noqa: BLE001
            return []

    def tap_for(self, camera: str) -> Optional[tap.Tap]:
        if self.ctx is None:
            return None
        handle = dict(self.ctx.cameras()).get(camera)
        info = getattr(handle, "info", None)
        for t in tap.taps():
            if _same_camera(t.info, info) or _same_camera(
                    getattr(t.device, "info", None), info):
                return t
        return None

    def camera_of(self, t: tap.Tap) -> Optional[str]:
        if self.ctx is None:
            return None
        for name, handle in dict(self.ctx.cameras()).items():
            if _same_camera(t.info, getattr(handle, "info", None)):
                return name
        return None

    def _sync(self) -> None:
        """Listeners and workers on for the cameras someone looks at: the
        window open (every camera: it shows the chosen one and finds grids
        in the newest frame), or the main view corrected (calibrated
        cameras)."""
        if self.ctx is None:
            return
        main = bool(self.values.get("main_view"))
        for name in self.cameras():
            t = self.tap_for(name)
            c = self.corrector(name)
            if t is not None:
                t.listener = c.offer if (self.window_open or main) else None
            wanted = c.calibration is not None and (self.window_open or main)
            if wanted:
                c.start()
            elif c.running:
                c.stop()

    def window_shown(self, shown: bool) -> None:
        self.window_open = bool(shown)
        self._sync()

    # -- the main view (live_display's view stage) --------------------------
    def view_stage(self, image: Any, meta: Mapping[str, Any]) -> Any:
        """The corrected picture to show instead of `image`, or None (as
        it is): only with "Show corrected in the main view" ticked, for a
        calibrated camera, once a corrected picture has been made."""
        if not self.values.get("main_view") or self.ctx is None:
            return None
        t = tap.tap_of(image)
        if t is None:
            return None
        name = self.camera_of(t)
        c = self.correctors.get(name or "")
        if c is None or c.calibration is None:
            return None
        if t.listener is None:
            self._sync()
        return c.picture

    # -- calibrating ---------------------------------------------------------
    def busy(self) -> bool:
        return self._job is not None and self._job.is_alive()

    def _run_job(self, fn: Any) -> bool:
        if self.busy():
            return False
        self.job_result, self.job_error = None, ""

        def job() -> None:
            try:
                self.job_result = fn()
            except Exception as exc:                      # noqa: BLE001
                self.job_error = str(exc) or type(exc).__name__
        self._job = threading.Thread(target=job, daemon=True,
                                     name="homography-find")
        self._job.start()
        return True

    def live_frame(self, camera: str) -> Any:
        c = self.corrector(camera)
        frame = c.last_frame
        if frame is None:
            raise ValueError(f"No live frame from {camera} yet: is the camera "
                             f"connected and streaming? (Keep this window "
                             f"open a moment.)")
        return frame

    def find_live(self, camera: str) -> bool:
        """Find the grid in `camera`'s newest live frame (on a thread)."""
        frame = self.live_frame(camera)
        meta = dict(getattr(frame, "meta", None) or {})
        hg = engine()
        return self._run_job(lambda: self._find(
            camera, frame.image, meta.get("format"),
            hg.geometry_of_frame(meta), "live frame"))

    def find_picture(self, camera: str, path: str) -> bool:
        """Find the grid in a saved picture of `camera` (its pixels taken
        as the full sensor's: use a full-area, un-downsampled picture)."""
        hg = engine()

        def run() -> Dict[str, Any]:
            image = hg.read_picture(path)
            return self._find(camera, image, None, hg.Geometry(), path)
        return self._run_job(run)

    def _find(self, camera: str, image: Any, fmt: Any, geometry: Any,
              source: str, corners: Any = None) -> Dict[str, Any]:
        hg = engine()
        rows, cols = int(self.values["rows"]), int(self.values["cols"])
        spacing = float(self.values["spacing_mm"])
        if corners is None:
            grid = hg.find_grid(image, rows, cols, fmt=fmt,
                                dots=str(self.values["dots"]))
            how = "found"
        else:
            grid = hg.grid_from_corners(image, corners, rows, cols, fmt=fmt)
            how = "four corners clicked"
        result = hg.fit(grid, spacing)
        h, w = image.shape[:2]
        info = None
        if self.ctx is not None:
            handle = dict(self.ctx.cameras()).get(camera)
            info = getattr(handle, "info", None)
        data = hg.record(result, width=w, height=h, geometry=geometry,
                         camera=camera, camera_info=info, source=source,
                         grid=grid, method=how)
        self.found = {"camera": camera, "data": data, "image": image,
                      "fmt": fmt, "grid": grid, "geometry": geometry,
                      "source": source}
        return data

    def find_corners(self, corners: Any) -> bool:
        """Fit from four clicked corner dots in the picture of the last
        find (or its live frame)."""
        found = self.found
        if found is None:
            raise ValueError("Take a picture first (Find grid).")
        return self._run_job(lambda: self._find(
            found["camera"], found["image"], found["fmt"], found["geometry"],
            found["source"], corners=corners))

    def hold_picture(self, camera: str, image: Any, fmt: Any, geometry: Any,
                     source: str) -> None:
        """A picture to click corners on when Find failed."""
        self.found = {"camera": camera, "data": None, "image": image,
                      "fmt": fmt, "grid": None, "geometry": geometry,
                      "source": source}

    def use(self, camera: str, data: Mapping[str, Any]) -> str:
        """Keep `data` as `camera`'s homography (a file in the plugin's data
        folder, its name in the project's settings) and use it now."""
        engine().check(data)
        name = f"{camera}_calibration.json"
        body = json.dumps(dict(data), indent=2).encode("utf-8")
        if self.ctx is None:
            raise RuntimeError("the plugin is off")
        path = self.ctx.write_new(self.ctx.data_dir(), name, body)
        self.corrector(camera).set_calibration(data)
        self.save(**{f"cal_{camera}": Path(path).name})
        return str(path)

    def load_json(self, camera: str, path: str) -> str:
        data = engine().load(path)
        return self.use(camera, data)

    def forget(self, camera: str) -> None:
        self.corrector(camera).set_calibration(None)
        self.corrector(camera).stop()
        self.save(**{f"cal_{camera}": ""})

    def calibration(self, camera: str) -> Optional[Dict[str, Any]]:
        c = self.correctors.get(camera)
        return c.calibration if c is not None else None

    # -- runs ----------------------------------------------------------------
    def check_start(self, plan: Any) -> str:
        """Nothing is refused; the run's cameras are noted (their areas and
        Downsample) for on_run_started."""
        self._plan = dict(getattr(plan, "cameras", {}) or {})
        return ""

    def on_run_started(self, run: api.RunInfo) -> None:
        hg = engine()
        folders = dict(run.folders)
        build = hg.build_folder(folders.values())
        self._run_files, self._run_build = {}, build
        if build is None:
            return
        for camera, folder in folders.items():
            c = self.correctors.get(camera)
            if c is None or c.calibration is None:
                continue
            planned = self._plan.get(camera)
            area = tuple(getattr(planned, "area", (0, 0, 0, 0)) or
                         (0, 0, 0, 0))
            down = int(getattr(planned, "downsample", 1) or 1)
            method = str(getattr(planned, "downsample_method", "") or "")
            saved = hg.geometry_of_run(area, down, method)
            width = height = 0
            if len(area) >= 4 and area[2] and area[3]:
                f = down if method == "typhon_block_mean" else 1
                width, height = int(area[2]) // f, int(area[3]) // f
            try:
                used = hg.record_for_build(build, camera, c.calibration,
                                           saved, run=run.run, width=width,
                                           height=height)
                self._run_files[camera] = str(used.relative_to(build))
            except Exception as exc:                      # noqa: BLE001
                self._run_files[camera] = f"(not written: {exc})"

    def on_run_finished(self, run: api.RunInfo) -> Optional[Dict[str, Any]]:
        if not self._run_files:
            return None
        out = {"build": str(self._run_build), "files": dict(self._run_files),
               "note": "saved pictures are raw; apply the homography "
                       "afterwards (Dream3D filter or "
                       "python -m council_core.homography)"}
        self._run_files = {}
        return out

    # -- the window ------------------------------------------------------------
    def panel(self, parent: Any = None) -> Any:
        from .panel import HomographyPanel
        return HomographyPanel(self, parent)


def wait_for(plugin: HomographyPlugin, timeout: float = 30.0) -> None:
    """Wait for the plugin's find job (tests)."""
    end = time.monotonic() + timeout
    while plugin.busy() and time.monotonic() < end:
        time.sleep(0.02)
