"""
typhon.plc's "Exposure from the PLC" section (exposure.py; Andy, 1 December
2026): each frame camera's mode (one picture per pulse, expose while the
signal is on, start / stop with the frames added up), the start and stop
count registers, the max time and what a start / stop exposure saves.
Every edit is kept in the project at once (plugin.update_exposure,
plugin.set_exposure_mode).

Qt widgets only (QtCore, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any, Dict

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QWidget)

from . import exposure as ex

INTRO = ("What each camera's PLC signal means. One picture per pulse is "
         "Typhon as it is. Expose while on (A): one PLC output held on for "
         "the exposure; set the camera's ExposureMode to TriggerWidth in "
         "the pylon Viewer and save it as its startup set (Typhon cannot "
         "set or read it, and editing the Exposure box sets it back to "
         "Timed). Start / stop (B): the PLC adds 1 to the start register "
         "when an exposure starts and 1 to the stop register when it stops; "
         "the frames between are added up into one picture.")


class ExposurePanel(QGroupBox):
    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__("Exposure from the PLC, per camera", parent)
        self.setObjectName("plc_exposure")
        self.plugin = plugin
        s = plugin.exposure
        form = QFormLayout(self)
        self.form = form
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        form.addRow(intro)
        self.cameras_box = QWidget(self)
        self.cameras_layout = QFormLayout(self.cameras_box)
        self.cameras_layout.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.cameras_box)
        self.combos: Dict[str, QComboBox] = {}
        self.cameras_button = QPushButton("Cameras now", self)
        self.cameras_button.setObjectName("btn_plc_exposure_cameras")
        self.cameras_button.setToolTip("List the cameras connected now.")
        self.cameras_button.clicked.connect(self.list_cameras)
        form.addRow("", self.cameras_button)

        self.start_register = QLineEdit(s.start_register, self)
        self.stop_register = QLineEdit(s.stop_register, self)
        regs = QWidget(self)
        lay = QHBoxLayout(regs)
        lay.setContentsMargins(0, 0, 0, 0)
        for text, w in (("start count", self.start_register),
                        ("stop count", self.stop_register)):
            lay.addWidget(QLabel(text, regs))
            lay.addWidget(w)
        lay.addStretch(1)
        regs.setToolTip("Holding registers the ladder adds 1 to when an "
                        "exposure starts and when it stops (MHR6, MHR7). "
                        "Mode A uses them to check every exposure made a "
                        "picture; leave them as they are if unused.")
        form.addRow("Registers", regs)
        self.max_s = QDoubleSpinBox(self)
        self.max_s.setRange(0.1, 86400.0)
        self.max_s.setDecimals(1)
        self.max_s.setSuffix(" s")
        self.max_s.setValue(s.max_s)
        self.max_s.setKeyboardTracking(False)
        self.max_s.setToolTip("A start whose stop does not come in this "
                              "long is ended and saved. Mode A: the ladder "
                              "must turn the output off itself.")
        form.addRow("Max time", self.max_s)
        self.save_sum = QCheckBox("sum (32-bit TIFF)", self)
        self.save_sum.setChecked(s.save_sum)
        self.save_max = QCheckBox("max", self)
        self.save_max.setChecked(s.save_max)
        self.save_frames = QCheckBox("every frame", self)
        self.save_frames.setChecked(s.save_frames)
        keep = QWidget(self)
        klay = QHBoxLayout(keep)
        klay.setContentsMargins(0, 0, 0, 0)
        for w in (self.save_sum, self.save_max, self.save_frames):
            klay.addWidget(w)
        klay.addStretch(1)
        form.addRow("Start / stop saves", keep)
        self.memory = QDoubleSpinBox(self)
        self.memory.setRange(0.05, 256.0)
        self.memory.setDecimals(2)
        self.memory.setSuffix(" GB")
        self.memory.setValue(s.memory_gb)
        self.memory.setKeyboardTracking(False)
        self.memory.setToolTip("Frames waiting to be added up are let go "
                               "(and counted) past this much memory.")
        form.addRow("Memory limit", self.memory)
        self.info = QLabel("", self)
        self.info.setObjectName("plc_exposure_info")
        self.info.setWordWrap(True)
        form.addRow(self.info)

        for w in (self.start_register, self.stop_register):
            w.editingFinished.connect(self.save)
        for w in (self.max_s, self.memory):
            w.valueChanged.connect(self.save)
        for w in (self.save_sum, self.save_max, self.save_frames):
            w.toggled.connect(self.save)
        self.list_cameras()
        self.refresh()

    def values(self) -> Dict[str, Any]:
        return {"start_register": self.start_register.text().strip(),
                "stop_register": self.stop_register.text().strip(),
                "max_s": self.max_s.value(),
                "memory_gb": self.memory.value(),
                "save_sum": self.save_sum.isChecked(),
                "save_max": self.save_max.isChecked(),
                "save_frames": self.save_frames.isChecked()}

    def save(self, *_: Any) -> None:
        why = self.plugin.update_exposure(self.values())
        self.info.setText(f"Not kept in the project: {why}" if why else "")
        self.refresh()

    # -- the cameras ------------------------------------------------------------
    def list_cameras(self) -> None:
        """A mode box per frame camera connected now, and per camera that
        already has a mode (kept while it is away)."""
        names = list(self.plugin.frame_cameras())
        for code in (ex.CODE_WIDTH, ex.CODE_WINDOW):
            for cam in self.plugin.exposure.cameras(code):
                if cam not in names:
                    names.append(cam)
        while self.cameras_layout.rowCount():
            self.cameras_layout.removeRow(0)
        self.combos = {}
        for cam in names:
            box = QComboBox(self.cameras_box)
            box.setObjectName(f"plc_exposure_{cam}")
            for code in ex.CODES:
                box.addItem(ex.LABELS[code], code)
            box.setCurrentIndex(ex.CODES.index(
                self.plugin.exposure.mode_of(cam)))
            box.currentIndexChanged.connect(
                lambda _i, c=cam, b=box: self.set_mode(c, b))
            self.cameras_layout.addRow(cam, box)
            self.combos[cam] = box
        if not names:
            self.cameras_layout.addRow(QLabel("No frame camera connected: "
                                              "connect one, then press "
                                              "Cameras now.",
                                              self.cameras_box))

    def set_mode(self, camera: str, box: QComboBox) -> None:
        why = self.plugin.set_exposure_mode(camera, box.currentData())
        self.info.setText(f"Not kept in the project: {why}" if why else "")
        self.refresh()

    def refresh(self) -> None:
        if self.info.text().startswith("Not kept"):
            return
        s = self.plugin.exposure
        parts = []
        why = s.problem(self.plugin.settings,
                        bool(s.cameras(ex.CODE_WINDOW)))
        if why:
            parts.append(f"to do: {why}")
        run = self.plugin.exp_run
        if run is not None:
            out = run.summary()
            parts.append(f"this run: {out['exposures']} exposure(s)"
                         + (", one open now" if run.is_open() else ""))
        elif self.plugin.exp_last.get("words"):
            parts.append(f"last run: {self.plugin.exp_last['words']}")
        self.info.setText(" · ".join(parts))
