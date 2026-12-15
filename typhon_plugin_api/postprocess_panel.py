"""
typhon_plugin_api.postprocess_panel — the window of a post-processing
plugin (postprocess.ScriptPlugin; docs/typhon_camera_plugins.md 11.1).

What it shows, top to bottom: the script's name and description; the
recording (Latest recording, the slider's folder, Browse folder / file);
the settings drawn from the script's SETTINGS; the Python to use and Check
packages; "Run after each recording" and "Wait until the recording stops";
Run, Stop and Open results; the progress bar, the status line and the
script's output.

Nothing slow runs on the UI thread: a job runs in a child process from the
plugin's worker thread, and Check packages on a thread of its own; a timer
reads their state (nothing calls into Qt from another thread).

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

POLL_MS = 200
INT_RANGE = 2_000_000_000
FLOAT_RANGE = 1e12


def _no_dialogs() -> bool:
    return bool(os.environ.get("COUNCIL_NO_DIALOGS"))


class SettingsBoxes:
    """The settings form drawn from a script's SETTINGS (a Contract's
    fields): one box per setting, read back as plain values. Shared by
    the post-processing and trigger-script windows; the class it is mixed
    into is a QWidget with `contract` and `boxes`."""

    contract: Any
    boxes: Dict[str, Any]

    def _box(self, f: Any, value: Any) -> QWidget:
        if f.kind == "bool":
            w: Any = QCheckBox(self)
            w.setChecked(bool(value))
        elif f.kind == "int":
            w = QSpinBox(self)
            w.setRange(-INT_RANGE, INT_RANGE)
            w.setValue(int(value))
        elif f.kind == "float":
            w = QDoubleSpinBox(self)
            w.setRange(-FLOAT_RANGE, FLOAT_RANGE)
            w.setDecimals(6)
            w.setValue(float(value))
        elif f.kind == "choice":
            w = QComboBox(self)
            w.addItems(list(f.choices))
            w.setCurrentText(str(value))
        elif f.kind == "path":
            w = QWidget(self)
            row = QHBoxLayout(w)
            row.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(str(value), w)
            row.addWidget(edit, 1)
            browse = QPushButton("Browse…", w)
            browse.clicked.connect(lambda _=False, e=edit: self._pick_path(e))
            row.addWidget(browse)
            w.edit = edit                                 # type: ignore
        else:
            w = QLineEdit(str(value), self)
        w.setObjectName(f"pp_set_{f.key}")
        if f.help:
            w.setToolTip(f.help)
        self.boxes[f.key] = w
        return w

    def box_values(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in self.contract.fields:
            w = self.boxes.get(f.key)
            if w is None:
                continue
            if f.kind == "bool":
                out[f.key] = w.isChecked()
            elif f.kind in ("int", "float"):
                out[f.key] = w.value()
            elif f.kind == "choice":
                out[f.key] = w.currentText()
            elif f.kind == "path":
                out[f.key] = w.edit.text().strip()
            else:
                out[f.key] = w.text()
        return self.contract.values(out)

    def set_box_values(self, values: Dict[str, Any]) -> None:
        for f in self.contract.fields:
            w = self.boxes.get(f.key)
            value = values.get(f.key, f.default)
            if w is None:
                continue
            if f.kind == "bool":
                w.setChecked(bool(value))
            elif f.kind == "int":
                w.setValue(int(value))
            elif f.kind == "float":
                w.setValue(float(value))
            elif f.kind == "choice":
                w.setCurrentText(str(value))
            elif f.kind == "path":
                w.edit.setText(str(value))
            else:
                w.setText(str(value))

    def _pick_path(self, edit: QLineEdit) -> None:
        if _no_dialogs():
            return
        got, _ = QFileDialog.getOpenFileName(self, "Choose a file",
                                             edit.text())
        if got:
            edit.setText(got)


class ScriptPanel(SettingsBoxes, QWidget):
    """One post-processing plugin's window."""

    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("postprocess_panel")
        self.plugin = plugin
        self.contract = plugin.contract
        self.run_name: Optional[str] = None
        self.boxes: Dict[str, Any] = {}
        self._seen = 0
        self._job: Any = None
        self._needs_answer: Optional[str] = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        title = QLabel(f"<b>{self.contract.name}</b>", self)
        layout.addWidget(title)
        if self.contract.description:
            about = QLabel(self.contract.description, self)
            about.setWordWrap(True)
            layout.addWidget(about)
        self.problems = QLabel("", self)
        self.problems.setObjectName("postprocess_problems")
        self.problems.setWordWrap(True)
        self.problems.setStyleSheet("color: #d9534f;")
        layout.addWidget(self.problems)

        # -- the recording --------------------------------------------
        rec = QGroupBox("Recording", self)
        rl = QVBoxLayout(rec)
        self.recording = QLineEdit(self)
        self.recording.setObjectName("postprocess_recording")
        self.recording.setPlaceholderText("A run's folder, or an event "
                                          "recording's file")
        self.recording.textEdited.connect(self._typed)
        rl.addWidget(self.recording)
        row = QHBoxLayout()
        for text, name, slot in (
                ("Latest recording", "btn_pp_latest", self.use_latest),
                ("Slider's folder", "btn_pp_slider", self.use_slider),
                ("Browse folder…", "btn_pp_folder", self.browse_folder),
                ("Browse file…", "btn_pp_file", self.browse_file)):
            button = QPushButton(text, self)
            button.setObjectName(name)
            button.clicked.connect(slot)
            row.addWidget(button)
        row.addStretch(1)
        rl.addLayout(row)
        layout.addWidget(rec)

        # -- the settings ---------------------------------------------
        box = QGroupBox("Settings", self)
        self.form = QFormLayout(box)
        values = plugin.values()
        for f in self.contract.fields:
            widget = self._box(f, values.get(f.key, f.default))
            label = QLabel(f.label, self)
            if f.help:
                label.setToolTip(f.help)
            self.form.addRow(label, widget)
        if not self.contract.fields:
            self.form.addRow(QLabel("This script has no settings.", self))
        reset = QPushButton("Reset to defaults", self)
        reset.setObjectName("btn_pp_reset")
        reset.clicked.connect(self.reset)
        self.form.addRow("", reset)
        layout.addWidget(box)

        # -- the Python -----------------------------------------------
        py = QGroupBox("Python to use", self)
        pl = QVBoxLayout(py)
        prow = QHBoxLayout()
        self.python = QLineEdit(plugin.python(), self)
        self.python.setObjectName("postprocess_python")
        self.python.setToolTip("The python.exe the script runs under: "
                               "Typhon's own, or an environment that has "
                               "the packages the script needs.")
        self.python.editingFinished.connect(self._python_changed)
        prow.addWidget(self.python, 1)
        pick = QPushButton("Browse…", self)
        pick.setObjectName("btn_pp_python")
        pick.clicked.connect(self.browse_python)
        prow.addWidget(pick)
        self.check_button = QPushButton("Check packages", self)
        self.check_button.setObjectName("btn_pp_check")
        self.check_button.clicked.connect(self.check_packages)
        prow.addWidget(self.check_button)
        pl.addLayout(prow)
        needs = ", ".join(self.contract.needs) or "nothing beyond Python"
        self.needs = QLabel(f"Needs: {needs}", self)
        self.needs.setObjectName("postprocess_needs")
        self.needs.setWordWrap(True)
        pl.addWidget(self.needs)
        layout.addWidget(py)

        # -- when -----------------------------------------------------
        self.after_run = QCheckBox("Run after each recording", self)
        self.after_run.setObjectName("postprocess_after_run")
        self.after_run.setChecked(plugin.after_run())
        self.after_run.toggled.connect(
            lambda on: self._note(plugin.remember(after_run=on)))
        layout.addWidget(self.after_run)
        self.wait = QCheckBox("Wait until a recording stops before "
                              "starting", self)
        self.wait.setObjectName("postprocess_wait")
        self.wait.setChecked(plugin.wait_for_stop())
        self.wait.toggled.connect(
            lambda on: self._note(plugin.remember(wait_for_stop=on)))
        layout.addWidget(self.wait)

        # -- run ------------------------------------------------------
        buttons = QHBoxLayout()
        self.run_button = QPushButton("Run", self)
        self.run_button.setObjectName("btn_pp_run")
        self.run_button.clicked.connect(self.run)
        buttons.addWidget(self.run_button)
        self.stop_button = QPushButton("Stop", self)
        self.stop_button.setObjectName("btn_pp_stop")
        self.stop_button.clicked.connect(self.stop)
        buttons.addWidget(self.stop_button)
        self.open_button = QPushButton("Open results", self)
        self.open_button.setObjectName("btn_pp_open")
        self.open_button.clicked.connect(self.open_results)
        buttons.addWidget(self.open_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.bar = QProgressBar(self)
        self.bar.setObjectName("postprocess_progress")
        self.bar.setRange(0, 1000)
        layout.addWidget(self.bar)
        self.status = QLabel("", self)
        self.status.setObjectName("postprocess_status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.log = QPlainTextEdit(self)
        self.log.setObjectName("postprocess_log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        layout.addWidget(self.log, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        if self.contract.problems:
            self.problems.setText("The script does not follow the contract: "
                                  + "; ".join(self.contract.problems))
        latest = plugin.latest()
        if latest is not None:
            self.recording.setText(str(latest[0]))
            self.run_name = latest[1]
        self.poll()

    def reset(self) -> None:
        self.set_box_values(self.contract.defaults())
        self._note(self.plugin.reset())

    # -- the recording ------------------------------------------------
    def _typed(self, _text: str) -> None:
        self.run_name = None

    def use_latest(self) -> None:
        found = self.plugin.latest()
        if found is None:
            self.status.setText("No recording found in the capture folder.")
            return
        self.recording.setText(str(found[0]))
        self.run_name = found[1]

    def use_slider(self) -> None:
        folder = self.plugin.slider_folder()
        if folder is None:
            self.status.setText("The slider shows no folder.")
            return
        self.recording.setText(str(folder))
        self.run_name = None

    def browse_folder(self) -> None:
        if _no_dialogs():
            return
        got = QFileDialog.getExistingDirectory(self, "Recording folder",
                                               self.recording.text())
        if got:
            self.recording.setText(got)
            self.run_name = None

    def browse_file(self) -> None:
        if _no_dialogs():
            return
        got, _ = QFileDialog.getOpenFileName(self, "Recording file",
                                             self.recording.text())
        if got:
            self.recording.setText(got)
            self.run_name = None

    # -- the Python ---------------------------------------------------
    def browse_python(self) -> None:
        if _no_dialogs():
            return
        got, _ = QFileDialog.getOpenFileName(self, "python.exe to use",
                                             self.python.text())
        if got:
            self.python.setText(got)
            self._python_changed()

    def _python_changed(self) -> None:
        self._note(self.plugin.remember(python=self.python.text().strip()))

    def check_packages(self) -> None:
        python = self.python.text().strip()
        needs = tuple(self.contract.needs)
        self.check_button.setEnabled(False)
        self.needs.setText("Checking…")
        from . import postprocess as pp

        def ask() -> None:
            try:
                missing, said = pp.check_needs(python, needs, fresh=True)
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
                self._needs_answer = f"{said}: all of {', '.join(needs)} " \
                                     f"installed."
        threading.Thread(target=ask, daemon=True,
                         name="postprocess-needs").start()

    # -- running ------------------------------------------------------
    def run(self) -> None:
        values = self.box_values()
        note = self.plugin.remember(values,
                                    python=self.python.text().strip())
        job, why = self.plugin.queue(self.recording.text().strip(),
                                     self.run_name, values,
                                     self.python.text().strip())
        if job is None:
            self.status.setText(why)
            return
        self._job = job
        self._seen = 0
        self.log.clear()
        self.log.appendPlainText(f"Output: {job.output}")
        if note:
            self.log.appendPlainText(note)
        self.poll()

    def stop(self) -> None:
        self.plugin.stop()

    def open_results(self) -> None:
        job = self._job or self.plugin.current()
        if job is None or _no_dialogs():
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output)))

    def _note(self, text: str) -> None:
        if text:
            self.status.setText(text)

    def poll(self) -> None:
        if self._needs_answer is not None:
            self.needs.setText(self._needs_answer)
            self._needs_answer = None
            self.check_button.setEnabled(True)
        current = self.plugin.current()
        if current is not None and current is not self._job:
            self._job = current
            self._seen = 0
            self.log.clear()
            self.log.appendPlainText(f"Output: {current.output}")
        job = self._job
        busy = self.plugin.busy()
        self.run_button.setEnabled(self.contract.ok)
        self.stop_button.setEnabled(busy)
        self.open_button.setEnabled(job is not None)
        if job is None:
            self.bar.setValue(0)
            return
        lines: List[str] = job.new_lines(self._seen)
        self._seen = job.logged
        for line in lines:
            self.log.appendPlainText(line)
        if job.progress is None:
            self.bar.setRange(0, 0 if job.state == "running" else 1000)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(job.progress * 1000))
        if job.finished and job.state == "done":
            self.bar.setRange(0, 1000)
            self.bar.setValue(1000)
        self.status.setText(f"{Path(str(job.recording)).name}: "
                            f"{job.summary()}")
