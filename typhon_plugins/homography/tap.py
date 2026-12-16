"""
The frame tap: how the homography plugin sees a camera's live frames
without changing them (typhon_plugins/homography/plugin.py).

Like the EVK4 density view (typhon_plugins/prophesee/view.py), this wraps
`read` on the ONE device object a camera plugin opened (the Basler and the
simulated plugins attach it in `open`). The wrapper hands back the very
frame the camera gave: nothing in it is changed or copied, so what Typhon
saves is the camera's own picture. It only:

  * remembers the ids of the last few pictures read (`RECENT`), so a
    viewer's display stage can tell which camera a picture it is about to
    show came from (live_display.view_stage is handed the array alone);
  * hands each frame to `listener` when one is set (the plugin's corrector,
    while its window is open or the main view is corrected). The listener
    is called on the grab thread and must only keep a reference.

Since 15 December 2026 it also hands each frame to the WATCHERS
(`watch(fn)`: `fn(tap, frame)`, for every tapped camera, on the grab
thread): the trigger-script kit's live pictures
(typhon_plugin_api/trigger_script.py, look()). A watcher too only keeps a
reference; one that raises is passed over.

No Qt, no numpy: a camera plugin's code may import neither Qt nor anything
but the API (the camera contract), and this is imported by two of them.
"""
from __future__ import annotations

import threading
import weakref
from collections import deque
from typing import Any, Callable, Deque, List, Optional

#: Marker on a device whose read this wraps (never twice).
_MARK = "_typhon_frame_tap"
#: Picture ids kept per camera (frames a viewer may still be showing).
RECENT = 16

#: Every tap, by device (weakly: a closed device goes with its tap).
TAPS: "weakref.WeakKeyDictionary[Any, Tap]" = weakref.WeakKeyDictionary()
_UNHASHABLE: List["weakref.ref[Any]"] = []
_LOCK = threading.Lock()
#: fn(tap, frame) for every frame of every tapped camera (watch()).
_WATCHERS: List[Callable[[Any, Any], None]] = []


def watch(fn: Callable[[Any, Any], None]) -> None:
    """Hand `fn(tap, frame)` every frame any tapped camera reads, on the
    grab thread (once; again is a no-op). It must only keep a reference."""
    with _LOCK:
        if fn not in _WATCHERS:
            _WATCHERS.append(fn)


def unwatch(fn: Callable[[Any, Any], None]) -> None:
    with _LOCK:
        if fn in _WATCHERS:
            _WATCHERS.remove(fn)


class Tap:
    """One opened camera's tap."""

    def __init__(self, device: Any) -> None:
        self._device = weakref.ref(device)
        self.info = getattr(device, "info", None)
        self.recent: Deque[int] = deque(maxlen=RECENT)
        #: Called with each frame read (on the grab thread), or None.
        self.listener: Optional[Callable[[Any], None]] = None
        self.frames = 0
        self.failed = ""

    @property
    def device(self) -> Any:
        return self._device()

    def attach(self) -> "Tap":
        dev = self.device
        mine = getattr(dev, _MARK, None)
        if mine is not None:
            return mine
        inner = getattr(dev, "read", None)
        if inner is None:
            raise AttributeError("this camera has no read()")
        tap = self

        def read(*args: Any, **kwargs: Any) -> Any:
            frame = inner(*args, **kwargs)
            if frame is not None:
                tap.seen(frame)
            return frame

        dev.read = read
        setattr(dev, _MARK, self)
        with _LOCK:
            try:
                TAPS[dev] = self
            except TypeError:
                _UNHASHABLE.append(weakref.ref(dev))
        return self

    def seen(self, frame: Any) -> None:
        """A frame was read: remember its picture's id, tell the listener.
        Never raises (a viewing aid never costs the camera a frame)."""
        try:
            self.frames += 1
            image = getattr(frame, "image", None)
            if image is not None:
                self.recent.append(id(image))
            listener = self.listener
            if listener is not None:
                listener(frame)
        except Exception as exc:                          # noqa: BLE001
            self.failed = f"{type(exc).__name__}: {exc}"
        if _WATCHERS:
            for fn in tuple(_WATCHERS):
                try:
                    fn(self, frame)
                except Exception:                         # noqa: BLE001
                    pass

    def showed(self, image: Any) -> bool:
        """Whether `image` is one of this camera's recent pictures."""
        return id(image) in self.recent


def attach(device: Any) -> Optional[Tap]:
    """Tap `device` (a camera plugin's `open` calls this); None, and the
    camera untouched, when it cannot be tapped."""
    try:
        return Tap(device).attach()
    except Exception:                                     # noqa: BLE001
        return None


def taps() -> List[Tap]:
    """Every tap of a device still open."""
    with _LOCK:
        out = [t for d, t in list(TAPS.items()) if d is not None]
        for ref in list(_UNHASHABLE):
            dev = ref()
            if dev is None:
                _UNHASHABLE.remove(ref)
                continue
            t = getattr(dev, _MARK, None)
            if t is not None:
                out.append(t)
    return out


def tap_of(image: Any) -> Optional[Tap]:
    """The tap whose camera read `image` lately, or None: the camera that
    read it LAST first (a freed picture's id may be reused by another
    camera's new one)."""
    key = id(image)
    best, age = None, RECENT + 1
    for t in taps():
        recent = list(t.recent)
        if key in recent:
            back = recent[::-1].index(key)          # 0: the newest
            if back < age:
                best, age = t, back
    return best
