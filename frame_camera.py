"""
frame_camera.py — a live camera for a generated GUI, in the shape its handlers
already expect.

WHY THIS MODULE EXISTS AT ALL
The camera layer lives in council_core/cameras.py, and a generated app may not
import it: gui_policy.is_council_module("council_core") is True, so every
spelling of that import is refused, and declaring it in a project's `requires`
is itself a validation error. The allowlist that a linked app CAN reach is
LINKED_MODULES, and the three modules Barbie already uses — frame_timing,
frame_roi, frame_classes — are top-level modules beside this one. So this is a
fourth member of that family: a thin, plain-function wrapper that puts the
camera on the allowlist without putting the whole of council_core there.

THE HANDLER CONTRACT, WHICH IS WHY EVERY FUNCTION RETURNS A DICT
The emitter generates a handler per script link, shaped exactly like this:

    result = add_class(self.ports.classifier_name.get(), ...)
    if isinstance(result, dict) and result.get('error'):
        raise RuntimeError(result['error'])
    self.ports.classes.set(result["classes"])

so a function here is called with PORT VALUES (strings), returns a DICT whose
keys are written straight back to ports, and reports failure by raising or by a
non-empty 'error'. Nothing here takes a widget, because a script link cannot
pass one.

THE LIVE VIEW IS A PULL, NOT A PUSH — AND THAT IS THE WHOLE TRICK
A generated Qt app has NO thread-to-UI marshalling for handler code. The
emitter says so itself (gui_emit_qt.py:429: "The reader thread never touches Qt
— a widget touched from a non-GUI thread is undefined behaviour"), and there is
no _to_ui, no queue drain and no Signal that handlers.py can reach. A grab loop
calling port.set() from its own thread is therefore undefined behaviour, and
that is the blocker that has kept cameras out of generated apps.

So the grab thread never calls anything here. It drops each frame into a
one-slot mailbox and returns. `latest()` and `pump()` TAKE from that mailbox,
and both are meant to be called from a QTimer, which runs on the UI thread.
Nothing ever touches a widget off-thread, and the missing marshalling API stops
mattering instead of being worked around.

WHERE THE FRAMES GO, AND WHY THAT IS THE SAME FOLDER YOU BROWSE
The capture folder IS the browse folder. Each run writes, side by side:

    <run>_frame_000001.png ...   what the camera looked like, one per frame
    <run>_frames.csv             one row per saved PNG: when, how many events,
                                 and where it falls in the .raw
    <run>_events.raw             EVENT CAMERAS ONLY: every event the sensor
                                 sent, in Prophesee's own format
    <run>_camera.json            which camera, where on its sensor (the
                                 camera's own area, sensor pixels), every
                                 setting at Start, the preset if it was
                                 still as applied, the app and the software
                                 (council_core.camera_record) — written once
    <run>_run_end.json           when the recording ends: frames saved and
                                 not, failed grabs and grab attempts, the
                                 write that stopped it if one did
                                 (capture.Recorder.finish) — written once
    <run>_capture_triggers.csv   A TRIGGERED RUN ONLY: one row per trigger,
                                 missed ones too (council_core.triggered)

TRIGGERED CAPTURE AND DOWNSAMPLE
A frame camera has a CAPTURE SET-UP (council_core.triggered): Continuous —
every frame, as always — or "Triggered: exact" (Start arms the camera's own
trigger, Stop puts every trigger back) or "Triggered: snapshot" (the live
view runs; the next frames after each trigger are saved); the trigger comes
from Software (capture_now: the Capture now button, F9 anywhere in the
app), a Timer, or the camera's own input. Downsample (Off, 2x, 3x, 4x)
averages blocks of pixels — by the camera's binning where it can, else by
Typhon (council_core.reduce) as each frame is saved and shown. The set-up
is a setting of the camera like any other (presets, the tabs, the run's
record) and fixed while capturing. An event camera has none.

PNG specifically, because frame_timing, frame_roi and frame_classes all
discover frames by IMAGE_SUFFIXES and open them with Pillow — a capture
written as .npy is invisible to every one of them. The .raw is the event
camera's real data: a PNG is a 20 ms picture of it, and PNGs may be skipped
when storage falls behind, but the .raw is written as the SDK hands the bytes
over and loses nothing.

Save to a LOCAL folder and copy the run afterwards. A network share could not
keep up with a real EVK4.

CONNECTED MEANS LIVE
Connected and not capturing, the camera streams and the picture shows what it
sees — to aim, focus and draw the camera's area by — while nothing is written
anywhere: no PNG, no CSV, no .raw. Whatever the folder holds: the slider's
END is the live picture and dragging back reviews the saved frames (the DVR
rule, capture_review). Start turns the live view into a capture; Stop turns it
back. Only the raw view turns it off. Only apps with a capture slider (Typhon)
get it; see `_manage_preview`.

A FRAME CAMERA IS STOPPED AND STARTED; AN EVK4'S STREAM NEVER IS
A Basler's grabs are independent, so its live view stops when there is
nothing to show it on, and Start restarts it for the capture. An EVK4's stream
must not be restarted on the same connection (Device.restartable, and
EvkDevice for the measurements): it starts once and runs until Disconnect. Its
capture is the .raw opening and closing inside the running stream, and when
the live view is not wanted it simply is not drawn.

THE CAMERA'S AREA IS NOT THE CROP BOX
Two boxes, two coordinate systems, kept apart:
  * the CROP BOX (the "roi" port) is in IMAGE pixels of the picture it was
    drawn on; "Save cropped frames" (frame_roi) cuts saved frames with it;
  * the CAMERA'S AREA is in SENSOR pixels — the camera's own AOI/ROI, so an
    EVK4 emits only there and a Basler reads only that out (`current_area`).
The live picture of a camera with an area IS that area, so a box drawn on it
is turned into sensor pixels by adding the origin of the area the shown frame
was taken with (Frame.meta["aoi"]) — `set_area`. The live view is shown at
full resolution, never decimated, so there is no display scale to undo —
except Downsample by Typhon (Frame.meta["reduce"]), whose live picture is
the saved one's size: set_area scales the box back up by it. The
camera's area is never written back into the crop box.

ONE SET-UP PER RUN
The camera's area, a preset and any setting the stream is in the way of are
REFUSED while capturing, on every camera: a Basler would restart into the
same run with frames of two sizes, and an EVK4's .raw would change meaning
halfway. Settings that change live (exposure, gain, a bias) still apply
mid-capture, as the FPS box always has. See `_refuse_while_capturing`.

CHANGES THAT NEED THE STREAM STOPPED DO NOT FREEZE THE WINDOW
A Basler's area or pixel format needs its grab loop stopped (which waits for
the frame in flight, up to a second on a slow camera) and started again. That
runs on a worker (`_Job`); the caller waits up to APPLY_WAIT_SECONDS for it
and gets the full answer when it is quick — the usual case — or "applying…"
and the answer in the status line, and to every `on_camera_change` listener,
when it is not.

THE SLIDER FOLLOWS THE CAPTURE
In an app with a "frame" slider and no generated browser on it (Typhon), attach
puts a CaptureReviewer in charge of the canvas: the slider grows as frames are
saved, its last position is live, dragging back reviews a saved frame while
the capture carries on, Play plays, and PNG / Raw swaps to the .raw of the
same run. See council_qt/widgets/capture_review.py.

NOTHING HERE EVER DELETES
A generated app is forbidden from even SPELLING remove/unlink/rmtree (the gate
checks attribute names whether or not they are called), and a capture app that
could silently drop a run would be wrong regardless. Each run writes under its
own stamped stem, so a second run never overwrites the first and no cleanup is
required to make one safe. The stem is reserved before the run writes
anything (its frames CSV is created exclusively, `_unique_run`), and frames
are created exclusively too, so not even two windows sharing a folder can
write one file over another.
"""
from __future__ import annotations

import contextlib
import itertools
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

#: How often a UI timer should call `pump`. ~30 Hz: a display consumes about
#: thirty frames a second no matter what the sensor does.
LIVE_MS = 33

#: The ports `attach` looks up BY NAME and cannot run without: the picture
#: (`view`, through _port_widget) and the status line (`status`, through
#: _port) — both raise "this app has no ... port". Every other name attach
#: reads (frame, capture_folder, current_frame, roi, view_status) is optional:
#: it is fetched with getattr(..., None) and the feature it serves is skipped.
#: Read by gui_spec with ast, never by importing this module, so Generate
#: refuses a wireframe that links here and has renamed either of them.
COUNCIL_REQUIRED_PORTS = ("live_view", "capture_status")

#: Running this module's functions opens camera SDKs and a grab thread, so
#: the code writer's smoke run (gui_smoke) replaces it with a stand-in that
#: returns each function's documented result keys. Read with ast, like
#: COUNCIL_REQUIRED_PORTS — a smoke run never imports this module to ask.
COUNCIL_SMOKE_FAKE = True


class _Live:
    """The one open camera, its grab loop, and where its frames are going.

    Module-level state, which is a real departure from this family: every other
    frame_* function is stateless and takes a folder path. A camera cannot be —
    it is an open device with a thread attached, and reopening it per call
    would be both slow and wrong. So the state is here, explicitly, with one
    instance and an explicit shutdown.

    On the typhon-plugins branch this class DECLARES the fields, and no
    instance of it is the state any more: what clear() resets lives on each
    camera slot, the rest on the rig, and _LIVE is a view over them (see
    _RIG below and council_core.camera_rig). Add a field here as before.
    """

    def __init__(self) -> None:
        self.device = None
        self.session = None
        self.info = None
        self.found = None          # the last scan, for resolving a choice
        self.folder: Optional[Path] = None
        self.run = ""
        #: camera_setup.json for the attached app. Survives disconnect: it
        #: is about the app, not about the open camera.
        self.setup_path: Optional[Path] = None
        #: The .raw of the latest run, or None (a frame camera has none).
        self.raw_path: Optional[Path] = None
        #: The attached app's slider controller. About the app, like
        #: setup_path, so it survives disconnect.
        self.reviewer: Any = None
        #: The attached app's picture, for Pop out, and the windows popped
        #: out of it (held so they are not garbage-collected shut).
        self.canvas: Any = None
        self.popouts: List[Any] = []
        #: Whether the status line has said its last word about the latest
        #: run. The pump writes the live numbers only while there is
        #: something live to report; otherwise it would overwrite every other
        #: message in that line thirty times a second.
        self.reported = True
        #: The run is being saved to a network share. Said in the live
        #: status line, because a message returned by Start is overwritten
        #: by the live numbers within one tick.
        self.network = False
        #: Between Start and Stop. The session RUNNING is not enough to tell:
        #: the preview runs it too, without recording.
        self.capturing = False
        #: The session is running only to show the camera, recording nothing.
        self.previewing = False
        #: A preview that failed to start is retried from here, not every tick.
        self.preview_retry_at = 0.0
        #: Why the status line went quiet: "stopped" after a capture,
        #: "ended" when a capture's camera stopped by itself (see
        #: idle_reason), "preview-off" when the folder has frames, or a
        #: complete message to show as it is.
        self.idle = ""
        self.idle_reason = ""
        #: A camera that must not be restarted (an EVK4) has had its stream
        #: started on this connection. Once that stream is not running, it
        #: is dead for the rest of the connection: shown, hidden or
        #: recording, nothing may start it again.
        self.stream_started = False
        #: What the FPS box last asked for, said in the LIVE line until
        #: rate_note_until. The box's own reply goes to the same status line,
        #: and while the camera streams that line is rewritten thirty times a
        #: second — so the live line has to carry the change itself, or the
        #: user never sees that the box did anything.
        self.rate_note = ""
        self.rate_note_until = 0.0
        #: The last run's result, said in the live line for RUN_NOTE_SECONDS
        #: after Stop — the live view comes back at once and would otherwise
        #: replace "Stopped. 120 saved" before anyone read it.
        self.run_note_until = 0.0
        #: That note, as it was when the live view came back (_manage_
        #: preview) — "" while it is still worked out from the session.
        self.run_note = ""
        #: The camera area (x, y, w, h) of the newest LIVE frame on screen:
        #: what a box drawn on the picture is relative to.
        self.shown_aoi: Optional[tuple] = None
        #: A camera change running on a worker (see _Job), or None.
        self.job: Any = None
        #: on_camera_change listeners. About the app, like the reviewer.
        self.listeners: List[Callable[[Dict[str, Any]], Any]] = []
        #: The open settings window, held so it is not collected shut.
        self.settings_window: Any = None
        #: The main window's preset picker and camera-area line (attach),
        #: held for the same reason. About the app, like the reviewer.
        self.picker: Any = None
        #: The main window's settings tabs (attach), likewise.
        self.tabs: Any = None
        #: Every savable setting as the camera had it when it was connected
        #: — what "Reset" puts back. An EVK4 is opened with its sensor's
        #: default biases, so for it this IS the camera's default; a Basler
        #: keeps what it was last given until it is powered off, so it also
        #: offers its own factory set (load_camera_defaults).
        self.as_connected: Dict[str, Any] = {}
        #: Every trigger's settings by selector entry as connected — mode,
        #: source, edge and delay, by camera_settings.trigger_key ("Trigger
        #: Source[FrameBurstStart]"; Provider.trigger_settings(selected=
        #: True)): a Basler's trigger rows are the SELECTED trigger's, so
        #: as_connected holds one of nine; Reset puts them all back from
        #: here (Provider.restore_triggers). The SELECTOR goes back as
        #: connected too — it is in as_connected, written by the set
        #: before them — and restoring the triggers does not move it again.
        self.as_connected_triggers: Dict[str, Any] = {}
        #: The camera's description read by Connect, while Connect is being
        #: announced to the views (settings_list answers from it); else None.
        self.connect_listing: Optional[List[Any]] = None
        #: Why the camera is sending nothing — "a software trigger
        #: (FrameStart)", what it waits for — read once when it goes quiet
        #: (_quiet_note): "" for no trigger, None until asked; forgotten
        #: when a setting changes.
        self.quiet_reason: Optional[str] = None
        #: Said with the last run's result when it saved nothing because
        #: of that ("the camera waited for a trigger the whole run ..."),
        #: or "".
        self.run_waited = ""
        #: When each box beside Start ("exposure", "gain", "frame_rate")
        #: was last changed, and when a preset or the settings window last
        #: set the same thing on the camera — as a running count, not a
        #: clock (Windows' monotonic clock ticks every 15.6 ms). Start
        #: applies a box only when it is the newer of the two (see
        #: START_BOXES). Box changes are about the app and survive
        #: disconnect; what the camera was set to is about the connection.
        self.box_changed: Dict[str, int] = {}
        self.camera_set: Dict[str, int] = {}
        #: Each box's value at the last Start — how a change is noticed in
        #: an app whose box has no hook (`hooked_boxes`, set by attach).
        self.box_seen: Dict[str, str] = {}
        self.hooked_boxes: set = set()
        #: What the settings tabs last put in each box beside Start as the
        #: CAMERA's value (box_shows_camera) — not the user's word, so Start
        #: neither writes it nor says it "kept the camera's own" over it.
        #: About the connection.
        self.box_synced: Dict[str, str] = {}
        #: A box beside Start ("exposure", "gain", "frame_rate") changed
        #: while a camera change had the camera on the worker: its latest
        #: value, written by the UI thread once the change is done
        #: (_write_queued). About the connection: dropped at Disconnect.
        self.queued: Dict[str, Any] = {}
        #: The preset the camera was last put back to (or saved as): its
        #: name, settings and area as they were then — what a run's camera
        #: record compares the camera with at Start, to say the preset only
        #: while nothing has changed since. About the connection.
        self.preset_in_use: Optional[Dict[str, Any]] = None
        #: The latest run's camera record (<run>_camera.json), or None.
        self.record_path: Optional[Path] = None
        #: A TRIGGERED run's books and its trigger thread (council_core.
        #: triggered.TriggerRun) while it runs, else None; the last one,
        #: for what Stop and the live line say after it.
        self.trigger_run: Any = None
        self.last_trigger_run: Any = None
        #: What arming the camera's own trigger changed (Start, an exact
        #: run), put back by Stop; None when nothing was armed.
        self.armed: Any = None
        #: The Downsample factor Typhon applied to the picture on screen
        #: (Frame.meta "reduce"): a box drawn on it is in pixels that many
        #: times larger on the camera.
        self.shown_reduce = 1
        #: The attached app's "Capture now (F9)" button and F9 shortcut,
        #: held so they live as long as the window. About the app.
        self.capture_button: Any = None
        self.capture_key: Any = None
        #: What Stop could not put back after an exact run, or "".
        self.disarm_note = ""
        #: A "Typhon (plugins)" run's triggering slot (the plugin host's
        #: TriggerSlot: the triggering plugin's part of Start and Stop,
        #: plugin design 3.6) while the run lasts, else None. Today's
        #: Typhon never has one.
        self.trigger_slot: Any = None
        #: The latest run of SEVERAL cameras (one Start for every connected
        #: camera, `_start_rig`): its top folder, name, each camera's folder
        #: and whether it is still capturing — or None. About the window:
        #: the slider follows the active camera's folder of it, and a Start
        #: given that folder saves beside the run again, not inside it.
        self.rig_run: Optional[Dict[str, Any]] = None
        #: The small live pictures of the cameras that are not the active
        #: one (council_qt.widgets.camera_tiles), when the app has a live
        #: view. About the app, like the reviewer.
        self.tiles: Any = None

    def clear(self) -> None:
        self.device = None
        self.session = None
        self.info = None
        self.folder = None
        self.run = ""
        self.raw_path = None
        self.reported = True
        self.network = False
        self.capturing = False
        self.previewing = False
        self.preview_retry_at = 0.0
        self.idle = ""
        self.idle_reason = ""
        self.stream_started = False
        self.rate_note = ""
        self.rate_note_until = 0.0
        self.run_note_until = 0.0
        self.run_note = ""
        self.shown_aoi = None
        self.job = None
        self.as_connected = {}
        self.as_connected_triggers = {}
        self.connect_listing = None
        self.quiet_reason = None
        self.run_waited = ""
        self.camera_set = {}
        self.box_synced = {}
        self.queued = {}
        self.preset_in_use = None
        self.record_path = None
        self.trigger_run = None
        self.last_trigger_run = None
        self.armed = None
        self.shown_reduce = 1
        self.disarm_note = ""
        self.trigger_slot = None


#: Every camera this window runs (council_core.camera_rig): a slot per camera
#: holding the fields _Live.clear() resets, and the rig holding the rest —
#: the app's. _LIVE is the one-camera object of before as a VIEW over it:
#: per-connection names go to the active slot, app-level names to the rig,
#: so every function here and every caller runs unchanged. _Live above still
#: declares every field; the split is read off it (camera_rig.split_fields).
from council_core import camera_rig as _camera_rig  # noqa: E402
# Downsample's and the trigger set-up's code, loaded with this module: until
# stage P3 row 3 took them out of capture.py's imports they came with the
# capture code, so today's Settings > Python Scripts list showed them loaded
# from the start — and does again (P3 review). Both use the standard library
# only; the functions here still import them where they use them.
from council_core import reduce as _reduce  # noqa: E402,F401
from council_core import triggered as _triggered  # noqa: E402,F401

_RIG = _camera_rig.Rig(_Live)
_LIVE = _camera_rig.LiveView(_RIG)
_LOCK = threading.Lock()
_STAMPS = itertools.count(1)
#: How deep the UI thread is in work on a camera that is not the active one
#: (_on_slot): what it announces is not the active camera's news.
_ASIDE = {"depth": 0}


# ======================================================================
# Finding and opening
# ======================================================================
def list_cameras() -> Dict[str, Any]:
    """Every camera on the machine, and why any backend was skipped.

    The notes matter as much as the list. An empty list with no explanation
    sends a user to check cables when the real answer is that an SDK was never
    installed — so `notes` says which backend was skipped and what to install,
    and a pypylon that enumerates nothing names the CoaXPress frame grabber.
    """
    from council_core import cameras

    host = _plugin_host()
    if host is None:
        # Every kind the set-up ticked (a Basler beside an EVK4, Andy 16
        # November); a set-up from before that ticked one.
        kinds = _current_kinds()
        chosen = _backends_for(kinds)
        found = cameras.discover(chosen)
        if chosen is not None and not any(
                c.backend in kinds for c in found.cameras):
            # Set up for a camera this PC has none of (its SDK missing, or
            # none plugged in): look for every kind rather than show only
            # the simulated ones. The Council PC's Prophesee set-up, copied
            # with an exported Typhon, hid the lab PC's Basler (13 November).
            every = cameras.discover(None)
            if any(not c.backend == "simulated" for c in every.cameras):
                every.notes.insert(0, (
                    f"This app is set up for "
                    f"{_kinds_words(kinds)}, but none was "
                    f"found, so every kind of camera was searched. Click "
                    f"Camera setup to tick the cameras this PC has."))
                found = every
    else:
        # A "Typhon (plugins)" project: the camera plugins it runs, less
        # the families its set-up did not tick — the same scan, the same
        # notes (plugin design 2.4 items 3 and 15).
        found = host.discover_cameras()
    _LIVE.found = found
    rows = [_row(i, c) for i, c in enumerate(found.cameras)]
    if host is not None:
        rows = _in_use(rows, found.cameras)
    # A LIST, not a joined string. These go to a listbox port, whose
    # set() iterates what it is given -- a string becomes one row PER
    # CHARACTER, which is exactly what it did the first time this ran
    # against a real camera: the panel showed "p", "r", "o", ...
    notes = list(found.notes) + (list(host.notes) if host is not None
                                 else [])
    notes = notes or ["Every backend was searched."]
    if found.cameras:
        summary = f"{len(found.cameras)} camera(s) found."
    else:
        summary = "No cameras found — see the notes."
    _console([summary] + [f"  {r}" for r in rows] + [f"  note: {n}"
                                                      for n in notes]
             + _scan_context(host))
    return {"rows": rows, "summary": summary, "notes": notes}


def _scan_context(host: Any) -> List[str]:
    """Where the scan looked, for the Command Prompt: which Python ran it
    (check.bat and a double-clicked run.bat can find different ones), which
    camera the app is set up for (a Prophesee set-up never searches for a
    Basler), and pypylon's GenTL path. Never raises."""
    import sys
    out = [f"  scanned with Python {sys.version.split()[0]} at "
           f"{sys.executable}"]
    try:
        if host is not None:
            out.append("  plugin Typhon: the camera plugins it runs were "
                       "searched")
        else:
            kinds = _current_kinds() or []
            if not kinds:
                said = "no camera chosen (every backend searched)"
            elif kinds == ["prophesee"]:
                said = ("Prophesee (Basler cameras are NOT searched; "
                        "run Camera setup and tick Basler)")
            elif kinds == ["basler"]:
                said = "Basler (Basler and simulated cameras searched)"
            else:
                said = (f"{_kinds_words(kinds)} (those and the simulated "
                        f"cameras searched)")
            out.append("  set up for: " + said)
        import os
        from council_core import pylon_env
        path = os.environ.get(pylon_env.ENV, "")
        out.append(f"  {pylon_env.ENV}: {path or '(not set)'}")
    except Exception:                                   # noqa: BLE001
        pass
    return out


#: Frames smaller than this are not worth a disk test before a run (an
#: EVK4's pictures, the simulated cameras).
SPEED_CHECK_MIN_BYTES = 8_000_000
#: MB written by the test before a run.
SPEED_CHECK_MB = 256


def _frame_bytes(device: Any) -> int:
    """One frame's size as Typhon saves it (8-bit pixels as one byte,
    10-16-bit as two, RGB/BGR8 as three), from the camera's area and pixel
    format; 0 when the camera cannot say."""
    try:
        roi = device.roi()
        pixels = int(roi.w) * int(roi.h)
    except Exception:                                   # noqa: BLE001
        return 0
    fmt = ""
    value = getattr(device, "_value", None)
    if callable(value):
        try:
            fmt = str(value("PixelFormat", "") or "")
        except Exception:                               # noqa: BLE001
            fmt = ""
    upper = fmt.upper()
    if upper.startswith(("RGB", "BGR")) and upper.endswith("8"):
        per = 3
    elif not fmt or upper.endswith("8"):
        per = 1
    else:
        per = 2
    return pixels * per


def _speed_check(out: Path, device: Any, fps: float) -> str:
    """Time the save folder before a run of big frames (council_core.
    save_speed), print what it found in the Command Prompt, and return a
    warning for the summary when the camera's rate is more than the folder
    keeps up with; "" otherwise. Never raises."""
    import os

    try:
        from council_core import capture, save_speed

        if os.environ.get(save_speed.OFF_ENV, "").strip() not in ("", "0"):
            return ""
        size = _frame_bytes(device)
        if size < SPEED_CHECK_MIN_BYTES or _on_network_share(out):
            return ""
        result = (save_speed.measured(out)
                  or save_speed.measure(out, SPEED_CHECK_MB))
        lines = save_speed.words(result, size, float(fps or 0.0),
                                 capture.WRITE_BUDGET_BYTES)
        _console(lines)
        return lines[2] if len(lines) > 2 else ""
    except Exception:                                   # noqa: BLE001
        return ""


def _console(lines) -> None:
    """The camera list and any open failure, in the Command Prompt the app
    was started from too (council_core.pylon_env.console), so a camera
    problem can be read there without the window (Andy, 13 November)."""
    try:
        from council_core import pylon_env
        for line in lines:
            pylon_env.console(str(line))
    except Exception:                                   # noqa: BLE001
        pass


def _backends_for(choice: Any):
    """The backends to search for a set-up app, or None for all of them.

    `choice` is one kind ("basler", "prophesee") or a list of the kinds the
    set-up ticked (a Basler beside an EVK4, Andy 16 November 2026).

    An app set up for a Basler has no business reporting that the Metavision
    SDK is missing — that note is noise to someone who will never plug in an
    event camera. The simulated cameras stay in every list: they are how the
    app is explored before the hardware arrives.
    """
    from council_core import cameras

    kinds = [choice] if isinstance(choice, str) else list(choice or [])
    out = []
    if "basler" in kinds:
        out.append(cameras.BaslerBackend())
    if "prophesee" in kinds:
        out.append(cameras.EvkBackend())
    if not out:
        return None
    return out + [cameras.SyntheticBackend()]


def _current_kinds() -> Optional[List[str]]:
    """The built-in camera kinds today's Typhon is set up for, in order
    (camera_setup.json's ticked families, or its one camera), or None."""
    from council_core import camera_setup

    path = _LIVE.setup_path
    kinds = camera_setup.builtin_choices(path) if path is not None else None
    if not kinds:
        choice = current_choice()
        kinds = [choice] if choice else None
    return kinds


def _kinds_words(kinds: Any) -> str:
    """"Prophesee", "Basler and Prophesee": the kinds, as the notes say them."""
    words = [str(k).title() for k in kinds or []]
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


# ======================================================================
# A "Typhon (plugins)" project (typhon-plugins branch, stage P2 rows 3-4)
# ======================================================================
#: A "Typhon (plugins)" project keeps its plugin list in this file beside
#: camera_setup.json (council_core.plugin_lists.PROJECT_FILE; a test checks
#: they agree). Named here, never imported: today's Typhon must not import
#: the plugin system, nor list it among its Python Scripts.
_PLUGIN_LIST_FILE = "typhon_plugins.json"


def _plugin_project() -> Optional[Path]:
    """The attached app's project folder when it is a "Typhon (plugins)"
    project — one whose folder holds its plugin list — else None (today's
    Typhon, and every app that never attached)."""
    path = _LIVE.setup_path
    if path is None:
        return None
    project = Path(path).parent
    try:
        return project if (project / _PLUGIN_LIST_FILE).is_file() else None
    except OSError:
        return None


def _plugin_host() -> Any:
    """The rig's plugin host with this app's project open, for a "Typhon
    (plugins)" project: its cameras are scanned, opened and set up through
    the camera plugins it runs (plugin design 2.4 items 3 and 15). None for
    today's Typhon, which never makes the host."""
    project = _plugin_project()
    if project is None:
        return None
    host = _RIG.plugins
    have = host.project_dir
    if have is None or Path(have).resolve() != project.resolve():
        host.open_project(project)
    if host.camera_values_fn is None:
        # Set-ups (plugin API 1.3): a plugin contributing "setups" reads
        # and applies camera settings through the window's own Apply.
        host.camera_values_fn = _setup_camera_values
        host.apply_camera_fn = _setup_apply_camera
    return host


#: How long a set-up waits for a camera whose stream must restart for a
#: change (the settings window's Apply answers later; a set-up applies
#: camera after camera, so it waits for each).
SETUP_WAIT_SECONDS = 20.0


def _setup_slot(camera: str) -> Any:
    try:
        slot = _RIG.slot(str(camera))
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"there is no camera slot {camera!r}") from exc
    if slot.device is None:
        raise RuntimeError(f"{slot.name} has no camera open")
    return slot


def _setup_camera_values(camera: str, keys: Optional[List[str]] = None
                         ) -> Dict[str, Any]:
    """Camera slot `camera`'s settings now, key: value (only `keys` when
    given) — what a set-up plugin reads (plugin API 1.3)."""
    slot = _setup_slot(camera)
    try:
        described = slot.device.settings()
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"{slot.name} did not describe its settings: "
                           f"{_said(exc)}") from exc
    wanted = set(keys) if keys is not None else None
    return {s.key: s.value for s in described
            if wanted is None or s.key in wanted}


def _setup_apply_camera(camera: str, values: Dict[str, Any]) -> str:
    """`values` written to camera slot `camera` as the settings window's
    Apply writes a set (apply_camera_settings), for a set-up plugin (API
    1.3). The slot is made active for the write and the one shown before
    is shown again; a change that restarts the stream is waited for.
    Refused while any camera captures."""
    if _rig_capturing() or any(getattr(s, "capturing", False)
                               for s in _RIG.connected()):
        raise RuntimeError("stop the capture first: a set-up changes no "
                           "camera during a run")
    slot = _setup_slot(camera)
    shown = _RIG.active
    if slot is not shown and _LIVE.job is not None:
        raise RuntimeError(f"{shown.name} is busy with a change — wait for "
                           f"it, then try again")
    if slot is not shown:
        _RIG.select(slot.name)
    try:
        out = apply_camera_settings(dict(values))
        job = _LIVE.job
        if out.get("pending") and job is not None:
            if not job.done.wait(SETUP_WAIT_SECONDS):
                raise RuntimeError(
                    f"{slot.name} is still restarting its stream after "
                    f"{SETUP_WAIT_SECONDS:g} s; the result will show later")
            out = _finish_job(job, raise_errors=True)
    finally:
        if slot is not shown and _LIVE.job is None:
            _RIG.select(shown.name)
    said = str(out.get("summary") or "")
    if not out.get("ok", True):
        raise RuntimeError(said or f"{slot.name} did not take the settings")
    return said


def _in_use(rows: List[str], infos: List[Any]) -> List[str]:
    """The scan's rows, a camera this window has open marked "in use as
    cam2" (multi-camera design 2.2) — once the rig has a second camera
    slot. A one-camera window's rows read as they always have."""
    if len(_RIG) < 2:
        return rows
    out = []
    for row, info in zip(rows, infos):
        slot = _RIG.holding(info)
        out.append(f"{row} · in use as {slot.name}" if slot is not None
                   else row)
    return out


def _name_in_rig(host: Any, info: Any) -> str:
    """Give the camera just connected in the active slot its name in the
    rig (the plugin host's name_camera); "" when all went well, else what
    to say. Never in the way of the camera: whatever goes wrong is said."""
    try:
        return host.name_camera(_RIG.active.name, info)[1]
    except Exception as exc:                              # noqa: BLE001
        return f"the camera keeps the name {_RIG.active.name} — " \
               f"{type(exc).__name__}: {exc}"


def _held_names() -> Dict[str, str]:
    """Every camera this window has open, by the key it was found by: its
    name in the rig (the families wizard's scans: "in use as cam2")."""
    return {slot.info.key: slot.name for slot in _RIG
            if getattr(slot, "info", None) is not None}


def _current_families() -> Optional[List[str]]:
    """The camera families this app is set up for (camera_setup.json:
    a "Typhon (plugins)" project's ticked families, or the one camera of a
    single-choice file), or None when it was never set up.

    Private on purpose: the Designer offers a linked button every public
    function of this module, and this one, used by the plugins path only,
    made today's Typhon's link list one longer (P2 review)."""
    from council_core import camera_setup

    path = _LIVE.setup_path
    return camera_setup.load_families(path) if path is not None else None


def _needs_setup() -> bool:
    """Whether the attached app has never been set up: a "Typhon (plugins)"
    project asks for its families, today's Typhon for its one camera. A
    project set up with today's single choice is set up for both. A
    "Typhon (plugins)" project whose camera plugins with a set-up are all
    switched off has nothing to tick (only the simulated cameras, which
    need none), so it is not asked at every start."""
    if _plugin_project() is not None:
        if _current_families() is not None:
            return False
        try:
            host = _plugin_host()
            return host is None or bool(host.family_plugins())
        except Exception:                                 # noqa: BLE001
            return True              # cannot tell: ask, as a new app is
    return current_choice() is None


def _picked(selection: Any) -> str:
    """A listbox port's value is its SELECTION (a list); accept a str too."""
    if isinstance(selection, (list, tuple)):
        return str(selection[0]).strip() if selection else ""
    return str(selection if selection is not None else "").strip()


def _row(index: int, info: Any) -> str:
    """One line in the camera list.

    The INDEX is at the front and is what `connect` resolves on. Two identical
    cameras with no serial produce identical labels, and picking between them
    by matching label text would open whichever came first — the "recover an
    identifier from display text" defect this codebase keeps finding.
    """
    return f"{index + 1}. {info.label} · {info.kind}"


def _chosen(which: Any) -> Any:
    """Resolve a list selection to a camera, WITHOUT parsing the label.

    Accepts the row's position (an int, or the "3." that a listbox hands back
    as text), or an exact camera key. It never tries to reconstruct a camera
    from the descriptive part of the row, because that part is not unique.
    """
    found = _LIVE.found
    if found is None or not found.cameras:
        raise RuntimeError("scan for cameras first")

    # A LISTBOX PORT'S VALUE IS ITS SELECTION, AND THAT IS A LIST. The
    # generated handler passes self.ports.cameras.get() straight in, and
    # str() of a list is "['1. ...']" — which parses as no camera at all.
    # frame_classes._picked is the same rule for the same reason.
    raw = _picked(which)
    if not raw:
        raise RuntimeError("choose a camera in the list first")

    head = raw.split(".", 1)[0].strip()
    if head.isdigit():
        position = int(head) - 1
        if 0 <= position < len(found.cameras):
            return found.cameras[position]
        raise RuntimeError(f"there is no camera {head} in the list")

    for info in found.cameras:
        if info.key == raw:
            return info
    raise RuntimeError(f"{raw!r} is not one of the cameras found")


def _open_in_slot(host: Any, info: Any) -> Any:
    """Open camera `info` for the active slot: through the camera layer
    (today's Typhon), or a "Typhon (plugins)" project's camera plugin."""
    from council_core import cameras

    if host is None:
        try:
            return cameras.open_camera(info)
        except Exception as exc:
            _console([f"could not open {info.label}: {exc}"])
            raise
    # A "Typhon (plugins)" project opens through the camera plugin of the
    # camera's family, which confirms onto the slot what the camera can do
    # (plugin design 3.4). A camera another slot of this window holds is
    # refused before anything opens (connect): a second open fails on real
    # hardware (the emulator allows it).
    slot = _RIG.active
    other = _RIG.holding(info)
    if other is not None and other is not slot:
        raise RuntimeError(f"that camera is in use as {other.name} — "
                           f"disconnect it there first")
    try:
        return host.open_camera(info, camera=slot.name)
    except Exception as exc:
        _console([f"could not open {info.label}: {exc}"])
        raise


def _another_slot() -> Any:
    """Make an empty camera slot the active one, for a second (third, ...)
    camera; returns the slot that was active, to go back to if the camera
    does not open (_back_to). Refused while any camera is recording or
    busy with a change, and past camera_rig.MAX_SLOTS cameras."""
    for slot in _RIG.connected():
        if slot.capturing:
            raise RuntimeError(f"{slot.name} is capturing — Stop before "
                               f"connecting another camera")
        if slot.job is not None:
            raise RuntimeError(f"{slot.name} is busy with a change — wait "
                               f"for it, then connect")
    before = _RIG.active
    empty = next((s for s in _RIG.slots if s.device is None), None)
    if empty is None:
        if len(_RIG) >= _camera_rig.MAX_SLOTS:
            raise RuntimeError(f"Typhon runs at most "
                               f"{_camera_rig.MAX_SLOTS} cameras at once — "
                               f"disconnect one first")
        empty = _RIG.add_slot()
    _RIG.select(empty.name)
    return before


def _back_to(before: Any) -> None:
    """A second camera did not open: the camera that was active is again,
    and the empty slot made for the new one goes."""
    tried = _RIG.active
    if before in _RIG.slots:
        _RIG.select(before.name)
    if tried is not _RIG.active and tried.device is None:
        try:
            _RIG.remove_slot(tried.name)
        except ValueError:
            pass


def connect(which: Any) -> Dict[str, Any]:
    """Open the chosen camera and report what it is."""
    from council_core import cameras, capture

    # An app that never attached (no live view, a script) warms here; one
    # that did is warm already, and this costs nothing.
    capture.warm_in_background()
    host = _plugin_host()
    named = ""
    with _LOCK:
        info = _chosen(which)
        held = _RIG.holding(info)
        if held is not None:
            raise RuntimeError(f"that camera is already open — in use as "
                               f"{held.name}; pick another one in the list, "
                               f"or disconnect it first")
        # ANOTHER CAMERA (Andy, 16 November 2026): with one already open,
        # this one goes into a slot of its own and becomes the active one;
        # the first keeps running. Refused while a run is recording.
        before = _another_slot() if _LIVE.device is not None else None
        try:
            device = _open_in_slot(host, info)
        except BaseException:
            if before is not None:
                _back_to(before)
            raise
        # What the camera says it is once open (an event camera's sensor is
        # read then, never at discovery — cameras.identify): the identity
        # presets and the run's camera record use.
        opened = getattr(device, "info", None)
        if isinstance(opened, cameras.CameraInfo) and opened.key == info.key:
            info = opened
        _LIVE.device = device
        _LIVE.info = info
        _LIVE.session = capture.CaptureSession(device)
        _LIVE.reported = True
    if host is not None:
        # Its name in the rig (camera_rig.json): the same camera gets the
        # same name next time (multi-camera design 2.2). Outside the lock:
        # another window may hold the file's for a moment.
        named = _name_in_rig(host, info)

    limits = device.limits()
    area = device.roi()
    # DESCRIBED ONCE. The as-connected snapshot and every view told of the
    # Connect (the tabs build themselves from it, an open pop-out reads its
    # category) take the same description, read a moment apart: on an EVK4
    # each is every facility again, a USB round trip each (review: 132
    # facility calls for a Connect that made 46 before the tabs).
    described = _describe_or_none(device)
    _LIVE.as_connected = _snapshot_or_nothing(device, described)
    _LIVE.as_connected_triggers = _every_trigger_or_nothing(device)
    _LIVE.connect_listing = described
    try:
        _announce({"what": "connected",
                   "summary": f"Connected to {info.label}."})
    finally:
        _LIVE.connect_listing = None
    said = f"Connected to {info.label}. Sensor {limits.width}x{limits.height}."
    binned = _binned_note(device)
    if binned:
        # A camera already binned (its own binning, or one a crash of an
        # earlier session left) sends smaller frames with Downsample Off:
        # said here, where the user looks first, not found in the files.
        said += f" Note: {binned}."
    if named:
        # Its name in the rig could not be kept (camera_rig.json damaged,
        # or not writable): said, never in the way of the camera.
        said += f" Note: {named}."
    others = [s.name for s in _RIG.connected() if s is not _RIG.active]
    if others:
        # Several cameras: which one this is, and what Start now does.
        said += (f" Connected as {_RIG.active.name}, beside "
                 f"{', '.join(others)}: Start records every connected "
                 f"camera; the dropdown under the picture shows each "
                 f"one, or all of them (Multicam).")
    _point_slider()
    _console([said])
    return {
        "summary": said,
        "area": _area_text(area),
        "sensor": f"{limits.width}x{limits.height}",
        # An event camera has no exposure and no gain. Reporting the real
        # range lets a panel hide what this sensor does not have rather than
        # show a control that cannot work.
        "has_exposure": limits.exposure_us[1] > 0,
        "has_gain": limits.gain[1] > 0,
        "kind": info.kind,
    }


def disconnect() -> Dict[str, Any]:
    """Stop grabbing, release the camera, forget it."""
    host = _plugin_host() if _LIVE.capturing else None
    if host is not None:
        # Disconnected in the middle of a "Typhon (plugins)" run: it is
        # over for its plugins, before its recording ends (see stop).
        host.run_stopped(camera=_RIG.active.name)
    with _LOCK:
        session = _LIVE.session
        job = _LIVE.job
        trig, armed = _LIVE.trigger_run, _LIVE.armed
        plug = _LIVE.trigger_slot
        _LIVE.clear()
    if job is not None:
        # A change still stopping or restarting the stream owns it until it
        # is done; closing under it would race its restart. Cancelled first,
        # so it does not start a stream that is about to be closed.
        job.cancelled = True
        job.done.wait(JOB_JOIN_SECONDS)
    if plug is not None:
        # A "Typhon (plugins)" run: its triggering plugin stops the books
        # and puts the camera's triggers back, before the camera closes.
        plug.abort()
        trig = armed = None
    if trig is not None:
        # Its thread fires the camera: stopped before the camera closes.
        trig.stop()
    if session is not None:
        if armed is not None:
            # Disconnect in the middle of an exact run: the camera's
            # triggers put back as they were before Start, not left armed.
            try:
                session.device.disarm_trigger(armed)
            except Exception:                             # noqa: BLE001
                pass
        session.close()
        _announce({"what": "disconnected", "summary": "Disconnected."})
    shown = _show_another()
    if shown:
        said = f"Disconnected. {shown}"
        return {"summary": said, "status": said}
    return {"summary": "Disconnected.", "status": ""}


def _show_another() -> str:
    """After the active camera was disconnected while others stay open:
    the first of them becomes the active one, and the views are told as
    for a Connect. The emptied slot stays, empty, for the next camera
    (_another_slot takes it). With no camera left, the first slot is the
    active one again, as in a new window. "" when no other camera is
    open."""
    others = _RIG.connected()
    if not others:
        if _RIG.slots and _RIG.active is not _RIG.slots[0]:
            _RIG.select(_RIG.slots[0].name)
        return ""
    _RIG.select(others[0].name)
    return _shown_now()


def _shown_now() -> str:
    """Tell every view the active camera changed — the settings tabs, the
    preset box and a settings window read it again, as after Connect — and
    point the slider at its folder; returns what to say."""
    _LIVE.reported = False
    reviewer = _LIVE.reviewer
    prep = getattr(reviewer, "prep", None)
    if prep is not None and callable(getattr(prep, "reset", None)):
        prep.reset()                  # the next camera may use other bits
    label = getattr(_LIVE.info, "label", "") or "the camera"
    said = f"Showing {_RIG.active.name}: {label}."
    _point_slider()
    _announce({"what": "connected", "summary": said})
    return said


def shutdown() -> Dict[str, Any]:
    """What `on_close` should call.

    A grab thread that outlives its window crashes the application on exit, so
    this joins it rather than merely dropping the reference — every camera's,
    when the window runs several.
    """
    while len(_RIG.connected()) > 1:
        disconnect()
    return disconnect()


# ======================================================================
# Capturing
# ======================================================================
#: How long Stop waits for queued frames before handing the UI back. Frames
#: still queued after that keep saving in the background, and the status line
#: counts them down; the app waits for them in full when it quits.
STOP_DRAIN_SECONDS = 1.0

#: How long Stop gives a trigger fired a moment before it to bring its frame
#: (the exposure and half a second, at most this).
STOP_TRIGGER_WAIT_SECONDS = 1.5

#: The grab loop's read timeout while an exact run has the camera armed,
#: and otherwise (capture.CaptureSession's own). Armed, nothing comes
#: between triggers, and a 1 s read held Stop up to a second (measured on
#: the test fake: session.stop 1.00 s of a 1.05 s Stop).
ARMED_READ_MS = 200
FREE_READ_MS = 1000


def start(folder: Any, exposure: Any = "", gain: Any = "",
          frame_rate: Any = None) -> Dict[str, Any]:
    """Begin the live view, and save every frame into `folder`.

    `folder` is the SAME folder the slider shows, which is what makes the
    slider a review of what is being captured.

    Each run writes under its own stamped name, so starting a second run into
    the same folder adds to it and can never overwrite the first — this module
    has no way to delete anything and should not have one. The name is
    RESERVED before anything else is written (_unique_run), so two windows
    starting in the same second into one folder cannot share it either, and
    every frame is created exclusively: a clash from any other cause stops
    the recording loudly, as a frame not saved, instead of replacing one.

    AN EVENT CAMERA ALSO RECORDS ITS .raw, started BEFORE the stream so the
    file holds the whole run (see EvkDevice.start_raw).

    EXPOSURE, GAIN AND FRAME RATE of 0 (or blank) leave the camera as it is —
    a spin box always has a number in it. A frame rate of 0 is the camera's
    own default: free-running for a frame camera, 20 ms windows for an EVK4.
    The FPS box also applies its rate the moment it changes
    (apply_frame_rate); Start passes it again, so a rate chosen before a
    camera was connected is not lost.

    A PRESET IS NEWER THAN A BOX NOBODY TOUCHED SINCE. A box is skipped —
    and the summary says so — when a preset or the settings window set the
    same thing on the camera after the box was last changed (START_BOXES).
    Before, picking "Bird bath" and pressing Start with the FPS box at its
    0 lifted the preset's frame-rate limit, and put an EVK4's picture
    window back to 20 ms (measured).

    THE RUN SAYS WHERE IT CAME FROM. <run>_camera.json is written beside
    the run's other files once the boxes are applied (council_core.
    camera_record): the camera, its area in sensor pixels, every setting,
    the preset when the camera is still as it left it, the app and the
    software. A record that cannot be written is said in the summary and
    the capture goes ahead.

    FROM THE PREVIEW. A frame camera's preview is stopped and the camera
    started again for the capture. An EVK4's stream is left running and the
    .raw opens inside it — restarting would carry stale decoder state into
    the capture (EvkDevice.restartable). Everything that can refuse (the
    folder, exposure, gain, the capture set-up) is checked BEFORE anything
    stops, so a refused Start leaves the picture running.

    A TRIGGERED RUN (the camera's capture set-up, council_core.triggered).
    "Triggered: exact": Start ARMS the camera's own trigger once the live
    view has stopped and before the record is read, so the record shows
    the trigger armed — FrameStart On from Software (Typhon fires it:
    Capture now, F9, the Timer) or from the camera's input (Line1 …) —
    and Stop puts every trigger back. "Triggered: snapshot": the camera
    free-runs as always and only the frames a trigger asks for are saved.
    Each trigger is a row of <run>_capture_triggers.csv; each saved frame
    says its trigger in the frames CSV. A hardware source Typhon cannot
    confirm the camera has is refused here, with why.

    DOWNSAMPLE (the set-up's too): set before Start — the camera's binning
    is set when Downsample is chosen, so the live view is already the
    picture the run saves; Typhon's own averaging happens as each frame is
    saved and shown. The run's records and frames CSV say the factor and
    how it was made.
    """
    folder = _rig_root(folder)
    if len(_RIG.connected()) > 1:
        # SEVERAL CAMERAS: one Start records every one (_start_rig).
        return _start_rig(folder, exposure, gain, frame_rate)
    return _start_one(folder, exposure, gain, frame_rate)


def _start_one(folder: Any, exposure: Any = "", gain: Any = "",
               frame_rate: Any = None, *, base: Optional[str] = None,
               speed: bool = True, budget: int = 0) -> Dict[str, Any]:
    """`start` for the active camera alone (see start). For a rig Start
    (_start_rig): `base`, the run's name already reserved for the rig;
    `speed` False, the folder timed for every camera at once; `budget`,
    this camera's share of the save budget in bytes (0: all of it)."""
    from council_core import capture

    session = _require_session()
    if _LIVE.capturing:
        raise RuntimeError("already capturing — stop first")
    _refuse_while_busy("start a capture")
    where = str(folder or "").strip().strip('"')
    if not where:
        raise RuntimeError("choose a folder to save frames into first")
    out = Path(where)
    if out.exists() and not out.is_dir():
        raise RuntimeError(f"{out} is a file, not a folder")
    setup = _capture_setup(session.device)
    # A "Typhon (plugins)" project (plugin design 3.6): the trigger set-up
    # is its triggering plugin's to check (its start check, below); the
    # core checks Downsample, its own. Today's Typhon makes no host.
    host = _plugin_host()
    problem = (_capture_problem(session.device, setup) if host is None
               else _downsample_problem(session.device, setup))
    if problem:
        raise RuntimeError(problem)
    # Every run-hook plugin's check_start, before anything is changed,
    # stopped or reserved — a reason refuses this Start.
    given = base
    base = base or time.strftime("%Y%m%d_%H%M%S")
    if host is not None:
        host.register_run_files()
        if setup.triggered and host.trigger_plugin() is None:
            raise RuntimeError(f"Start refused — {_a_run(setup)} needs the "
                               f"Triggering plugin (typhon.trigger), which "
                               f"this project does not run now — switch it "
                               f"on, or choose Capture: Continuous")
        refused = host.check_start(_run_plan(host, base, out, session.device,
                                             setup))
        if refused:
            raise RuntimeError("Start refused — " + "; ".join(refused))
    waits_for = _waits_for_trigger(session.device, setup)

    for box, value in (("exposure", exposure), ("gain", gain),
                       ("frame_rate", frame_rate)):
        # A box whose value differs from the last Start's was changed in
        # between — the only way to know it in an app with no port hooks
        # (a Tk build). A hooked box (attach, Qt) was stamped WHEN it was
        # changed, which may be before a preset: not re-stamped as now.
        text = str(value if value is not None else "").strip()
        if (box not in _LIVE.hooked_boxes and box in _LIVE.box_seen
                and _LIVE.box_seen[box] != text):
            _box_changed(box)
        _LIVE.box_seen[box] = text
    kept = []
    for box, value, write in (("exposure", exposure, set_exposure),
                              ("gain", gain, set_gain)):
        if _box_given(value):
            if _box_is_newer(box):
                write(value)
            elif not _box_shows_camera(box, value):
                kept.append(box)
    if frame_rate is not None and str(frame_rate).strip():
        if _box_is_newer("frame_rate"):
            set_frame_rate(frame_rate)
        elif not _box_shows_camera("frame_rate", frame_rate):
            kept.append("frame rate")

    device = session.device
    restartable = getattr(device, "restartable", True)
    if _stream_dead(session):
        raise RuntimeError(_DEAD_STREAM)
    # The live view's measured rate: how long a snapshot trigger waits for
    # its frames before it says "no frame".
    rate = float(session.stats().rate or 0.0) if session.running else 0.0
    # RESERVED, and the recorder OPENED, before anything stops: a folder
    # that cannot be written is refused with the picture still running,
    # like every other refusal. The reservation's CSV stays open and the
    # recorder writes through it (capture.claim_run): closed and opened
    # again, a program that briefly took the new file without sharing made
    # Start fail after the live view had stopped (measured).
    # Before anything is written: how fast this folder saves, against the
    # frame size (once per folder per session; big frames only).
    speed_warning = _speed_check(out, device, rate) if speed else ""
    try:
        run, claim = (_claim_run(out, given) if host is None else
                      _claim_run(out, given or base))
    except OSError as exc:
        raise RuntimeError(f"cannot save frames into {out}: {exc}") from exc
    recorder = capture.run_recorder(out, run, claim)
    recorder.budget_bytes = int(budget or 0)
    armed = None
    trig = None
    active = None
    plug = None
    plugin_notes: List[str] = []
    if host is not None:
        # The run in progress, as its plugins see it: its end record
        # carries their blocks and faults (plugin design 3.9, 3.10).
        active = host.begin_run(run, {_RIG.active.name: out})
        recorder.end_blocks = host.end_blocks(active, _RIG.active.name)
    try:
        if host is not None and getattr(device, "capture", None) is not None:
            # The triggering plugin's part of this run (plugin design 3.6):
            # each trigger step below is its, in the core's order —
            # TriggerRun's books driven by the rig, the camera reached
            # through its facets.
            plug = host.trigger_slot(_RIG.active.name)
            if plug is None and setup.triggered:
                raise RuntimeError(f"Start refused — {_a_run(setup)} needs "
                                   f"the Triggering plugin (typhon.trigger), "
                                   f"which could not be had now")
        if host is not None:
            # A built-in plugin's frame stage, after the core's Downsample,
            # guarded on the recording path (plugin design 3.8): asked
            # before anything stops; a stage that cannot be had refuses.
            staged = host.frame_stages(_RIG.active.name, session)
            if staged is not None:
                recorder.frame_stage = staged
        recorder.open()
        if session.running and restartable:
            _stop_preview(session)
        elif restartable:
            _release_dead_stream(session)
        # Downsample made by the camera's binning, checked against the
        # binning the camera has now (BaslerDevice.check_downsample): a run
        # is never recorded as binned while the camera sends full frames.
        # A "Typhon (plugins)" project asks the camera's Binning facet.
        downsample_note = (_check_downsample(device) if host is None
                           else _check_binning(host, device))
        if downsample_note:
            setup.downsample = int(getattr(getattr(device, "capture", None),
                                           "downsample", 1) or 1)

        # READ after the boxes beside Start were applied and before the
        # run's recording begins — the camera as every picture of this run
        # will have it — and WRITTEN only once the capture has started, so
        # a Start that fails below leaves no record of a run that never
        # happened. Read BEFORE the switch below, not after it: an event
        # camera's stream is already running, so from the switch on every
        # moment Start spends here is frames of the run, and reading every
        # setting of a real camera is the slow part of the record.
        # Compared with the preset in use BEFORE an exact run arms the
        # trigger: the trigger Typhon arms is the run's, not "the preset
        # changed".
        listing = _camera_listing(device)
        if setup.exact:
            armed = _arm(device, setup) if plug is None else plug.arm(setup)
            # An armed camera sends nothing between triggers: the grab loop
            # waits in short reads, so Stop is not held up to a second by
            # one (it notices Stop between reads).
            session.timeout_ms = ARMED_READ_MS
        made_by = None
        if host is not None:
            # What made the run: the camera record's "plugins" block.
            made_by, said_of = host.record_plugins(_RIG.active.name, device)
            plugin_notes.extend(said_of)
        content, record_note = _camera_record(
            run, device, listing,
            setup if getattr(device, "capture", None) is not None else None,
            armed, plugins=made_by,
            capture=(plug.record(run, setup, armed) if plug is not None
                     else None))
        if setup.triggered:
            if plug is None:
                trig = _trigger_run(setup, device, out, run, listing, rate)
            else:
                # The record gate: the plugin's books, guarded on the
                # recording path (plugin design 3.10).
                trig = plug.make_gate(run, out, setup,
                                      _listed_values(listing), rate, session)
            recorder.capture_info = trig.summary
        recorder.downsample_info = _downsample_record(device)
        # An event camera's .raw alone, unless "Save pictures while
        # recording" is ticked: the CSV rows, no PNGs (Andy, 17 November
        # 2026). A frame camera always saves its pictures.
        recorder.pictures = (not getattr(device, "records_raw", False)
                             or bool(getattr(device, "save_pictures", True)))
        # reset: this run's numbers only — frames the preview showed were
        # never meant to be saved, and counting them would read as frames the
        # capture lost. In the same step as the switch (see record_to).
        session.record_to(recorder, reset=True, gate=trig)
    except BaseException as exc:
        # Refused before the recording began: let go of the reservation's
        # CSV (it stays, header only, and keeps the name taken), and put
        # an armed trigger back.
        _undo_start(device, plug, trig, armed)
        recorder.close()
        if active is not None:
            host.abandon_run(active)
        if isinstance(exc, OSError):
            raise RuntimeError(
                f"cannot save frames into {out}: {exc}") from exc
        raise

    raw = None
    if getattr(device, "records_raw", False):
        try:
            raw = device.start_raw(out / f"{run}_events.raw")
        except Exception as exc:                          # noqa: BLE001
            session.record_to(None)
            _undo_start(device, plug, trig, armed)
            if active is not None:
                host.abandon_run(active)
            raise RuntimeError(f"cannot record the raw file: {exc}") from exc
    _LIVE.folder = out
    _LIVE.run = run
    _LIVE.raw_path = raw
    _LIVE.reported = False
    _LIVE.network = _on_network_share(out)
    if not session.running:
        _prepare(device, recording=True)
        try:
            session.start()
        except Exception:
            if raw is not None:
                try:
                    device.stop_raw()
                except Exception:                         # noqa: BLE001
                    pass
            session.record_to(None)
            _undo_start(device, plug, trig, armed)
            if active is not None:
                host.abandon_run(active)
            raise
        _started_stream(session)
    if plug is not None:
        # The triggering plugin's step: the camera's edge count once it can
        # take a trigger (on the recording path: a fault ends the run).
        plugin_notes.extend(plug.ready())
    elif trig is not None and armed is not None and not trig.typhon_fires:
        # The camera's edge count starts once it can take a trigger: the
        # edges before that (arming, the record read, the stream starting)
        # triggered nothing.
        _count_from_ready(device, armed)
    if active is not None:
        # The recording has begun: each run-hook plugin's on_run_started,
        # best effort — a fault is said below, the capture carries on
        # (plugin design 3.6, 3.10) — before the trigger source starts.
        plugin_notes.extend(host.run_started(active))
    if trig is not None:
        # After the stream: the first trigger waits for the camera to say
        # it is ready (a trigger fired before that is lost — measured).
        if plug is None:
            trig.start()
        else:
            plugin_notes.extend(plug.start())
    _LIVE.trigger_run = trig
    _LIVE.last_trigger_run = trig
    _LIVE.armed = armed
    _LIVE.trigger_slot = plug
    _LIVE.capturing = True
    _LIVE.previewing = False
    # The run's own silence, if any, is asked about afresh: a reason left
    # from the live view's was said after a Stop that came within a tick.
    _LIVE.quiet_reason = None
    _LIVE.run_waited = ""
    record = None
    if content is not None:
        record, record_note = _save_camera_record(out, run, content)
    _LIVE.record_path = record

    said = f"Capturing into {out}."
    if plug is None:
        said += _capture_words(setup, armed, device)
    else:
        said += plug.words(setup, armed) + _downsample_start_words(device)
    if downsample_note:
        said += f" {downsample_note[0].upper()}{downsample_note[1:]}."
    if raw is not None:
        said += f" Raw: {raw.name}."
    if record_note:
        said += f" {record_note}"
    if kept:
        said += (f" Kept the camera's own {' and '.join(kept)}: a preset or "
                 f"the settings window set {'it' if len(kept) == 1 else 'them'}"
                 f" after the box beside Start was last changed.")
    if _LIVE.network:
        said += (" This folder is on a network share — save to a local "
                 "folder and copy the run afterwards, or frames will be "
                 "skipped.")
    if waits_for:
        said += f" The camera waits for {waits_for} before each frame."
    if speed_warning:
        said += " " + speed_warning
    stack = getattr(recorder, "raw_stack", None)
    if stack is not None:
        raw_said = (f"Saving raw into {stack.path.name}: the pictures appear "
                    f"once converted to PNG after Stop (python "
                    f"_council/council_core/raw_frames.py "
                    f"\"{out}\").")
        said += " " + raw_said
        _console([raw_said])
    if plugin_notes:
        said += " " + " ".join(note if note.endswith(".") else note + "."
                               for note in plugin_notes)
    _capture_button_state()
    # A settings window greys out what a capture refuses (the area, a
    # preset, a setting the stream is in the way of) from this.
    _announce({"what": "capturing", "summary": said})
    return {"summary": said, "folder": str(out), "run": run,
            "raw": str(raw) if raw is not None else "",
            "record": str(record) if record is not None else ""}


def stop() -> Dict[str, Any]:
    """End the run. Returns whether the grab thread actually stopped.

    A frame camera is stopped. An EVK4 keeps streaming: its PNGs stop and
    its .raw is closed inside the running stream (EvkDevice.finish_raw), so
    the next capture or the preview carries on without a restart. Saving the
    PNGs still queued is given STOP_DRAIN_SECONDS; anything left after that
    carries on in the background and the status line counts it down, so a
    slow disk never freezes the window.
    """
    if _rig_capturing():
        # A run of several cameras ends for every one of them (_stop_rig).
        return _stop_rig()
    return _stop_one()


def _stop_one() -> Dict[str, Any]:
    """`stop` for the active camera alone (see stop)."""
    session = _LIVE.session
    if session is None:
        return {"summary": "Not capturing."}
    if not _LIVE.capturing:
        if _LIVE.previewing:
            return {"summary": "Not capturing — that is the live view, and "
                               "nothing is being saved. Start capture saves."}
        return {"summary": "Not capturing."}
    _LIVE.capturing = False
    _LIVE.idle = "stopped"
    device = session.device
    trig, armed = _LIVE.trigger_run, _LIVE.armed
    plug = _LIVE.trigger_slot
    _LIVE.trigger_run = None
    _LIVE.armed = None
    _LIVE.trigger_slot = None
    if plug is not None:
        # A "Typhon (plugins)" run: its triggering plugin's step — the
        # source stopped, the last frames given their moment, an input
        # line's count ended before the stream (plugin design 3.6).
        plug.halt(lambda: session.stats().grabbed)
    elif trig is not None:
        # Fire nothing more, and give a trigger fired a moment ago its
        # frame before the stream ends (a Timer tick at the press of Stop
        # was "no frame" otherwise).
        trig.halt()
        trig.wait_pending(min(STOP_TRIGGER_WAIT_SECONDS,
                              trig.exposure_s + 0.5))
        if armed is not None and not trig.typhon_fires:
            # The edge count ends BEFORE the stream: an edge after
            # StopGrabbing triggers nothing, and was counted "missed".
            try:
                device.count_to_now(armed)
            except Exception:                             # noqa: BLE001
                pass
            if isinstance(armed, dict) and armed.get("counter"):
                _let_frames_land(session, device, trig)
    host = _plugin_host()
    restartable = getattr(device, "restartable", True)
    if host is not None and not restartable:
        # The run is over for its plugins (plugin design 3.6): no new
        # streamed file in it, and "run_stopped" told — before its
        # recording ends, so before each one's on_run_finished, which
        # comes with the run's end record once its last frame is on disk.
        # An event camera's stream runs on, so they hear of it now.
        host.run_stopped(camera=_RIG.active.name)
    if restartable:
        ended = session.stop()
        if host is not None:
            # As above, once a frame camera's stream has stopped: a
            # listener that hangs (bounded, plugin_host._tell) holds Stop
            # no longer than its limit and adds no frame to the run (P3
            # review: one that slept 6 s let the run record 6 s more).
            host.run_stopped(camera=_RIG.active.name)
        session.timeout_ms = FREE_READ_MS
        # The run's books closed before its recording ends, so its end
        # record (written as the last frame lands) has every trigger.
        _close_books(device, plug, trig, armed)
        session.record_to(None, drain_timeout=STOP_DRAIN_SECONDS)
    else:
        ended = True
        _close_books(device, plug, trig, armed)
        session.record_to(None, drain_timeout=STOP_DRAIN_SECONDS)
        finish = getattr(device, "finish_raw", None)
        if callable(finish):
            try:
                finish()
            except Exception as exc:                      # noqa: BLE001
                _LIVE.idle = (f"Stopped, but the raw file did not close "
                              f"cleanly: {exc}")
    _LIVE.disarm_note = ""
    if plug is not None:
        # The plugin's step: every trigger back as before Start (served out
        # even after a fault of its elsewhere, plugin design 3.10).
        _LIVE.disarm_note = plug.disarm()
    elif armed is not None:
        # Every trigger back as it was before Start: the live view runs
        # free again. What could not be put back is said with the result.
        _LIVE.disarm_note = _disarm(device, armed)
    _capture_button_state()
    stats = session.run_stats()
    # A run that saved nothing because the camera waited for a trigger says
    # so after Stop: "0 saved" alone read as a fault of the app.
    _LIVE.run_waited = (f"the camera waited for {_LIVE.quiet_reason} all "
                        f"run"
                        if _LIVE.quiet_reason and not stats.grabbed else "")
    if not ended:
        # The truth, not a hopeful message. Something is still holding the
        # camera, and the next start would be racing it.
        _announce({"what": "stopped",
                   "summary": "The camera did not stop cleanly."})
        return {"summary": "The camera did not stop cleanly.",
                "status": _stats_line(stats)}
    line = _stopped_line(session)
    _LIVE.run_note_until = time.monotonic() + RUN_NOTE_SECONDS
    _LIVE.run_note = ""            # this run's, read from the session
    _announce({"what": "stopped", "summary": line})
    return {"summary": line, "status": _stats_line(stats)}


#: How long the live line carries the last run's result after Stop.
RUN_NOTE_SECONDS = 10.0


def _close_books(device: Any, plug: Any, trig: Any, armed: Any) -> None:
    """A triggered run's books closed before its recording ends: today's
    (_end_triggers), or a "Typhon (plugins)" run's triggering plugin's."""
    if plug is not None:
        plug.close()
    else:
        _end_triggers(device, trig, armed)


# ======================================================================
# Several cameras in one window (Andy, 16 November 2026)
# ======================================================================
# Connect opens a second (third, fourth) camera into a slot of its own of
# the rig and makes it the active one; the others keep streaming, shown as
# small tiles (attach). Every one-camera function here acts on the ACTIVE
# camera through _LIVE; work on another camera runs that same code with
# that camera made active for the moment (_on_slot), on the UI thread, so
# nothing else sees the switch — except a camera change on a worker
# (_Job), and so nothing is switched while one runs.
#
# Each camera keeps its own capture set-up: a Basler triggered from its
# line saves only what it is triggered for, while an EVK4 beside it records
# all the time. One Start records every connected camera, each in its own
# mode; one Stop ends them all. A run of several cameras goes in
# <folder>/<run>/<camera>/ (multi-camera design 2.6), each camera folder
# laid out exactly as a one-camera run, with <run>_rig.json at the top
# (written at Start) and <run>_rig_end.json (at Stop). A one-camera run is
# saved exactly as before.

#: Between the event cameras' recordings opening and the frame cameras
#: starting, and between the frame cameras stopping and the event cameras'
#: recordings closing (multi-camera design 2.3: every exposure falls inside
#: the event cameras' files, with a quiet stretch at each end).
RIG_GAP_SECONDS = 0.1

#: The least save budget one camera of several is given.
RIG_MIN_BUDGET = 256 << 20

RIG_RECORD_SUFFIX = "_rig.json"
RIG_END_SUFFIX = "_rig_end.json"


@contextlib.contextmanager
def _on_slot(slot: Any):
    """Run the one-camera code on `slot`: it is the active camera for the
    moment, and what that code announces is not said to the views, which
    show the active camera. The active camera comes back afterwards."""
    before = _RIG.active
    if slot is before:
        yield slot
        return
    _RIG.active = slot
    _ASIDE["depth"] += 1
    try:
        yield slot
    finally:
        _ASIDE["depth"] -= 1
        _RIG.active = before if before in _RIG.slots else slot


def _streams_once(slot: Any) -> bool:
    """An event camera's (an EVK4's) stream: started once, never restarted;
    its recording opens and closes inside it."""
    return not getattr(slot.device, "restartable", True)


def _folder_key(path: Any) -> str:
    import os

    text = str(path or "").strip().strip('"')
    return os.path.normcase(os.path.abspath(text)) if text else ""


def _rig_folders() -> Dict[str, str]:
    """The latest rig run's folders by key: its top folder, each camera's,
    and the folder Start was given — each mapped to that last."""
    rr = _LIVE.rig_run
    if not rr:
        return {}
    root = str(rr["root"])
    keys = [root, str(rr["top"])] + [str(f) for f in rr["folders"].values()]
    return {_folder_key(k): root for k in keys}


def _rig_root(folder: Any) -> Any:
    """The folder Start saves into. After a run of several cameras the
    slider shows a camera's folder inside that run; a Start given that
    folder (the same box) saves beside the run again, not inside it."""
    return _rig_folders().get(_folder_key(folder), folder)


def _point_slider() -> None:
    """The slider shows the active camera's folder of the latest run of
    several cameras (multi-camera design 2.7), or that run's capture folder
    for a camera that was not in it — only while the box shows one of that
    run's folders: a folder the user chose is left alone."""
    rr = _LIVE.rig_run
    port = getattr(_LIVE.reviewer, "folder", None)
    if rr is None or port is None:
        return
    try:
        now = port.get()
    except Exception:                                     # noqa: BLE001
        return
    if _folder_key(now) not in _rig_folders():
        return
    want = str(rr["folders"].get(_RIG.active.name) or rr["root"])
    if _folder_key(now) != _folder_key(want):
        try:
            port.set(want)
        except Exception:                                 # noqa: BLE001
            pass


def _select_camera(name: str) -> Dict[str, Any]:
    """Show camera `name` in the main view (a click on its tile): the
    settings tabs, the boxes, the preset box, the slider and Capture now
    follow it. Its recording, if any, carries on as it was."""
    slot = _RIG.slot(str(name))
    if slot is _RIG.active:
        return {"summary": f"{slot.name} is already shown."}
    if slot.device is None:
        raise RuntimeError(f"{slot.name} has no camera open")
    if _LIVE.job is not None:
        raise RuntimeError(f"{_RIG.active.name} is busy with a change — "
                           f"wait for it, then switch")
    _RIG.select(slot.name)
    said = _shown_now()
    _capture_button_state()
    return {"summary": said}


def _rig_capturing() -> bool:
    rr = _LIVE.rig_run
    return bool(rr and rr.get("capturing"))


def _claim_rig_run(root: Path, base: str) -> str:
    """Reserve a run of several cameras: its folder <root>/<run>, made with
    exclusive creation (a folder already there, whoever made it, is taken
    and the next name tried), its name not that of any run already in
    `root` (capture.taken_runs). Raises OSError when it cannot."""
    from council_core import capture

    root.mkdir(parents=True, exist_ok=True)
    taken = capture.taken_runs(root)
    run = base
    for n in range(2, capture.RESERVE_TRIES + 2):
        if run not in taken:
            try:
                (root / run).mkdir()
                return run
            except FileExistsError:
                pass
        run = f"{base}_{n}"
    raise OSError(f"no free run name in {root} after "
                  f"{capture.RESERVE_TRIES} tries")


def _shared_budgets(slots: List[Any]) -> Dict[str, int]:
    """Each camera's share of the one save budget (capture.
    WRITE_BUDGET_BYTES), by the size of its frames — a 65 MB Basler frame
    needs far more room to wait in than an EVK4's picture — and never
    less than RIG_MIN_BUDGET (or an equal share, if that is less)."""
    from council_core import capture

    total = int(capture.WRITE_BUDGET_BYTES)
    weights = {s.name: max(_frame_bytes(s.device), 1 << 20) for s in slots}
    whole = sum(weights.values()) or 1
    least = min(RIG_MIN_BUDGET, total // max(1, len(slots)))
    return {name: max(least, total * w // whole)
            for name, w in weights.items()}


def _rig_speed_check(root: Path, slots: List[Any]) -> str:
    """save_speed's check before a run of several cameras: the folder timed
    once, against what every camera sends together (each one's frame size
    times its live rate). Said in the Command Prompt; returns a warning
    for the summary when they send more than the folder takes, else "".
    Never raises."""
    import os

    try:
        from council_core import capture, save_speed

        if os.environ.get(save_speed.OFF_ENV, "").strip() not in ("", "0"):
            return ""
        biggest, together = 0, 0.0
        for slot in slots:
            size = _frame_bytes(slot.device)
            session = slot.session
            rate = (float(session.stats().rate or 0.0)
                    if session is not None and session.running else 0.0)
            biggest = max(biggest, size)
            together += size * rate
        if biggest < SPEED_CHECK_MIN_BYTES or _on_network_share(root):
            return ""
        result = (save_speed.measured(root)
                  or save_speed.measure(root, SPEED_CHECK_MB))
        lines = save_speed.words(result)
        mb_s = float(result.get("mb_s") or 0.0)
        warning = ""
        if together > 0 and 0 < mb_s * 1e6 < together:
            fills = capture.WRITE_BUDGET_BYTES / (together - mb_s * 1e6)
            warning = (f"The cameras together send about "
                       f"{together / 1e6:,.0f} MB/s and this folder takes "
                       f"about {mb_s:,.0f} MB/s: the save queue fills in "
                       f"about {fills:,.1f} s, then frames are NOT saved.")
            lines.append(warning)
        _console(lines)
        return warning
    except Exception:                                     # noqa: BLE001
        return ""


def _start_rig(folder: Any, exposure: Any, gain: Any,
               frame_rate: Any) -> Dict[str, Any]:
    """One Start for every connected camera, each in its own capture
    set-up, into <folder>/<run>/<camera>/. The event cameras' recordings
    open first and the frame cameras start RIG_GAP_SECONDS later, so every
    exposure falls inside them (multi-camera design 2.3). The boxes beside
    Start are the active camera's: the others keep their own settings. A
    camera that refuses stops the ones already started, and Start is
    refused, saying which camera and why."""
    where = str(folder or "").strip().strip('"')
    if not where:
        raise RuntimeError("choose a folder to save frames into first")
    root = Path(where)
    if root.exists() and not root.is_dir():
        raise RuntimeError(f"{root} is a file, not a folder")
    slots = _RIG.connected()
    for slot in slots:
        if slot.capturing:
            raise RuntimeError(f"already capturing ({slot.name}) — stop "
                               f"first")
        if slot.job is not None:
            raise RuntimeError(f"{slot.name} is busy with a change — wait "
                               f"for it, then Start")
    # Event cameras first: their files open before any exposure.
    order = ([s for s in slots if _streams_once(s)]
             + [s for s in slots if not _streams_once(s)])
    active = _RIG.active
    speed_warning = _rig_speed_check(root, order)
    try:
        run = _claim_rig_run(root, time.strftime("%Y%m%d_%H%M%S"))
    except OSError as exc:
        raise RuntimeError(f"cannot save frames into {root}: {exc}") from exc
    top = root / run
    budgets = _shared_budgets(order)
    started: List[Any] = []
    said: List[str] = []
    for n, slot in enumerate(order):
        if n and _streams_once(order[n - 1]) and not _streams_once(slot):
            time.sleep(RIG_GAP_SECONDS)
        mine = slot is active
        try:
            with _on_slot(slot):
                out = _start_one(top / slot.name,
                                 exposure if mine else "",
                                 gain if mine else "",
                                 frame_rate if mine else None,
                                 base=run, speed=False,
                                 budget=budgets[slot.name])
        except Exception as exc:
            undone = []
            for done in reversed(started):
                try:
                    with _on_slot(done):
                        _stop_one()
                    undone.append(done.name)
                except Exception:                         # noqa: BLE001
                    pass
            note = (f" {', '.join(undone)} started and "
                    f"{'was' if len(undone) == 1 else 'were'} stopped "
                    f"again; what {'it' if len(undone) == 1 else 'they'} "
                    f"saved is in {top}." if undone else "")
            raise RuntimeError(f"Start refused — {slot.name}: "
                               f"{_said(exc)}.{note}") from exc
        started.append(slot)
        detail = str(out.get("summary") or "")
        head = f"Capturing into {top / slot.name}."
        detail = detail[len(head):].strip() if detail.startswith(head) \
            else detail
        said.append(f"{slot.name} ({_mode_of(slot)})"
                    + (f": {detail}" if detail else ""))
    _LIVE.rig_run = {"root": root, "run": run, "top": top,
                     "folders": {s.name: top / s.name for s in order},
                     "order": [s.name for s in order], "capturing": True}
    record_note = _write_rig_record(top, run, order, budgets)
    _point_slider()
    summary = (f"Capturing {len(order)} cameras into {top}. "
               + " ".join(x if x.endswith(".") else x + "." for x in said))
    if record_note:
        summary += f" {record_note}"
    if speed_warning:
        summary += f" {speed_warning}"
    _capture_button_state()
    _console([summary])
    return {"summary": summary, "folder": str(top), "run": run, "raw": "",
            "record": str(top / f"{run}{RIG_RECORD_SUFFIX}")}


def _mode_of(slot: Any) -> str:
    """A camera's capture set-up in a few words: "continuous",
    "Triggered: snapshot · Line1", or "event camera, records everything"."""
    setup = getattr(slot.device, "capture", None)
    if setup is None:
        return "event camera, records every event"
    try:
        return setup.short() if setup.triggered else "continuous"
    except Exception:                                     # noqa: BLE001
        return "continuous"


def _write_rig_record(top: Path, run: str, order: List[Any],
                      budgets: Dict[str, int]) -> str:
    """<run>_rig.json at the run's top, written once: every camera, its
    folder, its capture set-up and the order they started in. "" when
    written, else why not (said; never a reason to stop the run)."""
    from council_core import camera_record

    cameras_ = []
    for slot in order:
        info = slot.info
        setup = getattr(slot.device, "capture", None)
        cameras_.append({
            "name": slot.name,
            "label": str(getattr(info, "label", "") or ""),
            "kind": str(getattr(info, "kind", "") or ""),
            "backend": str(getattr(info, "backend", "") or ""),
            "model": str(getattr(info, "model", "") or ""),
            "serial": str(getattr(info, "serial", "") or ""),
            "folder": slot.name,
            "run": str(slot.run or run),
            "camera_record": f"{slot.name}/{slot.run or run}_camera.json",
            "capture": (dict(setup.as_record()) if setup is not None
                        else None),
            "records_every_event": setup is None,
            "save_budget_bytes": int(budgets.get(slot.name, 0))})
    record = {"kind": "typhon_rig_run", "version": 1, "run": run,
              "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "cameras": cameras_,
              "start_order": [s.name for s in order],
              "clock": ("the PC's clock only: without a trigger cable the "
                        "cameras' recordings line up to milliseconds at "
                        "best"),
              "host": _host_name(), "app": _app_identity(),
              "software": _software()}
    try:
        camera_record.write_once(top / f"{run}{RIG_RECORD_SUFFIX}", record)
        return ""
    except Exception as exc:                              # noqa: BLE001
        return (f"The run's rig record was not written ({type(exc).__name__}"
                f": {exc}); every camera's own record is in its folder.")


def _stop_rig() -> Dict[str, Any]:
    """One Stop for a run of several cameras: the frame cameras first, the
    event cameras' recordings RIG_GAP_SECONDS later (their files hold the
    last exposure), then <run>_rig_end.json."""
    rr = _LIVE.rig_run
    rr["capturing"] = False
    capturing = [s for s in _RIG.connected() if s.capturing]
    order = ([s for s in capturing if not _streams_once(s)]
             + [s for s in capturing if _streams_once(s)])
    lines: List[str] = []
    status = ""
    for n, slot in enumerate(order):
        if n and not _streams_once(order[n - 1]) and _streams_once(slot):
            time.sleep(RIG_GAP_SECONDS)
        with _on_slot(slot):
            out = _stop_one()
        lines.append(f"{slot.name}: {out.get('summary', '')}")
        if slot is _RIG.active:
            status = str(out.get("status") or "")
    note = _write_rig_end(rr)
    if not order:
        summary = "Not capturing — every camera of the run had ended."
    else:
        summary = (f"Stopped {len(order)} camera"
                   f"{'' if len(order) == 1 else 's'}. " + " ".join(lines))
    if note:
        summary += f" {note}"
    _capture_button_state()
    return {"summary": summary, "status": status or summary}


def _write_rig_end(rr: Dict[str, Any]) -> str:
    """<run>_rig_end.json, written once at Stop: each camera's counts as
    they were then (frames still landing are counted in each camera's own
    <run>_run_end.json once on disk)."""
    from council_core import camera_record

    counts = {}
    for name in rr.get("order", []):
        try:
            slot = _RIG.slot(name)
        except KeyError:
            counts[name] = {"note": "disconnected during the run"}
            continue
        session = slot.session
        if session is None:
            counts[name] = {"note": "disconnected during the run"}
            continue
        stats = session.run_stats()
        counts[name] = {k: getattr(stats, k) for k in (
            "grabbed", "recorded", "skipped", "waiting", "unsaved", "errors",
            "camera_gaps") if hasattr(stats, k)}
        counts[name]["line"] = _stats_line(stats)
    record = {"kind": "typhon_rig_run_end", "version": 1,
              "run": rr.get("run"),
              "stopped": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "cameras": counts,
              "note": ("counts at Stop; each camera's <run>_run_end.json has "
                       "its final numbers once its last frame is on disk")}
    try:
        camera_record.write_once(
            Path(rr["top"]) / f"{rr['run']}{RIG_END_SUFFIX}", record)
        return ""
    except Exception as exc:                              # noqa: BLE001
        return (f"The run's rig end record was not written "
                f"({type(exc).__name__}: {exc}).")


def _tend_others() -> List[tuple]:
    """Every tick, for each connected camera that is not the active one:
    a capture whose camera stopped by itself ended (_watch_capture), its
    live view kept running for its tile (_manage_preview), and its newest
    frame taken. Returns (slot, frame or None) for each. Left as they are
    for a tick while the active camera has a change on a worker, which
    reads the active camera (_on_slot)."""
    out = []
    active = _RIG.active
    for slot in _RIG.connected():
        if slot is active:
            continue
        if active.job is None and slot.job is None:
            with _on_slot(slot):
                try:
                    _watch_capture()
                    _manage_preview(True)
                except Exception as exc:                  # noqa: BLE001
                    slot.idle = f"Live view: {exc}"
        session = slot.session
        frame = session.mailbox.take() if session is not None else None
        out.append((slot, frame))
    return out


def _tile_text(slot: Any) -> str:
    """A tile's caption: the camera's name, and what it is doing."""
    session = slot.session
    if session is None:
        return slot.name
    stats = session.stats()
    if slot.capturing:
        return (f"{slot.name} · REC · {stats.rate:.0f} fps · "
                f"{getattr(stats, 'recorded', 0)} saved")
    if slot.previewing and session.running:
        return f"{slot.name} · live · {stats.rate:.0f} fps"
    return f"{slot.name} · {slot.idle_reason or 'not streaming'}"


def _feed_tiles(others: List[tuple], shown: Any = None) -> None:
    """The camera dropdown and Multicam (council_qt.widgets.camera_tiles):
    every connected camera with its label, whether it is the active one,
    a caption and its newest frame — `shown`, the active camera's, which
    the main view took this tick. Hidden for one camera."""
    tiles = _LIVE.tiles
    if tiles is None:
        return
    connected = _RIG.connected()
    if len(connected) < 2:
        tiles.show_cameras([])
        return
    frames = {slot.name: frame for slot, frame in others}
    frames[_RIG.active.name] = shown
    tiles.show_cameras([
        {"name": slot.name, "active": slot is _RIG.active,
         "label": str(getattr(slot.info, "label", "") or ""),
         "text": _tile_text(slot), "frame": frames.get(slot.name)}
        for slot in connected])


# ======================================================================
# Capture now, and the Basic tab's capture boxes
# ======================================================================
#: The key that does what Capture now does, anywhere in the app (attach).
#: F9: free in Typhon (Esc closes a settings window, F4 opens the model
#: list, F11 is a pop-out's full screen); not Space, which a focused
#: button or spin box takes for itself.
CAPTURE_KEY = "F9"


def capture_now() -> Dict[str, Any]:
    """Capture now (the button, and F9): one trigger of the triggered run
    in progress — the camera fires at once in an exact run (Software or
    Timer source), and a snapshot run saves the next frames that arrive.
    Said, not raised, when there is nothing to fire: it is a key anyone may
    press at any time.

    Keys: summary"""
    firing = _rig_firing()
    if len(firing) > 1:
        # SEVERAL CAMERAS: every camera of the run waiting on a trigger
        # Typhon fires takes this one (a software fan-out); a camera on
        # its own input line, or one recording all the time, is not asked.
        said = []
        for slot in firing:
            with _on_slot(slot):
                out = _capture_now_one()
            said.append(f"{slot.name}: {out['summary']}")
        return {"summary": " ".join(x if x.endswith(".") else x + "."
                                    for x in said)}
    if len(firing) == 1 and firing[0] is not _RIG.active:
        with _on_slot(firing[0]):
            out = _capture_now_one()
        return {"summary": f"{firing[0].name}: {out['summary']}"}
    return _capture_now_one()


def _rig_firing() -> List[Any]:
    """The capturing cameras a Capture now fires: those whose triggered run
    Typhon fires (Software or Timer), or, in a "Typhon (plugins)" project,
    whose run has a triggering plugin's slot."""
    out = []
    for slot in _RIG.connected():
        if not slot.capturing:
            continue
        trig = slot.trigger_run
        if slot.trigger_slot is not None or (
                trig is not None and getattr(trig, "typhon_fires", False)):
            out.append(slot)
    return out


def _capture_now_one() -> Dict[str, Any]:
    """`capture_now` for the active camera alone (see capture_now)."""
    session = _LIVE.session
    if session is None:
        return {"summary": "Connect a camera first — Capture now fires the "
                           "trigger of a triggered capture."}
    host = _plugin_host()
    if host is not None:
        # A "Typhon (plugins)" project: Capture now is the triggering
        # plugin's (its toolbar button and F9, plugin design 3.7) — the run
        # in progress's slot serves its run out.
        said = host.capture_now(_RIG.active.name)
        if said is None:
            return {"summary": _NEEDS_TRIGGERING}
        return {"summary": said}
    trig = _LIVE.trigger_run
    if not _LIVE.capturing or trig is None:
        return {"summary": _capture_now_idle(getattr(session.device,
                                                     "capture", None))}
    said = trig.capture_now()
    return {"summary": f"Capture now: {said}."}


#: What a "Typhon (plugins)" project says of a triggered capture, and of
#: Capture now, when its triggering plugin does not run there.
_NEEDS_TRIGGERING = ("Triggered capture and Capture now need the Triggering "
                     "plugin (typhon.trigger), which this project does not "
                     "run now — switch it on, or choose Capture: Continuous")


def _capture_now_idle(setup: Any) -> str:
    """What Capture now says while no triggered run is in progress, for a
    camera with the capture set-up `setup` (None: an event camera)."""
    if setup is None:
        return ("An event camera is not triggered here — its .raw keeps "
                "every event.")
    if setup.triggered and setup.exact:
        return (f"Not capturing — Start first: it arms the trigger "
                f"({setup.short()}); then Capture now ({CAPTURE_KEY}) takes "
                f"each picture.")
    if setup.triggered and getattr(setup, "record", False):
        return (f"Not capturing — Start first ({setup.short()}); then "
                f"Capture now ({CAPTURE_KEY}) starts a recording"
                + ("." if setup.record_s > 0 else
                   " and the next press stops it."))
    if setup.triggered:
        # A snapshot run arms nothing: the live view runs, and each press
        # saves the next frame(s).
        frames = ("frame" if setup.per_trigger <= 1
                  else f"{setup.per_trigger} frames")
        return (f"Not capturing — Start first ({setup.short()}); then "
                f"Capture now ({CAPTURE_KEY}) saves the next {frames}.")
    # Not "Basic tab": every app with a camera hears F9 — the capture set-up
    # is in its camera's Capture settings wherever it shows them.
    return ("Capture now is for a triggered capture — choose Capture: "
            "Triggered: exact or Triggered: snapshot, then Start.")


def _set_capture(key: str, value: Any) -> Dict[str, Any]:
    """One key of the capture set-up, from a box on the Basic tab: what
    set_camera_setting says. Not connected, or an event camera: said, not
    raised — the box can be changed at any time."""
    device = _LIVE.device
    if device is None:
        return {"summary": "Connect a camera first — the capture set-up is "
                           "the camera's, kept in its presets."}
    if getattr(device, "capture", None) is None:
        return {"summary": "An event camera is not triggered or downsampled "
                           "here — its .raw keeps every event."}
    try:
        out = set_camera_setting(key, value)
    except Exception:
        # Refused: the box goes back to what the camera has (the views read
        # the setting again), and the refusal is raised as said.
        _announce({"what": "box", "box": key, "keys": [key]})
        raise
    return {"summary": out.get("summary", ""), "ok": out.get("ok", True),
            "pending": out.get("pending", False)}


def set_capture_mode(mode: Any) -> Dict[str, Any]:
    """The Basic tab's Capture box: "Continuous" (every frame, the
    default), "Triggered: exact" or "Triggered: snapshot" (see start).
    Fixed while capturing.

    Keys: summary"""
    from council_core import triggered

    return _set_capture(triggered.MODE_KEY, _picked(mode))


def set_trigger_source(source: Any) -> Dict[str, Any]:
    """The Basic tab's "From" box: Software (Capture now, F9), Timer, or
    one of the camera's own inputs as it lists them (Line1, CxpTrigger0 …).

    Keys: summary"""
    from council_core import triggered

    return _set_capture(triggered.SOURCE_KEY, _picked(source))


def set_frames_per_trigger(frames: Any) -> Dict[str, Any]:
    """The Basic tab's frames-per-trigger box: 1 (the default), or more
    for a short burst.

    Keys: summary"""
    from council_core import triggered

    return _set_capture(triggered.PER_KEY, _picked(frames) or 1)


def set_timer(seconds: Any) -> Dict[str, Any]:
    """The Basic tab's timer box, seconds between triggers ("2", "0.5",
    "2 s").

    Keys: summary"""
    from council_core import triggered

    text = _picked(seconds).lower().replace("seconds", "").replace(
        "sec", "").rstrip("s").strip()
    return _set_capture(triggered.EVERY_KEY, text or "1")


def set_downsample(choice: Any) -> Dict[str, Any]:
    """The Basic tab's Downsample box: Off (the default — never changes
    the data), 2x, 3x or 4x: each block of pixels averaged into one, by
    the camera's binning where it can, else by Typhon before saving. A
    camera's binning restarts the live view for a moment.

    Keys: summary"""
    from council_core import triggered

    return _set_capture(triggered.DOWNSAMPLE_KEY, _picked(choice) or "Off")


def _stats_line(stats: Any) -> str:
    """capture.Stats.line: the display drops are "not drawn (screen only)"
    (capture.SCREEN_DROPS, the line's own wording) in EVERY line — the live
    one, Stop's, a capture that ended and status(), and the Council's
    Capture tab. Stop's said "N dropped" for the very number the live line
    had just called "not drawn (screen only)"."""
    return stats.line()


def _run_note(session: Any) -> str:
    """The last run, short: what was saved, what was not, the failed grabs,
    the .raw. A failed grab is an exposure the camera made and could not
    deliver — a gap in the run's frame numbers (capture.Stats.grab_failures)
    — and the note said nothing of it while Stop's line did."""
    stats = session.run_stats()
    bits = [f"{stats.recorded} saved"]
    if stats.raw_only and not stats.recorded:
        bits = ["no pictures saved (the .raw has every event; "
                "\"Make pictures from .raw…\" draws them)"]
    if _LIVE.run_waited:
        bits[0] += f" — {_LIVE.run_waited}"
    trig = _LIVE.last_trigger_run
    if trig is not None:
        bits.append(trig.stopped_line())
    if stats.skipped:
        bits.append(f"{stats.skipped} NOT saved")
    if stats.recording_failed:
        bits.append(f"RECORDING HAD STOPPED ({stats.recording_failed}): "
                    f"{stats.unsaved} NOT saved")
    if stats.grab_failures:
        failed = stats.grab_failures
        bits.append(f"{failed} failed grab{'' if failed == 1 else 's'}")
    raw = _LIVE.raw_path
    if raw is not None:
        try:
            bits.append(f"raw {raw.stat().st_size / (1024 * 1024):.1f} MB")
        except OSError:
            bits.append("raw MISSING")
    return "last run: " + ", ".join(bits)


def _stopped_line(session: Any) -> str:
    """What the status line says once a run is over — or nearly over."""
    stats = session.run_stats()
    said = _stats_line(stats)
    line = f"Stopped. {said}"
    if stats.waiting:
        line = f"Stopped — still saving. {said}"
    trig = _LIVE.last_trigger_run
    if trig is not None:
        # The triggers first: what the run was for. "12 triggers, 12 ok,
        # 0 missed · the camera counted 12 edges on Line1".
        line = (f"Stopped{' — still saving' if stats.waiting else ''} — "
                f"{trig.stopped_line()}. {said}")
    if _LIVE.disarm_note:
        line += f" · {_LIVE.disarm_note}"
    if _LIVE.run_waited:
        # First: the line is one row, and the reason is what matters.
        line = f"Stopped — {_LIVE.run_waited}. {said}"
    if stats.recording_failed:
        # Before anything else: the run did not save what it grabbed after
        # this, and stats.line() counts those frames "NOT saved (recording
        # stopped)". Before, this line said "1 error(s)" and left them out.
        line = (f"Stopped — RECORDING HAD STOPPED: "
                f"{stats.recording_failed}. {said}")
    raw = _LIVE.raw_path
    if raw is not None:
        try:
            size = raw.stat().st_size / (1024 * 1024)
            line += f" · raw {raw.name} ({size:.1f} MB)"
        except OSError:
            line += f" · raw {raw.name} MISSING"
    return line


def status() -> Dict[str, Any]:
    """The measured rate, and the frames the display never showed.

    The drop count is always present, including at zero: a number that only
    appears once it is bad is a number nobody is watching when it goes bad.
    """
    session = _LIVE.session
    if session is None:
        return {"summary": "No camera open.", "status": ""}
    line = _stats_line(session.stats())
    return {"summary": line, "status": line}


# ======================================================================
# The live view — called from a UI-thread timer, never from the grab loop
# ======================================================================
def latest() -> Any:
    """The newest frame, or None if none has arrived since the last call.

    THE UI THREAD CALLS THIS. See the module docstring: the grab loop only ever
    puts frames into a mailbox, and this takes from it, so no widget is ever
    touched off-thread.
    """
    session = _LIVE.session
    if session is None:
        return None
    return session.mailbox.take()


def pump(show: Callable[[Any], Any],
         say: Optional[Callable[[str], Any]] = None) -> bool:
    """Move the newest frame to the display. Returns whether one was shown.

    Wire this to a QTimer in app.py, which is created once and never
    regenerated::

        from PySide6.QtCore import QTimer
        import frame_camera

        self._live = QTimer(self)
        self._live.timeout.connect(self._pump)
        self._live.start(frame_camera.LIVE_MS)

        def _pump(self):
            frame_camera.pump(self.ports.live_view.widget.set_array,
                              self.ports.capture_status.set)

    `show` takes a numpy array — ImageCanvas.set_array is exactly that shape,
    and it is the cheap path: the generated to_qimage sends an array straight
    to QImage with no PIL round trip.
    """
    return _pump_frame(show, say) is not None


def _pump_frame(show: Callable[[Any], Any],
                say: Optional[Callable[[str], Any]] = None) -> Any:
    """pump(), returning the frame it showed (or None), so the tick can
    hand the same frame to the live pop-outs."""
    _watch_capture()
    frame = latest()
    if frame is not None:
        show(_display_image(frame))
        _LIVE.shown_aoi = _aoi_of(frame)
        _LIVE.shown_reduce = _reduce_of(frame)
    _report(say, frame)
    return frame


def _display_image(frame: Any) -> Any:
    """The frame's picture as the run saves it: Downsampled by Typhon when
    the camera says so (council_core.reduce.prepared), so the live picture,
    the saved PNGs and a box drawn on either are one geometry."""
    from council_core import reduce

    try:
        return reduce.prepared(frame.image, getattr(frame, "meta", None))
    except Exception:                                     # noqa: BLE001
        return frame.image


def _reduce_of(frame: Any) -> int:
    """The factor Typhon reduced a frame's picture by (1 for none)."""
    try:
        return max(1, int((getattr(frame, "meta", None) or {}).get(
            "reduce", 1) or 1))
    except (TypeError, ValueError):
        return 1


#: How long the camera may send nothing before the live line says so and
#: asks it why — or longer, for a camera that was running slowly
#: (capture.QUIET_INTERVALS of its own frame intervals).
QUIET_SECONDS = 2.0


def _triggers_on(device: Any) -> List[Any]:
    """The camera's triggers that are On (camera_settings.Trigger), or []
    when it has none or cannot say."""
    try:
        return list(device.settings_provider().triggers_on())
    except Exception:                                     # noqa: BLE001
        return []


def _every_trigger_or_nothing(device: Any) -> Dict[str, Any]:
    """Every trigger's mode, source, edge and delay (trigger_settings with
    the selected one's too), or {} when the camera has none or cannot say."""
    try:
        return dict(device.settings_provider().trigger_settings(
            selected=True))
    except Exception:                                     # noqa: BLE001
        return {}


def _waits_for_trigger(device: Any, setup: Any = None) -> str:
    """At Start, before anything stops, for a run whose trigger TYPHON does
    not arm (Continuous, or Snapshot — the camera must run free): REFUSED
    when the camera itself waits for a software trigger — such a run sends
    none, so it would save nothing (measured on the emulator: a 4 s run
    wrote only its .csv and camera record). A hardware trigger is the
    user's to fire: the run starts, and this says what it waits for ("" for
    nothing).

    A "Triggered: exact" run is not asked: Start arms the camera's trigger
    itself (FrameStart from Software or the chosen input, every other
    trigger Off) and Stop puts every one back — Typhon fires a Software
    source, so Start no longer refuses it."""
    if setup is not None and getattr(setup, "exact", False):
        return ""
    on = _triggers_on(device)
    software = [t for t in on if t.software]
    if software:
        which = software[0].selector or "camera's"
        raise RuntimeError(
            f"the camera's {which} trigger is On with its source "
            f"{software[0].source}, and nothing here sends a software "
            f"trigger — this run would save no frames ({_mode_word(setup)} "
            f"fires none). Choose Capture: Triggered: exact to have Typhon "
            f"fire it (Capture now, F9 or the Timer), or set Trigger mode "
            f"Off (Exposure tab, Trigger), then Start")
    return _trigger_words(on)


def _mode_word(setup: Any) -> str:
    from council_core import triggered

    if setup is not None and getattr(setup, "mode", "") == \
            triggered.MODE_SNAPSHOT:
        return "a snapshot run"
    if setup is not None and getattr(setup, "mode", "") == \
            triggered.MODE_RECORD:
        return "a record run"
    return "a Continuous run"


def _a_run(setup: Any) -> str:
    """"an exact, Software run", "a snapshot, Timer run": the set-up's run,
    with its article (a "Typhon (plugins)" refusal's words, P3 review)."""
    words = f"{setup.short()} run"
    return f"{'an' if words[:1].lower() in 'aeiou' else 'a'} {words}"


# ======================================================================
# Triggered capture and Downsample (council_core.triggered, .reduce)
# ======================================================================
def _capture_setup(device: Any) -> Any:
    """The open camera's capture set-up, as Start fixes it for the run (a
    copy: one set-up per run). A camera with none (an event camera)
    captures continuously, as it always did."""
    from dataclasses import replace

    from council_core import triggered

    setup = getattr(device, "capture", None)
    return replace(setup) if setup is not None else triggered.CaptureSetup()


def _capture_problem(device: Any, setup: Any) -> str:
    """Why this run's capture set-up cannot run on this camera, in words —
    "" when it can. Asked at Start BEFORE anything stops."""
    if setup.triggered:
        try:
            problem = device.trigger_problem(setup)
        except Exception as exc:                          # noqa: BLE001
            problem = f"the camera could not be asked about its triggers: " \
                      f"{_said(exc)}"
        if problem:
            return f"cannot start a {setup.short()} run: {problem}"
        if setup.source == "Timer" and setup.every_s <= 0:
            return "the timer's interval must be more than 0 s"
    return _downsample_problem(device, setup)


def _downsample_problem(device: Any, setup: Any) -> str:
    """Why this run's Downsample cannot be made on this camera — the
    core's part of _capture_problem (a "Typhon (plugins)" run's triggers
    are its triggering plugin's start check): "" when it can."""
    from council_core import reduce

    if int(getattr(setup, "downsample", 1) or 1) > 1:
        info = _downsample_state(device)
        if info.get("method") in ("", reduce.TYPHON_MEAN):
            fmt = _pixel_format(device)
            why = reduce.refusal(fmt)
            if why:
                return f"cannot Downsample this run: {why}"
    return ""


def _pixel_format(device: Any) -> str:
    try:
        return str(device.settings_provider().read("PixelFormat") or "")
    except Exception:                                     # noqa: BLE001
        return ""


def _downsample_state(device: Any) -> Dict[str, Any]:
    info = getattr(device, "downsample_info", None)
    try:
        return dict(info()) if callable(info) else {}
    except Exception:                                     # noqa: BLE001
        return {}


def _binned_note(device: Any) -> str:
    """What the camera's OWN binning does ("the camera itself bins 2 x 2
    (Average) — ..."), or "" when it bins nothing beyond Downsample."""
    ask = getattr(device, "binned_note", None)
    try:
        return str(ask() or "") if callable(ask) else ""
    except Exception:                                     # noqa: BLE001
        return ""


def _check_downsample(device: Any, rebin: bool = False) -> str:
    """The camera's binning checked against Downsample (BaslerDevice.
    check_downsample): "" when they agree, else what was done about it."""
    check = getattr(device, "check_downsample", None)
    try:
        return str(check(rebin) or "") if callable(check) else ""
    except Exception as exc:                              # noqa: BLE001
        return f"Downsample could not be checked: {_said(exc)}"


def _arm(device: Any, setup: Any) -> Any:
    """Arm the camera's own trigger for an exact run (the stream stopped);
    what arming changed, for Stop. Refused in words."""
    try:
        return device.arm_trigger(setup)
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"the camera could not be armed for a "
                           f"{setup.short()} run: {_said(exc)}") from exc


def _disarm(device: Any, armed: Any) -> str:
    """Every trigger back as before Start; "" when all of it went back,
    else what did NOT (said after Stop)."""
    try:
        said = list(device.disarm_trigger(armed) or [])
    except Exception as exc:                              # noqa: BLE001
        return f"the camera's triggers were NOT put back: {_said(exc)}"
    failed = [line for line in said if "NOT" in line]
    return "; ".join(failed)


def _check_binning(host: Any, device: Any) -> str:
    """_check_downsample through the camera's Binning facet, in a "Typhon
    (plugins)" project (plugin design 2.1: binning is a camera facet,
    Downsample the core's): "" for a camera with none — as today's check
    says of a camera that cannot bin."""
    try:
        facet = host.camera_facet(_RIG.active.name, "binning")
    except Exception:                                     # noqa: BLE001
        facet = None
    if facet is None:
        return ""
    try:
        return str(facet.check(False) or "")
    except Exception as exc:                              # noqa: BLE001
        return f"Downsample could not be checked: {_said(exc)}"


def _undo_start(device: Any, plug: Any, trig: Any, armed: Any) -> None:
    """A Start that failed after the run's name was reserved: today's
    undo (_undo_arming), or — a "Typhon (plugins)" run — its triggering
    plugin's (its slot's undo: the triggers CSV closed, the camera put
    back), with the grab loop's reads as long as before."""
    if plug is None:
        _undo_arming(device, trig, armed)
        return
    session = _LIVE.session
    if session is not None:
        session.timeout_ms = FREE_READ_MS
    plug.undo()


def _undo_arming(device: Any, trig: Any, armed: Any) -> None:
    """A Start that failed after arming: the triggers CSV closed (it stays,
    header only, as the frames CSV does), the camera disarmed, the grab
    loop's reads as long as before."""
    session = _LIVE.session
    if session is not None:
        session.timeout_ms = FREE_READ_MS
    if trig is not None:
        try:
            trig.close()
        except Exception:                                 # noqa: BLE001
            pass
    if armed is not None:
        _disarm(device, armed)


def _end_triggers(device: Any, trig: Any, armed: Any) -> None:
    """Stop a triggered run's thread and close its books: what the camera
    counted on its input first (an exact run from a hardware source)."""
    if trig is None:
        return
    if armed is not None and not trig.typhon_fires:
        # Fewer edges than the counter can cover for the triggers seen: it
        # did not count what triggered the camera — its set-up on this
        # model is not known to work (unverified on hardware). Untrusted,
        # never "missed" (BaslerSettings.count_edges).
        try:
            edges, why = device.count_edges(armed, trig.counts["triggers"])
        except Exception as exc:                          # noqa: BLE001
            edges, why = None, _said(exc)
        trig.edges_counted(edges, why, window=EDGE_WINDOW if edges is not None
                           else "")
    trig.stop()


#: Between which moments the camera's edge count is taken (the record's
#: capture block, edges_counted_between).
EDGE_WINDOW = ("from when the camera was first ready for a trigger after "
               "Start, to Stop (read before the stream stopped, the camera "
               "then taking no more hardware triggers); an edge at either "
               "end, where the camera may or may not have taken it, is not "
               "called missed")

#: After Stop closed the camera's input: how long frames already exposed
#: are given to reach Typhon before the stream stops (they are the run's,
#: and their edges were counted) — at most this, and done once none has
#: come for LAND_QUIET_SECONDS.
LAND_SECONDS = 0.5
LAND_QUIET_SECONDS = 0.05


def _let_frames_land(session: Any, device: Any, trig: Any) -> None:
    """Stop of an exact run from the camera's input: the input is closed
    (count_to_now), so what the camera exposed before it is waited for —
    the exposure (trigger_ready), then until no frame has come for
    LAND_QUIET_SECONDS. A frame still on its way when the stream stopped
    was lost, and its counted edge said "missed"."""
    ready = getattr(device, "trigger_ready", None)
    try:
        if callable(ready):
            ready(min(STOP_TRIGGER_WAIT_SECONDS, trig.exposure_s + 0.5))
    except Exception:                                     # noqa: BLE001
        pass
    end = time.monotonic() + LAND_SECONDS
    last = session.stats().grabbed
    quiet_from = time.monotonic()
    while time.monotonic() < end:
        time.sleep(0.005)
        now = session.stats().grabbed
        if now != last:
            last, quiet_from = now, time.monotonic()
        elif time.monotonic() - quiet_from >= LAND_QUIET_SECONDS:
            return


def _count_from_ready(device: Any, armed: Any) -> None:
    """The camera's edge count starts now (BaslerSettings.count_from_now) —
    once the camera says it is ready for a trigger, at most FIRST_READY_S
    after the stream started."""
    from council_core import triggered

    if not (isinstance(armed, dict) and armed.get("counter")):
        return
    ready = getattr(device, "trigger_ready", None)
    try:
        if callable(ready):
            ready(triggered.FIRST_READY_S)
    except Exception:                                     # noqa: BLE001
        pass
    try:
        device.count_from_now(armed)
    except Exception:                                     # noqa: BLE001
        pass


def _trigger_run(setup: Any, device: Any, out: Path, run: str,
                 listing: Dict[str, Any], rate: float) -> Any:
    """The run's trigger books, with its triggers CSV created (never over
    a file)."""
    from council_core import triggered

    exposure_s, period_s = _trigger_timing(_listed_values(listing), rate)
    trig = triggered.TriggerRun(
        setup, device, out / f"{run}{triggered.TRIGGERS_SUFFIX}",
        exposure_s=exposure_s, frame_period_s=period_s)
    trig.open()
    return trig


def _listed_values(listing: Dict[str, Any]) -> Dict[str, Any]:
    """Every setting's value as the camera had it at Start, by key."""
    return {str(r.get("key")): r.get("value")
            for r in listing.get("listed") or []}


def _trigger_timing(values: Mapping[str, Any], rate: float) -> tuple:
    """(exposure in seconds, frame period in seconds — 0 when not known) of
    a run's books, from the camera's settings at Start and the live view's
    measured `rate` (the rate the camera says it runs at when no live view
    measured one)."""
    try:
        exposure_s = float(values.get("ExposureTime") or 0.0) / 1e6
    except (TypeError, ValueError):
        exposure_s = 0.0
    if rate <= 0:
        # No live view measured one: the rate the camera says it runs at.
        for key in ("ResultingFrameRate", "AcquisitionFrameRate"):
            try:
                rate = float(values.get(key) or 0.0)
            except (TypeError, ValueError):
                rate = 0.0
            if rate > 0:
                break
    return exposure_s, (1.0 / rate) if rate > 0 else 0.0


def _downsample_record(device: Any, area: Any = None) -> Optional[Dict[str,
                                                                      Any]]:
    """The run's Downsample block (its records): None when Off."""
    from council_core import reduce

    info = _downsample_state(device)
    factor = int(info.get("factor") or 1)
    if factor <= 1:
        return None
    method = str(info.get("method") or reduce.TYPHON_MEAN)
    out: Dict[str, Any] = {"factor": [factor, factor], "method": method}
    # How a block's mean is rounded: Typhon's own, half up (council_core.
    # reduce). The camera's Average binning rounds as its FPGA or sensor
    # does, which Typhon does not know (unverified on hardware): said so,
    # not claimed as half up.
    out["rounding"] = ("half_up" if method == reduce.TYPHON_MEAN
                       else "the camera's")
    if info.get("note"):
        out["note"] = str(info["note"])
    if info.get("binning"):
        out["binning"] = list(info["binning"])
    try:
        roi = area if area is not None else device.roi()
        if method == reduce.TYPHON_MEAN:
            out["picture"] = list(reduce.reduced_size(roi.w, roi.h, factor))
            out["dropped"] = [int(roi.w) % factor, int(roi.h) % factor]
        else:
            out["picture"] = [int(roi.w), int(roi.h)]
    except Exception:                                     # noqa: BLE001
        pass
    return out


def _downsample_words(device: Any) -> str:
    """How Downsample is made on this camera now, in words."""
    from council_core import reduce

    info = _downsample_state(device)
    factor = int(info.get("factor") or 1)
    if factor <= 1:
        own = str(info.get("camera_bins") or "")
        return (f"Typhon reduces nothing — but {own}" if own
                else "every pixel as the camera sends it")
    method = str(info.get("method") or reduce.TYPHON_MEAN)
    note = str(info.get("note") or "")
    if method == reduce.CAMERA_AVERAGE:
        return f"by the camera's own binning, {factor} x {factor} Average"
    said = (f"by Typhon, averaging each {factor} x {factor} block before "
            f"saving and showing")
    return f"{said} ({note})" if note else said


def _capture_words(setup: Any, armed: Any, device: Any) -> str:
    """What Start says of the capture set-up: " Armed: exact, Line1 — the
    camera waits for it." "" for a Continuous run at full size."""
    return _trigger_start_words(setup, armed) + _downsample_start_words(
        device)


def _trigger_start_words(setup: Any, armed: Any) -> str:
    """What Start says of the TRIGGER set-up (_capture_words' first part;
    a "Typhon (plugins)" run's triggering plugin says it): "" for a
    Continuous run."""
    from council_core import triggered

    said = ""
    if setup.exact:
        if setup.source == triggered.SOFTWARE:
            then = "press Capture now (F9) for each picture"
        elif setup.source == triggered.TIMER:
            then = (f"Typhon fires it every "
                    f"{triggered.show_seconds(setup.every_s)}")
        else:
            then = f"the camera waits for {setup.source}"
        said += f" Armed: {setup.short()} — {then}."
        extra = (list(armed.get("said") or [])
                 if isinstance(armed, dict) else [])
        if extra:
            said += f" ({'; '.join(extra)}.)"
    elif setup.snapshot:
        said += (f" Snapshot ({setup.source_words()}) — the live view runs "
                 f"and only the frames each trigger asks for are saved.")
    elif getattr(setup, "record", False):
        said += (f" Record ({setup.source_words()}) — the live view runs "
                 f"and every frame is saved while a trigger records.")
    return said


def _downsample_start_words(device: Any) -> str:
    """What Start says of Downsample (_capture_words' second part: the
    core's in both Typhons): "" at full size."""
    said = ""
    info = _downsample_state(device)
    factor = int(info.get("factor") or 1)
    if factor > 1:
        method = str(info.get("method") or "")
        how = ("by the camera's binning (Average)" if method.endswith(
            "average") else "by Typhon, averaging each block before saving")
        said += f" Downsample {factor}x {how}."
    elif info.get("camera_bins"):
        said += f" Downsample Off — but {info['camera_bins']}."
    return said


def _trigger_words(on: List[Any]) -> str:
    """What a camera waits for, short: "a software trigger", "a trigger on
    Line1", "a trigger on Line1 (FrameBurstStart)" — the first of `on`, a
    software one first (that is the one nothing here can fire). The usual
    trigger, FrameStart, goes unnamed: the line is one row."""
    if not on:
        return ""
    first = sorted(on, key=lambda t: not t.software)[0]
    what = ("a software trigger" if first.software
            else f"a trigger on {first.source or 'its input'}")
    if first.selector and first.selector != "FrameStart":
        what += f" ({first.selector})"
    return what


def _quiet_note(session: Any) -> str:
    """"NO PICTURE for 6 s — waiting for a software trigger: set Trigger
    mode Off" while the camera sends nothing
    (CaptureSession.quiet), else "". SHORT: the status line is one row,
    and with the camera's own words for the trigger the reason was cut off
    at the window's edge (rendered at 1400 x 820).

    The camera is asked why ONCE per silence (it writes the trigger
    selector to look at each trigger, and puts it back), and again when a
    setting changes (_camera_set) or pictures came and went.

    NOT WHILE AN EXACT RUN IS ARMED: silence between triggers is what it
    is for, the armed line says what it waits for, and the camera is not
    asked (its selector stays on the armed trigger)."""
    trig = _LIVE.trigger_run
    if trig is not None and _LIVE.capturing and trig.exact:
        return ""
    gone = session.quiet(QUIET_SECONDS)
    if not gone:
        _LIVE.quiet_reason = None
        return ""
    if _LIVE.quiet_reason is None:
        _LIVE.quiet_reason = _trigger_words(_triggers_on(session.device))
    said = f"NO PICTURE for {gone:.0f} s"
    reason = _LIVE.quiet_reason
    if reason:
        said += f" — waiting for {reason}"
        if reason.startswith("a software"):
            said += ": set Trigger mode Off"
    return said


def _report(say: Optional[Callable[[str], Any]], frame: Any) -> None:
    """The status line: live numbers while capturing or saving, then one
    final line, then silence — so "Connected to ..." and every other message
    written there stays readable."""
    session = _LIVE.session
    if say is None or session is None:
        return
    if _LIVE.capturing or session.saving:
        stats = session.stats()
        line = _status_line(stats, frame)
        quiet = _quiet_note(session) if _LIVE.capturing else ""
        if quiet:
            line = f"{quiet} · {line}"
        trig = _LIVE.trigger_run
        if trig is not None and _LIVE.capturing:
            # The run's triggers first: "Armed — waiting for Line1 · 12
            # triggers · 12 ok · 0 missed · last 3.2 s ago".
            line = f"{trig.line()} · {line}"
        stopped = _recording_stopped(stats) if _LIVE.capturing else ""
        if stopped:
            line = f"{stopped} · {line}"
        say(line)
        _LIVE.reported = False
    elif _LIVE.job is not None:
        # The stream is stopped ON PURPOSE for a moment; not "quiet".
        say(f"{_LIVE.job.label}…")
        _LIVE.reported = False
    elif _LIVE.previewing and session.running:
        say(_preview_line(session, session.stats(), frame))
        _LIVE.reported = False
    elif not _LIVE.reported:
        say(_idle_line(session))
        _LIVE.reported = True


def _recording_stopped(stats: Any) -> str:
    """While capturing: "RECORDING STOPPED — frame 20 not saved —
    FileExistsError: ... — nothing more is saved; press Stop", once a frame
    could not be written (capture.Stats.recording_failed), else "".

    FIRST IN EVERY LIVE LINE UNTIL STOP. The first failed write ends the
    recording (capture.FrameWriter) while the camera, and this run, go on;
    before, the line said only "1 error(s)" — and with nothing saved it did
    not even say "saved" — so a run could look like it was capturing for
    an hour while saving nothing (measured after a frame-name clash). The
    capture is left on, not ended here: the message stays on screen until
    someone reads it and presses Stop, and an EVK4's .raw, which is written
    apart from the PNGs, is not cut short. Every frame grabbed meanwhile is
    counted "NOT saved (recording stopped)"."""
    said = str(getattr(stats, "recording_failed", "") or "")
    if not said:
        return ""
    if _LIVE.raw_path is not None:
        return (f"RECORDING STOPPED — {said} — no more PNGs are saved (the "
                f".raw is written apart); press Stop")
    return f"RECORDING STOPPED — {said} — nothing more is saved; press Stop"


def _preview_line(session: Any, stats: Any, frame: Any) -> str:
    """Said while the live view runs: that NOTHING is being saved comes
    first. Short: the line is one row, and Connect already said which camera
    it is. For a while after Stop it also carries the run's result, which
    the live view coming back would otherwise have replaced unread.

    A CAMERA SENDING NOTHING IS SAID, NOT A RATE: the measured rate only
    moves when frames arrive, and the line said "62.5 fps" for a Basler
    waiting for a trigger that never came (_quiet_note)."""
    quiet = _quiet_note(session)
    if quiet:
        # The silence first, and why: "not saving" can wait at the end of
        # a line that is cut off at the window's edge.
        line = f"{quiet} · live view, not saving"
    else:
        line = f"Live view — not saving · {stats.rate:.1f} fps{_rate_note()}"
    meta = getattr(frame, "meta", None) or {}
    if frame is not None and _can("events") and not quiet:
        line += f" · {meta.get('events', 0)} events/window"
    setup = getattr(session.device, "capture", None)
    if setup is not None and setup.triggered:
        # What Start will do, so a trigger mode chosen is not a surprise.
        line += (f" · Start arms the trigger ({setup.short()})"
                 if setup.exact else f" · Start: {setup.short()}")
    if setup is not None and int(getattr(setup, "downsample", 1) or 1) > 1:
        # It changes what is saved: said where the user looks before Start
        # (review: the line never mentioned it).
        line += f" · Downsample {int(setup.downsample)}x"
    if time.monotonic() < _LIVE.run_note_until:
        line += f" · {_LIVE.run_note or _run_note(session)}"
    return line


def _idle_line(session: Any) -> str:
    """Said once when the camera goes quiet, saying why."""
    if _LIVE.idle == "stopped":
        return _stopped_line(session)
    if _LIVE.idle == "ended":
        return (f"Capture ended — {_LIVE.idle_reason}. "
                f"{_stats_line(session.run_stats())}")
    label = getattr(_LIVE.info, "label", "") or "camera"
    if _LIVE.idle == "preview-off":
        return (f"Connected to {label}. The live view is off while the raw "
                f"file is shown; PNG view shows the camera again.")
    if _LIVE.idle:
        return _LIVE.idle
    return f"Connected to {label}."


_DEAD_STREAM = ("the camera stopped sending, and its stream cannot be "
                "restarted on the same connection — Disconnect and Connect "
                "again")


def _started_stream(session: Any) -> None:
    """Remember that a one-stream camera's stream has been started."""
    if not getattr(session.device, "restartable", True):
        _LIVE.stream_started = True


def _stream_dead(session: Any) -> bool:
    """A one-stream camera whose stream was started and is not running."""
    return (not getattr(session.device, "restartable", True)
            and _LIVE.stream_started and not session.running)


def _watch_capture() -> None:
    """End a capture whose camera stopped by itself, and say why.

    Otherwise the app still believed it was capturing: the status line froze
    on the last frame rate and Start was refused until Stop was pressed.
    """
    session = _LIVE.session
    if session is None or not _LIVE.capturing or session.running:
        return
    _LIVE.capturing = False
    reason = session.stats().last_error or "the camera stopped sending"
    # Release the device side (a frame camera stops grabbing; an EVK4's .raw
    # is closed) and stop recording WITHOUT waiting: what is still queued
    # keeps saving and the status line counts it down.
    try:
        session.stop()
    except Exception:                                     # noqa: BLE001
        pass
    trig, armed = _LIVE.trigger_run, _LIVE.armed
    plug = _LIVE.trigger_slot
    _LIVE.trigger_run = None
    _LIVE.armed = None
    _LIVE.trigger_slot = None
    host = _plugin_host()
    if host is not None:
        # Over for its plugins too (plugin design 3.6), as at Stop.
        try:
            host.run_stopped(camera=_RIG.active.name)
        except Exception:                                 # noqa: BLE001
            pass
    try:
        _close_books(session.device, plug, trig, armed)
    except Exception:                                     # noqa: BLE001
        pass
    session.record_to(None, drain_timeout=0)
    if plug is not None:
        _LIVE.disarm_note = plug.disarm()
    elif armed is not None:
        _LIVE.disarm_note = _disarm(session.device, armed)
    if not getattr(session.device, "restartable", True):
        reason += " — Disconnect and Connect again"
    _LIVE.idle = "ended"
    _LIVE.idle_reason = reason
    _LIVE.reported = False
    _announce({"what": "stopped", "summary": f"Capture ended — {reason}."})


#: How long a preview that failed to start waits before trying again.
PREVIEW_RETRY_SECONDS = 5.0


def _manage_preview(want: bool) -> None:
    """Run the camera without recording while the viewer wants to show it.

    Called every tick from the UI thread, as are Start and Stop, so nothing
    here races them. `want` comes from the reviewer: connected and not
    capturing, in the PNG view — whatever the folder holds.

    Left alone while a camera change (_Job) has the stream stopped on
    purpose: that is not the camera ending by itself, and restarting it
    here would race the job's own restart.
    """
    session = _LIVE.session
    if session is None or _LIVE.capturing or _LIVE.job is not None:
        return
    now = time.monotonic()
    restartable = getattr(session.device, "restartable", True)
    if _stream_dead(session):
        # Shown, hidden or after a capture: a one-stream camera whose stream
        # has stopped is never started again on this connection.
        if _LIVE.previewing or _LIVE.idle in ("", "preview-off", "stopped"):
            _LIVE.previewing = False
            reason = session.stats().last_error or "it stopped sending"
            _LIVE.idle = f"Camera stopped: {reason}. Disconnect and Connect again."
            _LIVE.reported = False
        return
    if _LIVE.previewing and not session.running:
        # It ended by itself: the camera was unplugged, or failed.
        _LIVE.previewing = False
        reason = session.stats().last_error or "the camera stopped sending"
        _LIVE.idle = f"Live view stopped: {reason}"
        _LIVE.reported = False
        _LIVE.preview_retry_at = now + PREVIEW_RETRY_SECONDS
        return
    if want and session.running:
        if not _LIVE.previewing:
            # An EVK4 kept streaming while there was nothing to show it on.
            _LIVE.previewing = True
            _LIVE.idle = ""
        return
    if want and not session.running:
        if now < _LIVE.preview_retry_at:
            return
        if session.saving:
            # The stopped run is still landing: starting the preview now
            # would reset the counts and hide "N waiting to save".
            return
        from council_core import capture
        if not capture.imports_warm():
            # session.start() would import Pillow's plugins HERE, on the UI
            # thread, before the stream may start (capture.warm_imports):
            # the window's longest stall after Connect. They are on their
            # way on a thread of their own; the picture starts a tick or
            # two later instead of the window freezing for them.
            capture.warm_in_background()
            return
        if now < _LIVE.run_note_until and not _LIVE.run_note:
            # THE RUN'S NUMBERS BEFORE THE RESET BELOW. The live line says
            # "last run: N saved" for a while after Stop, and read N from
            # the session — after the live view had started its counts
            # afresh: "last run: 0 saved" for a run that saved every frame.
            # Nothing is landing now (session.saving, above), so it is final.
            _LIVE.run_note = _run_note(session)
        try:
            session.record_to(None)
            session.reset_stats()
            _prepare(session.device, recording=False)
            session.start()
        except Exception as exc:                          # noqa: BLE001
            _LIVE.idle = f"Live view stopped: {type(exc).__name__}: {exc}"
            _LIVE.reported = False
            _LIVE.preview_retry_at = now + PREVIEW_RETRY_SECONDS
            return
        _started_stream(session)
        _LIVE.previewing = True
        _LIVE.idle = ""
        # `restartable`: a stream that is never restarted (an EVK4's) locks
        # no setting by running — the views need not read the camera again.
        _announce({"what": "streaming", "streaming": True,
                   "restartable": restartable})
    elif not want and _LIVE.previewing:
        if restartable:
            _stop_preview(session)
            _announce({"what": "streaming", "streaming": False,
                       "restartable": restartable})
        else:
            # Not stopped — never restart this stream — just not drawn.
            _LIVE.previewing = False
        _LIVE.idle = "preview-off"
        _LIVE.reported = False


def _prepare(device: Any, recording: bool) -> None:
    """Tell the camera, before it starts, whether frames will be recorded
    (keep every one) or only shown (the newest will do)."""
    prepare = getattr(device, "prepare", None)
    if callable(prepare):
        try:
            prepare(recording)
        except Exception:                                 # noqa: BLE001
            pass


def _stop_preview(session: Any) -> None:
    if not session.stop():
        raise RuntimeError("the camera did not stop its live preview cleanly")
    _LIVE.previewing = False


def _release_dead_stream(session: Any) -> None:
    """A grab loop that ended by itself (an unplugged or failing camera)
    leaves its device marked started: CaptureSession only stops the device
    when asked. Then a Basler refused its area and pixel format "while
    streaming" with nothing streaming, and its start() returned at once —
    so a capture begun there kept the live view's grab strategy. Stopping
    the session puts the device side right; nothing else is running."""
    device = session.device
    if not session.running and getattr(device, "streaming", False):
        session.stop()
        # Whatever stopped the live view, a change is about to be made or a
        # capture started: try the live view again at once afterwards.
        _LIVE.preview_retry_at = 0.0


# ======================================================================
# The boxes beside Start, and the camera's own settings
# ======================================================================
#: What each box beside Start sets, by the setting keys a preset or the
#: settings window writes for the same thing (camera_settings keys, which
#: are the same on a Basler, an EVK4 and the simulated cameras).
START_BOXES: Dict[str, tuple] = {
    "exposure": ("ExposureTime", "ExposureAuto"),
    "gain": ("Gain", "GainAuto"),
    "frame_rate": ("AcquisitionFrameRate", "AcquisitionFrameRateEnable",
                   "window_ms"),
}


def _box_changed(box: str) -> None:
    """A box beside Start was changed (attach's port hook; the FPS box's
    own link). Its value is the user's latest word on that setting."""
    _LIVE.box_changed[box] = next(_STAMPS)


def _camera_set(keys: Any) -> None:
    """A preset, a reset or the settings window set these keys on the
    camera: the latest word on whichever boxes they belong to. Why the
    camera was quiet is asked again (a trigger may have been turned Off)."""
    keys = set(keys)
    if keys:
        _LIVE.quiet_reason = None
    for box, owned in START_BOXES.items():
        if keys.intersection(owned):
            _LIVE.camera_set[box] = next(_STAMPS)


def _box_is_newer(box: str) -> bool:
    """Should Start apply this box? Yes unless the camera was set to the
    same thing by a preset or the settings window after the box changed."""
    return _LIVE.box_changed.get(box, 0) >= _LIVE.camera_set.get(box, -1)


def box_shows_camera(box: str, value: Any) -> Dict[str, Any]:
    """The settings tabs put the camera's own value in the box beside Start
    called `box` ("exposure", "gain", "frame_rate"), after a tab, a pop-out
    or a preset set it: the boxes and the tabs show one camera. It is the
    camera's value, not the user's word — Start leaves it alone and says
    nothing of it (it said "Kept the camera's own exposure" over a box that
    held the camera's exposure).

    Keys: box, value"""
    _LIVE.box_synced[str(box)] = _box_text(value)
    return {"box": str(box), "value": _box_text(value)}


def _box_shows_camera(box: str, value: Any) -> bool:
    return _LIVE.box_synced.get(box) == _box_text(value)


def _box_text(value: Any) -> str:
    """A box's value as one spelling: 3000, "3000" and 3000.0 alike."""
    text = str(value if value is not None else "").strip()
    try:
        return f"{float(text):g}"
    except ValueError:
        return text


def _box_given(value: Any) -> bool:
    """A box's value means "set this": not blank and not 0 ("0 = keep")."""
    text = str(value if value is not None else "").strip()
    if not text:
        return False
    try:
        return float(text) != 0.0
    except ValueError:
        return True                      # let the setter say what is wrong


def _changed_keys(applied: Any) -> List[str]:
    """The keys a camera_settings.Applied actually wrote."""
    return [c.key for c in getattr(applied, "changes", [])
            if c.ok and not c.skipped]


def _tick(show: Callable[[Any], Any], say: Optional[Callable[[str], Any]],
          reviewer: Any) -> None:
    """One timer tick: a finished camera change reported, the live view
    started or stopped, the newest frame to the reviewer (or straight to the
    canvas when the app has none), then the status line."""
    if len(_RIG.connected()) > 1 and say is not None:
        # Several cameras: the status line names the one it speaks of.
        name, plain = _RIG.active.name, say
        say = lambda text: plain(f"{name}: {text}")          # noqa: E731
    if reviewer is None:
        _poll_job()
        if _popout_wants_live(_RIG.active.name):
            _manage_preview(True)
        frame = _pump_frame(show, say)
        others = _tend_others()
        _feed_tiles(others)
        _feed_popouts(others, frame)
        return
    if reviewer is not _LIVE.reviewer:
        # A window that is no longer the attached one (closed, or replaced by
        # a later attach) must not start and stop the shared camera — two
        # viewers disagreeing would toggle the preview every tick.
        return
    _poll_job()
    _watch_capture()
    _capture_button_state()
    try:
        # A pop-out watching the shown camera live keeps its stream going
        # while the main view is on the raw view.
        _manage_preview(bool(reviewer.wants_preview())
                        or _popout_wants_live(_RIG.active.name))
    except Exception as exc:                              # noqa: BLE001
        _LIVE.idle = f"Live view: {exc}"
        _LIVE.reported = False
    frame = latest()
    if reviewer.tick(frame):
        _LIVE.shown_aoi = _aoi_of(frame)
        _LIVE.shown_reduce = _reduce_of(frame)
    _report(say, frame)
    others = _tend_others()
    _feed_tiles(others, frame)
    _feed_popouts(others, frame)


def _tile_picked(name: str) -> None:
    """A click on a camera's tile: show it, and say so in the status
    line (or why not)."""
    try:
        said = _select_camera(name)["summary"]
    except Exception as exc:                              # noqa: BLE001
        said = f"Cannot show {name}: {_said(exc)}"
    _tell_status(said)


def _aoi_of(frame: Any) -> Optional[tuple]:
    """The camera area a frame was taken with, or None if it does not say."""
    aoi = (getattr(frame, "meta", None) or {}).get("aoi")
    try:
        return tuple(int(v) for v in aoi) if aoi is not None else None
    except (TypeError, ValueError):
        return None


def attach(app: Any, view: str = "live_view",
           status: str = "capture_status",
           interval_ms: int = LIVE_MS, first_run: bool = True,
           wizard: Optional[Callable[[Any], Any]] = None,
           scrubber: str = "frame", folder: str = "capture_folder",
           current: str = "current_frame", roi: str = "roi",
           view_status: str = "view_status", presets: str = "preset",
           area: str = "camera_area", models: str = "classifier_name",
           model_filter: str = "classifier_filter",
           classified: str = "classified_with_line",
           model_status: str = "classifier_status",
           tabs: str = "settings_tabs",
           tabs_note: str = "settings_note") -> Any:
    """Start the live view. ONE line in app.py, which is never regenerated::

        class App(HandlerMixin, MainUi):
            def __init__(self, parent=None, **kw):
                super().__init__(parent)
                frame_camera.attach(self)

    Everything Qt lives here rather than in the generated project, so the app
    stays what the wireframe produced. This module may import PySide6 because
    the policy gate scans the PROJECT directory, not the Council modules a
    linked app reaches — and the import is lazy, so a Tk app that calls
    nothing here never pays for it.

    CALL IT FROM THE UI THREAD. It creates a QTimer, and a QTimer created on a
    worker belongs to that worker's event loop — which a grab thread does not
    have, so it would simply never fire. `App.__init__` is the UI thread.

    SAFE TO CALL TWICE. Projects generated now get this line written into
    app.py for them; projects generated earlier had it added by hand, and a
    user following the old instructions on a new project would add it a
    second time. The second call returns the first timer rather than
    starting two live views and two setup wizards.

    FIRST RUN. If this app has never been set up, the camera setup wizard
    opens once the window is up — which camera, what to install, and a check
    that it is installed. Cancelling it means it is offered again next time.
    `first_run=False` or COUNCIL_NO_DIALOGS skips it; `wizard` replaces it,
    so a test can see it scheduled without a window appearing.

    THE SLIDER. When the app has a `scrubber` port and a `folder` port, and no
    generated browser already drives that slider, a CaptureReviewer takes the
    canvas: it follows the capture, plays, and swaps PNG / raw. `current`,
    `roi` and `view_status` are used when the app has them.

    THE PRESET BOX AND THE AREA LINE. When the app has a `presets` combobox
    and/or an `area` label, a PresetPicker (council_qt.widgets.
    preset_picker) keeps the box listing this camera's presets and the
    label saying the camera's area in sensor pixels — after every change,
    from this window or the settings window (on_camera_change). A link can
    only write the box's text, never its list. Optional, like the slider.

    THE MODEL DROPDOWN. When the app's `models` port (the classifier name)
    is a COMBOBOX, a ClassifierPicker (council_qt.widgets.
    classifier_picker) keeps its list the saved classifiers of the shared
    store — read again as it opens, so another app's are there too — the
    `model_filter` box's list the filters that exist, and the `classified`
    line saying which model version classified the capture folder — read
    again after every press that writes the `model_status` line, and when
    the slider's review lists the folder again. Every action on a model
    stays a frame_classes script link (its Delete asks for a second press).
    An app whose name port is an entry (the Barbie apps) is left as it is.

    THE SETTINGS TABS. When the app has a `tabs` notebook (Typhon's, under
    the image folder), a SettingsTabs (council_qt.widgets.settings_tabs)
    keeps its wireframe tabs (Basic: the boxes beside Start) and adds the
    connected camera's own categories after them — built from
    settings_list() when a camera connects, again when it changes — each
    with Pop out, then its presets. `tabs_note` is the Basic tab's note.
    A wireframe can draw only the tabs every camera has; which ones a
    camera needs is known once it is connected.
    """
    from PySide6.QtCore import Qt, QTimer

    canvas = _port_widget(app, view)
    show = getattr(canvas, "set_array", None)
    if not callable(show):
        raise RuntimeError(f"the {view!r} port is not an image canvas")
    say = getattr(_port(app, status), "set", None) if status else None

    # Checked AFTER the arguments: a second call is harmless, a wrong one is
    # still wrong.
    held = getattr(app, "_frame_camera_live", None)
    if held is not None:
        return held

    # Pillow's plugins, imported on a thread of their own while the user
    # finds the camera — not on the UI thread at the first live tick
    # (capture.warm_imports measures what that cost).
    from council_core import capture
    capture.warm_in_background()

    reviewer = _reviewer_for(app, canvas, scrubber, folder, current, roi,
                             view_status)
    _LIVE.reviewer = reviewer
    _LIVE.canvas = canvas
    app._capture_review = reviewer
    # The other cameras' small pictures, over the main view's corner; hidden
    # while one camera is connected (council_qt.widgets.camera_tiles).
    from council_qt.widgets.camera_tiles import CameraTiles
    if _LIVE.tiles is not None:
        _LIVE.tiles.close()            # an earlier window's, now replaced
    _LIVE.tiles = CameraTiles(canvas, _tile_picked)
    app._camera_tiles = _LIVE.tiles

    timer = QTimer(app)
    timer.setInterval(int(interval_ms))
    # PRECISE: Windows rounds coarse timers to its ~15.6 ms tick, which
    # turned a 33 ms timer into ~20 updates a second.
    timer.setTimerType(Qt.TimerType.PreciseTimer)
    timer.timeout.connect(lambda: _tick(show, say, reviewer))
    timer.start()
    # HELD ON THE APP ON PURPOSE. A QTimer whose last reference goes out of
    # scope is collected and silently stops firing — the live view would work
    # for as long as this function's frame existed and then quietly die.
    app._frame_camera_live = timer

    # A grab thread that outlives its window crashes the application on exit.
    # Joining it is not the app author's job to remember.
    try:
        from PySide6.QtWidgets import QApplication
        running = QApplication.instance()
        if running is not None:
            running.aboutToQuit.connect(shutdown)
    except Exception:                                     # noqa: BLE001
        pass

    _hook_start_boxes(app)
    _hook_typed_timer(app, say)
    _attach_capture_now(app, say)
    _LIVE.setup_path = _setup_path_for(app)
    # After setup_path: the presets it lists are this app's project's.
    picker = _picker_for(app, presets, area)
    if _LIVE.picker is not None and _LIVE.picker is not picker:
        _LIVE.picker.close()           # an earlier window's, now replaced
    _LIVE.picker = picker
    app._camera_presets = picker
    models_picker = _models_for(app, models, model_filter, classified,
                                folder, model_status)
    app._classifier_picker = models_picker
    if reviewer is not None and models_picker is not None:
        # New frames in the folder (a capture's last frame on disk): the
        # line says which runs are not classified yet.
        reviewer.on_reload(models_picker.line_soon)
    _attach_plugin_screen(app, reviewer, folder, say)
    settings_tabs = _tabs_for(app, tabs, tabs_note)
    if _LIVE.tabs is not None and _LIVE.tabs is not settings_tabs:
        _LIVE.tabs.close()             # an earlier window's, now replaced
    _LIVE.tabs = settings_tabs
    app._settings_tabs = settings_tabs
    _attach_layouts(app)
    if first_run and _needs_setup() and not _dialogs_disabled():
        # After the window is up, not inside __init__: a modal dialog opened
        # while the main window is still being built has no window on screen
        # to sit over.
        QTimer.singleShot(0, lambda: (wizard or _first_run)(app))
    return timer


def _attach_layouts(app: Any) -> None:
    """A "Typhon (plugins)" window: the Layout dropdown (Classic and the
    calmer and modern layouts of the same widgets, council_qt.widgets.
    typhon_layouts; Andy, 16 December 2026). Any other app is left as it
    is."""
    try:
        from council_qt.widgets import typhon_layouts
        def shown() -> Optional[Dict[str, Any]]:
            # The camera the main view shows (layout O's chips).
            slot = _RIG.active
            info = getattr(slot, "info", None) if slot is not None else None
            if info is None or getattr(slot, "device", None) is None:
                return None
            return {"name": slot.name, "label": info.label,
                    "kind": info.kind}

        typhon_layouts.attach(app, _LIVE.setup_path, _LIVE.tiles, shown,
                              _PopSource())
    except Exception as exc:                              # noqa: BLE001
        # A layout must never stop the camera window from opening.
        import sys as _sys
        print(f"[Typhon layouts] not available: {exc}", file=_sys.stderr)


# ======================================================================
# "Typhon (plugins)": the toolbar strip, the plugins' windows, datasets
# ======================================================================
#: The window's plugin strip and Datasets window (stage P4; Andy, 2
#: November 2026), and the app they belong to.
_SCREEN: Dict[str, Any] = {"app": None, "strip": None, "datasets": None}

#: The wireframe port of the toolbar strip plugins put their buttons in.
PLUGIN_TOOLBAR = "plugin_toolbar"


def _shown_frame() -> Optional[Path]:
    """The saved frame the slider shows, as a full path, or None (live, the
    raw view, or no folder)."""
    reviewer = _LIVE.reviewer
    if reviewer is None or reviewer.current is None:
        return None
    try:
        rel = str(reviewer.current.get() or "").strip()
    except Exception:                                     # noqa: BLE001
        return None
    if not rel:
        return None
    p = Path(rel)
    if not p.is_absolute():
        p = Path(reviewer.root or ".") / p
    return p if p.is_file() else None


def _image_folder() -> Optional[Path]:
    reviewer = _LIVE.reviewer
    folder = getattr(reviewer, "folder", None) if reviewer is not None \
        else None
    try:
        text = str(folder.get() or "").strip().strip('"') if folder else ""
    except Exception:                                     # noqa: BLE001
        text = ""
    return Path(text) if text else None


def _attach_plugin_screen(app: Any, reviewer: Any, folder: str,
                          say: Optional[Callable[[str], Any]]) -> None:
    """A "Typhon (plugins)" window: the plugin host learns the frame on
    screen and the image folder, hears the folder listed again, and the
    toolbar strip gets a button per plugin with a pop-out (council_qt.
    widgets.plugin_panels). Today's Typhon, and any app without the strip,
    is left as it is."""
    _SCREEN["app"] = app
    host = _plugin_host()
    if host is None:
        return
    host.current_frame_fn = _shown_frame
    host.image_folder_fn = _image_folder
    if reviewer is not None:
        def reloaded() -> None:
            try:
                host.emit("frames_reloaded", folder=str(_image_folder() or ""))
            except Exception:                             # noqa: BLE001
                pass
        reviewer.on_reload(reloaded)
    ports = getattr(app, "ports", None)
    toolbar = getattr(getattr(ports, PLUGIN_TOOLBAR, None), "widget", None)
    if toolbar is None:
        return
    old = _SCREEN.get("strip")
    if old is not None:
        old.close()
    from council_qt.widgets.plugin_panels import PluginStrip
    try:
        title = app.window().windowTitle() or "Typhon (plugins)"
    except Exception:                                     # noqa: BLE001
        title = "Typhon (plugins)"
    strip = PluginStrip(app, host, toolbar, say=say, title=title)
    _SCREEN["strip"] = strip
    app._plugin_strip = strip
    # A set-up switched a plugin on (API 1.3): its button shows now.
    host.plugins_changed_fn = strip.refresh


def _run_frames(current: Optional[Path]) -> List[Path]:
    """Every saved frame of the run `current` belongs to, in the slider's
    order (the folder as the slider lists it)."""
    reviewer = _LIVE.reviewer
    if current is None or reviewer is None:
        return []
    from council_core import datasets as ds
    run = ds.describe(current)["run"]
    if not run:
        return [current]
    return [Path(f) for f in list(reviewer.files)
            if ds.describe(f)["run"] == run]


def add_to_dataset() -> Dict[str, Any]:
    """Add the frame on screen — or a stretch of its run, or the whole run —
    to a dataset (a dialog asks which). Script-linkable: the "Add to
    dataset…" button beside PNG / Raw.

    Keys: summary"""
    from council_qt.widgets import datasets_window as dw

    current = _shown_frame()
    reviewer = _LIVE.reviewer
    crop = None
    roi = getattr(reviewer, "roi", None) if reviewer is not None else None
    try:
        crop = roi.get() if roi is not None else None
    except Exception:                                     # noqa: BLE001
        crop = None
    camera = getattr(_RIG.active, "name", "") if _LIVE.device is not None \
        else ""
    said = dw.add_to_dataset(_SCREEN.get("app"), current=current,
                             run_frames=_run_frames(current), camera=camera,
                             crop=crop)
    window = _SCREEN.get("datasets")
    if said and window is not None:
        try:
            window.refresh()
        except RuntimeError:                  # its window was closed away
            _SCREEN["datasets"] = None
    return {"summary": said or "Nothing added."}


def open_datasets() -> Dict[str, Any]:
    """Open the Datasets window: every dataset, its pictures, Remove, Send to
    a plugin, Merge, Rename, Delete. Script-linkable.

    Keys: summary"""
    from council_qt.widgets.datasets_window import DatasetsWindow

    window = _SCREEN.get("datasets")
    if window is not None:
        try:
            window.isVisible()
        except RuntimeError:
            window = None
    if window is None:
        host = _plugin_host()
        say = None
        app = _SCREEN.get("app")
        if app is not None:
            port = getattr(getattr(app, "ports", None), "capture_status", None)
            say = getattr(port, "set", None)
        window = DatasetsWindow(host, say=say)
        _SCREEN["datasets"] = window
    window.refresh()
    window.show()
    window.raise_()
    window.activateWindow()
    return {"summary": "Datasets opened."}


def _reviewer_for(app: Any, canvas: Any, scrubber: str, folder: str,
                  current: str, roi: str, view_status: str) -> Any:
    """A CaptureReviewer for this app, or None when it should not have one.

    None when a generated _FrameBrowser already drives the slider (it is
    stored as ports.browse_<slider port>): two controllers drawing into one
    canvas is how a frame you scrubbed to gets replaced by a live one.
    """
    ports = getattr(app, "ports", None)
    if ports is None or getattr(ports, f"browse_{scrubber}", None) is not None:
        return None
    slider = getattr(getattr(ports, scrubber, None), "widget", None)
    where = getattr(ports, folder, None)
    if where is None or not all(callable(getattr(slider, name, None))
                                for name in ("set_range", "on_step", "set")):
        return None
    from council_core import cameras
    from council_qt.widgets.capture_review import CaptureReviewer

    return CaptureReviewer(
        canvas=canvas, scrubber=slider, folder=where,
        current=getattr(ports, current, None) if current else None,
        roi=getattr(ports, roi, None) if roi else None,
        view=getattr(ports, view_status, None) if view_status else None,
        feed=_Feed(), window_us=int(cameras.DEFAULT_ACCUMULATE_MS * 1000),
        parent=app)


def _hook_start_boxes(app: Any) -> None:
    """Note each change of a box beside Start (the ports named in
    START_BOXES), so Start can tell a box changed after a preset from one
    left as it was before it (_box_is_newer)."""
    ports = getattr(app, "ports", None)
    for box in START_BOXES:
        port = getattr(ports, box, None) if ports is not None else None
        hook = getattr(port, "on_change", None)
        if not callable(hook):
            continue
        try:
            hook(lambda *_a, b=box: _box_changed(b))
        except Exception:                                 # noqa: BLE001
            continue                    # a port with no change hook
        _LIVE.hooked_boxes.add(box)


def _hook_typed_timer(app: Any, say: Optional[Callable[[str], Any]],
                      port_name: str = "timer_s") -> None:
    """A number TYPED into the timer box is applied when the box is left,
    as when Return is pressed. The box is an editable dropdown whose link
    runs on textActivated, which Qt sends on leaving it only for text that
    is already one of its items (measured, review: "3" typed, focus moved —
    the box said 3, the camera kept 1 s, and the line said "every 1 s").
    Return (and a pick from the list) already ran the link: the value is
    then the camera's, and nothing is written twice."""
    ports = getattr(app, "ports", None)
    widget = getattr(getattr(ports, port_name, None), "widget", None)
    line_edit = getattr(widget, "lineEdit", None)
    edit = line_edit() if callable(line_edit) else None
    if edit is None:
        return                      # not an editable box: its link is enough

    def left() -> None:
        device = _LIVE.device
        setup = getattr(device, "capture", None)
        if setup is None or not widget.isEnabled():
            return
        text = str(widget.currentText() or "")
        word = text.lower().replace("seconds", "").replace("sec", "") \
            .rstrip("s").strip()
        try:
            if abs(float(word) - float(setup.every_s)) < 1e-9:
                return              # Return or the list already applied it
        except ValueError:
            pass                    # refused below, in words
        try:
            said = set_timer(text).get("summary", "")
        except Exception as exc:                          # noqa: BLE001
            # Refused: the box goes back to the camera's value (_set_capture
            # tells the views), and why is said.
            said = f"Timer every: {exc}"
        if say is not None and said:
            try:
                say(said)
            except Exception:                             # noqa: BLE001
                pass

    edit.editingFinished.connect(left)
    app._typed_timer_hook = left


#: The text a "Capture now" button starts with (Typhon's "Capture now (F9)").
CAPTURE_BUTTON = "Capture now"


def _attach_capture_now(app: Any, say: Optional[Callable[[str], Any]]
                        ) -> None:
    """F9 ANYWHERE IN THE APP does what Capture now does — the main window
    and a picture popped out of it alike (an application-wide shortcut) —
    and says it in the status line; only in an app with a Capture now
    button or the capture set-up's boxes. The app's "Capture now" button,
    when it has one, is enabled only while a press can fire (_capture_
    button_state, every tick)."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWidgets import QPushButton
    except Exception:                                     # noqa: BLE001
        return

    def pressed() -> None:
        said = capture_now().get("summary", "")
        if say is not None and said:
            try:
                say(said)
            except Exception:                             # noqa: BLE001
                pass

    button = None
    try:
        button = next((b for b in app.findChildren(QPushButton)
                       if b.text().startswith(CAPTURE_BUTTON)), None)
    except Exception:                                     # noqa: BLE001
        button = None
    ports = getattr(app, "ports", None)
    has_set_up = ports is not None and getattr(ports, "capture_mode",
                                               None) is not None
    key = None
    if button is not None or has_set_up:
        # ONLY AN APP THAT CAPTURES ON A TRIGGER takes F9 — one with a
        # Capture now button or the capture set-up's boxes (Typhon). Every
        # other app attached here (Barbie) leaves the key alone (review:
        # F9 in a Barbie said to choose a mode on a tab it does not have).
        try:
            key = QShortcut(QKeySequence(CAPTURE_KEY), app)
            key.setContext(Qt.ShortcutContext.ApplicationShortcut)
            key.activated.connect(pressed)
        except Exception:                                 # noqa: BLE001
            key = None
    _LIVE.capture_key = key
    app._capture_now_key = key
    if button is not None:
        # GREYED MUST LOOK GREYED: the generated style sheet has no
        # :disabled rule, so a disabled button was drawn as an enabled one.
        name = button.objectName()
        selector = f"QPushButton#{name}" if name else "QPushButton"
        button.setStyleSheet(
            f"{button.styleSheet()}\n{selector}:disabled {{ color: #8fa9b2; "
            f"border: 1px dashed #8fa9b2; }}")
    _LIVE.capture_button = button
    _capture_button_state()


def _capture_button_state() -> None:
    """Capture now is enabled while a press fires a trigger: capturing,
    in a triggered run Typhon fires (Software, Timer — or any snapshot
    run); else greyed, and its tooltip says why."""
    button = _LIVE.capture_button
    if button is None:
        return
    trig = _LIVE.trigger_run
    on = bool(_LIVE.capturing and trig is not None and trig.typhon_fires)
    try:
        if button.isEnabled() != on:
            button.setEnabled(on)
        if on:
            tip = f"Fire one trigger now ({CAPTURE_KEY} does the same)"
        elif trig is not None and _LIVE.capturing:
            tip = (f"This run waits for the camera's own input "
                   f"({trig.setup.source}) — Capture now fires a Software or "
                   f"Timer run")
        else:
            tip = ("For a triggered capture: choose Capture: Triggered: "
                   "exact or Triggered: snapshot (Basic tab), Start — then "
                   f"Capture now or {CAPTURE_KEY} takes each picture")
        if button.toolTip() != tip:
            button.setToolTip(tip)
    except RuntimeError:                                  # deleted
        _LIVE.capture_button = None


def _picker_for(app: Any, presets: str, area: str) -> Any:
    """A PresetPicker for this app's preset box and area line, or None when
    it has neither."""
    import sys

    ports = getattr(app, "ports", None)
    combo = getattr(ports, presets, None) if (ports is not None
                                              and presets) else None
    line = getattr(ports, area, None) if (ports is not None and area) \
        else None
    if combo is None and line is None:
        return None
    from council_qt.widgets.preset_picker import PresetPicker

    return PresetPicker(sys.modules[__name__], combo=combo, area=line,
                        parent=app)


def _tabs_for(app: Any, tabs: str, note: str) -> Any:
    """A SettingsTabs for this app's settings notebook, or None when it has
    none (the Barbie apps, a Typhon not yet updated from the example)."""
    import sys

    ports = getattr(app, "ports", None)
    port = getattr(ports, tabs, None) if (ports is not None and tabs) \
        else None
    book = getattr(port, "widget", None)
    if book is None or not callable(getattr(book, "insertTab", None)):
        return None
    from council_qt.widgets.settings_tabs import SettingsTabs

    boxes = {box: getattr(ports, box, None) for box in START_BOXES}
    font = None
    for box in ("frame_rate", "exposure", "gain"):
        widget = getattr(boxes.get(box), "widget", None)
        if widget is not None:
            font = widget.font()           # the app's own (Arial 11)
            break
    # The Basic tab's capture set-up boxes, where the app has them (a
    # Typhon updated from the example; an older one has none).
    capture = {name: getattr(ports, name, None)
               for name in SettingsTabs.CAPTURE_BOXES}
    return SettingsTabs(sys.modules[__name__], book,
                        note=getattr(ports, note, None) if note else None,
                        boxes=boxes, font=font, parent=app, capture=capture)


def _models_for(app: Any, models: str, model_filter: str, classified: str,
                folder: str, status: str = "") -> Any:
    """A ClassifierPicker for this app's model dropdown, or None when its
    model-name port is not a dropdown (or frame_classes cannot be had)."""
    ports = getattr(app, "ports", None)
    if ports is None or not models:
        return None
    try:
        import frame_classes
        from council_qt.widgets import classifier_picker
    except ImportError:
        return None
    return classifier_picker.attach_to(frame_classes, ports, models,
                                       model_filter, classified, folder,
                                       parent=app, status=status)


class _Feed:
    """What the reviewer is told about the capture. Read on the UI thread."""

    def capturing(self) -> bool:
        session = _LIVE.session
        return bool(_LIVE.capturing and session is not None and session.running)

    def previewing(self) -> bool:
        """The live view runs. Still True while a camera change has the
        stream stopped for a moment: the picture is coming straight back,
        and the slider should not leave the live end and return."""
        session = _LIVE.session
        return bool(_LIVE.previewing and session is not None
                    and (session.running or _LIVE.job is not None))

    def saving(self) -> bool:
        session = _LIVE.session
        return bool(session is not None and session.saving)

    def run(self) -> str:
        return _LIVE.run

    def written(self, start: int = 0) -> List[Any]:
        session = _LIVE.session
        return session.written(start) if session is not None else []

    def raw_growing(self, path: Any) -> bool:
        """Is `path` the .raw the camera is writing right now?"""
        device = _LIVE.device
        live = getattr(device, "raw_path", None) if device is not None else None
        if live is None:
            return False
        try:
            return Path(str(path)).resolve() == Path(str(live)).resolve()
        except OSError:
            return str(path) == str(live)


def play_pause() -> Dict[str, Any]:
    """Play the slider like a video, or pause it. Script-linkable."""
    reviewer = _require_reviewer()
    said = reviewer.play_pause()
    return {"summary": said, "view": reviewer.view_text()}


def toggle_view() -> Dict[str, Any]:
    """Swap the slider between the saved PNGs and the run's .raw."""
    reviewer = _require_reviewer()
    said = reviewer.toggle_view()
    return {"summary": said, "view": reviewer.view_text()}


def _require_reviewer() -> Any:
    reviewer = _LIVE.reviewer
    if reviewer is None:
        raise RuntimeError("this app has no capture slider to play")
    return reviewer


def _unique_run(out: Path) -> str:
    """The run's name, RESERVED in `out`: the time it started, with _2, _3
    added when a run of that name is already there (any of its files, or a
    folder of its name — a run of several cameras is a folder).

    Reserved, not just looked for (council_core.capture.reserve_run): its
    `<run>_frames.csv` is created with exclusive creation and its header
    written at once, and the recorder appends to it. Looking was not
    enough: two Typhon windows pressing Start in the same second into one
    folder both looked before either wrote anything, got the same name, and
    overwrote each other's frames silently (measured: 184-185 frames
    reported saved, 92-93 on disk — docs/typhon_multicamera_design.md 2.6).
    A shared name would also truncate the first run's .raw.

    Creates `out` if it is not there. Raises OSError when it cannot be
    written. Start uses _claim_run, which keeps the CSV open for the run's
    recorder."""
    from council_core import capture

    return capture.reserve_run(out, time.strftime("%Y%m%d_%H%M%S"))


def _claim_run(out: Path, base: Optional[str] = None) -> tuple:
    """_unique_run, with the reserved CSV still OPEN: (the run's name, the
    handle), for capture.run_recorder — never closed and opened again, so
    no other program can take the file in between (capture.claim_run).
    `base`: the name to start from (a "Typhon (plugins)" Start's, the one
    its plugins' start check was told); the time now otherwise."""
    from council_core import capture

    return capture.claim_run(out, base or time.strftime("%Y%m%d_%H%M%S"))


def _run_plan(host: Any, base: str, out: Path, device: Any,
              setup: Any) -> Any:
    """The run Start is about to make, for its plugins' start check (the
    plugin host's RunPlan; plugin design 3.6, 3.11): the active camera
    with its folder, area, Downsample and capture set-up. Read only."""
    slot = _RIG.active
    info = _LIVE.info
    try:
        area = tuple(device.roi().as_tuple())
    except Exception:                                     # noqa: BLE001
        area = (0, 0, 0, 0)
    factor = int(getattr(setup, "downsample", 1) or 1)
    method = (str(_downsample_state(device).get("method") or "")
              if factor > 1 else "")
    return host.plan_run(base, {slot.name: {
        "kind": str(getattr(info, "kind", "") or ""), "info": info,
        "capabilities": slot.capabilities, "folder": out, "area": area,
        "downsample": factor, "downsample_method": method,
        "capture": (dict(setup.as_record())
                    if getattr(device, "capture", None) is not None
                    else {})}})


def _on_network_share(path: Path) -> bool:
    """Is `path` on a network share (a UNC path or a mapped network drive)?"""
    import os

    text = str(path.absolute())
    if text.startswith(("\\\\", "//")):
        return True
    if os.name != "nt":
        return False
    drive = os.path.splitdrive(text)[0]
    if not drive or not drive.endswith(":"):
        return False
    try:
        import ctypes

        DRIVE_REMOTE = 4
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_REMOTE
    except Exception:                                     # noqa: BLE001
        return False


# ======================================================================
# The run's camera record (<run>_camera.json)
# ======================================================================
def _camera_listing(device: Any) -> Dict[str, Any]:
    """Every setting as the camera has it now, and whether the preset in
    use is still what the camera is set to: {"listed", "error", "preset",
    "changed"}. Read at Start BEFORE an exact run arms the camera's trigger
    — compared after, every exact run's record said "preset changed:
    TriggerMode", for a trigger Typhon set for the run itself."""
    try:
        listed = settings_list()["settings"]
        error = ""
    except Exception as exc:                              # noqa: BLE001
        listed, error = [], _said(exc)
    preset, changed = "", None
    try:
        preset, changed = _preset_still_in_use(listed, device.roi(), error,
                                               _held_triggers(device))
    except Exception:                                     # noqa: BLE001
        pass
    return {"listed": listed, "error": error, "preset": preset,
            "changed": changed}


def _camera_record(run: str, device: Any,
                   listing: Optional[Dict[str, Any]] = None,
                   setup: Any = None, armed: Any = None,
                   plugins: Optional[Dict[str, Any]] = None,
                   capture: Optional[Dict[str, Any]] = None
                   ) -> "tuple[Optional[Dict[str, Any]], str]":
    """The run's camera record as it is now; (the record, "") or (None, why
    it could not be made).

    NEVER A REASON NOT TO CAPTURE. The record is what lets the run be read
    later — which camera, where on its sensor, how it was set — but a camera
    that cannot describe itself, a full disk or a refused name is said in
    Start's summary, never raised: the frames are the user's data and the
    capture goes ahead.

    `listing` is _camera_listing's, read before an exact run armed the
    trigger; the Trigger rows are read AGAIN after arming, so the record
    shows the trigger as the run had it. The capture set-up and Downsample
    are their own blocks (`capture`, `downsample`); `plugins`, for a
    "Typhon (plugins)" run, what made it (the plugin host's
    record_plugins), its `plugins` block; `capture`, for such a run, the
    capture block its triggering plugin made (the same block: today's
    _capture_record, plugin design 2.4 item 8), else it is made here."""
    from council_core import camera_record

    if listing is None:
        listing = _camera_listing(device)
    listed = list(listing.get("listed") or [])
    error = str(listing.get("error") or "")
    if armed is not None and listed:
        try:
            fresh = {s.key: s.as_dict() for s in device.settings_provider()
                     .describe_groups(["Trigger"])}
            listed = [fresh.get(str(row.get("key")), row) for row in listed]
        except Exception:                                 # noqa: BLE001
            pass
    try:
        limits, area = device.limits(), device.roi()
        info = _LIVE.info
        camera = {k: getattr(info, k, "") for k in
                  ("backend", "model", "serial", "vendor", "kind")}
        camera["label"] = getattr(info, "label", "") or ""
        return camera_record.build(
            run=run, camera=camera, sensor=(limits.width, limits.height),
            area=area.as_tuple(), settings=listed, settings_error=error,
            preset=str(listing.get("preset") or ""),
            preset_changed=listing.get("changed"), app=_app_identity(),
            software=_software(), host=_host_name(),
            capture=(capture if capture is not None
                     else _capture_record(run, setup, armed)),
            downsample=_downsample_record(device, area),
            plugins=plugins), ""
    except Exception as exc:                              # noqa: BLE001
        return None, _not_recorded(run, exc)


def _capture_record(run: str, setup: Any, armed: Any
                    ) -> Optional[Dict[str, Any]]:
    """The run's capture set-up for its camera record: None for a camera
    with none (an event camera)."""
    from council_core import triggered

    if setup is None:
        return None
    out = dict(setup.as_record())
    if setup.triggered:
        out["triggers_file"] = f"{run}{triggered.TRIGGERS_SUFFIX}"
    if isinstance(armed, dict) and armed.get("entry"):
        out["armed"] = {"trigger": armed.get("entry"),
                        "source": armed.get("source"),
                        "changed": list(armed.get("said") or [])}
    return out


def _save_camera_record(folder: Path, run: str, record: Dict[str, Any]
                        ) -> "tuple[Optional[Path], str]":
    """Write it beside the run's other files: (its path, "") or (None, why
    not) — see _camera_record."""
    from council_core import camera_record

    try:
        return camera_record.write(folder, run, record), ""
    except Exception as exc:                              # noqa: BLE001
        return None, _not_recorded(run, exc)


def _not_recorded(run: str, exc: BaseException) -> str:
    from council_core import camera_record

    return (f"The run's camera record ({run}{camera_record.RECORD_SUFFIX}) "
            f"was NOT written: {_said(exc)}.")


def _held_triggers(device: Any) -> Optional[Dict[str, Any]]:
    """Every trigger's settings by trigger_key, when the preset in use holds
    other triggers' (camera_presets.capture saves them all): {} when it
    holds none — nothing to read — and None when they could not be read."""
    from council_core import camera_settings

    held = _LIVE.preset_in_use
    if not held or not any(camera_settings.split_trigger_key(k)
                           for k in held.get("settings") or {}):
        return {}
    try:
        return dict(device.settings_provider().trigger_settings(
            selected=True))
    except Exception:                                     # noqa: BLE001
        return None


def _preset_still_in_use(listed: List[Dict[str, Any]], area: Any,
                         error: str = "",
                         triggers: Optional[Mapping[str, Any]] = None
                         ) -> "tuple[str, Optional[Dict[str, Any]]]":
    """(the preset's name, None) when the camera is still as the preset in
    use left it, else ("", {"name", "differs"}) — or ("", None) with none.

    COMPARED, NOT ASSUMED. Every way of changing the camera (a box beside
    Start, the settings window, Apply area, a hand-written link) would
    have to remember to forget the preset; comparing the preset with the
    camera at Start catches all of them. A setting another one owns at the
    moment (an exposure time under auto exposure) is not compared: the
    camera moves it, and the preset that turned the auto loop on is still
    what the camera is set to.

    WHAT COULD NOT BE COMPARED IS NOT CONFIRMED. With the settings
    unreadable (`error`) nothing was compared, and a key of the preset the
    camera no longer lists cannot be compared — the record then names no
    preset and says why, rather than the preset's name beside a camera
    whose gain had really changed (MEASURED before: a box set the gain to
    9 after preset "Day" (gain 3), the node map timed out at Start, and the
    run's record said "Day").

    THE OTHER TRIGGERS a preset holds (camera_settings.trigger_key) are not
    rows; `triggers` is every trigger's settings as the camera has them now
    (_held_triggers), None when they could not be read."""
    from council_core import camera_settings

    held = _LIVE.preset_in_use
    if not held:
        return "", None
    if error:
        return "", {"name": held["name"],
                    "differs": [f"the settings could not be read: {error}"]}
    now = {str(row.get("key")): row for row in listed}
    differs = []
    for key, value in dict(held.get("settings") or {}).items():
        if camera_settings.split_trigger_key(key):
            if triggers is None or key not in triggers or \
                    not camera_settings.same(value, triggers[key]):
                differs.append(key)
            continue
        row = now.get(key)
        if row is None:
            differs.append(key)         # nothing to compare it with
            continue
        if row.get("held") or row.get("read_only"):
            continue
        if not camera_settings.same(value, row.get("value")):
            differs.append(key)
    roi = held.get("roi")
    if roi is not None and tuple(roi) != tuple(area.as_tuple()):
        differs.append("area")
    if differs:
        return "", {"name": held["name"], "differs": differs}
    return str(held["name"]), None


def _preset_now_in_use(name: str, settings: Dict[str, Any], roi: Any) -> None:
    """The camera was just put back to (or saved as) preset `name`."""
    _LIVE.preset_in_use = {
        "name": name, "settings": dict(settings or {}),
        "roi": tuple(roi.as_tuple()) if roi is not None else None}


def _app_identity() -> Dict[str, Any]:
    """The app running the capture, from its own project folder: the
    window's title, the Designer project, the example it was built from and
    when it was last generated. Fields that cannot be read are left out,
    never guessed."""
    import json

    folder = _project_dir()
    out: Dict[str, Any] = {"folder": str(folder)}
    try:
        manifest = json.loads((folder / "manifest.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    try:
        gspec = json.loads((folder / "project.gspec").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        gspec = {}
    if isinstance(manifest, dict):
        for key, field in (("project", "name"), ("example", "example"),
                           ("generated", "updated"), ("created", "created"),
                           ("toolkit", "toolkit")):
            if manifest.get(field):
                out[key] = str(manifest[field])
    window = gspec.get("window") if isinstance(gspec, dict) else None
    title = str(window.get("title") or "") if isinstance(window, dict) else ""
    if title:
        out["name"] = title
    return out


#: The camera record's own version of what frame_camera writes into it.
RECORD_WRITER = 1


def _software() -> Dict[str, Any]:
    """Which software made the run: the Council's version (branding) and the
    commit it is checked out at, read from its git folder's files — "" in a
    build that has none."""
    import platform

    from council_core import camera_record

    root = Path(__file__).resolve().parent
    try:
        import branding
        version = str(getattr(branding, "VERSION", "") or "")
    except Exception:                                     # noqa: BLE001
        version = ""
    return {"council_version": version,
            "source_commit": camera_record.source_commit(root),
            "frame_camera": RECORD_WRITER,
            "python": platform.python_version()}


def _host_name() -> str:
    """This PC's name, the host name alone (as frame_classes records it)."""
    import os
    import socket

    name = os.environ.get("COMPUTERNAME", "")
    if not name:
        try:
            name = socket.gethostname()
        except OSError:
            name = ""
    return name.split(".")[0].strip()


# ======================================================================
# Camera setup — which camera this app is for, and what it needs
# ======================================================================
def current_choice() -> Optional[str]:
    """The camera this app is set up for ("basler", "prophesee") or None."""
    from council_core import camera_setup

    path = _LIVE.setup_path
    return camera_setup.load_choice(path) if path is not None else None


def setup(parent: Any = None) -> Dict[str, Any]:
    """Run the camera setup wizard, then list the chosen camera's devices.

    Script-linkable: a "Camera setup…" button calls this with no inputs and
    gets the same rows/notes/summary a scan returns, so finishing the wizard
    refreshes the camera list for the camera just chosen.

    Keys: rows, summary, notes
    (stated here because the dict is built, not written as a literal, so
    the Wiring group and the code writer could not read them otherwise)
    """
    from council_core import camera_setup

    path = _LIVE.setup_path or _fallback_setup_path()
    _LIVE.setup_path = path
    _tell_the_scan_what_is_open()
    if _dialogs_disabled():
        said = "Camera setup skipped — dialogs are disabled."
    else:
        from PySide6.QtWidgets import QApplication
        from council_qt.widgets import camera_wizard

        window = parent or QApplication.activeWindow()
        title = window.windowTitle() if window is not None else ""
        host = _plugin_host()
        # Tick boxes, not one choice. Today's Typhon offers its built-in
        # camera kinds (a window runs a Basler beside an EVK4, Andy 16
        # November 2026); a "Typhon (plugins)" project one check box per
        # camera plugin with a set-up, each bringing its guide, checks and
        # scan (plugin design 2.4 item 15).
        families = (camera_setup.builtin_families() if host is None
                    else host.camera_families())
        try:
            ticked = camera_wizard.run_families_wizard(
                window, path, families, app_name=title, held=_held_names)
        except getattr(camera_wizard, "NoQtApplication", ()) as exc:
            said = f"Camera setup skipped — {exc}."
        else:
            said = (f"Set up for "
                    f"{camera_setup.families_label(ticked, families)}."
                    if ticked else
                    "Camera setup cancelled — nothing changed.")
    listed = list_cameras()
    listed["summary"] = f"{said} {listed['summary']}"
    return listed


def _tell_the_scan_what_is_open() -> None:
    """The wizard's Basler scan must not open a camera this app already has
    open: a second open fails on real hardware (the emulator allows it). It
    is told about every camera slot (multi-camera design 2.2) — with one
    camera, the one camera as before — and, for a "Typhon (plugins)"
    project's scans, the name each goes by in the rig."""
    try:
        from council_qt.widgets import camera_wizard
    except Exception:                                     # noqa: BLE001
        return
    camera_wizard.held_keys = (
        lambda: [slot.info.key for slot in _RIG
                 if getattr(slot, "info", None) is not None])
    camera_wizard.held_names = _held_names


def _first_run(app: Any) -> None:
    """The wizard, then the camera list it implies, straight into the panel."""
    out = setup(parent=app)
    for port, key in (("cameras", "rows"), ("camera_notes", "notes"),
                      ("capture_status", "summary")):
        target = getattr(getattr(app, "ports", None), port, None)
        if target is not None:
            try:
                target.set(out[key])
            except Exception:                             # noqa: BLE001
                pass


def _setup_path_for(app: Any) -> Path:
    """camera_setup.json beside the app's own app.py."""
    import inspect

    from council_core import camera_setup

    try:
        return camera_setup.setup_path(
            Path(inspect.getfile(type(app))).resolve().parent)
    except (TypeError, OSError):
        return _fallback_setup_path()


def _fallback_setup_path() -> Path:
    """Beside the script that was run: a generated app's main.py."""
    import sys

    from council_core import camera_setup

    return camera_setup.setup_path(Path(sys.argv[0] or ".").resolve().parent)


def _dialogs_disabled() -> bool:
    import os

    return bool(os.environ.get("COUNCIL_NO_DIALOGS"))


def _port(app: Any, name: str) -> Any:
    ports = getattr(app, "ports", None)
    found = getattr(ports, name, None) if ports is not None else None
    if found is None:
        raise RuntimeError(f"this app has no {name!r} port")
    return found


def _port_widget(app: Any, name: str) -> Any:
    widget = getattr(_port(app, name), "widget", None)
    if widget is None:
        raise RuntimeError(f"the {name!r} port has no widget")
    return widget


def _status_line(stats: Any, frame: Any) -> str:
    # The display drops in capture.SCREEN_DROPS's words, as every line.
    line = stats.line()
    note = _rate_note()
    if note:
        # Beside the MEASURED rate, so the two can be compared while the
        # sliding window catches up with the new one.
        head, sep, rest = line.partition(" · ")
        line = f"{head}{note}{sep}{rest}"
    meta = getattr(frame, "meta", None) or {}
    if frame is not None and _can("events"):
        # An event camera has no frame rate. What the number above counts is
        # accumulation windows; the event rate is the sensor's own measure.
        line += f" · {meta.get('events', 0)} events/window"
        rate = meta.get("event_rate_hz") or 0.0
        if rate:
            line += f" · {rate / 1000.0:.1f} kev/s"
    if _LIVE.network:
        line += " · NETWORK FOLDER: save locally, copy after"
    return line


# ======================================================================
# The area of interest
# ======================================================================
def set_area(area: Any) -> Dict[str, Any]:
    """The camera's own area, from a box drawn on (or typed for) the LIVE
    picture — so future frames ARE that part of the sensor.

    Not a crop. Cropping moves every pixel over the link and throws most of
    them away; a sensor AOI reads out less, which on a boA5320-150cm is the
    frame rate, and on an event camera stops the masked pixels emitting at all.

    THE BOX IS IN PICTURE PIXELS; THE CAMERA WANTS SENSOR PIXELS. The live
    picture of a camera with an area set IS that area, so the box is moved
    by the origin of the area the frame on screen was taken with
    (Frame.meta["aoi"]). Before, it was sent as it was: after one change of
    area, the next box drawn landed somewhere else on the sensor. A box on a
    SAVED frame is refused — that frame's area may not be the camera's now —
    and so is a box that runs past the live picture, which was not drawn on
    it (the camera's area in sensor pixels, left in the box by an older
    hand-edited handler, walked across the sensor with each press).
    `set_camera_area` takes sensor pixels as they are.

    A DOWNSAMPLED PICTURE (Typhon's averaging, Frame.meta "reduce") is
    that many times smaller than the camera's area: the box is scaled up by
    the factor before the origin is added. (A camera's own binning needs
    nothing: its area is in binned pixels, as the picture is.)

    The request is SNAPPED to what the sensor accepts and the result says
    what was actually taken. `crop` is "" — the crop box was drawn on the old
    picture and means nothing on the new one — and the camera's area is never
    written into it.

    Refused while capturing (see _refuse_while_capturing).

    Keys: area, crop, snapped, summary, pending
    """
    from council_core import cameras

    device = _require_device()
    box = _parse_area(area)
    if box is None:
        raise RuntimeError("type the area as x, y, w, h")
    reviewer = _LIVE.reviewer
    on_saved = getattr(reviewer, "showing_saved", None)
    if callable(on_saved) and on_saved():
        raise RuntimeError(
            "that box is on a saved frame, whose area may not be the "
            "camera's now — drag the slider to its end (live) and draw the "
            "area on the live picture")
    x0, y0, width, height = _picture_area(device)
    scale = max(1, int(_LIVE.shown_reduce or 1))
    width, height = width // scale, height // scale
    if box[0] + box[2] > width or box[1] + box[3] > height:
        # NOT A BOX ON THIS PICTURE: one drawn on it always fits inside it.
        # Typically the camera's own area (sensor pixels) left in the crop
        # box — by an older project's Connect or Apply-area handler that
        # was edited by hand, so Update from example kept it. Moved by the
        # origin anyway, each press walked the area across the sensor
        # (measured: 100, 60, 320, 240 became 200, 120, 320, 240).
        raise RuntimeError(
            f"the box {box[0]}, {box[1]}, {box[2]}, {box[3]} runs past the "
            f"live picture ({width} x {height}) — draw it on the picture; "
            f"the camera's own area in sensor pixels is set in Camera "
            f"settings")
    return _change_area(cameras.Roi(box[0] * scale + x0, box[1] * scale + y0,
                                    box[2] * scale, box[3] * scale))


def set_camera_area(area: Any) -> Dict[str, Any]:
    """The camera's own area typed in SENSOR pixels (x, y, w, h), as
    `current_area` reports it — for a "camera area" box, not a drawn one.

    Keys: area, crop, snapped, summary, pending
    """
    from council_core import cameras

    _require_device()
    box = _parse_area(area)
    if box is None:
        raise RuntimeError("type the camera's area as x, y, w, h")
    return _change_area(cameras.Roi(*box))


def full_frame() -> Dict[str, Any]:
    """Give the whole sensor back.

    Keys: area, crop, snapped, summary, pending
    """
    from council_core import cameras

    device = _require_device()
    limits = device.limits()
    return _change_area(cameras.Roi(0, 0, limits.width, limits.height))


def current_area() -> Dict[str, Any]:
    """The camera's area now, in sensor pixels, and the sensor's size."""
    device = _require_device()
    area, limits = device.roi(), device.limits()
    full = area.as_tuple() == (0, 0, limits.width, limits.height)
    text = _area_text(area)
    return {"area": text, "sensor": f"{limits.width}x{limits.height}",
            "full": full,
            "summary": (f"Camera area: the whole sensor ({limits.width}x"
                        f"{limits.height})." if full else
                        f"Camera area: {text} of {limits.width}x"
                        f"{limits.height}.")}


def _picture_area(device: Any) -> tuple:
    """The live picture on the sensor, (x, y, w, h): its (0, 0) is at x, y
    and it is w x h pixels — the area of the frame on screen, or the
    camera's area if none has been shown yet."""
    aoi = _LIVE.shown_aoi
    if aoi is not None and len(aoi) >= 4:
        return tuple(int(v) for v in aoi[:4])
    area = device.roi()
    return int(area.x), int(area.y), int(area.w), int(area.h)


def _change_area(roi: Any) -> Dict[str, Any]:
    """Keys: area, crop, snapped, summary, pending"""
    from council_core import camera_settings, cameras

    device = _require_device()
    _refuse_while_capturing("changing the camera's area")
    _refuse_while_busy("change the camera's area")
    limits = device.limits()
    if not cameras.on_sensor(roi, limits):
        # Typed in sensor pixels (the settings window's area box): an area
        # wholly off the sensor was pulled to its corner and called
        # "snapped" — another part of the scene.
        raise RuntimeError(cameras.off_sensor(roi, limits))
    stop = bool(camera_settings.stops_needed(device, {}, roi))

    def work() -> Any:
        if device.streaming and camera_settings.area_unchanged(device, roi):
            # Already so: a streaming Basler would refuse even this write
            # (measured: "Full sensor" on a full-sensor live view raised).
            return device.roi()
        return device.set_roi(roi)

    def finish(got: Any) -> Dict[str, Any]:
        text = _area_text(got)
        snapped = tuple(got.as_tuple()) != tuple(roi.as_tuple())
        return {"area": text, "crop": "", "snapped": snapped, "ok": True,
                "what": "area", "pending": False,
                "summary": (f"Camera area set to {text}"
                            + (" — snapped to what the sensor accepts."
                               if snapped else "."))}

    return _run_change("Changing the camera's area", work, finish, stop)


def _parse_area(value: Any):
    """x, y, w, h from text — or None.

    `frame_roi.parse_roi` is the same idea for the crop-on-save path and is
    reused rather than re-implemented, so the two never disagree about what a
    box means.
    """
    if value is None:
        return None
    if isinstance(value, (tuple, list)) and len(value) == 4:
        try:
            box = tuple(int(v) for v in value)
        except (TypeError, ValueError):
            return None
        return box if min(box) >= 0 else None
    import frame_roi
    parsed = frame_roi.parse_roi(value)
    return tuple(parsed) if parsed else None


def _area_text(roi: Any) -> str:
    return f"{roi.x}, {roi.y}, {roi.w}, {roi.h}"


def _roi_or_none(device: Any) -> Any:
    """The camera's area now, or None when it cannot say."""
    try:
        return device.roi()
    except Exception:                                     # noqa: BLE001
        return None


# ======================================================================
# Changing the camera: the rules, and the worker for what needs a stop
# ======================================================================
#: How long a change that needs the stream stopped is waited for before the
#: caller is handed "applying…" and the window carries on. The usual case
#: finishes well inside it — measured on pylon's emulator with the live view
#: running: a preset changing the pixel format and the area held the UI
#: thread 35 ms (median, max 51), the area alone 43 ms; a preset of live
#: settings only, 3.6 ms. A camera at 2 fps, whose grab loop waits ~0.5 s for
#: its frame, is handed "pending" instead of freezing the window that long.
APPLY_WAIT_SECONDS = 0.15

#: How long Disconnect waits for a change in progress to finish.
JOB_JOIN_SECONDS = 5.0


def _refuse_while_capturing(what: str) -> None:
    """ONE SET-UP PER RUN. A Basler's area change used to restart the stream
    INTO the running capture — one run, frames of two sizes — and an EVK4's
    .raw would change meaning halfway. So a change of area, a preset, or a
    setting the stream is in the way of waits for Stop, on every camera."""
    if _LIVE.capturing:
        raise RuntimeError(
            f"stop the capture before {what} — one run keeps one camera "
            f"set-up, so all of its frames (and its .raw) stay comparable")


def _refuse_while_busy(what: str) -> None:
    job = _LIVE.job
    if job is not None:
        raise RuntimeError(f"{job.label} — wait for it to finish, then "
                           f"{what}")


class _Job:
    """A camera change that needs the stream stopped, run off the UI thread.

    Stopping a grab loop waits for the frame in flight — up to the read
    timeout (a second) on a slow or triggered camera — and starting it again
    is a round of SDK calls. On the UI thread that froze the window. Here
    the worker stops the stream, makes the change, starts the live view
    again, and the UI thread (`_poll_job`, every tick) reports the outcome.
    While it runs, the live view is left alone (_manage_preview), Start
    and every other change are refused, and Disconnect waits for it.
    """

    def __init__(self, label: str, work: Callable[[], Any],
                 finish: Callable[[Any], Dict[str, Any]], session: Any):
        self.label = label
        self.work = work
        self.finish = finish
        self.session = session
        self.result: Any = None
        self.error: Optional[BaseException] = None
        self.restart_error = ""
        self.cancelled = False
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run,
                                       name="camera-change", daemon=True)

    def _run(self) -> None:
        session = self.session
        stopped = False
        try:
            if not session.stop():
                raise RuntimeError("the camera did not stop its stream "
                                   "cleanly to make the change")
            stopped = True
            self.result = self.work()
        except BaseException as exc:                      # noqa: BLE001
            self.error = exc
        finally:
            if stopped and not self.cancelled:
                try:
                    _prepare(session.device, recording=False)
                    session.start()
                except Exception as exc:                  # noqa: BLE001
                    self.restart_error = (f"The live view did not restart: "
                                          f"{exc}")
            self.done.set()


def _run_change(label: str, work: Callable[[], Any],
                finish: Callable[[Any], Dict[str, Any]],
                stop: bool) -> Dict[str, Any]:
    """Make a change to the camera; `stop` says the stream is in the way.

    Not in the way (or nothing streams): done here and now. In the way, on a
    camera whose stream may stop: a _Job, waited for APPLY_WAIT_SECONDS. In
    the way on a camera whose stream must never restart (an EVK4): refused —
    nothing an EVK4 offers needs it, so this is a guard, not a path.
    """
    session = _require_session()
    if stop and not session.running and getattr(session.device,
                                                "restartable", True):
        # The live view died by itself: nothing streams, but the device
        # still says it does, and would refuse the change for it.
        _release_dead_stream(session)
    if stop and session.running:
        if not getattr(session.device, "restartable", True):
            raise RuntimeError(
                "this camera's stream cannot be restarted on the same "
                "connection, and this change needs it stopped — Disconnect, "
                "Connect, then make the change before the live view starts")
        job = _Job(label, work, finish, session)
        _LIVE.job = job
        job.thread.start()
        if job.done.wait(APPLY_WAIT_SECONDS):
            return _finish_job(job, raise_errors=True)
        out = {"summary": f"{label}… the camera is restarting its stream; "
                          f"the result will show in the status line.",
               "pending": True, "area": "", "crop": _current_crop(),
               "snapped": False, "ok": True, "what": "pending"}
        # Told, so a settings window open beside the window that made the
        # change greys out and holds its writes until the answer comes,
        # rather than having each one refused "wait for it to finish".
        _announce(out)
        return out
    try:
        result = work()
    except Exception as exc:                              # noqa: BLE001
        from council_core.cameras import NeedsStop

        if (isinstance(exc, NeedsStop) and not stop and session.running
                and getattr(session.device, "restartable", True)
                and not _LIVE.capturing):
            # The camera refused live what it described as live (a node's
            # writability is the camera's to change): the same change, with
            # the stream stopped. NeedsStop is raised before any write.
            return _run_change(label, work, finish, True)
        raise RuntimeError(_said(exc)) from exc
    out = finish(result)
    _settle_crop(out)
    _announce(out)
    return out


def _settle_crop(out: Dict[str, Any]) -> None:
    """A change that moved the camera's area clears the crop box ("crop":
    "") — whoever made it. A link writes "crop" to the box itself, but the
    settings window, the preset picker and a late ("pending") answer write
    no port: the box drawn on the old picture stayed over the new one, and
    the next Apply area moved the camera again from there."""
    if out.get("crop") != "" or out.get("pending"):
        return
    port = getattr(_LIVE.reviewer, "roi", None)
    if port is None:
        return
    try:
        if str(port.get() or ""):
            port.set("")
    except Exception:                                     # noqa: BLE001
        pass


def _finish_job(job: _Job, raise_errors: bool) -> Dict[str, Any]:
    """The outcome of a finished job, said once, on the UI thread."""
    if _LIVE.job is job:
        _LIVE.job = None
    error = job.error
    out = None
    if error is None:
        try:
            out = job.finish(job.result)
        except Exception as exc:                          # noqa: BLE001
            # The change was made, but reading the camera back for the
            # answer failed (unplugged in between). Said like any failure:
            # swallowed by _poll_job, nobody heard anything, and a settings
            # window stayed greyed at "Applying…" until Disconnect.
            error = exc
    # The worker is done with the camera: the boxes beside Start that were
    # changed meanwhile are written now, on this (the UI) thread.
    boxes = _write_queued()
    if error is not None:
        said = f"{job.label} failed: {_said(error)}"
        if job.restart_error:
            said += f" {job.restart_error}"
        out = {"ok": False, "what": "failed", "summary": said,
               "error": _said(error), "pending": False}
        _announce(out)
        if raise_errors:
            raise RuntimeError(said) from error
        _tell_status(f"{said} {boxes}".strip())
        return out
    if job.restart_error:
        out["summary"] = f"{out['summary']} {job.restart_error}"
    _settle_crop(out)
    _announce(out)
    if not raise_errors:
        _tell_status(f"{out['summary']} {boxes}".strip())
    return out


def _poll_job() -> None:
    """Every tick: report a job that finished after its caller stopped
    waiting."""
    job = _LIVE.job
    if job is not None and job.done.is_set():
        try:
            _finish_job(job, raise_errors=False)
        except Exception:                                 # noqa: BLE001
            pass


def _tell_status(text: str) -> None:
    """Put a late answer where it will be read: the idle status line, and
    for a while the live line (which is rewritten every tick)."""
    _LIVE.idle = text
    _LIVE.reported = False
    _LIVE.rate_note = text if len(text) <= 60 else text[:57] + "…"
    _LIVE.rate_note_until = time.monotonic() + RATE_NOTE_SECONDS


def _said(exc: BaseException) -> str:
    from council_core.cameras import said_plainly

    # An OpenEB exception's text is a block of dashes, its category and
    # "Error <code>: " around the message (cameras.said_plainly), also when
    # a CameraError carries it ("could not open …: {exc}").
    text = said_plainly(str(exc)).strip() or type(exc).__name__
    return text.split(" : ")[0][:300]


def _announce(out: Dict[str, Any]) -> None:
    if _ASIDE["depth"]:
        # Work done on a camera that is not the active one (_on_slot): the
        # views show the active camera, and would take its news as theirs.
        return
    for listener in list(_LIVE.listeners):
        try:
            listener(dict(out))
        except Exception as exc:                          # noqa: BLE001
            print(f"[frame_camera] a camera-change listener failed: {exc!r}")


def on_camera_change(listener: Callable[[Dict[str, Any]], Any]
                     ) -> Callable[[], None]:
    """Call `listener(result)` ON THE UI THREAD after every change to the
    camera made through this module — a setting, a preset, the area — with
    the same dict the function returned, or the late answer of one that was
    still "pending" when it returned; and with {"what": "connected"} /
    {"what": "disconnected"}, and {"what": "pending"} when a change goes
    to the worker (its answer follows); {"what": "box", "box": ...} when a
    box beside Start wrote the camera (_box_written); {"what": "streaming"}
    when the live view starts or stops the stream (which settings can
    change live depends on it). For the settings window, its tabs and
    pop-outs, which must show what the camera actually took. Returns a function that removes the listener.
    Not script-linkable (it takes a function)."""
    if not callable(listener):
        raise RuntimeError("on_camera_change is for the app's own code (it "
                           "takes a function), not for a button")
    _LIVE.listeners.append(listener)

    def remove() -> None:
        try:
            _LIVE.listeners.remove(listener)
        except ValueError:
            pass

    return remove


def camera_state() -> Dict[str, Any]:
    """What a settings window needs to enable its controls: whether a camera
    is connected, capturing, busy with a change, streaming; its area and
    sensor size.

    Keys: connected, label, kind, capturing, busy, streaming, area, sensor,
    has_exposure, has_gain, has_capture, capture_now, summary
    """
    device = _LIVE.device
    session = _LIVE.session
    info = _LIVE.info
    trig = _LIVE.trigger_run
    out = {"connected": device is not None,
           "label": getattr(info, "label", "") if info else "",
           "kind": getattr(info, "kind", "") if info else "",
           "capturing": bool(_LIVE.capturing),
           "busy": _LIVE.job is not None,
           "streaming": bool(session is not None and session.running),
           "area": "", "sensor": "", "has_exposure": False,
           "has_gain": False, "summary": "No camera open.",
           # A capture set-up to choose (a frame camera), and whether
           # Capture now fires anything now (a triggered run of Software
           # or Timer, or any snapshot run).
           "has_capture": getattr(device, "capture", None) is not None,
           "capture_now": bool(_LIVE.capturing and trig is not None
                               and trig.typhon_fires)}
    if device is not None:
        limits = device.limits()
        out.update(area=_area_text(device.roi()),
                   sensor=f"{limits.width}x{limits.height}",
                   # As connect() says: a box beside Start that this camera
                   # cannot honour (an event camera's exposure) is greyed.
                   has_exposure=limits.exposure_us[1] > 0,
                   has_gain=limits.gain[1] > 0,
                   summary=f"Connected to {out['label']}.")
    return out


def _current_crop() -> str:
    """The crop box as it is — what a result leaves in the "roi" port when
    the picture did not change."""
    port = getattr(_LIVE.reviewer, "roi", None)
    try:
        return str(port.get() or "") if port is not None else ""
    except Exception:                                     # noqa: BLE001
        return ""


# ======================================================================
# Every setting the camera has (council_core.camera_settings)
# ======================================================================
#: The module whose open_settings(parent) shows the settings window. Looked
#: up when the button is pressed, so this module never imports a window.
SETTINGS_WINDOW_MODULE = "council_qt.widgets.camera_settings_window"


def camera_settings(parent: Any = None) -> Dict[str, Any]:
    """Open the camera's settings window — every setting the camera itself
    describes, and its presets. Script-linkable: a "Camera settings…" button
    calls this with no inputs.

    The window is SETTINGS_WINDOW_MODULE.open_settings(parent, show=...),
    which works through this module's settings_list / set_camera_setting /
    apply_camera_settings / list_presets / apply_preset / save_preset /
    delete_preset / rename_preset / current_area / camera_state and
    on_camera_change. A second press brings the open one forward.

    BUILT BUT NOT SHOWN under COUNCIL_NO_DIALOGS, as gui_settings builds its
    Python Scripts window: a test (or an offscreen check) can then press
    the button and work the window it would have seen. It is non-modal, so
    building it never waits on anyone.

    Keys: summary
    """
    if _LIVE.device is None:
        return {"summary": "Connect a camera first — its settings come from "
                           "the camera itself."}
    import importlib

    try:
        module = importlib.import_module(SETTINGS_WINDOW_MODULE)
    except ImportError:
        return {"summary": "The camera settings window is not part of this "
                           "build."}
    if parent is None:
        try:
            from PySide6.QtWidgets import QApplication

            parent = QApplication.activeWindow()
        except Exception:                                 # noqa: BLE001
            parent = None
    if parent is None and _LIVE.canvas is not None:
        # The attached app's window, so the settings window closes with it
        # rather than outliving it (nothing is "active" offscreen, or when
        # the press came while another program had the focus).
        try:
            parent = _LIVE.canvas.window()
        except Exception:                                 # noqa: BLE001
            parent = None
    hidden = _dialogs_disabled()
    try:
        _LIVE.settings_window = module.open_settings(parent, show=not hidden)
    except getattr(module, "NoQtApplication", ()) as exc:
        # A Tk build: said, not a process abort (see open_settings).
        return {"summary": f"Camera settings: {exc}."}
    label = getattr(_LIVE.info, "label", "") or "the camera"
    if hidden:
        return {"summary": f"Camera settings: {label} (not shown — dialogs "
                           f"are disabled)."}
    return {"summary": f"Camera settings: {label}."}


def settings_list(groups: Any = None) -> Dict[str, Any]:
    """Every setting the connected camera describes — key, label, group,
    type, value, min/max/step or choices, unit, read-only, live (False:
    the stream must stop to change it), held (why another setting owns it
    now) — as plain dicts, in the order a set is written. `groups` is the
    display order of the groups.

    `groups` (a group name, or a list of them) reads only those groups —
    what a pop-out of one category reads after every change, rather than
    every bias, filter and reading on the camera (a USB round trip each on
    an EVK4).

    Keys: settings, groups, camera, kind, capturing, summary
    """
    device = _require_device()
    wanted = _group_names(groups)
    cached = _LIVE.connect_listing
    try:
        if cached is not None:
            # Read by Connect a moment ago (connect: DESCRIBED ONCE).
            described = [s for s in cached if not wanted or s.group in wanted]
        elif wanted:
            described = device.settings_provider().describe_groups(wanted)
        else:
            described = device.settings()
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"the camera did not describe its settings: "
                           f"{_said(exc)}") from exc
    label = getattr(_LIVE.info, "label", "") or "camera"
    return {"settings": [s.as_dict() for s in described],
            "groups": list(dict.fromkeys(s.group for s in described)),
            "camera": label, "kind": getattr(_LIVE.info, "kind", ""),
            "capturing": bool(_LIVE.capturing),
            "summary": f"{len(described)} settings on {label}."}


def _group_names(groups: Any) -> List[str]:
    """A group name, or a list of them (a listbox selection), as a list."""
    if groups is None:
        return []
    if isinstance(groups, str):
        return [groups.strip()] if groups.strip() else []
    return [str(g).strip() for g in groups if str(g).strip()]


def set_camera_setting(key: Any, value: Any) -> Dict[str, Any]:
    """Write ONE setting and say what the camera took (clamped, snapped, or
    refused — `change`). A setting the stream is in the way of stops and
    restarts the live view (not while capturing); one that changes live
    (exposure, gain, a bias) applies at once, mid-capture too.

    Keys: change, key, value, ok, summary, pending
    """
    from council_core import camera_settings

    device = _require_device()
    _refuse_while_busy("change a setting")
    key = str(key or "").strip()
    try:
        provider = device.settings_provider()
        setting = provider.find(key)
    except camera_settings.SettingError as exc:
        raise RuntimeError(str(exc)) from exc
    # The setting just looked up, not the whole camera described again: a
    # settings window writes one of these per step of a slider.
    stop = bool(camera_settings.stops_needed(device, {key: value},
                                             described=[setting]))
    if stop or setting.per_run:
        # The capture set-up (per_run) is one per run too, though it
        # changes without stopping anything.
        _refuse_while_capturing(f"changing {setting.label}")
    if setting.group == "Trigger" and _LIVE.capturing and \
            _LIVE.armed is not None:
        raise RuntimeError(
            f"stop the capture before changing {setting.label} — this run "
            f"armed the camera's trigger itself, and Stop puts every "
            f"trigger back as it was")
    # Binning changes the area's own numbers (AREA_GROUPS), and so does
    # Downsample when the camera bins. Read before and after for those
    # only: the area is four node reads, and a slider writes one setting
    # per step.
    from council_core import triggered as _triggered
    moves_area = (setting.group in camera_settings.AREA_GROUPS
                  or key == _triggered.DOWNSAMPLE_KEY)
    before = _roi_or_none(device) if moves_area else None

    def work() -> Any:
        try:
            return provider.set(key, value, setting=setting)
        except camera_settings.SettingError as exc:
            raise RuntimeError(str(exc)) from exc

    def finish(change: Any) -> Dict[str, Any]:
        if change.ok and not change.skipped:
            _camera_set([key])
        # SAID AS THE ROW SAYS IT: its label and unit ("Picture window:
        # 99.9 ms", not "window_ms: 99.901"; a trail threshold in the ms
        # its row shows, not the µs the camera holds) — and, like a preset
        # or a reset, that the live view restarted when the write needed it.
        out = {"change": change.as_dict(), "key": key, "value": change.value,
               "ok": change.ok, "what": "setting", "pending": False,
               "summary": change.line(setting.label, *setting.shown())}
        now = _roi_or_none(device) if moves_area else None
        if now is not None and now != before:
            # The picture's pixels changed under the crop box: cleared, as
            # for any change of area (_settle_crop), and the area line and
            # the settings window's area box read again (area_moved).
            out.update(area=_area_text(now), crop="", area_moved=True)
            out["summary"] += (f" — the camera's area is now "
                               f"{_area_text(now)} (in its new pixels)")
        if key == _triggered.DOWNSAMPLE_KEY and change.ok and \
                not change.skipped:
            # How it is made, which the camera decides: "by the camera's
            # binning (Average)", or Typhon's averaging and why.
            out["summary"] += f" — {_downsample_words(device)}"
        if stop and change.ok and not change.skipped:
            out["summary"] += (". The live view restarted for it (the "
                               "stream must stop to change it).")
        if change.ok and not change.skipped and key in getattr(
                provider, "warns", ()):
            # A mode can stop the picture (TriggerMode On): said with the
            # answer, in the status line of the view that made it — one
            # feature read again, not the camera.
            try:
                warning = provider.find(key).warning
            except Exception:                             # noqa: BLE001
                warning = ""
            if warning:
                out["summary"] += f" — {warning}"
        return out

    return _run_change(f"Changing {setting.label}", work, finish, stop)


def apply_camera_settings(values: Any, area: Any = None) -> Dict[str, Any]:
    """Write a whole set (a dict of key: value, as settings_list keys them)
    and, optionally, the camera's area in SENSOR pixels — in a safe order,
    the stream stopped once if anything in it needs that. Refused while
    capturing. The settings window's "Apply".

    Keys: applied, area, crop, ok, summary, pending, restarted
    """
    from council_core import cameras

    if not isinstance(values, dict):
        raise RuntimeError("settings come as a dict of name: value")
    roi = None
    if area not in (None, ""):
        box = _parse_area(area)
        if box is None:
            raise RuntimeError("type the camera's area as x, y, w, h")
        roi = cameras.Roi(*box)
    return _apply_set(values, roi, "Applying the camera settings",
                      "settings", "")


def _apply_set(values: Dict[str, Any], roi: Any, label: str, what: str,
               name: str, live_ok: bool = False,
               triggers: Optional[Dict[str, Any]] = None,
               plugins: Any = None) -> Dict[str, Any]:
    """Write a set. `live_ok`: allowed while capturing when nothing in it
    needs the stream stopped and it holds no area — a category's settings
    put back as connected are then the same as changing each live, which
    a capture allows; a preset is still refused (one set-up per run).

    THE ANSWER SAYS WHAT NEEDED THE STREAM STOPPED ("restarted"), so a
    preset that applied live reads differently from one that blanked the
    live view for a moment, and the user knows which settings did it.

    `triggers`, when given, is every trigger as connected (trigger_key:
    value, _LIVE.as_connected_triggers): put back right after the set (on
    the worker with it, when the stream is stopped for it — a change among
    them that the stream is in the way of stops it too), and what that
    changed is said one line per trigger — a reset's.

    `plugins`, a "Typhon (plugins)" preset's split by owner (the plugin
    host's split_preset; `values` is its camera part): once the set is
    applied, each running plugin is handed its own values, and the keys
    kept for plugins not running are said.

    Keys: applied, area, crop, ok, summary, pending, restarted"""
    from council_core import camera_settings

    device = _require_device()
    doing = ("applying a camera set-up" if what != "preset"
             else "applying a preset")
    if not live_ok:
        _refuse_while_capturing(doing)
    # BUSY BEFORE THE CAMERA IS READ. Describing it is a read of every
    # node / facility, and a change on the worker owns the camera until it
    # has started the stream again (_Job) — the same reason the boxes beside
    # Start wait for it (QUEUED_BOXES).
    _refuse_while_busy("apply it")
    try:
        described = device.settings_provider().describe()
    except Exception:                                     # noqa: BLE001
        described = None
    checked = dict(values, **(triggers or {}))
    blocked = (camera_settings.stops_needed(device, checked, roi, described)
               if described is not None else
               camera_settings.stops_needed(device, checked, roi))
    if live_ok and (roi is not None or blocked):
        _refuse_while_capturing(doing)
    from council_core import triggered as _triggered
    if live_ok and any(_triggered.is_capture_key(k) for k in checked):
        # The capture set-up is one per run (Setting.per_run).
        _refuse_while_capturing(doing)
    if live_ok and _LIVE.capturing and _LIVE.armed is not None and any(
            k in camera_settings.TRIGGER_FEATURES or k == "TriggerSelector"
            or camera_settings.split_trigger_key(k) for k in checked):
        raise RuntimeError(
            "stop the capture before putting the trigger back — this run "
            "armed the camera's trigger itself, and Stop puts every trigger "
            "back as it was")
    stop = bool(blocked)
    # Another trigger's key in words ("Trigger mode (FrameBurstStart
    # trigger)"), not the preset's raw "TriggerMode[FrameBurstStart]".
    labels = camera_settings.labels_of(described or [], checked)
    restarted = [labels.get(k, "the area" if k == "area" else k)
                 for k in blocked]
    before = _roi_or_none(device)

    also: List[str] = []
    checked_downsample: List[str] = []

    def work() -> Any:
        applied = camera_settings.apply(device, values, roi)
        if triggers:
            try:
                also.extend(device.settings_provider().restore_triggers(
                    triggers))
            except Exception as exc:                      # noqa: BLE001
                also.append(f"the other triggers NOT put back — "
                            f"{_said(exc)}")
        # The set's own Binning rows are written after its Downsample
        # (BaslerSettings.plan): what they left is checked, never assumed.
        note = _check_downsample(device)
        if note:
            checked_downsample.append(note)
        return applied

    def finish(applied: Any) -> Dict[str, Any]:
        _camera_set(_changed_keys(applied) + (["TriggerMode"] if also
                                              else []))
        if what == "preset":
            # What the camera TOOK, so a value it snapped is not "changed
            # since" at Start; a preset only partly applied is not in use.
            _LIVE.preset_in_use = None
            if applied.ok:
                _preset_now_in_use(
                    name, {c.key: c.value for c in applied.changes if c.ok},
                    applied.roi)
        # Moved by its own area, or by binning in a set without one.
        moved = (roi is not None and applied.roi is not None) or (
            before is not None and _roi_or_none(device) != before)
        head = {"preset": f"Preset {name!r}",
                "reset": (f"{name} as connected" if name else
                          "Settings as connected")}.get(what,
                                                        "Camera settings")
        said = f"{head}: {applied.summary(labels)}"
        if also:
            said = said[:-1] + f"; {', '.join(also)}."
        if checked_downsample:
            said = said[:-1] + f" — {'; '.join(checked_downsample)}."
        if restarted:
            said += (f" The live view restarted for {', '.join(restarted)} "
                     f"(the stream must stop to change "
                     f"{'it' if len(restarted) == 1 else 'them'}).")
        elif getattr(device, "streaming", False):
            said += " Applied live."
        host = _plugin_host() if plugins is not None else None
        if host is not None:
            words = host.apply_preset_values(_RIG.active.name,
                                             plugins.plugins)
            words.append(host.kept_words(plugins.kept))
            words = [w if w.endswith(".") else w + "." for w in words if w]
            if words:
                said += " " + " ".join(words)
        return {"applied": applied.as_dict(), "ok": applied.ok,
                "area": _area_text(device.roi()),
                "crop": "" if moved else _current_crop(),
                "what": what, "name": name, "pending": False,
                "restarted": list(restarted), "summary": said}

    return _run_change(label, work, finish, stop)


# ======================================================================
# Back to a known state: as connected, or the camera's own factory set
# ======================================================================
def _snapshot_or_nothing(device: Any,
                         described: Any = None) -> Dict[str, Any]:
    """Every savable setting now, or {} when the camera cannot say — a
    camera that cannot describe itself still connects. `described`: its
    description, just read (_describe_or_none)."""
    from council_core import camera_settings

    try:
        return camera_settings.snapshot(device, described)
    except Exception:                                     # noqa: BLE001
        return {}


def _describe_or_none(device: Any) -> Any:
    """Every setting the camera describes, or None when it cannot."""
    try:
        return list(device.settings_provider().describe())
    except Exception:                                     # noqa: BLE001
        return None


def camera_defaults() -> Dict[str, Any]:
    """What "Reset" can put back: `values`, every setting as the camera had
    it when it was connected, and `factory`, what the camera calls its own
    factory set ("" when it has none to load — an EVK4).

    Keys: values, factory, summary
    """
    device = _require_device()
    try:
        factory = device.settings_provider().defaults_source()
    except Exception:                                     # noqa: BLE001
        factory = ""
    values = dict(_LIVE.as_connected)
    said = f"{len(values)} settings as connected"
    if factory:
        said += f"; the camera's own defaults: {factory}"
    return {"values": values, "factory": factory, "summary": said + "."}


def reset_setting(key: Any) -> Dict[str, Any]:
    """Put ONE setting back as the camera had it when it was connected —
    for an EVK4 that is the sensor's default (it is opened with them).
    The same rules as set_camera_setting.

    Keys: change, key, value, ok, summary, pending
    """
    _require_device()
    key = str(key or "").strip()
    if key not in _LIVE.as_connected:
        raise RuntimeError(f"{key or 'that setting'} was not read when the "
                           f"camera was connected — there is nothing to put "
                           f"back")
    return set_camera_setting(key, _LIVE.as_connected[key])


def reset_camera_settings(group: Any = None) -> Dict[str, Any]:
    """Put EVERY setting back as the camera had it when it was connected, in
    one safe-ordered set (the area is left alone: Full sensor is for that).
    Refused while capturing.

    `group` puts back one category only (a pop-out's "Reset"): its
    settings as connected, the rest left as they are. Allowed while
    capturing when every one of them changes live — the same as dragging
    each back by hand, which a capture allows.

    Keys: applied, area, crop, ok, summary, pending, restarted
    """
    device = _require_device()
    if not _LIVE.as_connected:
        raise RuntimeError("the camera's settings were not read when it was "
                           "connected — there is nothing to put back")
    wanted = _group_names(group)
    # The SELECTED trigger is in the set; a Basler has a mode, a source, an
    # edge and a delay for each of its triggers (nine on the emulator): one
    # left On stops the frames — Reset said "applied" over a burst trigger
    # still On — and one put back On from another line or edge waits for
    # the wrong signal. Every one goes back as connected.
    triggers = dict(_LIVE.as_connected_triggers)

    if not wanted:
        return _apply_set(dict(_LIVE.as_connected), None,
                          "Putting the settings back as connected", "reset",
                          "", triggers=triggers or None)
    # Before the group is read: a change on the worker owns the camera.
    _refuse_while_busy("put it back")
    try:
        keys = {s.key for s in
                device.settings_provider().describe_groups(wanted)}
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"the camera did not describe its settings: "
                           f"{_said(exc)}") from exc
    values = {k: v for k, v in _LIVE.as_connected.items() if k in keys}
    what = " and ".join(wanted)
    if not values:
        raise RuntimeError(f"{what}: nothing here was read when the camera "
                           f"was connected — there is nothing to put back")
    return _apply_set(values, None, f"Putting {what} back as connected",
                      "reset", what, live_ok=True,
                      triggers=(triggers if triggers
                                and "TriggerMode" in values else None))


def load_camera_defaults() -> Dict[str, Any]:
    """Load the camera's OWN factory settings — a Basler's UserSet
    "Default", which resets every setting and the area. The stream is
    stopped for it and started again (on a worker, like any change that
    needs a stop); refused while capturing, and on a camera with no such
    set (an EVK4 — use reset_camera_settings).

    Keys: area, crop, ok, summary, pending
    """
    device = _require_device()
    provider = device.settings_provider()
    source = provider.defaults_source()
    if not source:
        raise RuntimeError("this camera has no defaults of its own to load — "
                           "Reset puts its settings back as they were when "
                           "it was connected")
    _refuse_while_capturing("loading the camera's defaults")
    _refuse_while_busy("load the camera's defaults")

    notes: List[str] = []

    def work() -> Any:
        provider.load_defaults()
        # The factory set puts the binning back (and the area): Downsample,
        # which is Typhon's and kept as chosen, is made again from the
        # camera as it is now — with the stream still stopped for it. Left,
        # every frame was recorded as 2x camera binning at full size.
        note = _check_downsample(device, rebin=True)
        if note:
            notes.append(note)
        return device.roi()

    def finish(area: Any) -> Dict[str, Any]:
        text = _area_text(area)
        # Every setting went back: the latest word on all of the boxes.
        _camera_set(key for keys in START_BOXES.values() for key in keys)
        said = f"Loaded the camera's own defaults ({source}); its area is " \
               f"{text}."
        if notes:
            said = said[:-1] + f" — {'; '.join(notes)}."
        return {"area": text, "crop": "", "ok": True, "pending": False,
                "what": "defaults", "summary": said}

    return _run_change("Loading the camera's defaults", work, finish,
                       bool(getattr(device, "streaming", False)))


# ======================================================================
# Presets (council_core.camera_presets), kept in the app's project folder
# ======================================================================
def _project_dir() -> Path:
    """The running app's project folder: where camera_setup.json lives."""
    path = _LIVE.setup_path or _fallback_setup_path()
    return Path(path).parent


def _preset_store() -> Any:
    from council_core import camera_presets

    return camera_presets.PresetStore(
        camera_presets.presets_path(_project_dir()))


def _identity() -> Any:
    from council_core import camera_presets

    if _LIVE.info is None:
        raise RuntimeError("connect the camera first — presets are kept per "
                           "camera")
    return camera_presets.Identity.of(_LIVE.info)


def list_presets() -> Dict[str, Any]:
    """This camera's presets, for a list: `presets` is the names (what a
    listbox shows and hands back), `rows` one descriptive line each,
    `details` everything (settings, area in sensor pixels, dates, whether
    it was saved on another unit of the same model). A damaged presets file
    is said in the summary and left untouched.

    Keys: presets, rows, details, problems, file, summary
    """
    from council_core import camera_presets

    if _LIVE.info is None:
        return {"presets": [], "rows": [], "details": [], "problems": [],
                "file": "", "summary": "Connect a camera to see its presets."}
    store = _preset_store()
    camera = _identity()
    try:
        listed = store.presets(camera)
    except camera_presets.PresetFileError as exc:
        then = ("this app will not save presets over it — use the newer "
                "app, or move the file away" if exc.newer else
                "saving a preset moves it aside and starts a new one")
        return {"presets": [], "rows": [], "details": [], "problems": [],
                "file": str(store.path),
                "summary": (f"Presets: {exc}. It is left exactly as it is; "
                            f"{then}.")}
    borrowed = sum(1 for p in listed if not p.own)
    summary = (f"{len(listed)} preset{'s' if len(listed) != 1 else ''} for "
               f"{camera.label}")
    if borrowed:
        summary += f" ({borrowed} saved on another {camera.model})"
    if store.problems:
        summary += f"; {len(store.problems)} unreadable, skipped"
    return {"presets": [p.name for p in listed],
            "rows": [p.line() for p in listed],
            "details": [p.as_dict() for p in listed],
            "problems": list(store.problems), "file": str(store.path),
            "summary": summary + "."}


def save_preset(name: Any, include_roi: Any = True,
                note: Any = "") -> Dict[str, Any]:
    """Save the camera as it is now — every setting worth saving and, with
    `include_roi`, its area in sensor pixels — as preset `name` of this
    camera, in this project. A preset of the same name is replaced.

    Keys: name, presets, rows, summary
    """
    from council_core import camera_presets

    device = _require_device()
    _refuse_while_busy("save a preset")
    camera = _identity()
    with_area = _truthy(include_roi)
    store = _preset_store()
    host = _plugin_host()
    plugin_notes: List[str] = []
    try:
        settings, roi = camera_presets.capture(device, with_area)
        settings = _as_before_arming(settings)
        in_use = settings
        if host is not None:
            # A "Typhon (plugins)" project (plugin design 3.9): each
            # running plugin's own values as "<id>/<key>", and the keys of
            # a plugin not running kept from the preset this replaces.
            settings, plugin_notes = _plugin_preset(host, store, camera,
                                                    _picked(name), settings)
            in_use = host.split_preset(settings).camera
        preset, replaced, moved = store.save(
            camera, _picked(name), settings, roi, note=str(note or ""),
            repair=True)
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    # Saved FROM the camera as it is: the camera is that preset now — as
    # far as the camera's own keys go (a plugin's are not the camera's).
    _preset_now_in_use(preset.name, in_use, roi)
    said = (f"{'Replaced' if replaced else 'Saved'} preset {preset.name!r}: "
            f"{len(settings)} settings")
    said += (f" and the camera's area {_area_text(roi)}." if roi is not None
             else ", area left as it is when applied.")
    unread = _unreadable_triggers(device)
    if unread:
        # A preset keeps every trigger — unless the selector cannot move:
        # then it held the selected one only, and said nothing.
        said += (f" The other triggers ({', '.join(unread)}) were NOT "
                 f"saved: the camera does not let its trigger selector move "
                 + ("while it streams — stop the live view and save again "
                    "to keep them." if getattr(device, "streaming", False)
                    else "now."))
    if moved is not None and store.repaired == "entry":
        said += (f" This camera's presets in the file were damaged: the "
                 f"file as it was is kept as {moved.name}; the other "
                 f"cameras' presets are untouched.")
    elif moved is not None:
        said += (f" The presets file was damaged: it was kept as "
                 f"{moved.name} and a new one started.")
    if plugin_notes:
        said += " " + " ".join(plugin_notes)
    return _presets_changed(preset.name, said)


def _plugin_preset(host: Any, store: Any, camera: Any, name: str,
                   settings: Dict[str, Any]) -> tuple:
    """The preset a "Typhon (plugins)" project saves as `name` (the plugin
    host's preset_settings): (settings, words to say). The preset it
    replaces, if any, is read first: the keys of a plugin not running are
    kept from it exactly as they were."""
    from council_core import camera_presets

    try:
        old = dict(store.get(camera, name).settings)
    except camera_presets.PresetError:
        old = {}
    return host.preset_settings(_RIG.active.name, settings, old)


def _as_before_arming(settings: Dict[str, Any]) -> Dict[str, Any]:
    """A preset saved DURING an exact run keeps the triggers as the user
    had them — not the one Typhon armed for the run, which Stop puts back.
    Saved as the camera had them, a Continuous run started from that preset
    later was refused: FrameStart On from Software."""
    from council_core import camera_settings

    armed = _LIVE.armed
    if not isinstance(armed, dict):
        return settings
    out = dict(settings)
    before = dict(armed.get("triggers") or {})
    if before:
        selected = str(armed.get("selector") or "")
        out = {k: v for k, v in out.items()
               if not camera_settings.split_trigger_key(k)}
        if selected and "TriggerSelector" in settings:
            out["TriggerSelector"] = selected
        for key, value in before.items():
            base, entry = camera_settings.split_trigger_key(key)
            if entry == selected:
                if base in settings:
                    out[base] = value          # the selected one's rows
            else:
                out[key] = value
    for key, value in dict(armed.get("plain") or {}).items():
        if key in out and value is not None:
            out[key] = value                   # one trigger, no selector
    return out


def _unreadable_triggers(device: Any) -> List[str]:
    """The triggers a preset saved now could not hold (the provider's
    unreadable_triggers); [] when the camera cannot say."""
    try:
        return [str(entry) for entry in
                device.settings_provider().unreadable_triggers()]
    except Exception:                                     # noqa: BLE001
        return []


def _presets_changed(name: str, said: str) -> Dict[str, Any]:
    """The list after a save, rename or delete — returned, and told to every
    on_camera_change listener ({"what": "presets"}), so the main window's
    picker and an open settings window list the same presets whichever of
    them made the change.

    Keys: name, presets, rows, summary
    """
    listed = list_presets()
    out = {"name": name, "presets": listed["presets"],
           "rows": listed["rows"], "summary": said}
    _announce(dict(out, what="presets"))
    return out


def apply_preset(name: Any) -> Dict[str, Any]:
    """Put the camera back as preset `name` has it: its settings in a safe
    order, then its area, through the camera's own ROI. Accepts a listbox
    selection. Refused while capturing; a change the stream is in the way of
    stops and restarts the live view (on a worker — see _Job).

    Keys: applied, area, crop, ok, summary, pending, restarted
    """
    from council_core import camera_presets

    _require_device()
    chosen = _picked(name)
    if not chosen:
        raise RuntimeError("choose a preset in the list first")
    _refuse_while_capturing("applying a preset")
    _refuse_while_busy("apply a preset")
    try:
        preset = _preset_store().get(_identity(), chosen)
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    values = _with_capture_defaults(preset.settings)
    host = _plugin_host()
    split = None
    if host is not None:
        # A "Typhon (plugins)" project (plugin design 3.9): the camera is
        # given its own keys; a running plugin its own, once the set is
        # applied; a plugin's that is not running are kept, and said.
        split = host.split_preset(values, given=preset.settings)
        values = split.camera
    return _apply_set(values, preset.roi,
                      f"Applying preset {preset.name!r}", "preset",
                      preset.name, plugins=split)


def _with_capture_defaults(settings: Dict[str, Any]) -> Dict[str, Any]:
    """A preset saved before the capture set-up existed holds none of it:
    it was a camera that saved every frame at full size, and is applied as
    one (Continuous, Downsample Off) — not as whatever the set-up is now."""
    from council_core import triggered

    out = dict(settings or {})
    device = _LIVE.device
    if getattr(device, "capture", None) is not None and not any(
            triggered.is_capture_key(k) for k in out):
        out[triggered.MODE_KEY] = triggered.MODE_CONTINUOUS
        out[triggered.DOWNSAMPLE_KEY] = "Off"
    return out


def pick_preset(name: Any) -> Dict[str, Any]:
    """The main window's preset picker: apply the preset picked — or, for a
    name typed that is not a preset yet, say how to save one under it.

    Script-linkable, for an EDITABLE combobox whose list attach() keeps
    filled with this camera's presets: picking from the list applies, and
    typing a new name then pressing "Save preset" saves. Return in the box
    fires the same link as a pick, so a name that is not a preset is a hint
    here, not an error dialog for typing. Everything apply_preset refuses
    (no camera, capturing, a change still running) is still refused.

    Keys: applied, area, crop, ok, summary, pending, restarted
    """
    from council_core import camera_presets

    device = _require_device()
    chosen = _picked(name)
    hint = {"applied": {}, "area": _area_text(device.roi()),
            "crop": _current_crop(), "ok": False, "pending": False,
            "restarted": [],
            "what": "hint", "name": chosen}
    if not chosen:
        return dict(hint, summary="Pick a preset in the list, or type a name "
                                  "and press Save preset.")
    try:
        names = [p.name.casefold()
                 for p in _preset_store().presets(_identity())]
    except camera_presets.PresetError as exc:
        raise RuntimeError(f"presets: {exc}") from exc
    if chosen.casefold() not in names:
        return dict(hint, summary=f"No preset called {chosen!r} yet — press "
                                  f"Save preset to save the camera as it is "
                                  f"now (its settings and its area) under "
                                  f"that name.")
    return apply_preset(chosen)


def delete_preset(name: Any) -> Dict[str, Any]:
    """Delete one of this camera's presets. Accepts a listbox selection.

    Keys: presets, rows, summary
    """
    from council_core import camera_presets

    chosen = _picked(name)
    if not chosen:
        raise RuntimeError("choose a preset in the list first")
    try:
        gone = _preset_store().delete(_identity(), chosen)
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    held = _LIVE.preset_in_use
    if held and str(held.get("name", "")).casefold() == gone.name.casefold():
        # A run must never name a preset that is in no camera_presets.json —
        # nor, later, one a new save under that name made of other settings.
        _LIVE.preset_in_use = None
    return _presets_changed("", f"Deleted preset {gone.name!r}.")


def rename_preset(old: Any, new: Any) -> Dict[str, Any]:
    """Rename one of this camera's presets. `old` accepts a listbox
    selection.

    Keys: name, presets, rows, summary
    """
    from council_core import camera_presets

    chosen = _picked(old)
    if not chosen:
        raise RuntimeError("choose a preset in the list first")
    try:
        renamed = _preset_store().rename(_identity(), chosen, _picked(new))
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    held = _LIVE.preset_in_use
    if held and str(held.get("name", "")).casefold() == chosen.casefold():
        held["name"] = renamed.name         # the run record says it as it is
    return _presets_changed(renamed.name,
                            f"Renamed {chosen!r} to {renamed.name!r}.")


def export_preset(name: Any, folder: Any) -> Dict[str, Any]:
    """Write one of this camera's presets to a file of its own in `folder`
    — "<name>.camera-preset.json" — to take to another project or PC and
    Import there. Never over another file (camera_presets.export_preset).
    Accepts a listbox selection.

    Keys: path, summary
    """
    from council_core import camera_presets

    chosen = _picked(name)
    if not chosen:
        raise RuntimeError("choose a preset to export first")
    try:
        preset = _preset_store().get(_identity(), chosen)
        owner = preset.owner or _identity()
        path = camera_presets.export_preset(preset, owner, folder)
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    return {"path": str(path),
            "summary": f"Exported preset {preset.name!r} to {path} — Import "
                       f"it in another project or on another PC."}


def import_preset(path: Any, name: Any = "") -> Dict[str, Any]:
    """Add the preset in an exported file to this camera's presets, in this
    project — under its own name, or `name`. NEVER REPLACES one already
    here: a name in use gets " (2)", and the answer says so. Refused when
    the file is not an exported preset, was saved on the other kind of
    camera, or by a newer version of the app. It is not applied: pick it
    to apply it (refused while capturing, like any preset).

    Keys: name, presets, rows, summary
    """
    from council_core import camera_presets

    _require_device()
    camera = _identity()
    store = _preset_store()
    try:
        done = camera_presets.import_preset(store, camera, _picked(path),
                                            _picked(name), repair=True)
    except camera_presets.PresetError as exc:
        raise RuntimeError(str(exc)) from exc
    preset = done.preset
    said = f"Imported preset {preset.name!r}"
    if done.renamed:
        said += (f" (the file calls it {done.asked!r}; that name is taken "
                 f"here, and an import never replaces a preset)")
    said += f": {len(preset.settings)} settings"
    said += (f" and the area {', '.join(str(v) for v in preset.roi.as_tuple())}"
             if preset.roi is not None else ", area left as it is")
    source = done.source
    if source.model_key != camera.model_key:
        missing = _settings_missing(preset.settings)
        said += f"; saved on {source.label}"
        if missing:
            said += (f" — {len(missing)} of its settings are not on this "
                     f"camera and will be reported, not applied "
                     f"({', '.join(missing[:4])}"
                     f"{', …' if len(missing) > 4 else ''})")
    said += ". Pick it to apply it."
    if done.moved is not None:
        said += (f" The presets file was damaged: it was kept as "
                 f"{done.moved.name}.")
    return _presets_changed(preset.name, said)


def _settings_missing(values: Dict[str, Any]) -> List[str]:
    """The keys of `values` this camera does not describe."""
    try:
        have = {s.key for s in _require_device().settings()}
    except Exception:                                     # noqa: BLE001
        return []
    return [k for k in values if k not in have]


def _truthy(value: Any) -> bool:
    """A checkbox port's value, or text from a box."""
    if isinstance(value, bool):
        return value
    return str(value if value is not None else "").strip().lower() not in (
        "", "0", "false", "no", "off")


# ======================================================================
# Exposure and gain
# ======================================================================
#: THE BOXES BESIDE START WAIT FOR A CHANGE ON THE WORKER — QUEUED, NOT
#: REFUSED. A change that needs the stream stopped (an area, a pixel format,
#: a preset) runs on a worker (_Job), which owns the camera until it has
#: stopped the stream, written and started it again. A box beside Start
#: wrote the camera straight from the UI thread meanwhile — two threads in
#: one SDK handle, mid-restart. Refusing would be noise: these boxes move in
#: arrow-click steps, and an error dialog per click for the ~0.15-1 s of a
#: restart says nothing the user can act on (the reason apply_frame_rate
#: already treats "no camera yet" softly), and a spin box cannot retry what
#: was refused, so the value would simply be lost. So the latest value of
#: each box is kept, said ("waits for ..."), and written on the UI thread
#: the moment the change is done (_write_queued, from _finish_job).
QUEUED_BOXES = ("exposure", "gain", "frame_rate")


def _queue_behind_job(box: str, value: Any) -> str:
    """Keep `value` for `box` when a camera change is on the worker; the
    line to say for it, or "" when nothing is running (write it now)."""
    job = _LIVE.job
    if job is None:
        return ""
    _LIVE.queued[box] = value
    doing = job.label[:1].lower() + job.label[1:]
    return f"is set once the camera has finished {doing}"


def _box_written(box: str, out: Dict[str, Any]) -> Dict[str, Any]:
    """`out`, once every settings view has been told a box beside Start
    wrote the camera ({"what": "box", "box": ...}).

    THE BOXES AND THE TABS SHOW ONE CAMERA. The FPS box sets an event
    camera's picture window and a Basler's frame-rate limit; Start writes the
    exposure and gain boxes. The same settings are rows in the tabs and the
    pop-outs (Display's "Picture window", Exposure's "Frame rate"), which
    showed the value from before the box until something else made them
    read the camera again. Told, each view reads its settings once, a
    moment later (its refresh timer), however many arrow clicks came."""
    _announce(dict(out, what="box", box=box, keys=list(START_BOXES[box])))
    return out


def _write_queued() -> str:
    """Write what the boxes beside Start asked for while a change was on
    the worker, in a fixed order, latest value of each; what came of it, as
    one line. Called on the UI thread once the worker is done.

    WRITTEN LAST, SO THE LATEST WORD. A box that waited for a preset is
    written after it, over what the preset set — so it is stamped as changed
    now (_box_changed), after the preset's own stamp. Stamped when it was
    typed, Start found the preset newer and said it "kept the camera's own"
    value: the box's, which the preset no longer had. (apply_frame_rate
    stamps the FPS box itself.)"""
    queued, _LIVE.queued = _LIVE.queued, {}
    if _LIVE.device is None or not queued:
        return ""
    said = []
    for box in QUEUED_BOXES:
        if box not in queued:
            continue
        write = {"exposure": set_exposure, "gain": set_gain,
                 "frame_rate": apply_frame_rate}[box]
        try:
            said.append(write(queued[box])["summary"])
        except Exception as exc:                          # noqa: BLE001
            said.append(f"{box.replace('_', ' ')}: {_said(exc)}")
            continue
        _box_changed(box)
    return " ".join(said)


def set_exposure(value: Any) -> Dict[str, Any]:
    """Exposure in MICROSECONDS, which is what the camera's node map takes.
    Waits for a change on the worker (QUEUED_BOXES)."""
    device = _require_device()
    micros = _number(value, "exposure")
    waits = _queue_behind_job("exposure", micros)
    if waits:
        return {"exposure": f"{micros:.0f}",
                "summary": f"Exposure {micros:.0f} µs {waits}."}
    got = device.set_exposure_us(micros)
    return _box_written("exposure", {"exposure": f"{got:.0f}",
                                     "summary": f"Exposure {got:.0f} µs."})


def set_gain(value: Any) -> Dict[str, Any]:
    """Waits for a change on the worker (QUEUED_BOXES)."""
    device = _require_device()
    gain = _number(value, "gain")
    waits = _queue_behind_job("gain", gain)
    if waits:
        return {"gain": f"{gain:.2f}", "summary": f"Gain {gain:.2f} {waits}."}
    got = device.set_gain(gain)
    return _box_written("gain", {"gain": f"{got:.2f}",
                                 "summary": f"Gain {got:.2f}."})


def set_frame_rate(value: Any) -> Dict[str, Any]:
    """Pictures a second. 0 is the camera's default.

    A frame camera is capped at this rate — the way to capture at a rate the
    disk can keep up with. An event camera has no frames: this sets how long
    each picture collects events (50 fps = 20 ms), and its .raw still has
    every event. Waits for a change on the worker (QUEUED_BOXES).
    """
    device = _require_device()
    fps = _number(value, "frame rate")
    waits = _queue_behind_job("frame_rate", fps)
    if waits:
        return {"frame_rate": f"{fps:.1f}",
                "summary": f"Frame rate {_fps_text(fps)} {waits}."}
    try:
        got = float(device.set_frame_rate(fps))
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"frame rate: {exc}") from exc
    said = f"{got:.1f} fps" if got else "the camera's own rate"
    if _can("events") and got:
        said += f" ({1000.0 / got:.1f} ms windows)"
    return _box_written("frame_rate", {"frame_rate": f"{got:.1f}",
                                       "summary": f"Frame rate: {said}."})


#: How long the live status line says what the FPS box just set. Long enough
#: for the measured rate beside it (a sliding window, capture.RATE_WINDOW) to
#: have caught up, so the user sees the new number arrive.
RATE_NOTE_SECONDS = 4.0

#: A camera rate this far from what was asked for is said to differ — the
#: camera's limit at this exposure and area, not float noise.
RATE_TOLERANCE = 0.02


def apply_frame_rate(frame_rate: Any = 0) -> Dict[str, Any]:
    """The FPS box: frames per second, applied to the camera NOW.

    Script-linkable, and meant for the FPS spin box itself, so a change takes
    effect as it is made — while capturing too — rather than only at the next
    Start. Start still passes the same box, so a rate set before any camera
    is connected is not lost.

    0 is the camera's own rate: free-running for a frame camera, 20 ms
    windows for an EVK4.

    NOT CONNECTED IS NOT AN ERROR HERE. The box can be changed at any time,
    and an error dialog for every arrow click before Connect would be noise:
    it says the rate will apply at Start instead. Everything else the camera
    refuses (no frame-rate control at all) is raised, as set_frame_rate does.

    WHERE THE ANSWER SHOWS. The summary goes to the status line, which the
    live view rewrites thirty times a second while the camera streams; so
    the live line itself carries the change for RATE_NOTE_SECONDS, beside the
    measured rate, and the two never fight over the line. Idle, the summary
    simply stays.

    MEASURED, not assumed, through this function mid-capture: on the pylon
    emulator AcquisitionFrameRate stays writable while grabbing
    (TLParamsLocked = 1), each write took under 0.4 ms, and the delivered
    rate went 9.9 -> 25.0 -> 10.0 -> 62.5 fps (0 = free-running) with every
    frame saved; the simulated camera did the same, 10.0 -> 25.0 -> 10.0 ->
    30.0.
    """
    fps = _number(frame_rate if str(frame_rate or "").strip() else 0,
                  "frame rate")
    if fps < 0:
        raise RuntimeError(f"frame rate must be 0 or more, not {fps:g}")
    # The box was just changed: at Start it is the latest word on the rate,
    # newer than a preset applied before it (_box_is_newer).
    _box_changed("frame_rate")
    wanted = _fps_text(fps)
    device = _LIVE.device
    if device is None:
        return {"frame_rate": f"{fps:.1f}",
                "summary": f"FPS {wanted} — no camera connected yet; it is "
                           f"applied when you press Start capture."}
    waits = _queue_behind_job("frame_rate", fps)
    if waits:
        # Said in the live line too, which the status line's own message
        # would not survive (see WHERE THE ANSWER SHOWS).
        _LIVE.rate_note = f"{wanted} next"
        _LIVE.rate_note_until = time.monotonic() + RATE_NOTE_SECONDS
        return {"frame_rate": f"{fps:.1f}",
                "summary": f"FPS {wanted} {waits}."}
    try:
        got = float(device.set_frame_rate(fps))
    except Exception as exc:                              # noqa: BLE001
        raise RuntimeError(f"frame rate: {exc}") from exc

    event = _can("events")
    if fps <= 0:
        # No number: a camera whose cap was just lifted may still report the
        # old setpoint as its rate (the emulator does), and "own rate (25)"
        # would be read as a cap that is still there.
        said = "0 (the camera's own rate)"
        note = "camera's own rate"
    else:
        said = f"{got:.1f}" if got else wanted
        note = f"set to {said}"
        if event and got:
            said += f" ({1000.0 / got:.1f} ms windows)"
        elif got and abs(got - fps) > RATE_TOLERANCE * fps:
            said = (f"{wanted} asked — the camera says it will run at "
                    f"{got:.1f} fps (its limit at this exposure and area)")

    session = _LIVE.session
    live = session is not None and session.running and (
        _LIVE.capturing or _LIVE.previewing)
    _LIVE.rate_note = note
    _LIVE.rate_note_until = time.monotonic() + RATE_NOTE_SECONDS
    if _LIVE.capturing:
        summary = f"FPS now {said}; the capture carries on at the new rate."
    elif live:
        summary = f"FPS now {said}."
    else:
        summary = f"FPS {said}, set on the camera."
    return _box_written("frame_rate", {"frame_rate": f"{got:.1f}",
                                       "summary": summary})


def _fps_text(fps: float) -> str:
    """25 -> "25", 12.5 -> "12.5": what the user typed, not "25.0"."""
    return f"{fps:g}"


def _rate_note() -> str:
    """" (set to 25.0)" for a few seconds after the FPS box changed, else ""."""
    if not _LIVE.rate_note or time.monotonic() >= _LIVE.rate_note_until:
        return ""
    return f" ({_LIVE.rate_note})"


# ======================================================================
# Pop out
# ======================================================================
def pop_out() -> Dict[str, Any]:
    """Copy the picture on screen into a window of its own. Script-linkable.

    The window can go full screen (F11) on any monitor while the app carries
    on; each press opens another with its own copy. Its toggle shows either
    one saved picture with a slider of its own, or a camera live (Andy,
    7 December 2026): several pop-outs, one per camera, are each camera
    larger than a Multicam tile. It opens live when the main view was live.
    """
    canvas = _LIVE.canvas
    if canvas is None:
        raise RuntimeError("this app has no picture to pop out")
    from council_qt.widgets import pop_out as popping

    reviewer = _LIVE.reviewer
    title = reviewer.describe_shown() if reviewer is not None else "Camera"
    camera = _RIG.active.name if _LIVE.device is not None else ""
    live = bool(camera) and _main_view_live(reviewer)
    shown = ""
    if reviewer is not None and not live:
        held = getattr(reviewer, "_shown", None)
        if held and held[0] == "png":
            shown = str(held[2])
    window = popping.pop_out(canvas, title, source=_PopSource(),
                             camera=camera,
                             mode="live" if live else "picture",
                             shown_path=shown)
    if window is None:
        said = "Nothing to pop out yet — the picture is empty."
    else:
        _LIVE.popouts = [w for w in _LIVE.popouts if _alive(w)] + [window]
        title = window.windowTitle()
        said = f"Popped out: {title}"
    view = said
    if reviewer is not None:
        view = reviewer._note_for(said[:60])
    return {"summary": said, "view": view}


def _main_view_live(reviewer: Any) -> bool:
    """The main view is drawing the active camera live (not a saved frame,
    not the raw view)."""
    session = _LIVE.session
    if session is None or not session.running:
        return False
    if reviewer is None:
        return True
    return bool(getattr(reviewer, "live", False)) and \
        getattr(reviewer, "mode", "") != "raw"


class _PopSource:
    """What a pop-out window may show (council_qt.widgets.pop_out): the
    connected cameras, each one's saved pictures, and whether it streams."""

    def cameras(self) -> List[str]:
        return [slot.name for slot in _RIG.connected()]

    def can_live(self, name: str) -> bool:
        try:
            slot = _RIG.slot(str(name))
        except Exception:                                 # noqa: BLE001
            return False
        return slot.device is not None

    def files(self, name: str) -> List[str]:
        """The camera shown: the main slider's pictures. Another camera:
        its folder of the latest run of several cameras, if it was in it."""
        reviewer = _LIVE.reviewer
        if name == _RIG.active.name or not name:
            return list(getattr(reviewer, "files", []) or [])
        rr = _LIVE.rig_run
        folder = (rr or {}).get("folders", {}).get(name)
        if not folder:
            return []
        from council_qt.widgets.capture_review import list_images
        return list_images(str(folder))


def _live_popouts() -> List[Any]:
    """The pop-outs still open, the closed ones forgotten."""
    alive = [w for w in _LIVE.popouts if _alive(w)]
    if len(alive) != len(_LIVE.popouts):
        _LIVE.popouts = alive
    return alive


def _popout_wants_live(name: str) -> bool:
    for window in _live_popouts():
        wants = getattr(window, "wants_live", None)
        if callable(wants) and wants() == name:
            return True
    return False


def _feed_popouts(others: List[tuple], shown: Any = None) -> None:
    """Each live pop-out gets its camera's newest frame of this tick:
    `shown` for the active camera, the others' from _tend_others."""
    windows = _live_popouts()
    if not windows:
        return
    frames = {slot.name: frame for slot, frame in others}
    frames[_RIG.active.name] = shown
    for window in windows:
        wants = getattr(window, "wants_live", None)
        name = wants() if callable(wants) else ""
        frame = frames.get(name) if name else None
        if frame is None:
            continue
        try:
            window.show_live(frame.image, getattr(frame, "meta", None))
        except RuntimeError:                              # closed meanwhile
            continue


def _alive(window: Any) -> bool:
    try:
        return bool(window.isVisible())
    except RuntimeError:                                  # already deleted
        return False


def _number(value: Any, what: str) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        raise RuntimeError(f"{what} must be a number, not {value!r}") from None


# ======================================================================
# Small helpers
# ======================================================================
def _require_device() -> Any:
    device = _LIVE.device
    if device is None:
        raise RuntimeError("connect a camera first")
    return device


def _require_session() -> Any:
    session = _LIVE.session
    if session is None:
        raise RuntimeError("connect a camera first")
    return session


def _can(capability: str) -> bool:
    """Whether the active camera can do `capability` ("events", "frames",
    "restartable", ...; council_core.camera_capabilities) — the question
    asked where this module once asked "is it an event camera?" (plugin
    design 2.4 item 4). Its camera slot answers: what the camera's plugin
    confirmed when it opened it, else what the camera says of itself."""
    return capability in _RIG.active.capabilities


def _plugin_trigger_sources() -> Optional[List[str]]:
    """The trigger-source plugins' sources of a "Typhon (plugins)" project
    (its host's trigger_sources) — or None for today's Typhon, whose
    capture rows stay as they were (council_core.triggered.plugin_sources)."""
    host = _plugin_host()
    return list(host.trigger_sources()) if host is not None else None


def _offer_plugin_sources() -> None:
    from council_core import triggered as _tg
    _tg.plugin_sources = _plugin_trigger_sources


_offer_plugin_sources()
