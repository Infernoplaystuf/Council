"""
council_core.optris_camera — what the Optris camera plugin (typhon_plugins/
optris/) needs of numpy and of Optris's SDK, which a built-in plugin's folder
may not import (it reaches this module through typhon_plugin_api.builtin.
optris(), as the homography plugin reaches council_core.homography): an
Optris frame's temperatures as the 16-bit picture Typhon shows and saves,
the colour palettes of the live view, and the SDK itself (import_sdk,
enumeration_options).

WHY 16-BIT CODES, NOT °C (21 December 2026)
Typhon's frames are uint8 or uint16 (the camera contract), and its saver
writes them as PNGs. A float °C picture cannot be one. So each pixel is
saved as

    code = round((°C + 100) x 10)          (uint16)
    °C   = code / 10 - 100

which keeps every temperature from -99.9 °C to 6453.5 °C to 0.1 °C, the
resolution an Optris reports, in an ordinary 16-bit PNG. A pixel the camera
could not measure (NaN) is code 0; a colder reading is clipped to code 1. decode() turns a saved picture back
into °C.

THE LIVE VIEW IS IN COLOUR. A 16-bit picture shown as grey is nearly flat
(20..40 °C is codes 1200..1400). So the plugin adds a display-only view
stage (council_core.live_display, as the homography plugin does): an Optris
frame says in its meta which palette and which codes are the ends of the
colour scale, and view_stage() draws it in colour. What is saved is the
codes, never the colours.

No Qt, no pickle. numpy, and the SDK only inside import_sdk().
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

import numpy as np

#: code = (°C + OFFSET_C) x SCALE
OFFSET_C = 100.0
SCALE = 10.0
#: The code a pixel the camera could not measure is saved as.
NO_READING = 0
CODE_MAX = 65535

#: The meta key an Optris frame carries for the view stage:
#: (palette name, low code, high code).
VIEW_KEY = "thermal_view"
#: Words for the frames CSV and the camera record.
ENCODING = "uint16 code = round((degC + 100) x 10); degC = code / 10 - 100"

#: Colour-scale modes.
SCALE_AUTO = "Auto (each frame's min to max)"
SCALE_FIXED = "Fixed (Scale low to Scale high)"
SCALES = (SCALE_AUTO, SCALE_FIXED)

#: Each palette as its anchor colours, low to high.
_ANCHORS: Dict[str, Sequence[Tuple[int, int, int]]] = {
    "Iron": ((0, 0, 0), (32, 0, 140), (150, 0, 160), (220, 40, 80),
             (255, 130, 0), (255, 210, 40), (255, 255, 255)),
    "Rainbow": ((0, 0, 140), (0, 90, 255), (0, 220, 220), (0, 200, 0),
                (255, 240, 0), (255, 120, 0), (220, 0, 0)),
    "Grey": ((0, 0, 0), (255, 255, 255)),
    "Hot": ((0, 0, 0), (200, 0, 0), (255, 200, 0), (255, 255, 255)),
}
PALETTES: Tuple[str, ...] = tuple(_ANCHORS)
DEFAULT_PALETTE = "Iron"

_LUTS: Dict[str, Any] = {}


def lut(name: str) -> Any:
    """The palette `name` as a (256, 3) uint8 table (Iron for a name it
    does not know)."""
    name = name if name in _ANCHORS else DEFAULT_PALETTE
    table = _LUTS.get(name)
    if table is None:
        anchors = np.asarray(_ANCHORS[name], dtype=np.float64)
        where = np.linspace(0.0, 255.0, len(anchors))
        steps = np.arange(256, dtype=np.float64)
        table = np.stack([np.interp(steps, where, anchors[:, c])
                          for c in range(3)], axis=1)
        table = np.ascontiguousarray(np.round(table).astype(np.uint8))
        _LUTS[name] = table
    return table


def to_code(celsius: float) -> int:
    """One temperature as its code (clipped to the codes there are)."""
    value = int(round((float(celsius) + OFFSET_C) * SCALE))
    return max(1, min(CODE_MAX, value))


def to_celsius(code: float) -> float:
    return float(code) / SCALE - OFFSET_C


def encode(celsius: Any) -> Any:
    """A float °C picture as uint16 codes (a new array of its own); NaN
    becomes NO_READING."""
    temps = np.asarray(celsius, dtype=np.float32)
    codes = np.rint((temps + np.float32(OFFSET_C)) * np.float32(SCALE))
    bad = ~np.isfinite(codes)
    if bad.any():
        codes[bad] = NO_READING
    # Code 0 is kept for "no reading": a measured pixel is at least 1.
    np.clip(codes, 1, CODE_MAX, out=codes)
    out = codes.astype(np.uint16)
    if bad.any():
        out[bad] = NO_READING
    return np.ascontiguousarray(out)


def decode(codes: Any) -> Any:
    """Saved codes back to float32 °C; NO_READING becomes NaN."""
    data = np.asarray(codes)
    out = data.astype(np.float32) / np.float32(SCALE) - np.float32(OFFSET_C)
    out[data == NO_READING] = np.nan
    return out


def stats(celsius: Any) -> Tuple[float, float, float]:
    """(min, max, mean) °C of the measured pixels, NaN when none were."""
    temps = np.asarray(celsius, dtype=np.float32)
    good = temps[np.isfinite(temps)]
    if not good.size:
        return float("nan"), float("nan"), float("nan")
    return float(good.min()), float(good.max()), float(good.mean())


def scale_codes(mode: str, low_c: float, high_c: float,
                frame_min_c: float, frame_max_c: float) -> Tuple[int, int]:
    """The codes at the two ends of the colour scale: the frame's own min
    and max (Auto), or the fixed low and high; never the same code."""
    if mode == SCALE_FIXED:
        lo, hi = sorted((float(low_c), float(high_c)))
    else:
        lo, hi = frame_min_c, frame_max_c
        if not (np.isfinite(lo) and np.isfinite(hi)):
            lo, hi = sorted((float(low_c), float(high_c)))
    lo_code, hi_code = to_code(lo), to_code(hi)
    if hi_code <= lo_code:
        hi_code = lo_code + 1
    return lo_code, hi_code


def colour(codes: Any, palette: str, lo_code: int, hi_code: int) -> Any:
    """uint16 codes as an RGB uint8 picture through `palette`, `lo_code`
    and `hi_code` the ends of the scale. A pixel with no reading is black."""
    data = np.asarray(codes)
    span = float(max(1, int(hi_code) - int(lo_code)))
    index = (data.astype(np.float32) - np.float32(lo_code)) * np.float32(
        255.0 / span)
    np.clip(index, 0, 255, out=index)
    picture = lut(palette)[index.astype(np.uint8)]
    picture[data == NO_READING] = 0
    return np.ascontiguousarray(picture)


def view_stage(image: Any, meta: Optional[Mapping[str, Any]]) -> Any:
    """council_core.live_display's view stage: an Optris frame (its meta
    says VIEW_KEY) in colour; anything else None (shown as it is)."""
    if not meta:
        return None
    view = meta.get(VIEW_KEY)
    if not isinstance(view, (tuple, list)) or len(view) != 3:
        return None
    data = np.asarray(image)
    if data.dtype != np.uint16 or data.ndim != 2:
        return None
    palette, lo_code, hi_code = view
    return colour(data, str(palette), int(lo_code), int(hi_code))


# ======================================================================
# The SDK (optris-sdk on PyPI, import optris_sdk; in requirements.txt)
# ======================================================================
def import_sdk() -> Any:
    """Optris's SDK module, optris_sdk (ImportError when it is missing)."""
    import optris_sdk

    return optris_sdk


def enumeration_options(network: bool) -> Any:
    """The SDK's enumeration options with the local network searched too
    (a broadcast, about 3 s), or None for USB alone."""
    if not network:
        return None
    from optris_sdk.discovery import EnumerationOptions

    return EnumerationOptions(include_network=True)
