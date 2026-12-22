"""
typhon.optris — Optris thermal cameras (the PI and Xi lines) as Typhon
cameras, through Optris's own Python SDK (21 December 2026, Andy: "We
should also create an optris plugin").

THE SDK. `optris-sdk` on PyPI (import optris_sdk), by Optris GmbH: pure
Python over ctypes, the native library inside the wheel, Windows and Linux,
Python 3.9 and later. Proprietary, free to use with an Optris camera. It is
in requirements.txt (Andy, 16 December 2026: nothing optional). It is not
the older SWIG `optris.otcsdk` package.

WHAT TYPHON GETS
  * Every Optris camera on USB (and, with TYPHON_OPTRIS_NETWORK=1, on the
    local network), opened with calibration downloads OFF: the Council
    stays offline. A camera's calibration files come with it; point
    TYPHON_OPTRIS_CALIBRATION at their folder if the SDK does not find
    them by itself.
  * Each frame's temperatures as 16-bit codes (thermal.py: °C =
    code / 10 - 100), saved by Typhon as 16-bit PNGs like any camera's;
    the live view in colour through a display-only view stage.
  * Settings: the operation mode (temperature range, size, frame rate),
    emissivity, the palette and colour scale of the live view; the PIF's
    kind and inputs, read only.
  * The PIF's digital inputs as camera lines (pif_lines.py): Buffer and
    pick can record while a PIF input is on, or act on pulse codes from it
    (the RTC card's one wire).
  * A run file per camera, <run>_optris_log.csv: each frame's camera
    time, the SDK's frame number, reliable or not, the flag, min / max /
    mean °C and the PIF inputs.

SIMULATED. TYPHON_OPTRIS_SIMULATED=N lists N simulated Optris cameras
(the SDK's own simulated PI 160, 32 Hz, with a simulated standard PIF
whose inputs tests drive), for trying it all with no camera.

A camera other software holds (PIX Connect) cannot be opened here: close
it there first; the scan says who holds it.

No Qt, no pickle. Imports only typhon_plugin_api and its own modules: numpy
and the SDK are council_core/optris_camera.py's, reached through
typhon_plugin_api.builtin.optris() (a built-in plugin's folder imports
neither).
"""
from __future__ import annotations

import csv
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

import typhon_plugin_api as api
from typhon_plugin_api import builtin

from . import pif_lines


class _Thermal:
    """council_core.optris_camera, looked up at each use (builtin.optris())."""

    def __getattr__(self, name: str) -> Any:
        return getattr(builtin.optris(), name)


thermal: Any = _Thermal()

#: Its cameras' backend name, as presets key them.
BACKEND = "optris"
#: How many simulated Optris cameras to list (0 by default).
SIM_ENV = "TYPHON_OPTRIS_SIMULATED"
#: "1" also looks for Optris cameras on the local network (3 s).
NETWORK_ENV = "TYPHON_OPTRIS_NETWORK"
#: A folder of the cameras' calibration files, when the SDK's own search
#: does not find them.
CALIBRATION_ENV = "TYPHON_OPTRIS_CALIBRATION"
MAX_SIMULATED = 4

INSTALL_HINT = ("the Optris SDK is not installed in Typhon's Python: run "
                "'python -m pip install optris-sdk' with the Python Typhon "
                "runs under (it is in requirements.txt), then restart Typhon")

#: The run file each Optris camera writes.
FRAMES_SUFFIX = "_optris_log.csv"
FRAMES_HEADER = ("frame", "camera_time_us", "sdk_sequence", "pc_time",
                 "reliable", "flag_open", "min_c", "max_c", "mean_c", "pif")
#: Every frame of a run as video (Andy, 22 December 2026: "single frames
#: take up way more space than a video"; keep as much data as possible):
#: the exact 16-bit codes, lossless (FFV1 in .mkv), and an MP4 to watch.
VIDEO_SUFFIX = "_optris_video.mkv"
WATCH_SUFFIX = "_optris_video.mp4"
RUN_VIDEO_BOTH = "Exact video (.mkv) + one to watch (.mp4)"
RUN_VIDEO_EXACT = "Exact video (.mkv) only"
RUN_VIDEO_OFF = "Off"
RUN_VIDEOS = (RUN_VIDEO_BOTH, RUN_VIDEO_EXACT, RUN_VIDEO_OFF)

#: Settings groups (each its own tab).
THERMAL = "Thermal"
VIEW = "Thermal view"
PIF = "PIF"
GROUPS = (THERMAL, VIEW, PIF)

EMISSIVITY_RANGE = (0.01, 1.0)
TEMP_LIMITS = (-100.0, 3000.0)


def _import_sdk() -> Any:
    return builtin.optris().import_sdk()           # the camera's SDK


def _env_int(name: str, default: int = 0) -> int:
    try:
        return int(str(os.environ.get(name, "")).strip() or default)
    except ValueError:
        return default


def _same_camera(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    if a is b or a == b:
        return True
    return (getattr(a, "backend", None), getattr(a, "key", None)) == \
        (getattr(b, "backend", None), getattr(b, "key", None)) and \
        getattr(a, "key", None) is not None


def mode_words(mode: Any) -> str:
    """An operation mode in words: '-20..100 °C, 382x288, 27 Hz, 29°'."""
    try:
        text = (f"{int(round(mode.temp_min_c))}..{int(round(mode.temp_max_c))}"
                f" °C, {int(mode.width)}x{int(mode.height)}, "
                f"{float(mode.framerate):g} Hz")
    except Exception:                                     # noqa: BLE001
        return str(mode)
    optics = str(getattr(mode, "optics_text", "") or "").strip()
    return f"{text}, {optics}" if optics else text


class OptrisPlugin:
    """Optris thermal cameras (camera plugin)."""

    backend = BACKEND

    #: The SDK module (optris_sdk); None imports it on first use. Tests may
    #: put the SDK here with `simulated_cameras` set on a stand-in.
    sdk: Any = None

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self._devices: List["OptrisDevice"] = []
        self._logs: Dict[str, "OptrisDevice"] = {}

    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            builtin.add_view_stage(builtin.optris().view_stage)
        except Exception:                                 # noqa: BLE001
            pass

    def deactivate(self) -> None:
        try:
            builtin.remove_view_stage(builtin.optris().view_stage)
        except Exception:                                 # noqa: BLE001
            pass
        self.ctx = None

    def _sdk(self) -> Any:
        if self.sdk is None:
            self.sdk = _import_sdk()
        return self.sdk

    def _simulated(self) -> int:
        n = _env_int(SIM_ENV) or int(getattr(self.sdk, "simulated_cameras",
                                             0) or 0)
        return max(0, min(MAX_SIMULATED, n))

    # -- the camera plugin ----------------------------------------------------
    def available(self) -> Tuple[bool, str]:
        try:
            self._sdk()
        except Exception:                                 # noqa: BLE001
            return False, INSTALL_HINT
        return True, ""

    def discover(self) -> List[Any]:
        """Every Optris camera this PC can see (none kept open), then the
        simulated ones TYPHON_OPTRIS_SIMULATED asks for."""
        try:
            sdk = self._sdk()
        except Exception:                                 # noqa: BLE001
            return []
        found: List[Any] = []
        options = None
        if os.environ.get(NETWORK_ENV, "").strip() == "1":
            try:
                options = thermal.enumeration_options(True)
            except Exception:                             # noqa: BLE001
                options = None
        listing = getattr(sdk, "enumerate_devices", None)
        devices = list(listing(options) if options is not None
                       else listing()) if callable(listing) else []
        for d in devices:
            serial = str(getattr(d, "serial", "") or "").strip()
            if not serial:
                continue
            model = str(getattr(d, "model", "") or "Optris camera").strip()
            if not model.lower().startswith("optris"):
                model = f"Optris {model}"
            held = str(getattr(d, "claimed_by", "") or "")
            if getattr(d, "is_claimed", False) and \
                    not getattr(d, "claimed_by_this_process", False):
                model = f"{model} (in use by {held or 'another program'})"
            found.append(api.CameraInfo(BACKEND, f"optris-{serial}", model,
                                        serial, "Optris", "frame"))
        for n in range(1, self._simulated() + 1):
            found.append(api.CameraInfo(
                BACKEND, f"optris-sim-{n}",
                "Optris simulated PI 160" + ("" if n == 1 else f" {n}"),
                f"SIM-OPTRIS-{n}", "Optris", "frame"))
        return found

    def open(self, info: Any) -> "OptrisDevice":
        if getattr(info, "backend", "") != BACKEND:
            raise api.CameraError(f"{getattr(info, 'label', info)} is not an "
                                  f"Optris camera")
        sdk = self._sdk()
        key = str(getattr(info, "key", ""))
        simulated = key.startswith("optris-sim-")
        try:
            if simulated:
                camera = sdk.Camera.simulated()
                try:
                    camera.attach_simulated_pif()
                except Exception:                         # noqa: BLE001
                    pass
            else:
                camera = self._open_real(sdk, str(info.serial))
        except api.CameraError:
            raise
        except Exception as exc:                          # noqa: BLE001
            raise api.CameraError(
                f"Optris {getattr(info, 'serial', '')} could not be opened: "
                f"{exc} (is PIX Connect or another program using it?)"
            ) from exc
        try:
            device = OptrisDevice(info, sdk, camera, simulated)
        except Exception:
            try:
                camera.close()
            except Exception:                             # noqa: BLE001
                pass
            raise
        self._devices = [d for d in self._devices if not d.closed]
        self._devices.append(device)
        return device

    @staticmethod
    def _open_real(sdk: Any, serial: str) -> Any:
        options = sdk.CameraOptions(allow_calibration_download=False)
        folder = os.environ.get(CALIBRATION_ENV, "").strip()
        if folder:
            options.calibration_directory = folder
        return sdk.Camera.open(serial=serial, options=options)

    def capabilities(self, device: Any) -> FrozenSet[str]:
        caps = set(api.device_capabilities(device))
        caps.add("camera_clock")
        return frozenset(caps)

    def facet(self, device: Any, name: str) -> Any:
        """The PIF inputs as lines, under the hardware_trigger facet (not
        confirmed as a capability: the camera cannot be armed)."""
        if name == "hardware_trigger" and isinstance(device, OptrisDevice):
            return pif_lines.PifLines(device)
        return None

    def categories(self) -> api.CategoryHints:
        # "Status" names today's Camera tab (and its tooltip), where Typhon
        # puts what the camera is; an Optris has no Status group itself.
        return builtin.hints_for(GROUPS + ("Status",))

    def record_fields(self, device: Any) -> Dict[str, Any]:
        if not isinstance(device, OptrisDevice):
            return {}
        return device.record()

    def review_source(self) -> Optional[api.ReviewSource]:
        return None

    # -- run hooks: <run>_optris_log.csv -------------------------------------
    def _slots_of(self, folders: Any) -> Dict[str, "OptrisDevice"]:
        ctx = self.ctx
        handles = dict(ctx.cameras()) if ctx is not None else {}
        out: Dict[str, OptrisDevice] = {}
        for name in folders:
            info = getattr(handles.get(name), "info", None)
            for device in self._devices:
                if not device.closed and _same_camera(device.info, info):
                    out[name] = device
                    break
        return out

    def on_run_started(self, run: Any) -> None:
        if self.ctx is None:
            return
        for name, device in self._slots_of(run.folders).items():
            try:
                handle = self.ctx.create_file(run.folders[name],
                                              f"{run.run}{FRAMES_SUFFIX}")
            except Exception as exc:                      # noqa: BLE001
                self._say(f"Optris: {name}'s frames CSV not written ({exc})")
                continue
            device.start_log(handle)
            self._logs[name] = device
            self._start_videos(name, device, run)

    def _start_videos(self, name: str, device: "OptrisDevice",
                      run: Any) -> None:
        """The run's frames as video, as the camera's Run video setting
        says: the files made (exclusively) through the run's file service,
        then written by OpenCV on a thread of their own."""
        if device.run_video == RUN_VIDEO_OFF:
            return
        wanted = [VIDEO_SUFFIX]
        if device.run_video == RUN_VIDEO_BOTH:
            wanted.append(WATCH_SUFFIX)
        paths: Dict[str, Any] = {}
        for suffix in wanted:
            file_name = f"{run.run}{suffix}"
            try:
                handle = self.ctx.create_file(run.folders[name], file_name,
                                              binary=True)
                handle.close()
            except Exception as exc:                      # noqa: BLE001
                self._say(f"Optris: {name}'s {file_name} not written "
                          f"({exc})")
                continue
            paths[suffix] = Path(str(run.folders[name])) / file_name
        if paths:
            device.start_videos(paths.get(VIDEO_SUFFIX),
                                paths.get(WATCH_SUFFIX))

    def on_run_finished(self, run: Any) -> Optional[Dict[str, Any]]:
        logs, self._logs = self._logs, {}
        out: Dict[str, Any] = {}
        for name, device in logs.items():
            out[name] = device.stop_log()
            video = device.stop_videos()
            if video is not None:
                out[name]["video"] = video
        return {"optris_frames": out} if out else None

    def _say(self, text: str) -> None:
        ctx = self.ctx
        if ctx is not None:
            try:
                ctx.say(text)
            except Exception:                             # noqa: BLE001
                pass


class OptrisDevice(api.Device):
    """One opened Optris camera."""

    restartable = True
    area_live = False

    def __init__(self, info: Any, sdk: Any, camera: Any,
                 simulated: bool = False) -> None:
        self.info = info
        self.simulated = bool(simulated)
        self.closed = False
        self._sdk = sdk
        self._cam = camera
        self._lock = threading.RLock()
        self._pif_lock = threading.Lock()
        width, height = int(camera.width), int(camera.height)
        self.sensor_size = (width, height)
        self._roi = api.Roi(0, 0, width, height)
        self._started = False
        self._index = 0
        try:
            low, high = camera.temperature_range
        except Exception:                                 # noqa: BLE001
            low, high = 20, 40
        self.palette = thermal.DEFAULT_PALETTE
        self.scale = thermal.SCALE_AUTO
        self.scale_low = float(low)
        self.scale_high = float(high)
        self._pif = None
        self.pif_kind = "none"
        self._pif_count = 0
        self._levels: Dict[str, Optional[bool]] = {}
        self._open_pif()
        self._log: Any = None
        self._writer: Any = None
        self._logged = 0
        self._log_changes = 0
        self._log_last_pif = ""
        self._log_lock = threading.Lock()
        #: a run's videos (council_core.optris_camera.RunVideos) and what
        #: a run saves as video
        self._videos: Any = None
        self.run_video = RUN_VIDEO_BOTH
        self._settings = OptrisSettings(self)

    def __repr__(self) -> str:
        return f"<OptrisDevice {getattr(self.info, 'key', '')}>"

    # -- the PIF -------------------------------------------------------------
    def _open_pif(self) -> None:
        try:
            pif = self._cam.pif()
        except Exception:                                 # noqa: BLE001
            pif = None
        if pif is None:
            return
        self._pif = pif
        try:
            self.pif_kind = str(pif.identity().kind_name)
        except Exception:                                 # noqa: BLE001
            self.pif_kind = "unknown"
        try:
            self._pif_count = int(pif.hardware_info().digital_input_count)
        except Exception:                                 # noqa: BLE001
            self._pif_count = 0

    def pif_lines(self) -> Tuple[str, ...]:
        """The PIF's digital inputs, as lines ("PIF DI1" ...); () with no
        PIF or none that has a digital input."""
        if self._pif is None or self.closed:
            return ()
        return tuple(pif_lines.line_name(i) for i in range(self._pif_count))

    def pif_levels(self, lines: Any = ()) -> Dict[str, Optional[bool]]:
        """Each of `lines` (default: every PIF input) now: True high, False
        low, None when the SDK cannot say. Asks the PIF afresh."""
        names = tuple(lines) or self.pif_lines()
        out: Dict[str, Optional[bool]] = {str(n): None for n in names}
        pif = self._pif
        if pif is None or self.closed or not names:
            return out
        module = getattr(self._sdk, "pif", None)
        high = getattr(module, "DIGITAL_HIGH", 1)
        low = getattr(module, "DIGITAL_LOW", 0)
        with self._pif_lock:
            pif.poll()
            for name in names:
                index = pif_lines.line_index(str(name))
                if index is None or index >= self._pif_count:
                    continue
                state = pif.read_digital_input(index)
                out[str(name)] = (True if state == high else
                                  False if state == low else None)
        self._levels.update(out)
        return out

    def simulate_pif_input(self, line: str, high: bool) -> None:
        """A simulated camera's PIF input set high or low (tests; trying
        the pulse codes without the RTC card)."""
        if not self.simulated:
            raise api.CameraError("only a simulated Optris camera's PIF "
                                  "inputs can be set from Typhon")
        index = pif_lines.line_index(line)
        if index is None:
            raise api.CameraError(f"{line!r} is not a PIF input")
        self._cam.set_simulated_pif_digital_input(index, bool(high))

    # -- the sensor and its area ---------------------------------------------
    def limits(self) -> Any:
        width, height = self.sensor_size
        return api.Limits(width=width, height=height)

    def roi(self) -> Any:
        return self._roi

    def set_roi(self, roi: Any) -> Any:
        """Crop in software (an Optris sends its whole picture)."""
        if self.streaming:
            raise api.NeedsStop("roi")
        width, height = self.sensor_size
        if roi.empty:
            self._roi = api.Roi(0, 0, width, height)
            return self._roi
        x = min(max(0, int(roi.x)), width - 1)
        y = min(max(0, int(roi.y)), height - 1)
        w = max(1, min(int(roi.w), width - x))
        h = max(1, min(int(roi.h), height - y))
        self._roi = api.Roi(x, y, w, h)
        return self._roi

    # -- the stream ------------------------------------------------------------
    def frame_rate(self) -> float:
        try:
            return float(self._cam.frame_rate)
        except Exception:                                 # noqa: BLE001
            return 0.0

    def start(self) -> None:
        with self._lock:
            if not self._started:
                self._cam.start()
                self._started = True

    def stop(self) -> None:
        with self._lock:
            if self._started:
                self._started = False
                try:
                    self._cam.stop()
                except Exception:                         # noqa: BLE001
                    pass

    def read(self, timeout_ms: int = 1000) -> Optional[Any]:
        """The next frame as 16-bit temperature codes, or None within the
        timeout. Grab thread only."""
        if not self._started or self.closed:
            time.sleep(min(max(0, int(timeout_ms)), 50) / 1000.0)
            return None
        errors = getattr(self._sdk, "errors", None)
        timeout_types = tuple(t for t in (
            getattr(errors, "TimeoutError", None),
            getattr(errors, "WouldBlockError", None)) if isinstance(t, type))
        try:
            frame = self._cam.acquire(max(1, int(timeout_ms)))
        except timeout_types:
            return None
        except Exception as exc:                          # noqa: BLE001
            if not self._started:
                return None
            raise api.CameraError(f"the Optris camera stopped sending: "
                                  f"{exc}") from exc
        try:
            temps = frame.to_numpy(True)
            stamp = int(frame.timestamp_us)
            sequence = int(frame.sequence)
            reliable = bool(frame.thermal_data_reliable)
            flag_open = bool(frame.flag_open)
        finally:
            frame.close()
        x, y, w, h = self._roi.as_tuple()
        temps = temps[y:y + h, x:x + w]
        low, high, mean = thermal.stats(temps)
        codes = thermal.encode(temps)
        lo_code, hi_code = thermal.scale_codes(
            self.scale, self.scale_low, self.scale_high, low, high)
        self._index += 1
        pif_text = ""
        if self._writer is not None and self._pif is not None:
            try:
                pif_text = pif_lines.words(self.pif_levels())
            except Exception:                             # noqa: BLE001
                pif_text = "?"
        self._log_row(self._index, stamp, sequence, reliable, flag_open,
                      low, high, mean, pif_text)
        meta = {"aoi": self._roi.as_tuple(), "format": "Mono16",
                "encoding": "optris_c10",
                thermal.VIEW_KEY: (self.palette, lo_code, hi_code),
                "min_c": round(low, 2) if low == low else None,
                "max_c": round(high, 2) if high == high else None,
                "reliable": reliable, "sdk_sequence": sequence}
        videos = self._videos
        if videos is not None:
            videos.put(codes.copy(), dict(meta), time.perf_counter())
        return api.Frame(image=codes, index=self._index, timestamp_us=stamp,
                         meta=meta)

    def close(self) -> None:
        if self.closed:
            return
        self.stop()
        self.closed = True
        pif, self._pif = self._pif, None
        if pif is not None:
            try:
                pif.close()
            except Exception:                             # noqa: BLE001
                pass
        try:
            self._cam.close()
        except Exception:                                 # noqa: BLE001
            pass

    # -- the log CSV of a run ----------------------------------------------
    def start_log(self, handle: Any) -> None:
        with self._log_lock:
            self._log = handle
            self._writer = csv.writer(handle)
            self._writer.writerow(FRAMES_HEADER)
            self._logged = 0
            self._log_changes = 0
            self._log_last_pif = ""

    def _log_row(self, index: int, stamp: int, sequence: int, reliable: bool,
                 flag_open: bool, low: float, high: float, mean: float,
                 pif_text: str) -> None:
        if self._writer is None:
            return

        def num(v: float) -> str:
            return "" if v != v else f"{v:.2f}"
        with self._log_lock:
            writer = self._writer
            if writer is None:
                return
            try:
                writer.writerow((index, stamp, sequence,
                                 time.strftime("%Y-%m-%dT%H:%M:%S") +
                                 f".{int(time.time() * 1000) % 1000:03d}",
                                 int(reliable), int(flag_open), num(low),
                                 num(high), num(mean), pif_text))
            except Exception:                             # noqa: BLE001
                return
            self._logged += 1
            if pif_text and pif_text != self._log_last_pif:
                if self._log_last_pif:
                    self._log_changes += 1
                self._log_last_pif = pif_text
            if self._logged % 50 == 0:
                try:
                    self._log.flush()
                except Exception:                         # noqa: BLE001
                    pass

    def start_videos(self, exact: Any, watch: Any) -> None:
        """The run's frames from now on into videos (paths, or None)."""
        self._videos = thermal.RunVideos(exact, watch)

    def stop_videos(self) -> Optional[Dict[str, Any]]:
        videos, self._videos = self._videos, None
        return videos.stop() if videos is not None else None

    def stop_log(self) -> Dict[str, Any]:
        with self._log_lock:
            handle, self._log, self._writer = self._log, None, None
            out = {"frames_logged": self._logged,
                   "pif_changes": self._log_changes}
        if handle is not None:
            try:
                handle.close()
            except Exception:                             # noqa: BLE001
                pass
        return out

    # -- what is said of it ------------------------------------------------------
    def record(self) -> Dict[str, Any]:
        cam = self._cam
        out: Dict[str, Any] = {
            "model": str(getattr(self.info, "model", "")),
            "serial": str(getattr(self.info, "serial", "")),
            "simulated": self.simulated,
            "temperature_encoding": thermal.ENCODING,
            "camera_clock": "optris_sdk Frame.timestamp_us (µs, monotonic)",
            "pif": self.pif_kind,
            "pif_inputs": list(self.pif_lines()),
        }
        for key, read in (("operation_mode",
                           lambda: mode_words(cam.operation_mode)),
                          ("emissivity", lambda: float(cam.emissivity)),
                          ("frame_rate_hz", lambda: float(cam.frame_rate)),
                          ("sdk_version", lambda: str(getattr(
                              self._sdk, "__version__", "") or ""))):
            try:
                out[key] = read()
            except Exception:                             # noqa: BLE001
                pass
        return out

    def settings_provider(self) -> Any:
        return self._settings


class OptrisSettings(api.Provider):
    """An Optris camera's settings, as the rows of Typhon's settings tabs."""

    def __init__(self, device: OptrisDevice) -> None:
        self.device = device

    def _modes(self) -> List[Any]:
        try:
            return list(self.device._cam.operation_modes())
        except Exception:                                 # noqa: BLE001
            return []

    def _mode_now(self) -> str:
        try:
            return mode_words(self.device._cam.operation_mode)
        except Exception:                                 # noqa: BLE001
            return ""

    def describe(self) -> List[Any]:
        d = self.device
        modes = [mode_words(m) for m in self._modes()]
        now = self._mode_now()
        if now and now not in modes:
            modes.insert(0, now)
        rows = [
            api.Setting(key="OperationMode", label="Operation mode",
                        group=THERMAL, kind="choice", value=now,
                        choices=tuple(modes) or (now,), live=False,
                        read_only=len(modes) < 2,
                        help="Temperature range, picture size and frame "
                             "rate: an Optris offers these as whole "
                             "combinations. Changed only while stopped."),
            api.Setting(key="Emissivity", label="Emissivity", group=THERMAL,
                        kind="float", value=self.read("Emissivity"),
                        minimum=EMISSIVITY_RANGE[0],
                        maximum=EMISSIVITY_RANGE[1], step=0.01,
                        help="How well the surface emits (1.0 a black "
                             "body; bare metal far less). Every "
                             "temperature is corrected with it."),
            api.Setting(key="RunVideo", label="Save a run as", group=THERMAL,
                        kind="choice", value=d.run_video,
                        choices=RUN_VIDEOS,
                        help="Every frame of a run as one video file "
                             "instead of a file per frame: the exact "
                             "temperatures (lossless 16-bit .mkv, °C = "
                             "code / 10 - 100; python -m "
                             "council_core.optris_camera frames <file> "
                             "turns it back into frames) and, if chosen, "
                             "a small colour .mp4 to watch. Set the camera "
                             "to Triggered: snapshot from Software so "
                             "Typhon saves no frame files beside it."),
            api.Setting(key="FrameRate", label="Frame rate", group=THERMAL,
                        kind="float", value=self.read("FrameRate"),
                        unit="Hz", read_only=True,
                        help="Set by the operation mode."),
            api.Setting(key="Palette", label="Palette", group=VIEW,
                        kind="choice", value=d.palette,
                        choices=thermal.PALETTES,
                        help="The live view's colours. Saved pictures "
                             "keep the temperatures (16-bit codes: °C = "
                             "code / 10 - 100), not the colours."),
            api.Setting(key="ColourScale", label="Colour scale", group=VIEW,
                        kind="choice", value=d.scale, choices=thermal.SCALES,
                        help="Auto stretches the colours over each "
                             "frame's coldest to hottest pixel; Fixed "
                             "uses Scale low to Scale high."),
            api.Setting(key="ScaleLow", label="Scale low", group=VIEW,
                        kind="float", value=d.scale_low,
                        minimum=TEMP_LIMITS[0], maximum=TEMP_LIMITS[1],
                        unit="°C", help="The coldest colour (Fixed)."),
            api.Setting(key="ScaleHigh", label="Scale high", group=VIEW,
                        kind="float", value=d.scale_high,
                        minimum=TEMP_LIMITS[0], maximum=TEMP_LIMITS[1],
                        unit="°C", help="The hottest colour (Fixed)."),
            api.Setting(key="PifKind", label="Process interface", group=PIF,
                        kind="text", value=d.pif_kind, read_only=True,
                        help="The PIF the SDK found on this camera (none: "
                             "no PIF, or the camera cannot say)."),
            api.Setting(key="PifInputs", label="PIF inputs now", group=PIF,
                        kind="text", value=self.read("PifInputs"),
                        read_only=True,
                        help="Each digital input's level when the settings "
                             "were read. Buffer and pick can use them as "
                             "camera lines (PIF DI1 ...)."),
        ]
        return rows

    def read(self, key: str) -> Any:
        d = self.device
        cam = d._cam
        if key == "OperationMode":
            return self._mode_now()
        if key == "Emissivity":
            try:
                return round(float(cam.emissivity), 4)
            except Exception:                             # noqa: BLE001
                return 1.0
        if key == "FrameRate":
            return d.frame_rate()
        if key == "RunVideo":
            return d.run_video
        if key == "Palette":
            return d.palette
        if key == "ColourScale":
            return d.scale
        if key == "ScaleLow":
            return d.scale_low
        if key == "ScaleHigh":
            return d.scale_high
        if key == "PifKind":
            return d.pif_kind
        if key == "PifInputs":
            if not d.pif_lines():
                return "no PIF inputs"
            try:
                return pif_lines.words(d.pif_levels())
            except Exception as exc:                      # noqa: BLE001
                return f"cannot read ({exc})"
        raise api.SettingError(f"an Optris camera has no setting called "
                               f"{key!r}")

    def write(self, setting: Any, value: Any, batch: Any) -> None:
        d = self.device
        key = setting.key
        if key == "OperationMode":
            if d.streaming:
                raise api.NeedsStop(key)
            wanted = str(value)
            for mode in self._modes():
                if mode_words(mode) == wanted:
                    d._cam.operation_mode = mode
                    width, height = int(d._cam.width), int(d._cam.height)
                    d.sensor_size = (width, height)
                    d._roi = api.Roi(0, 0, width, height)
                    return
            raise api.SettingError(f"this camera has no operation mode "
                                   f"{wanted!r}")
        if key == "Emissivity":
            d._cam.emissivity = float(value)
            return
        if key == "RunVideo":
            if str(value) not in RUN_VIDEOS:
                raise api.SettingError(f"no choice {value!r}")
            if d._videos is not None:
                raise api.SettingError("not during a run")
            d.run_video = str(value)
            return
        if key == "Palette":
            if str(value) not in thermal.PALETTES:
                raise api.SettingError(f"no palette {value!r}")
            d.palette = str(value)
            return
        if key == "ColourScale":
            if str(value) not in thermal.SCALES:
                raise api.SettingError(f"no colour scale {value!r}")
            d.scale = str(value)
            return
        if key == "ScaleLow":
            d.scale_low = float(value)
            return
        if key == "ScaleHigh":
            d.scale_high = float(value)
            return
        raise api.SettingError(f"{setting.label} cannot be changed")
