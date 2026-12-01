"""
typhon.buffer_pick's window: the serial port as this machine has it (port,
baud rate — the usual ones in the list, any other typed — data bits,
parity, stop bits, what ends a message), which messages pick, how much
before and after (frames or seconds), what is saved (the frames, a max
frame, a sum frame), the memory limit; Listen to the port, Pick now, and a
log of the messages and picks. Every edit is kept in the project at once;
a run in progress keeps the settings it started with.

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any, Dict

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from . import core

REFRESH_MS = 500
INTRO = ("Keeps the last frames of a triggered run in memory and saves the "
         "ones around each serial message, with a max and a sum frame if "
         "ticked. In Triggering use \"Triggered: snapshot\" from Software. "
         "Guide: docs/typhon_buffer_pick.md.")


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


def _show_row(form: QFormLayout, field: QWidget, shown: bool) -> None:
    if hasattr(form, "setRowVisible"):
        form.setRowVisible(field, shown)
        return
    field.setVisible(shown)
    label = form.labelForField(field)
    if label is not None:
        label.setVisible(shown)


class BufferPickPanel(QWidget):
    """The inner widget of Buffer and pick's window."""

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

        # -- which cameras ----------------------------------------------------
        self.cameras_group = QGroupBox("Buffer these cameras", body)
        self.cameras_group.setToolTip(
            "Unticked cameras run as they would without this plugin (a "
            "Basler on the PLC's trigger, for example). Event cameras such "
            "as an EVK4 are never buffered.")
        self.cameras_layout = QVBoxLayout(self.cameras_group)
        self.cameras_note = QLabel("", self.cameras_group)
        self.cameras_note.setWordWrap(True)
        self.cameras_layout.addWidget(self.cameras_note)
        self.camera_boxes: Dict[str, QCheckBox] = {}
        col.addWidget(self.cameras_group)

        # -- the port -------------------------------------------------------
        port_group = QGroupBox("Serial port (this machine's device)", body)
        self.port_form = form = QFormLayout(port_group)
        row = QHBoxLayout()
        self.port_box = QComboBox(port_group)
        self.port_box.setEditable(True)
        self.port_box.setToolTip("COM3, /dev/ttyUSB0 … or (simulated)")
        self.refresh_button = QPushButton("Refresh", port_group)
        row.addWidget(self.port_box, 1)
        row.addWidget(self.refresh_button)
        form.addRow("Port", row)
        self.baud_box = QComboBox(port_group)
        self.baud_box.setEditable(True)
        self.baud_box.addItems([str(b) for b in core.BAUD_RATES])
        self.baud_box.setValidator(QIntValidator(50, 20_000_000,
                                                 self.baud_box))
        self.baud_box.setToolTip("Pick a usual rate, or type any other "
                                 "(e.g. 250000)")
        self.baud_box.setCurrentText(str(s.baud))
        form.addRow("Baud rate", self.baud_box)
        self.bits_box = QComboBox(port_group)
        self.bits_box.addItems([str(b) for b in core.DATA_BITS])
        self.bits_box.setCurrentText(str(s.data_bits))
        form.addRow("Data bits", self.bits_box)
        self.parity_box = QComboBox(port_group)
        self.parity_box.addItems(list(core.PARITIES))
        self.parity_box.setCurrentText(s.parity)
        form.addRow("Parity", self.parity_box)
        self.stop_box = QComboBox(port_group)
        self.stop_box.addItems([str(b) for b in core.STOP_BITS])
        self.stop_box.setCurrentText(str(s.stop_bits))
        form.addRow("Stop bits", self.stop_box)
        self.ending_box = QComboBox(port_group)
        self.ending_box.addItems(list(core.ENDINGS) + [core.ENDING_CUSTOM])
        self.ending_box.setCurrentText(s.ending)
        form.addRow("A message ends with", self.ending_box)
        self.custom_edit = QLineEdit(s.custom_ending, port_group)
        self.custom_edit.setToolTip("Characters, or \\xHH (ETX is \\x03), "
                                    "\\r, \\n, \\t")
        form.addRow("Custom ending", self.custom_edit)
        self.sim_every = _spin(port_group, 0.1, 3600.0, s.simulated_every_s,
                               1, " s")
        form.addRow("Simulated: a message every", self.sim_every)
        self.sim_text = QLineEdit(s.simulated_text, port_group)
        form.addRow("Simulated message", self.sim_text)
        col.addWidget(port_group)

        # -- the pick -----------------------------------------------------------
        pick_group = QGroupBox("Which messages pick, and what", body)
        self.pick_form = pform = QFormLayout(pick_group)
        self.match_box = QComboBox(pick_group)
        self.match_box.addItems(list(core.MATCHES))
        self.match_box.setCurrentText(s.match)
        pform.addRow("Pick on", self.match_box)
        self.match_edit = QLineEdit(s.match_text, pick_group)
        self.match_edit.setPlaceholderText("e.g. TRIG or FAIL (case ignored)")
        pform.addRow("Text", self.match_edit)
        self.unit_box = QComboBox(pick_group)
        self.unit_box.addItems(list(core.UNITS))
        self.unit_box.setCurrentText(s.unit)
        pform.addRow("Count in", self.unit_box)
        self.before_box = _spin(pick_group, 0.0, 100000.0, s.before, 2)
        pform.addRow("Before the message", self.before_box)
        self.after_box = _spin(pick_group, 0.0, 100000.0, s.after, 2)
        pform.addRow("After the message", self.after_box)
        saves = QHBoxLayout()
        self.frames_box = QCheckBox("The frames", pick_group)
        self.frames_box.setChecked(s.save_frames)
        self.max_box = QCheckBox("Max frame", pick_group)
        self.max_box.setChecked(s.save_max)
        self.max_box.setToolTip("Each pixel's brightest value over the "
                                "picked frames (max.png)")
        self.sum_box = QCheckBox("Sum frame", pick_group)
        self.sum_box.setChecked(s.save_sum)
        self.sum_box.setToolTip("Each pixel's values added up: sum.tif "
                                "(32-bit, nothing overflows) and "
                                "sum_preview.png")
        for box in (self.frames_box, self.max_box, self.sum_box):
            saves.addWidget(box)
        pform.addRow("Save", saves)
        self.memory_box = _spin(pick_group, 0.05, 1024.0, s.memory_gb, 2,
                                " GB")
        self.memory_box.setToolTip("At most this much is held per camera; "
                                   "the oldest frames go first")
        pform.addRow("Memory limit", self.memory_box)
        col.addWidget(pick_group)

        # -- buttons, status, log -------------------------------------------
        buttons = QHBoxLayout()
        self.listen_button = QPushButton("Listen to the port", body)
        self.listen_button.setToolTip("Shows what the device sends, for "
                                      "two minutes; nothing is picked")
        self.send_button = QPushButton("Send a test message", body)
        self.pick_button = QPushButton("Pick now", body)
        self.pick_button.setToolTip("During a run: a pick as if a message "
                                    "had come")
        for b in (self.listen_button, self.send_button, self.pick_button):
            buttons.addWidget(b)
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

        self._fill_ports()
        self._loading = False
        self._show_rows()

        for box in (self.bits_box, self.parity_box, self.stop_box,
                    self.ending_box, self.match_box, self.unit_box):
            box.currentTextChanged.connect(self._edited)
        self.port_box.currentTextChanged.connect(self._edited)
        self.baud_box.currentTextChanged.connect(self._edited)
        for edit in (self.custom_edit, self.match_edit, self.sim_text):
            edit.editingFinished.connect(self._edited)
        for spin in (self.before_box, self.after_box, self.memory_box,
                     self.sim_every):
            spin.valueChanged.connect(self._edited)
        for box in (self.enabled_box, self.frames_box, self.max_box,
                    self.sum_box):
            box.toggled.connect(self._edited)
        self.refresh_button.clicked.connect(self._fill_ports)
        self.listen_button.clicked.connect(self.toggle_listen)
        self.send_button.clicked.connect(self.send_test)
        self.pick_button.clicked.connect(self.pick_now)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    # -- edits ------------------------------------------------------------
    def _fill_ports(self) -> None:
        was = self._loading
        self._loading = True
        current = self.plugin.settings.port
        self.port_box.clear()
        ports = self.plugin.serial_ports()
        self.port_box.addItems(ports)
        if current and current not in ports:
            self.port_box.addItem(current)
        self.port_box.setCurrentText(current)
        self._loading = was

    def _fill_cameras(self) -> None:
        """One box per connected frame camera; built again when the rig's
        cameras change."""
        names = self.plugin.frame_cameras()
        if names == list(self.camera_boxes):
            return
        for box in self.camera_boxes.values():
            self.cameras_layout.removeWidget(box)
            box.deleteLater()
        self.camera_boxes = {}
        chosen = self.plugin.settings.chosen()
        for name in names:
            box = QCheckBox(name, self.cameras_group)
            box.setChecked(not chosen or name in chosen)
            box.toggled.connect(self._cameras_edited)
            self.cameras_layout.addWidget(box)
            self.camera_boxes[name] = box
        self.cameras_note.setText(
            "" if names else "No frame camera connected. Every triggered "
            "frame camera is buffered until some are unticked here.")

    def cameras_value(self) -> str:
        """The "cameras" setting the boxes make: "" for all ticked (and
        cameras connected later), the ticked names, or "(none)"."""
        boxes = self.camera_boxes
        ticked = [n for n, b in boxes.items() if b.isChecked()]
        if not boxes or len(ticked) == len(boxes):
            return ""
        return ",".join(ticked) if ticked else "(none)"

    def _cameras_edited(self, *_: Any) -> None:
        if self._loading:
            return
        why = self.plugin.update_settings({"cameras": self.cameras_value()})
        self.said_label.setText(why)

    def values(self) -> Dict[str, Any]:
        return {"enabled": self.enabled_box.isChecked(),
                "port": self.port_box.currentText().strip(),
                "baud": self.baud_box.currentText().strip(),
                "data_bits": int(self.bits_box.currentText()),
                "parity": self.parity_box.currentText(),
                "stop_bits": int(self.stop_box.currentText()),
                "ending": self.ending_box.currentText(),
                "custom_ending": self.custom_edit.text(),
                "match": self.match_box.currentText(),
                "match_text": self.match_edit.text(),
                "unit": self.unit_box.currentText(),
                "before": self.before_box.value(),
                "after": self.after_box.value(),
                "save_frames": self.frames_box.isChecked(),
                "save_max": self.max_box.isChecked(),
                "save_sum": self.sum_box.isChecked(),
                "memory_gb": self.memory_box.value(),
                "simulated_every_s": self.sim_every.value(),
                "simulated_text": self.sim_text.text()}

    def _edited(self, *_: Any) -> None:
        if self._loading:
            return
        self._show_rows()
        why = self.plugin.update_settings(self.values())
        self.said_label.setText(why)
        self.status_label.setText(self._status_words())

    def _show_rows(self) -> None:
        simulated = self.port_box.currentText().strip() == core.SIMULATED_PORT
        _show_row(self.port_form, self.custom_edit,
                  self.ending_box.currentText() == core.ENDING_CUSTOM)
        _show_row(self.port_form, self.sim_every, simulated)
        _show_row(self.port_form, self.sim_text, simulated)
        _show_row(self.pick_form, self.match_edit,
                  self.match_box.currentText() == core.MATCH_TEXT)
        decimals = 0 if self.unit_box.currentText() == core.UNIT_FRAMES else 2
        suffix = " frames" if decimals == 0 else " s"
        for spin in (self.before_box, self.after_box):
            spin.blockSignals(True)
            spin.setDecimals(decimals)
            spin.setSuffix(suffix)
            spin.blockSignals(False)
        self.send_button.setVisible(simulated)

    # -- buttons -------------------------------------------------------------
    def toggle_listen(self) -> str:
        if self.plugin.listening:
            self.plugin.stop_listening()
            said = "stopped listening"
        else:
            said = self.plugin.listen()
        self.said_label.setText(said)
        self.refresh()
        return said

    def send_test(self) -> str:
        said = self.plugin.send_test()
        self.said_label.setText(said)
        return said

    def pick_now(self) -> str:
        said = self.plugin.pick_now()
        self.said_label.setText(said)
        self.refresh()
        return said

    # -- the readout ---------------------------------------------------------
    def _status_words(self) -> str:
        st = self.plugin.status()
        parts = []
        if st["running"]:
            parts.append(f"run {st['run']}: {st['picks']} pick(s)")
            for cam, (n, size) in st["buffers"].items():
                parts.append(f"{cam}: {n} frames held "
                             f"({size / (1 << 20):.0f} MB)")
        elif st["listening"]:
            parts.append("listening (nothing is picked outside a run)")
        else:
            problem = self.plugin.settings.problem()
            if not self.plugin.settings.enabled:
                parts.append("off: tick \"Use in runs\" to buffer the next "
                             "triggered run")
            else:
                parts.append(problem or
                             f"ready: {self.plugin.settings.words()}")
        if st["pending"]:
            parts.append(f"saving {st['pending']}")
        if st["saved"]:
            parts.append(f"{st['saved']} pick(s) saved")
        if st["failed"]:
            parts.append(f"{st['failed']} failed ({st['last_error']})")
        return "; ".join(parts)

    def refresh(self) -> None:
        self._fill_cameras()
        self.listen_button.setText("Stop listening" if self.plugin.listening
                                   else "Listen to the port")
        self.listen_button.setEnabled(self.plugin.listener is None)
        self.pick_button.setEnabled(self.plugin.listener is not None)
        self.status_label.setText(self._status_words())
        lines = list(self.plugin.log)
        key = (len(lines), lines[-1] if lines else "")
        if key != self._logged:
            self.log_view.setPlainText("\n".join(lines))
            bar = self.log_view.verticalScrollBar()
            bar.setValue(bar.maximum())
            self._logged = key
