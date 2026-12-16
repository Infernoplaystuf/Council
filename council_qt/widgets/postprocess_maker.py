"""
council_qt.widgets.postprocess_maker — the Build tab's "Typhon plugin from
script…" window (council_core.postprocess_maker does the work; the
contract is docs/typhon_camera_plugins.md section 11.1).

    Script            the user's .py (never changed: it is read, and
                      copies are written), or "New from a description".
    Kind              Auto (told from the script: watch / look or a
                      camera trigger, serial port, DAQ... is a trigger
                      script; else post-processing), Post-processing or
                      Trigger (section 11.2: a trigger-source plugin;
                      "May reach the local network" for one that talks to
                      an instrument on the lab network).
    Sample recording  optional: a run's folder or an event file to test
                      on; a simulated 5-frame run when empty.
    Read              the script's contract. When it already follows it,
                      no model is needed.
    Convert           the Council's coder model (US-made models only)
                      rewrites it; tested on the recording; at most three
                      rounds, stopped when the same problem comes back.
    Side by side      the original and the converted script (editable),
                      and where each setting came from.
    Test              the converted script run as Typhon runs it.
    Make plugin       the plugin folder in <vault>/typhon_postprocess/,
                      then python -m typhon_plugin_api.check on it.
    Install           a copy into Typhon's plugins folder; an installed
                      plugin of the same id is moved aside, never written
                      over. Typhon asks for approval at its next start.

Slow work runs on a thread; a timer reads what it left (nothing calls into
Qt from another thread). Everything that touches the user is a callable on
MakerActions, so the tests open no dialog.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSplitter,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget, QCheckBox, QComboBox)

from council_core import postprocess_maker as pm

from .code_editor import mono_font

POLL_MS = 150
#: The Kind drop-down: its words and what each makes ("" : told from the
#: script).
KIND_CHOICES = (("Auto", ""), ("Post-processing", pm.POSTPROCESS),
                ("Trigger", pm.TRIGGER))


def _no_dialogs() -> bool:
    return bool(os.environ.get("COUNCIL_NO_DIALOGS"))


class MakerActions:
    """What the window asks of the application and of the user."""

    def __init__(self, vault_dir: Any, chat: Callable[..., str],
                 open_folder: Optional[Callable[[Path], None]] = None,
                 ask_file: Optional[Callable[[str, str], str]] = None,
                 ask_folder: Optional[Callable[[str], str]] = None,
                 confirm: Optional[Callable[[str, str], bool]] = None,
                 plugins_folder: Optional[Callable[[], Path]] = None,
                 check: Optional[Callable[[Path], Any]] = None,
                 skeptic: Optional[Callable[..., str]] = None) -> None:
        self.vault_dir = Path(str(vault_dir))
        self.chat = chat
        #: The second model that checks the copy (council_core.
        #: maker_council); None: no second opinion is offered.
        self.skeptic = skeptic
        self.open_folder = open_folder or (lambda _p: None)
        self.ask_file = ask_file or self._ask_file
        self.ask_folder = ask_folder or self._ask_folder
        self.confirm = confirm or self._confirm
        self.plugins_folder = plugins_folder or pm.plugins_folder
        self.check = check or pm.check

    @staticmethod
    def _ask_file(title: str, start: str) -> str:
        if _no_dialogs():
            return ""
        from PySide6.QtWidgets import QFileDialog
        got, _ = QFileDialog.getOpenFileName(None, title, start)
        return got

    @staticmethod
    def _ask_folder(start: str) -> str:
        if _no_dialogs():
            return ""
        from PySide6.QtWidgets import QFileDialog
        return QFileDialog.getExistingDirectory(None, "Sample recording",
                                                start)

    @staticmethod
    def _confirm(title: str, text: str) -> bool:
        if _no_dialogs():
            return False
        from PySide6.QtWidgets import QMessageBox
        return QMessageBox.question(None, title, text) == \
            QMessageBox.StandardButton.Yes


def coder_model_words() -> str:
    """Which model converts, and a word when it is a small one."""
    try:
        from council_core import model_slots
        cfg = model_slots.current()
        slot = cfg.slots.get(model_slots.slot_for_role("coder"))
        path = getattr(slot, "path", "") or ""
    except Exception:                                     # noqa: BLE001
        path = ""
    if not path:
        path = os.environ.get("COUNCIL_GGUF_PATH", "")
    if not path:
        return "Coder model: the Council's main model."
    name = Path(path.split("ollama:", 1)[-1]).name
    size = pm.model_size_b(name)
    small = (f" It is a small model ({size:g}B): expect more rounds, and "
             f"read the two sides before you install. 14B or more does "
             f"better." if size is not None and size < 14 else "")
    return f"Coder model: {name}.{small}"


class PluginMaker(QDialog):
    """Typhon plugin from script…"""

    def __init__(self, actions: MakerActions, script: str = "",
                 parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("postprocess_maker")
        self.setWindowTitle("Typhon plugin from script")
        self.resize(1100, 820)
        self.actions = actions
        self.original = ""
        self.made: Optional[Path] = None
        self.checked_ok = False
        self._lines: List[str] = []
        self._lock = threading.Lock()
        self._job: Optional[threading.Thread] = None
        self._done: Optional[Callable[[], None]] = None
        self._stop = threading.Event()
        #: The original as the shadow camera saw it (trigger kind):
        #: (original text, serial sample text) -> trigger_shadow.Shadow.
        self._shadow_key: Optional[tuple] = None
        self._shadow: Any = None
        self._anyway = False
        self.differences = ""
        #: The Skeptic's review of the copy now on the right (maker_council).
        self.review: Any = None
        col = QVBoxLayout(self)

        intro = QLabel(
            "Turns a Python script into a Typhon plugin: a post-processing "
            "one runs on a recording (and can run after each recording); a "
            "trigger one decides when Typhon takes a picture, from an "
            "outside signal or the live pictures, and shows up under "
            "Trigger from. Its settings become a form in Typhon and it runs "
            "in a process of its own. Your script is never changed; copies "
            "are made.", self)
        intro.setWordWrap(True)
        col.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("Script", self))
        self.script_edit = QLineEdit(script, self)
        self.script_edit.setObjectName("pm_script")
        row.addWidget(self.script_edit, 1)
        self.browse_btn = self._add_button(row, "Browse…", self.browse_script)
        self.read_btn = self._add_button(row, "Read", self.read_script)
        self.new_box = QCheckBox("New from a description", self)
        self.new_box.setObjectName("pm_new")
        self.new_box.toggled.connect(self._new_toggled)
        row.addWidget(self.new_box)
        col.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Kind", self))
        self.kind_box = QComboBox(self)
        self.kind_box.setObjectName("pm_kind")
        for words, _kind in KIND_CHOICES:
            self.kind_box.addItem(words)
        self.kind_box.setToolTip(
            "Post-processing: works on a saved recording. Trigger: decides "
            "when to take a picture (watch() for a serial port, DAQ, GPIO "
            "or file; look() for the live pictures). Auto tells it from the "
            "script.")
        self.kind_box.currentIndexChanged.connect(self._kind_changed)
        row.addWidget(self.kind_box)
        self.local_box = QCheckBox("A trigger script may reach the local "
                                   "network", self)
        self.local_box.setObjectName("pm_local")
        self.local_box.setToolTip(
            "Off: it may talk to this PC only. On: also to instruments and "
            "PCs on the local network (10.x, 192.168.x ...), never the "
            "internet.")
        row.addWidget(self.local_box)
        self.kind_said = QLabel("", self)
        self.kind_said.setObjectName("pm_kind_said")
        row.addWidget(self.kind_said, 1)
        col.addLayout(row)
        self.description = QPlainTextEdit(self)
        self.description.setObjectName("pm_description")
        self.description.setPlaceholderText(
            "What should the script do with a recording? For example: "
            "\"the mean brightness of each picture as a CSV, and a plot of "
            "it\".")
        self.description.setMaximumHeight(80)
        self.description.hide()
        col.addWidget(self.description)

        row = QHBoxLayout()
        row.addWidget(QLabel("Sample recording", self))
        self.sample_edit = QLineEdit(self)
        self.sample_edit.setObjectName("pm_sample")
        self.sample_edit.setPlaceholderText(
            "optional: a run's folder or an event file (empty: a simulated "
            "5-picture run)")
        row.addWidget(self.sample_edit, 1)
        self._add_button(row, "Folder…", self.browse_sample_folder)
        self._add_button(row, "File…", self.browse_sample_file)
        col.addLayout(row)

        row = QHBoxLayout()
        self.serial_label = QLabel("Serial sample", self)
        row.addWidget(self.serial_label)
        self.serial_edit = QPlainTextEdit(self)
        self.serial_edit.setObjectName("pm_serial")
        self.serial_edit.setPlaceholderText(
            "optional, for a script that reads a serial port: what the port "
            "sends, one line per row, as 'seconds text' (1.5 GO) or just the "
            "text (one a second). The original and the converted script are "
            "then compared on it.")
        self.serial_edit.setMaximumHeight(52)
        row.addWidget(self.serial_edit, 1)
        col.addLayout(row)

        self.model_said = QLabel(coder_model_words(), self)
        self.model_said.setObjectName("pm_model")
        self.model_said.setWordWrap(True)
        col.addWidget(self.model_said)

        self.review_box = QCheckBox(
            "Second opinion: the Skeptic (another model) checks the copy and "
            "asks the coder model questions", self)
        self.review_box.setObjectName("pm_review")
        self.review_box.setChecked(actions.skeptic is not None)
        self.review_box.setVisible(actions.skeptic is not None)
        self.review_box.setToolTip(
            "Set the Skeptic's model in the Models tab; a different US model "
            "from the Coder's gives a real second opinion. Its concerns are "
            "shown and kept in the plugin's REVIEW.md; the test still decides.")
        col.addWidget(self.review_box)

        row = QHBoxLayout()
        row.addWidget(QLabel("Plugin name", self))
        self.name_edit = QLineEdit(self)
        self.name_edit.setObjectName("pm_name")
        row.addWidget(self.name_edit, 1)
        col.addLayout(row)

        self.status = QLabel("Pick a script and press Read.", self)
        self.status.setObjectName("pm_status")
        self.status.setWordWrap(True)
        col.addWidget(self.status)

        split = QSplitter(Qt.Orientation.Horizontal, self)
        left = QWidget(split)
        lc = QVBoxLayout(left)
        lc.setContentsMargins(0, 0, 0, 0)
        lc.addWidget(QLabel("Your script (unchanged)", left))
        self.before = QPlainTextEdit(left)
        self.before.setObjectName("pm_before")
        self.before.setReadOnly(True)
        self.before.setFont(mono_font())
        self.before.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        lc.addWidget(self.before)
        right = QWidget(split)
        rc = QVBoxLayout(right)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.addWidget(QLabel("As a Typhon script (you may edit it)", right))
        self.after = QPlainTextEdit(right)
        self.after.setObjectName("pm_after")
        self.after.setFont(mono_font())
        self.after.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.after.textChanged.connect(self._after_changed)
        rc.addWidget(self.after)
        split.addWidget(left)
        split.addWidget(right)
        col.addWidget(split, 3)

        low = QSplitter(Qt.Orientation.Horizontal, self)
        self.found = QTreeWidget(low)
        self.found.setObjectName("pm_found")
        self.found.setHeaderLabels(["Setting", "Kind", "Default",
                                    "Came from"])
        low.addWidget(self.found)
        self.log = QPlainTextEdit(low)
        self.log.setObjectName("pm_log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        low.addWidget(self.log)
        col.addWidget(low, 2)

        row = QHBoxLayout()
        self.convert_btn = self._add_button(row, "Convert with the coder model",
                                        self.convert)
        self.test_btn = self._add_button(row, "Test", self.test)
        self.make_btn = self._add_button(row, "Make plugin", self.make)
        self.anyway_btn = self._add_button(row, "Make anyway",
                                           self.make_anyway)
        self.anyway_btn.setToolTip(
            "Make the plugin although it does not do what your script does "
            "on the shadow camera. The differences are kept in the plugin's "
            "folder, MADE_ANYWAY.txt.")
        self.anyway_btn.hide()
        self.install_btn = self._add_button(row, "Install into Typhon",
                                        self.install)
        self.stop_btn = self._add_button(row, "Stop", self.stop)
        row.addStretch(1)
        self._add_button(row, "Close", self.close)
        col.addLayout(row)

        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.poll)
        self.timer.start()
        self._show_kind()
        self._enable()
        if script:
            self.read_script()

    # -- small helpers --------------------------------------------------
    def _add_button(self, row: QHBoxLayout, text: str,
                slot: Callable[[], Any]) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName("pm_" + "".join(
            c for c in text.lower() if c.isalnum())[:20])
        button.clicked.connect(lambda _=False: slot())
        row.addWidget(button)
        return button

    def kind(self, text: Optional[str] = None) -> str:
        """pm.POSTPROCESS or pm.TRIGGER: the Kind picked, or (Auto) told
        from `text`, else the right side, the original or the
        description."""
        picked = KIND_CHOICES[max(0, self.kind_box.currentIndex())][1]
        if picked:
            return picked
        if text is None:
            text = self.after.toPlainText() or self.original or (
                self.description.toPlainText()
                if self.new_box.isChecked() else "")
        return pm.guess_kind(text)

    def _read(self, text: str, name: str = "script.py") -> Any:
        return pm.read(text, name, self.kind(text))

    def _kind_changed(self, _index: int = 0) -> None:
        self._show_kind()
        self._show_settings()
        self._enable()

    def _show_kind(self) -> None:
        kind = self.kind()
        self.local_box.setEnabled(kind == pm.TRIGGER)
        for widget in (self.serial_label, self.serial_edit):
            widget.setVisible(kind == pm.TRIGGER)
        self.kind_said.setText(
            "makes a trigger-source plugin (Trigger from)"
            if kind == pm.TRIGGER else
            "makes a post-processing plugin (runs on recordings)")

    def say(self, text: str) -> None:
        """A line for the log, from any thread."""
        with self._lock:
            self._lines.append(str(text))

    def busy(self) -> bool:
        return self._job is not None and self._job.is_alive()

    def _run(self, work: Callable[[], None],
             done: Optional[Callable[[], None]] = None) -> None:
        if self.busy():
            self.status.setText("Wait for the step running now, or Stop it.")
            return
        self._stop.clear()

        def body() -> None:
            try:
                work()
            except Exception as exc:                      # noqa: BLE001
                self.say(f"Failed: {type(exc).__name__}: {exc}")
        self._done = done
        self._job = threading.Thread(target=body, daemon=True,
                                     name="postprocess-maker")
        self._job.start()
        self._enable()

    def wait(self, seconds: float = 600.0) -> None:
        """For tests: until the step running now has ended, then poll; and
        so on while a step starts the next (Make: compare, then check)."""
        import time as _time
        end = _time.monotonic() + seconds
        while True:
            job = self._job
            if job is not None:
                job.join(max(0.0, end - _time.monotonic()))
            self.poll()
            if self._job is None or self._job is job or \
                    _time.monotonic() >= end:
                break
        self.poll()                     # what the last step said

    def poll(self) -> None:
        with self._lock:
            lines, self._lines = self._lines, []
        for line in lines:
            self.log.appendPlainText(line)
        if self._job is not None and not self._job.is_alive():
            self._job = None
            done, self._done = self._done, None
            if done is not None:
                done()
            self._enable()

    def _enable(self) -> None:
        busy = self.busy()
        text = self.after.toPlainText().strip()
        ready = bool(text) and self._read(text).ok
        has_source = bool(self.original.strip()) or (
            self.new_box.isChecked() and
            bool(self.description.toPlainText().strip()))
        for button in (self.browse_btn, self.read_btn):
            button.setEnabled(not busy)
        self.convert_btn.setEnabled(not busy and has_source)
        self.test_btn.setEnabled(not busy and ready)
        self.make_btn.setEnabled(not busy and ready)
        self.install_btn.setEnabled(not busy and self.made is not None
                                    and self.checked_ok)
        self.stop_btn.setEnabled(busy)

    def _after_changed(self) -> None:
        self._show_kind()
        self.made = None
        self.checked_ok = False
        self.differences = ""
        self.review = None
        self.anyway_btn.hide()
        self._show_settings()
        self._enable()

    def _new_toggled(self, on: bool) -> None:
        self.description.setVisible(on)
        if on:
            self.original = ""
            self.before.setPlainText("")
            self.status.setText("Describe the script, then press Convert "
                                "to have the coder model write it.")
        self._enable()

    # -- the script -----------------------------------------------------
    def browse_script(self) -> None:
        got = self.actions.ask_file("Python script",
                                    self.script_edit.text())
        if got:
            self.script_edit.setText(got)
            self.read_script()

    def browse_sample_folder(self) -> None:
        got = self.actions.ask_folder(self.sample_edit.text())
        if got:
            self.sample_edit.setText(got)

    def browse_sample_file(self) -> None:
        got = self.actions.ask_file("Sample recording",
                                    self.sample_edit.text())
        if got:
            self.sample_edit.setText(got)

    def read_script(self) -> bool:
        path = Path(self.script_edit.text().strip())
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            self.status.setText(f"The script cannot be read: {exc}")
            return False
        self.new_box.setChecked(False)
        self.original = text
        self.before.setPlainText(text)
        contract = self._read(text, path.name)
        self._show_kind()
        if contract.ok:
            self.after.setPlainText(text)
            self.status.setText(
                f"\"{contract.name}\" already follows the contract: no model "
                f"is needed. Test it, then Make plugin.")
        else:
            self.after.setPlainText("")
            self.status.setText(
                "It does not follow the contract yet ("
                + "; ".join(contract.problems[:3]) +
                "). Press Convert to have the coder model rewrite a copy.")
        if not self.name_edit.text().strip():
            self.name_edit.setText(contract.name if contract.ok else
                                   path.stem.replace("_", " ").capitalize())
        self._show_settings()
        self._enable()
        return contract.ok

    def _show_settings(self) -> None:
        self.found.clear()
        text = self.after.toPlainText()
        if not text.strip():
            return
        contract = self._read(text)
        if not contract.ok:
            item = QTreeWidgetItem(["(not yet)", "", "",
                                    "; ".join(contract.problems)[:200]])
            self.found.addTopLevelItem(item)
            return
        where = dict(pm.settings_found(self.original, contract)) \
            if self.original else {}
        for f in contract.fields:
            default = ", ".join(f.choices) if f.kind == "choice" \
                else str(f.default)
            self.found.addTopLevelItem(QTreeWidgetItem(
                [f.key, f.kind, default, where.get(f.key, "new")]))
        for i in range(4):
            self.found.resizeColumnToContents(i)

    def _sample(self) -> Optional[str]:
        text = self.sample_edit.text().strip()
        return text or None

    # -- convert --------------------------------------------------------
    # -- the shadow camera (trigger kind) -------------------------------
    def shadow(self) -> Any:
        """The original on the shadow camera (council_core.trigger_
        shadow), run once per original and serial sample; None without an
        original. Call from the work thread."""
        if not self.original.strip():
            return None
        from council_core import trigger_shadow
        key = (self.original, self.serial_edit.toPlainText())
        if key != self._shadow_key:
            self.say("Running your script on the shadow camera (pretend "
                     "camera, virtual clock)…")
            sample = trigger_shadow.parse_sample(key[1])
            self._shadow = trigger_shadow.shadow_original(
                self.original, serial=sample or None, stop=self._stop)
            self._shadow_key = key
            if self._shadow.comparable:
                self.say(trigger_shadow.describe(self._shadow))
            else:
                self.say(f"Not compared with your script: "
                         f"{self._shadow.why}.")
        return self._shadow

    def convert(self) -> None:
        source = self.original
        description = self.description.toPlainText() \
            if self.new_box.isChecked() else ""
        sample = self._sample()
        name = Path(self.script_edit.text()).name
        kind = self.kind(source or description)
        local = self.local_box.isChecked()
        box: dict = {}
        self.status.setText("The coder model is working on it…")
        tokens: List[str] = []

        def on_token(token: str) -> None:
            tokens.append(token)
            if "\n" in token:
                self.say("".join(tokens).rstrip("\n"))
                tokens.clear()

        def tester(code: str, contract: Any) -> str:
            if kind == pm.TRIGGER:
                problem, printed = pm.try_trigger(code, contract,
                                                  local_network=local,
                                                  stop=self._stop,
                                                  shadow=box.get("shadow"))
                box["differs"] = isinstance(problem, pm.Mismatch)
            else:
                problem, printed = pm.try_script(code, contract,
                                                 recording=sample,
                                                 stop=self._stop)
            self.say(printed or problem)
            return problem

        def work() -> None:
            target = ""
            if kind == pm.TRIGGER and source.strip():
                from council_core import trigger_shadow
                box["shadow"] = self.shadow()
                if box["shadow"] is not None:
                    target = trigger_shadow.describe(box["shadow"])
            box["result"] = pm.convert(
                source, self.actions.chat, name=name,
                description=description, kind=kind, tester=tester,
                on_token=on_token,
                should_stop=self._stop.is_set, say=self.say,
                target=target)
            if tokens:
                self.say("".join(tokens))
            result = box["result"]
            if self.actions.skeptic is not None and \
                    self.review_box.isChecked() and source.strip() and \
                    result.script and not result.untested and \
                    not self._stop.is_set():
                from council_core import maker_council
                if maker_council.same_model():
                    self.say("The Skeptic answers from the same model as "
                             "the Coder: set another model for it in the "
                             "Models tab for a real second opinion.")
                measured = ("Both run on a pretend camera: the copy fires "
                            "when the original does." if kind == pm.TRIGGER
                            and box.get("shadow") is not None and result.ok
                            else "")
                review = maker_council.review(
                    source, result.script, kind, self.actions.chat,
                    self.actions.skeptic, tester=tester,
                    problem=result.problem, measured=measured, say=self.say,
                    should_stop=self._stop.is_set)
                box["review"] = review
                if review.changed:
                    result.script, result.contract = (review.script,
                                                      review.contract)
                    result.problem = review.problem

        def done() -> None:
            result = box.get("result")
            if result is None:
                self.status.setText("The conversion failed: see the log.")
                return
            if result.script and self.kind_box.currentIndex() == 0:
                # Auto: keep the kind it was converted as.
                self.kind_box.setCurrentIndex(
                    [k for _w, k in KIND_CHOICES].index(kind))
            if result.script:
                self.after.setPlainText(result.script)
                self.review = box.get("review")
                if isinstance(result.problem, pm.Mismatch):
                    self.differences = str(result.problem)
                if result.contract is not None and result.contract.ok and \
                        not self.name_edit.text().strip():
                    self.name_edit.setText(result.contract.name)
            for note in result.notes:
                self.say(f"Model: {note}")
            review = box.get("review")
            opinion = ""
            if review is not None:
                opinion = (" The Skeptic agreed." if review.agreed else
                           f" The Skeptic still has {len(review.open)} "
                           f"concern(s): read them in the log."
                           if review.open else
                           f" No second opinion: {review.note}"
                           if review.note else "")
            if result.ok:
                how = (f"in {result.rounds} round(s)" if result.used_model
                       else "with no model")
                self.status.setText(
                    f"Converted {how} and it ran.{opinion} Check the two "
                    f"sides and the settings found, then Make plugin.")
            elif result.untested:
                how = (f"in {result.rounds} round(s)" if result.used_model
                       else "with no model")
                self.status.setText(
                    f"Converted {how}, but not run: "
                    f"{result.problem.splitlines()[0][len(pm.NOT_TESTED):]}")
            else:
                self.status.setText(
                    f"Not done after {result.rounds} round(s): "
                    f"{result.problem.splitlines()[0] if result.problem else ''}"
                    f" You can edit the right side and press Test.")
        self._run(work, done)

    # -- test -----------------------------------------------------------
    def test(self) -> None:
        code = self.after.toPlainText()
        kind = self.kind(code)
        contract = pm.read(code, kind=kind)
        sample = self._sample()
        local = self.local_box.isChecked()
        box: dict = {}
        if kind == pm.TRIGGER:
            self.status.setText(
                f"Running it for {pm.TRIGGER_TEST_SECONDS:.0f} s with no "
                f"camera, then Stop…")
        else:
            self.status.setText("Running it on "
                                f"{sample or 'a simulated 5-picture run'}…")

        def work() -> None:
            if kind == pm.TRIGGER:
                box["answer"] = pm.try_trigger(code, contract,
                                               local_network=local,
                                               stop=self._stop,
                                               shadow=self.shadow())
            else:
                box["answer"] = pm.try_script(code, contract,
                                              recording=sample,
                                              stop=self._stop)

        def done() -> None:
            problem, printed = box.get("answer", ("failed", ""))
            self.say(printed or problem)
            self.differences = str(problem) if isinstance(
                problem, pm.Mismatch) else ""
            self.status.setText(problem.splitlines()[0] if problem else
                                "It ran. Make plugin when you are happy.")
        self._run(work, done)

    # -- make, check, install --------------------------------------------
    def make_anyway(self) -> None:
        """Make it although it differs from the original (D1): the
        differences go into MADE_ANYWAY.txt in the plugin's folder."""
        self._anyway = True
        self.anyway_btn.hide()
        self._make_now()

    def make(self) -> None:
        """Make plugin. A trigger script is first run beside the original
        on the shadow camera: if it does not do the same, it is not made
        (Make anyway makes it all the same)."""
        self._anyway = False
        code = self.after.toPlainText()
        if self.kind(code) != pm.TRIGGER or not self.original.strip():
            self._make_now()
            return
        contract = pm.read(code, kind=pm.TRIGGER)
        if not contract.ok:
            self._make_now()           # package() says what is wrong
            return
        self.status.setText("Comparing it with your script on the shadow "
                            "camera…")
        box: dict = {}

        def work() -> None:
            shadow = self.shadow()
            if shadow is None or not shadow.comparable:
                box["problem"] = ""
                return
            unused = pm.unused_settings(code, contract)
            from council_core import trigger_shadow
            got = trigger_shadow.compare(shadow, code, contract.defaults(),
                                         stop=self._stop)
            problems = ([got.text] if not got.ok else []) + (
                ["Settings that change nothing:\n- " +
                 "\n- ".join(unused)] if unused else [])
            box["problem"] = "\n\n".join(problems)

        def done() -> None:
            problem = box.get("problem")
            if problem is None:
                self.status.setText("The comparison could not run: see the "
                                    "log.")
                return
            if problem:
                self.differences = problem
                self.say(problem)
                self.status.setText(
                    "Not made: it does not do what your script does on the "
                    "shadow camera (see the log). Convert again, edit the "
                    "right side, or press Make anyway.")
                self.anyway_btn.show()
                return
            self.differences = ""
            self._make_now()
        self._run(work, done)

    def _make_now(self) -> None:
        code = self.after.toPlainText()
        name = self.name_edit.text().strip()
        try:
            folder = pm.package(code, name, pm.vault_folder(
                self.actions.vault_dir), kind=self.kind(code),
                local_network=self.local_box.isChecked())
        except (ValueError, OSError) as exc:
            self.status.setText(f"Not made: {exc}")
            return
        self.made = folder
        self.checked_ok = False
        if self._anyway and self.differences:
            pm.write_made_anyway(folder, self.differences)
        if self.review is not None:
            pm.write_text_atomic(folder / "REVIEW.md",
                                 self.review.markdown())
        self.say(f"Made {folder}")
        self.status.setText(f"Made {folder.name}. Checking it as Typhon "
                            f"would (a minute or so)…")
        box: dict = {}

        def work() -> None:
            box["check"] = self.actions.check(folder)

        def done() -> None:
            result = box.get("check")
            if result is None:
                self.status.setText("The check could not run: see the log.")
                return
            self.say(result.output)
            self.checked_ok = bool(result.ok)
            skipped = [line.strip()[len("SKIP"):].strip() for line in
                       str(result.output or "").splitlines()
                       if line.strip().startswith("SKIP ")]
            self.status.setText(
                (f"{folder.name} passed the check, but some of it was not "
                 f"run here ({skipped[0]}): install what it needs, then "
                 f"Make plugin again before you trust it."
                 if skipped else
                 f"{folder.name} passed the check: Install into Typhon.")
                if result.ok else
                f"{folder.name} did not pass the check: see the log. Fix the "
                f"script on the right and Make plugin again.")
            self.actions.open_folder(folder)
        self._run(work, done)

    def install(self) -> None:
        if self.made is None:
            return
        try:
            got = pm.install(self.made, self.actions.plugins_folder())
        except (ValueError, OSError) as exc:
            self.status.setText(f"Not installed: {exc}")
            return
        moved = (f" The plugin it replaces was moved to {got.replaced}."
                 if got.replaced else "")
        self.say(f"Installed {got.folder}")
        self.status.setText(
            f"Installed into {got.folder.parent}.{moved} In Typhon "
            f"(plugins), open Plugins…, press Rescan, then Review and "
            f"approve….")

    def stop(self) -> None:
        self._stop.set()
        self.say("Stopping…")

    def closeEvent(self, event: Any) -> None:             # noqa: N802
        self._stop.set()
        super().closeEvent(event)
