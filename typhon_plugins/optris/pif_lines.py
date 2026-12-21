"""
typhon.optris pif_lines — an Optris camera's PIF digital inputs as camera
input lines Typhon's features can read and watch (21 December 2026).

WHY (Andy, 21 December 2026)
The RTC laser card has one output cable, and it goes into the Optris
camera's PIF (process interface) as its trigger. The PIF's digital inputs
are read through the Optris SDK (optris_sdk.pif.Pif: poll(), then
read_digital_input()), so Typhon can see that signal with no rewiring and
use it the way it uses a Basler's input line:

  * Buffer and pick's "a camera input line going on then off" window
    (record while the PIF input is on) and its pulse codes from a line
    (capture now / start / end, told apart by pulse length);
  * any other feature that asks a camera's hardware_trigger facet for
    lines(), states() and watch().

The facet is the HardwareTrigger protocol of typhon_plugin_api with the
optional line methods. An Optris camera cannot be triggered frame by
frame (its frames run free), so an exact run is refused by problem(), and
the camera does not confirm the hardware_trigger capability: only the
lines are offered.

TIMING. A line here is read by asking the SDK, about every millisecond on
a thread of its own. How often the PIF itself refreshes its inputs is the
camera's: Optris documents it as at most once per thermal frame (about
12 ms at 80 Hz, about 30 ms at 32 Hz). A pulse shorter than a frame can
be missed, and an edge is known to about a frame. Not yet measured on a
real camera.

Lines are named "PIF DI1", "PIF DI2" ... (the SDK counts from 0).
No Qt, no pickle, no network.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import typhon_plugin_api as api

#: How a line is named: LINE_PREFIX + its number from 1.
LINE_PREFIX = "PIF DI"
#: How often a watcher reads the lines.
POLL_S = 0.001
#: How a line is watched (LineWatcher.method's words).
LEVEL = "level"

NOT_TRIGGERED = (
    "an Optris camera cannot be triggered frame by frame: its frames run "
    "free. Its PIF inputs can be watched instead: choose Triggered: "
    "snapshot from Software or the Timer, and let Buffer and pick (a camera "
    "input line, or pulse codes from a line) use the PIF input")


def line_name(index: int) -> str:
    return f"{LINE_PREFIX}{int(index) + 1}"


def line_index(name: str) -> Optional[int]:
    """The SDK's index of line `name`, or None for a name not one of ours."""
    text = str(name or "")
    if not text.startswith(LINE_PREFIX):
        return None
    try:
        number = int(text[len(LINE_PREFIX):])
    except ValueError:
        return None
    return number - 1 if number >= 1 else None


def words(levels: Dict[str, Optional[bool]]) -> str:
    """'PIF DI1 high, PIF DI2 low' (unknown: '?')."""
    out = []
    for name, level in levels.items():
        out.append(f"{name} " + ("?" if level is None else
                                 "high" if level else "low"))
    return ", ".join(out)


class PifWatcher:
    """Watches `lines` of an Optris camera's PIF and calls `fire(line)` once
    per edge (`edge`: RisingEdge, FallingEdge or AnyEdge) from a thread of
    its own, until stop() — the same surface as the Basler's
    council_core.basler_lines.LineWatcher (lines, counts, method, note,
    error, running, start, stop)."""

    def __init__(self, device: Any, lines: Sequence[str],
                 fire: Optional[Callable[[str], Any]] = None,
                 edge: str = "RisingEdge", poll_s: float = POLL_S) -> None:
        self.device = device
        self.lines = tuple(dict.fromkeys(str(l) for l in lines))
        self.fire = fire
        self.edge = str(edge or "RisingEdge")
        self.poll_s = max(0.0005, float(poll_s))
        self.counts: Dict[str, int] = {line: 0 for line in self.lines}
        self.method: Dict[str, str] = {line: LEVEL for line in self.lines}
        self._levels: Dict[str, Optional[bool]] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.error = ""
        self.reads = 0

    @property
    def note(self) -> str:
        if not self.lines:
            return ""
        rate = 0.0
        try:
            rate = float(self.device.frame_rate() or 0.0)
        except Exception:                                 # noqa: BLE001
            rate = 0.0
        step = f"about {1000.0 / rate:.0f} ms" if rate > 0 else "a frame"
        return (f"{', '.join(self.lines)} watched by reading the Optris "
                f"PIF through its SDK every {self.poll_s * 1000:g} ms; the "
                f"PIF refreshes its inputs at most once a thermal frame "
                f"({step}), so a pulse shorter than that can be missed")

    def start(self) -> "PifWatcher":
        if self._thread is not None:
            return self
        try:
            self._levels = dict(self.device.pif_levels(self.lines))
        except Exception as exc:                          # noqa: BLE001
            self.error = f"{type(exc).__name__}: {exc}"
            self._levels = {}
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="optris-pif-watch")
        self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self.poll_s):
            try:
                now = self.device.pif_levels(self.lines)
            except Exception as exc:                      # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"
                time.sleep(0.05)
                continue
            self.reads += 1
            for line in self.lines:
                was, level = self._levels.get(line), now.get(line)
                if was is not None and level is not None and \
                        was != level and self._wanted(was, level):
                    self._edge(line)
                if level is not None:
                    self._levels[line] = level

    def _wanted(self, was: bool, now: bool) -> bool:
        if self.edge == "AnyEdge":
            return True
        rising = (not was) and now
        return rising if self.edge != "FallingEdge" else (was and not now)

    def _edge(self, line: str) -> None:
        self.counts[line] = self.counts.get(line, 0) + 1
        fire = self.fire
        if fire is not None:
            try:
                fire(line)
            except Exception as exc:                      # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"

    @property
    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive()
                    and not self._stop.is_set())

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)


class PifLines:
    """The hardware_trigger facet of an Optris camera: its PIF inputs as
    lines (lines, states, can_watch, watch), and a camera that cannot be
    armed (problem refuses an exact run; see the module)."""

    def __init__(self, device: Any) -> None:
        self._device = device

    def __repr__(self) -> str:
        return f"<PifLines of {self._device!r}>"

    # -- the HardwareTrigger protocol ---------------------------------------
    def inputs(self) -> Any:
        """No hardware source Typhon can arm (the lines are watched)."""
        return api.CaptureOptions()

    def problem(self, setup: Any) -> str:
        """"" for a run Typhon fires and saves frames of (a snapshot or
        record from Software, the Timer or a trigger-source plugin); why
        not for anything that would arm the camera."""
        if setup is None or not getattr(setup, "triggered", False):
            return ""
        if getattr(setup, "typhon_fires", True) and \
                getattr(setup, "frames_only", False):
            return ""
        return NOT_TRIGGERED

    def arm(self, setup: Any) -> Dict[str, Any]:
        raise api.CameraError(self.problem(setup) or NOT_TRIGGERED)

    def ready(self, timeout_s: float) -> Optional[bool]:
        return None

    def disarm(self, armed: Any) -> List[str]:
        return []

    def count_edges(self, armed: Any, seen: Optional[int] = None
                    ) -> Tuple[Optional[int], str]:
        return None, "an Optris camera counts no edges of its own"

    def count_from_now(self, armed: Any) -> None:
        return None

    def count_to_now(self, armed: Any) -> None:
        return None

    # -- its lines, watched (feature "facet.hardware_trigger.watch") --------
    def lines(self) -> Tuple[str, ...]:
        return tuple(self._device.pif_lines())

    def states(self, lines: Any = ()) -> Dict[str, Optional[bool]]:
        """Each PIF input's level now: True, False, or None (cannot say)."""
        return dict(self._device.pif_levels(tuple(lines)))

    def can_watch(self) -> bool:
        return bool(self._device.pif_lines())

    def watch(self, lines: Any, fire: Any, edge: str = "RisingEdge") -> Any:
        """A started PifWatcher on `lines`: fire(line) per edge."""
        wanted = [str(l) for l in lines]
        known = set(self._device.pif_lines())
        missing = [l for l in wanted if l not in known]
        if missing:
            raise api.CameraError(
                f"this Optris camera has no PIF input {', '.join(missing)} "
                f"(it has {', '.join(sorted(known)) or 'no PIF'})")
        return PifWatcher(self._device, wanted, fire, edge).start()
