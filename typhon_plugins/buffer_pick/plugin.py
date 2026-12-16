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
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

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
                                   self.settings.values()), self.saver)
        with self._lock:
            if run != self.run:
                self.run = run
                self.picks = 0
                self.gates = {}
            self.gates[str(camera)] = made
        return made

    # -- picks ----------------------------------------------------------------
    def pick(self, message: str) -> int:
        """A pick on every camera of the run, now. Its number (0: no run is
        buffering)."""
        t = time.perf_counter()
        with self._lock:
            gates = [g for g in self.gates.values() if not g.closed]
            if not gates:
                return 0
            self.picks += 1
            number = self.picks
        for gate in gates:
            gate.pick(number, message, t)
        return number

    def open_window(self, message: str) -> int:
        """A window opened on every camera of the run, now. Its number (0:
        no run is buffering, or one is open already)."""
        t = time.perf_counter()
        with self._lock:
            gates = [g for g in self.gates.values() if not g.closed]
            if not gates or self.window:
                return 0
            self.picks += 1
            self.windows += 1
            number = self.window = self.picks
        for gate in gates:
            gate.open_window(number, message, t)
        return number

    def close_window(self, message: str) -> int:
        """The open window stopped, now. Its number (0: none was open)."""
        t = time.perf_counter()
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
        number = (self.open_window(word) if start
                  else self.close_window(word))
        if not number:
            return self._said("a window is open already" if start
                              else "no window is open")
        did = f"window {number} {'started' if start else 'stopped'}"
        self.log.append(f"{time.strftime('%H:%M:%S')}  {word} -> {did}")
        return self._said(did)

    def pick_now(self) -> str:
        """The window's Pick now: as if a message came."""
        number = self.pick("(Pick now)")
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
        right."""
        watcher, hardware = self.watcher, self._watched
        if watcher is None or hardware is None:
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

    def on_run_started(self, run: api.RunInfo) -> None:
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
            note = self._start_line()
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
        cut = self._end_run("the run ended")
        out: Dict[str, Any] = {
            "settings": self.settings.values(),
            "picks": self.picks,
            "windows": self.windows,
            "line_edges": self.edges if watcher is not None else 0,
            "line_error": str(getattr(watcher, "error", "") or ""),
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
                         if self.watcher is not None else ""),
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
        return BufferPickPanel(self, parent)
