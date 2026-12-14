"""
typhon.homography's window: the camera, the dot grid (rows, columns,
spacing), Find grid in the live frame or a saved picture, four clicked
corners when the grid is not found whole, Use / Load JSON… / Forget, the
corrected live picture, and "Show corrected in the main view".

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
Pictures arrive as uint8 arrays made by council_core.homography; they are
wrapped by their bytes, with no numpy here.
"""
from __future__ import annotations

import os
from typing import Any, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QSpinBox,
                               QVBoxLayout, QWidget)

REFRESH_MS = 150
INTRO = ("Point the camera at a flat dot grid of known spacing, set its rows, "
         "columns and centre-to-centre distance, then Find grid. Use keeps "
         "the homography for that camera. The pictures Typhon saves stay "
         "raw: each Start copies the homography into the build "
         "(<build>/homography/), for Dream3D.")
MAIN_TIP = ("The main live view, its pop-outs and the Multicam tiles show the "
            "corrected picture of every calibrated camera. Saved pictures "
            "stay raw. Do not draw an area or a crop box on the live view "
            "while this is on: the picture is in corrected pixels.")
CORNER_ORDER = ("top-left", "top-right", "bottom-right", "bottom-left")
NOT_CALIBRATED = "Not calibrated."


def _no_dialogs() -> bool:
    return bool(os.environ.get("COUNCIL_NO_DIALOGS"))


def to_pixmap(picture: Any) -> Optional[QPixmap]:
    """A uint8 grey or BGR array as a QPixmap (copied)."""
    if picture is None:
        return None
    shape = getattr(picture, "shape", ())
    if len(shape) < 2:
        return None
    h, w = int(shape[0]), int(shape[1])
    data = picture.tobytes()
    if len(shape) == 2:
        image = QImage(data, w, h, w, QImage.Format.Format_Grayscale8)
    else:
        image = QImage(data, w, h, 3 * w, QImage.Format.Format_BGR888)
    return QPixmap.fromImage(image.copy())


class Picture(QLabel):
    """The picture; clicks are mapped back to its pixels (for corners)."""

    def __init__(self, panel: "HomographyPanel") -> None:
        super().__init__(panel)
        self.panel = panel
        self.setObjectName("homography_picture")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Expanding)
        self.setStyleSheet("background: black; color: #bbb;")
        self.size_shown: Optional[Tuple[int, int]] = None
        self._pix: Optional[QPixmap] = None

    def show_picture(self, picture: Any, text: str = "") -> None:
        pix = to_pixmap(picture)
        self._pix = pix
        if pix is None:
            self.size_shown = None
            self.setPixmap(QPixmap())
            self.setText(text)
            return
        self.size_shown = (pix.width(), pix.height())
        self._fit()

    def _fit(self) -> None:
        if self._pix is None:
            return
        self.setPixmap(self._pix.scaled(
            self.width(), self.height(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event: Any) -> None:            # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def to_shown(self, x: float, y: float) -> Optional[Tuple[float, float]]:
        """Widget (x, y) -> pixel of the picture shown."""
        if self.size_shown is None:
            return None
        iw, ih = self.size_shown
        scale = min(self.width() / iw, self.height() / ih)
        if scale <= 0:
            return None
        return ((x - (self.width() - iw * scale) / 2) / scale,
                (y - (self.height() - ih * scale) / 2) / scale)

    def mousePressEvent(self, event: Any) -> None:        # noqa: N802
        pos = event.position()
        got = self.to_shown(pos.x(), pos.y())
        if got is not None:
            self.panel.clicked(*got)


class HomographyPanel(QWidget):
    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("homography_panel")
        self.plugin = plugin
        self.corners: List[Tuple[float, float]] = []
        self.clicking = False
        #: "live" (the corrected live picture) or "dots" (the last find).
        self.showing = "live"
        self._overlay_scale = 1.0
        self._was_busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.camera = QComboBox(self)
        self.camera.setObjectName("homography_camera")
        self.camera.currentTextChanged.connect(self._camera_changed)
        form.addRow("Camera", self.camera)
        v = plugin.values
        grid_row = QHBoxLayout()
        self.rows = QSpinBox(self)
        self.rows.setRange(2, 500)
        self.rows.setValue(int(v["rows"]))
        self.cols = QSpinBox(self)
        self.cols.setRange(2, 500)
        self.cols.setValue(int(v["cols"]))
        self.spacing = QDoubleSpinBox(self)
        self.spacing.setDecimals(4)
        self.spacing.setRange(0.0001, 10000.0)
        self.spacing.setSuffix(" mm")
        self.spacing.setValue(float(v["spacing_mm"]))
        self.dots = QComboBox(self)
        self.dots.addItems(["either", "dark", "light"])
        self.dots.setCurrentText(str(v["dots"]))
        for label, box in (("rows", self.rows), ("columns", self.cols),
                           ("spacing", self.spacing), ("dots", self.dots)):
            grid_row.addWidget(QLabel(label, self))
            grid_row.addWidget(box)
        for box in (self.rows, self.cols, self.spacing):
            box.valueChanged.connect(self._grid_changed)
        self.dots.currentTextChanged.connect(self._grid_changed)
        form.addRow("Dot grid", grid_row)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        self.find_live = QPushButton("Find grid in live frame", self)
        self.find_live.clicked.connect(self.on_find_live)
        self.find_file = QPushButton("Find grid in picture…", self)
        self.find_file.clicked.connect(self.on_find_file)
        self.corner_btn = QPushButton("Click 4 corners", self)
        self.corner_btn.setToolTip("When the grid is not found whole: click "
                                   "the corner dots top-left, top-right, "
                                   "bottom-right, bottom-left.")
        self.corner_btn.clicked.connect(self.on_corners)
        for b in (self.find_live, self.find_file, self.corner_btn):
            buttons.addWidget(b)
        layout.addLayout(buttons)

        keep = QHBoxLayout()
        self.use_btn = QPushButton("Use this homography", self)
        self.use_btn.clicked.connect(self.on_use)
        self.load_btn = QPushButton("Load JSON…", self)
        self.load_btn.setToolTip("A homography JSON made elsewhere, e.g. the "
                                 "event analysis's Create Homography tab "
                                 "(for an EVK4).")
        self.load_btn.clicked.connect(self.on_load)
        self.forget_btn = QPushButton("Forget", self)
        self.forget_btn.clicked.connect(self.on_forget)
        self.view_btn = QPushButton("Show dots", self)
        self.view_btn.clicked.connect(self.on_toggle_view)
        for b in (self.use_btn, self.load_btn, self.forget_btn,
                  self.view_btn):
            keep.addWidget(b)
        layout.addLayout(keep)

        self.main_view = QCheckBox("Show corrected in the main view and "
                                   "pop-outs", self)
        self.main_view.setToolTip(MAIN_TIP)
        self.main_view.setChecked(bool(v.get("main_view")))
        self.main_view.toggled.connect(self.plugin.set_main_view)
        layout.addWidget(self.main_view)

        self.status = QLabel(NOT_CALIBRATED, self)
        self.status.setObjectName("homography_status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.picture = Picture(self)
        layout.addWidget(self.picture, 1)
        self.note = QLabel("", self)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.list_cameras()
        self._enable()

    # -- helpers --------------------------------------------------------------
    def say(self, text: str) -> None:
        self.note.setText(text)

    def chosen(self) -> str:
        return self.camera.currentText()

    def list_cameras(self) -> None:
        names = self.plugin.cameras()
        have = [self.camera.itemText(i) for i in range(self.camera.count())]
        if names != have:
            keep = self.chosen()
            self.camera.blockSignals(True)
            self.camera.clear()
            self.camera.addItems(names)
            if keep in names:
                self.camera.setCurrentText(keep)
            self.camera.blockSignals(False)
            self._camera_changed(self.chosen())

    def _camera_changed(self, _name: str) -> None:
        self.corners = []
        self.clicking = False
        self._describe()

    def _grid_changed(self, *_args: Any) -> None:
        self.plugin.save(rows=self.rows.value(), cols=self.cols.value(),
                         spacing_mm=float(self.spacing.value()),
                         dots=self.dots.currentText())

    def _describe(self) -> None:
        cal = self.plugin.calibration(self.chosen()) if self.chosen() else None
        if not cal:
            self.status.setText(NOT_CALIBRATED)
            return
        self.status.setText(
            f"Using: {cal.get('grid_rows')} x {cal.get('grid_columns')} dots, "
            f"{cal.get('dot_spacing_mm')} mm apart · fit error "
            f"{float(cal.get('rms_error_mm') or 0):.4f} mm rms "
            f"(max {float(cal.get('max_error_mm') or 0):.4f}) · "
            f"{float(cal.get('mm_per_pixel_at_centre') or 0):.5f} mm/pixel "
            f"at the centre · made {str(cal.get('created_utc', ''))[:19]}")

    def _enable(self) -> None:
        busy = self.plugin.busy()
        have = bool(self.chosen())
        for b in (self.find_live, self.find_file, self.corner_btn,
                  self.load_btn):
            b.setEnabled(have and not busy)
        found = self.plugin.found
        self.use_btn.setEnabled(have and not busy and found is not None
                                and found.get("data") is not None)
        self.forget_btn.setEnabled(
            have and self.plugin.calibration(self.chosen()) is not None)

    # -- actions --------------------------------------------------------------
    def on_find_live(self) -> None:
        try:
            self.plugin.find_live(self.chosen())
        except Exception as exc:                          # noqa: BLE001
            self.say(str(exc))
            return
        self.say("Finding the grid…")
        self._enable()

    def on_find_file(self, path: str = "") -> None:
        if not path:
            if _no_dialogs():
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "A picture of the dot grid", "",
                "Pictures (*.png *.tif *.tiff *.bmp *.jpg *.jpeg)")
            if not path:
                return
        self.plugin.find_picture(self.chosen(), path)
        self.say("Finding the grid…")
        self._enable()

    def on_corners(self) -> None:
        found = self.plugin.found
        if found is None or found.get("camera") != self.chosen():
            try:
                frame = self.plugin.live_frame(self.chosen())
            except Exception as exc:                      # noqa: BLE001
                self.say(str(exc))
                return
            hg = self.plugin_engine()
            meta = dict(getattr(frame, "meta", None) or {})
            self.plugin.hold_picture(self.chosen(), frame.image,
                                     meta.get("format"),
                                     hg.geometry_of_frame(meta),
                                     "live frame")
        self.corners = []
        self.clicking = True
        self._show_dots()
        self.say(f"Click the {CORNER_ORDER[0]} dot.")

    def plugin_engine(self) -> Any:
        from . import plugin as module
        return module.engine()

    def clicked(self, x: float, y: float) -> None:
        if not self.clicking or self.plugin.found is None:
            return
        s = self._overlay_scale
        self.corners.append(((x + 0.5) * s - 0.5, (y + 0.5) * s - 0.5))
        if len(self.corners) < 4:
            self.say(f"Click the {CORNER_ORDER[len(self.corners)]} dot.")
            return
        self.clicking = False
        corners, self.corners = self.corners, []
        try:
            self.plugin.find_corners(corners)
        except Exception as exc:                          # noqa: BLE001
            self.say(str(exc))
            return
        self.say("Matching the other dots…")
        self._enable()

    def on_use(self) -> None:
        found = self.plugin.found
        if not found or found.get("data") is None:
            return
        try:
            path = self.plugin.use(found["camera"], found["data"])
        except Exception as exc:                          # noqa: BLE001
            self.say(f"Not kept: {exc}")
            return
        self.showing = "live"
        self.view_btn.setText("Show dots")
        self.say(f"{found['camera']} uses this homography (kept in {path}). "
                 f"Each Start copies it into the build.")
        self._describe()
        self.plugin._sync()
        self._enable()

    def on_load(self, path: str = "") -> None:
        if not path:
            if _no_dialogs():
                return
            path, _ = QFileDialog.getOpenFileName(
                self, "A homography JSON", "", "JSON (*.json)")
            if not path:
                return
        try:
            kept = self.plugin.load_json(self.chosen(), path)
        except Exception as exc:                          # noqa: BLE001
            self.say(f"Not loaded: {exc}")
            return
        self.say(f"{self.chosen()} uses {os.path.basename(path)} "
                 f"(kept in {kept}).")
        self._describe()
        self.plugin._sync()
        self._enable()

    def on_forget(self) -> None:
        self.plugin.forget(self.chosen())
        self.say(f"{self.chosen()} has no homography now; its pictures are "
                 f"shown and saved as they are.")
        self._describe()
        self._enable()

    def on_toggle_view(self) -> None:
        if self.showing == "live":
            self._show_dots()
        else:
            self.showing = "live"
            self.view_btn.setText("Show dots")

    def _show_dots(self) -> None:
        found = self.plugin.found
        if found is None:
            self.say("No grid found yet.")
            return
        hg = self.plugin_engine()
        grid = found.get("grid")
        if grid is None:
            picture, scale = hg.shrink(hg.to_display8(found["image"],
                                                      found["fmt"]),
                                       hg.VIEW_SIDE)
        else:
            picture = hg.overlay(found["image"], grid, found["fmt"])
            _size, scale = hg.shrunk_size(found["image"].shape, hg.VIEW_SIDE)
        self._overlay_scale = scale
        self.showing = "dots"
        self.view_btn.setText("Show corrected")
        self.picture.show_picture(picture)

    # -- the timer ------------------------------------------------------------
    def refresh(self) -> None:
        self.list_cameras()
        busy = self.plugin.busy()
        if self._was_busy and not busy:
            self._finished()
        self._was_busy = busy
        if self.showing == "live":
            name = self.chosen()
            c = self.plugin.correctors.get(name) if name else None
            if c is None or c.calibration is None:
                self.picture.show_picture(
                    None, "No homography for this camera yet: Find grid, "
                          "then Use." if name else "No camera connected.")
            elif c.picture is None:
                self.picture.show_picture(
                    None, c.failed or "Waiting for a live frame…")
            else:
                self.picture.show_picture(c.picture)
        self._enable()

    def _finished(self) -> None:
        if self.plugin.job_error:
            self.say(f"{self.plugin.job_error}")
            if self.plugin.found is not None:
                self._show_dots()
            return
        data = self.plugin.job_result or {}
        self.say(f"Found {data.get('points_used')} dots: fit error "
                 f"{float(data.get('rms_error_mm') or 0):.4f} mm rms, max "
                 f"{float(data.get('max_error_mm') or 0):.4f} mm, "
                 f"{float(data.get('mm_per_pixel_at_centre') or 0):.5f} "
                 f"mm/pixel. Check the dots (red is (0, 0)), then Use.")
        self._show_dots()

    # -- shown and hidden ------------------------------------------------------
    def showEvent(self, event: Any) -> None:              # noqa: N802
        super().showEvent(event)
        self.plugin.window_shown(True)
        self.timer.start()

    def hideEvent(self, event: Any) -> None:              # noqa: N802
        super().hideEvent(event)
        self.timer.stop()
        self.plugin.window_shown(False)
