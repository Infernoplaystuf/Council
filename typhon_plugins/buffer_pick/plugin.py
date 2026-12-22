"""
typhon.buffer_pick — Buffer and pick (Andy, 30 November 2026): while a
triggered run records, the last frames of each camera are kept in memory;
when a message comes in on a serial port, the frames from before and after
it are saved, with a max frame and a sum frame of them if ticked.

OPTIONAL
Built in, off in a new project (council_core/plugin_host.OPTIONAL_BUILTINS):
tick "Buffer and pick (serial)" in Plugins… and its button opens its
window.

HOW IT SEES EVERY FRAME, AS A PLUGIN
Typhon asks a triggered run's record gate about every frame the camera
sends. Triggering (typhon.trigger) lets another built-in plugin wrap that
gate (typhon_plugins/trigger/gate_wraps.py): this plugin's BufferGate
(core.py) keeps each frame for a while, then lets the books answer as
before — so the run's own saving, counts and triggers CSV are unchanged.
Hence a run that uses it is a TRIGGERED run: "Triggered: snapshot" from
Software is the usual choice (nothing else is saved unless Capture now is
pressed); Start says so when the capture is Continuous.

THE SERIAL SIDE IS THE USER'S
Which device sends what differs between machines, so the window has the
port, an editable baud rate box (the usual rates, or any number typed),
data bits, parity, stop bits and what ends a message; which messages pick
(any, or ones containing some text); and "Listen to the port" to see what
the device really sends before a run. The port is opened at Start and
closed at the end of the run. "(simulated)" is a pretend device that
sends a message every few seconds.

START TO STOP (Andy, 15 December 2026)
"What a pick is" can instead be "Everything from a start to a stop": a
window opens on a start and closes on a stop, and every frame in between
is saved (with, if set, some frames from before the start and after the
stop), plus a max and a sum of them all. The start and stop are either
two serial messages (start text, stop text) or one of a camera's input
lines going on and then off (watched through the camera's hardware_trigger
facet, as Triggering's "Find my trigger line" does; no Typhon core
change). A window's frames go to disk as they come (core.WindowJob), so
it may be as long as the disk allows; it is saved in
<run>_picked/window_0001/.

PULSE CODES ON ONE WIRE (Andy, 21 December 2026)
"Pulse codes from a line (capture / start / end)": an RTC (laser scanner)
card sends its layer signals into one camera input line, and how long
each pulse is says what it means: "capture now" (a pick of the frames at
the pulse, saved as capture_NNNN), "start acquisition" (a window opens)
and "end acquisition" (it closes). The lengths and tolerances are the
user's. Typhon reads the line's level about every millisecond (LinePoller;
a line with no level to read, a CoaXPress grabber's trigger, falls back to
the camera's edge watch), times each pulse, and acts when it ends — from
the time it STARTED: every frame waits in the buffer for the longest
code's length (core.BufferGate.lag) before picks and windows see it, so
the pulse's own length adds no delay to what is saved. "Learn" times the
pulses the card sends and fills the lengths in. Every pulse is a row of
<run>_picked/pulses.csv.

WHAT A PICK SAVES (core.save_pick)
<camera folder>/<run>_picked/pick_0001/: the frames (as captured), max.png
(each pixel's brightest value), sum.tif (each pixel's values added: 32-bit
whole numbers, so nothing overflows) and sum_preview.png (the sum stretched
to 16 bits to look at), and a row of <run>_picked/picks.csv. Frames not
picked are let go. Saving is on a thread of its own: the camera never
waits for it.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import (Any, Callable, Deque, Dict, List, Mapping, Optional,
                    Sequence)

import typhon_plugin_api as api
from typhon_plugin_api import builtin

from . import core
from ..trigger import gate_wraps

PLUGIN_ID = "typhon.buffer_pick"
#: Lines of the message log the window shows.
LOG_LINES = 300
#: How long "Listen to the port" listens at most, in seconds.
LISTEN_S = 120.0
#: The listener's read: at most this many bytes, waiting at most this long.
READ_BYTES = 4096
READ_TIMEOUT_S = 0.1
#: The capability whose facet watches a camera's input lines.
HARDWARE_TRIGGER = "hardware_trigger"
#: A watched line whose level disagrees with the window this many checks
#: (0.1 s apart) in a row puts the window right (an edge the camera's
#: counter could not tell apart, or one missed).
RESYNC_CHECKS = 3
#: Pulse mode: how often the line's level is read (time.sleep, which is
#: high resolution on Windows from Python 3.11).
PULSE_POLL_S = 0.001
#: "Learn": how long the line is timed.
LEARN_S = 20.0
#: Pulses the window shows.
PULSE_LINES = 20


class LinePoller:
    """Reads one input line's level about every `poll_s` on a thread of its
    own and calls `on_level(t, on)` at each change (`t`: the middle of the
    last read that saw the old level and the first that saw the new one,
    on perf_counter; `on`: the line at its active level). For a pulse
    code's length, the level is read rather than an edge counted, so a
    rising edge is never mistaken for a falling one."""

    def __init__(self, hardware: Any, line: str, active_high: bool,
                 on_level: Callable[[float, bool], Any],
                 poll_s: float = PULSE_POLL_S,
                 clock: Callable[[], float] = time.perf_counter) -> None:
        self.hardware = hardware
        self.line = str(line)
        self.active_high = bool(active_high)
        self.on_level = on_level
        self.poll_s = max(0.0, float(poll_s))
        self._clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.on: Optional[bool] = None
        self.reads = 0
        self.failed_reads = 0
        self.error = ""
        self.started = 0.0
        self.last_read_s = 0.0

    def read(self) -> Optional[bool]:
        """The line now, at its active level or not; None: cannot say."""
        level = dict(self.hardware.states([self.line])).get(self.line)
        if level is None:
            return None
        return bool(level) == self.active_high

    def start(self) -> bool:
        """False when the line has no level to read (nothing started)."""
        try:
            first = self.read()
        except Exception as exc:                          # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            return False
        if first is None:
            return False
        self.on = first
        self.started = self._clock()
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="buffer-pick-pulses")
        self._thread.start()
        return True

    def _run(self) -> None:
        before = self._clock()
        while not self._stop.is_set():
            try:
                now_on = self.read()
            except Exception as exc:                      # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"
                self.failed_reads += 1
                time.sleep(0.05)
                before = self._clock()
                continue
            after = self._clock()
            self.reads += 1
            self.last_read_s = after - before
            if now_on is None:
                self.failed_reads += 1
            elif now_on != self.on:
                self.on = now_on
                try:
                    self.on_level((before + after) / 2.0, now_on)
                except Exception as exc:                  # noqa: BLE001
                    self.error = f"{type(exc).__name__}: {exc}"
            before = after
            if self.poll_s:
                time.sleep(self.poll_s)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() \
            and not self._stop.is_set()

    @property
    def note(self) -> str:
        if not self.reads:
            return ""
        return (f"{self.line} read {self.reads} times, last read took "
                f"{self.last_read_s * 1000:.1f} ms")

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)


class Listener:
    """A thread reading the port: each message logged, and handed to
    `on_message` (None: only logged), which answers what the message did
    ("pick 3", "window 2 started" ...; "" for nothing) for the log."""

    def __init__(self, port: Any, settings: core.PickSettings,
                 on_message: Optional[Callable[[str], str]],
                 log: Deque[str],
                 until: Optional[float] = None) -> None:
        self.port = port
        self.settings = settings
        self.on_message = on_message
        self.log = log
        self.until = until
        self.stop_event = threading.Event()
        self.messages = 0
        self.error = ""
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="buffer-pick-serial")

    def start(self) -> "Listener":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread is not threading.current_thread():
            self.thread.join(1.0)
        try:
            self.port.close()
        except Exception:                                 # noqa: BLE001
            pass

    @property
    def running(self) -> bool:
        return self.thread.is_alive()

    def _run(self) -> None:
        splitter = core.Splitter(self.settings.ending_bytes())
        try:
            while not self.stop_event.is_set():
                if self.until is not None and time.monotonic() > self.until:
                    self.log.append("(stopped listening)")
                    break
                data = self.port.read(READ_BYTES)
                if not data:
                    continue
                for message in splitter.feed(bytes(data)):
                    self.messages += 1
                    did = ""
                    if self.on_message is not None:
                        did = str(self.on_message(message) or "")
                    mark = f" -> {did}" if did else ""
                    self.log.append(f"{time.strftime('%H:%M:%S')}  "
                                    f"{message!r}{mark}")
        except Exception as exc:                          # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            self.log.append(f"(the port failed: {self.error})")
        finally:
            try:
                self.port.close()
            except Exception:                             # noqa: BLE001
                pass


class BufferPickPlugin:
    """Buffer and pick (feature plugin, rig scope, a window, run hooks)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.settings = core.PickSettings()
        self.saver = core.Saver()
        self.log: Deque[str] = deque(maxlen=LOG_LINES)
        self._lock = threading.Lock()
        #: this run's buffers, by camera
        self.gates: Dict[str, core.BufferGate] = {}
        self.run = ""
        self.listener: Optional[Listener] = None
        self.tester: Optional[Listener] = None
        self._opened: Any = None            # opened at check_start
        self.picks = 0
        self.last_said = ""
        self._ticker: Optional[threading.Thread] = None
        self._tick_stop = threading.Event()
        #: a run is buffering (set at its start, cleared at its end)
        self.active = False
        #: the open window's number (0: none open)
        self.window = 0
        self.windows = 0
        #: the line watched for a window (a LineWatcher), its camera and
        #: line, and the line's level as its edges say (True: high)
        self.watcher: Any = None
        self._hardware: Any = None
        self.line_camera = ""
        self._level: Optional[bool] = None
        self._disagree = 0
        self.edges = 0
        self._watched: Any = None
        #: pulse mode: the line's poller (or, for a line with no level, the
        #: camera's edge watch in self.watcher), the decoder, the pulses
        #: so far and the last few in words
        self.poller: Optional[LinePoller] = None
        self.decoder: Optional[core.PulseDecoder] = None
        self.pulses = 0
        self.pulse_log: Deque[str] = deque(maxlen=PULSE_LINES)
        #: "Learn": its poller, the lengths seen and what they made
        self.learner: Optional[LinePoller] = None
        self.learned: List[float] = []
        self._learn_rise: Optional[float] = None
        self._learn_until = 0.0
        self.learn_groups: List[Dict[str, float]] = []
        #: the clock frames and pulses are timed on (a test sets its own)
        self.clock: Callable[[], float] = time.perf_counter
        #: Its windows' panels, told of settings a set-up changed.
        self._panels: List[Any] = []

    # -- life ---------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            self.settings = core.PickSettings.from_values(ctx.settings())
        except Exception:                                 # noqa: BLE001
            self.settings = core.PickSettings()
        gate_wraps.register(PLUGIN_ID, self.wrap)

    def deactivate(self) -> None:
        gate_wraps.unregister(PLUGIN_ID)
        self.stop_listening()
        self.stop_learning()
        self._end_run("the plugin was switched off")
        self._close_opened()
        self.ctx = None

    # -- settings -----------------------------------------------------------
    def update_settings(self, values: Dict[str, Any]) -> str:
        """New settings from the window, kept in the project. What went
        wrong, or "". A run in progress keeps the ones it started with."""
        merged = self.settings.values()
        merged.update(values)
        if "baud" in values:
            try:
                merged["baud"] = core.parse_baud(values["baud"])
            except ValueError as exc:
                return str(exc)
        self.settings = core.PickSettings.from_values(merged)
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
        self.settings = core.PickSettings.from_values(dict(values))
        for panel in list(self._panels):
            try:
                panel.show_settings(self.settings)
            except RuntimeError:                  # its window was closed
                self._panels.remove(panel)

    def frame_cameras(self) -> List[str]:
        """The rig's frame camera slots now (cam1, cam2 ...): the ones the
        window offers to buffer. Event cameras (an EVK4) have no gate."""
        if self.ctx is None:
            return []
        try:
            handles = dict(self.ctx.cameras())
        except Exception:                                 # noqa: BLE001
            return []
        return [name for name, h in handles.items()
                if getattr(h, "kind", "frame") != "event"
                and getattr(h, "connected", True)]

    def serial_ports(self) -> List[str]:
        """This PC's serial ports now, then (simulated)."""
        try:
            ports = list(builtin.serial_ports())
        except Exception:                                 # noqa: BLE001
            ports = []
        return ports + [core.SIMULATED_PORT]

    def open_port(self, settings: Optional[core.PickSettings] = None) -> Any:
        """The port as the settings say (raises what stopped it)."""
        s = settings or self.settings
        if s.simulated:
            return core.SimulatedPort(s.simulated_every_s,
                                      list(s.simulated_texts()),
                                      s.ending_bytes())
        port = builtin.open_serial_port(s.port, s.baud, s.parity,
                                        s.stop_bits, READ_TIMEOUT_S)
        if int(s.data_bits) != 8:
            try:
                port.bytesize = int(s.data_bits)
            except Exception:
                port.close()
                raise
        return port

    # -- "Listen to the port" (no run) ----------------------------------------
    def listen(self) -> str:
        """Open the port and log what comes in, for LISTEN_S at most —
        nothing is picked. What happened, in words."""
        if self.listener is not None:
            return "a run is using the port: its messages are in the log"
        if not self.settings.uses_serial:
            return self._said("the window comes from a camera line: no "
                              "serial port is used")
        self.stop_listening()
        try:
            port = self.open_port()
        except Exception as exc:                          # noqa: BLE001
            name = self.settings.port or "the port"
            return self._said(f"could not open {name}: {exc}")
        self.log.append(f"(listening to {self.settings.port} at "
                        f"{self.settings.baud} baud)")
        self.tester = Listener(port, self.settings, None, self.log,
                               until=time.monotonic() + LISTEN_S).start()
        return self._said(f"listening to {self.settings.port}: messages "
                          f"appear below")

    def stop_listening(self) -> None:
        tester, self.tester = self.tester, None
        if tester is not None:
            tester.stop()

    @property
    def listening(self) -> bool:
        return self.tester is not None and self.tester.running

    def send_test(self, text: str = "") -> str:
        """(simulated) only: one message now, as if the device sent it
        (none given: the one it would send next — in a serial window, the
        start and the stop in turn)."""
        for who in (self.listener, self.tester):
            port = getattr(who, "port", None)
            if isinstance(port, core.SimulatedPort) and who.running:
                if text:
                    port.send(text)
                else:
                    port.send_next()
                return "sent"
        return "the simulated port is not open (Listen, or start a run)"

    # -- the gate (Triggering's gate_wraps) ------------------------------------
    def wrap(self, camera: str, books: Any, run: str, folder: Any,
             rate: float) -> Any:
        """This run's buffer on `camera`, around its books."""
        if not self.settings.enabled or not self.settings.buffers(camera):
            return books
        made = core.BufferGate(camera, books, run, folder,
                               core.PickSettings.from_values(
                                   self.settings.values()), self.saver,
                               clock=self.clock)
        with self._lock:
            if run != self.run:
                self.run = run
                self.picks = 0
                self.gates = {}
            self.gates[str(camera)] = made
        return made

    # -- picks ----------------------------------------------------------------
    def _gates(self, cameras: Sequence[str] = ()) -> List[core.BufferGate]:
        """This run's open buffers (under the lock): those of `cameras`,
        or every one for ()."""
        return [g for name, g in self.gates.items() if not g.closed
                and (not cameras or name in cameras)]

    def pick(self, message: str, t: Optional[float] = None,
             capture: bool = False, cameras: Sequence[str] = ()) -> int:
        """A pick on every camera of the run (or on `cameras`) at `t`
        (now). Its number (0: no run is buffering). `capture`: a capture
        pulse's (the capture before / after, saved as capture_NNNN)."""
        t = self.clock() if t is None else float(t)
        s = self.settings
        extra: Dict[str, Any] = {}
        if capture:
            extra = {"before": s.capture_before, "after": s.capture_after,
                     "kind": "capture"}
        with self._lock:
            gates = self._gates(cameras)
            if not gates:
                return 0
            self.picks += 1
            number = self.picks
        for gate in gates:
            gate.pick(number, message, t, **extra)
        return number

    def open_window(self, message: str, t: Optional[float] = None,
                    cameras: Sequence[str] = ()) -> int:
        """A window opened on every camera of the run (or on `cameras`) at
        `t` (now). Its number (0: no run is buffering, or one is open
        already)."""
        t = self.clock() if t is None else float(t)
        with self._lock:
            gates = self._gates(cameras)
            if not gates or self.window:
                return 0
            self.picks += 1
            self.windows += 1
            number = self.window = self.picks
        for gate in gates:
            gate.open_window(number, message, t)
        return number

    def close_window(self, message: str, t: Optional[float] = None) -> int:
        """The open window stopped at `t` (now). Its number (0: none was
        open)."""
        t = self.clock() if t is None else float(t)
        with self._lock:
            number, self.window = self.window, 0
            gates = [g for g in self.gates.values() if not g.closed]
        if not number:
            return 0
        for gate in gates:
            gate.close_window(message, t)
        return number

    def window_now(self, start: bool) -> str:
        """The window's Start now / Stop now buttons."""
        if not self.active:
            return self._said("no run is buffering: start a triggered run "
                              "with Buffer and pick on")
        word = "(Start now)" if start else "(Stop now)"
        s = self.settings
        number = (self.open_window(word, cameras=s.record_on() if s.arm
                                   else ()) if start
                  else self.close_window(word))
        if not number:
            return self._said("a window is open already" if start
                              else "no window is open")
        did = f"window {number} {'started' if start else 'stopped'}"
        self.log.append(f"{time.strftime('%H:%M:%S')}  {word} -> {did}")
        return self._said(did)

    def pick_now(self) -> str:
        """The window's Pick now: as if a message came (pulse mode: as if
        a capture pulse came)."""
        s = self.settings
        number = self.pick("(Pick now)", capture=s.timed,
                           cameras=s.capture_on() if s.arm else ())
        if not number:
            return self._said("no run is buffering: start a triggered run "
                              "with Buffer and pick on")
        self.log.append(f"{time.strftime('%H:%M:%S')}  (Pick now) -> pick "
                        f"{number}")
        return self._said(f"pick {number} taken")

    # -- run hooks --------------------------------------------------------------
    def check_start(self, plan: Any) -> str:
        """Refuse a Start the buffer cannot serve: settings incomplete, a
        camera not triggered, or the port will not open (it is opened here
        and kept for the run)."""
        if not self.settings.enabled:
            return ""
        cameras = dict(getattr(plan, "cameras", {}) or {})
        frame = {n: c for n, c in cameras.items()
                 if getattr(c, "kind", "frame") != "event"}
        chosen = self.settings.chosen()
        if chosen:
            # Only the ticked cameras are buffered; the others run as they
            # would without this plugin (an EVK4, a Basler on the PLC).
            frame = {n: c for n, c in frame.items() if n in chosen}
            if not frame:
                return ""       # none of the ticked cameras is in this run
        why = self.settings.problem()
        if why:
            return f"Buffer and pick: {why}"
        if self.settings.arm:
            for label, names in (("capture on", self.settings.capture_on()),
                                 ("record on", self.settings.record_on())):
                missing = [n for n in names if n not in frame]
                if missing:
                    return (f"Buffer and pick: {', '.join(missing)} is set "
                            f"to {label} but is not a buffered camera of "
                            f"this run (buffered: "
                            f"{', '.join(frame) or 'none'})")
        triggered = [n for n, c in frame.items()
                     if str(dict(getattr(c, "capture", {}) or {}).get(
                         "mode", api.MODE_CONTINUOUS))
                     != api.MODE_CONTINUOUS]
        if chosen and len(triggered) < len(frame):
            names = ", ".join(n for n in frame if n not in triggered)
            return (f"Buffer and pick: {names} is ticked to be buffered but "
                    f"its capture is Continuous. In Triggering set it to "
                    f"\"Triggered: snapshot\" from Software, or untick it "
                    f"under \"Buffer these cameras\"")
        if frame and not triggered:
            return ("Buffer and pick works in a triggered run: in "
                    "Triggering set Capture to \"Triggered: snapshot\" from "
                    "Software (nothing else is saved unless you press "
                    "Capture now), or untick \"Use in runs\" in Buffer and "
                    "pick")
        self._hardware = None
        if self.settings.from_line:
            why = self._check_line(frame, cameras)
            if why:
                return f"Buffer and pick: {why}"
            return ""
        self.stop_listening()
        self._close_opened()
        try:
            self._opened = self.open_port()
        except Exception as exc:                          # noqa: BLE001
            return (f"Buffer and pick: could not open "
                    f"{self.settings.port}: {exc}")
        return ""

    # -- a window from a camera's input line -------------------------------------
    def _facet(self, camera: str) -> Any:
        if self.ctx is None:
            return None
        try:
            handle = dict(self.ctx.cameras()).get(camera)
        except Exception:                                 # noqa: BLE001
            return None
        if handle is None:
            return None
        try:
            return handle.facet(HARDWARE_TRIGGER)
        except Exception:                                 # noqa: BLE001
            return None

    def camera_lines(self, camera: str = "") -> List[str]:
        """The input lines of `camera` (default: the line camera, else the
        first frame camera) that can be watched now; [] when it cannot say
        (no camera, or not a Basler)."""
        name = camera or self.settings.line_camera or next(
            iter(self.frame_cameras()), "")
        hardware = self._facet(name) if name else None
        lines = getattr(hardware, "lines", None)
        if not callable(lines):
            return []
        try:
            return [str(l) for l in lines()]
        except Exception:                                 # noqa: BLE001
            return []

    def _check_line(self, buffered: Dict[str, Any],
                    cameras: Dict[str, Any]) -> str:
        """Why the line cannot open and close windows this run, or "" (and
        the facet kept for on_run_started)."""
        s = self.settings
        name = s.line_camera or next(iter(buffered), "")
        if not name:
            return "no camera to watch the line of"
        hardware = self._facet(name)
        can_watch = getattr(hardware, "can_watch", None)
        if not callable(can_watch) or not can_watch():
            return (f"{name}'s input lines cannot be watched (a Basler's "
                    f"can): pick another camera, or start and stop by "
                    f"serial messages")
        try:
            lines = [str(l) for l in hardware.lines()]
        except Exception:                                 # noqa: BLE001
            lines = []
        if lines and s.line not in lines:
            return (f"{name} has no input line {s.line} to watch (it has "
                    f"{', '.join(lines)}); a line set to Output is not an "
                    f"input")
        self._hardware = hardware
        self.line_camera = name
        return ""

    def _start_line(self) -> str:
        """The line watched for the run (any edge: each one turns the
        window on or off). What the user should know, or ""."""
        hardware, self._hardware = self._hardware, None
        if hardware is None:
            return "the line could not be watched"
        s = self.settings
        try:
            level = dict(hardware.states([s.line])).get(s.line)
        except Exception:                                 # noqa: BLE001
            level = None
        on_level = s.line_active == core.LINE_HIGH
        # Unknown (a trigger with no level): taken as off.
        self._level = (bool(level) if level is not None else not on_level)
        self._disagree = 0
        self.edges = 0
        try:
            self.watcher = hardware.watch([s.line], self._edge, "AnyEdge")
        except Exception as exc:                          # noqa: BLE001
            return f"could not watch {self.line_camera} {s.line}: {exc}"
        note = str(getattr(self.watcher, "note", "") or "")
        if self._level == on_level:
            number = self.open_window(f"({s.line} on at Start)")
            self.log.append(f"{time.strftime('%H:%M:%S')}  {s.line} was "
                            f"already on at Start -> window {number} "
                            f"started")
        return note

    def _edge(self, line: str) -> None:
        """One edge of the watched line (the watcher's thread)."""
        on_level = self.settings.line_active == core.LINE_HIGH
        with self._lock:
            self._level = not self._level
            self.edges += 1
            self._disagree = 0
            on = self._level == on_level
        self._line_turned(on, f"{line} {'high' if self._level else 'low'}")

    def _line_turned(self, on: bool, words: str) -> None:
        if on:
            number = self.open_window(words)
            did = f"window {number} started" if number else ""
        else:
            number = self.close_window(words)
            did = f"window {number} stopped" if number else ""
        if did:
            self.log.append(f"{time.strftime('%H:%M:%S')}  {words} -> {did}")

    def _resync(self) -> None:
        """Where the line has a level to read: a window left open with the
        line off (or shut with it on) for RESYNC_CHECKS checks is put
        right. (Not for pulse codes: there the line is not the window.)"""
        watcher, hardware = self.watcher, self._watched
        if watcher is None or hardware is None or self.settings.timed:
            return
        line = self.settings.line
        try:
            level = dict(hardware.states([line])).get(line)
        except Exception:                                 # noqa: BLE001
            return
        if level is None:
            return
        on_level = self.settings.line_active == core.LINE_HIGH
        with self._lock:
            if bool(level) == bool(self._level):
                self._disagree = 0
                return
            self._disagree += 1
            if self._disagree < RESYNC_CHECKS:
                return
            self._disagree = 0
            self._level = bool(level)
            on = self._level == on_level
            open_now = bool(self.window)
        if on != open_now:
            self.log.append(f"{time.strftime('%H:%M:%S')}  ({line} read "
                            f"{'high' if level else 'low'}: window put "
                            f"right)")
            self._line_turned(on, f"{line} {'high' if level else 'low'} "
                              f"(read)")

    # -- pulse codes on a line (21 December 2026) ---------------------------------
    def _start_pulses(self) -> str:
        """The line timed for the run: read about every millisecond where
        it has a level, else through the camera's edge watch. What the
        user should know, or ""."""
        hardware, self._hardware = self._hardware, None
        if hardware is None:
            return "the line could not be watched"
        s = self.settings
        high = s.line_active == core.LINE_HIGH
        with self._lock:
            self.pulses = 0
        self.pulse_log.clear()
        poller = LinePoller(hardware, s.line, high, self._pulse_level,
                            clock=self.clock)
        kind = core.ArmDecoder if s.arm else core.PulseDecoder
        self.decoder = kind(s, False, self.clock())
        if poller.start():
            self.decoder = kind(s, bool(poller.on), poller.started)
            self.poller = poller
            return ""
        # No level to read (a grabber's trigger): count edges, and take
        # them as on, off, on ... from off.
        self._level = False
        self.edges = 0
        try:
            self.watcher = hardware.watch([s.line], self._pulse_edge,
                                          "AnyEdge")
        except Exception as exc:                          # noqa: BLE001
            return f"could not watch {self.line_camera} {s.line}: {exc}"
        note = str(getattr(self.watcher, "note", "") or "")
        return ("the line has no level to read, so its edges are counted "
                "and taken as on, off, on ... from off" +
                (f"; {note}" if note else ""))

    def _pulse_edge(self, line: str) -> None:
        """One edge from the camera's edge watch (pulse mode fallback)."""
        t = self.clock()
        with self._lock:
            self._level = not self._level
            self.edges += 1
            on = bool(self._level)
        self._pulse_level(t, on)

    def _pulse_level(self, t: float, on: bool) -> None:
        """The line turned on or off at `t`: a pulse that ends is acted on
        from its start."""
        decoder = self.decoder
        if decoder is None:
            return
        if isinstance(decoder, core.ArmDecoder):
            for event in decoder.feed(t, on):
                self._arm_event(event)
            return
        pulse = decoder.feed(t, on)
        if pulse is not None:
            self._pulse(pulse)

    def _arm_event(self, event: core.ArmEvent) -> str:
        """An arm-mode event acted on (an arm noted, a capture taken on the
        capture cameras, a recording started or ended on the record
        cameras), logged, and written to pulses.csv. What it did."""
        s = self.settings
        words = event.words()
        did = ""
        if event.kind == core.EV_ARMED:
            does = ("captures" if event.code == core.ARM_CAPTURE
                    else "records")
            did = f"armed: the next pulse {does}"
        elif event.kind == core.EV_CAPTURE:
            number = self.pick(words, event.t, capture=True,
                               cameras=s.capture_on())
            did = (f"capture {number}" if number else
                   "no camera to capture on")
        elif event.kind == core.EV_RECORD_START:
            number = self.open_window(words, event.t, cameras=s.record_on())
            did = (f"recording {number} started" if number else
                   "ignored: a recording is on already")
        elif event.kind == core.EV_RECORD_END:
            number = self.close_window(words, event.t)
            did = (f"recording {number} ended" if number else
                   "ignored: no recording was on")
        # A row per pulse that ended (an arm, an ignored pulse, a
        # recording's end) and per capture (its pulse's end is not timed).
        width = event.width_s if event.width_s is not None else 0.0
        start = event.t - width if event.kind == core.EV_RECORD_END \
            else event.t
        pulse = core.Pulse(start, start + width,
                           event.code if event.kind == core.EV_ARMED else "",
                           event.why)
        self._pulse_row(pulse, words, did,
                        record=event.kind != core.EV_RECORD_START)
        return did

    def _pulse_row(self, pulse: core.Pulse, words: str, did: str,
                   record: bool = True) -> None:
        """The pulse's line in the window and the log, and (`record`) its
        row of pulses.csv."""
        with self._lock:
            if record:
                self.pulses += 1
            number = self.pulses + (0 if record else 1)
            folders = [g.picked_folder() for g in self.gates.values()]
        folders = [f for f in dict.fromkeys(folders) if f is not None]
        if record:
            wall = time.time() - (self.clock() - pulse.t_start)
            line = f"{self.line_camera} {self.settings.line}".strip()
            row = core.pulse_row(number, pulse, wall, did, line)
            for folder in folders:
                self.saver.put_call(
                    lambda f=folder: core.append_pulse_row(f, row))
        text = f"pulse {number}: {words}" + (f" -> {did}" if did else "")
        self.pulse_log.append(text)
        self.log.append(f"{time.strftime('%H:%M:%S')}  {text}")

    def _pulse(self, pulse: core.Pulse) -> str:
        """`pulse` acted on (a capture pick, a window opened or closed),
        logged, and written to pulses.csv. What it did."""
        did = ""
        if not pulse.ignored:
            words = pulse.words()
            if pulse.code == core.CODE_CAPTURE:
                number = self.pick(words, pulse.t_start, capture=True)
                did = f"capture {number}" if number else ""
            elif pulse.code == core.CODE_START:
                number = self.open_window(words, pulse.t_start)
                did = (f"window {number} started" if number else
                       "ignored: a window is open already")
            elif pulse.code == core.CODE_END:
                number = self.close_window(words, pulse.t_start)
                did = (f"window {number} stopped" if number else
                       "ignored: no window is open")
        with self._lock:
            self.pulses += 1
            number = self.pulses
            folders = [g.picked_folder() for g in self.gates.values()]
        folders = [f for f in dict.fromkeys(folders) if f is not None]
        wall = time.time() - (self.clock() - pulse.t_start)
        line = f"{self.line_camera} {self.settings.line}".strip()
        row = core.pulse_row(number, pulse, wall, did, line)
        for folder in folders:
            self.saver.put_call(
                lambda f=folder: core.append_pulse_row(f, row))
        text = f"pulse {number}: {pulse.words()}" + (
            f" -> {did}" if did else "")
        self.pulse_log.append(text)
        self.log.append(f"{time.strftime('%H:%M:%S')}  {text}")
        return did

    # -- "Learn": time what the card sends ------------------------------------------
    def learn(self, seconds: float = LEARN_S) -> str:
        """Time the pulses on the line for `seconds` (no run needed): the
        lengths seen are grouped, and three groups can be used as the
        codes (apply_learned). What happened, in words."""
        if self.active:
            return self._said("a run is on: learn between runs")
        self.stop_learning()
        s = self.settings
        name = s.line_camera or next(iter(self.frame_cameras()), "")
        hardware = self._facet(name) if name else None
        if hardware is None or not callable(getattr(hardware, "states",
                                                    None)):
            return self._said(f"no camera whose line can be read "
                              f"({name or 'none connected'})")
        self.learned = []
        self.learn_groups = []
        self._learn_rise = None
        poller = LinePoller(hardware, s.line, s.line_active == core.LINE_HIGH,
                            self._learn_level)
        if not poller.start():
            return self._said(f"{name} {s.line} has no level to read: "
                              f"Learn needs a camera input line")
        self._learn_until = time.monotonic() + max(1.0, float(seconds))
        self.learner = poller
        threading.Thread(target=self._learn_wait, daemon=True,
                         name="buffer-pick-learn").start()
        return self._said(f"timing pulses on {name} {s.line} for "
                          f"{_secs(seconds)}: send each kind of pulse a few "
                          f"times")

    def _learn_level(self, t: float, on: bool) -> None:
        if on:
            self._learn_rise = t
        elif self._learn_rise is not None:
            self.learned.append(t - self._learn_rise)
            self._learn_rise = None

    def _learn_wait(self) -> None:
        while self.learner is not None and \
                time.monotonic() < self._learn_until:
            time.sleep(0.05)
        if self.learner is not None:
            self.finish_learning()

    def finish_learning(self) -> str:
        """Learning stopped: the groups found, in words."""
        poller, self.learner = self.learner, None
        if poller is not None:
            poller.stop()
        self.learn_groups = core.learn_groups(self.learned)
        return self._said(self.learned_words())

    def stop_learning(self) -> None:
        poller, self.learner = self.learner, None
        if poller is not None:
            poller.stop()

    @property
    def learning(self) -> bool:
        return self.learner is not None

    def learned_words(self) -> str:
        groups = self.learn_groups
        if not self.learned:
            return "no pulses seen: check the wiring, the line and On level"
        found = "; ".join(f"{g['ms']:g} ms (x{g['count']}, "
                          f"{g['shortest']:g}-{g['longest']:g})"
                          for g in groups)
        if self.settings.arm:
            if len(groups) == 2:
                return (f"2 kinds of pulse: {found}. Use them: the shorter "
                        f"arms a capture, the longer a recording")
            return (f"{len(groups)} kind(s) of pulse: {found}. Arm codes need "
                    f"two: send only the two arm codes while learning, or "
                    f"set them by hand")
        if len(groups) == 3:
            return (f"3 kinds of pulse: {found}. Use them: the shortest is "
                    f"capture, then start, then end")
        return (f"{len(groups)} kind(s) of pulse: {found}. Three are needed "
                f"to fill the codes in; set them by hand, or learn again")

    def apply_learned(self) -> str:
        """The learned groups as the codes' lengths and tolerances (three
        for pulse codes; two for arm codes)."""
        if self.settings.arm:
            values = core.learned_arm_settings(self.learn_groups)
            if not values:
                return self._said("learn exactly two kinds of pulse (send "
                                  "only the two arm codes while learning)")
        else:
            values = core.learned_settings(self.learn_groups)
            if not values:
                return self._said("learn three kinds of pulse first")
        why = self.update_settings(values)
        if why:
            return self._said(why)
        problem = (self.settings.arm_problem() if self.settings.arm
                   else self.settings.codes_problem())
        return self._said(problem or "the learned lengths are set")

    def on_run_started(self, run: api.RunInfo) -> None:
        self.stop_learning()
        port, self._opened = self._opened, None
        hardware = self._hardware
        if (port is None and hardware is None) or not self.settings.enabled:
            if port is not None:
                port.close()
            self._hardware = None
            return
        with self._lock:
            if self.run != run.run:
                self.run = run.run
                self.picks = 0
                self.gates = {k: v for k, v in self.gates.items()
                              if v.run == run.run}
            self.window = 0
            self.windows = 0
        self.active = True
        if port is not None:
            self.log.append(f"(run {run.run}: listening to "
                            f"{self.settings.port}; "
                            f"{self.settings.words()})")
            self.listener = Listener(port, self.settings, self._message,
                                     self.log).start()
        else:
            self.log.append(f"(run {run.run}: watching {self.line_camera} "
                            f"{self.settings.line}; "
                            f"{self.settings.words()})")
            self._watched = hardware
            note = (self._start_pulses() if self.settings.timed
                    else self._start_line())
            if note:
                self.log.append(f"({note})")
                self._said(f"Buffer and pick: {note}")
        self._tick_stop.clear()
        self._ticker = threading.Thread(target=self._tick, daemon=True,
                                        name="buffer-pick-tick")
        self._ticker.start()

    def _message(self, message: str) -> str:
        """A message from the port during a run: what it did, in words."""
        s = self.settings
        if not s.window:
            if not core.matches(s, message):
                return ""
            number = self.pick(message)
            return f"pick {number}" if number else "pick (no run buffering)"
        action = core.window_action(s, message, bool(self.window))
        if action == core.OPEN:
            number = self.open_window(message)
            return f"window {number} started" if number else ""
        if action == core.CLOSE:
            number = self.close_window(message)
            return f"window {number} stopped" if number else ""
        return ""

    def _tick(self) -> None:
        """Seconds picks finish on time even when no frame comes after;
        a watched line's level checked against the window."""
        while not self._tick_stop.wait(0.1):
            with self._lock:
                gates = list(self.gates.values())
            for gate in gates:
                if not gate.closed:
                    gate.expire()
            decoder = self.decoder
            if isinstance(decoder, core.ArmDecoder):
                gone = decoder.expire(self.clock())
                if gone is not None:
                    self._arm_event(gone)
            try:
                self._resync()
            except Exception:                             # noqa: BLE001
                pass

    def on_run_finished(self, run: api.RunInfo) -> Optional[Dict[str, Any]]:
        with self._lock:
            ours = run.run == self.run and bool(self.gates)
        if not ours:
            self._end_run("the run ended")
            return None
        gates = dict(self.gates)
        listener = self.listener
        open_at_end = self.window
        watcher = self.watcher
        poller = self.poller
        decoder = self.decoder
        cut = self._end_run("the run ended")
        out: Dict[str, Any] = {
            "settings": self.settings.values(),
            "picks": self.picks,
            "windows": self.windows,
            "line_edges": self.edges if watcher is not None else 0,
            "line_error": str(getattr(watcher, "error", "") or
                              getattr(poller, "error", "") or ""),
            "messages": listener.messages if listener is not None else 0,
            "serial_error": listener.error if listener is not None else "",
            "cut_short": cut,
            "frames_let_go_for_memory": {c: g.trimmed
                                         for c, g in gates.items()},
            "folders": {c: str(g.picked_folder() or "")
                        for c, g in gates.items()},
            "still_saving": self.saver.pending,
        }
        what = (f"{self.windows} window(s)" if self.settings.window
                else f"{self.picks} pick(s)")
        if self.settings.arm and isinstance(decoder, core.ArmDecoder):
            out["arm_codes"] = {
                "pulses": self.pulses, "ignored": decoder.ignored,
                "arms_dropped": decoder.expired,
                "captures": decoder.captures,
                "recordings": decoder.recordings,
                **{c: n for c, n in decoder.counts.items()}}
            what = (f"{decoder.captures} capture(s), {decoder.recordings} "
                    f"recording(s); {decoder.ignored} pulse(s) ignored"
                    + (f" ({decoder.expired} arm(s) dropped, no pulse "
                       f"came)" if decoder.expired else ""))
        elif self.settings.pulses and decoder is not None:
            out["pulses"] = {"seen": self.pulses,
                             "ignored": decoder.ignored,
                             **{c: n for c, n in decoder.counts.items()}}
            what = (f"{self.pulses} pulse(s): "
                    f"{decoder.counts[core.CODE_CAPTURE]} capture, "
                    f"{decoder.counts[core.CODE_START]} start, "
                    f"{decoder.counts[core.CODE_END]} end, "
                    f"{decoder.ignored} ignored")
        words = (f"Buffer and pick: {what} in {run.run}"
                 + (f", window {open_at_end} had no stop: closed by the "
                    f"end of the run" if open_at_end else "")
                 + (f", {cut} cut short by the end of the run"
                    if cut and not open_at_end else "")
                 + (f"; still saving {self.saver.pending}"
                    if self.saver.pending else ""))
        if any(g.trimmed for g in gates.values()):
            words += ("; the memory limit let frames go early (raise "
                      "Memory limit, or pick fewer before)")
        out["words"] = words
        self._said(words)
        return out

    def _end_run(self, why: str) -> int:
        self._tick_stop.set()
        self.active = False
        listener, self.listener = self.listener, None
        if listener is not None:
            listener.stop()
        watcher, self.watcher = self.watcher, None
        self._watched = None
        if watcher is not None:
            try:
                watcher.stop()
            except Exception:                             # noqa: BLE001
                pass
        poller, self.poller = self.poller, None
        if poller is not None:
            poller.stop()
        with self._lock:
            self.window = 0
        with self._lock:
            gates = list(self.gates.values())
        return sum(g.close(why) for g in gates if not g.closed)

    def _close_opened(self) -> None:
        port, self._opened = self._opened, None
        if port is not None:
            try:
                port.close()
            except Exception:                             # noqa: BLE001
                pass

    # -- the window -------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        """What the window shows, read twice a second."""
        with self._lock:
            gates = dict(self.gates)
        buffers = {c: g.held() for c, g in gates.items() if not g.closed}
        return {"running": self.active,
                "listening": self.listening,
                "run": self.run, "picks": self.picks,
                "windows": self.windows, "window_open": self.window,
                "line": (f"{self.line_camera} {self.settings.line}"
                         if self.watcher is not None
                         or self.poller is not None else ""),
                "pulses": self.pulses,
                "pulse_log": list(self.pulse_log),
                "learning": self.learning,
                "buffers": buffers,
                "waiting": sum(g.waiting for g in gates.values()),
                "saved": self.saver.saved, "pending": self.saver.pending,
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
        from .panel import BufferPickPanel
        made = BufferPickPanel(self, parent)
        self._panels.append(made)
        return made


def _secs(seconds: float) -> str:
    return f"{float(seconds):g} s"
