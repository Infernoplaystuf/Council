"""
council_core.homography — a camera's homography from a dot grid, the
corrected picture to look at, the matrix kept with a build, and applying
it to the build's raw pictures later (Dream3D). For the Typhon plugin
typhon.homography (typhon_plugins/homography/, guide
docs/typhon_homography.md; Andy, 14 December 2026: "The viewer should show
the homography corrected image but saves the raw images. The homography
array should be kept and assigned to a build and then later applied to the
images in dream3d").

THE TARGET
A flat grid of dots, `rows` x `cols`, a known distance (`spacing`, mm)
between dot centres. The dot at the picture's top left is (0, 0), columns
run to the right and rows down, so the world's X and Y run as the
picture's do: world (mm) = (col * spacing, row * spacing). Other target
shapes may come later: each record says its `target`.

THE MATRIX AND ITS PIXELS
A homography maps one picture's pixels; the same camera saves pictures of
other sizes (another area, Typhon's Downsample, the camera's binning). So
a record holds:
  * "Homography Matrix": the calibration picture's pixels -> mm (the
    format typhon.event_analysis writes and reads, so an EVK4 recording can
    use the same file: council_core.event_analysis.load_calibration);
  * "Sensor Homography Matrix": unbinned sensor pixels -> mm, from which
    the matrix of any other picture of the camera is made (for_picture):
    sensor = scale * picture + offset on each axis, as
    council_core.reduce.sensor_position says it.

THE BUILD
The folder that holds a run's camera folders (one camera: its own save
folder). Each run writes `<build>/homography/<camera>_homography.json`,
holding the matrix for the pictures that run SAVES, never over an earlier
file: a changed matrix is a new file (`_2`, `_3` ...) and
`homography/index.csv` says which run used which (record_for_build).

APPLYING IT
`warp(image, H, grid)` is the one warp: the live window's picture, the
batch command (`python -m council_core.homography <build>`) and the
DREAM3D-NX filter (tools/dream3d/TyphonHomography) all call it, onto a
grid in mm (`OutputGrid`: origin, pixel size, width, height).

numpy and OpenCV only (no Qt). Without them the module still imports and
`missing()` says what to install.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

try:                                    # numpy and OpenCV: the plugin's needs
    import cv2
    import numpy as np
except ImportError:                     # pragma: no cover - said by the host
    cv2 = None                          # type: ignore[assignment]
    np = None                           # type: ignore[assignment]

#: The record's kind and the plugin that writes it.
CALIBRATION_TYPE = "dot_grid_planar_homography"
TARGET_DOT_GRID = "dot_grid"
DIRECTION = "image_pixels_to_world_mm"
#: The build's folder of homographies, and its list of which run used which.
BUILD_FOLDER = "homography"
INDEX_NAME = "index.csv"
INDEX_COLUMNS = ("written_utc", "run", "camera", "file", "rms_error_mm",
                 "picture_width", "picture_height")
#: Dot finding works on a copy at most this many pixels on its long side
#: (a 65 MP frame is found in well under a second); the centres are then
#: measured again on the full picture.
FIND_SIDE = 2400
#: The live window's corrected picture: at most this many pixels a side.
VIEW_SIDE = 1400
#: Pictures warped by the batch command / Dream3D: at most this many pixels.
MAX_OUTPUT_PIXELS = 400_000_000


def missing() -> List[str]:
    """What must be installed for this module to work."""
    out = []
    if np is None:
        out.append("numpy")
    if cv2 is None:
        out.append("opencv-python")
    return out


# ======================================================================
# Pictures to look at
# ======================================================================
def bits_of(fmt: Any) -> int:
    """The bits a pixel format uses ("Mono10" -> 10), 16 when not said."""
    text = str(fmt or "")
    digits = "".join(ch for ch in text if ch.isdigit())
    try:
        bits = int(digits) if digits else 16
    except ValueError:
        bits = 16
    return bits if 8 < bits <= 16 else 16


def to_gray8(image: Any, fmt: Any = None) -> Any:
    """A uint8 one-channel copy of a frame: 16-bit shifted down by the
    bits the format uses (Mono10 by 2), colour turned grey."""
    a = np.asarray(image)
    if a.dtype != np.uint8:
        if a.dtype == np.uint16:
            a = (a >> max(0, bits_of(fmt) - 8)).clip(0, 255).astype(np.uint8)
        else:
            top = float(np.nanmax(a)) if a.size else 1.0
            a = np.clip(a.astype(np.float32) * (255.0 / max(top, 1e-9)),
                        0, 255).astype(np.uint8)
    if a.ndim == 3:
        a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY if a.shape[2] == 3
                         else cv2.COLOR_BGRA2GRAY)
    return np.ascontiguousarray(a)


def to_display8(image: Any, fmt: Any = None) -> Any:
    """A uint8 copy for the screen; colour kept (BGR), grey stays grey."""
    a = np.asarray(image)
    if a.ndim == 3 and a.dtype == np.uint8:
        return np.ascontiguousarray(a[:, :, :3])
    if a.ndim == 3:
        chans = [to_gray8(a[:, :, i], fmt) for i in range(min(3, a.shape[2]))]
        return np.ascontiguousarray(np.dstack(chans))
    return to_gray8(a, fmt)


def shrink(image: Any, side: int) -> Tuple[Any, float]:
    """`image` scaled down (area averaging) so its long side is at most
    `side`, and the factor (picture pixels per small pixel, >= 1)."""
    size, real = shrunk_size(image.shape, side)
    if real <= 1.0:
        return image, 1.0
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA), real


def shrunk_size(shape: Sequence[int], side: int
                ) -> Tuple[Tuple[int, int], float]:
    """shrink's (width, height) and factor for a picture of `shape`."""
    h, w = int(shape[0]), int(shape[1])
    factor = max(1.0, max(h, w) / float(max(1, side)))
    if factor <= 1.0:
        return (w, h), 1.0
    size = (max(1, int(round(w / factor))), max(1, int(round(h / factor))))
    # the true factor per axis is w / size[0]; their mean
    return size, 0.5 * (w / size[0] + h / size[1])


# ======================================================================
# Finding the dots
# ======================================================================
def _detector(dark: bool, min_area: float, max_area: float) -> Any:
    p = cv2.SimpleBlobDetector_Params()
    p.filterByColor = True
    p.blobColor = 0 if dark else 255
    p.filterByArea = True
    p.minArea = float(max(4.0, min_area))
    p.maxArea = float(max(p.minArea + 1, max_area))
    p.filterByCircularity = False
    p.filterByConvexity = True
    p.minConvexity = 0.6
    p.filterByInertia = True
    p.minInertiaRatio = 0.25
    p.minThreshold = 10
    p.maxThreshold = 245
    p.thresholdStep = 10
    p.minDistBetweenBlobs = 3
    return cv2.SimpleBlobDetector_create(p)


def _ordered(points: Any, rows: int, cols: int) -> Any:
    """findCirclesGrid's centres as a rows x cols x 2 array whose (0, 0) is
    the dot at the picture's top left, columns running right, rows down."""
    g = np.asarray(points, np.float64).reshape(rows, cols, 2)
    # a square grid may come back transposed: rows must run down
    if rows == cols:
        along_row = g[0, -1] - g[0, 0]
        along_col = g[-1, 0] - g[0, 0]
        if abs(along_row[0]) < abs(along_row[1]) and \
                abs(along_col[1]) < abs(along_col[0]):
            g = g.transpose(1, 0, 2)
    if g[0, -1, 0] < g[0, 0, 0]:
        g = g[:, ::-1]
    if g[-1, 0, 1] < g[0, 0, 1]:
        g = g[::-1]
    return g


def _refine(gray: Any, centres: Any, pitch: float) -> Any:
    """Each centre measured again on the full picture: the centroid of the
    dot (Otsu inside a box a little over half the dot pitch) nearest the
    rough centre; the rough centre is kept where that fails."""
    h, w = gray.shape[:2]
    half = max(3, int(round(pitch * 0.42)))
    out = np.array(centres, np.float64, copy=True)
    flat = out.reshape(-1, 2)
    for i, (x, y) in enumerate(flat):
        x0, y0 = int(round(x)) - half, int(round(y)) - half
        x1, y1 = x0 + 2 * half + 1, y0 + 2 * half + 1
        if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
            continue
        box = gray[y0:y1, x0:x1]
        _, binary = cv2.threshold(box, 0, 255,
                                  cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        centre_value = binary[half, half]
        if centre_value == 0:          # a dark dot on a light ground
            binary = cv2.bitwise_not(binary)
        n, labels, stats, cents = cv2.connectedComponentsWithStats(binary, 8)
        if n < 2:
            continue
        label = labels[half, half]
        if label == 0:
            d = np.hypot(cents[1:, 0] - half, cents[1:, 1] - half)
            label = int(np.argmin(d)) + 1
        x_, y_, bw, bh, area = stats[label]
        if area < 4 or bw >= box.shape[1] - 1 or bh >= box.shape[0] - 1:
            continue                    # touches the box: not one dot
        mask = labels == label
        weights = box.astype(np.float64)
        if centre_value == 0:
            weights = 255.0 - weights
        weights = weights * mask
        total = weights.sum()
        if total <= 0:
            continue
        ys, xs = np.indices(box.shape)
        flat[i] = (x0 + float((xs * weights).sum() / total),
                   y0 + float((ys * weights).sum() / total))
    return out


def _dots_beyond(grid: Any, keypoints: Any) -> str:
    """The edge ("top", "left" ...) past which more dots of the same grid
    lie (half or more of the sites one step out have a blob), or "": the
    grid found is part of a bigger one, so its (0, 0) would be wrong."""
    if not keypoints:
        return ""
    rows, cols = grid.shape[:2]
    blobs = np.asarray([k.pt for k in keypoints], np.float64)
    cr, rr = np.meshgrid(np.arange(cols), np.arange(rows))
    world = np.dstack([cr, rr]).reshape(-1, 2).astype(np.float64)
    H, _mask = cv2.findHomography(world, grid.reshape(-1, 2), 0)
    if H is None:
        return ""
    step = float(np.median(np.hypot(*np.diff(grid, axis=1)
                                    .reshape(-1, 2).T)))
    edges = {"top": [(c, -1) for c in range(cols)],
             "bottom": [(c, rows) for c in range(cols)],
             "left": [(-1, r) for r in range(rows)],
             "right": [(cols, r) for r in range(rows)]}
    for name, sites in edges.items():
        pts = cv2.perspectiveTransform(
            np.asarray(sites, np.float64).reshape(-1, 1, 2), H).reshape(-1, 2)
        near = 0
        for p in pts:
            d = np.hypot(blobs[:, 0] - p[0], blobs[:, 1] - p[1])
            if d.min() <= 0.25 * step:
                near += 1
        if near * 2 >= len(sites):
            return name
    return ""


def find_grid(image: Any, rows: int, cols: int, *, fmt: Any = None,
              dots: str = "either") -> Any:
    """The centres of a rows x cols dot grid in `image` (any frame:
    16-bit and colour are made grey), as a rows x cols x 2 array of
    picture pixels, (0, 0) at the top left. `dots` is "dark", "light" or
    "either". Raises ValueError when the whole grid is not found."""
    rows, cols = int(rows), int(cols)
    if rows < 2 or cols < 2 or rows * cols < 4:
        raise ValueError("The grid needs at least 2 rows and 2 columns.")
    gray = to_gray8(image, fmt)
    small, factor = shrink(gray, FIND_SIDE)
    h, w = small.shape[:2]
    pitch = min(w / (cols + 0.5), h / (rows + 0.5))
    max_area = max(16.0, (pitch * 0.9) ** 2)
    kinds = {"dark": (True,), "light": (False,)}.get(dots, (True, False))
    flags = (cv2.CALIB_CB_SYMMETRIC_GRID,
             cv2.CALIB_CB_SYMMETRIC_GRID | cv2.CALIB_CB_CLUSTERING)
    for dark in kinds:
        detector = _detector(dark, 4.0, max_area)
        for flag in flags:
            for size in ((cols, rows), (rows, cols)):
                try:
                    found, centres = cv2.findCirclesGrid(
                        small, size, flags=flag, blobDetector=detector)
                except cv2.error:
                    continue
                if not found or centres is None:
                    continue
                r, c = size[1], size[0]
                grid = _ordered(centres.reshape(-1, 2), r, c)
                if (r, c) != (rows, cols):
                    grid = grid.transpose(1, 0, 2)
                    grid = _ordered(grid.reshape(-1, 2), rows, cols)
                beyond = _dots_beyond(grid, detector.detect(small))
                if beyond:
                    raise ValueError(
                        f"A {rows} x {cols} grid was found, but there are "
                        f"more dots past its {beyond} edge: set the rows and "
                        f"columns to the whole grid's.")
                grid = grid * factor + (factor - 1.0) / 2.0
                step = np.median(np.hypot(*np.diff(grid, axis=1)
                                          .reshape(-1, 2).T))
                return _refine(gray, grid, float(step))
    raise ValueError(f"No {rows} x {cols} dot grid was found. Check the rows "
                     f"and columns, that every dot is in the picture and in "
                     f"focus, or click the four corner dots instead.")


def candidates(image: Any, fmt: Any = None) -> Any:
    """Every dot-like blob of a picture (picture pixels, N x 2): for
    matching the rest of a grid to four clicked corners."""
    gray = to_gray8(image, fmt)
    small, factor = shrink(gray, FIND_SIDE)
    found = []
    for dark in (True, False):
        for k in _detector(dark, 4.0, small.size / 50.0).detect(small):
            found.append(k.pt)
    if not found:
        return np.empty((0, 2), np.float64)
    pts = np.asarray(found, np.float64) * factor + (factor - 1.0) / 2.0
    return pts


def grid_from_corners(image: Any, corners: Sequence[Tuple[float, float]],
                      rows: int, cols: int, *, fmt: Any = None) -> Any:
    """The grid from four clicked corner dots — top left (0, 0), top right
    (0, cols-1), bottom right, bottom left — when the grid is not found by
    itself (dots hidden, glare): each other dot is the blob nearest where
    the corners put it, measured again on the full picture. Dots with no
    blob near are NaN (left out of the fit)."""
    rows, cols = int(rows), int(cols)
    if len(corners) != 4:
        raise ValueError("Click the four corner dots.")
    img = np.asarray(corners, np.float64).reshape(4, 2)
    world = np.array([[0, 0], [cols - 1, 0], [cols - 1, rows - 1],
                      [0, rows - 1]], np.float64)
    H = cv2.getPerspectiveTransform(world.astype(np.float32),
                                    img.astype(np.float32))
    cr, rr = np.meshgrid(np.arange(cols), np.arange(rows))
    sites = np.dstack([cr, rr]).reshape(-1, 1, 2).astype(np.float64)
    guess = cv2.perspectiveTransform(sites, H).reshape(rows, cols, 2)
    step = float(np.median(np.hypot(*np.diff(guess, axis=1)
                                    .reshape(-1, 2).T))) if cols > 1 else 20.0
    blobs = candidates(image, fmt)
    grid = np.full((rows, cols, 2), np.nan)
    for r in range(rows):
        for c in range(cols):
            p = guess[r, c]
            if len(blobs):
                d = np.hypot(blobs[:, 0] - p[0], blobs[:, 1] - p[1])
                i = int(np.argmin(d))
                if d[i] <= 0.35 * step:
                    grid[r, c] = blobs[i]
    for k, (r, c) in enumerate(((0, 0), (0, cols - 1), (rows - 1, cols - 1),
                                (rows - 1, 0))):
        if not np.isfinite(grid[r, c]).all():
            grid[r, c] = img[k]
    good = np.isfinite(grid).all(axis=2)
    refined = _refine(to_gray8(image, fmt), np.where(good[..., None], grid, 0),
                      step)
    refined[~good] = np.nan
    return refined


# ======================================================================
# Fitting
# ======================================================================
def fit(grid: Any, spacing: float) -> Dict[str, Any]:
    """The homography of picture pixels -> mm from a rows x cols x 2 grid
    of centres (NaN rows left out), with its errors in mm."""
    spacing = float(spacing)
    if not (math.isfinite(spacing) and spacing > 0):
        raise ValueError("The dot spacing must be a positive number of mm.")
    g = np.asarray(grid, np.float64)
    rows, cols = g.shape[:2]
    cr, rr = np.meshgrid(np.arange(cols), np.arange(rows))
    world = np.dstack([cr * spacing, rr * spacing]).reshape(-1, 2)
    img = g.reshape(-1, 2)
    keep = np.isfinite(img).all(axis=1)
    img, world = img[keep], world[keep]
    if len(img) < 4:
        raise ValueError("At least four dots are needed for a homography.")
    if np.linalg.matrix_rank(world - world.mean(0)) < 2:
        raise ValueError("The dots must span two directions.")
    H, mask = cv2.findHomography(img, world, cv2.RANSAC, spacing * 0.25)
    if H is None or not np.isfinite(H).all() or abs(np.linalg.det(H)) < 1e-14:
        raise ValueError("The homography fit failed or is degenerate.")
    H = H / H[2, 2]
    got = cv2.perspectiveTransform(img.reshape(-1, 1, 2), H).reshape(-1, 2)
    err = np.hypot(*(got - world).T)
    inliers = int(mask.sum()) if mask is not None else len(img)
    return {"H": H, "inverse": np.linalg.inv(H),
            "rms": float(np.sqrt(np.mean(err ** 2))),
            "max_error": float(err.max()), "points": int(len(img)),
            "inliers": inliers, "rows": int(rows), "cols": int(cols),
            "spacing": spacing}


def mm_per_pixel(H: Any, x: float, y: float) -> float:
    """The size, in mm, of one picture pixel at (x, y) (mean of its two
    sides)."""
    p = cv2.perspectiveTransform(np.array([[[x, y], [x + 1, y], [x, y + 1]]],
                                          np.float64), np.asarray(H))[0]
    return float(0.5 * (np.hypot(*(p[1] - p[0])) + np.hypot(*(p[2] - p[0]))))


# ======================================================================
# Picture pixels and sensor pixels
# ======================================================================
@dataclass(frozen=True)
class Geometry:
    """How a picture's pixels lie on the sensor: the camera's area origin
    (camera pixels), the camera's binning, and Typhon's Downsample factor
    (the saved picture averaged in blocks): sensor = scale * picture +
    offset (council_core.reduce.sensor_position)."""
    area_x: float = 0.0
    area_y: float = 0.0
    binning: int = 1
    reduce: int = 1

    def matrix(self) -> Any:
        """3x3: picture pixel -> unbinned sensor pixel."""
        b, f = max(1, int(self.binning)), max(1, int(self.reduce))
        scale = float(f * b)

        def offset(area: float) -> float:
            return ((f - 1) / 2.0 + float(area)) * b + (b - 1) / 2.0
        return np.array([[scale, 0.0, offset(self.area_x)],
                         [0.0, scale, offset(self.area_y)],
                         [0.0, 0.0, 1.0]])

    def as_dict(self) -> Dict[str, Any]:
        return {"area_x": self.area_x, "area_y": self.area_y,
                "binning": int(self.binning), "reduce": int(self.reduce)}


def geometry_of_frame(meta: Mapping[str, Any]) -> Geometry:
    """A LIVE frame's geometry: full size (Typhon's Downsample is done when
    saving), the area from meta["aoi"], the camera's binning when
    Downsample is done by it."""
    meta = dict(meta or {})
    aoi = meta.get("aoi") or (0, 0, 0, 0)
    x, y = (float(v) for v in tuple(aoi)[:2])
    binning = 1
    if str(meta.get("downsample_method", "")) == "camera_binning_average":
        binning = max(1, int(meta.get("downsample", 1) or 1))
    return Geometry(x, y, binning, 1)


def geometry_of_run(area: Sequence[float], downsample: int,
                    method: str) -> Geometry:
    """The geometry of the pictures a run SAVES (a RunCamera's area,
    downsample and downsample_method)."""
    x, y = (float(v) for v in tuple(area or (0, 0))[:2])
    d = max(1, int(downsample or 1))
    if method == "camera_binning_average":
        return Geometry(x, y, d, 1)
    if method == "typhon_block_mean":
        return Geometry(x, y, 1, d)
    return Geometry(x, y, 1, 1)


def sensor_matrix(H_picture: Any, picture: Geometry) -> Any:
    """Sensor pixels -> mm, from a picture's matrix and its geometry."""
    S = np.linalg.inv(picture.matrix())
    M = np.asarray(H_picture, np.float64) @ S
    return M / M[2, 2]


def for_picture(H_sensor: Any, picture: Geometry) -> Any:
    """The matrix of another picture of the same camera: its pixels -> mm."""
    M = np.asarray(H_sensor, np.float64) @ picture.matrix()
    return M / M[2, 2]


# ======================================================================
# The record (the JSON)
# ======================================================================
def record(result: Mapping[str, Any], *, width: int, height: int,
           geometry: Geometry, camera: str = "", camera_info: Any = None,
           source: str = "", grid: Any = None, method: str = "found",
           dot_diameter_mm: Optional[float] = None) -> Dict[str, Any]:
    """The calibration JSON: the event-analysis format (so either plugin
    reads it) plus the sensor matrix and how the picture lay on the
    sensor."""
    H = np.asarray(result["H"], np.float64)
    rows, cols, spacing = result["rows"], result["cols"], result["spacing"]
    info: Dict[str, Any] = {}
    for key in ("label", "model", "serial", "backend", "key"):
        value = getattr(camera_info, key, None) if camera_info is not None \
            else None
        if value not in (None, ""):
            info[key] = str(value)
    cx, cy = width / 2.0, height / 2.0
    out: Dict[str, Any] = {
        "calibration_type": CALIBRATION_TYPE,
        "target": TARGET_DOT_GRID,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "typhon_plugin": "typhon.homography",
        "camera": camera, "camera_info": info,
        "source_picture": os.path.basename(str(source or "")),
        "how_found": method,
        "image_width": int(width), "image_height": int(height),
        "grid_rows": int(rows), "grid_columns": int(cols),
        "dot_spacing_mm": float(spacing),
        "grid_width_mm": (cols - 1) * float(spacing),
        "grid_height_mm": (rows - 1) * float(spacing),
        "coordinate_units": "mm",
        "homography_direction": DIRECTION,
        "world_origin": "centre of the top-left dot; X right, Y down",
        "Homography Matrix": H.tolist(),
        "Inverse Homography Matrix": np.linalg.inv(H).tolist(),
        "picture_geometry": geometry.as_dict(),
        "Sensor Homography Matrix": sensor_matrix(H, geometry).tolist(),
        "mm_per_pixel_at_centre": mm_per_pixel(H, cx, cy),
        "rms_error_mm": float(result["rms"]),
        "max_error_mm": float(result["max_error"]),
        "points_used": int(result["points"]),
        "ransac_inliers": int(result["inliers"]),
        "notes": ("Valid while the camera, lens and target plane stay as "
                  "they were. Lens distortion is not corrected."),
    }
    if dot_diameter_mm:
        out["dot_diameter_mm"] = float(dot_diameter_mm)
    if grid is not None:
        g = np.asarray(grid, np.float64)
        out["observations"] = [
            {"row": int(r), "col": int(c), "x": float(g[r, c, 0]),
             "y": float(g[r, c, 1])}
            for r in range(g.shape[0]) for c in range(g.shape[1])
            if np.isfinite(g[r, c]).all()]
    return out


def check(data: Mapping[str, Any]) -> Any:
    """The record's picture matrix, checked; ValueError when it is not a
    pixels -> mm homography."""
    H = np.asarray(data.get("Homography Matrix"), np.float64)
    if H.shape != (3, 3) or not np.isfinite(H).all() or \
            abs(np.linalg.det(H)) < 1e-14:
        raise ValueError("Not a valid homography matrix.")
    if data.get("homography_direction", DIRECTION) != DIRECTION:
        raise ValueError("Expected a pixels-to-mm homography.")
    return H


def sensor_of(data: Mapping[str, Any]) -> Any:
    """The record's sensor matrix (made from its picture matrix and
    geometry when an older record has none; an event-analysis record is
    taken as full-sensor pixels)."""
    if data.get("Sensor Homography Matrix") is not None:
        M = np.asarray(data["Sensor Homography Matrix"], np.float64)
        if M.shape == (3, 3) and np.isfinite(M).all():
            return M
    g = dict(data.get("picture_geometry") or {})
    return sensor_matrix(check(data), Geometry(
        float(g.get("area_x", 0)), float(g.get("area_y", 0)),
        int(g.get("binning", 1)), int(g.get("reduce", 1))))


def load(path: Any) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    check(data)
    return data


def _write_new(path: Path, data: bytes) -> Path:
    """`data` at `path`, or at `<stem>_2<ext>`, `_3` ... when it exists:
    never over a file. Written under a temporary name, then linked in."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        target = path if n == 1 else path.with_name(
            f"{path.stem}_{n}{path.suffix}")
        try:
            handle = open(target, "xb")
        except FileExistsError:
            n += 1
            continue
        try:
            with handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            try:
                os.remove(target)
            except OSError:
                pass
            raise
        return target


def save(path: Any, data: Mapping[str, Any]) -> Path:
    """The record as JSON at `path` (a free name beside it if taken)."""
    return _write_new(Path(path), json.dumps(data, indent=2).encode("utf-8"))


# ======================================================================
# The build
# ======================================================================
def build_folder(folders: Iterable[Any]) -> Optional[Path]:
    """The build of a run: the folder holding its camera folders (one
    camera: that camera's own folder)."""
    paths = [Path(f) for f in folders if f]
    if not paths:
        return None
    if len(paths) == 1:
        return paths[0]
    common = Path(os.path.commonpath([str(p) for p in paths]))
    return common


def _same_matrix(a: Any, b: Any) -> bool:
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    if a.shape != b.shape:
        return False
    a, b = a / a[2, 2], b / b[2, 2]
    return bool(np.allclose(a, b, rtol=1e-9, atol=1e-12))


def record_for_build(build: Any, camera: str, calibration: Mapping[str, Any],
                     saved: Geometry, *, run: str, width: int = 0,
                     height: int = 0) -> Path:
    """Keep the camera's homography with the build: the record with its
    "Homography Matrix" made for the pictures this run SAVES (`saved`, and
    their size), in `<build>/homography/<camera>_homography.json`. The same
    matrix as the newest file of that camera is not written again; a
    different one is a new file. A row of index.csv says which file the run
    used. Returns the file the run uses."""
    folder = Path(build) / BUILD_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    H_sensor = sensor_of(calibration)
    H_saved = for_picture(H_sensor, saved)
    data = dict(calibration)
    data["calibration_picture"] = {
        "Homography Matrix": calibration.get("Homography Matrix"),
        "image_width": calibration.get("image_width"),
        "image_height": calibration.get("image_height"),
        "picture_geometry": calibration.get("picture_geometry")}
    data["Homography Matrix"] = H_saved.tolist()
    data["Inverse Homography Matrix"] = np.linalg.inv(H_saved).tolist()
    data["Sensor Homography Matrix"] = H_sensor.tolist()
    data["picture_geometry"] = saved.as_dict()
    data["image_width"] = int(width) if width else None
    data["image_height"] = int(height) if height else None
    data["applies_to"] = ("the raw pictures this camera saves into this "
                          "build (picture pixels -> mm)")
    stem = f"{_safe(camera) or 'camera'}_homography"
    newest = newest_for(build, camera)
    used: Optional[Path] = None
    if newest is not None:
        try:
            old = load(newest)
            if _same_matrix(old["Homography Matrix"], H_saved) and \
                    _same_matrix(sensor_of(old), H_sensor):
                used = newest
        except (OSError, ValueError, KeyError):
            used = None
    if used is None:
        used = save(folder / f"{stem}.json", data)
    _index_row(folder, run=run, camera=camera, file=used.name,
               rms=calibration.get("rms_error_mm"), width=width,
               height=height)
    return used


def _safe(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_"
                   for ch in str(text)).strip("._")


def _index_row(folder: Path, **row: Any) -> None:
    path = folder / INDEX_NAME
    new = not path.exists()
    buf = io.StringIO()
    writer = csv.writer(buf)
    if new:
        writer.writerow(INDEX_COLUMNS)
    writer.writerow([datetime.now(timezone.utc).isoformat(), row["run"],
                     row["camera"], row["file"],
                     "" if row["rms"] is None else row["rms"],
                     row["width"] or "", row["height"] or ""])
    with open(path, "a", encoding="utf-8", newline="") as handle:
        handle.write(buf.getvalue())


def build_index(build: Any) -> List[Dict[str, str]]:
    """The rows of `<build>/homography/index.csv` (oldest first)."""
    path = Path(build) / BUILD_FOLDER / INDEX_NAME
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def newest_for(build: Any, camera: str) -> Optional[Path]:
    """The file the build's newest run of `camera` used (index.csv), else
    the newest `<camera>_homography*.json` there."""
    folder = Path(build) / BUILD_FOLDER
    for row in reversed(build_index(build)):
        if row.get("camera") == camera and (folder / row.get("file", "")
                                            ).is_file():
            return folder / row["file"]
    stem = f"{_safe(camera) or 'camera'}_homography"
    found = sorted(folder.glob(f"{stem}*.json"),
                   key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
    return found[-1] if found else None


# ======================================================================
# Warping
# ======================================================================
@dataclass(frozen=True)
class OutputGrid:
    """The corrected picture's grid: its top-left pixel CENTRE in mm, the
    size of a pixel in mm, and its width and height in pixels."""
    x0: float
    y0: float
    pixel_mm: float
    width: int
    height: int

    def matrix(self) -> Any:
        """3x3: mm -> output pixel."""
        k = 1.0 / self.pixel_mm
        return np.array([[k, 0.0, -self.x0 * k], [0.0, k, -self.y0 * k],
                         [0.0, 0.0, 1.0]])

    def as_dict(self) -> Dict[str, Any]:
        return {"origin_mm": [self.x0, self.y0], "pixel_mm": self.pixel_mm,
                "width": self.width, "height": self.height}


def picture_bounds(H: Any, width: int, height: int) -> Tuple[float, float,
                                                             float, float]:
    """The mm box (x0, y0, x1, y1) the whole picture maps onto; refused
    (ValueError) when a corner lies beyond the horizon."""
    corners = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1],
                        [0, height - 1]], np.float64)
    hom = np.c_[corners, np.ones(4)] @ np.asarray(H, np.float64).T
    if (hom[:, 2] <= 0).any() or (hom[:, 2] / hom[:, 2].max() < 1e-3).any():
        raise ValueError("Part of the picture lies beyond the target "
                         "plane's horizon.")
    pts = hom[:, :2] / hom[:, 2:3]
    return (float(pts[:, 0].min()), float(pts[:, 1].min()),
            float(pts[:, 0].max()), float(pts[:, 1].max()))


def output_grid(H: Any, width: int, height: int, *,
                pixel_mm: Optional[float] = None,
                region: Optional[Sequence[float]] = None,
                max_side: Optional[int] = None,
                fallback: Optional[Sequence[float]] = None) -> OutputGrid:
    """The grid a picture is warped onto: `region` (x0, y0, x1, y1 mm) or
    the whole picture's box (`fallback`, e.g. the target with a margin,
    when the picture reaches the horizon); pixels of `pixel_mm` (default:
    the picture's own size at its centre, so no detail is lost), made
    larger when `max_side` asks."""
    if region is None:
        try:
            region = picture_bounds(H, width, height)
        except ValueError:
            if fallback is None:
                raise
            region = tuple(fallback)
    x0, y0, x1, y1 = (float(v) for v in region)
    if not (x1 > x0 and y1 > y0):
        raise ValueError("The region is empty.")
    px = float(pixel_mm) if pixel_mm else \
        mm_per_pixel(H, width / 2.0, height / 2.0)
    if not (math.isfinite(px) and px > 0):
        raise ValueError("The pixel size must be a positive number of mm.")
    if max_side:
        px = max(px, max(x1 - x0, y1 - y0) / float(max_side))
    w = int(math.floor((x1 - x0) / px)) + 1
    h = int(math.floor((y1 - y0) / px)) + 1
    if w * h > MAX_OUTPUT_PIXELS:
        raise ValueError(f"The corrected picture would be {w} x {h} pixels; "
                         f"choose a larger pixel size or a smaller region.")
    return OutputGrid(x0, y0, px, w, h)


def warp(image: Any, H: Any, grid: OutputGrid, *,
         interpolation: Optional[int] = None, fill: float = 0) -> Any:
    """`image` (its pixels -> mm by `H`) resampled onto `grid`: the
    corrected picture, same dtype and channels as `image`."""
    M = grid.matrix() @ np.asarray(H, np.float64)
    flag = cv2.INTER_LINEAR if interpolation is None else interpolation
    a = np.asarray(image)
    return cv2.warpPerspective(a, M, (grid.width, grid.height), flags=flag,
                               borderMode=cv2.BORDER_CONSTANT,
                               borderValue=fill)


def target_box(data: Mapping[str, Any], margin: float = 0.5
               ) -> Tuple[float, float, float, float]:
    """The target's own box in mm, `margin` of its size added each side."""
    w = float(data.get("grid_width_mm") or 0)
    h = float(data.get("grid_height_mm") or 0)
    return (-margin * w, -margin * h, w * (1 + margin), h * (1 + margin))


def view_picture(image: Any, H: Any, *, fmt: Any = None,
                 side: int = VIEW_SIDE, region: Any = None,
                 fallback: Any = None) -> Tuple[Any, OutputGrid]:
    """The live window's corrected picture: the frame shrunk to about twice
    the window's size first (a 65 MP frame is never warped whole), then
    warped onto at most `side` pixels a side. uint8, grey or BGR."""
    shown = to_display8(image, fmt)
    h, w = shown.shape[:2]
    small, f = shrink(shown, side * 2)
    # small pixel -> picture pixel
    S = np.array([[f, 0.0, (f - 1) / 2.0], [0.0, f, (f - 1) / 2.0],
                  [0.0, 0.0, 1.0]])
    H_small = np.asarray(H, np.float64) @ S
    grid = output_grid(np.asarray(H, np.float64), w, h, region=region,
                       max_side=side, fallback=fallback)
    return warp(small, H_small, grid), grid


def overlay(image: Any, grid: Any, fmt: Any = None, side: int = VIEW_SIDE
            ) -> Any:
    """The calibration picture, shrunk, with the found dots marked (green,
    (0, 0) in red): what the window shows after Find."""
    shown = to_display8(image, fmt)
    if shown.ndim == 2:
        shown = cv2.cvtColor(shown, cv2.COLOR_GRAY2BGR)
    small, f = shrink(shown, side)
    small = np.ascontiguousarray(small)
    g = np.asarray(grid, np.float64)
    r = max(2, int(round(min(small.shape[:2]) / 150)))
    for row in range(g.shape[0]):
        for col in range(g.shape[1]):
            if not np.isfinite(g[row, col]).all():
                continue
            x, y = (g[row, col] - (f - 1) / 2.0) / f
            colour = (0, 0, 255) if (row, col) == (0, 0) else (0, 200, 0)
            cv2.circle(small, (int(round(x)), int(round(y))), r, colour, 2)
    return small


# ======================================================================
# The batch command: a build's raw pictures, corrected copies beside them
# ======================================================================
PICTURE_EXT = {".png", ".tif", ".tiff", ".bmp", ".jpg", ".jpeg"}


def read_picture(path: Any) -> Any:
    data = np.fromfile(str(path), np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"Cannot read {path}")
    return image


def write_picture(path: Path, image: Any) -> Path:
    ok, buf = cv2.imencode(path.suffix or ".tif", image)
    if not ok:
        raise ValueError(f"Cannot write {path}")
    return _write_new(path, buf.tobytes())


def apply_to_folder(pictures: Any, calibration: Any, out: Any = None, *,
                    pixel_mm: Optional[float] = None,
                    region: Optional[Sequence[float]] = None,
                    log: Any = print) -> Dict[str, Any]:
    """Every picture in `pictures` corrected by the build's record
    `calibration` (a path or a dict) into `out` (default:
    `<pictures>_corrected`), as 16-bit-safe TIFF, never over a file. One
    grid for all, written to `<out>/grid.json` with what Dream3D's
    "Set Origin & Spacing" (or an image-stack import) needs."""
    data = load(calibration) if not isinstance(calibration, Mapping) \
        else dict(calibration)
    H = check(data)
    src = Path(pictures)
    files = sorted(p for p in src.iterdir()
                   if p.suffix.lower() in PICTURE_EXT and p.is_file())
    if not files:
        raise ValueError(f"No pictures in {src}")
    first = read_picture(files[0])
    h, w = first.shape[:2]
    if data.get("image_width") and (int(data["image_width"]),
                                    int(data["image_height"])) != (w, h):
        raise ValueError(
            f"The pictures are {w} x {h} but the homography was made for "
            f"{data['image_width']} x {data['image_height']}: use the file "
            f"the build's run wrote (homography/index.csv).")
    grid = output_grid(H, w, h, pixel_mm=pixel_mm, region=region,
                       fallback=target_box(data))
    dest = Path(out) if out else src.with_name(src.name + "_corrected")
    dest.mkdir(parents=True, exist_ok=True)
    done = 0
    for path in files:
        image = first if path == files[0] else read_picture(path)
        fixed = warp(image, H, grid)
        write_picture(dest / (path.stem + ".tif"), fixed)
        done += 1
        if log and done % 50 == 0:
            log(f"{done} of {len(files)} corrected")
    info = {"source": str(src), "calibration": data.get("created_utc"),
            "pictures": done, **grid.as_dict(),
            "dream3d": {"origin": [grid.x0, grid.y0, 0.0],
                        "spacing": [grid.pixel_mm, grid.pixel_mm, 1.0],
                        "units": "mm"}}
    save(dest / "grid.json", info)
    if log:
        log(f"{done} pictures corrected into {dest} "
            f"({grid.width} x {grid.height} px, {grid.pixel_mm:.5g} mm/px)")
    return info


def main(argv: Optional[Sequence[str]] = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(
        prog="python -m council_core.homography",
        description="Correct a camera folder's raw pictures with the "
                    "homography its build keeps (Typhon's Basler "
                    "homography plugin). Writes TIFF copies; the raw "
                    "pictures are never changed.")
    ap.add_argument("pictures", help="the camera's folder of raw pictures")
    ap.add_argument("--homography", help="the JSON to use (default: the "
                    "newest for the camera in <build>/homography)")
    ap.add_argument("--build", help="the build folder (default: the "
                    "folder above the pictures, then the pictures' own)")
    ap.add_argument("--camera", help="the camera's name in the build "
                    "(default: the folder's name)")
    ap.add_argument("--out", help="where the corrected copies go")
    ap.add_argument("--pixel-mm", type=float, help="output pixel size, mm")
    args = ap.parse_args(argv)
    pictures = Path(args.pictures)
    path = Path(args.homography) if args.homography else None
    if path is None:
        camera = args.camera or pictures.name
        for build in ([Path(args.build)] if args.build else
                      [pictures.parent, pictures]):
            path = newest_for(build, camera)
            if path is None:
                # a one-camera build: the only camera file there
                folder = build / BUILD_FOLDER
                found = sorted(folder.glob("*_homography*.json")) \
                    if folder.is_dir() else []
                path = found[-1] if len(found) == 1 else None
            if path is not None:
                break
    if path is None:
        print("No homography found: give --homography.")
        return 2
    apply_to_folder(pictures, path, args.out, pixel_mm=args.pixel_mm)
    return 0


if __name__ == "__main__":                              # pragma: no cover
    raise SystemExit(main())
