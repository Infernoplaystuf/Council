"""
The EVK4's Trigger In, for cutting a recording into layers (Andy, 14
December 2026: one event video per layer; he picked "EVK4 Trigger In, then
split").

WHAT IT DOES
With "Record the layer signal" ticked (the optional "EVK4 layers" plugin's
window: typhon_plugins/evk_layers), every EVK4 this plugin opens has its
Trigger In switched on, on the main channel. Each edge of the signal wired
there (from the printer or the PLC) is then an event in the stream, stamped
on the camera's own clock, and so in the .raw Start records. After the run
the layers plugin reads those edges and cuts the .raw into one file and one
video per layer (council_core/event_layers.py).

It also COUNTS the edges it sees live, through the device's own
external-trigger decoder (a callback added once), so the window can show
"12 edges, the last 0.8 s ago": the wiring is checked before a build.

HOW, WITH NO CHANGE TO TYPHON'S CORE
Like the settings log and the density view, it works on the ONE device
object the plugin opened: its HAL device's I_TriggerIn (enable/disable/
is_enabled with a Channel, as OpenEB 5.2 binds it) and its
I_EventDecoder_EventExtTrigger. A camera with neither records as before.
A camera plugin may not import Qt, so the window is a feature plugin of
its own; this module holds the shared state, as view.py does for Density.

THE WIRE (Prophesee's EVK4 camera manual): Trigger In is pins 5 (+) and 6
(-) of the 10-pin Hirose IX connector, opto-coupled, high 2.5 to 5.5 V.
A PLC's 24 V output must NOT go straight in: use a 5 V output, a divider
or an optocoupler. On the EVK4 a rising edge on the wire is an OFF event
(the circuit inverts); event_layers undoes that.
"""
from __future__ import annotations

import threading
import time
import weakref
from typing import Any, List, Mapping, Optional

#: Marker on a device this follows (never twice).
_MARK = "_typhon_evk_layers"


class TriggerInState:
    """What the layers window sets: Trigger In on or off. One for the
    plugin: every EVK4 it opened follows it."""

    def __init__(self) -> None:
        self.on = False


#: THE ONE STATE and every camera followed, shared by the Prophesee plugin
#: (which follows each EVK4 it opens) and the EVK4 layers plugin (its
#: window), which sets the state.
STATE = TriggerInState()
WATCHES: "weakref.WeakKeyDictionary[Any, TriggerIn]" = \
    weakref.WeakKeyDictionary()


def _channel(facility: Any) -> Any:
    """The main channel as the binding wants it: its Channel enum's MAIN
    where it has one (OpenEB 4+), else 0 (the EVK4's main channel)."""
    for owner in (facility, type(facility)):
        channels = getattr(owner, "Channel", None)
        main = getattr(channels, "MAIN", None) if channels is not None \
            else None
        if main is not None:
            return main
    return 0


class TriggerIn:
    """One opened EVK4's Trigger In: switched as STATE says, and its edges
    counted live."""

    def __init__(self, device: Any, state: TriggerInState = STATE) -> None:
        self.device = device
        self.state = state
        self.lock = threading.Lock()
        self.edges = 0
        #: The PC's time.monotonic() of the newest edge, and its polarity.
        self.last_at: Optional[float] = None
        self.last_p: Optional[int] = None
        #: What the camera answered: True on, False off, None not known.
        self.enabled: Optional[bool] = None
        #: Why it could not be switched ("" when it could).
        self.problem = ""

    def _hal(self) -> Any:
        return getattr(self.device, "_dev", None)

    def attach(self) -> "TriggerIn":
        mine = getattr(self.device, _MARK, None)
        if mine is not None:
            return mine
        hal = self._hal()
        decoder = None
        getter = getattr(hal, "get_i_event_ext_trigger_decoder", None)
        if getter is not None:
            try:
                decoder = getter()
            except Exception:                             # noqa: BLE001
                decoder = None
        if decoder is not None:
            try:
                decoder.add_event_buffer_callback(self.on_edges)
            except Exception:                             # noqa: BLE001
                pass
        try:
            setattr(self.device, _MARK, self)
        except Exception:                                 # noqa: BLE001
            pass
        try:
            WATCHES[self.device] = self
        except TypeError:
            pass
        self.apply()
        return self

    def on_edges(self, buffer: Any) -> None:
        """The decoder's callback (the grab thread): count, never keep."""
        try:
            n = len(buffer)
        except Exception:                                 # noqa: BLE001
            return
        if not n:
            return
        try:
            p = int(buffer[n - 1]["p"])
        except Exception:                                 # noqa: BLE001
            p = None
        with self.lock:
            self.edges += n
            self.last_at = time.monotonic()
            self.last_p = p

    def apply(self) -> bool:
        """Switch Trigger In as the state says; True when the camera says
        it is as wanted."""
        want = bool(self.state.on)
        hal = self._hal()
        getter = getattr(hal, "get_i_trigger_in", None)
        facility = None
        if getter is not None:
            try:
                facility = getter()
            except Exception:                             # noqa: BLE001
                facility = None
        if facility is None:
            self.enabled = None
            self.problem = "" if not want else \
                "this camera has no Trigger In (I_TriggerIn)"
            return not want
        channel = _channel(facility)
        try:
            (facility.enable if want else facility.disable)(channel)
            now = bool(facility.is_enabled(channel))
        except Exception as exc:                          # noqa: BLE001
            self.enabled = None
            self.problem = f"Trigger In refused: {type(exc).__name__}: {exc}"
            return False
        self.enabled = now
        self.problem = "" if now == want else (
            "the camera did not switch Trigger In "
            f"{'on' if want else 'off'}")
        return now == want


def _open_watches() -> List["TriggerIn"]:
    """The followed cameras still open (a closed EvkDevice has let go of
    its HAL device); the closed ones are forgotten."""
    out = []
    for device, watch in list(WATCHES.items()):
        if getattr(device, "_dev", None) is None:
            WATCHES.pop(device, None)
            continue
        out.append(watch)
    return out


def follow(device: Any) -> Optional[TriggerIn]:
    """Follow `device` (an opened EVK4). Never in the way of the camera."""
    try:
        return TriggerIn(device).attach()
    except Exception:                                     # noqa: BLE001
        return None


def apply_all() -> List[str]:
    """Switch every followed camera as the state says; the problems."""
    problems = []
    for watch in _open_watches():
        if not watch.apply() and watch.problem:
            problems.append(watch.problem)
    return problems


def lines(handles: Mapping[str, Any], same: Any = None) -> List[str]:
    """One line per followed EVK4: its slot, Trigger In, the edges seen."""
    out: List[str] = []
    now = time.monotonic()
    for watch in _open_watches():
        device = watch.device
        info = getattr(device, "info", None)
        name = None
        for slot, handle in dict(handles).items():
            if same is not None and same(info, getattr(handle, "info", None)):
                name = slot
                break
        label = name or str(getattr(info, "label", "") or "EVK4")
        state = {True: "on", False: "off", None: "unknown"}[watch.enabled]
        with watch.lock:
            edges, last_at = watch.edges, watch.last_at
        line = f"{label}: Trigger In {state} · {edges:,} edge(s) seen"
        if last_at is not None:
            line += f", the last {now - last_at:,.1f} s ago"
        if watch.problem:
            line += f" ({watch.problem})"
        out.append(line)
    return out
