"""
typhon.evk_layers's window: "Record the layer signal", how it marks a
layer, cutting each run when it stops or any recording on demand, what each
layer gets, each open EVK4's Trigger In and edges (read again twice a second
while shown) and the cutting's log (plugin.py says how it works).

Qt widgets only (QtCore, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

REFRESH_MS = 500
INTRO = ("Wire the layer signal (from the printer or the PLC) to the EVK4's "
         "Trigger In and tick Record the layer signal before Start. Each "
         "edge is recorded in the .raw on the camera's own clock; after the "
         "run the .raw is cut into one file and one video per layer, in "
         "<run>_layers beside it. The .raw itself is never changed.")
WIRE_TIP = ("EVK4 Trigger In: pins 5 (+) and 6 (-) of its 10-pin Hirose "
            "connector, opto-coupled, high 2.5 to 5.5 V. Do NOT wire a PLC's "
            "24 V output straight in: use a 5 V output, a divider or an "
            "optocoupler.")
NO_CAMERA = "No EVK4 open."
SIGNALS = (("A pulse as each layer starts", "pulse"),
           ("On while each layer prints (gate)", "gate"))
EDGES = (("Rising edge", "rising"), ("Falling edge", "falling"))
EVENTS = (("A .raw per layer (else .npz)", "auto"), (".raw per layer", "raw"),
          (".npz per layer", "npz"), ("No event files", "none"))
CSV_FILTER = "Layer CSV (*.csv)"
RAW_FILTER = "Event recording (*.raw)"


def _pick(box: QComboBox, choices: Any, value: Any) -> None:
    for i, (_label, key) in enumerate(choices):
        if key == value:
            box.setCurrentIndex(i)
            return


class EvkLayersPanel(QWidget):
    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("evk_layers_panel")
        self.plugin = plugin
        self.seen = 0
        self._loading = True
        v = plugin.values
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.record = QCheckBox("Record the layer signal (EVK4 Trigger In)",
                                self)
        self.record.setObjectName("evk_layers_record")
        self.record.setChecked(bool(v["record_signal"]))
        layout.addWidget(self.record)
        tip = QLabel(WIRE_TIP, self)
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.cameras = QLabel(NO_CAMERA, self)
        self.cameras.setObjectName("evk_layers_cameras")
        self.cameras.setWordWrap(True)
        layout.addWidget(self.cameras)

        columns = QHBoxLayout()
        form = QFormLayout()
        self.signal = QComboBox(self)
        self.signal.setObjectName("evk_layers_signal")
        for label, _key in SIGNALS:
            self.signal.addItem(label)
        _pick(self.signal, SIGNALS, v["signal"])
        form.addRow("The signal is", self.signal)
        self.edge = QComboBox(self)
        self.edge.setObjectName("evk_layers_edge")
        for label, _key in EDGES:
            self.edge.addItem(label)
        _pick(self.edge, EDGES, v["starts_on"])
        form.addRow("A layer starts on a", self.edge)
        self.debounce = QDoubleSpinBox(self)
        self.debounce.setObjectName("evk_layers_debounce")
        self.debounce.setRange(0.0, 1000.0)
        self.debounce.setDecimals(1)
        self.debounce.setSuffix(" ms")
        self.debounce.setValue(float(v["debounce_ms"]))
        form.addRow("Ignore bounces within", self.debounce)
        self.min_layer = QDoubleSpinBox(self)
        self.min_layer.setObjectName("evk_layers_min")
        self.min_layer.setRange(0.0, 3600.0)
        self.min_layer.setDecimals(2)
        self.min_layer.setSuffix(" s")
        self.min_layer.setValue(float(v["min_layer_s"]))
        form.addRow("Drop layers shorter than", self.min_layer)
        columns.addLayout(form)
        form = QFormLayout()
        self.events = QComboBox(self)
        self.events.setObjectName("evk_layers_events")
        for label, _key in EVENTS:
            self.events.addItem(label)
        _pick(self.events, EVENTS, v["events"])
        form.addRow("Each layer's events", self.events)
        self.video = QCheckBox("A video per layer (MP4)", self)
        self.video.setObjectName("evk_layers_video")
        self.video.setChecked(bool(v["video"]))
        form.addRow("", self.video)
        self.window_ms = QDoubleSpinBox(self)
        self.window_ms.setObjectName("evk_layers_window")
        self.window_ms.setRange(0.1, 1000.0)
        self.window_ms.setDecimals(1)
        self.window_ms.setSuffix(" ms of events")
        self.window_ms.setValue(float(v["window_ms"]))
        form.addRow("Each video picture shows", self.window_ms)
        self.fps = QSpinBox(self)
        self.fps.setObjectName("evk_layers_fps")
        self.fps.setRange(1, 240)
        self.fps.setValue(int(v["fps"]))
        form.addRow("Video frames a second", self.fps)
        self.speed = QLabel("", self)
        self.speed.setObjectName("evk_layers_speed")
        form.addRow("", self.speed)
        self.auto = QCheckBox("Cut each run into layers when it stops", self)
        self.auto.setObjectName("evk_layers_auto")
        self.auto.setChecked(bool(v["auto_split"]))
        form.addRow("", self.auto)
        columns.addLayout(form)
        layout.addLayout(columns)

        row = QHBoxLayout()
        self.cut_latest = QPushButton("Cut the latest recording", self)
        self.cut_latest.setObjectName("evk_layers_cut_latest")
        self.cut_file = QPushButton("Cut a recording…", self)
        self.cut_file.setObjectName("evk_layers_cut_file")
        self.cut_csv = QPushButton("Cut by a layer CSV…", self)
        self.cut_csv.setObjectName("evk_layers_cut_csv")
        self.stop = QPushButton("Stop", self)
        self.stop.setObjectName("evk_layers_stop")
        for button in (self.cut_latest, self.cut_file, self.cut_csv,
                       self.stop):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.log = QPlainTextEdit(self)
        self.log.setObjectName("evk_layers_log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        layout.addWidget(self.log, 1)

        for box in (self.record, self.video, self.auto):
            box.toggled.connect(self.changed)
        for box in (self.signal, self.edge, self.events):
            box.currentIndexChanged.connect(self.changed)
        for box in (self.debounce, self.min_layer, self.window_ms):
            box.valueChanged.connect(self.changed)
        self.fps.valueChanged.connect(self.changed)
        self.cut_latest.clicked.connect(self.on_cut_latest)
        self.cut_file.clicked.connect(self.on_cut_file)
        self.cut_csv.clicked.connect(self.on_cut_csv)
        self.stop.clicked.connect(self.plugin.stop)
        self._loading = False
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.show_speed()
        self.refresh()

    def showEvent(self, event: Any) -> None:              # noqa: N802
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event: Any) -> None:              # noqa: N802
        super().hideEvent(event)
        self.timer.stop()

    def values(self) -> dict:
        return {
            "record_signal": self.record.isChecked(),
            "signal": SIGNALS[self.signal.currentIndex()][1],
            "starts_on": EDGES[self.edge.currentIndex()][1],
            "debounce_ms": self.debounce.value(),
            "min_layer_s": self.min_layer.value(),
            "events": EVENTS[self.events.currentIndex()][1],
            "video": self.video.isChecked(),
            "window_ms": self.window_ms.value(),
            "fps": self.fps.value(),
            "auto_split": self.auto.isChecked(),
        }

    def show_speed(self) -> None:
        real = self.window_ms.value() * self.fps.value() / 1000.0
        if real <= 0:
            text = ""
        elif real < 1:
            text = f"Plays {1 / real:,.1f}× slower than real time"
        else:
            text = f"Plays {real:,.1f}× faster than real time" \
                if real > 1 else "Plays at real time"
        self.speed.setText(text)

    def changed(self, *_args: Any) -> None:
        self.show_speed()
        if self._loading:
            return
        problems = self.plugin.set_values(self.values())
        if problems:
            self.log.appendPlainText("\n".join(problems))
        self.refresh()

    def _start(self, path: Any, layer_csv: Any = None) -> None:
        if not path:
            return
        self.plugin.split(path, layer_csv)
        self.refresh()

    def on_cut_latest(self) -> None:
        path = self.plugin.latest_raw()
        if path is None:
            self.log.appendPlainText("No <run>_events.raw under the capture "
                                     "folder.")
            return
        self._start(path)

    def _folder(self) -> str:
        folder = self.plugin.capture_folder()
        return str(folder) if folder else ""

    def on_cut_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Cut a recording into "
                                              "layers", self._folder(),
                                              RAW_FILTER)
        self._start(path)

    def on_cut_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "The recording",
                                              self._folder(), RAW_FILTER)
        if not path:
            return
        layer_csv, _ = QFileDialog.getOpenFileName(
            self, "The layer CSV (time_s, layer_id)", str(path), CSV_FILTER)
        if layer_csv:
            self._start(path, layer_csv)

    def refresh(self) -> None:
        try:
            lines = list(self.plugin.lines())
        except Exception as exc:                          # noqa: BLE001
            lines = [f"Could not read the cameras: {exc}"]
        self.cameras.setText("\n".join(lines) or NO_CAMERA)
        fresh, self.seen = self.plugin.new_lines(self.seen)
        for line in fresh:
            self.log.appendPlainText(line)
        self.stop.setEnabled(self.plugin.busy())
