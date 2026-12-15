"""
council_core.layer_defects_napari — typhon.layer_defects' napari window,
run as a program of its own:

    python -u layer_defects_napari.py <job.json>

napari uses its own Qt binding (PyQt6 by default since napari 0.7), so it
never runs inside Typhon's PySide6 process; Typhon starts this, and reads
the masks it saved when it closes.

THREE KINDS OF JOB ("mode")
  single   one picture at a time: the picture, a "defects" paint layer,
           and on the right the classes, Previous, Save, Save and next.
  linked   linked cameras: each camera's picture of the layer warped onto
           the build plate (mm, from its homography), one shared
           "defects (all linked)" paint layer over them, and an
           "only <camera>" paint layer per camera (hidden until wanted) for
           paint that belongs to that camera alone, with
           "(not on this camera)" to clear shared paint there. Save writes
           each camera's own mask in its own pixels.
  stack    the masks of many layers stacked into a 3-D view of the build.

job.json: {"root", "store", "set", "mode", "classes", "items" (single,
stack), "pictures" + "cameras" + "link" + "plate_side" (linked),
"title"}. An item is {"picture", "start"}: "start" is a mask to begin from
(a Find defects result being checked) when the set has none yet.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

NOT_HERE_NAME = "(not on this camera)"


def _colormap(classes, not_here: bool = False):
    """napari's colours for the classes (0 transparent)."""
    from council_core import layer_defects as core

    colours: Dict[Any, Any] = {None: (0.0, 0.0, 0.0, 0.0),
                               0: (0.0, 0.0, 0.0, 0.0)}
    for c in classes:
        r, g, b = core.hex_rgb(c.colour)
        colours[c.index] = (r / 255.0, g / 255.0, b / 255.0, 1.0)
    if not_here:
        colours[core.NOT_HERE] = (0.0, 0.0, 0.0, 1.0)
    try:
        from napari.utils.colormaps import DirectLabelColormap
        return {"colormap": DirectLabelColormap(color_dict=colours)}
    except Exception:                                     # noqa: BLE001
        return {"color": colours}


class Annotator:
    """The paint session in a napari viewer (shown or not: tests use a
    viewer with show=False)."""

    def __init__(self, viewer: Any, job: Dict[str, Any]) -> None:
        from council_core import layer_defects as core

        self.core = core
        self.viewer = viewer
        self.job = job
        self.mode = job.get("mode", "single")
        self.store = core.Store(job["store"])
        self.set = job.get("set") or core.DEFAULT_SET
        self.classes = core.classes_from(job.get("classes")) or \
            self.store.classes()
        self.link = str(job.get("link", ""))
        self.index = -1
        self.saved: List[str] = []
        self.said = ""
        self._loaded: Dict[str, np.ndarray] = {}
        self.image_layers: Dict[str, Any] = {}
        self.own_layers: Dict[str, Any] = {}
        self.labels: Any = None
        self.plate: Any = None
        if self.mode == "linked":
            self.layers = core.linked_layers(job.get("pictures", []),
                                             job.get("cameras", []))
            self.count = len(self.layers)
        elif self.mode == "stack":
            self.count = 1
        else:
            self.items = [dict(i) for i in job.get("items", [])]
            self.count = len(self.items)
        self.widget = None

    # -- layers ----------------------------------------------------------
    def _paint_layer(self, name: str, data: np.ndarray,
                     not_here: bool = False, visible: bool = True) -> Any:
        if name in self.viewer.layers:
            layer = self.viewer.layers[name]
            layer.data = data
            layer.visible = visible
            return layer
        layer = self.viewer.add_labels(data, name=name, opacity=0.6,
                                       **_colormap(self.classes, not_here))
        layer.visible = visible
        try:
            layer.mode = "paint"
            layer.brush_size = 15
        except Exception:                                 # noqa: BLE001
            pass
        return layer

    def _image_layer(self, name: str, data: np.ndarray,
                     blending: str = "translucent") -> Any:
        if name in self.viewer.layers:
            layer = self.viewer.layers[name]
            layer.data = data
            try:
                layer.reset_contrast_limits()
            except Exception:                             # noqa: BLE001
                pass
            return layer
        return self.viewer.add_image(data, name=name, blending=blending)

    # -- going from layer to layer ----------------------------------------
    def show(self, i: int) -> str:
        if not self.count:
            return self._say("nothing to annotate")
        i = max(0, min(self.count - 1, int(i)))
        self.index = i
        if self.mode == "linked":
            text = self._show_linked(i)
        elif self.mode == "stack":
            text = self._show_stack()
        else:
            text = self._show_single(i)
        return self._say(text)

    def _show_single(self, i: int) -> str:
        core = self.core
        item = self.items[i]
        pic = Path(item["picture"])
        picture = core.read_picture(pic)
        mask = self.store.mask_for(self.set, pic, picture.shape)
        started = ""
        if mask is None and item.get("start"):
            mask = core.read_mask(item["start"], picture.shape)
            started = " (from Find defects: correct it and Save)"
        if mask is None:
            mask = np.zeros(picture.shape, np.uint8)
        self._image_layer("picture", picture)
        self.labels = self._paint_layer("defects", mask.copy())
        self._loaded = {"defects": mask.copy()}
        self.viewer.layers.selection.active = self.labels
        return (f"{i + 1} of {self.count}: {core.layer_title(pic)} - "
                f"{core.camera_of(pic)}{started}")

    def _show_linked(self, i: int) -> str:
        core = self.core
        layer = self.layers[i]
        if not layer.views:
            return (f"{i + 1} of {self.count}: {layer.title} - no linked "
                    f"camera has this layer")
        self.plate = core.plate_for([(v.H, v.shape) for v in layer.views],
                                    int(self.job.get("plate_side",
                                                     core.PLATE_SIDE)))
        shared = np.zeros((self.plate.height, self.plate.width), np.uint8)
        for name in list(self.image_layers):
            if name not in [v.camera for v in layer.views]:
                self.viewer.layers.remove(self.image_layers.pop(name))
        for v in layer.views:
            picture = core.read_picture(v.picture)
            flat = core.to_plate(core.to_display8(picture), v.H, self.plate)
            self.image_layers[v.camera] = self._image_layer(
                f"{v.camera} picture", flat, "additive")
            mask = self.store.mask_for(self.set, v.picture, v.shape)
            if mask is not None:
                on_plate = core.to_plate(mask, v.H, self.plate, nearest=True)
                empty = shared == 0
                shared[empty] = on_plate[empty]
        self.labels = self._paint_layer("defects (all linked)", shared)
        self._loaded = {"shared": shared.copy()}
        for v in layer.views:
            self.own_layers[v.camera] = self._paint_layer(
                f"only {v.camera}", np.zeros_like(shared), not_here=True,
                visible=False)
        self.viewer.layers.selection.active = self.labels
        missing = (f"; no picture from {', '.join(layer.missing)}"
                   if layer.missing else "")
        return (f"{i + 1} of {self.count}: {layer.title} - "
                f"{', '.join(v.camera for v in layer.views)} on the plate "
                f"({self.plate.px:.3f} mm a pixel){missing}")

    def _show_stack(self) -> str:
        core = self.core
        masks = []
        side = int(self.job.get("stack_side", 1024))
        for item in self.job.get("items", []):
            m = core.read_mask(item.get("mask", ""))
            if m is None:
                continue
            step = max(1, int(np.ceil(max(m.shape) / float(side))))
            masks.append(m[::step, ::step])
        if not masks:
            return "no results to stack"
        h = max(m.shape[0] for m in masks)
        w = max(m.shape[1] for m in masks)
        vol = np.zeros((len(masks), h, w), np.uint8)
        for k, m in enumerate(masks):
            vol[k, :m.shape[0], :m.shape[1]] = m
        self.labels = self._paint_layer("defects through the build", vol)
        try:
            self.viewer.dims.ndisplay = 3
        except Exception:                                 # noqa: BLE001
            pass
        return f"{len(masks)} layers stacked, bottom first"

    # -- saving ------------------------------------------------------------
    def changed(self) -> bool:
        if self.labels is None or self.mode == "stack":
            return False
        if self.mode == "linked":
            if any(np.asarray(l.data).any()
                   for l in self.own_layers.values()):
                return True
            return not np.array_equal(np.asarray(self.labels.data),
                                      self._loaded.get("shared"))
        return not np.array_equal(np.asarray(self.labels.data),
                                  self._loaded.get("defects"))

    def save(self) -> str:
        core = self.core
        if self.index < 0 or self.mode == "stack":
            return self._say("nothing to save")
        if self.mode == "linked":
            layer = self.layers[self.index]
            shared = np.asarray(self.labels.data, np.uint8)
            names = []
            for v in layer.views:
                on_cam = core.to_camera(shared, v.H, self.plate, v.shape)
                own_layer = self.own_layers.get(v.camera)
                own = None
                if own_layer is not None and np.asarray(own_layer.data).any():
                    own = core.to_camera(np.asarray(own_layer.data, np.uint8),
                                         v.H, self.plate, v.shape)
                mask = core.combine(on_cam, own)
                self.saved.append(str(self.store.save_mask(
                    self.set, v.picture, mask, linked=self.link)))
                names.append(v.camera)
            self._loaded = {"shared": shared.copy()}
            for l in self.own_layers.values():
                l.data = np.zeros_like(shared)
            return self._say(f"saved {layer.title} for "
                             f"{', '.join(names)}")
        item = self.items[self.index]
        mask = np.asarray(self.labels.data, np.uint8)
        mask = np.where(mask == core.NOT_HERE, 0, mask).astype(np.uint8)
        self.saved.append(str(self.store.save_mask(self.set, item["picture"],
                                                   mask)))
        self._loaded = {"defects": mask.copy()}
        return self._say(f"saved {core.layer_title(item['picture'])}")

    def step(self, by: int, save: bool = True) -> str:
        if save and self.changed():
            self.save()
        return self.show(self.index + by)

    def pick_class(self, value: int) -> None:
        target = self.viewer.layers.selection.active
        if target is None or not hasattr(target, "selected_label"):
            target = self.labels
        if value == self.core.NOT_HERE and target is self.labels:
            return
        try:
            target.selected_label = int(value)
            target.mode = "paint"
        except Exception:                                 # noqa: BLE001
            pass

    def _say(self, text: str) -> str:
        self.said = text
        if self.widget is not None:
            self.widget.status.setText(text)
        return text

    # -- the panel on the right -------------------------------------------
    def make_widget(self) -> Any:
        from qtpy.QtGui import QColor, QIcon, QPixmap
        from qtpy.QtWidgets import (QHBoxLayout, QLabel, QListWidget,
                                    QListWidgetItem, QPushButton,
                                    QVBoxLayout, QWidget)

        core = self.core
        w = QWidget()
        col = QVBoxLayout(w)
        help_text = {
            "single": "Pick a class, paint over the picture, then Save. "
                      "Eraser or class 0 removes paint.",
            "linked": "Paint on 'defects (all linked)': it lands on every "
                      "linked camera. For one camera only, select its "
                      "'only <camera>' layer (tick its eye) and paint "
                      "there; '(not on this camera)' clears shared paint "
                      "on that camera.",
            "stack": "Every layer's defects, bottom first. Rotate with "
                     "the mouse; the slider moves through the layers in "
                     "2-D.",
        }[self.mode]
        intro = QLabel(help_text)
        intro.setWordWrap(True)
        col.addWidget(intro)
        listing = QListWidget()
        entries = [(c.index, c.name, c.colour) for c in self.classes]
        if self.mode == "linked":
            entries.append((core.NOT_HERE, NOT_HERE_NAME, "#000000"))
        for value, name, colour in entries:
            pix = QPixmap(14, 14)
            pix.fill(QColor(colour))
            item = QListWidgetItem(QIcon(pix), f"{value}  {name}")
            item.setData(256, value)
            listing.addItem(item)
        listing.itemClicked.connect(
            lambda item: self.pick_class(int(item.data(256))))
        if self.mode != "stack":
            col.addWidget(listing)
        row = QHBoxLayout()
        prev_b = QPushButton("Previous")
        save_b = QPushButton("Save")
        next_b = QPushButton("Save and next")
        prev_b.clicked.connect(lambda: self.step(-1))
        save_b.clicked.connect(lambda: self.save())
        next_b.clicked.connect(lambda: self.step(+1))
        for b in (prev_b, save_b, next_b):
            row.addWidget(b)
        if self.mode != "stack":
            col.addLayout(row)
        w.status = QLabel("")
        w.status.setWordWrap(True)
        col.addWidget(w.status)
        col.addStretch(1)
        self.widget = w
        return w


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.stderr.write("usage: layer_defects_napari.py <job.json>\n")
        return 64
    with open(argv[0], encoding="utf-8") as handle:
        job = json.load(handle)
    root = job.get("root")
    if root and root not in sys.path:
        sys.path.insert(0, root)
    try:
        import napari
    except ImportError as exc:
        sys.stderr.write(f"napari is not installed in {sys.executable}: "
                         f"{exc}\n")
        return 3
    viewer = napari.Viewer(title=job.get("title", "Layer defects"))
    session = Annotator(viewer, job)
    viewer.window.add_dock_widget(session.make_widget(), area="right",
                                  name="Layer defects")
    session.show(0)
    napari.run()
    if session.changed():
        session.save()
    print(json.dumps({"saved": session.saved}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
