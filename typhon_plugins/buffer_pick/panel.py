"""
typhon.buffer_pick's window: the serial port as this machine has it (port,
baud rate — the usual ones in the list, any other typed — data bits,
parity, stop bits, what ends a message), which messages pick, how much
before and after (frames or seconds), what is saved (the frames, a max
frame, a sum frame), the memory limit; Listen to the port, Pick now, and a
log of the messages and picks. Or (15 December 2026) every frame from a
start to a stop: two serial messages, or a camera's input line going on
and then off; Start now and Stop now. Or (21 December 2026) pulse codes on
one line: three rows of length (ms) and tolerance (±%) for capture now,
start acquisition and end acquisition, the least gap, what a capture
keeps, Learn, and the last pulses. Every edit is kept in the project at once;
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
         "ones around each serial message, or every frame from a start to "
         "a stop (two serial messages, or a camera input line going on then "
         "off), or acts on pulse codes on one line (capture now, start, "
         "end, told apart by pulse length), or on arm codes (a short "
         "pulse arms a capture, a longer one a recording, done by the next "
         "pulse: an Optris recording becomes a video), with a max and a "
         "sum frame if "
         "ticked. In Triggering use "
         "\"Triggered: snapshot\" from Software. "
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
        # -- what a pick is ---------------------------------------------------
        mode_group = QGroupBox("What a pick is", body)
        self.mode_form = mform = QFormLayout(mode_group)
        self.mode_box = QComboBox(mode_group)
        self.mode_box.addItems(list(core.MODES))
        self.mode_box.setCurrentText(s.mode)
        self.mode_box.setToolTip(
            "Frames around one message: a set number before and after it. "
            "Everything from a start to a stop: every frame in between, "
            "written to disk as it comes")
        mform.addRow("Save", self.mode_box)
        self.from_box = QComboBox(mode_group)
        self.from_box.addItems(list(core.WINDOW_SOURCES))
        self.from_box.setCurrentText(s.window_from)
        mform.addRow("Start and stop come from", self.from_box)
        self.start_edit = QLineEdit(s.start_text, mode_group)
        self.start_edit.setPlaceholderText("e.g. START (case ignored)")
        self.start_edit.setToolTip("A message containing this opens the "
                                   "window. The same text as the stop "
                                   "makes each message toggle it")
        mform.addRow("Start message contains", self.start_edit)
        self.stop_edit = QLineEdit(s.stop_text, mode_group)
        self.stop_edit.setPlaceholderText("e.g. STOP (case ignored)")
        mform.addRow("Stop message contains", self.stop_edit)
        self.line_camera_box = QComboBox(mode_group)
        self.line_camera_box.setToolTip(
            "The camera whose input line is wired to the start/stop signal "
            "(it need not be one that is buffered). Blank: the first "
            "buffered camera")
        mform.addRow("Camera with the line", self.line_camera_box)
        self.line_box = QComboBox(mode_group)
        self.line_box.setEditable(True)
        self.line_box.setToolTip("The camera's input line (Line1, Line3 "
                                 "...); not one set to Output")
        mform.addRow("Input line", self.line_box)
        self.active_box = QComboBox(mode_group)
        self.active_box.addItems(list(core.LINE_ACTIVE))
        self.active_box.setCurrentText(s.line_active)
        self.active_box.setToolTip("High: the window opens when the line "
                                   "goes high and closes when it goes low. "
                                   "Low: the other way round")
        mform.addRow("Window is open while the line is", self.active_box)
        self.pad_before_box = _spin(mode_group, 0.0, 100000.0, s.pad_before,
                                    2)
        self.pad_before_box.setToolTip("Taken from the buffer when the "
                                       "start comes")
        mform.addRow("Also keep before the start", self.pad_before_box)
        self.pad_after_box = _spin(mode_group, 0.0, 100000.0, s.pad_after, 2)
        mform.addRow("Also keep after the stop", self.pad_after_box)
        col.addWidget(mode_group)

        # -- pulse codes ------------------------------------------------------
        self.codes_group = QGroupBox("Pulse codes (one wire)", body)
        cform = QFormLayout(self.codes_group)
        codes_intro = QLabel(
            "Each pulse on the line is timed from on to off and matched to "
            "a code. It acts from the moment the pulse started, so its "
            "length adds no delay to what is saved.", self.codes_group)
        codes_intro.setWordWrap(True)
        cform.addRow(codes_intro)
        self.codes_intro = codes_intro
        self.code_ms: Dict[str, QDoubleSpinBox] = {}
        self.code_tol: Dict[str, QDoubleSpinBox] = {}
        #: each code's row (a widget, so it can be shown or hidden)
        self.code_rows: Dict[str, QWidget] = {}
        for code in core.CODES + core.ARM_CODES:
            holder = QWidget(self.codes_group)
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            ms = _spin(holder, 0.0, 100000.0,
                       float(getattr(s, f"{code}_ms")), 1, " ms")
            tol = _spin(holder, 0.0, 95.0,
                        float(getattr(s, f"{code}_tol")), 0, " %")
            tol.setPrefix("± ")
            row.addWidget(ms, 1)
            row.addWidget(tol, 1)
            self.code_ms[code], self.code_tol[code] = ms, tol
            self.code_rows[code] = holder
            cform.addRow(core.CODE_WORDS.get(code) or core.ARM_WORDS[code],
                         holder)
        self.codes_form = cform
        # Arm codes (21 December 2026): what the next pulse does, and where
        self.arm_timeout_box = _spin(self.codes_group, 0.1, 3600.0,
                                     s.arm_timeout_s, 1, " s")
        self.arm_timeout_box.setToolTip("An arm with no pulse after it "
                                        "within this time is dropped")
        cform.addRow("An arm waits at most", self.arm_timeout_box)
        self.capture_on_edit = QLineEdit(s.capture_cameras, self.codes_group)
        self.capture_on_edit.setPlaceholderText("every buffered camera")
        self.capture_on_edit.setToolTip(
            "Camera slots the capture is taken on, comma separated (cam1, "
            "cam2 ...); empty: every buffered camera")
        cform.addRow("Capture on", self.capture_on_edit)
        self.record_on_edit = QLineEdit(s.record_cameras, self.codes_group)
        self.record_on_edit.setPlaceholderText("every buffered camera")
        self.record_on_edit.setToolTip(
            "Camera slots that record from the armed pulse's rising edge "
            "to its falling edge (the Optris and the NIR camera); empty: "
            "every buffered camera")
        cform.addRow("Record on", self.record_on_edit)
        self.recording_picture_box = QCheckBox(
            "Put each Optris recording's summed picture beside its frames "
            "(slider, filmstrip, Multicam)", self.codes_group)
        self.recording_picture_box.setChecked(s.recording_picture)
        cform.addRow(self.recording_picture_box)
        self.gap_box = _spin(self.codes_group, 0.0, 10000.0, s.min_gap_ms,
                             1, " ms")
        self.gap_box.setToolTip("A pulse starting sooner than this after "
                                "the last one ended is ignored (0: no "
                                "limit)")
        cform.addRow("Least gap between pulses", self.gap_box)
        self.cap_before_box = _spin(self.codes_group, 0.0, 100000.0,
                                    s.capture_before, 2)
        self.cap_before_box.setToolTip("Frames handed over before the "
                                       "capture pulse started (from the "
                                       "buffer)")
        cform.addRow("Capture keeps before", self.cap_before_box)
        self.cap_after_box = _spin(self.codes_group, 0.0, 100000.0,
                                   s.capture_after, 2)
        self.cap_after_box.setToolTip("Frames handed over from the capture "
                                      "pulse's start on (1 frame: the "
                                      "first after it)")
        cform.addRow("Capture keeps from the pulse on", self.cap_after_box)
        learn_row = QHBoxLayout()
        self.learn_button = QPushButton("Learn (20 s)", self.codes_group)
        self.learn_button.setToolTip(
            "Between runs: times the pulses on the line for 20 seconds. "
            "Send each kind a few times")
        self.use_learned_button = QPushButton("Use learned lengths",
                                              self.codes_group)
        learn_row.addWidget(self.learn_button)
        learn_row.addWidget(self.use_learned_button)
        cform.addRow(learn_row)
        self.learn_label = QLabel("", self.codes_group)
        self.learn_label.setWordWrap(True)
        cform.addRow(self.learn_label)
        self.pulses_view = QPlainTextEdit(self.codes_group)
        self.pulses_view.setReadOnly(True)
        self.pulses_view.setMaximumHeight(110)
        self.pulses_view.setPlaceholderText("The last pulses of a run")
        cform.addRow(self.pulses_view)
        col.addWidget(self.codes_group)

        port_group = QGroupBox("Serial port (this machine's device)", body)
        self.port_group = port_group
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
        self.pick_group = pick_group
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
        self.start_button = QPushButton("Start now", body)
        self.start_button.setToolTip("During a run: open a window as if "
                                     "the start had come")
        self.stop_button = QPushButton("Stop now", body)
        self.stop_button.setToolTip("During a run: close the open window "
                                    "as if the stop had come")
        for b in (self.listen_button, self.send_button, self.pick_button,
                  self.start_button, self.stop_button):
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
        self._was_learning = False

        self._fill_ports()
        self._fill_line_cameras()
        self._loading = False
        self._show_rows()

        for box in (self.bits_box, self.parity_box, self.stop_box,
                    self.ending_box, self.match_box, self.unit_box,
                    self.mode_box, self.from_box, self.active_box,
                    self.line_box):
            box.currentTextChanged.connect(self._edited)
        self.port_box.currentTextChanged.connect(self._edited)
        self.baud_box.currentTextChanged.connect(self._edited)
        self.line_camera_box.currentTextChanged.connect(
            self._line_camera_edited)
        for edit in (self.custom_edit, self.match_edit, self.sim_text,
                     self.start_edit, self.stop_edit, self.capture_on_edit,
                     self.record_on_edit):
            edit.editingFinished.connect(self._edited)
        for spin in (self.before_box, self.after_box, self.memory_box,
                     self.sim_every, self.pad_before_box,
                     self.pad_after_box, self.gap_box, self.cap_before_box,
                     self.cap_after_box, self.arm_timeout_box,
                     *self.code_ms.values(),
                     *self.code_tol.values()):
            spin.valueChanged.connect(self._edited)
        for box in (self.enabled_box, self.frames_box, self.max_box,
                    self.sum_box, self.recording_picture_box):
            box.toggled.connect(self._edited)
        self.refresh_button.clicked.connect(self._fill_ports)
        self.listen_button.clicked.connect(self.toggle_listen)
        self.send_button.clicked.connect(self.send_test)
        self.pick_button.clicked.connect(self.pick_now)
        self.start_button.clicked.connect(self.start_now)
        self.stop_button.clicked.connect(self.stop_now)
        self.learn_button.clicked.connect(self.learn)
        self.use_learned_button.clicked.connect(self.use_learned)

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

    def _fill_line_cameras(self) -> None:
        """The cameras whose line may be watched, and that camera's lines."""
        was = self._loading
        self._loading = True
        current = self.plugin.settings.line_camera
        names = [""] + self.plugin.frame_cameras()
        if current and current not in names:
            names.append(current)
        if [self.line_camera_box.itemText(i) for i in
                range(self.line_camera_box.count())] != names:
            self.line_camera_box.clear()
            self.line_camera_box.addItems(names)
        self.line_camera_box.setCurrentText(current)
        self._fill_lines()
        self._loading = was

    def _fill_lines(self) -> None:
        was = self._loading
        self._loading = True
        current = self.plugin.settings.line
        lines = self.plugin.camera_lines(
            self.line_camera_box.currentText().strip())
        if current and current not in lines:
            lines = lines + [current]
        self.line_box.clear()
        self.line_box.addItems(lines)
        self.line_box.setCurrentText(current)
        self._loading = was

    def _line_camera_edited(self, *_: Any) -> None:
        if self._loading:
            return
        self.plugin.update_settings(
            {"line_camera": self.line_camera_box.currentText().strip()})
        self._fill_lines()
        self._edited()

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
        self._fill_line_cameras()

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
                "simulated_text": self.sim_text.text(),
                "mode": self.mode_box.currentText(),
                "window_from": self.from_box.currentText(),
                "start_text": self.start_edit.text(),
                "stop_text": self.stop_edit.text(),
                "line_camera": self.line_camera_box.currentText().strip(),
                "line": self.line_box.currentText().strip(),
                "line_active": self.active_box.currentText(),
                "pad_before": self.pad_before_box.value(),
                "pad_after": self.pad_after_box.value(),
                "min_gap_ms": self.gap_box.value(),
                "capture_before": self.cap_before_box.value(),
                "capture_after": self.cap_after_box.value(),
                "arm_timeout_s": self.arm_timeout_box.value(),
                "capture_cameras": self.capture_on_edit.text().strip(),
                "record_cameras": self.record_on_edit.text().strip(),
                "recording_picture": self.recording_picture_box.isChecked(),
                **{f"{c}_ms": b.value() for c, b in self.code_ms.items()},
                **{f"{c}_tol": b.value() for c, b in self.code_tol.items()}}

    def _widgets(self) -> Dict[str, Any]:
        """Each setting's widget, by the key values() gives it."""
        return {"enabled": self.enabled_box, "port": self.port_box,
                "baud": self.baud_box, "data_bits": self.bits_box,
                "parity": self.parity_box, "stop_bits": self.stop_box,
                "ending": self.ending_box, "custom_ending": self.custom_edit,
                "match": self.match_box, "match_text": self.match_edit,
                "unit": self.unit_box, "before": self.before_box,
                "after": self.after_box, "save_frames": self.frames_box,
                "save_max": self.max_box, "save_sum": self.sum_box,
                "memory_gb": self.memory_box,
                "simulated_every_s": self.sim_every,
                "simulated_text": self.sim_text, "mode": self.mode_box,
                "window_from": self.from_box, "start_text": self.start_edit,
                "stop_text": self.stop_edit,
                "line_camera": self.line_camera_box, "line": self.line_box,
                "line_active": self.active_box,
                "pad_before": self.pad_before_box,
                "pad_after": self.pad_after_box, "min_gap_ms": self.gap_box,
                "capture_before": self.cap_before_box,
                "capture_after": self.cap_after_box,
                "arm_timeout_s": self.arm_timeout_box,
                "capture_cameras": self.capture_on_edit,
                "record_cameras": self.record_on_edit,
                "recording_picture": self.recording_picture_box,
                **{f"{c}_ms": b for c, b in self.code_ms.items()},
                **{f"{c}_tol": b for c, b in self.code_tol.items()}}

    def show_settings(self, s: Any) -> None:
        """Show settings `s` (a PickSettings) changed from outside the
        window — by a set-up — without saving them again."""
        values = s.values()
        was, self._loading = self._loading, True
        try:
            for key, widget in self._widgets().items():
                if key not in values:
                    continue
                value = values[key]
                if isinstance(widget, QCheckBox):
                    widget.setChecked(bool(value))
                elif isinstance(widget, QComboBox):
                    text = str(value)
                    if widget.isEditable():
                        widget.setEditText(text)
                    elif widget.findText(text) >= 0:
                        widget.setCurrentText(text)
                elif isinstance(widget, QDoubleSpinBox):
                    widget.setValue(float(value))
                elif isinstance(widget, QLineEdit):
                    widget.setText(str(value))
        finally:
            self._loading = was
        self._show_rows()
        self.status_label.setText(self._status_words())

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
        arm = self.mode_box.currentText() == core.MODE_ARM
        coded = self.mode_box.currentText() == core.MODE_PULSES
        pulses = coded or arm
        window = self.mode_box.currentText() == core.MODE_WINDOW
        for code in core.CODES:
            _show_row(self.codes_form, self.code_rows[code], coded)
        for code in core.ARM_CODES:
            _show_row(self.codes_form, self.code_rows[code], arm)
        _show_row(self.codes_form, self.gap_box, coded)
        for field in (self.arm_timeout_box, self.capture_on_edit,
                      self.record_on_edit):
            _show_row(self.codes_form, field, arm)
        self.recording_picture_box.setVisible(arm)
        self.codes_group.setTitle("Arm codes (one wire)" if arm
                                  else "Pulse codes (one wire)")
        self.codes_intro.setText(
            "A pulse whose length is an arm code arms; the NEXT pulse does "
            "it: its rising edge is the capture (on the Capture on "
            "cameras), or starts a recording that its falling edge ends "
            "(on the Record on cameras: an Optris recording is saved as a "
            "video with its summed picture; a NIR camera's frames as a max "
            "and a sum)." if arm else
            "Each pulse on the line is timed from on to off and matched to "
            "a code. It acts from the moment the pulse started, so its "
            "length adds no delay to what is saved.")
        line = pulses or (window and
                          self.from_box.currentText() == core.FROM_LINE)
        _show_row(self.mode_form, self.from_box, window)
        for field in (self.start_edit, self.stop_edit):
            _show_row(self.mode_form, field, window and not line)
        for field in (self.line_camera_box, self.line_box, self.active_box):
            _show_row(self.mode_form, field, line)
        self.mode_form.labelForField(self.active_box).setText(
            "The line is on (a pulse) when it is" if pulses else
            "Window is open while the line is")
        for field in (self.pad_before_box, self.pad_after_box):
            _show_row(self.mode_form, field, window or pulses)
        self.codes_group.setVisible(pulses)
        self.port_group.setVisible(not line)
        around = not (window or pulses)
        _show_row(self.pick_form, self.match_box, around)
        _show_row(self.pick_form, self.match_edit, around and
                  self.match_box.currentText() == core.MATCH_TEXT)
        _show_row(self.pick_form, self.before_box, around)
        _show_row(self.pick_form, self.after_box, around)
        self.pick_group.setTitle("Which messages pick, and what" if around
                                 else "What is saved")
        self.listen_button.setVisible(not line)
        self.pick_button.setVisible(not window)
        self.pick_button.setText("Capture now" if pulses else "Pick now")
        self.start_button.setVisible(window or pulses)
        self.stop_button.setVisible(window or pulses)
        decimals = 0 if self.unit_box.currentText() == core.UNIT_FRAMES else 2
        suffix = " frames" if decimals == 0 else " s"
        for spin in (self.before_box, self.after_box, self.pad_before_box,
                     self.pad_after_box, self.cap_before_box,
                     self.cap_after_box):
            spin.blockSignals(True)
            spin.setDecimals(decimals)
            spin.setSuffix(suffix)
            spin.blockSignals(False)
        self.send_button.setVisible(simulated and not line)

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

    def learn(self) -> str:
        if self.plugin.learning:
            said = self.plugin.finish_learning()
        else:
            said = self.plugin.learn()
        self.learn_label.setText(said)
        self.refresh()
        return said

    def use_learned(self) -> str:
        said = self.plugin.apply_learned()
        s = self.plugin.settings
        was = self._loading
        self._loading = True
        for code in core.CODES:
            self.code_ms[code].setValue(float(getattr(s, f"{code}_ms")))
            self.code_tol[code].setValue(float(getattr(s, f"{code}_tol")))
        self._loading = was
        self.learn_label.setText(said)
        self.refresh()
        return said

    # -- the readout ---------------------------------------------------------
    def _status_words(self) -> str:
        st = self.plugin.status()
        parts = []
        if st["running"] and self.plugin.settings.timed:
            parts.append(f"run {st['run']}: {st['pulses']} pulse(s), "
                         f"{st['picks']} capture(s)/window(s)")
            parts.append(f"window {st['window_open']} open"
                         if st["window_open"] else "no window open")
            if st.get("line"):
                parts.append(f"timing {st['line']}")
            for cam, (n, size) in st["buffers"].items():
                parts.append(f"{cam}: {n} frames held "
                             f"({size / (1 << 20):.0f} MB)")
        elif st["running"] and self.plugin.settings.window:
            parts.append(f"run {st['run']}: {st['windows']} window(s)")
            parts.append(f"window {st['window_open']} open"
                         if st["window_open"] else "no window open")
            if st.get("line"):
                parts.append(f"watching {st['line']}")
            for cam, (n, size) in st["buffers"].items():
                parts.append(f"{cam}: {n} frames held "
                             f"({size / (1 << 20):.0f} MB)")
        elif st["running"]:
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
        running = bool(self.plugin.active)
        self.pick_button.setEnabled(running)
        self.start_button.setEnabled(running and not self.plugin.window)
        self.stop_button.setEnabled(running and bool(self.plugin.window))
        self.status_label.setText(self._status_words())
        learning = bool(self.plugin.learning)
        self.learn_button.setText("Stop learning" if learning
                                  else "Learn (20 s)")
        self.learn_button.setEnabled(not running)
        self.use_learned_button.setEnabled(
            len(self.plugin.learn_groups) ==
            (2 if self.plugin.settings.arm else 3) and not learning)
        if self._was_learning and not learning:
            # learning ended by itself: what it found
            self.learn_label.setText(self.plugin.learned_words())
        self._was_learning = learning
        pulse_text = "\n".join(self.plugin.pulse_log)
        if self.pulses_view.toPlainText() != pulse_text:
            self.pulses_view.setPlainText(pulse_text)
        lines = list(self.plugin.log)
        key = (len(lines), lines[-1] if lines else "")
        if key != self._logged:
            self.log_view.setPlainText("\n".join(lines))
            bar = self.log_view.verticalScrollBar()
            bar.setValue(bar.maximum())
            self._logged = key
