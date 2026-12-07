"""
council_qt.widgets.pop_out — the picture on screen, copied into its own window.

Typhon's "Pop out" button: the frame the viewer is showing (a saved PNG, a raw
window, or the camera live) is COPIED into a separate window that can be
moved to another monitor and made full screen, while the main window carries
on capturing, playing or previewing. Each press is a new window with its own
copy; closing it frees it.

A COPY, NOT A VIEW. The main canvas's picture is replaced thirty times a
second while live; a window that shared it would show whatever arrived last.
QImage.copy() gives the new window pixels of its own.

THE APP'S OWN CANVAS. The window is built with the same ImageCanvas class the
generated app uses, so panning and zooming work exactly as in the main window.

FIT FOLLOWS THE WINDOW. A canvas fits the picture once, when it gets it. A
window that goes full screen or is resized is re-fitted, so full screen means
the picture fills the screen rather than sitting at its old size in a corner.

PICTURE OR LIVE (Andy, 7 December 2026). Typhon hands the window a `source`
(frame_camera's _PopSource), and the window gains a toggle under its buttons:

  * Picture + slider: one saved picture at a time, with a slider of its own
    over that camera's saved pictures (the frames the main slider lists for
    the camera shown, the camera's folder of the latest run for another).
    It starts on the picture that was popped out, and follows new pictures
    while it sits on the last one.
  * Live: that camera's live stream, redrawn at most LIVE_HZ times a second,
    so each camera of a rig can be watched in a large window of its own
    instead of a Multicam tile. Zoom and pan are kept between frames.

With several cameras a dropdown picks which camera the window shows. Without
a source (any other app) the window is the plain copy it always was.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, List, Optional

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)


def current_image(canvas: Any) -> Optional[QImage]:
    """A copy of the whole picture `canvas` is showing, or None if empty."""
    base = getattr(canvas, "_base", None)
    if not isinstance(base, QImage) or base.isNull():
        return None
    return base.copy()


class PopOutWindow(QWidget):
    """One copied picture in a window of its own — and, given a `source`,
    a saved picture with its own slider, or a camera live."""

    # Class attributes, not module constants: the widget's recreation
    # benchmark (typhon_recreate) counts module constants as a piece.
    #: The toggle's two choices.
    PICTURE = "picture"
    LIVE = "live"
    #: How often a live pop-out redraws: a 65 MP frame drawn in the main
    #: view AND a pop-out every tick would double what the tick costs.
    LIVE_HZ = 15.0
    #: How often the picture list is read again, to follow a capture.
    RELIST_MS = 1000
    #: No live frame for this long: the line says it is waiting.
    LIVE_QUIET_SECONDS = 2.0

    def __init__(self, image: Optional[QImage], title: str,
                 make_canvas: Callable[[QWidget], Any],
                 source: Any = None, camera: str = "",
                 mode: str = "picture", shown_path: str = ""):
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(title or "Picture")
        self.image = image
        self.source = source
        self.camera = str(camera or "")
        self.mode = self.PICTURE
        self.files: List[str] = []
        self._shown_path = str(shown_path or "")
        self._fitted_size: Any = None
        self._last_live = 0.0
        self._live_since = 0.0
        self._decode: Any = None
        self._prep: Any = None
        self._ready = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        self.full_btn = QPushButton("Full screen", self)
        self.full_btn.clicked.connect(self.toggle_full_screen)
        self.fit_btn = QPushButton("Fit", self)
        self.fit_btn.clicked.connect(self.fit)
        bar.addWidget(self.full_btn)
        bar.addWidget(self.fit_btn)
        self.hint = QLabel("F11 full screen · Esc leaves it · scroll to zoom · "
                           "drag to pan", self)
        bar.addWidget(self.hint)
        bar.addStretch(1)
        outer.addLayout(bar)

        self.canvas = make_canvas(self)
        outer.addWidget(self.canvas, 1)
        if image is not None:
            self._set_picture(image)

        self.picture_btn = self.live_btn = self.camera_box = None
        self.slider = self.where = None
        if source is not None:
            self._build_source_bar(outer)
            self.set_mode(mode)
        self._ready = True

        QShortcut(QKeySequence(Qt.Key.Key_F11), self, self.toggle_full_screen)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.leave_full_screen)
        self.installEventFilter(self)
        width = image.width() if image is not None else 960
        height = image.height() if image is not None else 640
        extra = 56 if source is None else 96
        self.resize(min(1280, max(480, width + 16)),
                    min(900, max(360, height + extra)))

    # -- picture or live -----------------------------------------------
    def _build_source_bar(self, outer: QVBoxLayout) -> None:
        """The toggle, the camera dropdown, the slider and its line."""
        row = QHBoxLayout()
        self.picture_btn = QPushButton("Picture + slider", self)
        self.live_btn = QPushButton("Live", self)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for button in (self.picture_btn, self.live_btn):
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Policy.Maximum,
                                 QSizePolicy.Policy.Fixed)
            group.addButton(button)
            row.addWidget(button)
        self._group = group
        self.picture_btn.clicked.connect(lambda: self.set_mode(self.PICTURE))
        self.live_btn.clicked.connect(lambda: self.set_mode(self.LIVE))
        self.camera_box = QComboBox(self)
        self.camera_box.setToolTip("Which camera this window shows")
        self.camera_box.activated.connect(
            lambda _i: self.set_camera(self.camera_box.currentText()))
        row.addWidget(self.camera_box)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setMinimum(0)
        self.slider.valueChanged.connect(self._slid)
        row.addWidget(self.slider, 1)
        self.where = QLabel("", self)
        self.where.setMinimumWidth(220)
        row.addWidget(self.where)
        row.addStretch(0)          # takes the slider's room while it hides
        outer.addLayout(row)
        self._list_cameras()
        self._relist = QTimer(self)
        self._relist.setInterval(self.RELIST_MS)
        self._relist.timeout.connect(self._every_second)
        self._relist.start()

    def _list_cameras(self) -> None:
        box = self.camera_box
        try:
            names = [str(n) for n in self.source.cameras()]
        except Exception:                                 # noqa: BLE001
            names = []
        if self.camera and self.camera not in names:
            names = [self.camera] + names
        if [box.itemText(i) for i in range(box.count())] != names:
            box.blockSignals(True)
            box.clear()
            box.addItems(names)
            box.blockSignals(False)
        if self.camera:
            box.setCurrentText(self.camera)
        box.setVisible(len(names) > 1)
        can = self._can_live()
        self.live_btn.setEnabled(can or self.mode == self.LIVE)
        self.live_btn.setToolTip("" if can else "No camera connected to "
                                 "watch live")

    def _can_live(self) -> bool:
        try:
            return bool(self.camera) and bool(self.source.can_live(self.camera))
        except Exception:                                 # noqa: BLE001
            return False

    def set_mode(self, mode: str) -> None:
        """Picture + slider, or Live."""
        if self.source is None:
            return
        live = mode == self.LIVE and (self._can_live()
                                      or self.mode == self.LIVE)
        mode = self.LIVE if live else self.PICTURE
        self.mode = mode
        (self.live_btn if live else self.picture_btn).setChecked(True)
        self.slider.setVisible(mode == self.PICTURE)
        if mode == self.LIVE:
            self._live_since = time.monotonic()
            self._last_live = 0.0
            self._say_live()
        else:
            # Opening: the copy stays on screen (a raw window, say, is not
            # in the list); the slider waits at the newest picture.
            self._reload(keep=self._shown_path, show=self._ready)
        self._name_window()

    def set_camera(self, name: str) -> None:
        """Show camera `name`: its live stream, or its saved pictures."""
        name = str(name or "")
        if not name or name == self.camera:
            return
        self.camera = name
        self._prep = None
        self._fitted_size = None
        self._shown_path = ""
        self._list_cameras()
        if self.mode == self.LIVE:
            if not self._can_live():
                self.set_mode(self.PICTURE)
                return
            self._live_since = time.monotonic()
            self._say_live()
        else:
            self._reload(at_end=True)
        self._name_window()

    def wants_live(self) -> str:
        """The camera this window wants live frames of, or "" for none."""
        if self.source is None or self.mode != self.LIVE:
            return ""
        return self.camera

    def show_live(self, image: Any, meta: Any = None) -> bool:
        """A live frame of `self.camera` (a numpy array). Drawn at most
        LIVE_HZ times a second; returns whether it was drawn."""
        if self.mode != self.LIVE or image is None:
            return False
        now = time.monotonic()
        if now - self._last_live < 1.0 / self.LIVE_HZ:
            return False
        self._last_live = now
        if self._prep is None:
            from council_core.live_display import DisplayPrep
            self._prep = DisplayPrep()
        meta = meta or {}
        try:
            data = self._prep(image, meta.get("format"), meta=meta)
        except Exception:                                 # noqa: BLE001
            data = image
        self.canvas.set_array(data, copy=True)
        self._fit_if_new_size()
        self._say_live()
        return True

    def _say_live(self) -> None:
        if self.where is None:
            return
        quiet = (time.monotonic() - max(self._last_live, self._live_since)
                 > self.LIVE_QUIET_SECONDS)
        tail = " · waiting for pictures" if quiet else ""
        self.where.setText(f"Live · {self.camera}{tail}")

    def _every_second(self) -> None:
        """Cameras connected or gone; new saved pictures; a stalled stream."""
        self._list_cameras()
        if self.mode == self.LIVE:
            if not self._can_live():
                self.set_mode(self.PICTURE)
            else:
                self._say_live()
            return
        at_end = bool(self.files) and \
            self.slider.value() >= len(self.files) - 1
        self._reload(keep=self._shown_path, at_end=at_end, quiet=True)

    def _reload(self, keep: str = "", at_end: bool = False,
                quiet: bool = False, show: bool = True) -> None:
        """List the camera's saved pictures again; the slider stays on
        `keep`, or goes to the newest with `at_end`."""
        try:
            files = [str(f) for f in self.source.files(self.camera)]
        except Exception:                                 # noqa: BLE001
            files = []
        if quiet and files == self.files:
            return
        self.files = files
        index = -1
        if at_end and files:
            index = len(files) - 1
        elif keep and keep in files:
            index = files.index(keep)
        elif files:
            index = len(files) - 1
        self.slider.blockSignals(True)
        self.slider.setMaximum(max(0, len(files) - 1))
        if index >= 0:
            self.slider.setValue(index)
        self.slider.blockSignals(False)
        self.slider.setEnabled(len(files) > 1)
        if show and index >= 0 and files[index] != self._shown_path:
            self._show_file(index)
        elif not show and files and keep not in files:
            self.where.setText(f"The picture popped out · slide for "
                               f"{len(files)} saved")
        else:
            self._say_picture()

    def _slid(self, index: int) -> None:
        if self.mode == self.PICTURE and self.files:
            self._show_file(index)

    def _show_file(self, index: int) -> None:
        index = max(0, min(int(index), len(self.files) - 1))
        path = self.files[index]
        if self._decode is None:
            from council_qt.widgets.capture_review import DisplayDecoder
            self._decode = DisplayDecoder()
        try:
            self._set_picture(self._decode(path))
        except Exception as exc:                          # noqa: BLE001
            self.canvas.show_message(
                f"Cannot read {os.path.basename(path)}: {exc}")
        self._shown_path = path
        self._say_picture()
        self._name_window()

    def _say_picture(self) -> None:
        if self.where is None:
            return
        if not self.files:
            self.where.setText(f"No saved pictures for {self.camera} yet"
                               if self.camera else "No saved pictures")
            return
        at = self.slider.value()
        self.where.setText(f"{at + 1} / {len(self.files)} · "
                           f"{os.path.basename(self.files[at])}")

    def _name_window(self) -> None:
        if self.mode == self.LIVE:
            self.setWindowTitle(f"{self.camera} · live")
        elif self._shown_path:
            prefix = f"{self.camera} · " if self.camera_box is not None and \
                not self.camera_box.isHidden() else ""
            self.setWindowTitle(prefix + os.path.basename(self._shown_path))

    def _set_picture(self, image: Any) -> None:
        self.canvas.set_image(image)
        self._fit_if_new_size()

    def _fit_if_new_size(self) -> None:
        """Fit a picture of a new size; keep the zoom for one the same size,
        so scrubbing or a live stream stays where the user zoomed."""
        base = getattr(self.canvas, "_base", None)
        size = (base.width(), base.height()) if isinstance(base, QImage) \
            else None
        if size != self._fitted_size:
            self._fitted_size = size
            self.fit()

    # -- full screen -------------------------------------------------------
    def toggle_full_screen(self) -> None:
        if self.isFullScreen():
            self.leave_full_screen()
        else:
            self.showFullScreen()
            self.full_btn.setText("Leave full screen")

    def leave_full_screen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        self.full_btn.setText("Full screen")

    def fit(self) -> None:
        fit = getattr(self.canvas, "zoom_to_fit", None)
        if callable(fit):
            fit()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if obj is self and event.type() in (QEvent.Type.Resize,
                                            QEvent.Type.WindowStateChange,
                                            QEvent.Type.Show):
            # After the layout has settled, not during the event.
            QTimer.singleShot(0, self.fit)
        return False

    def mouseDoubleClickEvent(self, event: Any) -> None:  # noqa: N802
        self.toggle_full_screen()


def canvas_maker(canvas: Any) -> Callable[[QWidget], Any]:
    """Build new canvases of the same class as `canvas`, without the ROI bar
    (a box drawn on a copy would change nothing), and without fitting every
    picture they are given (the window fits a new size itself, so a zoom
    survives scrubbing and a live stream)."""
    cls = type(canvas)

    def make(parent: QWidget) -> Any:
        for kw in ({"roi": False, "zoom_to_fit": False}, {"roi": False}):
            try:
                return cls(parent, **kw)
            except TypeError:
                continue
        return cls(parent)
    return make


def pop_out(canvas: Any, title: str = "", source: Any = None,
            camera: str = "", mode: str = "picture",
            shown_path: str = "") -> Optional[PopOutWindow]:
    """Copy what `canvas` shows into a new window and show it. None if the
    canvas is empty — unless a `source` can show `camera` live, when the
    window opens live with nothing in it yet."""
    image = current_image(canvas)
    if image is None:
        try:
            live = source is not None and bool(source.can_live(camera))
        except Exception:                                 # noqa: BLE001
            live = False
        if not live:
            return None
        mode = PopOutWindow.LIVE
    window = PopOutWindow(image, title, canvas_maker(canvas), source=source,
                          camera=camera, mode=mode, shown_path=shown_path)
    window.show()
    window.raise_()
    return window
