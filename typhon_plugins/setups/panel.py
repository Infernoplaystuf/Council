"""
typhon.setups' window: the set-ups (starters, then the user's own), the
camera for each of the chosen one's roles, every change Apply will make,
Apply, Undo, Save current as setup, Delete.

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import core

REFRESH_MS = 1500
NONE = "(none)"
INTRO = ("Pick a set-up and press Apply: it fills every camera and plugin "
         "setting that job needs. Check the changes below first; Undo puts "
         "them back. Save current as setup keeps the rig as it is set now.")


class SetupsPanel(QWidget):
    """The inner widget of the Setups window."""

    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.plugin = plugin
        self._loading = True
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

        row = QHBoxLayout()
        row.addWidget(QLabel("Set-up", body))
        self.setup_box = QComboBox(body)
        self.setup_box.setMinimumContentsLength(28)
        row.addWidget(self.setup_box, 1)
        col.addLayout(row)
        self.about_label = QLabel("", body)
        self.about_label.setWordWrap(True)
        col.addWidget(self.about_label)

        self.roles_group = QGroupBox("Cameras", body)
        self.roles_form = QFormLayout(self.roles_group)
        col.addWidget(self.roles_group)
        self.role_boxes: Dict[str, QComboBox] = {}

        changes_group = QGroupBox("What Apply will change", body)
        changes_col = QVBoxLayout(changes_group)
        self.changes_view = QPlainTextEdit(changes_group)
        self.changes_view.setReadOnly(True)
        self.changes_view.setMinimumHeight(150)
        changes_col.addWidget(self.changes_view)
        self.notes_label = QLabel("", changes_group)
        self.notes_label.setWordWrap(True)
        changes_col.addWidget(self.notes_label)
        col.addWidget(changes_group)

        buttons = QHBoxLayout()
        self.apply_button = QPushButton("Apply", body)
        self.apply_button.setToolTip("Write the changes above to the "
                                     "cameras and plugins")
        self.undo_button = QPushButton("Undo", body)
        self.undo_button.setToolTip("Put back what the last Apply changed")
        self.delete_button = QPushButton("Delete", body)
        self.delete_button.setToolTip("Delete this saved set-up (the "
                                      "starters stay)")
        for b in (self.apply_button, self.undo_button, self.delete_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        col.addLayout(buttons)

        save_row = QHBoxLayout()
        self.name_edit = QLineEdit(body)
        self.name_edit.setPlaceholderText("Name for a new set-up")
        self.save_button = QPushButton("Save current as setup", body)
        self.save_button.setToolTip(
            "Keep each connected camera's capture set-up (and an Optris's "
            "Save a run as) and the settings of Buffer and pick and the "
            "NIR trigger helper when they are in use")
        save_row.addWidget(self.name_edit, 1)
        save_row.addWidget(self.save_button)
        col.addLayout(save_row)

        self.said_label = QLabel("", body)
        self.said_label.setWordWrap(True)
        col.addWidget(self.said_label)
        col.addStretch(1)

        self._cams_key: Any = None
        self._fill_setups(self.plugin.last())
        self._loading = False
        self._show_setup()

        self.setup_box.currentIndexChanged.connect(self._chosen)
        self.apply_button.clicked.connect(self.apply)
        self.undo_button.clicked.connect(self.undo)
        self.save_button.clicked.connect(self.save_current)
        self.delete_button.clicked.connect(self.delete)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    # -- the list --------------------------------------------------------------
    def _fill_setups(self, want: str = "") -> None:
        was, self._loading = self._loading, True
        try:
            current = want or self.setup_box.currentText()
            self.setup_box.clear()
            for s in self.plugin.setups():
                self.setup_box.addItem(s.name)
            i = self.setup_box.findText(current)
            self.setup_box.setCurrentIndex(max(0, i))
        finally:
            self._loading = was

    def chosen(self) -> Optional[core.Setup]:
        return self.plugin.find(self.setup_box.currentText())

    def choose(self, name: str) -> None:
        i = self.setup_box.findText(name)
        if i >= 0:
            self.setup_box.setCurrentIndex(i)
            self._show_setup()

    def _chosen(self, *_: Any) -> None:
        if not self._loading:
            self._show_setup()

    # -- one set-up --------------------------------------------------------------
    def _show_setup(self) -> None:
        setup = self.chosen()
        while self.roles_form.rowCount():
            self.roles_form.removeRow(0)
        self.role_boxes = {}
        if setup is None:
            self.about_label.setText("")
            self.changes_view.setPlainText("")
            self.notes_label.setText("")
            return
        self.about_label.setText(setup.about)
        self.delete_button.setEnabled(not setup.builtin)
        cams = self.plugin.cams()
        names = self.plugin.camera_names()
        self._cams_key = tuple((c.name, c.label) for c in cams)
        picks = self.plugin.picks(setup)
        was, self._loading = self._loading, True
        try:
            for role in setup.roles:
                box = QComboBox(self.roles_group)
                fit = core.candidates(role, cams)
                if role.optional or not fit:
                    box.addItem(NONE, "")
                for slot in fit:
                    box.addItem(names.get(slot, slot), slot)
                i = box.findData(picks.get(role.key, ""))
                box.setCurrentIndex(max(0, i))
                box.currentIndexChanged.connect(self._picked)
                self.roles_form.addRow(role.label, box)
                self.role_boxes[role.key] = box
        finally:
            self._loading = was
        self.roles_group.setVisible(bool(setup.roles))
        self.notes_label.setText("\n".join(setup.notes))
        self._preview()

    def picks(self) -> Dict[str, str]:
        return {k: str(box.currentData() or "")
                for k, box in self.role_boxes.items()}

    def _picked(self, *_: Any) -> None:
        if not self._loading:
            self._preview()

    def _preview(self) -> None:
        setup = self.chosen()
        if setup is None:
            return
        changes, problems = self.plugin.preview(setup, self.picks())
        lines = [c.words() for c in changes]
        if problems:
            lines = [f"Cannot apply: {p}" for p in problems] + [""] + lines
        elif changes and all(c.same or c.missing for c in changes):
            lines.insert(0, "Everything is already set this way.")
        self.changes_view.setPlainText("\n".join(lines))
        self.apply_button.setEnabled(not problems)
        self.undo_button.setEnabled(bool(self.plugin.can_undo()))

    def preview_lines(self) -> List[str]:
        return self.changes_view.toPlainText().splitlines()

    # -- buttons ------------------------------------------------------------------
    def apply(self) -> str:
        setup = self.chosen()
        if setup is None:
            return ""
        said = self.plugin.apply(setup, self.picks())
        self.said_label.setText(said)
        self._preview()
        return said

    def undo(self) -> str:
        said = self.plugin.undo_last()
        self.said_label.setText(said)
        self._preview()
        return said

    def save_current(self) -> str:
        name = self.name_edit.text()
        said = self.plugin.save_current(name)
        self.said_label.setText(said)
        if said.startswith("Saved"):
            self.name_edit.clear()
            self._fill_setups(" ".join(str(name).split()))
            self._show_setup()
        return said

    def delete(self) -> str:
        said = self.plugin.delete(self.setup_box.currentText())
        self.said_label.setText(said)
        if said.startswith("Deleted"):
            self._fill_setups()
            self._show_setup()
        return said

    # -- the timer ------------------------------------------------------------------
    def refresh(self) -> None:
        """A camera connected or closed since: the role lists again."""
        key = tuple((c.name, c.label) for c in self.plugin.cams())
        if key != self._cams_key:
            self._show_setup()
        else:
            self.undo_button.setEnabled(bool(self.plugin.can_undo()))
