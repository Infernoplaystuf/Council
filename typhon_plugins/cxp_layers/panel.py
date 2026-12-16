"""
typhon.cxp_layers's window: the camera, the save folder, the frame
grabber's input, debounce and cooldown, how many frames a second to save
and in what, Arm / Disarm, Pulse now, what is happening (read again four
times a second while shown) and the log (plugin.py says how it works).

Qt widgets only (QtCore, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

REFRESH_MS = 250
INTRO = ("Wire the pulse into the CXP frame grabber's DB15 I/O (FrontGPI2 "
         "by default). Once armed, pulse 1 starts saving frames into "
         "LayerNNNN, pulse 2 stops, pulse 3 starts the next layer. Typhon's "
         "own settings run the camera (Triggered: Off, Frame rate); this "
         "plugin only sets the grabber's trigger input, and puts it back at "
         "Disarm.")
FORMATS = (("PNG (as the script)", "png"), ("TIFF (faster, bigger)", "tiff"))


class CxpLayersPanel(QWidget):
    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("cxp_layers_panel")
        self.plugin = plugin
        self.seen = 0
        self._loading = True
        v = plugin.values
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.camera = QComboBox(self)
        self.camera.setObjectName("cxp_layers_camera")
        form.addRow("Camera", self.camera)
        row = QHBoxLayout()
        self.folder = QLineEdit(str(v["folder"]), self)
        self.folder.setObjectName("cxp_layers_folder")
        self.folder.setPlaceholderText(r"e.g. Y:\Duning Data\DemoCXPAcquisition")
        self.browse = QPushButton("Browse…", self)
        self.browse.setObjectName("cxp_layers_browse")
        row.addWidget(self.folder, 1)
        row.addWidget(self.browse)
        form.addRow("Save layers in", row)
        self.input = QComboBox(self)
        self.input.setObjectName("cxp_layers_input")
        self.input.setEditable(True)
        self.input.addItem(str(v["input"]))
        form.addRow("Grabber input", self.input)
        self.debounce = QDoubleSpinBox(self)
        self.debounce.setObjectName("cxp_layers_debounce")
        self.debounce.setRange(0.0, 10000.0)
        self.debounce.setDecimals(1)
        self.debounce.setSuffix(" ms")
        self.debounce.setValue(float(v["debounce_ms"]))
        form.addRow("Grabber debounce", self.debounce)
        self.cooldown = QDoubleSpinBox(self)
        self.cooldown.setObjectName("cxp_layers_cooldown")
        self.cooldown.setRange(0.0, 3600.0)
        self.cooldown.setDecimals(2)
        self.cooldown.setSuffix(" s")
        self.cooldown.setValue(float(v["cooldown_s"]))
        form.addRow("Ignore pulses within", self.cooldown)
        self.area = QCheckBox("Also set the grabber's area trigger to "
                              "External / Active (as the script did)", self)
        self.area.setObjectName("cxp_layers_area")
        self.area.setChecked(bool(v["area_trigger"]))
        form.addRow("", self.area)
        self.fps = QDoubleSpinBox(self)
        self.fps.setObjectName("cxp_layers_fps")
        self.fps.setRange(0.0, 1000.0)
        self.fps.setDecimals(2)
        self.fps.setSpecialValueText("Every frame")
        self.fps.setSuffix(" a second")
        self.fps.setValue(float(v["max_fps"]))
        form.addRow("Save at most", self.fps)
        self.format = QComboBox(self)
        self.format.setObjectName("cxp_layers_format")
        for label, _key in FORMATS:
            self.format.addItem(label)
        self.format.setCurrentIndex(
            [k for _l, k in FORMATS].index(v["format"]))
        form.addRow("Save as", self.format)
        layout.addLayout(form)

        row = QHBoxLayout()
        self.arm = QPushButton("Arm", self)
        self.arm.setObjectName("cxp_layers_arm")
        self.disarm = QPushButton("Disarm", self)
        self.disarm.setObjectName("cxp_layers_disarm")
        self.pulse = QPushButton("Pulse now", self)
        self.pulse.setObjectName("cxp_layers_pulse")
        self.pulse.setToolTip("Does what a pulse on the cable does (start, "
                              "then stop), cooldown included.")
        for button in (self.arm, self.disarm, self.pulse):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.state = QLabel("", self)
        self.state.setObjectName("cxp_layers_state")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.log = QPlainTextEdit(self)
        self.log.setObjectName("cxp_layers_log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1000)
        layout.addWidget(self.log, 1)

        self.folder.editingFinished.connect(self.changed)
        self.input.currentTextChanged.connect(self.changed)
        for box in (self.debounce, self.cooldown, self.fps):
            box.valueChanged.connect(self.changed)
        self.area.toggled.connect(self.changed)
        self.format.currentIndexChanged.connect(self.changed)
        self.camera.currentIndexChanged.connect(self.on_camera)
        self.browse.clicked.connect(self.on_browse)
        self.arm.clicked.connect(self.on_arm)
        self.disarm.clicked.connect(self.on_disarm)
        self.pulse.clicked.connect(self.on_pulse)
        self._loading = False
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event: Any) -> None:              # noqa: N802
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event: Any) -> None:              # noqa: N802
        super().hideEvent(event)
        self.timer.stop()

    def chosen(self) -> str:
        return self.camera.currentText()

    def values(self) -> dict:
        return {
            "folder": self.folder.text(),
            "input": self.input.currentText(),
            "debounce_ms": self.debounce.value(),
            "cooldown_s": self.cooldown.value(),
            "area_trigger": self.area.isChecked(),
            "max_fps": self.fps.value(),
            "format": FORMATS[self.format.currentIndex()][1],
        }

    def changed(self, *_args: Any) -> None:
        if self._loading:
            return
        self.plugin.set_values(self.values())

    def on_camera(self, *_args: Any) -> None:
        """The chosen camera's grabber inputs in the drop-down."""
        if self._loading:
            return
        name = self.chosen()
        try:
            grabber = self.plugin.grabber_for(name) if name else None
            inputs = grabber.inputs() if grabber is not None else ()
        except Exception:                                 # noqa: BLE001
            inputs = ()
        if inputs:
            current = self.input.currentText()
            self._loading = True
            self.input.clear()
            self.input.addItems(list(inputs))
            self.input.setCurrentText(current)
            self._loading = False

    def on_browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Save layers in",
                                                self.folder.text())
        if path:
            self.folder.setText(path)
            self.changed()

    def on_arm(self) -> None:
        self.changed()
        why = self.plugin.arm(self.chosen())
        if why:
            self.log.appendPlainText(why)
        self.refresh()

    def on_disarm(self) -> None:
        self.plugin.disarm()
        self.refresh()

    def on_pulse(self) -> None:
        if self.plugin.pulse_now() is None and self.plugin.armed:
            self.log.appendPlainText("Pulse ignored (within the cooldown).")
        self.refresh()

    def _cameras(self) -> None:
        names = self.plugin.cameras()
        have = [self.camera.itemText(i) for i in range(self.camera.count())]
        if names == have:
            return
        current = self.chosen() or self.plugin.values.get("camera", "")
        self._loading = True
        self.camera.clear()
        self.camera.addItems(names)
        if current in names:
            self.camera.setCurrentText(current)
        self._loading = False
        self.on_camera()

    def refresh(self) -> None:
        try:
            self._cameras()
        except Exception:                                 # noqa: BLE001
            pass
        s = self.plugin.status()
        armed = bool(s["armed"])
        if not armed:
            text = ("Not armed." if self.camera.count()
                    else "No Basler camera connected.")
        else:
            where = (f"grabber pulses: {s['hw_pulses']}" if s["grabber"]
                     else "no grabber counter: Pulse now only")
            doing = (f"SAVING {s['layer']}: {s['layer_saved']} frames"
                     + (f", {s['layer_dropped']} dropped"
                        if s["layer_dropped"] else "")
                     if s["layer"] else
                     f"waiting for a pulse to start Layer"
                     f"{s['next_layer']:04d}")
            text = (f"Armed on {s['camera']} ({where}). {doing}. "
                    f"Pulses used {s['pulses_used']}, ignored "
                    f"{s['pulses_ignored']}; {s['total_saved']} frames "
                    f"saved in all.")
        self.state.setText(text)
        self.arm.setEnabled(not armed)
        self.disarm.setEnabled(armed)
        self.pulse.setEnabled(armed)
        for box in (self.camera, self.folder, self.browse, self.input,
                    self.debounce, self.cooldown, self.area, self.fps,
                    self.format):
            box.setEnabled(not armed)
        fresh, self.seen = self.plugin.new_lines(self.seen)
        for line in fresh:
            self.log.appendPlainText(line)
