"""
The EVK4 live view's density picture and event rate (Andy, 10 December
2026: "I was adjusting settings and didn't notice any differences").

WHY
Typhon's live picture marks each pixel that had ANY event in the window, so
in a busy scene almost every pixel is lit whatever the biases are. With
"Density" on, a pixel's brightness is how many events it had (black none,
"Events for full white" or more white), on a fixed scale, so a bias that
halves the events visibly darkens the picture. The window's event count and
rate are kept here too, for the EVK4 view plugin's window to show
(typhon_plugins/evk_view: Density is off until it is ticked there).

HOW, WITH NO CHANGE TO TYPHON'S CORE
Like the settings log (settings_log.py), this wraps methods of the ONE
device object the plugin opened: `_poll` (the batch of events one window
read: x, y, polarity, time) is remembered, and `read` gives back the same
frame with its picture redrawn from that batch when Density is on. The
frame's numbers (`meta`: events, rate, time into the .raw) are unchanged,
and the .raw is never touched. Off, the frame is passed on as it came.
What Typhon saves as pictures while recording ("Save pictures while
recording") is what the live view shows.
"""
from __future__ import annotations

import dataclasses
import threading
import weakref
from typing import Any, List, Mapping, Optional, Tuple

from typhon_plugin_api import builtin

#: Marker on a device whose methods this wraps (never twice).
_MARK = "_typhon_evk_view"
DEFAULT_FULL = 8


class ViewState:
    """What the plugin's window sets: Density on or off, and its scale.
    One for the plugin: every EVK4 it opened follows it."""

    def __init__(self) -> None:
        self.density = False
        self.full = DEFAULT_FULL


#: THE ONE STATE and every view, shared by the Prophesee plugin (which
#: attaches a view to each EVK4 it opens) and the EVK4 view plugin (its
#: window: typhon_plugins/evk_view), which sets the state. A camera
#: plugin's code may not import Qt (the camera contract), so the window is
#: a feature plugin of its own; built-in plugins may share modules
#: (Buffer and pick uses Triggering's gate wraps the same way).
STATE = ViewState()
VIEWS: "weakref.WeakKeyDictionary[Any, View]" = weakref.WeakKeyDictionary()


def lines(handles: Mapping[str, Any],
          same: Any = None) -> List[str]:
    """One line per open EVK4: its slot (from the rig's camera handles),
    events per window and kev/s."""
    out: List[str] = []
    for device, made in list(VIEWS.items()):
        info = getattr(device, "info", None)
        name = None
        for slot, handle in dict(handles).items():
            theirs = getattr(handle, "info", None)
            if same is not None and same(info, theirs):
                name = slot
                break
        label = name or str(getattr(info, "label", "") or "EVK4")
        events, rate = made.numbers
        line = (f"{label}: {events:,} events/window · "
                f"{rate / 1000.0:,.1f} kev/s")
        if made.failed:
            line += f" (density view failed: {made.failed})"
        out.append(line)
    return out


class View:
    """One opened EVK4's view: the last batch read, the last numbers."""

    def __init__(self, device: Any, state: ViewState = STATE) -> None:
        self.device = device
        self.state = state
        self.lock = threading.Lock()
        self.batch: Optional[Tuple[Any, Any, Any, Any]] = None
        #: (events in the window, events a second) of the newest window.
        self.numbers: Tuple[int, float] = (0, 0.0)
        self.failed = ""

    def attach(self) -> "View":
        dev = self.device
        mine = getattr(dev, _MARK, None)
        if mine is not None:
            return mine
        inner_poll = getattr(dev, "_poll", None)
        inner_read = getattr(dev, "read", None)
        if inner_poll is None or inner_read is None:
            raise AttributeError("this camera has no event batches to draw")
        view = self

        def _poll(*args: Any, **kwargs: Any) -> Any:
            batch = inner_poll(*args, **kwargs)
            view.batch = batch
            return batch

        def read(*args: Any, **kwargs: Any) -> Any:
            view.batch = None
            frame = inner_read(*args, **kwargs)
            return view.redraw(frame)

        dev._poll = _poll
        dev.read = read
        setattr(dev, _MARK, self)
        try:
            VIEWS[dev] = self
        except TypeError:
            pass
        return self

    def redraw(self, frame: Any) -> Any:
        if frame is None:
            return frame
        meta = getattr(frame, "meta", None) or {}
        try:
            self.numbers = (int(meta.get("events", 0) or 0),
                            float(meta.get("event_rate_hz", 0.0) or 0.0))
        except Exception:                                 # noqa: BLE001
            pass
        batch, self.batch = self.batch, None
        if not self.state.density or batch is None:
            return frame
        try:
            xs, ys, pols, _stamps = batch
            box = meta.get("aoi")
            if box is None:
                roi = self.device.roi()
                box = roi.as_tuple()
            x, y, w, h = (int(v) for v in box)
            image = builtin.event_density(
                xs, ys, pols, w, h,
                shown=str(getattr(self.device, "display_events", "")
                          or "ON and OFF"),
                full=self.state.full, origin=(x, y))
            return dataclasses.replace(frame, image=image)
        except Exception as exc:                          # noqa: BLE001
            # The usual picture rather than none: a viewing aid never
            # costs the live view.
            self.failed = f"{type(exc).__name__}: {exc}"
            return frame
