"""
typhon.nir_link's window: Use in runs; up to four links (a NIR camera, the
camera whose triggers start its window and the one whose triggers stop it;
the same camera for both toggles); what a window saves (every frame, max,
sum), frames or seconds kept before a start and after a stop, the memory
limit; Start now / Stop now; a log of the triggers and windows. Every edit
is kept in the project at once; a run in progress keeps the settings it
started with.

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFormLayout, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from . import core

REFRESH_MS = 500
INTRO = ("Links the triggers of your cameras to a NIR camera: a trigger of "
         "one camera starts the NIR camera's window, a trigger of another "
         "stops it, and every NIR frame in between is added into a max and "
         "a sum. Pick the same camera for start and stop to toggle: each "
         "trigger starts or stops in turn (X O X O). The other cameras keep "
         "their own triggers and saves. Set the NIR camera to \"Triggered: "
         "snapshot\" from Software in Triggering. "
         "Guide: docs/typhon_nir_link.md.")
#: The NIR box's "no link in this row".
NONE = ""


def _spin(parent: QWidget, lo: float, hi: float, value: float,
          decimals: int = 1, suffix: str = "") -> QDoubleSpinBox:
    box = QDoubleSpinBox(parent)
    box.setRange(lo, hi)
    box.setDecimals(decimals)
    box.setValue(value)
    if suffix:
        box.setSuffix(suffix)
    box.setKeyboardTracking(False)
    return box


class NirLinkPanel(QWidget):
    """The inner widget of the NIR trigger helper's window."""

    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.plugin = plugin
        self._loading = True
        s = plugin.settings
        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget(scroll)
        scroll.setWidget(body)
        col = QVBoxLayout(body)
        intro = QLabel(INTRO, body)
        intro.setWordWrap(True)
        col.addWidget(intro)

        self.enabled_box = QCheckBox("Use in runs", body)
        self.enabled_box.setChecked(s.enabled)
        col.addWidget(self.enabled_box)

        # -- the links --------------------------------------------------------
        links_group = QGroupBox("Links", body)
        grid = QGridLayout(links_group)
        for c, text in enumerate(("NIR camera", "Start on triggers of",
                                  "Stop on triggers of", "")):
            grid.addWidget(QLabel(f"<b>{text}</b>", links_group), 0, c)
        self.rows: List[Tuple[QComboBox, QComboBox, QComboBox, QLabel]] = []
        links = s.link_list()
        for r in range(core.MAX_LINKS):
            boxes = []
            for c in range(3):
                box = QComboBox(links_group)
                box.setEditable(True)
                box.setMinimumContentsLength(6)
                grid.addWidget(box, r + 1, c)
                boxes.append(box)
            words = QLabel("", links_group)
            words.setWordWrap(True)
            grid.addWidget(words, r + 1, 3)
            self.rows.append((boxes[0], boxes[1], boxes[2], words))
            if r < len(links):
                link = links[r]
                for box, value in zip(boxes, (link.nir, link.start,
                                              link.stop)):
                    box.setEditText(value)
        grid.setColumnStretch(3, 1)
        col.addWidget(links_group)

        # -- what a window saves ---------------------------------------------
        save_group = QGroupBox("What each window saves", body)
        form = QFormLayout(save_group)
        saves = QHBoxLayout()
        self.frames_box = QCheckBox("Every frame", save_group)
        self.frames_box.setChecked(s.save_frames)
        self.frames_box.setToolTip("Each NIR frame of the window as a PNG "
                                   "(the disk must keep up)")
        self.max_box = QCheckBox("Max frame", save_group)
        self.max_box.setChecked(s.save_max)
        self.sum_box = QCheckBox("Sum frame (32-bit)", save_group)
        self.sum_box.setChecked(s.save_sum)
        for b in (self.frames_box, self.max_box, self.sum_box):
            saves.addWidget(b)
        form.addRow("Save", saves)
        self.unit_box = QComboBox(save_group)
        self.unit_box.addItems(list(core.UNITS))
        self.unit_box.setCurrentText(s.unit)
        form.addRow("Count in", self.unit_box)
        self.pad_before_box = _spin(save_group, 0.0, 100000.0, s.pad_before,
                                    2)
        self.pad_before_box.setToolTip("NIR frames from just before the "
                                       "start, kept in memory until then")
        form.addRow("Also keep before the start", self.pad_before_box)
        self.pad_after_box = _spin(save_group, 0.0, 100000.0, s.pad_after, 2)
        form.addRow("Also keep after the stop", self.pad_after_box)
        self.memory_box = _spin(save_group, 0.05, 512.0, s.memory_gb, 2,
                                " GB")
        self.memory_box.setToolTip("At most this much waits to be written "
                                   "per NIR camera; frames past it are not "
                                   "saved and are counted")
        form.addRow("Memory limit", self.memory_box)
        col.addWidget(save_group)

        # -- buttons, status, log -------------------------------------------
        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start now", body)
        self.start_button.setToolTip("During a run: open every NIR window "
                                     "as if its start trigger had come")
        self.stop_button = QPushButton("Stop now", body)
        self.stop_button.setToolTip("During a run: close every open NIR "
                                    "window")
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        buttons.addStretch(1)
        col.addLayout(buttons)
        self.said_label = QLabel("", body)
        self.said_label.setWordWrap(True)
        col.addWidget(self.said_label)
        self.status_label = QLabel("", body)
        self.status_label.setWordWrap(True)
        col.addWidget(self.status_label)
        self.log_view = QPlainTextEdit(body)
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(140)
        col.addWidget(self.log_view)
        self._logged: Any = None
        self._cameras: Any = None

        self._fill_cameras()
        self._loading = False
        self._show_words()

        for nir, start, stop, _w in self.rows:
            for box in (nir, start, stop):
                box.currentTextChanged.connect(self._edited)
        self.unit_box.currentTextChanged.connect(self._edited)
        for spin in (self.pad_before_box, self.pad_after_box,
                     self.memory_box):
            spin.valueChanged.connect(self._edited)
        for box in (self.enabled_box, self.frames_box, self.max_box,
                    self.sum_box):
            box.toggled.connect(self._edited)
        self.start_button.clicked.connect(self.start_now)
        self.stop_button.clicked.connect(self.stop_now)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    # -- edits ------------------------------------------------------------
    def _fill_cameras(self) -> None:
        """Each box lists the connected frame cameras (any other name can
        be typed); what a box holds is kept."""
        names = self.plugin.frame_cameras()
        if names == self._cameras:
            return
        self._cameras = names
        was, self._loading = self._loading, True
        try:
            for row in self.rows:
                for box in row[:3]:
                    text = box.currentText()
                    box.clear()
                    box.addItems([NONE] + list(names))
                    box.setEditText(text)
        finally:
            self._loading = was

    def links_value(self) -> str:
        """The "links" setting the rows make: a row with a NIR camera and
        a start camera is a link; its stop left blank toggles."""
        links = []
        for nir, start, stop, _w in self.rows:
            n, a, b = (nir.currentText().strip(), start.currentText().strip(),
                       stop.currentText().strip())
            if n and a:
                links.append(core.Link(n, a, b or a))
        return core.links_text(links)

    def values(self) -> Dict[str, Any]:
        return {"enabled": self.enabled_box.isChecked(),
                "links": self.links_value(),
                "save_frames": self.frames_box.isChecked(),
                "save_max": self.max_box.isChecked(),
                "save_sum": self.sum_box.isChecked(),
                "unit": self.unit_box.currentText(),
                "pad_before": self.pad_before_box.value(),
                "pad_after": self.pad_after_box.value(),
                "memory_gb": self.memory_box.value()}

    def show_settings(self, s: Any) -> None:
        """Show settings `s` (a NirSettings) changed from outside the
        window — by a set-up — without saving them again."""
        was, self._loading = self._loading, True
        try:
            self.enabled_box.setChecked(s.enabled)
            links = s.link_list()
            for r, (nir, start, stop, _w) in enumerate(self.rows):
                link = links[r] if r < len(links) else None
                nir.setEditText(link.nir if link else "")
                start.setEditText(link.start if link else "")
                stop.setEditText(link.stop if link else "")
            self.frames_box.setChecked(s.save_frames)
            self.max_box.setChecked(s.save_max)
            self.sum_box.setChecked(s.save_sum)
            self.unit_box.setCurrentText(s.unit)
            self.pad_before_box.setValue(s.pad_before)
            self.pad_after_box.setValue(s.pad_after)
            self.memory_box.setValue(s.memory_gb)
        finally:
            self._loading = was
        self._show_words()

    def _edited(self, *_: Any) -> None:
        if self._loading:
            return
        why = self.plugin.update_settings(self.values())
        self.said_label.setText(why)
        self._show_words()
        self.status_label.setText(self._status_words())

    def _show_words(self) -> None:
        for nir, start, stop, words in self.rows:
            n, a, b = (nir.currentText().strip(), start.currentText().strip(),
                       stop.currentText().strip())
            if not n:
                words.setText("")
            elif not a:
                words.setText("choose the camera whose triggers start it")
            else:
                words.setText(core.Link(n, a, b or a).words())

    def start_now(self) -> str:
        said = self.plugin.window_now(True)
        self.said_label.setText(said)
        self.refresh()
        return said

    def stop_now(self) -> str:
        said = self.plugin.window_now(False)
        self.said_label.setText(said)
        self.refresh()
        return said

    # -- the readout ---------------------------------------------------------
    def _status_words(self) -> str:
        st = self.plugin.status()
        s = self.plugin.settings
        parts = []
        if st["running"]:
            total = sum(st["windows"].values())
            parts.append(f"run {st['run']}: {total} window(s)")
            parts.append("open: " + ", ".join(
                f"{k} window {v}" for k, v in st["open"].items())
                if st["open"] else "no window open")
            if st["triggers"]:
                parts.append("triggers seen: " + ", ".join(
                    f"{k} {v}" for k, v in st["triggers"].items()))
        elif not s.enabled:
            parts.append("off: tick \"Use in runs\" to link the next "
                         "triggered run")
        else:
            parts.append(s.problem() or f"ready: {s.words()}")
        if st["pending"]:
            parts.append(f"saving {st['pending']}")
        if st["saved"]:
            parts.append(f"{st['saved']} window(s) saved")
        if st["failed"]:
            parts.append(f"{st['failed']} failed ({st['last_error']})")
        return "; ".join(parts)

    def refresh(self) -> None:
        self._fill_cameras()
        running = bool(self.plugin.active)
        st = self.plugin.status()
        self.start_button.setEnabled(running)
        self.stop_button.setEnabled(running and bool(st["open"]))
        self.status_label.setText(self._status_words())
        lines = list(self.plugin.log)
        key = (len(lines), lines[-1] if lines else "")
        if key != self._logged:
            self.log_view.setPlainText("\n".join(lines))
            bar = self.log_view.verticalScrollBar()
            bar.setValue(bar.maximum())
            self._logged = key
