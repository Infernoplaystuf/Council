"""
council_core.layer_defects — the working parts of the Typhon plugin
typhon.layer_defects (typhon_plugins/layer_defects/, reached through
typhon_plugin_api.builtin.layer_defects(): a built-in plugin's folder
imports only the standard library and the plugin API). None of it Qt or
napari: the defect classes, the annotation store (one small mask picture
per layer picture), linked cameras and the build plate they share, the
warps between a camera's pixels and the plate, which pictures belong to
one layer, and the results of Find defects.

numpy, scipy and Pillow only, so the napari process
(council_core/layer_defects_napari.py) and the worker process
(council_core/layer_defects_worker.py) import it as they are.

THE STORE (the plugin's data folder in the project, data_dir())
    classes.json                 the classes, shared by every set
    links.json                   linked camera groups
    sets/<set>/index.json        mask name -> picture, camera, run, frame
    sets/<set>/masks/<name>.png  8-bit: 0 = not painted, else the class
    models/<name>/model.npz      what Train learnt (no pickle)
    models/<name>/about.json
The pictures themselves are never copied, moved or written.

A MASK'S NAME
"<camera>__<picture stem>__<8 hex of the picture's full path>": the same
picture always has the same mask, and two folders' "frame_000001.png" never
share one.

LAYERS
A picture's layer is its run and frame number from the name Typhon gives
every frame ("<run>_frame_<n>"), else its file name without extension.
Linked cameras' pictures of one layer are the pictures with the same run
and frame number in the cameras' folders side by side
(`<folder>/<run>/<camera>/`, Typhon's several-camera layout).

THE PLATE (linked cameras)
Each camera's homography (typhon.homography: `<build>/homography/
<camera>_homography*.json`, "Homography Matrix": the saved picture's
pixels -> mm on the build plate) puts the cameras on one grid in mm. Paint
on that grid lands on every linked camera; `to_camera` takes it back to a
camera's own pixels (nearest, no blending). Exact on the plate plane only.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, \
    Tuple

import numpy as np

#: Picture files the plugin reads.
PICTURE_SUFFIXES = (".png", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp")
#: A frame Typhon saved: its run and frame number (council_core.datasets).
FRAME_RE = re.compile(r"^(\d{8}_\d{6}(?:_\d+)?)_frame_(\d+)", re.IGNORECASE)
#: In a camera's own paint layer of the linked view: "not on this camera".
NOT_HERE = 255
#: The most classes (mask values 1 ... MAX_CLASSES; 255 is NOT_HERE).
MAX_CLASSES = 60
#: The plate grid's longest side in pixels, unless asked otherwise.
PLATE_SIDE = 4096
#: Rows warped at once (keeps a 65 MP picture's warp in memory).
WARP_ROWS = 512
DEFAULT_SET = "main"
HOMOGRAPHY_FOLDER = "homography"
RESULTS_PREFIX = "layer_defects_"
CSV_NAME = "defects.csv"
#: The start of each line the worker prints for Typhon.
WORKER_MARK = "\x1eLD "
CSV_FIELDS = ("picture", "camera", "run", "frame", "class_index", "class",
              "defect", "pixels", "percent", "model", "when")

#: The starting classes: Peregrine's kinds of layer anomaly (ORNL, Scime et
#: al. 2020), edited freely in the window. The first two are not defects:
#: paint some of them too, or the model has only defects to choose from.
DEFAULT_CLASSES: Tuple[Tuple[str, str, bool], ...] = (
    ("Powder", "#3b6fb6", False),
    ("Part", "#9e9e9e", False),
    ("Recoater streaking", "#e6194b", True),
    ("Recoater hopping", "#f58231", True),
    ("Incomplete spreading", "#ffe119", True),
    ("Super-elevation", "#911eb4", True),
    ("Spatter", "#46f0f0", True),
    ("Debris", "#f032e6", True),
    ("Soot", "#3cb44b", True),
    ("Porosity", "#bcf60c", True),
    ("Swelling", "#fabebe", True),
)


class DefectsError(RuntimeError):
    """Something the plugin could not do; the text says why, in words."""


# ======================================================================
# Small helpers
# ======================================================================
def safe(text: Any) -> str:
    """A name usable as a file name (typhon.homography's own rule)."""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_"
                   for ch in str(text)).strip("._")


def atomic_bytes(path: Path, data: bytes) -> None:
    """`data` into `path` through a temporary file beside it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                               dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: Path, doc: Any) -> None:
    atomic_bytes(Path(path), json.dumps(doc, indent=2).encode("utf-8"))


def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def check_name(name: Any, what: str = "name") -> str:
    text = str(name or "").strip()
    if not text:
        raise DefectsError(f"type a {what}")
    if not re.match(r"^[A-Za-z0-9_\- .]+$", text) or text.startswith("."):
        raise DefectsError(f"use letters, digits, spaces, dots, dashes and "
                           f"underscores in the {what}")
    if len(text) > 64:
        raise DefectsError(f"the {what} is longer than 64 characters")
    return text


# ======================================================================
# Classes
# ======================================================================
@dataclass
class DefectClass:
    index: int
    name: str
    colour: str
    defect: bool = True

    def as_dict(self) -> Dict[str, Any]:
        return {"index": self.index, "name": self.name,
                "colour": self.colour, "defect": self.defect}


def default_classes() -> List[DefectClass]:
    return [DefectClass(i + 1, n, c, d)
            for i, (n, c, d) in enumerate(DEFAULT_CLASSES)]


def classes_from(doc: Any) -> List[DefectClass]:
    out: List[DefectClass] = []
    seen = set()
    for item in list((doc or {}).get("classes", []) if isinstance(doc, dict)
                     else doc or []):
        try:
            c = DefectClass(int(item["index"]), str(item["name"]),
                            str(item.get("colour", "#ff0000")),
                            bool(item.get("defect", True)))
        except (KeyError, TypeError, ValueError):
            continue
        if 1 <= c.index <= MAX_CLASSES and c.index not in seen:
            seen.add(c.index)
            out.append(c)
    return sorted(out, key=lambda c: c.index)


def hex_rgb(colour: str) -> Tuple[int, int, int]:
    text = str(colour).lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except (ValueError, IndexError):
        return (255, 0, 0)


# ======================================================================
# Pictures
# ======================================================================
def is_picture(path: Any) -> bool:
    return Path(str(path)).suffix.lower() in PICTURE_SUFFIXES


def read_picture(path: Any) -> np.ndarray:
    """A picture as a 2-D array of its own type (uint8 or uint16): colour
    made grey. Raises DefectsError when it cannot be read."""
    from PIL import Image

    try:
        with Image.open(str(path)) as im:
            if im.mode in ("RGB", "RGBA", "P", "LA", "CMYK", "YCbCr"):
                im = im.convert("L")
            arr = np.asarray(im)
    except Exception as exc:                              # noqa: BLE001
        raise DefectsError(f"could not read {Path(str(path)).name}: {exc}")
    if arr.ndim == 3:
        arr = arr[..., :3].mean(axis=2).astype(np.uint8)
    if arr.dtype == np.int32 or arr.dtype == np.uint32:
        arr = np.clip(arr, 0, 65535).astype(np.uint16)
    elif arr.dtype == bool:
        arr = arr.astype(np.uint8) * 255
    elif arr.dtype.kind == "f":
        top = float(np.nanmax(arr)) if arr.size else 1.0
        arr = np.clip(arr / (top or 1.0) * 65535.0, 0, 65535).astype(
            np.uint16)
    return arr


def unit(picture: np.ndarray) -> np.ndarray:
    """0 ... 1 float32 by the picture's type (uint8 / 255, uint16 by the
    highest value its bits allow: a 10-bit picture in 16 bits / 1023)."""
    a = np.asarray(picture)
    if a.dtype == np.uint8:
        return a.astype(np.float32) / 255.0
    top = int(a.max()) if a.size else 0
    bits = max(8, int(top).bit_length())
    return a.astype(np.float32) / float((1 << bits) - 1)


def to_display8(picture: np.ndarray) -> np.ndarray:
    return np.clip(unit(picture) * 255.0 + 0.5, 0, 255).astype(np.uint8)


def read_mask(path: Any, shape: Optional[Tuple[int, int]] = None
              ) -> Optional[np.ndarray]:
    from PIL import Image

    try:
        with Image.open(str(path)) as im:
            arr = np.asarray(im.convert("L") if im.mode != "L" else im
                             ).astype(np.uint8)
    except Exception:                                     # noqa: BLE001
        return None
    if shape is not None and tuple(arr.shape) != tuple(shape):
        return None
    return arr


def png_bytes(arr: np.ndarray) -> bytes:
    import io
    from PIL import Image

    a = np.ascontiguousarray(arr)
    mode = "L" if a.ndim == 2 else "RGB"
    buf = io.BytesIO()
    Image.fromarray(a, mode).save(buf, format="PNG")
    return buf.getvalue()


def write_mask(path: Path, mask: np.ndarray) -> None:
    atomic_bytes(path, png_bytes(np.asarray(mask, np.uint8)))


def colour_picture(mask: np.ndarray, classes: Sequence[DefectClass],
                   picture: Optional[np.ndarray] = None,
                   max_side: int = 2048) -> np.ndarray:
    """An RGB picture of a mask (over the grey picture when given), at most
    `max_side` on its longer side: to look at, not to measure."""
    step = max(1, int(np.ceil(max(mask.shape) / float(max_side))))
    m = mask[::step, ::step]
    if picture is not None and picture.shape == mask.shape:
        g = to_display8(picture[::step, ::step])
        rgb = np.stack([g, g, g], axis=2).astype(np.float32)
    else:
        rgb = np.zeros(m.shape + (3,), np.float32)
    for c in classes:
        hit = m == c.index
        if hit.any():
            col = np.asarray(hex_rgb(c.colour), np.float32)
            rgb[hit] = rgb[hit] * 0.45 + col * 0.55
    return np.clip(rgb, 0, 255).astype(np.uint8)


# ======================================================================
# Which picture, which camera, which layer
# ======================================================================
def run_and_frame(path: Any) -> Tuple[str, Optional[int]]:
    stem = Path(str(path)).stem
    m = FRAME_RE.match(stem)
    if m:
        return m.group(1), int(m.group(2))
    return "", None


def layer_key(path: Any) -> str:
    run, frame = run_and_frame(path)
    if frame is not None:
        return f"{run}_frame_{frame}"
    return Path(str(path)).stem


def layer_title(path: Any) -> str:
    run, frame = run_and_frame(path)
    if frame is not None:
        return f"run {run}, layer {frame}"
    return Path(str(path)).name


def camera_of(path: Any) -> str:
    """The camera a picture is from: its folder's name (Typhon's
    `<folder>/<run>/<camera>/` keeps the slot name, cam1, cam2 ...)."""
    return Path(str(path)).parent.name or "camera"


def mask_name(picture: Any) -> str:
    p = Path(str(picture))
    try:
        full = str(p.resolve())
    except OSError:
        full = str(p.absolute())
    digest = hashlib.sha1(full.lower().encode("utf-8")).hexdigest()[:8]
    return f"{safe(camera_of(p))}__{safe(p.stem)}__{digest}"


def pictures_in(folder: Any) -> List[Path]:
    """A folder's pictures in layer order (run, then frame number, then
    name)."""
    root = Path(str(folder))
    if not root.is_dir():
        return []
    found = [p for p in root.iterdir() if p.is_file() and is_picture(p)
             and not p.name.startswith(".")]

    def order(p: Path) -> Tuple[str, int, str]:
        run, frame = run_and_frame(p)
        return (run, frame if frame is not None else -1, p.name.lower())

    return sorted(found, key=order)


def partner(picture: Any, camera: str,
            cache: Optional[Dict[str, Dict[str, Path]]] = None
            ) -> Optional[Path]:
    """`camera`'s picture of the same layer as `picture`: in the folder
    beside it named `camera`, the same run and frame number (else the same
    file name). None when that camera has no picture of the layer."""
    p = Path(str(picture))
    if camera_of(p) == camera:
        return p
    folder = p.parent.parent / camera
    key = str(folder)
    if cache is None:
        cache = {}
    if key not in cache:
        cache[key] = {layer_key(q): q for q in pictures_in(folder)}
    return cache[key].get(layer_key(p))


# ======================================================================
# The annotation store
# ======================================================================
class Store:
    """Classes, sets of masks, links and models under one folder."""

    def __init__(self, root: Any) -> None:
        self.root = Path(str(root))

    # -- classes -------------------------------------------------------
    @property
    def classes_path(self) -> Path:
        return self.root / "classes.json"

    def classes(self) -> List[DefectClass]:
        doc = read_json(self.classes_path)
        found = classes_from(doc) if doc is not None else []
        return found or default_classes()

    def save_classes(self, classes: Sequence[DefectClass]) -> None:
        names = [c.name.strip().lower() for c in classes]
        if len(set(names)) != len(names):
            raise DefectsError("two classes have the same name")
        if any(not n for n in names):
            raise DefectsError("a class has no name")
        write_json(self.classes_path,
                   {"classes": [c.as_dict() for c in classes]})

    def add_class(self, name: str, colour: str = "",
                  defect: bool = True) -> DefectClass:
        name = check_name(name, "class name")
        now = self.classes()
        if any(c.name.lower() == name.lower() for c in now):
            raise DefectsError(f"there is already a class '{name}'")
        used = {c.index for c in now}
        for s in self.sets():
            for _n, e in self.entries(s).items():
                used.update(int(v) for v in e.get("classes", []))
        index = next((i for i in range(1, MAX_CLASSES + 1)
                      if i not in used), None)
        if index is None:
            raise DefectsError(f"{MAX_CLASSES} classes at most")
        palette = ["#e6194b", "#3cb44b", "#ffe119", "#4363d8", "#f58231",
                   "#911eb4", "#46f0f0", "#f032e6", "#bcf60c", "#fabebe",
                   "#008080", "#e6beff", "#9a6324", "#800000", "#aaffc3"]
        made = DefectClass(index, name, colour or palette[index %
                                                          len(palette)],
                           defect)
        self.save_classes(now + [made])
        return made

    def rename_class(self, index: int, name: str) -> None:
        name = check_name(name, "class name")
        now = self.classes()
        for c in now:
            if c.index == index:
                c.name = name
        self.save_classes(now)

    def set_class(self, index: int, *, colour: Optional[str] = None,
                  defect: Optional[bool] = None) -> None:
        now = self.classes()
        for c in now:
            if c.index == index:
                if colour is not None:
                    c.colour = colour
                if defect is not None:
                    c.defect = bool(defect)
        self.save_classes(now)

    def remove_class(self, index: int) -> int:
        """Take a class off the list. Paint of it already in masks stays
        (its number is not given to a new class while any mask holds it);
        returns how many masks hold it."""
        now = [c for c in self.classes() if c.index != index]
        if not now:
            raise DefectsError("keep at least one class")
        self.save_classes(now)
        return sum(1 for s in self.sets() for _n, e in
                   self.entries(s).items() if index in e.get("classes", []))

    # -- sets ----------------------------------------------------------
    def set_dir(self, name: str) -> Path:
        return self.root / "sets" / safe(name or DEFAULT_SET)

    def sets(self) -> List[str]:
        base = self.root / "sets"
        names = sorted(p.name for p in base.iterdir()
                       if p.is_dir()) if base.is_dir() else []
        return names or [DEFAULT_SET]

    def new_set(self, name: str) -> str:
        name = safe(check_name(name, "set name"))
        (self.set_dir(name) / "masks").mkdir(parents=True, exist_ok=True)
        return name

    def entries(self, set_name: str) -> Dict[str, Dict[str, Any]]:
        doc = read_json(self.set_dir(set_name) / "index.json", {}) or {}
        masks = doc.get("masks", {}) if isinstance(doc, dict) else {}
        return {str(k): dict(v) for k, v in masks.items()
                if isinstance(v, dict)}

    def mask_path(self, set_name: str, picture: Any) -> Path:
        return self.set_dir(set_name) / "masks" / f"{mask_name(picture)}.png"

    def save_mask(self, set_name: str, picture: Any, mask: np.ndarray,
                  linked: str = "") -> Path:
        """Keep `mask` for `picture` in the set (an empty mask removes the
        picture from the set: nothing painted is nothing to learn)."""
        mask = np.asarray(mask, np.uint8)
        name = mask_name(picture)
        path = self.mask_path(set_name, picture)
        index_path = self.set_dir(set_name) / "index.json"
        doc = read_json(index_path, {}) or {}
        masks = dict(doc.get("masks", {})) if isinstance(doc, dict) else {}
        if not mask.any():
            masks.pop(name, None)
            if path.exists():
                path.unlink()
        else:
            write_mask(path, mask)
            run, frame = run_and_frame(picture)
            values = [int(v) for v in np.unique(mask) if 0 < v < NOT_HERE]
            masks[name] = {"picture": str(picture),
                           "camera": camera_of(picture), "run": run,
                           "frame": frame, "height": int(mask.shape[0]),
                           "width": int(mask.shape[1]), "classes": values,
                           "pixels": int(np.count_nonzero(mask)),
                           "linked": linked,
                           "saved": time.strftime("%Y-%m-%d %H:%M:%S")}
        write_json(index_path, {"schema": 1, "masks": masks})
        return path

    def mask_for(self, set_name: str, picture: Any,
                 shape: Optional[Tuple[int, int]] = None
                 ) -> Optional[np.ndarray]:
        path = self.mask_path(set_name, picture)
        return read_mask(path, shape) if path.exists() else None

    def training_pairs(self, set_names: Iterable[str]
                       ) -> List[Tuple[Path, Path]]:
        """(picture, mask) for every painted picture still on disk."""
        out = []
        for s in set_names:
            folder = self.set_dir(s) / "masks"
            for name, e in self.entries(s).items():
                pic = Path(e.get("picture", ""))
                mask = folder / f"{name}.png"
                if pic.is_file() and mask.is_file():
                    out.append((pic, mask))
        return out

    # -- links ---------------------------------------------------------
    @property
    def links_path(self) -> Path:
        return self.root / "links.json"

    def links(self) -> Dict[str, List[str]]:
        doc = read_json(self.links_path, {}) or {}
        groups = doc.get("groups", {}) if isinstance(doc, dict) else {}
        return {str(k): [str(c) for c in v] for k, v in groups.items()
                if isinstance(v, list) and len(v) >= 2}

    def save_link(self, name: str, cameras: Sequence[str]) -> None:
        name = check_name(name, "link name")
        cams = [str(c).strip() for c in cameras if str(c).strip()]
        if len(set(cams)) < 2:
            raise DefectsError("tick two cameras or more to link")
        groups = self.links()
        groups[name] = list(dict.fromkeys(cams))
        write_json(self.links_path, {"schema": 1, "groups": groups})

    def remove_link(self, name: str) -> None:
        groups = self.links()
        groups.pop(name, None)
        write_json(self.links_path, {"schema": 1, "groups": groups})

    # -- models --------------------------------------------------------
    def model_dir(self, name: str) -> Path:
        return self.root / "models" / safe(name)

    def models(self) -> List[str]:
        base = self.root / "models"
        if not base.is_dir():
            return []
        return sorted(p.name for p in base.iterdir()
                      if (p / "model.npz").is_file())


# ======================================================================
# Homographies and the plate
# ======================================================================
def build_of(picture: Any, levels: int = 5) -> Optional[Path]:
    """The build folder of a picture: the nearest folder above it holding a
    homography/ folder (typhon.homography)."""
    p = Path(str(picture)).parent
    for _ in range(levels):
        if (p / HOMOGRAPHY_FOLDER).is_dir():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def homography_file(build: Path, camera: str, run: str = ""
                    ) -> Optional[Path]:
    """The camera's homography the build used: index.csv's row for this
    run, else its newest row for the camera, else the newest file."""
    folder = Path(build) / HOMOGRAPHY_FOLDER
    rows: List[Dict[str, str]] = []
    index = folder / "index.csv"
    if index.is_file():
        try:
            with open(index, "r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
        except OSError:
            rows = []
    mine = [r for r in rows if r.get("camera") == camera
            and (folder / r.get("file", "")).is_file()]
    for r in reversed(mine):
        if run and r.get("run") == run:
            return folder / r["file"]
    if mine:
        return folder / mine[-1]["file"]
    stem = f"{safe(camera) or 'camera'}_homography"
    found = sorted(folder.glob(f"{stem}*.json"),
                   key=lambda q: q.stat().st_mtime) if folder.is_dir() else []
    return found[-1] if found else None


def homography_for(picture: Any, shape: Tuple[int, int],
                   camera: Optional[str] = None) -> np.ndarray:
    """The 3x3 matrix from this picture's pixels (x right, y down) to mm on
    the plate. Raises DefectsError saying which file is missing."""
    cam = camera or camera_of(picture)
    build = build_of(picture)
    if build is None:
        raise DefectsError(
            f"{cam}: no homography/ folder above {Path(str(picture)).parent}"
            f" - calibrate the camera with the Homography plugin first")
    run, _frame = run_and_frame(picture)
    path = homography_file(build, cam, run)
    if path is None:
        raise DefectsError(f"{cam}: no {cam}_homography.json in "
                           f"{build / HOMOGRAPHY_FOLDER}")
    doc = read_json(path)
    try:
        H = np.asarray(doc["Homography Matrix"], np.float64).reshape(3, 3)
    except (TypeError, KeyError, ValueError):
        raise DefectsError(f"{path.name} has no 'Homography Matrix'")
    if not np.isfinite(H).all() or abs(np.linalg.det(H)) < 1e-18:
        raise DefectsError(f"{path.name}'s matrix cannot be used")
    w = (doc or {}).get("image_width")
    h = (doc or {}).get("image_height")
    height, width = int(shape[0]), int(shape[1])
    if w and h and (int(w), int(h)) != (width, height):
        # The same view saved at another size (Downsample): scale.
        sx, sy = float(w) / width, float(h) / height
        H = H @ np.diag([sx, sy, 1.0])
    return H


def apply_h(H: np.ndarray, x: np.ndarray, y: np.ndarray
            ) -> Tuple[np.ndarray, np.ndarray]:
    d = H[2, 0] * x + H[2, 1] * y + H[2, 2]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = (H[0, 0] * x + H[0, 1] * y + H[0, 2]) / d
        v = (H[1, 0] * x + H[1, 1] * y + H[1, 2]) / d
    return u, v


def mm_per_pixel(H: np.ndarray, x: float, y: float) -> float:
    u, v = apply_h(H, np.array([x, x + 1.0, x]), np.array([y, y, y + 1.0]))
    return float(np.sqrt(abs((u[1] - u[0]) * (v[2] - v[0])
                             - (u[2] - u[0]) * (v[1] - v[0]))))


@dataclass(frozen=True)
class Plate:
    """A grid on the plate: its top-left pixel CENTRE in mm, a pixel's size
    in mm, and its size in pixels."""
    x0: float
    y0: float
    px: float
    width: int
    height: int

    def as_dict(self) -> Dict[str, Any]:
        return {"x0": self.x0, "y0": self.y0, "px": self.px,
                "width": self.width, "height": self.height}

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "Plate":
        return Plate(float(d["x0"]), float(d["y0"]), float(d["px"]),
                     int(d["width"]), int(d["height"]))


def plate_for(views: Sequence[Tuple[np.ndarray, Tuple[int, int]]],
              max_side: int = PLATE_SIDE) -> Plate:
    """The plate grid covering every camera's picture: `views` are
    (H, (height, width)). Its pixel is the finest camera's at its centre,
    made coarser if the grid would pass `max_side`."""
    xs: List[float] = []
    ys: List[float] = []
    sizes: List[float] = []
    for H, (h, w) in views:
        u, v = apply_h(H, np.array([0.0, w - 1.0, w - 1.0, 0.0]),
                       np.array([0.0, 0.0, h - 1.0, h - 1.0]))
        if not (np.isfinite(u).all() and np.isfinite(v).all()):
            raise DefectsError("a camera's homography sends its corners "
                               "to infinity (is the target in view?)")
        xs.extend(u.tolist())
        ys.extend(v.tolist())
        sizes.append(mm_per_pixel(H, w / 2.0, h / 2.0))
    if not sizes:
        raise DefectsError("no cameras")
    px = max(min(sizes), 1e-9)
    span_x, span_y = max(xs) - min(xs), max(ys) - min(ys)
    longest = max(span_x, span_y) / px
    if longest > max_side:
        px *= longest / float(max_side)
    width = int(np.ceil(span_x / px)) + 1
    height = int(np.ceil(span_y / px)) + 1
    return Plate(min(xs), min(ys), px, width, height)


def to_plate(picture: np.ndarray, H: np.ndarray, plate: Plate,
             nearest: bool = False) -> np.ndarray:
    """A camera's picture (or mask, `nearest`) drawn on the plate grid;
    plate pixels the camera does not see are 0."""
    from scipy.ndimage import map_coordinates

    Hi = np.linalg.inv(H)
    src = np.asarray(picture)
    out = np.zeros((plate.height, plate.width), src.dtype)
    xs = plate.x0 + np.arange(plate.width) * plate.px
    order = 0 if nearest else 1
    for r0 in range(0, plate.height, WARP_ROWS):
        r1 = min(plate.height, r0 + WARP_ROWS)
        ys = plate.y0 + np.arange(r0, r1) * plate.px
        X, Y = np.meshgrid(xs, ys)
        u, v = apply_h(Hi, X, Y)
        inside = ((u > -0.5) & (v > -0.5) & (u < src.shape[1] - 0.5)
                  & (v < src.shape[0] - 0.5))
        u = np.where(inside, u, -10.0)
        v = np.where(inside, v, -10.0)
        got = map_coordinates(src, [v, u], order=order, mode="constant",
                              cval=0, prefilter=False)
        out[r0:r1] = np.where(inside, got, 0).astype(src.dtype)
    return out


def to_camera(plate_mask: np.ndarray, H: np.ndarray, plate: Plate,
              shape: Tuple[int, int]) -> np.ndarray:
    """A plate mask back in a camera's own pixels (nearest: class numbers
    are never blended)."""
    pm = np.asarray(plate_mask, np.uint8)
    h, w = int(shape[0]), int(shape[1])
    out = np.zeros((h, w), np.uint8)
    xs = np.arange(w, dtype=np.float64)
    for r0 in range(0, h, WARP_ROWS):
        r1 = min(h, r0 + WARP_ROWS)
        X, Y = np.meshgrid(xs, np.arange(r0, r1, dtype=np.float64))
        u, v = apply_h(H, X, Y)
        j = np.rint((u - plate.x0) / plate.px)
        i = np.rint((v - plate.y0) / plate.px)
        ok = (np.isfinite(i) & np.isfinite(j) & (i >= 0) & (j >= 0)
              & (i < plate.height) & (j < plate.width))
        ii = np.where(ok, i, 0).astype(np.int64)
        jj = np.where(ok, j, 0).astype(np.int64)
        out[r0:r1] = np.where(ok, pm[ii, jj], 0)
    return out


def combine(shared_on_camera: np.ndarray,
            own: Optional[np.ndarray]) -> np.ndarray:
    """A linked camera's mask: the shared paint, with its own layer's paint
    over it (a class replaces, NOT_HERE clears)."""
    out = np.asarray(shared_on_camera, np.uint8).copy()
    if own is not None:
        own = np.asarray(own, np.uint8)
        out[(own > 0) & (own < NOT_HERE)] = own[(own > 0) & (own < NOT_HERE)]
        out[own == NOT_HERE] = 0
    return out


# ======================================================================
# Linked layers
# ======================================================================
@dataclass
class LinkedView:
    camera: str
    picture: Path
    shape: Tuple[int, int]
    H: np.ndarray


@dataclass
class LinkedLayer:
    title: str
    views: List[LinkedView] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)


def picture_shape(path: Any) -> Tuple[int, int]:
    from PIL import Image

    try:
        with Image.open(str(path)) as im:
            return (int(im.size[1]), int(im.size[0]))
    except Exception as exc:                              # noqa: BLE001
        raise DefectsError(f"could not read {Path(str(path)).name}: {exc}")


def linked_layers(pictures: Sequence[Any], cameras: Sequence[str]
                  ) -> List[LinkedLayer]:
    """One LinkedLayer per layer among `pictures`, holding every linked
    camera's picture of it (`missing` names the cameras without one).
    Raises DefectsError when a camera that has a picture has no
    homography."""
    cache: Dict[str, Dict[str, Path]] = {}
    seen: Dict[Tuple[str, str], LinkedLayer] = {}
    order: List[LinkedLayer] = []
    for pic in pictures:
        p = Path(str(pic))
        key = (str(p.parent.parent.resolve()), layer_key(p))
        if key in seen:
            continue
        layer = LinkedLayer(layer_title(p))
        for cam in cameras:
            mate = partner(p, cam, cache)
            if mate is None:
                layer.missing.append(cam)
                continue
            shape = picture_shape(mate)
            layer.views.append(LinkedView(cam, mate, shape,
                                          homography_for(mate, shape, cam)))
        seen[key] = layer
        order.append(layer)
    return order


# ======================================================================
# Find defects' results
# ======================================================================
def results_dir(picture: Any, model: str) -> Path:
    return Path(str(picture)).parent / f"{RESULTS_PREFIX}{safe(model)}"


def result_paths(picture: Any, model: str) -> Tuple[Path, Path]:
    folder = results_dir(picture, model)
    stem = Path(str(picture)).stem
    return folder / f"{stem}_defects.png", folder / f"{stem}_colour.png"


def area_rows(picture: Any, mask: np.ndarray,
              classes: Sequence[DefectClass], model: str
              ) -> List[Dict[str, Any]]:
    total = float(mask.size) or 1.0
    run, frame = run_and_frame(picture)
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    counts = np.bincount(np.asarray(mask, np.uint8).ravel(), minlength=256)
    rows = []
    for c in classes:
        n = int(counts[c.index])
        rows.append({"picture": Path(str(picture)).name,
                     "camera": camera_of(picture), "run": run,
                     "frame": "" if frame is None else frame,
                     "class_index": c.index, "class": c.name,
                     "defect": "yes" if c.defect else "no", "pixels": n,
                     "percent": round(100.0 * n / total, 4),
                     "model": model, "when": when})
    return rows


def append_rows(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Rows added to a results CSV (made with its header when new)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_FIELDS))
        if new:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})


# ======================================================================
# Models, as the window shows them (no scikit-learn needed)
# ======================================================================
def model_about(store: "Store", name: str) -> Dict[str, Any]:
    return core.read_json(store.model_dir(name) / "about.json", {}) or {}


def describe_model(store: "Store", name: str) -> str:
    a = model_about(store, name)
    if not a:
        return ""
    names = {str(c["index"]): c["name"] for c in a.get("classes", [])}
    samples = ", ".join(f"{names.get(k, k)} {v}"
                        for k, v in a.get("samples", {}).items())
    return (f"trained {a.get('trained', '?')} on {a.get('pictures', 0)} "
            f"picture(s), scale 1/{a.get('scale', 1)}; pixels: {samples}")

