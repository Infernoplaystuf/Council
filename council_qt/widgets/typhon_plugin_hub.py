"""
council_qt.widgets.typhon_plugin_hub — where Typhon's plugins live in the
modern layouts of the Layout dropdown, however many there are (Andy, 16
December 2026: "They have to have a way to account for ever increasing
numbers of plugins"; he picked I, J, L, O and S and the E + U and G + V
fusions from the round 3 mockups).

Today every plugin with a panel adds a button to the toolbar strip
(council_qt.widgets.plugin_panels.PluginStrip), so fifteen plugins are
fifteen buttons. The layouts that use this module hide those buttons
(the strip itself, with its "Plugins…" button, stays) and give the
plugins one place that holds five or five hundred:

    PluginHub     the catalog: every plugin the strip would show, each
                  with a kind (Triggers, Capture, Correct, Analyze, My
                  plugins, Other), an icon and the kind of camera it fits;
                  the pins kept beside the layout choice; opening a
                  plugin's window; BORROWING a plugin's panel out of its
                  window into the main window and giving it back
    PluginGrid    a pop-over of every plugin as a tile, grouped by kind,
                  with search and a star to pin (layout I; also the "+"
                  and "More" pickers of E, L, O and S)
    Palette       Ctrl+K: one search box over plugins, the window's
                  actions and the layouts (layout J)
    PanelFolds    plugin panels as folding sections in a scrolling column
                  (G's Plugins tab, S's cards)

A borrowed panel is the very widget the plugin built for its window
(host.build_panel, once): it moves into the main window and goes back to
its window when the layout changes, so a plugin never builds two panels
and never notices. Nothing here changes the plugin API.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

#: The kinds plugins are grouped by, in this order.
GROUPS: Tuple[str, ...] = ("Triggers", "Capture", "Correct", "Analyze",
                           "My plugins", "Other")
#: Built-in plugins: (kind, icon, a few words).
KNOWN: Dict[str, Tuple[str, str, str]] = {
    "typhon.trigger": ("Triggers", "trig", "sources, record runs"),
    "typhon.send_trigger": ("Triggers", "bolt", "fire a camera"),
    "typhon.plc": ("Triggers", "plc", "Do-More PLC, strobe lock"),
    "typhon.cxp_layers": ("Triggers", "layers", "CXP pulse layer saves"),
    "typhon.buffer_pick": ("Capture", "buffer", "max + sum frames"),
    "typhon.nir_link": ("Triggers", "trig", "linked NIR windows"),
    "typhon.setups": ("Capture", "sliders", "one-click set-ups"),
    "typhon.evk_layers": ("Capture", "layers", ".raw + MP4 per layer"),
    "typhon.crop": ("Capture", "crop", "cropped export"),
    "typhon.homography": ("Correct", "warp", "corrected view"),
    "typhon.lens": ("Correct", "lens", "lens distortion"),
    "typhon.classify": ("Analyze", "brain", "classifier + datasets"),
    "typhon.event_analysis": ("Analyze", "chart", "plume / laser proxy"),
    "typhon.layer_defects": ("Analyze", "defect", "defect annotation"),
    "typhon.evk_view": ("Analyze", "eye", "EVK4 density view"),
    "typhon.timing": ("Analyze", "pulse", "timing scan"),
}
#: The camera kind a plugin is for ("frame" or "event"); not listed: any.
FITS: Dict[str, str] = {
    "typhon.evk_layers": "event", "typhon.evk_view": "event",
    "typhon.event_analysis": "event", "typhon.homography": "frame",
    "typhon.lens": "frame", "typhon.cxp_layers": "frame",
    "typhon.classify": "frame", "typhon.layer_defects": "frame",
    "typhon.nir_link": "frame",
}
#: Words that place a plugin nobody listed above.
_WORDS = (("Triggers", ("trigger", "plc", "pulse", "serial", "gpio")),
          ("Correct", ("homograph", "lens", "distort", "correct", "warp")),
          ("Analyze", ("analys", "analyz", "classif", "defect", "view",
                       "count", "measure", "width")),
          ("Capture", ("record", "buffer", "capture", "save", "layer")))
_GROUP_ICON = {"Triggers": "trig", "Capture": "buffer", "Correct": "warp",
               "Analyze": "chart", "My plugins": "code", "Other": "puzzle"}
#: How many plugins are pinned before anyone picks, and which first.
DEFAULT_PINS = 3
FIRST_PINS = ("typhon.trigger", "typhon.classify", "typhon.plc")


@dataclass
class Entry:
    """One plugin as the layouts show it."""
    pid: str
    name: str
    group: str
    icon: str
    note: str
    fits: str = ""                     # "frame", "event" or "" (any)


def describe(pid: str, manifest: Any) -> Entry:
    """A plugin's kind, icon, note and camera fit, from what Typhon knows
    of its own plugins, else from its manifest's words."""
    name = str(getattr(manifest, "name", "") or pid)
    desc = str(getattr(manifest, "description", "") or "")
    if pid in KNOWN:
        group, icon, note = KNOWN[pid]
        return Entry(pid, name, group, icon, note, FITS.get(pid, ""))
    needs = tuple(getattr(manifest, "needs", ()) or ())
    fits = "event" if "events" in needs else ""
    note = desc.split(".")[0][:40] if desc else ""
    if getattr(manifest, "builtin", True) is False:
        group = "My plugins"
    elif getattr(manifest, "kind", "") == "source":
        group = "Triggers"
    else:
        text = f"{name} {desc}".lower()
        group = next((g for g, words in _WORDS
                      if any(w in text for w in words)), "Other")
    return Entry(pid, name, group, _GROUP_ICON[group], note or group, fits)


def matches(entry: Entry, text: str) -> bool:
    """Every word of `text` is somewhere in the plugin's name, kind or
    note (case ignored)."""
    hay = f"{entry.name} {entry.group} {entry.note} {entry.pid}".lower()
    return all(w in hay for w in text.lower().split())


# ======================================================================
class PluginHub:
    """The plugins of one window, for the modern layouts."""

    def __init__(self, app: Any, store: Any) -> None:
        self.app = app
        #: Reads and writes this app's layout file: store.get(key, default)
        #: and store.put(key, value).
        self.store = store
        #: pid -> (panel, its window, where it sits now).
        self._borrowed: Dict[str, Tuple[QWidget, Any]] = {}
        self._hidden: List[Tuple[QWidget, bool]] = []
        self._listeners: List[Callable[[], Any]] = []
        self._focus: Optional[Callable[[str], bool]] = None
        self._old_show: Any = None
        self._active = False

    # -- the strip -------------------------------------------------------
    @property
    def strip(self) -> Any:
        return getattr(self.app, "_plugin_strip", None)

    def entries(self) -> List[Entry]:
        """Every plugin with a panel that can run now, by kind then name."""
        strip = self.strip
        if strip is None:
            return []
        out = []
        for pid in strip.shown():
            try:
                manifest = strip.host.manifest(pid)
            except Exception:                             # noqa: BLE001
                manifest = None
            out.append(describe(pid, manifest))
        order = {g: i for i, g in enumerate(GROUPS)}
        out.sort(key=lambda e: (order.get(e.group, 99), e.name.lower()))
        return out

    def entry(self, pid: str) -> Optional[Entry]:
        return next((e for e in self.entries() if e.pid == pid), None)

    def start(self, focus: Optional[Callable[[str], bool]] = None) -> None:
        """A modern layout is up: the strip's plugin buttons hide (its
        Plugins… button stays) and a plugin asking to be shown goes
        through `focus` (a layout showing panels inside the window)."""
        self._active = True
        self._focus = focus
        strip = self.strip
        if strip is None:
            return
        strip.on_refresh.append(self._refreshed)
        self._hide_buttons()
        host = strip.host
        self._old_show = getattr(host, "show_panel_fn", None)
        host.show_panel_fn = self.open

    def stop(self) -> None:
        """Back as it was: every borrowed panel in its window, the strip's
        buttons shown, the plugins' own show_panel back to the strip."""
        if not self._active:
            return
        self._active = False
        self.give_back_all()
        for button, hidden in self._hidden:
            try:
                button.setVisible(not hidden)
            except RuntimeError:
                pass
        self._hidden = []
        self._listeners = []
        self._focus = None
        strip = self.strip
        if strip is None:
            return
        try:
            strip.on_refresh.remove(self._refreshed)
        except ValueError:
            pass
        if getattr(strip.host, "show_panel_fn", None) == self.open:
            strip.host.show_panel_fn = self._old_show or strip.open
        self._old_show = None

    def _hide_buttons(self) -> None:
        strip = self.strip
        for button in list(getattr(strip, "buttons", {}).values()):
            if not any(b is button for b, _h in self._hidden):
                self._hidden.append((button, button.isHidden()))
            button.hide()

    def listen(self, fn: Callable[[], Any]) -> None:
        """`fn` runs whenever a plugin is switched on or off."""
        self._listeners.append(fn)

    def _refreshed(self) -> None:
        self._hide_buttons()
        alive = {e.pid for e in self.entries()}
        for pid in list(self._borrowed):
            if pid not in alive:
                self._drop(pid)
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:                             # noqa: BLE001
                pass

    # -- pins --------------------------------------------------------------
    def pinned(self, key: str = "pinned") -> List[str]:
        """The pinned plugins (that can run now), in pinning order; at
        first the first few."""
        alive = [e.pid for e in self.entries()]
        saved = self.store.get(key, None)
        if not isinstance(saved, list):
            first = [p for p in FIRST_PINS if p in alive]
            rest = [p for p in alive if p not in first]
            return (first + rest)[:DEFAULT_PINS]
        return [p for p in saved if p in alive]

    def set_pinned(self, pids: Iterable[str], key: str = "pinned") -> None:
        self.store.put(key, list(dict.fromkeys(pids)))

    def toggle_pin(self, pid: str, key: str = "pinned") -> bool:
        """Pin or unpin `pid`; True when now pinned."""
        pins = self.pinned(key)
        if pid in pins:
            pins.remove(pid)
            now = False
        else:
            pins.append(pid)
            now = True
        self.set_pinned(pins, key)
        for fn in list(self._listeners):
            try:
                fn()
            except Exception:                             # noqa: BLE001
                pass
        return now

    # -- opening ------------------------------------------------------------
    def open(self, pid: str) -> bool:
        """Show plugin `pid`: where the layout shows panels, there; else
        its own window."""
        if self._focus is not None:
            try:
                if self._focus(pid):
                    return True
            except Exception:                             # noqa: BLE001
                pass
        strip = self.strip
        if strip is None:
            return False
        if pid in self._borrowed:
            self.give_back(pid)
        return bool(strip.open(pid))

    def pop_out(self, pid: str) -> bool:
        """Plugin `pid` back in its own window, shown."""
        self.give_back(pid)
        strip = self.strip
        return bool(strip.open(pid)) if strip is not None else False

    def borrow(self, pid: str, parent: QWidget) -> Optional[QWidget]:
        """Plugin `pid`'s panel, moved into `parent` (its window hidden);
        None when it has none."""
        if pid in self._borrowed:
            panel = self._borrowed[pid][0]
            panel.setParent(parent)
            panel.show()
            return panel
        strip = self.strip
        if strip is None:
            return None
        win = strip.ensure(pid)
        if win is None or win.inner is None:
            return None
        panel = win.inner
        win.hide()
        if not parent.styleSheet():
            # Panels are drawn for Typhon's light windows: inside the dark
            # layouts their holder dresses them dark (the panel's own style
            # sheet is not touched, so its window looks as before).
            parent.setStyleSheet(PANEL_STYLE)
        panel.setParent(parent)
        panel.show()
        self._borrowed[pid] = (panel, win)
        return panel

    def borrowed(self) -> List[str]:
        return list(self._borrowed)

    def give_back(self, pid: str) -> None:
        held = self._borrowed.pop(pid, None)
        if held is None:
            return
        panel, win = held
        strip = self.strip
        live = strip is not None and strip.windows.get(pid) is win
        try:
            if live:
                win.hold(panel)
                panel.show()
            else:                      # its plugin was switched off
                panel.setParent(None)
                panel.deleteLater()
        except RuntimeError:
            pass

    def _drop(self, pid: str) -> None:
        self.give_back(pid)

    def give_back_all(self) -> None:
        for pid in list(self._borrowed):
            self.give_back(pid)

    def manage(self) -> None:
        """The strip's Plugins window (switch plugins on and off)."""
        strip = self.strip
        if strip is not None:
            strip.open_plugins_window()


# ======================================================================
# Pieces the layouts share
# ======================================================================
def _clear(box: Any) -> None:
    while box.count():
        item = box.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


def popup_at(pop: QFrame, anchor: QWidget, below: bool = True) -> None:
    """Show pop-over `pop` under (or beside) `anchor`, on its screen."""
    pop.adjustSize()
    at = anchor.mapToGlobal(QPoint(0, anchor.height() + 4) if below
                            else QPoint(anchor.width() + 6, 0))
    screen = anchor.screen().availableGeometry() if anchor.screen() \
        else None
    if screen is not None:
        at.setX(max(screen.left(), min(at.x(), screen.right()
                                       - pop.width())))
        at.setY(max(screen.top(), min(at.y(), screen.bottom()
                                      - pop.height())))
    pop.move(at)
    pop.show()
    pop.raise_()


PANEL_STYLE = """
QWidget { background-color: #171c22; color: #e6edf3; }
QLabel, QCheckBox, QRadioButton { background: transparent; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit,
QListWidget, QTableWidget, QTreeWidget, QListView, QTableView {
  background-color: #0b0e11; color: #e6edf3; border: 1px solid #2a323c;
  border-radius: 5px; padding: 2px 5px; }
QComboBox QAbstractItemView { background-color: #171c22; color: #e6edf3;
  selection-background-color: #1f8a96; }
QPushButton { background-color: #232a33; color: #e6edf3;
  border: 1px solid #303844; border-radius: 6px; padding: 4px 10px; }
QPushButton:disabled { color: #66717d; }
QGroupBox { border: 1px solid #2a323c; border-radius: 6px; margin-top: 14px;
  padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; color: #9aa7b4; }
QTabBar::tab { background: #12161b; color: #9aa7b4; padding: 5px 10px;
  border: 1px solid #2a323c; }
QTabBar::tab:selected { background: #232a33; color: #ffffff; }
"""

POP_STYLE = """
QFrame#tyPluginPop { background-color: #151a20; border: 1px solid #303844;
  border-radius: 10px; }
QFrame#tyPluginPop QLabel { color: #e6edf3; background: transparent; }
QFrame#tyPluginPop QLabel[tyMuted="true"] { color: #9aa7b4; }
QFrame#tyPluginPop QLineEdit { background-color: #0b0e11; color: #e6edf3;
  border: 1px solid #303844; border-radius: 7px; padding: 6px 9px;
  font: 10pt 'Segoe UI'; }
QFrame#tyPluginPop QPushButton { background-color: #232a33; color: #e6edf3;
  border: 1px solid #303844; border-radius: 7px; padding: 4px 10px; }
QFrame#tyPluginPop QPushButton:checked { background-color: #1f8a96;
  border-color: #2bb3c0; color: #ffffff; }
QFrame#tyTile { background-color: #1b2128; border: 1px solid #2a323c;
  border-radius: 9px; }
QFrame#tyTile:hover { border-color: #2bb3c0; }
QToolButton#tyStar { border: none; background: transparent; }
QListWidget#tyPaletteList { background: transparent; border: none;
  color: #e6edf3; font: 10pt 'Segoe UI'; outline: 0; }
QListWidget#tyPaletteList::item { padding: 6px 8px; border-radius: 6px; }
QListWidget#tyPaletteList::item:selected { background-color: #1f8a96;
  color: #ffffff; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
"""


def _muted(text: str, parent: QWidget, upper: bool = False) -> QLabel:
    lab = QLabel(text.upper() if upper else text, parent)
    lab.setProperty("tyMuted", True)
    lab.setStyleSheet("QLabel { color: #9aa7b4; font: %s 8.5pt 'Segoe UI';"
                      " background: transparent; }"
                      % ("bold" if upper else "normal"))
    return lab


class _Tile(QFrame):
    """One plugin in the grid: icon, name, note and a star to pin."""

    def __init__(self, entry: Entry, pinned: bool, icon: Callable[..., Any],
                 pick: Callable[[str], Any], star: Optional[Callable[[str],
                                                                     Any]],
                 parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tyTile")
        self.pid = entry.pid
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"Open {entry.name}")
        self.setFixedSize(150, 92)
        self._pick = pick
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 8, 8, 8)
        box.setSpacing(3)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        glyph = QLabel(self)
        glyph.setPixmap(icon(entry.icon, "#2bb3c0", 18).pixmap(18, 18))
        top.addWidget(glyph)
        top.addStretch(1)
        self.star = None
        if star is not None:
            self.star = QToolButton(self)
            self.star.setObjectName("tyStar")
            self.star.setCheckable(True)
            self.star.setChecked(pinned)
            self.star.setText("★" if pinned else "☆")
            self.star.setStyleSheet("QToolButton { color: %s; border: none;"
                                    " font: 12pt; background: transparent; }"
                                    % ("#f2c14e" if pinned else "#4b5563"))
            self.star.setToolTip("Pin to the top" if not pinned
                                 else "Unpin")
            self.star.clicked.connect(lambda _c=False: star(entry.pid))
            top.addWidget(self.star)
        box.addLayout(top)
        name = QLabel(entry.name, self)
        name.setWordWrap(True)
        name.setStyleSheet("QLabel { color: #e6edf3; font: bold 9.5pt"
                           " 'Segoe UI'; background: transparent; }")
        box.addWidget(name)
        box.addWidget(_muted(entry.note, self))
        box.addStretch(1)

    def mouseReleaseEvent(self, event: Any) -> None:     # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick(self.pid)
        super().mouseReleaseEvent(event)


class PluginGrid(QFrame):
    """Every plugin as a tile, grouped by kind, with search and pins: a
    pop-over (layout I's grid button; E, L, O and S's pickers)."""

    COLUMNS = 4

    def __init__(self, hub: PluginHub, icon: Callable[..., Any],
                 parent: QWidget, *, pick: Optional[Callable[[str],
                                                             Any]] = None,
                 only: Optional[Callable[[Entry], bool]] = None,
                 pin_key: Optional[str] = "pinned",
                 title: str = "") -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("tyPluginPop")
        self.setStyleSheet(POP_STYLE)
        self.hub = hub
        self._icon = icon
        self._pick_fn = pick
        self._only = only
        self.pin_key = pin_key
        self.setFixedWidth(150 * self.COLUMNS + 8 * (self.COLUMNS - 1) + 54)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 14, 16, 12)
        box.setSpacing(8)
        if title:
            head = QLabel(title, self)
            head.setStyleSheet("QLabel { color: #e6edf3; font: bold 11pt"
                               " 'Segoe UI'; background: transparent; }")
            box.addWidget(head)
        top = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.fill())
        top.addWidget(self.search, 1)
        self.only_pinned = QPushButton("Pinned", self)
        self.only_pinned.setCheckable(True)
        self.only_pinned.toggled.connect(lambda _c: self.fill())
        self.only_pinned.setVisible(pin_key is not None)
        top.addWidget(self.only_pinned)
        box.addLayout(top)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMaximumHeight(520)
        self.scroll.setMinimumHeight(300)
        self.body = QWidget(self.scroll)
        self.list_box = QVBoxLayout(self.body)
        self.list_box.setContentsMargins(0, 0, 0, 0)
        self.list_box.setSpacing(6)
        self.scroll.setWidget(self.body)
        box.addWidget(self.scroll, 1)
        foot = QHBoxLayout()
        self.foot = _muted("", self)
        foot.addWidget(self.foot, 1)
        manage = QPushButton("Switch plugins on or off…", self)
        manage.clicked.connect(lambda _c=False: (self.hide(), hub.manage()))
        foot.addWidget(manage)
        box.addLayout(foot)
        self.tiles: List[_Tile] = []
        self.fill()

    def shown_entries(self) -> List[Entry]:
        text = self.search.text().strip()
        pins = self.hub.pinned(self.pin_key) if self.pin_key else []
        out = []
        for e in self.hub.entries():
            if self._only is not None and not self._only(e):
                continue
            if text and not matches(e, text):
                continue
            if self.only_pinned.isChecked() and e.pid not in pins:
                continue
            out.append(e)
        return out

    def fill(self) -> None:
        _clear(self.list_box)
        self.tiles = []
        entries = self.shown_entries()
        pins = self.hub.pinned(self.pin_key) if self.pin_key else []
        total = len(self.hub.entries())
        self.search.setPlaceholderText(f"Search {total} plugins…")
        for group in GROUPS:
            mine = [e for e in entries if e.group == group]
            if not mine:
                continue
            self.list_box.addWidget(_muted(f"{group} · {len(mine)}",
                                           self.body, upper=True))
            grid = QGridLayout()
            grid.setSpacing(8)
            for n, e in enumerate(mine):
                tile = _Tile(e, e.pid in pins, self._icon, self._picked,
                             self._star if self.pin_key else None,
                             self.body)
                grid.addWidget(tile, n // self.COLUMNS, n % self.COLUMNS)
                self.tiles.append(tile)
            grid.setColumnStretch(self.COLUMNS, 1)
            self.list_box.addLayout(grid)
        if not entries:
            self.list_box.addWidget(_muted(
                "No plugin matches." if total else
                "No plugins with a panel are switched on.", self.body))
        self.list_box.addStretch(1)
        self.foot.setText("★ pins a plugin to the top." if self.pin_key
                          else "")

    def _picked(self, pid: str) -> None:
        self.hide()
        if self._pick_fn is not None:
            self._pick_fn(pid)
        else:
            self.hub.open(pid)

    def _star(self, pid: str) -> None:
        self.hub.toggle_pin(pid, self.pin_key or "pinned")
        self.fill()

    def open_at(self, anchor: QWidget) -> None:
        self.search.clear()
        self.fill()
        popup_at(self, anchor)
        self.search.setFocus()


@dataclass
class Command:
    """One line of the palette."""
    section: str                       # Plugins, Actions, Show, Layouts
    text: str
    run: Callable[[], Any]
    hint: str = ""
    icon: str = ""


class Palette(QFrame):
    """Ctrl+K: type, arrow, Enter. Plugins, the window's actions and the
    layouts in one list (layout J)."""

    SECTIONS = ("Recent", "Plugins", "Actions", "Show", "Layouts")
    RECENT = 5

    def __init__(self, hub: PluginHub, icon: Callable[..., Any],
                 commands: Callable[[], List[Command]],
                 parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("tyPluginPop")
        self.setStyleSheet(POP_STYLE)
        self.hub = hub
        self._icon = icon
        self._commands = commands
        self.setFixedWidth(620)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 12, 12, 10)
        box.setSpacing(8)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search plugins, settings, actions")
        self.search.textChanged.connect(lambda _t: self.fill())
        self.search.returnPressed.connect(self.run_current)
        self.search.installEventFilter(self)
        box.addWidget(self.search)
        self.list = QListWidget(self)
        self.list.setObjectName("tyPaletteList")
        self.list.setMinimumHeight(360)
        self.list.setIconSize(QSize(16, 16))
        self.list.itemActivated.connect(lambda _i: self.run_current())
        self.list.itemClicked.connect(lambda _i: self.run_current())
        box.addWidget(self.list, 1)
        box.addWidget(_muted("↑↓ move · Enter open · Esc close", self))
        self.shown: List[Command] = []

    def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802
        from PySide6.QtCore import QEvent
        if watched is self.search and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._move(1 if key == Qt.Key.Key_Down else -1)
                return True
        return False

    def _move(self, step: int) -> None:
        rows = [i for i in range(self.list.count())
                if self.list.item(i).flags() & Qt.ItemFlag.ItemIsSelectable]
        if not rows:
            return
        now = self.list.currentRow()
        later = [r for r in rows if (r > now if step > 0 else r < now)]
        nxt = (later[0] if step > 0 else later[-1]) if later else now
        self.list.setCurrentRow(nxt)

    def _recent(self) -> List[str]:
        saved = self.hub.store.get("recent", [])
        return [str(t) for t in saved] if isinstance(saved, list) else []

    def fill(self) -> None:
        self.list.blockSignals(True)
        while self.list.count():
            self.list.takeItem(0)
        self.list.blockSignals(False)
        self.shown = []
        text = self.search.text().strip().lower()
        commands = self._commands()
        groups: Dict[str, List[Command]] = {s: [] for s in self.SECTIONS}
        if not text:
            by_text = {c.text: c for c in commands}
            for t in self._recent():
                if t in by_text:
                    c = by_text[t]
                    groups["Recent"].append(Command("Recent", c.text, c.run,
                                                    c.hint, c.icon))
        for c in commands:
            hay = f"{c.text} {c.hint} {c.section}".lower()
            if all(w in hay for w in text.split()):
                groups.setdefault(c.section, []).append(c)
        first = None
        for section in self.SECTIONS:
            items = groups.get(section) or []
            if not items:
                continue
            head = QListWidgetItem(section.upper(), self.list)
            head.setFlags(Qt.ItemFlag.NoItemFlags)
            head.setForeground(Qt.GlobalColor.gray)
            for c in items:
                label = c.text + (f"    ·  {c.hint}" if c.hint else "")
                item = QListWidgetItem(label, self.list)
                if c.icon:
                    item.setIcon(self._icon(c.icon, "#2bb3c0", 16))
                item.setData(Qt.ItemDataRole.UserRole, len(self.shown))
                self.shown.append(c)
                if first is None:
                    first = item
        if first is not None:
            self.list.setCurrentItem(first)

    def run_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        index = item.data(Qt.ItemDataRole.UserRole)
        if index is None:
            return
        command = self.shown[int(index)]
        recent = [t for t in self._recent() if t != command.text]
        self.hub.store.put("recent", ([command.text] + recent)[:self.RECENT])
        self.hide()
        command.run()

    def open_at(self, anchor: QWidget) -> None:
        self.search.clear()
        self.fill()
        top = anchor.window()
        self.adjustSize()
        at = top.mapToGlobal(QPoint((top.width() - self.width()) // 2, 70))
        self.move(at)
        self.show()
        self.raise_()
        self.search.setFocus()


class PanelFolds(QWidget):
    """Plugin panels as folding sections in a scrolling column: G's
    Plugins tab (every plugin, with a filter) and S's cards (the ones
    picked, with remove and move up / down)."""

    def __init__(self, hub: PluginHub, icon: Callable[..., Any],
                 parent: QWidget, *, cards_key: Optional[str] = None,
                 add: Optional[Callable[[QWidget], Any]] = None) -> None:
        super().__init__(parent)
        self.hub = hub
        self._icon = icon
        self.cards_key = cards_key
        self.folds: Dict[str, Any] = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        top = QHBoxLayout()
        self.filter = QLineEdit(self)
        self.filter.setPlaceholderText("Filter plugins")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(lambda _t: self._apply_filter())
        top.addWidget(self.filter, 1)
        manage = QPushButton("On / off…", self)
        manage.setToolTip("Switch plugins on or off in this project")
        manage.clicked.connect(lambda _c=False: hub.manage())
        top.addWidget(manage)
        box.addLayout(top)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            " QWidget#tyFolds { background-color: #12161b; }"
            " QWidget#tyFolds QToolButton#tyCardTool { color: #9aa7b4;"
            " border: none; background: transparent; font: 11pt; }"
            " QWidget#tyFolds QToolButton#tyCardTool:hover { color: #ffffff; }")
        self.body = QWidget(self.scroll)
        self.body.setObjectName("tyFolds")
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(0, 0, 6, 0)
        self.col.setSpacing(8)
        self.scroll.setWidget(self.body)
        box.addWidget(self.scroll, 1)
        self.add_button: Optional[QPushButton] = None
        if add is not None:
            self.add_button = QPushButton("+  Add a plugin card", self)
            self.add_button.clicked.connect(
                lambda _c=False: add(self.add_button))
            box.addWidget(self.add_button)
        self.empty = _muted("", self.body)
        self.empty.setWordWrap(True)
        hub.listen(self.rebuild)
        self.rebuild()

    # -- which plugins ------------------------------------------------------
    def pids(self) -> List[str]:
        alive = [e.pid for e in self.hub.entries()]
        if self.cards_key is None:
            return alive
        saved = self.hub.store.get(self.cards_key, None)
        if not isinstance(saved, list):
            return self.hub.pinned()
        return [p for p in saved if p in alive]

    def _save(self, pids: List[str]) -> None:
        if self.cards_key is not None:
            self.hub.store.put(self.cards_key, pids)

    def add_card(self, pid: str) -> None:
        pids = self.pids()
        if pid not in pids:
            pids.append(pid)
            self._save(pids)
        self.rebuild()
        self.focus(pid)

    def remove_card(self, pid: str) -> None:
        self._save([p for p in self.pids() if p != pid])
        self.hub.give_back(pid)
        self.rebuild()

    def move_card(self, pid: str, step: int) -> None:
        pids = self.pids()
        if pid not in pids:
            return
        i = pids.index(pid)
        j = max(0, min(len(pids) - 1, i + step))
        pids[i], pids[j] = pids[j], pids[i]
        self._save(pids)
        self.rebuild()

    # -- building ---------------------------------------------------------
    def rebuild(self) -> None:
        opened = {p for p, f in self.folds.items() if f.head.isChecked()}
        for pid in list(self.folds):
            if pid in self.hub.borrowed():
                self.hub.give_back(pid)
        self.empty.setParent(None)
        _clear(self.col)
        self.folds = {}
        from council_qt.widgets.typhon_layouts import _Fold
        entries = {e.pid: e for e in self.hub.entries()}
        for pid in self.pids():
            e = entries[pid]
            fold = _Fold(e.name, self.body, False)
            fold.head.setIcon(self._icon(e.icon, "#2bb3c0", 16))
            fold.head.setToolButtonStyle(
                Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            fold.pid = pid
            fold.note = _muted(f"{e.group} · {e.note}", fold.body)
            fold.box.addWidget(fold.note)
            if self.cards_key is not None:
                row = QHBoxLayout()
                for text, tip, fn in (
                        ("↑", "Move up", lambda _c=False, p=pid:
                         self.move_card(p, -1)),
                        ("↓", "Move down", lambda _c=False, p=pid:
                         self.move_card(p, 1)),
                        ("✕", "Remove this card", lambda _c=False, p=pid:
                         self.remove_card(p))):
                    b = QToolButton(fold)
                    b.setObjectName("tyCardTool")
                    b.setText(text)
                    b.setToolTip(tip)
                    b.setAutoRaise(True)
                    b.clicked.connect(fn)
                    row.addWidget(b)
                head_row = QHBoxLayout()
                fold.layout().removeWidget(fold.head)
                head_row.addWidget(fold.head, 1)
                head_row.addLayout(row)
                fold.layout().insertLayout(0, head_row)
            pop = QPushButton("Pop out", fold.body)
            pop.setToolTip("Open it in its own window")
            pop.clicked.connect(lambda _c=False, p=pid: self._pop(p))
            fold.box.addWidget(pop, 0, Qt.AlignmentFlag.AlignRight)
            fold.head.toggled.connect(
                lambda on, f=fold: self._toggled(f, on))
            self.col.addWidget(fold)
            self.folds[pid] = fold
            if pid in opened:
                fold.head.setChecked(True)
        if not self.folds:
            self.empty.setText(
                "No cards yet: add one below." if self.cards_key else
                "No plugins with a panel are switched on.")
            self.col.addWidget(self.empty)
        self.col.addStretch(1)
        self._apply_filter()

    def _toggled(self, fold: Any, on: bool) -> None:
        pid = fold.pid
        if on:
            if getattr(fold, "panel", None) is None or \
                    pid not in self.hub.borrowed():
                panel = self.hub.borrow(pid, fold.body)
                if panel is None:
                    fold.note.setText("This plugin has no panel to show.")
                    return
                fold.panel = panel
                fold.box.insertWidget(1, panel)
        elif pid in self.hub.borrowed():
            self.hub.give_back(pid)
            fold.panel = None

    def _pop(self, pid: str) -> None:
        fold = self.folds.get(pid)
        if fold is not None:
            fold.head.blockSignals(True)
            fold.head.setChecked(False)
            fold._show(False)
            fold.head.blockSignals(False)
            fold.panel = None
        self.hub.pop_out(pid)

    def focus(self, pid: str) -> bool:
        fold = self.folds.get(pid)
        if fold is None:
            return False
        self.filter.clear()
        fold.head.setChecked(True)
        self.scroll.ensureWidgetVisible(fold)
        return True

    def _apply_filter(self) -> None:
        text = self.filter.text().strip()
        entries = {e.pid: e for e in self.hub.entries()}
        for pid, fold in self.folds.items():
            e = entries.get(pid)
            fold.setVisible(e is not None and (not text or matches(e, text)))
