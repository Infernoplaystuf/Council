"""
typhon_plugin_api.trigger_panel — the window of a trigger-script plugin
(trigger_script.TriggerScriptPlugin; docs/typhon_camera_plugins.md 11.2).

What it shows, top to bottom: the script's name, its source's name under
Trigger from and its description; what it watches (an outside signal,
live pictures, or both); the settings drawn from the script's SETTINGS;
the Python to use and Check packages; "Max triggers a second" and, for
look(), the picture camera; Test and Stop test; the status line; the
script's output (the test's, or the last run's).

Nothing slow runs on the UI thread: a test runs the script in a child
process from a thread of the plugin's, and Check packages on a thread of
its own; a timer reads their state.

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

import threading
from typing import Any, List, Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from .postprocess_panel import SettingsBoxes, _no_dialogs

POLL_MS = 200
ACTIVE = "(the camera the main window shows)"


class TriggerPanel(SettingsBoxes, QWidget):
    """One trigger-script plugin's window."""

    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("trigger_script_panel")
        self.plugin = plugin
        self.contract = plugin.contract
        self.boxes = {}
        self._seen = 0
        self._needs_answer: Optional[str] = None
        self._shown_result: Any = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        c = self.contract

        layout.addWidget(QLabel(f"<b>{c.name}</b>", self))
        what = []
        if c.has_watch:
            what.append("an outside signal (watch)")
        if c.has_look:
            what.append(f"live pictures (look: up to {c.picture_rate:g} a "
                        f"second, {c.picture_size} px)")
        about = QLabel(f"Under Trigger from as \"{c.source}\". Watches "
                       f"{' and '.join(what) or 'nothing yet'}."
                       + (f"\n{c.description}" if c.description else ""),
                       self)
        about.setObjectName("trigger_script_about")
        about.setWordWrap(True)
        layout.addWidget(about)
        self.problems = QLabel("", self)
        self.problems.setObjectName("trigger_script_problems")
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet("color: #d9534f;")
        layout.addWidget(self.problems)

        box = QGroupBox("Settings", self)
        self.form = QFormLayout(box)
        values = plugin.values()
        for f in c.fields:
            widget = self._box(f, values.get(f.key, f.default))
            label = QLabel(f.label, self)
            if f.help:
                label.setToolTip(f.help)
            self.form.addRow(label, widget)
        if not c.fields:
            self.form.addRow(QLabel("This script has no settings.", self))
        self.max_rate = QDoubleSpinBox(self)
        self.max_rate.setObjectName("trigger_script_max_rate")
        self.max_rate.setRange(0.01, 10000.0)
        self.max_rate.setDecimals(2)
        self.max_rate.setValue(plugin.max_rate())
        self.max_rate.setToolTip("Triggers closer together than this are "
                                 "dropped (and counted in the run's end "
                                 "record), so a fault cannot flood the "
                                 "camera.")
        self.form.addRow("Max triggers a second", self.max_rate)
        self.camera = QComboBox(self)
        self.camera.setObjectName("trigger_script_camera")
        self.camera.addItem(ACTIVE)
        for name in plugin.cameras():
            self.camera.addItem(name)
        if plugin.picture_camera():
            if self.camera.findText(plugin.picture_camera()) < 0:
                self.camera.addItem(plugin.picture_camera())
            self.camera.setCurrentText(plugin.picture_camera())
        self.camera.setToolTip("The camera whose live pictures look() is "
                               "handed (a Basler or the simulated camera). "
                               "In a Triggered: exact run a camera sends "
                               "no picture until it is triggered: watch "
                               "with a free-running one.")
        if c.has_look:
            self.form.addRow("Picture camera", self.camera)
        else:
            self.camera.hide()
        reset = QPushButton("Reset to defaults", self)
        reset.setObjectName("btn_ts_reset")
        reset.clicked.connect(self.reset)
        self.form.addRow("", reset)
        layout.addWidget(box)

        py = QGroupBox("Python to use", self)
        pl = QVBoxLayout(py)
        prow = QHBoxLayout()
        self.python = QLineEdit(plugin.python(), self)
        self.python.setObjectName("trigger_script_python")
        self.python.setToolTip("The python.exe the script runs under: "
                               "Typhon's own, or an environment that has "
                               "the packages the script needs.")
        self.python.editingFinished.connect(self.keep)
        prow.addWidget(self.python, 1)
        pick = QPushButton("Browse…", self)
        pick.setObjectName("btn_ts_python")
        pick.clicked.connect(self.browse_python)
        prow.addWidget(pick)
        self.check_button = QPushButton("Check packages", self)
        self.check_button.setObjectName("btn_ts_check")
        self.check_button.clicked.connect(self.check_packages)
        prow.addWidget(self.check_button)
        pl.addLayout(prow)
        self.needs = QLabel("Needs: " + (", ".join(c.needs) or
                                         "nothing beyond Python"), self)
        self.needs.setObjectName("trigger_script_needs")
        self.needs.setWordWrap(True)
        pl.addWidget(self.needs)
        net = {"none": "This PC only (no network).",
               "camera-link": "This PC and the local network.",
               "internet": "Any network."}.get(plugin.network,
                                               plugin.network)
        pl.addWidget(QLabel(f"Network: {net}", self))
        layout.addWidget(py)

        buttons = QHBoxLayout()
        self.test_button = QPushButton("Test (10 s, no trigger sent)", self)
        self.test_button.setObjectName("btn_ts_test")
        self.test_button.clicked.connect(self.test)
        buttons.addWidget(self.test_button)
        self.stop_button = QPushButton("Stop test", self)
        self.stop_button.setObjectName("btn_ts_stop")
        self.stop_button.clicked.connect(self.plugin.stop_test)
        buttons.addWidget(self.stop_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.status = QLabel("To use it: in Triggering, set Trigger from to "
                             f"\"{c.source}\".", self)
        self.status.setObjectName("trigger_script_status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.log = QPlainTextEdit(self)
        self.log.setObjectName("trigger_script_log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        layout.addWidget(self.log, 1)

        for w in self.boxes.values():
            for signal in ("valueChanged", "currentTextChanged", "toggled",
                           "editingFinished"):
                sig = getattr(w, signal, None)
                if sig is not None:
                    sig.connect(lambda *_a: self.keep())
                    break
            edit = getattr(w, "edit", None)
            if edit is not None:
                edit.editingFinished.connect(self.keep)
        self.max_rate.valueChanged.connect(lambda _v: self.keep())
        self.camera.currentTextChanged.connect(lambda _t: self.keep())

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        if c.problems:
            self.problems.setText("The script does not follow the contract: "
                                  + "; ".join(c.problems))
        self.poll()

    # -- settings -----------------------------------------------------
    def _camera_value(self) -> str:
        text = self.camera.currentText()
        return "" if text == ACTIVE else text

    def keep(self) -> None:
        """What the boxes say, kept in the project."""
        self._note(self.plugin.remember(
            self.box_values(), python=self.python.text().strip(),
            max_rate=self.max_rate.value(),
            picture_camera=self._camera_value()))

    def reset(self) -> None:
        self.set_box_values(self.contract.defaults())
        self._note(self.plugin.reset())

    def browse_python(self) -> None:
        if _no_dialogs():
            return
        got, _ = QFileDialog.getOpenFileName(self, "python.exe to use",
                                             self.python.text())
        if got:
            self.python.setText(got)
            self.keep()

    def check_packages(self) -> None:
        python = self.python.text().strip()
        needs = tuple(self.contract.needs)
        self.check_button.setEnabled(False)
        self.needs.setText("Checking…")
        from . import postprocess as pp

        def ask() -> None:
            try:
                missing, said = pp.check_needs(python, needs, fresh=True)
                self.plugin._needs_answer[python] = (missing, said)
            except Exception as exc:                      # noqa: BLE001
                missing, said = list(needs), str(exc)
            if not needs:
                self._needs_answer = f"{said}: nothing else is needed."
            elif missing:
                self._needs_answer = (
                    f"{said}: missing {', '.join(missing)}. Install with: "
                    f"\"{python}\" -m pip install "
                    f"{' '.join(m.split('|')[0] for m in missing)}")
            else:
                self._needs_answer = (f"{said}: all of {', '.join(needs)} "
                                      f"installed.")
        threading.Thread(target=ask, daemon=True,
                         name="trigger-script-needs").start()

    # -- test ---------------------------------------------------------
    def test(self) -> None:
        self.keep()
        why = self.plugin.start_test(values=self.box_values(),
                                     python=self.python.text().strip())
        if why:
            self.status.setText(why)
            return
        self._seen = 0
        self._shown_result = None
        self.log.clear()
        self.log.appendPlainText("Testing for 10 s: nothing is sent to the "
                                 "cameras.")
        self.poll()

    def _note(self, text: str) -> None:
        if text:
            self.status.setText(text)

    def poll(self) -> None:
        if self._needs_answer is not None:
            self.needs.setText(self._needs_answer)
            self._needs_answer = None
            self.check_button.setEnabled(True)
        testing = self.plugin.testing_now()
        self.test_button.setEnabled(self.contract.ok and not testing)
        self.stop_button.setEnabled(testing)
        lines: List[str]
        lines, self._seen = self.plugin.test_lines(self._seen)
        for line in lines:
            self.log.appendPlainText(line)
        result = self.plugin.test_result
        if testing:
            self.status.setText("Testing…")
        elif result is not None and result is not self._shown_result:
            self._shown_result = result
            for f in result.fires[:200]:
                self.log.appendPlainText(
                    f"fire {f.number}: lag {f.lag_ms:.1f} ms "
                    f"{f.note}".rstrip())
            self.status.setText(f"Test: {result.summary()}")
