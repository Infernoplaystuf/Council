"""
council_core.layer_defects_model — typhon.layer_defects' pixel model: each pixel described by a few filtered
copies of the picture around it (smoothed at several sizes, edges, the
difference of two smoothings, the local roughness), and a random forest
(scikit-learn) that learns from the painted pixels which class each
description belongs to — the idea ilastik and napari's pixel classifiers
use. Painting a few layers roughly is enough to start; correcting results
and training again improves it.

NO PICKLE (the Council's rule; frame_classes does the same). Train keeps
the FEATURES of the painted pixels it sampled, with their classes, in a
plain model.npz (read with allow_pickle=False); the forest is fitted again
from them, with a fixed seed, when the model is first used in a process
(a few seconds).

LARGE PICTURES
Features are worked out in tiles with a margin as wide as the largest
filter, so a 65 MP layer never needs its whole feature stack in memory.
`scale` 2 or 4 works on a picture made that much smaller (faster; results
are scaled back up, nearest).

numpy, scipy and scikit-learn; no Qt.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from council_core import layer_defects as core

#: The filter sizes (pixels, at the model's scale).
SIGMAS: Tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
TILE = 1024
#: The largest filter reaches about 3 sigma.
MARGIN = int(3 * max(SIGMAS)) + 2
#: Painted pixels kept per class per training (more is slower, not much
#: better).
PER_CLASS = 40000
TREES = 60
DEPTH = 18
SEED = 0
FEATURE_VERSION = 1

Progress = Optional[Callable[[float, str], None]]


def feature_names() -> List[str]:
    names = ["value"]
    for s in SIGMAS:
        names += [f"smooth_{s:g}", f"edges_{s:g}"]
    for s in SIGMAS[1:]:
        names.append(f"laplace_{s:g}")
    names += ["dog_1_4", "roughness_4"]
    return names


def features(tile: np.ndarray) -> np.ndarray:
    """(H, W, F) float32 features of a 0 ... 1 float32 tile."""
    from scipy import ndimage as ndi

    t = np.asarray(tile, np.float32)
    out = [t]
    smooth = {}
    for s in SIGMAS:
        g = ndi.gaussian_filter(t, s, mode="reflect")
        smooth[s] = g
        out.append(g)
        out.append(ndi.gaussian_gradient_magnitude(t, s, mode="reflect"))
    for s in SIGMAS[1:]:
        out.append(ndi.gaussian_laplace(t, s, mode="reflect"))
    out.append(smooth[1.0] - smooth[4.0])
    sq = ndi.gaussian_filter(t * t, 4.0, mode="reflect")
    out.append(np.sqrt(np.maximum(sq - smooth[4.0] ** 2, 0.0)))
    return np.stack(out, axis=2).astype(np.float32)


def shrink(picture: np.ndarray, scale: int) -> np.ndarray:
    """A 0 ... 1 picture made `scale` times smaller (block means)."""
    a = core.unit(picture)
    if scale <= 1:
        return a
    h, w = (a.shape[0] // scale) * scale, (a.shape[1] // scale) * scale
    if h == 0 or w == 0:
        return a
    return a[:h, :w].reshape(h // scale, scale, w // scale, scale
                             ).mean(axis=(1, 3)).astype(np.float32)


def shrink_mask(mask: np.ndarray, scale: int, shape: Tuple[int, int]
                ) -> np.ndarray:
    if scale <= 1:
        return mask
    return np.asarray(mask)[scale // 2::scale, scale // 2::scale][
        :shape[0], :shape[1]]


def grow_mask(mask: np.ndarray, scale: int, shape: Tuple[int, int]
              ) -> np.ndarray:
    if scale <= 1:
        return mask
    big = np.repeat(np.repeat(mask, scale, axis=0), scale, axis=1)
    out = np.zeros(shape, np.uint8)
    h, w = min(shape[0], big.shape[0]), min(shape[1], big.shape[1])
    out[:h, :w] = big[:h, :w]
    if h < shape[0]:
        out[h:, :w] = out[h - 1:h, :w]
    if w < shape[1]:
        out[:, w:] = out[:, w - 1:w]
    return out


def tiles(shape: Tuple[int, int], size: int = TILE):
    """(r0, r1, c0, c1) tiles covering `shape`."""
    for r0 in range(0, shape[0], size):
        for c0 in range(0, shape[1], size):
            yield r0, min(shape[0], r0 + size), c0, min(shape[1], c0 + size)


def tile_features(image: np.ndarray, r0: int, r1: int, c0: int, c1: int
                  ) -> np.ndarray:
    """Features of image[r0:r1, c0:c1], worked out with a margin."""
    R0, C0 = max(0, r0 - MARGIN), max(0, c0 - MARGIN)
    R1, C1 = min(image.shape[0], r1 + MARGIN), min(image.shape[1],
                                                   c1 + MARGIN)
    f = features(image[R0:R1, C0:C1])
    return f[r0 - R0:r1 - R0, c0 - C0:c1 - C0]


# ======================================================================
# Training
# ======================================================================
@dataclass
class TrainResult:
    name: str
    folder: Path
    samples: Dict[int, int]
    pictures: int
    seconds: float
    words: str


def sample_pixels(pairs: Sequence[Tuple[Path, Path]], scale: int,
                  progress: Progress = None, per_class: int = PER_CLASS
                  ) -> Tuple[np.ndarray, np.ndarray, int]:
    """Features and classes of painted pixels from (picture, mask) pairs:
    at most `per_class` of each class, picked evenly at random."""
    rng = np.random.default_rng(SEED)
    Xs: List[np.ndarray] = []
    ys: List[np.ndarray] = []
    used = 0
    for k, (pic, mask_path) in enumerate(pairs):
        if progress:
            progress(0.8 * k / max(1, len(pairs)),
                     f"reading {Path(pic).name} ({k + 1}/{len(pairs)})")
        try:
            picture = core.read_picture(pic)
        except core.DefectsError:
            continue
        mask = core.read_mask(mask_path, picture.shape)
        if mask is None:
            continue
        image = shrink(picture, scale)
        m = shrink_mask(mask, scale, image.shape)
        m = np.where(m == core.NOT_HERE, 0, m)
        if not m.any():
            continue
        used += 1
        for r0, r1, c0, c1 in tiles(image.shape):
            sub = m[r0:r1, c0:c1]
            if not sub.any():
                continue
            f = tile_features(image, r0, r1, c0, c1)
            hit = sub > 0
            Xs.append(f[hit])
            ys.append(sub[hit].astype(np.uint8))
    if not Xs:
        return np.zeros((0, len(feature_names())), np.float32), \
            np.zeros((0,), np.uint8), used
    X = np.concatenate(Xs)
    y = np.concatenate(ys)
    keep: List[np.ndarray] = []
    for c in np.unique(y):
        idx = np.flatnonzero(y == c)
        if idx.size > per_class:
            idx = rng.choice(idx, per_class, replace=False)
        keep.append(idx)
    order = np.sort(np.concatenate(keep))
    return X[order], y[order], used


def train(store: core.Store, name: str, sets: Sequence[str],
          scale: int = 1, progress: Progress = None) -> TrainResult:
    """Learn from every painted picture of `sets`; the model kept as
    `name` (a model of that name is replaced: its old files are kept as
    model.previous.npz)."""
    t0 = time.time()
    name = core.safe(core.check_name(name, "model name"))
    pairs = store.training_pairs(sets)
    if not pairs:
        raise core.DefectsError("nothing painted yet: Annotate in napari "
                                "and save some layers first")
    X, y, used = sample_pixels(pairs, int(scale), progress)
    classes = sorted(int(c) for c in np.unique(y))
    if len(classes) < 2:
        raise core.DefectsError(
            "paint at least two classes (for example Powder and a defect): "
            "with one class there is nothing to tell apart")
    if progress:
        progress(0.85, f"fitting the model on {len(y)} pixels")
    fit_forest(X, y)                     # fails here, not at first use
    folder = store.model_dir(name)
    folder.mkdir(parents=True, exist_ok=True)
    npz = folder / "model.npz"
    if npz.exists():
        npz.replace(folder / "model.previous.npz")
    import io
    buf = io.BytesIO()
    np.savez_compressed(buf, X=X.astype(np.float32), y=y.astype(np.uint8))
    core.atomic_bytes(npz, buf.getvalue())
    counts = {int(c): int((y == c).sum()) for c in classes}
    all_classes = store.classes()
    about = {"schema": 1, "name": name, "scale": int(scale),
             "feature_version": FEATURE_VERSION,
             "features": feature_names(), "sigmas": list(SIGMAS),
             "trees": TREES, "depth": DEPTH, "seed": SEED,
             "sets": list(sets), "pictures": used,
             "samples": {str(k): v for k, v in counts.items()},
             "classes": [c.as_dict() for c in all_classes
                         if c.index in counts],
             "trained": time.strftime("%Y-%m-%d %H:%M:%S")}
    core.write_json(folder / "about.json", about)
    names = {c.index: c.name for c in all_classes}
    words = (f"model '{name}' trained on {used} painted picture(s): "
             + ", ".join(f"{names.get(c, c)} {n}" for c, n in counts.items())
             + " pixels")
    if progress:
        progress(1.0, words)
    return TrainResult(name, folder, counts, used, time.time() - t0, words)


def fit_forest(X: np.ndarray, y: np.ndarray) -> Any:
    from sklearn.ensemble import RandomForestClassifier

    forest = RandomForestClassifier(
        n_estimators=TREES, max_depth=DEPTH, min_samples_leaf=2,
        class_weight="balanced_subsample", n_jobs=-1, random_state=SEED)
    forest.fit(X, y)
    return forest


# ======================================================================
# Using a model
# ======================================================================
class Model:
    """A trained model, fitted again from its model.npz."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        about = core.read_json(self.folder / "about.json", {}) or {}
        if int(about.get("feature_version", 0)) != FEATURE_VERSION:
            raise core.DefectsError(
                f"model '{self.folder.name}' was made by another version: "
                f"train it again")
        self.about = about
        self.name = str(about.get("name", self.folder.name))
        self.scale = int(about.get("scale", 1))
        self.classes = core.classes_from(about.get("classes", []))
        with np.load(self.folder / "model.npz", allow_pickle=False) as m:
            X = np.asarray(m["X"], np.float32)
            y = np.asarray(m["y"], np.uint8)
        if X.ndim != 2 or X.shape[1] != len(feature_names()) or \
                len(X) != len(y):
            raise core.DefectsError(f"model '{self.name}' is damaged: "
                                    f"train it again")
        self.forest = fit_forest(X, y)

    def predict(self, picture: np.ndarray, progress: Progress = None
                ) -> np.ndarray:
        """A class for every pixel of `picture` (its own size)."""
        image = shrink(picture, self.scale)
        out = np.zeros(image.shape, np.uint8)
        parts = list(tiles(image.shape))
        for k, (r0, r1, c0, c1) in enumerate(parts):
            f = tile_features(image, r0, r1, c0, c1)
            flat = f.reshape(-1, f.shape[2])
            out[r0:r1, c0:c1] = self.forest.predict(flat).reshape(
                r1 - r0, c1 - c0).astype(np.uint8)
            if progress:
                progress((k + 1) / len(parts), f"tile {k + 1}/{len(parts)}")
        return grow_mask(out, self.scale, picture.shape[:2])


def find_defects(model: Model, pictures: Sequence[Any],
                 progress: Progress = None,
                 should_stop: Optional[Callable[[], bool]] = None
                 ) -> Dict[str, Any]:
    """Run `model` on each picture: `<folder>/layer_defects_<model>/
    <stem>_defects.png` (classes) and `_colour.png` (to look at), and rows
    in that folder's defects.csv. A picture already done is done again
    (its files replaced: they are the plugin's own)."""
    done, failed = 0, []
    folders = set()
    for k, pic in enumerate(pictures):
        if should_stop is not None and should_stop():
            break
        p = Path(str(pic))
        try:
            picture = core.read_picture(p)

            def step(f: float, text: str, k: int = k) -> None:
                if progress:
                    progress((k + f) / max(1, len(pictures)),
                             f"{p.name}: {text}")

            mask = model.predict(picture, step)
            mask_path, colour_path = core.result_paths(p, model.name)
            core.write_mask(mask_path, mask)
            core.atomic_bytes(colour_path, core.png_bytes(
                core.colour_picture(mask, model.classes, picture)))
            core.append_rows(mask_path.parent / core.CSV_NAME,
                             core.area_rows(p, mask, model.classes,
                                            model.name))
            folders.add(str(mask_path.parent))
            done += 1
        except Exception as exc:                          # noqa: BLE001
            failed.append(f"{p.name}: {exc}")
    return {"done": done, "failed": failed, "folders": sorted(folders),
            "words": (f"{model.name}: defects found on {done} picture(s)"
                      + (f", {len(failed)} failed" if failed else ""))}


about = core.model_about
describe = core.describe_model
