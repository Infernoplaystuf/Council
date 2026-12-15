"""
typhon.layer_defects' window: which pictures, the classes, Annotate in
napari (alone or on linked cameras), Train, Find defects, Check results,
3-D view, and the Python napari runs in. Every edit is kept at once.

Qt widgets only (QtCore, QtGui, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any, List

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import plugin as plug

core = plug.core

REFRESH_MS = 700
INTRO = ("Paint defects over layer pictures in napari, train a pixel model "
         "on the paint, then let it find defects on new layers. Paint some "
         "Powder and Part too, not only defects. Linked cameras share one "
         "paint on the build plate (each needs its homography). Guide: "
         "docs/typhon_layer_defects.md.")
NOT_LINKED = "(not linked)"


def _button(text: str, parent: QWidget, tip: str = "") -> QPushButton:
    b = QPushButton(text, parent)
    if tip:
        b.setToolTip(tip)
    return b


class LayerDefectsPanel(QWidget):
    """The inner widget of Layer defects' window."""

    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("layer_defects_panel")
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

        # -- pictures ---------------------------------------------------------
        pics = QGroupBox("Pictures", body)
        row = QHBoxLayout(pics)
        self.source_box = QComboBox(pics)
        self.refresh_button = _button("Refresh", pics)
        row.addWidget(self.source_box, 1)
        row.addWidget(self.refresh_button)
        col.addWidget(pics)

        # -- classes ------------------------------------------------------------
        classes = QGroupBox("Classes", body)
        ccol = QVBoxLayout(classes)
        self.class_table = QTableWidget(0, 3, classes)
        self.class_table.setHorizontalHeaderLabels(["Name", "Colour",
                                                    "Defect"])
        self.class_table.verticalHeader().setVisible(True)
        self.class_table.setMinimumHeight(200)
        ccol.addWidget(self.class_table)
        crow = QHBoxLayout()
        self.new_class = QLineEdit(classes)
        self.new_class.setPlaceholderText("New class name")
        self.add_class_button = _button("Add", classes)
        self.remove_class_button = _button(
            "Remove selected", classes,
            "Paint of it already saved stays in the masks")
        crow.addWidget(self.new_class, 1)
        crow.addWidget(self.add_class_button)
        crow.addWidget(self.remove_class_button)
        ccol.addLayout(crow)
        col.addWidget(classes)

        # -- annotate -----------------------------------------------------------
        ann = QGroupBox("Annotate", body)
        form = QFormLayout(ann)
        self.set_box = QComboBox(ann)
        self.set_box.setEditable(True)
        self.set_box.setToolTip("Masks are kept in a set; type a new name to "
                                "start another")
        form.addRow("Set", self.set_box)
        self.link_box = QComboBox(ann)
        form.addRow("Linked cameras", self.link_box)
        self.annotate_button = _button(
            "Annotate in napari", ann,
            "Opens napari with the pictures; Save keeps the paint")
        form.addRow(self.annotate_button)
        lrow = QHBoxLayout()
        self.link_name = QLineEdit(ann)
        self.link_name.setPlaceholderText("Link name (e.g. Top pair)")
        self.link_cams = QLineEdit(ann)
        self.link_cams.setPlaceholderText("cam1, cam2")
        self.link_cams.setToolTip(
            "The camera folders' names, as Typhon saves several cameras: "
            "<folder>/<run>/<camera>/")
        self.save_link_button = _button("Save link", ann)
        self.remove_link_button = _button("Remove link", ann)
        lrow.addWidget(self.link_name, 1)
        lrow.addWidget(self.link_cams, 1)
        lrow.addWidget(self.save_link_button)
        lrow.addWidget(self.remove_link_button)
        form.addRow("New link", lrow)
        col.addWidget(ann)

        # -- train ----------------------------------------------------------------
        tr = QGroupBox("Train", body)
        tform = QFormLayout(tr)
        self.model_name = QLineEdit(tr)
        self.model_name.setPlaceholderText("Model name")
        tform.addRow("Model name", self.model_name)
        self.scale_box = QComboBox(tr)
        self.scale_box.addItems(["Full size", "Half size (faster)",
                                 "Quarter size (fastest)"])
        tform.addRow("Work at", self.scale_box)
        self.train_button = _button("Train", tr,
                                    "Learns from every saved mask of the set")
        tform.addRow(self.train_button)
        col.addWidget(tr)

        # -- find --------------------------------------------------------------
        fd = QGroupBox("Find defects", body)
        fform = QFormLayout(fd)
        self.model_box = QComboBox(fd)
        fform.addRow("Model", self.model_box)
        self.model_about = QLabel("", fd)
        self.model_about.setWordWrap(True)
        fform.addRow(self.model_about)
        frow = QHBoxLayout()
        self.find_button = _button("Find defects", fd)
        self.check_button = _button(
            "Check results in napari", fd,
            "Opens the results as paint: correct them, Save, and train "
            "again")
        self.view3d_button = _button("3-D view", fd)
        self.stop_button = _button("Stop", fd)
        for b in (self.find_button, self.check_button, self.view3d_button,
                  self.stop_button):
            frow.addWidget(b)
        fform.addRow(frow)
        self.after_run = QCheckBox("Find defects after each run", fd)
        fform.addRow(self.after_run)
        col.addWidget(fd)

        # -- napari ---------------------------------------------------------------
        nap = QGroupBox("napari", body)
        nform = QFormLayout(nap)
        self.python_edit = QLineEdit(nap)
        self.python_edit.setPlaceholderText("(Typhon's own Python)")
        self.python_edit.setToolTip(
            "The python.exe that has napari (pip install \"napari[all]\")")
        nform.addRow("Python for napari", self.python_edit)
        col.addWidget(nap)

        self.status_label = QLabel("", body)
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.status_label)
        col.addStretch(1)

        # -- wiring ------------------------------------------------------------
        self.refresh_button.clicked.connect(self.refresh)
        self.add_class_button.clicked.connect(self.add_class)
        self.remove_class_button.clicked.connect(self.remove_class)
        self.class_table.itemChanged.connect(self._class_edited)
        self.set_box.currentTextChanged.connect(self._set_changed)
        self.annotate_button.clicked.connect(self.annotate)
        self.save_link_button.clicked.connect(self.save_link)
        self.remove_link_button.clicked.connect(self.remove_link)
        self.train_button.clicked.connect(self.train)
        self.model_box.currentTextChanged.connect(self._model_changed)
        self.find_button.clicked.connect(
            lambda: self._say(self.plugin.find(self.source())))
        self.check_button.clicked.connect(
            lambda: self._say(self.plugin.check_results(self.source())))
        self.view3d_button.clicked.connect(
            lambda: self._say(self.plugin.show_3d(self.source())))
        self.stop_button.clicked.connect(self.plugin.stop)
        self.after_run.toggled.connect(
            lambda on: self._save({"after_run": bool(on)}))
        self.scale_box.currentIndexChanged.connect(
            lambda i: self._save({"scale": (1, 2, 4)[max(0, i)]}))
        self.python_edit.editingFinished.connect(
            lambda: self._save({"python": self.python_edit.text().strip()}))
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(REFRESH_MS)

    # -- filling ---------------------------------------------------------------
    @property
    def store(self) -> core.Store:
        return self.plugin.store

    def refresh(self) -> None:
        self._loading = True
        try:
            s = self.plugin.settings
            here = self.source_box.currentData()
            self.source_box.clear()
            for src in self.plugin.sources():
                self.source_box.addItem(self.plugin.source_words(src), src)
            want = here or (plug.SOURCE_DATASET + self.plugin.dataset
                            if self.plugin.dataset else "")
            if want:
                i = self.source_box.findData(want)
                if i >= 0:
                    self.source_box.setCurrentIndex(i)
            self._fill_classes()
            self.set_box.clear()
            self.set_box.addItems(self.store.sets() if self.store else [])
            self.set_box.setCurrentText(str(s.get("set") or
                                            core.DEFAULT_SET))
            self.link_box.clear()
            self.link_box.addItem(NOT_LINKED)
            links = self.store.links() if self.store else {}
            for name, cams in links.items():
                self.link_box.addItem(f"{name}: {', '.join(cams)}", name)
            if s.get("link"):
                i = self.link_box.findData(s.get("link"))
                if i >= 0:
                    self.link_box.setCurrentIndex(i)
            if not self.link_cams.text():
                self.link_cams.setText(", ".join(self._camera_names()))
            self.model_box.clear()
            self.model_box.addItems(self.store.models() if self.store else [])
            self.model_box.setCurrentText(str(s.get("model") or ""))
            if not self.model_name.text():
                self.model_name.setText(str(s.get("model") or "defects"))
            self.scale_box.setCurrentIndex({1: 0, 2: 1, 4: 2}.get(
                int(s.get("scale") or 1), 0))
            self.after_run.setChecked(bool(s.get("after_run")))
            self.python_edit.setText(str(s.get("python") or ""))
            self._show_model()
        finally:
            self._loading = False

    def _camera_names(self) -> List[str]:
        ctx = self.plugin.ctx
        if ctx is None:
            return []
        try:
            return [n for n, h in dict(ctx.cameras()).items()
                    if getattr(h, "kind", "frame") != "event"]
        except Exception:                                 # noqa: BLE001
            return []

    def _fill_classes(self) -> None:
        was = self._loading
        self._loading = True
        t = self.class_table
        classes = self.store.classes() if self.store else []
        t.setRowCount(len(classes))
        for r, c in enumerate(classes):
            name = QTableWidgetItem(c.name)
            name.setData(Qt.ItemDataRole.UserRole, c.index)
            t.setItem(r, 0, name)
            colour = QTableWidgetItem(c.colour)
            colour.setBackground(QColor(c.colour))
            colour.setToolTip("Type a colour such as #ff8800")
            t.setItem(r, 1, colour)
            box = QTableWidgetItem("")
            box.setFlags(Qt.ItemFlag.ItemIsUserCheckable
                         | Qt.ItemFlag.ItemIsEnabled)
            box.setCheckState(Qt.CheckState.Checked if c.defect
                              else Qt.CheckState.Unchecked)
            t.setItem(r, 2, box)
            t.setVerticalHeaderItem(r, QTableWidgetItem(str(c.index)))
        t.resizeColumnsToContents()
        self._loading = was

    def _show_model(self) -> None:
        name = self.model_box.currentText()
        self.model_about.setText(core.describe_model(self.store, name)
                                 if name and self.store else
                                 "no model yet: paint, then Train")

    # -- actions ---------------------------------------------------------------
    def source(self) -> str:
        return str(self.source_box.currentData() or plug.SOURCE_FRAME)

    def use_source(self, source: str) -> None:
        self.refresh()
        i = self.source_box.findData(source)
        if i >= 0:
            self.source_box.setCurrentIndex(i)

    def add_class(self) -> None:
        try:
            made = self.store.add_class(self.new_class.text())
        except core.DefectsError as exc:
            return self._say(str(exc))
        self.new_class.clear()
        self._fill_classes()
        self._say(f"added class {made.index}: {made.name}")

    def remove_class(self) -> None:
        row = self.class_table.currentRow()
        item = self.class_table.item(row, 0) if row >= 0 else None
        if item is None:
            return self._say("select a class first")
        try:
            held = self.store.remove_class(
                int(item.data(Qt.ItemDataRole.UserRole)))
        except core.DefectsError as exc:
            return self._say(str(exc))
        self._fill_classes()
        self._say(f"removed {item.text()}"
                  + (f" ({held} saved mask(s) still hold its paint)"
                     if held else ""))

    def _class_edited(self, item: QTableWidgetItem) -> None:
        if self._loading:
            return
        row = item.row()
        head = self.class_table.item(row, 0)
        if head is None:
            return
        index = int(head.data(Qt.ItemDataRole.UserRole))
        try:
            if item.column() == 0:
                self.store.rename_class(index, item.text())
            elif item.column() == 1:
                text = item.text().strip()
                if not QColor(text).isValid():
                    raise core.DefectsError(f"'{text}' is not a colour")
                self.store.set_class(index, colour=QColor(text).name())
            elif item.column() == 2:
                self.store.set_class(
                    index,
                    defect=item.checkState() == Qt.CheckState.Checked)
        except core.DefectsError as exc:
            self._say(str(exc))
        self._fill_classes()

    def _set_changed(self, text: str) -> None:
        if self._loading or not text.strip():
            return
        try:
            name = core.safe(core.check_name(text, "set name"))
        except core.DefectsError:
            return
        self._save({"set": name})

    def _model_changed(self, text: str) -> None:
        if not self._loading and text:
            self._save({"model": text})
        self._show_model()

    def annotate(self) -> None:
        text = self.set_box.currentText().strip() or core.DEFAULT_SET
        try:
            name = self.store.new_set(text)
        except core.DefectsError as exc:
            return self._say(str(exc))
        link = self.link_box.currentData() or ""
        self._save({"set": name, "link": link})
        self._say(self.plugin.annotate(self.source(), link))

    def save_link(self) -> None:
        cams = [c.strip() for c in self.link_cams.text().split(",")]
        try:
            self.store.save_link(self.link_name.text(), cams)
        except core.DefectsError as exc:
            return self._say(str(exc))
        name = self.link_name.text().strip()
        self._save({"link": name})
        self.refresh()
        self._say(f"linked {', '.join(c for c in cams if c)} as '{name}'")

    def remove_link(self) -> None:
        name = self.link_box.currentData()
        if not name:
            return self._say("pick a link to remove")
        self.store.remove_link(name)
        self._save({"link": ""})
        self.refresh()
        self._say(f"removed link '{name}'")

    def train(self) -> None:
        self._say(self.plugin.train(self.model_name.text(),
                                    (1, 2, 4)[max(0, self.scale_box.
                                                  currentIndex())]))

    def _save(self, values: dict) -> None:
        if self._loading:
            return
        said = self.plugin.update_settings(values)
        if said:
            self._say(said)

    def _say(self, text: Any) -> None:
        if text:
            self.status_label.setText(str(text))

    def tick(self) -> None:
        st = self.plugin.status()
        lines = list(st.get("lines", []))
        if st.get("napari_open"):
            lines.append("napari is open")
        text = "\n".join(lines) or st.get("said", "")
        if text and text != self.status_label.text():
            self.status_label.setText(text)
        models = self.store.models() if self.store else []
        have = [self.model_box.itemText(i)
                for i in range(self.model_box.count())]
        if models != have:
            self._loading = True
            keep = self.model_box.currentText() or str(
                self.plugin.settings.get("model") or "")
            self.model_box.clear()
            self.model_box.addItems(models)
            self.model_box.setCurrentText(keep)
            self._loading = False
            self._show_model()

    def close_down(self) -> None:
        self.timer.stop()
