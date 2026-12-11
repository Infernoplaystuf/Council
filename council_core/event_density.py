"""
The EVK4 live view's DENSITY picture (Andy, 10 December 2026: changing
biases showed no difference in the live view).

The usual live picture (cameras.accumulate_events) marks each pixel that
had any event in the window: one event and fifty look the same, so in a
busy scene nearly every pixel is lit and a bias that halves the events
barely shows. Here a pixel's brightness is HOW MANY events it had: black is
none, and `full` events (or more) is white, on a FIXED scale — never scaled
to the window's own busiest pixel, which would hide a change in the event
count all over again.

Reached by the Prophesee plugin through typhon_plugin_api.builtin
(numpy, which a plugin's folder may not import). A viewing aid only: the
.raw is never touched.
"""
from __future__ import annotations

from typing import Any, Sequence

#: Which polarity is counted (cameras.EVENT_SHOWS' words).
SHOW_BOTH, SHOW_ON, SHOW_OFF = "ON and OFF", "ON only", "OFF only"
#: Events in one pixel for full white, by default, and its bounds.
DEFAULT_FULL = 8
MIN_FULL, MAX_FULL = 1, 255


def density(xs: Sequence[int], ys: Sequence[int], pols: Sequence[int],
            width: int, height: int, shown: str = SHOW_BOTH,
            full: int = DEFAULT_FULL, origin: Sequence[int] = (0, 0)) -> Any:
    """A one-channel uint8 picture: each pixel's event count in the window,
    `full` and above white. `origin` is the picture's corner in sensor
    pixels (the camera's area): events carry SENSOR coordinates, and are
    made int64 before it is taken off (the SDK's are unsigned and would
    wrap). Events outside the picture are dropped."""
    import numpy as np

    width, height = int(width), int(height)
    full = max(MIN_FULL, min(MAX_FULL, int(full or DEFAULT_FULL)))
    counts = np.zeros(width * height, dtype=np.int64)
    xi = np.asarray(xs, dtype=np.int64) - int(origin[0])
    if xi.size:
        yi = np.asarray(ys, dtype=np.int64) - int(origin[1])
        pi = np.asarray(pols, dtype=np.int64)
        keep = (xi >= 0) & (xi < width) & (yi >= 0) & (yi < height)
        if shown == SHOW_ON:
            keep &= pi > 0
        elif shown == SHOW_OFF:
            keep &= pi <= 0
        flat = yi[keep] * width + xi[keep]
        counts = np.bincount(flat, minlength=width * height)
    scaled = np.minimum(counts * (255.0 / full), 255.0)
    return scaled.astype(np.uint8).reshape(height, width)
