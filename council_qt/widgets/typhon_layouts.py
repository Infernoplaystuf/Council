"""
Typhon's window layouts: today's wireframe ("Classic") and four calmer
arrangements of the SAME widgets, picked from a "Layout" dropdown at the
top of the window (Andy, 16 December 2026: "the interface is too jumbled
and busy ... build all 4 and have it be a toggle to select which the user
likes the best").

    Classic   the wireframe as drawn (examples/gui/typhon_plugins.gspec)
    A         tidy three columns: cameras + capture + settings | view |
              presets, datasets, checks
    B         big view with a dock of fold-away sections on the right
    C         three steps on tabs: Set up, Capture, Review
    D         one toolbar over a full-width view; Region, Presets,
              Cameras and Review open as pop-overs, the settings tabs in
              a drawer on the right, a status bar at the bottom
    E, G      modern dark look: icon rail + inspector with pinned
              plugins; filmstrip + inspector with a Plugins tab
    I J L O S modern dark layouts built to hold any number of plugins
              (round 3): launcher grid, Ctrl+K palette, dock tabs, chips
              per camera, card stack — see typhon_plugin_hub

WHAT IT DOES NOT DO. It never makes a widget, a port or a handler of its
own for anything the window already has: every layout MOVES the
wireframe's own widgets (the generated MainUi's attributes) into Qt
layouts, so every link, script and plugin keeps working on the very same
objects. Classic puts them back where the wireframe placed them. The
wireframe, the generated code and its tests are untouched.

ROI AND CROP BOX, ONE "REGION". Every new layout shows one Region panel
instead of the picture's Draw/Apply/Clear ROI bar, the Crop box, the
camera's ROI section and the cropped-export row: Draw (the next drag on
the picture draws the box), Zoom (the view crops to it), Clear, the box
as x, y, w, h (the wireframe's crop box entry, already kept in step with
the drawing), Set camera area / Full sensor (the camera's own ROI) and
Save cropped copy (the run's frames cut to the box). Classic keeps the
separate controls as they are.

HOW. The generated window places each widget with an event filter that
follows the window's size (Tk's place()); those filters are kept in the
window's `_placed` list. A new layout takes them off the window, puts a
host widget over it and builds Qt layouts in the host; Classic gives the
widgets back to the window, puts the filters back and replays a resize.
The camera dropdown of council_qt.widgets.camera_tiles keeps placing
itself under the picture, so every layout leaves it that gap.

THE CHOICE is kept in `typhon_layout.json` beside the app's camera setup
(so an exported app keeps it), or forced with TYPHON_LAYOUT=<key>.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QIcon, QImage, QKeySequence,
                           QPainter, QPixmap, QResizeEvent, QShortcut)
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QSplitter,
                               QStackedWidget, QTabBar, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

#: (key, what the dropdown says), in the dropdown's order.
LAYOUTS: Tuple[Tuple[str, str], ...] = (
    ("classic", "Classic"),
    ("columns", "A · Tidy columns"),
    ("dock", "B · Big view + dock"),
    ("steps", "C · Set up / Capture / Review"),
    ("toolbar", "D · Toolbar + full view"),
    ("rail", "E · Icon rail + plugins + filmstrip (dark)"),
    ("film", "G · Filmstrip + Plugins tab (dark)"),
    ("launcher", "I · Plugin launcher grid (dark)"),
    ("palette", "J · Ctrl+K command palette (dark)"),
    ("docktabs", "L · Plugins as dock tabs (dark)"),
    ("chips", "O · Plugin chips per camera (dark)"),
    ("cards", "S · Plugin card stack (dark)"),
)
#: Layouts drawn in the modern dark look.
DARK_LAYOUTS = ("rail", "film", "launcher", "palette", "docktabs", "chips",
                "cards")
KEYS = tuple(k for k, _ in LAYOUTS)
STORE_FILE = "typhon_layout.json"
ENV = "TYPHON_LAYOUT"

BG = "#045f80"
LINE = "#2a7ea0"
#: The colours the layouts draw with: Typhon's teal (A-D) or the modern
#: dark look (E, G). Set by the switcher before it builds a layout.
TEAL = {"bg": BG, "panel": BG, "line": LINE, "text": "#ffffff",
        "muted": "#d3e9f1", "button": BG, "tab": "#0b4f6a", "dark": False}
DARK = {"bg": "#0f1216", "panel": "#171c22", "line": "#2a323c",
        "text": "#e6edf3", "muted": "#9aa7b4", "button": "#232a33",
        "tab": "#12161b", "dark": True, "accent": "#2bb3c0",
        "rec": "#c2410c", "field": "#0b0e11"}
PAL: Dict[str, Any] = dict(TEAL)
#: The gap under the picture where the camera dropdown sits (camera_tiles).
GAP = 26

#: The wireframe's widgets by what they are (attribute names of the
#: generated MainUi of "Typhon (plugins)").
W = {
    "title": "lbl_typhon_plugins", "toolbar": "tbr_plugins",
    "settings": "btn_settings",
    "folder_lbl": "lbl_image_folder", "folder": "fpk_file_picker",
    "tabs": "nbk_camera_settings",
    "view_status": "lbl_live_view", "current": "lbl_label_2",
    "canvas": "img_image_canvas", "scrub": "scr_frame",
    "play": "btn_play_pause", "pngraw": "btn_png_raw",
    "popout": "btn_pop_out", "add_ds": "btn_add_to_dataset",
    "datasets": "btn_datasets",
    "bad_scan": "btn_scan_for_bad_timings",
    "bad_lbl": "lbl_frames_on_a_bad_timing", "bad_count": "ent_entry",
    "which_lbl": "lbl_which_frames", "bad_list": "lst_listbox",
    "backends_lbl": "lbl_backends_not_searched", "backends": "lst_listbox_3",
    "crop_lbl": "lbl_crop_box_x_y_w_h", "roi": "ent_entry_2",
    "out_lbl": "lbl_save_cropped_frames_to", "out": "fpk_file_picker_2",
    "save_crop": "btn_save_cropped_frames", "save_status": "lbl_label",
    "cam_lbl": "lbl_camera", "cams": "lst_listbox_2",
    "scan": "btn_scan_for_cameras", "connect": "btn_connect",
    "disconnect": "btn_disconnect", "setup": "btn_camera_setup",
    "start": "btn_start_capture", "now": "btn_capture_now_f9",
    "stop": "btn_stop_capture",
    "camroi_lbl":
        "lbl_camera_s_roi_its_own_area_draw_a_box_on_the_live_view_then_apply",
    "apply_area": "btn_apply_area_to_camera", "full": "btn_full_sensor",
    "status": "lbl_label_3", "area": "lbl_camera_s_area_no_camera_connected",
    "presets_lbl":
        "lbl_presets_settings_area_pick_one_to_apply_or_type_a_name_and_save",
    "preset": "cmb_preset", "save_preset": "btn_save_preset",
    "cam_settings": "btn_camera_settings",
}
#: Needed for any layout but Classic; a window without them stays Classic.
REQUIRED = ("canvas", "scrub", "tabs", "toolbar", "start", "stop", "cams",
            "roi", "folder")
#: Inside the Basic tab: the note that Triggering moved (the toolbar's
#: Triggering button says it already).
TRIGGER_NOTE = ("lbl_triggering_exact_snapshot_record_the_source_is_in_its"
                "_own_window_triggering_on_the_toolbar")


def fits(app: Any) -> bool:
    """True for a window with the widgets every new layout uses (Typhon
    (plugins), or an app made from it)."""
    return all(isinstance(getattr(app, W[k], None), QWidget)
               for k in REQUIRED)


def _store_path(setup_path: Optional[Path]) -> Optional[Path]:
    if setup_path is None:
        return None
    return Path(setup_path).parent / STORE_FILE


def load_choice(setup_path: Optional[Path]) -> str:
    """TYPHON_LAYOUT, else the saved choice, else Classic."""
    forced = str(os.environ.get(ENV, "") or "").strip().lower()
    if forced in KEYS:
        return forced
    path = _store_path(setup_path)
    try:
        key = json.loads(path.read_text(encoding="utf-8")).get("layout", "")
    except Exception:                                     # noqa: BLE001
        return "classic"
    return key if key in KEYS else "classic"


def _read_store(setup_path: Optional[Path]) -> Dict[str, Any]:
    path = _store_path(setup_path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8")) if path else {}
    except Exception:                                     # noqa: BLE001
        return {}
    return doc if isinstance(doc, dict) else {}


def _write_store(setup_path: Optional[Path], doc: Dict[str, Any]) -> None:
    path = _store_path(setup_path)
    if path is None:
        return
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def save_choice(setup_path: Optional[Path], key: str) -> None:
    """The layout chosen; what else the file keeps (pins, cards, open
    tabs) stays."""
    doc = _read_store(setup_path)
    doc["layout"] = key
    _write_store(setup_path, doc)


class _Store:
    """The rest of typhon_layout.json: the plugin layouts' pins, cards,
    dock tabs and recent commands (typhon_plugin_hub)."""

    def __init__(self, setup_path: Optional[Path]) -> None:
        self.setup_path = setup_path
        #: Kept in memory too, so a window without a setup file works.
        self._mem: Dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._mem:
            return self._mem[key]
        return _read_store(self.setup_path).get(key, default)

    def put(self, key: str, value: Any) -> None:
        self._mem[key] = value
        if self.setup_path is None:
            return
        doc = _read_store(self.setup_path)
        doc[key] = value
        _write_store(self.setup_path, doc)


# ======================================================================
# Small pieces
# ======================================================================
def _heading(text: str, parent: QWidget, size: int = 11) -> QLabel:
    lab = QLabel(text, parent)
    lab.setStyleSheet(f"QLabel {{ background: transparent;"
                      f" color: {PAL['text']}; font: bold {size}pt 'Arial'; }}")
    return lab


def _note(text: str, parent: QWidget, wrap: bool = False) -> QLabel:
    lab = QLabel(text, parent)
    lab.setWordWrap(wrap)
    lab.setStyleSheet(f"QLabel {{ background: transparent;"
                      f" color: {PAL['muted']}; font: 9pt 'Arial'; }}")
    return lab


class _Card(QFrame):
    """A thin-bordered box with a heading."""

    def __init__(self, title: str, parent: QWidget,
                 spacing: int = 6) -> None:
        super().__init__(parent)
        self.setObjectName("tyCard")
        radius = 10 if PAL["dark"] else 6
        self.setStyleSheet(f"QFrame#tyCard {{ background-color: {PAL['panel']};"
                           f" border: 1px solid {PAL['line']};"
                           f" border-radius: {radius}px; }}")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(10, 8, 10, 10)
        self.box.setSpacing(spacing)
        if title:
            self.box.addWidget(_heading(title, self))


class _Fold(QFrame):
    """A section whose heading folds it away (layout B's dock)."""

    def __init__(self, title: str, parent: QWidget, open_: bool) -> None:
        super().__init__(parent)
        self.setObjectName("tyFold")
        self.setStyleSheet(f"QFrame#tyFold {{ background-color: {PAL['panel']};"
                           f" border: 1px solid {PAL['line']};"
                           " border-radius: 6px; }")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 8)
        outer.setSpacing(4)
        self.head = QToolButton(self)
        self.head.setText(title)
        self.head.setCheckable(True)
        self.head.setChecked(open_)
        self.head.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setStyleSheet(f"QToolButton {{ border: none;"
                                f" color: {PAL['text']};"
                                " font: bold 11pt 'Arial';"
                                " background: transparent; }")
        self.head.setSizePolicy(QSizePolicy.Policy.Expanding,
                                QSizePolicy.Policy.Fixed)
        outer.addWidget(self.head)
        self.body = QWidget(self)
        self.box = QVBoxLayout(self.body)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(6)
        outer.addWidget(self.body)
        self.head.toggled.connect(self._show)
        self._show(open_)

    def _show(self, open_: bool) -> None:
        self.head.setArrowType(Qt.ArrowType.DownArrow if open_
                               else Qt.ArrowType.RightArrow)
        self.body.setVisible(bool(open_))


def _theme(button: QPushButton) -> None:
    """The wireframe's own button look (teal, white Arial 11)."""
    if PAL["dark"]:
        return                       # the host's dark style sheet draws it
    button.setStyleSheet(f"QPushButton {{ background-color: {BG};"
                         " color: #ffffff; }")
    button.setFont(QFont("Arial", 11))


def _row(*items: Any, spacing: int = 6) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for item in items:
        if item is None:
            continue
        if item == "stretch":
            row.addStretch(1)
        elif isinstance(item, int):
            row.addSpacing(item)
        elif isinstance(item, QWidget):
            row.addWidget(item)
        else:
            row.addLayout(item)
    return row


def _sep(parent: QWidget) -> QFrame:
    line = QFrame(parent)
    line.setFixedSize(1, 26)
    line.setStyleSheet(f"background-color: {PAL['line']};")
    return line


_SIZE_KEYS = ("minimumSize", "maximumSize", "sizePolicy", "styleSheet",
              "toolTip", "font")


def _snapshot(widget: QWidget) -> Dict[str, Any]:
    """What a layout may change on a wireframe widget, to put back."""
    kept: Dict[str, Any] = {k: getattr(widget, k)() for k in _SIZE_KEYS}
    for name in ("placeholderText", "wordWrap", "icon"):
        getter = getattr(widget, name, None)
        if callable(getter) and not isinstance(widget, QComboBox):
            try:
                kept[name] = getter()
            except TypeError:
                pass
    return kept


def _restore(widget: QWidget, kept: Dict[str, Any]) -> None:
    widget.setMinimumSize(kept["minimumSize"])
    widget.setMaximumSize(kept["maximumSize"])
    widget.setSizePolicy(kept["sizePolicy"])
    widget.setStyleSheet(kept["styleSheet"])
    widget.setToolTip(kept["toolTip"])
    widget.setFont(kept["font"])
    for name in ("placeholderText", "wordWrap", "icon"):
        if name in kept:
            setter = getattr(widget, "set" + name[0].upper() + name[1:], None)
            if callable(setter):
                setter(kept[name])


#: Stroke icons for the modern layouts (24 x 24 SVG paths).
ICONS = {
    "cam": '<path d="M3 7h3l2-2h6l2 2h3v11H3z"/><circle cx="12" cy="12.5" r="3.2"/>',
    "rec": '<circle cx="12" cy="12" r="6"/>',
    "stop": '<rect x="7" y="7" width="10" height="10" rx="1"/>',
    "shot": '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
    "crop": '<path d="M6 2v16h16"/><path d="M2 6h16v16"/>',
    "sliders": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/>'
               '<circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/>'
               '<circle cx="18" cy="18" r="2"/>',
    "stack": '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
    "pulse": '<path d="M3 12h4l2-6 4 12 2-6h6"/>',
    "trig": '<path d="M4 17h4V7h4v10h4V7h4"/>',
    "bolt": '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
    "plc": '<rect x="4" y="5" width="16" height="14" rx="2"/>'
           '<path d="M8 9h2M8 13h2M14 9h2M14 13h2"/>',
    "layers": '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 12l9 5 9-5"/>'
              '<path d="M3 16l9 5 9-5"/>',
    "buffer": '<rect x="3" y="6" width="5" height="12" rx="1"/>'
              '<rect x="10" y="6" width="5" height="12" rx="1"/>'
              '<rect x="17" y="6" width="4" height="12" rx="1"/>',
    "warp": '<path d="M4 6l16-2v16L4 18z"/><path d="M4 12h16M12 4v16"/>',
    "lens": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5"/>',
    "brain": '<path d="M9 4a3 3 0 00-3 3 3 3 0 00-2 5 3 3 0 002 5 3 3 0 006 0'
             'V4zM15 4a3 3 0 013 3 3 3 0 012 5 3 3 0 01-2 5 3 3 0 01-6 0"/>',
    "chart": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "defect": '<rect x="4" y="4" width="16" height="16" rx="2"/>'
              '<circle cx="10" cy="10" r="1.5"/><circle cx="15" cy="14" r="2"/>',
    "eye": '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/>'
           '<circle cx="12" cy="12" r="3"/>',
    "code": '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>',
    "puzzle": '<path d="M9 3h6v4a2 2 0 104 0h2v6h-4a2 2 0 100 4h4v4h-6v-4a2 2'
              ' 0 10-4 0v4H3v-6h4a2 2 0 100-4H3V7h6z"/>',
    "grid": '<rect x="4" y="4" width="6" height="6" rx="1"/>'
            '<rect x="14" y="4" width="6" height="6" rx="1"/>'
            '<rect x="4" y="14" width="6" height="6" rx="1"/>'
            '<rect x="14" y="14" width="6" height="6" rx="1"/>',
    "more": '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/>'
            '<circle cx="19" cy="12" r="1.3"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "pop": '<path d="M14 4h6v6M20 4l-9 9M18 14v6H4V6h6"/>',
}


def _icon(name: str, color: str = "#e6edf3", size: int = 16) -> QIcon:
    """One of ICONS drawn in `color` (QtSvg; an empty icon without it)."""
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:                                   # pragma: no cover
        return QIcon()
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
           f'fill="none" stroke="{color}" stroke-width="1.8" '
           'stroke-linecap="round" stroke-linejoin="round">'
           f'{ICONS[name]}</svg>')
    renderer = QSvgRenderer(svg.encode("utf-8"))
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    renderer.render(painter, QRectF(0, 0, size * 2, size * 2))
    painter.end()
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)


class _Filmstrip(QFrame):
    """The strip of saved frames around the one on the slider (layouts E
    and G).

    The frames are the slider's own list (the CaptureReviewer's `files`),
    or another camera's from its latest run of several cameras; a click
    moves the slider as a user's drag does. A drop-down picks what it shows
    (Andy, 17 December 2026): Follow view (the camera the main view shows,
    or one row per camera while it shows Multicam), one camera, or
    Multicam, one row per camera lined up by frame number.

    SMALL PICTURES. A 65-megapixel PNG takes a second or two to read, so
    each is read once, on a worker thread, nearest first (the cells on
    screen, then the frames either side), and kept: in memory, and as a
    small JPEG in a cache folder of Typhon's own (`cache_dir`, never beside
    the pictures), named by the file's path, size and time, so a file
    replaced is read again. None is read while a run is being captured.
    The cache deletes itself when another folder is picked, when the strip
    goes (another layout) and when Typhon closes (Andy, 17 December 2026:
    "so it doesn't get bogged down over time"). The cells are only redrawn
    when what they show changes.

    A frame deleted from the folder (Explorer) shows "missing" until the
    slider lists the folder again (it watches it: CaptureReviewer)."""

    COUNT = 11
    THUMB = QSize(96, 64)
    ROWS = 4
    TICK_MS = 150
    FOLLOW = "Follow view"
    MULTICAM = "Multicam"
    CACHE = "filmstrip_cache"

    def __init__(self, parent: QWidget, app: Any,
                 cache_dir: Optional[Path] = None, source: Any = None,
                 tiles: Any = None) -> None:
        super().__init__(parent)
        import threading
        self.app = app
        self.source = source
        self.tiles = tiles
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.setObjectName("tyFilm")
        self.setStyleSheet("QFrame#tyFilm { background: transparent; }"
                           " QToolButton { border: 2px solid transparent;"
                           " border-radius: 6px; background: #1d232b;"
                           " color: #9aa7b4; font: 8pt 'Segoe UI'; }"
                           " QToolButton:checked { border-color: #2bb3c0; }"
                           " QLabel { color: #9aa7b4; font: 8pt 'Segoe UI';"
                           " background: transparent; }")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 4)
        outer.setSpacing(8)
        side = QVBoxLayout()
        side.setSpacing(4)
        self.which = QComboBox(self)
        self.which.setObjectName("tyFilmWhich")
        self.which.setToolTip("Which camera's saved frames the strip shows")
        self.which.addItem(self.FOLLOW)
        self.which.activated.connect(lambda _i: self._changed())
        side.addWidget(self.which)
        side.addStretch(1)
        outer.addLayout(side)
        grid = QVBoxLayout()
        grid.setSpacing(6)
        outer.addLayout(grid, 1)
        self.labels: List[QLabel] = []
        self.rows: List[List[QToolButton]] = []
        self.row_widgets: List[QWidget] = []
        for _r in range(self.ROWS):
            holder = QWidget(self)
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            lab = QLabel("", holder)
            lab.setFixedWidth(46)
            row.addWidget(lab)
            cells = []
            for _ in range(self.COUNT):
                cell = QToolButton(holder)
                cell.setCheckable(True)
                cell.setFixedSize(self.THUMB.width(), self.THUMB.height())
                cell.setIconSize(self.THUMB - QSize(6, 6))
                cell.setToolButtonStyle(
                    Qt.ToolButtonStyle.ToolButtonIconOnly)
                cell.clicked.connect(lambda _c=False, c=cell: self._go(c))
                cell.shown = None
                cell.hide()
                row.addWidget(cell)
                cells.append(cell)
            row.addStretch(1)
            grid.addWidget(holder)
            self.labels.append(lab)
            self.rows.append(cells)
            self.row_widgets.append(holder)
        #: Kept for the tests and older callers: the first row.
        self.cells = self.rows[0]
        #: Small pictures ready to draw, by path; made in the GUI thread
        #: from the worker's images.
        self._pixmaps: Dict[str, QPixmap] = {}
        #: The worker's output, by path (image or None when unreadable),
        #: with the stamp it was read at.
        self._done: Dict[str, Tuple[Any, Any]] = {}
        self._pix_stamp: Dict[str, Any] = {}
        self._thumbs = self._pixmaps        # older name, used by tests
        self._stats: Dict[str, Any] = {}
        self._stats_of: Any = None
        self._root = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._want: List[Tuple[str, Any]] = []
        self._stopping = False
        self._worker = threading.Thread(target=self._work, daemon=True,
                                        name="tyFilm")
        self._worker.start()
        self._wipe()                         # anything an earlier run left
        try:
            QApplication.instance().aboutToQuit.connect(self.stop)
        except Exception:                                 # noqa: BLE001
            pass
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    # -- what it shows ------------------------------------------------------
    def _reviewer(self) -> Any:
        return getattr(self.app, "_capture_review", None)

    def _files(self) -> List[str]:
        return list(getattr(self._reviewer(), "files", []) or [])

    def _busy(self) -> bool:
        return bool(getattr(self._reviewer(), "_capturing", False))

    def _cameras(self) -> List[str]:
        try:
            return list(self.source.cameras()) if self.source else []
        except Exception:                                 # noqa: BLE001
            return []

    def _camera_files(self, name: str) -> List[str]:
        try:
            return list(self.source.files(name)) if self.source else []
        except Exception:                                 # noqa: BLE001
            return []

    def _fill_choice(self, cams: List[str]) -> None:
        want = [self.FOLLOW] + cams + ([self.MULTICAM] if len(cams) > 1
                                       else [])
        have = [self.which.itemText(i) for i in range(self.which.count())]
        if want == have:
            return
        now = self.which.currentText()
        self.which.blockSignals(True)
        self.which.clear()
        self.which.addItems(want)
        self.which.setCurrentIndex(want.index(now) if now in want else 0)
        self.which.blockSignals(False)

    def _sources(self) -> List[Tuple[str, List[str]]]:
        """(row label, its frames) for each row shown."""
        cams = self._cameras()
        self._fill_choice(cams)
        self.which.setVisible(len(cams) > 1)
        pick = self.which.currentText()
        multicam = pick == self.MULTICAM or (
            pick == self.FOLLOW and len(cams) > 1 and
            bool(getattr(self.tiles, "multicam", False)))
        if multicam:
            return [(c, self._camera_files(c)) for c in cams[:self.ROWS]]
        if pick in cams:
            return [("", self._camera_files(pick))]
        return [("", self._files())]

    def _stat(self, path: str) -> Any:
        """(size, time) of a file, or None when it is gone. Asked again
        each time the slider lists the folder again."""
        files = self._files()
        if files is not self._stats_of and files != self._stats_of:
            self._stats, self._stats_of = {}, files
        if path not in self._stats:
            try:
                st = os.stat(path)
                self._stats[path] = (st.st_size, st.st_mtime_ns)
            except OSError:
                self._stats[path] = None
        return self._stats[path]

    # -- the cells ----------------------------------------------------------
    def refresh(self) -> None:
        reviewer = self._reviewer()
        root = getattr(reviewer, "root", None)
        if root != self._root:
            if self._root is not None:
                self._wipe()                 # another folder: start afresh
            self._root = root
        self._take_done()
        rows = self._sources()
        scrub = getattr(self.app, W["scrub"], None)
        at = scrub.get() if scrub is not None else 0
        longest = max((len(f) for _l, f in rows), default=0)
        half = self.COUNT // 2
        first = max(0, min(at - half, longest - self.COUNT))
        want: List[Tuple[str, Any]] = []
        for r, holder in enumerate(self.row_widgets):
            if r >= len(rows):
                holder.hide()
                continue
            label, files = rows[r]
            holder.show()
            self.labels[r].setText(label)
            self.labels[r].setVisible(bool(label))
            for i, cell in enumerate(self.rows[r]):
                index = first + i
                if index >= len(files):
                    if cell.isVisible():
                        cell.hide()
                    cell.shown = None
                    continue
                path = files[index]
                stamp = self._stat(path)
                state = self._state(path, stamp)
                if state == "asked" and not self._busy():
                    want.append((path, stamp))
                self._draw(cell, index, path, state, index == at)
        # Then the frames either side of the main row, nearest first.
        if rows and not self._busy():
            files = rows[0][1]
            for step in range(1, self.COUNT + 1):
                for index in (first + self.COUNT - 1 + step, first - step):
                    if 0 <= index < len(files):
                        path = files[index]
                        stamp = self._stat(path)
                        if self._state(path, stamp) == "asked":
                            want.append((path, stamp))
        with self._lock:
            self._want = want
        if want:
            self._wake.set()
        self.setFixedHeight(len(rows) * (self.THUMB.height() + 6) + 8)

    def _state(self, path: str, stamp: Any) -> str:
        if stamp is None:
            return "missing"
        if path in self._pixmaps and self._pix_stamp.get(path) == stamp:
            return "ready"
        done = self._done.get(path)
        if done is not None and done[1] == stamp and done[0] is None:
            return "unreadable"
        return "asked"

    def _draw(self, cell: QToolButton, index: int, path: str, state: str,
              current: bool) -> None:
        shown = (index, path, state)
        if cell.shown != shown:
            cell.index = index
            cell.setToolTip(f"{index}: {Path(path).name}" +
                            ("  (deleted)" if state == "missing" else ""))
            if state == "ready":
                cell.setIcon(QIcon(self._pixmaps[path]))
                cell.setText("")
            else:
                cell.setIcon(QIcon())
                cell.setText({"missing": "missing",
                              "unreadable": "?"}.get(state, str(index)))
            cell.shown = shown
        if cell.isChecked() != current:
            cell.setChecked(current)
        if not cell.isVisible():
            cell.show()

    def _take_done(self) -> None:
        """The worker's new images as pixmaps (GUI thread only)."""
        with self._lock:
            fresh = [(p, v) for p, v in self._done.items()
                     if v[0] is not None and self._pix_stamp.get(p) != v[1]]
        for path, (image, stamp) in fresh:
            self._pixmaps[path] = QPixmap.fromImage(image)
            self._pix_stamp[path] = stamp

    def _go(self, cell: QToolButton) -> None:
        scrub = getattr(self.app, W["scrub"], None)
        index = getattr(cell, "index", None)
        if scrub is not None and index is not None:
            scrub.set(int(index), notify=True)
        self.refresh()

    def _changed(self) -> None:
        for row in self.rows:
            for cell in row:
                cell.shown = None
        self.refresh()

    # -- the worker -------------------------------------------------------
    def _cache_file(self, path: str, stamp: Any) -> Optional[Path]:
        if self.cache_dir is None:
            return None
        import hashlib
        key = hashlib.sha1(f"{path}|{stamp}".encode("utf-8")).hexdigest()
        return self.cache_dir / self.CACHE / f"{key}.jpg"

    def _work(self) -> None:
        while not self._stopping:
            self._wake.wait(1.0)
            self._wake.clear()
            while not self._stopping:
                with self._lock:
                    job = next(((p, s) for p, s in self._want
                                if self._done.get(p, (None, None))[1] != s
                                ), None)
                if job is None:
                    break
                path, stamp = job
                image = self._make(path, stamp)
                with self._lock:
                    self._done[path] = (image, stamp)

    def _make(self, path: str, stamp: Any) -> Optional[QImage]:
        size = (self.THUMB.width() - 6, self.THUMB.height() - 6)
        cached = self._cache_file(path, stamp)
        try:
            from PIL import Image
            if cached is not None and cached.is_file():
                im = Image.open(cached)
                im.load()
            else:
                with Image.open(path) as big:
                    big.draft("RGB", (size[0] * 2, size[1] * 2))
                    big.thumbnail(size)
                    im = big.convert("RGB")
                if cached is not None:
                    try:
                        cached.parent.mkdir(parents=True, exist_ok=True)
                        tmp = cached.with_suffix(".tmp")
                        im.save(tmp, "JPEG", quality=85)
                        os.replace(tmp, cached)
                    except OSError:
                        pass
            im = im.convert("RGB")
            data = im.tobytes()
            return QImage(data, im.width, im.height, im.width * 3,
                          QImage.Format.Format_RGB888).copy()
        except Exception:                                 # noqa: BLE001
            return None

    # -- the cache's end ----------------------------------------------------
    def _wipe(self) -> None:
        """Forget every small picture and delete the cache folder (only
        ever our own folder of our own JPEGs)."""
        with self._lock:
            self._want = []
            self._done = {}
        self._pixmaps.clear()
        self._pix_stamp.clear()
        self._stats, self._stats_of = {}, None
        for row in self.rows:
            for cell in row:
                cell.shown = None
        if self.cache_dir is None:
            return
        folder = self.cache_dir / self.CACHE
        try:
            for f in folder.glob("*"):
                if f.suffix in (".jpg", ".tmp"):
                    try:
                        f.unlink()
                    except OSError:
                        pass
            folder.rmdir()
        except OSError:
            pass

    def stop(self) -> None:
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        self._stopping = True
        self._wake.set()
        self._wipe()


# ======================================================================
# The switcher
# ======================================================================
class TyphonLayouts(QObject):
    """The Layout dropdown and the five arrangements of one window."""

    def __init__(self, app: QWidget, setup_path: Optional[Path] = None,
                 tiles: Any = None,
                 camera: Optional[Callable[[], Any]] = None,
                 frames: Any = None) -> None:
        super().__init__(app)
        self.app = app
        self.setup_path = setup_path
        self.tiles = tiles
        #: The camera on show: a dict with name, label and kind ("frame"
        #: or "event"), or None (layout O's chips).
        self.camera_fn = camera
        #: The cameras and each one's saved frames (the filmstrip's
        #: drop-down): cameras() and files(name), or None.
        self.frames_source = frames
        from council_qt.widgets.typhon_plugin_hub import PluginHub
        self.store = _Store(setup_path)
        #: Where the plugins live in the modern layouts.
        self.hub = PluginHub(app, self.store)
        #: The layout's own way to show a plugin asked for (None: its
        #: window).
        self._focus_fn: Optional[Callable[[str], bool]] = None
        self._timers: List[QTimer] = []
        self.current = "classic"
        self.host: Optional[QWidget] = None
        #: Wireframe widgets a layout moved or hid: (widget, hidden before,
        #: what Classic needs back: text, sizes, policy, style...).
        self._taken: List[Tuple[QWidget, bool, Dict[str, Any]]] = []
        #: Taken widgets a layout keeps hidden at first (D's drawer).
        self._keep_hidden: List[QWidget] = []
        #: Wireframe widgets whose words a layout changed: (widget, words).
        self._texts: List[Tuple[QWidget, str]] = []
        #: Widgets inside the wireframe's ones whose own style sheet the
        #: dark look cleared: (widget, style sheet).
        self._styles: List[Tuple[QWidget, str]] = []
        self._film: Optional["_Filmstrip"] = None
        #: Widgets inside the window's own children (the ROI bar, the
        #: Triggering note) a layout hid: (widget, hidden before).
        self._inner: List[Tuple[QWidget, bool]] = []
        self._popups: List[QFrame] = []
        self.combo = QComboBox(app)
        self.combo.setObjectName("tyLayout")
        self.combo.setToolTip("How the window is laid out. The same controls "
                              "in each; Classic is the original.")
        for _key, label in LAYOUTS:
            self.combo.addItem(f"Layout: {label}")
        self.combo.activated.connect(lambda i: self.choose(KEYS[i]))
        app.installEventFilter(self)
        self._place_combo()
        self.combo.show()
        self.combo.raise_()

    # -- public ----------------------------------------------------------
    def choose(self, key: str, save: bool = True) -> None:
        """Lay the window out as `key` (one of KEYS)."""
        key = key if key in KEYS else "classic"
        if key != "classic" and not fits(self.app):
            key = "classic"
        if key != self.current:
            self._to_classic()
            if key != "classic":
                self._build(key)
            self.current = key
        self.combo.setCurrentIndex(KEYS.index(key))
        if save:
            save_choice(self.setup_path, key)
        self._after()

    def close(self) -> None:
        try:
            self.app.removeEventFilter(self)
        except RuntimeError:
            pass

    # -- the window's size ---------------------------------------------
    def eventFilter(self, watched: Any, event: Any) -> bool:  # noqa: N802
        if watched is self.app and event.type() == QEvent.Type.Resize:
            if self.host is not None:
                self.host.setGeometry(0, 0, self.app.width(),
                                      self.app.height())
            elif self.current == "classic":
                self._place_combo()
            for pop in self._popups:
                pop.hide()
        return False

    def _place_combo(self) -> None:
        """Classic: just right of the title's text."""
        if self.current != "classic" or self.combo.parentWidget() \
                is not self.app:
            return
        title = self._w("title")
        width = min(max(self.combo.sizeHint().width(), 200), 280)
        if isinstance(title, QWidget):
            text_w = title.fontMetrics().horizontalAdvance(title.text())
            x = title.x() + text_w + 28
            y = title.y() + max(0, (title.height() - 28) // 2)
        else:
            x, y = 24, 16
        self.combo.setGeometry(x, y, width, 28)
        self.combo.raise_()

    def _after(self) -> None:
        """The camera dropdown back over its gap, the Layout box on top."""
        if self.tiles is not None:
            try:
                self.tiles._place()
            except Exception:                             # noqa: BLE001
                pass
        if self.current == "classic":
            self._place_combo()
            self.combo.raise_()

    # -- helpers ---------------------------------------------------------
    def _w(self, name: str) -> Any:
        return getattr(self.app, W.get(name, name), None)

    def _take(self, name: str) -> Optional[QWidget]:
        """A wireframe widget for a new layout (None when the window has
        no such widget)."""
        widget = self._w(name)
        if not isinstance(widget, QWidget):
            return None
        if not any(w is widget for w, _h, _s in self._taken):
            self._taken.append((widget, widget.isHidden(), _snapshot(widget)))
        return widget

    def _retext(self, widget: Any, text: str) -> None:
        """A wireframe widget's words for this layout (Classic gets its
        own back)."""
        if not any(w is widget for w, _t in self._texts):
            self._texts.append((widget, widget.text()))
        widget.setText(text)

    def _hide_inner(self, widget: Any) -> None:
        if isinstance(widget, QWidget):
            self._inner.append((widget, widget.isHidden()))
            widget.hide()

    def _new_button(self, text: str, fn: Callable[[], Any],
                tip: str = "") -> QPushButton:
        b = QPushButton(text, self.host)
        _theme(b)
        b.clicked.connect(lambda _c=False: fn())
        if tip:
            b.setToolTip(tip)
        return b

    def _click(self, name: str) -> Callable[[], Any]:
        def go() -> None:
            widget = self._w(name)
            if isinstance(widget, QPushButton) and widget.isEnabled():
                widget.click()
        return go

    # -- Classic ---------------------------------------------------------
    def _to_classic(self) -> None:
        if self.host is None:
            return
        app = self.app
        # Borrowed plugin panels go home before the host goes.
        self.hub.stop()
        self._focus_fn = None
        for timer in self._timers:
            timer.stop()
        self._timers = []
        for pop in self._popups:
            pop.hide()
        self.combo.setParent(app)
        for widget, hidden, kept in self._taken:
            widget.setParent(app)
            _restore(widget, kept)
            widget.setVisible(not hidden)
        for widget, hidden in self._inner:
            widget.setVisible(not hidden)
        self._taken, self._inner, self._popups = [], [], []
        self._keep_hidden = []
        for widget, text in self._texts:
            widget.setText(text)
        self._texts = []
        for widget, style in self._styles:
            try:
                widget.setStyleSheet(style)
            except RuntimeError:
                pass
        self._styles = []
        if self._film is not None:
            self._film.stop()
            self._film = None
        PAL.clear()
        PAL.update(TEAL)
        host, self.host = self.host, None
        host.hide()
        host.deleteLater()
        for follower in list(getattr(app, "_placed", []) or []):
            app.installEventFilter(follower)
        self.current = "classic"
        QApplication.sendEvent(app, QResizeEvent(app.size(), app.size()))
        self.combo.show()

    # -- the new layouts -------------------------------------------------
    def _build(self, key: str) -> None:
        app = self.app
        for follower in list(getattr(app, "_placed", []) or []):
            app.removeEventFilter(follower)
        # Every wireframe widget leaves the window's own surface; the ones
        # a layout uses come back inside the host.
        moved = {id(w) for w in self._layout_children()}
        for child in app.children():
            if (isinstance(child, QWidget) and child is not self.combo
                    and id(child) in moved):
                self._taken.append((child, child.isHidden(),
                                    _snapshot(child)))
                child.hide()
        PAL.clear()
        PAL.update(DARK if key in DARK_LAYOUTS else TEAL)
        self.host = QWidget(app)
        self.host.setObjectName("tyHost")
        self.host.setGeometry(0, 0, app.width(), app.height())
        root = QVBoxLayout(self.host)
        root.setContentsMargins(16, 12, 16, 10)
        root.setSpacing(10)
        if PAL["dark"]:
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)
            self._go_dark()
        canvas = self._w("canvas")
        for name in ("_btn_draw", "_btn_apply", "_btn_clear", "_roi_note"):
            self._hide_inner(getattr(canvas, name, None))
        self._hide_inner(getattr(app, TRIGGER_NOTE, None))
        getattr(self, f"_build_{key}")(root)
        if key in DARK_LAYOUTS:
            self.hub.start(self._focus_fn)
        for widget, hidden, _kept in self._taken:
            if widget.parentWidget() is not app:
                widget.setVisible(not hidden and not any(
                    widget is k for k in self._keep_hidden))
        if PAL["dark"]:
            self._clear_styles()
        self.host.show()

    def _layout_children(self) -> List[QWidget]:
        """The wireframe widgets on the window's surface (not the camera
        dropdown or anything a plugin put there)."""
        out = []
        for name in W.values():
            widget = getattr(self.app, name, None)
            if isinstance(widget, QWidget) and \
                    widget.parentWidget() is self.app:
                out.append(widget)
        return out

    # ----- shared blocks --------------------------------------------------
    def _header(self, *middle: Any) -> QHBoxLayout:
        title = self._take("title")
        self._retext(title, "Typhon")
        title.setSizePolicy(QSizePolicy.Policy.Maximum,
                            QSizePolicy.Policy.Fixed)
        toolbar = self._take("toolbar")
        toolbar.setSizePolicy(QSizePolicy.Policy.Preferred,
                              QSizePolicy.Policy.Fixed)
        toolbar.setMinimumHeight(34)
        self.combo.setParent(self.host)
        self.combo.setMinimumWidth(210)
        return _row(title, 10, self.combo, 12, *middle, "stretch", toolbar,
                    self._take("settings"))

    def _viewer(self, parent_extra: Any = None,
                status_row: bool = True,
                with_status: bool = False) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(6)
        if status_row:
            col.addLayout(_row(self._take("view_status"),
                               self._take("current"), "stretch",
                               self._take("status") if with_status
                               else None))
        canvas = self._take("canvas")
        canvas.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Expanding)
        canvas.setMinimumSize(320, 240)
        col.addWidget(canvas, 1)
        col.addSpacing(GAP)
        scrub = self._take("scrub")
        scrub.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
        col.addLayout(_row(scrub, self._take("play"), self._take("pngraw"),
                           self._take("popout"), parent_extra))
        return col

    def _capture_row(self) -> QHBoxLayout:
        start = self._take("start")
        self._retext(start, "Start")
        bold = start.font()
        bold.setBold(True)
        start.setFont(bold)
        stop = self._take("stop")
        self._retext(stop, "Stop")
        return _row(start, self._take("now"), stop)

    def _cameras(self, parent: QWidget, title: str = "Cameras") -> _Card:
        card = _Card(title, parent)
        cams = self._take("cams")
        cams.setMinimumHeight(56)
        cams.setMaximumHeight(96)
        card.box.addWidget(cams)
        card.box.addLayout(_row(self._take("scan"), self._take("connect"),
                                self._take("disconnect")))
        self._retext(self._take("scan"), "Scan")
        card.box.addWidget(self._take("setup"))
        backends = self._take("backends")
        backends.setMaximumHeight(54)
        card.box.addWidget(self._take("backends_lbl"))
        card.box.addWidget(backends)
        return card

    def _presets(self, parent: QWidget, title: str = "Presets") -> _Card:
        card = _Card(title, parent)
        card.box.addWidget(self._take("preset"))
        card.box.addLayout(_row(self._take("save_preset"),
                                self._take("cam_settings")))
        return card

    def _checks(self, parent: QWidget, title: str = "Checks") -> _Card:
        card = _Card(title, parent)
        card.box.addWidget(self._take("bad_scan"))
        bad_lbl = self._take("bad_lbl")
        card.box.addLayout(_row(bad_lbl, self._take("bad_count")))
        bad_list = self._take("bad_list")
        bad_list.setMinimumHeight(60)
        card.box.addWidget(bad_list, 1)
        return card

    def _datasets(self, parent: QWidget, title: str = "Datasets") -> _Card:
        card = _Card(title, parent)
        card.box.addWidget(self._take("add_ds"))
        card.box.addWidget(self._take("datasets"))
        return card

    def _region(self, parent: QWidget, wide: bool = False,
                title: str = "Region") -> _Card:
        """ROI and crop box as one: the box, what to do with it."""
        card = _Card(title, parent)
        canvas = self._w("canvas")
        draw = self._new_button("Draw",
                                getattr(canvas, "arm_roi", lambda: None),
                            "The next drag on the picture draws the box")
        zoom = self._new_button("Zoom", getattr(canvas, "apply_roi",
                                            lambda: None),
                            "Show only the box in the view")
        clear = self._new_button("Clear", getattr(canvas, "clear_roi",
                                              lambda: None),
                             "Back to the whole picture")
        roi = self._take("roi")
        roi.setPlaceholderText("x, y, w, h")
        roi.setMinimumWidth(150)
        apply_area = self._take("apply_area")
        self._retext(apply_area, "Set camera area")
        apply_area.setToolTip("The camera sends only the box (faster, "
                              "smaller frames)")
        full = self._take("full")
        area = self._take("area")
        area.setWordWrap(True)
        out = self._take("out")
        out.setMinimumWidth(180)
        save = self._take("save_crop")
        self._retext(save, "Save cropped copy")
        save.setToolTip("Cut the frames already saved to the box, into the "
                        "folder beside it")
        status = self._take("save_status")
        status.setWordWrap(True)
        status.setMaximumHeight(36)
        box_lbl = _note("Box x, y, w, h", card)
        box_lbl.setMinimumWidth(box_lbl.sizeHint().width())
        cam_lbl = _note("Camera", card)
        copy_lbl = _note("Cropped copy of saved frames", card)
        if wide:
            copy_lbl.setText("Cropped copy to")
            for lab in (box_lbl, cam_lbl, copy_lbl):
                lab.setFixedWidth(110)
            card.box.addLayout(_row(box_lbl, roi, draw, zoom, clear))
            card.box.addLayout(_row(cam_lbl, apply_area, full, area, "stretch"))
            area.setWordWrap(False)
            card.box.addLayout(_row(copy_lbl, out, save))
            card.box.addWidget(status)
        else:
            card.box.addLayout(_row(draw, zoom, clear))
            card.box.addWidget(box_lbl)
            card.box.addWidget(roi)
            card.box.addWidget(cam_lbl)
            card.box.addLayout(_row(apply_area, full))
            card.box.addWidget(area)
            card.box.addWidget(copy_lbl)
            card.box.addWidget(out)
            card.box.addWidget(save)
            card.box.addWidget(status)
        return card

    def _side(self, width: int) -> Tuple[QScrollArea, QVBoxLayout]:
        """A scrolling side column of `width`."""
        area = QScrollArea(self.host)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setFixedWidth(width)
        area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(area)
        inner.setObjectName("tySide")
        inner.setStyleSheet(f"QWidget#tySide {{ background-color: {PAL['bg']}; }}")
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 4, 0)
        col.setSpacing(10)
        area.setWidget(inner)
        area.setStyleSheet(f"QScrollArea {{ background-color: {PAL['bg']};"
                           " border: none; }")
        return area, col

    # ----- A: tidy three columns -----------------------------------------
    def _build_columns(self, root: QVBoxLayout) -> None:
        root.addLayout(self._header(*self._folder_items()))
        body = QHBoxLayout()
        body.setSpacing(14)
        left, lcol = self._side(400)
        lcol.addWidget(self._cameras(left.widget()))
        cap = _Card("Capture", left.widget())
        cap.box.addLayout(self._capture_row())
        status = self._take("status")
        status.setWordWrap(True)
        cap.box.addWidget(status)
        lcol.addWidget(cap)
        tabs = self._take("tabs")
        tabs.setMinimumHeight(290)
        tabs.setMaximumHeight(330)
        lcol.addWidget(tabs)
        lcol.addStretch(1)
        body.addWidget(left)
        mid = QVBoxLayout()
        mid.setSpacing(8)
        mid.addLayout(self._viewer(), 1)
        mid.addWidget(self._region(self.host, wide=True))
        body.addLayout(mid, 1)
        right, rcol = self._side(270)
        rcol.addWidget(self._presets(right.widget()))
        rcol.addWidget(self._datasets(right.widget()))
        rcol.addWidget(self._checks(right.widget()), 1)
        body.addWidget(right)
        root.addLayout(body, 1)

    def _folder_items(self) -> Tuple[Any, ...]:
        folder = self._take("folder")
        folder.setMinimumWidth(320)
        lab = self._take("folder_lbl")
        self._retext(lab, "Save to")
        return (lab, folder)

    # ----- B: big view + dock ----------------------------------------------
    def _build_dock(self, root: QVBoxLayout) -> None:
        start_row = self._capture_row()
        root.addLayout(self._header(start_row, 16, *self._folder_items()))
        body = QHBoxLayout()
        body.setSpacing(14)
        body.addLayout(self._viewer(self._take("add_ds"), with_status=True),
                       1)
        dock, col = self._side(380)
        holder = dock.widget()
        cams = _Fold("Cameras", holder, False)
        cams.box.addWidget(self._cameras(cams.body, title=""))
        col.addWidget(cams)
        sets = _Fold("Camera settings", holder, True)
        tabs = self._take("tabs")
        tabs.setMinimumHeight(290)
        tabs.setMaximumHeight(330)
        sets.box.addWidget(tabs)
        col.addWidget(sets)
        reg = _Fold("Region", holder, True)
        reg.box.addWidget(self._region(reg.body, title=""))
        col.addWidget(reg)
        pre = _Fold("Presets", holder, False)
        pre.box.addWidget(self._presets(pre.body, title=""))
        col.addWidget(pre)
        dat = _Fold("Datasets", holder, False)
        dat.box.addWidget(self._datasets(dat.body, title=""))
        col.addWidget(dat)
        chk = _Fold("Checks", holder, False)
        chk.box.addWidget(self._checks(chk.body, title=""))
        col.addWidget(chk)
        col.addStretch(1)
        body.addWidget(dock)
        root.addLayout(body, 1)

    # ----- C: Set up / Capture / Review -------------------------------------
    def _build_steps(self, root: QVBoxLayout) -> None:
        bar = QTabBar(self.host)
        for name in ("1  Set up", "2  Capture", "3  Review"):
            bar.addTab(name)
        bar.setExpanding(False)
        bar.setDrawBase(False)
        bar.setStyleSheet(
            "QTabBar::tab { padding: 7px 18px; font: bold 11pt 'Arial';"
            f" color: #d3e9f1; background: #0b4f6a; border: 1px solid {LINE};"
            " border-radius: 5px; margin-right: 6px; }"
            " QTabBar::tab:selected { color: #ffffff; background: #0a5372;"
            " border-color: #ffb35c; }")
        root.addLayout(self._header(bar))
        stack = QStackedWidget(self.host)
        # 1 Set up
        setup = QWidget(stack)
        s = QHBoxLayout(setup)
        s.setContentsMargins(0, 0, 0, 0)
        s.setSpacing(14)
        scol = QVBoxLayout()
        scol.setSpacing(10)
        scol.addWidget(self._cameras(setup))
        scol.addWidget(self._presets(setup))
        scol.addStretch(1)
        left = QWidget(setup)
        left.setFixedWidth(380)
        left.setLayout(scol)
        s.addWidget(left)
        tabs_card = _Card("Camera settings", setup)
        tabs = self._take("tabs")
        tabs.setMinimumHeight(300)
        tabs.setMaximumHeight(460)
        tabs_card.box.addWidget(tabs)
        tabs_card.box.addStretch(1)
        s.addWidget(tabs_card, 1)
        stack.addWidget(setup)
        # The picture and slider: shown on Capture and on Review.
        viewer = QWidget(stack)
        vbox = self._viewer()
        vbox.setContentsMargins(0, 0, 0, 0)
        viewer.setLayout(vbox)
        # 2 Capture
        capture = QWidget(stack)
        c = QHBoxLayout(capture)
        c.setContentsMargins(0, 0, 0, 0)
        c.setSpacing(14)
        cside, ccol = self._side(330)
        cap = _Card("Capture", cside.widget())
        cap.box.addLayout(self._folder_vertical(cap))
        cap.box.addLayout(self._capture_row())
        status = self._take("status")
        status.setWordWrap(True)
        cap.box.addWidget(status)
        ccol.addWidget(cap)
        ccol.addWidget(self._region(cside.widget()))
        ccol.addStretch(1)
        c.addWidget(cside)
        cslot = QVBoxLayout()
        c.addLayout(cslot, 1)
        stack.addWidget(capture)
        # 3 Review
        review = QWidget(stack)
        r = QHBoxLayout(review)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(14)
        rside, rcol = self._side(330)
        rcol.addWidget(self._checks(rside.widget()), 1)
        rcol.addWidget(self._datasets(rside.widget()))
        r.addWidget(rside)
        rslot = QVBoxLayout()
        r.addLayout(rslot, 1)
        stack.addWidget(review)
        root.addWidget(stack, 1)
        slots = {1: cslot, 2: rslot}

        def show(index: int) -> None:
            stack.setCurrentIndex(index)
            slot = slots.get(index)
            if slot is not None:
                slot.addWidget(viewer)
                viewer.show()
            self._after()

        bar.currentChanged.connect(show)
        bar.setCurrentIndex(1)
        show(1)
        self._steps = (bar, stack)

    def _folder_vertical(self, parent: QWidget) -> QVBoxLayout:
        col = QVBoxLayout()
        col.setSpacing(4)
        lab = self._take("folder_lbl")
        self._retext(lab, "Save to")
        col.addWidget(lab)
        col.addWidget(self._take("folder"))
        return col

    # ----- D: toolbar + full view -------------------------------------------
    def _build_toolbar(self, root: QVBoxLayout) -> None:
        host = self.host
        region = self._region(host)
        presets = self._presets(host)
        cameras = self._cameras(host)
        review = QFrame(host)
        rv = QVBoxLayout(review)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(8)
        rv.addWidget(self._datasets(review))
        rv.addWidget(self._checks(review))
        buttons = []
        for text, panel, width in (("Region ▾", region, 380),
                                   ("Presets ▾", presets, 380),
                                   ("Cameras ▾", cameras, 400),
                                   ("Review ▾", review, 340)):
            buttons.append(self._popup_button(text, panel, width))
        root.addLayout(self._header(self._capture_row(), _sep(host),
                                    *buttons))
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addLayout(self._viewer(status_row=False), 1)
        drawer = QFrame(host)
        drawer.setObjectName("tyDrawer")
        drawer.setStyleSheet(f"QFrame#tyDrawer {{ background-color: {BG};"
                             f" border-left: 1px solid {LINE}; }}")
        dbox = QHBoxLayout(drawer)
        dbox.setContentsMargins(6, 0, 0, 0)
        dbox.setSpacing(6)
        handle = QToolButton(drawer)
        handle.setText("S\ne\nt\nt\ni\nn\ng\ns")
        handle.setCheckable(True)
        handle.setToolTip("Camera settings")
        handle.setStyleSheet("QToolButton { color: #ffffff;"
                             " background-color: #0b4f6a;"
                             f" border: 1px solid {LINE}; border-radius: 4px;"
                             " font: bold 9pt 'Arial'; padding: 6px 3px; }")
        handle.setSizePolicy(QSizePolicy.Policy.Fixed,
                             QSizePolicy.Policy.Expanding)
        tabs = self._take("tabs")
        tabs.setFixedWidth(440)
        tabs.setMinimumHeight(300)
        tabs.setMaximumHeight(460)
        tcol = QVBoxLayout()
        tcol.addWidget(tabs)
        tcol.addStretch(1)
        dbox.addWidget(handle)
        dbox.addLayout(tcol)
        handle.toggled.connect(lambda on: (tabs.setVisible(on),
                                           self._after()))
        handle.setChecked(False)
        self._keep_hidden.append(tabs)
        body.addSpacing(12)
        body.addWidget(drawer)
        root.addLayout(body, 1)
        status = QFrame(host)
        status.setObjectName("tyStatus")
        status.setStyleSheet(f"QFrame#tyStatus {{ border-top: 1px solid"
                             f" {LINE}; background-color: {BG}; }}")
        srow = QHBoxLayout(status)
        srow.setContentsMargins(0, 6, 0, 0)
        srow.setSpacing(16)
        for name in ("view_status", "status", "current"):
            srow.addWidget(self._take(name))
        srow.addStretch(1)
        lab = self._take("folder_lbl")
        self._retext(lab, "Save to")
        folder = self._take("folder")
        folder.setMinimumWidth(360)
        srow.addWidget(lab)
        srow.addWidget(folder)
        root.addWidget(status)
        # Its own copy of the slider row's room: the drawer's handle and
        # the status bar take none from the picture's gap.
        self._drawer = (handle, tabs)

    # ----- the modern dark look (E, G) ------------------------------------
    def _go_dark(self) -> None:
        d = DARK
        self.host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.host.setStyleSheet(f"""
QWidget#tyHost {{ background-color: {d['bg']}; }}
QWidget#tyHost QLabel {{ color: {d['text']}; background: transparent; }}
QWidget#tyHost QPushButton {{ background-color: {d['button']};
  color: {d['text']}; border: 1px solid {d['line']}; border-radius: 7px;
  padding: 5px 12px; font: 10pt 'Segoe UI'; }}
QWidget#tyHost QPushButton:hover {{ background-color: #2c3540; }}
QWidget#tyHost QPushButton:disabled {{ color: #66717d; }}
QWidget#tyHost QPushButton[tyRec="true"] {{ background-color: {d['rec']};
  border-color: #ea6a34; color: #ffffff; font-weight: bold; }}
QWidget#tyHost QLineEdit, QWidget#tyHost QSpinBox,
QWidget#tyHost QComboBox, QWidget#tyHost QListWidget {{
  background-color: {d['field']}; color: {d['text']};
  border: 1px solid {d['line']}; border-radius: 6px; padding: 3px 6px; }}
QWidget#tyHost QComboBox QAbstractItemView {{ background-color: {d['panel']};
  color: {d['text']}; selection-background-color: #1f8a96; }}
QWidget#tyHost QTabWidget::pane {{ border: 1px solid {d['line']};
  border-radius: 8px; background-color: {d['panel']}; }}
QWidget#tyHost QTabWidget QWidget {{ background-color: {d['panel']};
  color: {d['text']}; }}
QWidget#tyHost QTabBar::tab {{ background: {d['tab']}; color: {d['muted']};
  padding: 6px 12px; border: 1px solid {d['line']}; border-radius: 6px;
  margin-right: 3px; }}
QWidget#tyHost QTabBar::tab:selected {{ background: #232a33;
  color: #ffffff; }}
QWidget#tyHost QSlider::groove:horizontal {{ height: 4px;
  background: #303844; border-radius: 2px; }}
QWidget#tyHost QSlider::sub-page:horizontal {{ background: {d['accent']};
  border-radius: 2px; }}
QWidget#tyHost QSlider::handle:horizontal {{ background: #ffffff;
  width: 14px; margin: -6px 0; border-radius: 7px; }}
QWidget#tyHost QScrollArea {{ border: none; background: {d['bg']}; }}
QFrame#tyRail {{ background-color: #0b0e11;
  border-right: 1px solid {d['line']}; }}
QFrame#tyInspector {{ background-color: #12161b;
  border-right: 1px solid {d['line']}; }}
QFrame#tyInspectorR {{ background-color: #12161b;
  border-left: 1px solid {d['line']}; }}
QFrame#tyBar {{ background-color: {d['bg']};
  border-bottom: 1px solid {d['line']}; }}
QFrame#tyStatusBar {{ background-color: #0b0e11;
  border-top: 1px solid {d['line']}; }}
QFrame#tyStatusBar QLabel {{ color: {d['muted']}; }}
QTabWidget#tyDock::pane {{ border-top: 1px solid {d['line']};
  background-color: {d['panel']}; }}
QTabWidget#tyDock QTabBar::tab {{ background: {d['tab']};
  color: {d['muted']}; padding: 6px 12px; border: 1px solid {d['line']};
  border-bottom: none; border-radius: 0px; margin-right: 2px;
  border-top-left-radius: 7px; border-top-right-radius: 7px; }}
QTabWidget#tyDock QTabBar::tab:selected {{ background: {d['panel']};
  color: #ffffff; }}
QTabWidget#tyDock QToolButton {{ background-color: {d['button']};
  color: {d['text']}; border: 1px solid {d['line']}; border-radius: 6px;
  padding: 3px 8px; }}
QFrame#tyChips QPushButton {{ border-radius: 13px; padding: 3px 11px; }}
QToolButton#tyRailButton {{ border: none; border-radius: 9px;
  background: transparent; }}
QToolButton#tyRailButton:checked {{ background-color: #1f8a96; }}
QToolButton#tyRailButton:hover {{ background-color: #232a33; }}
""")

    def _clear_styles(self) -> None:
        """Wireframe widgets carry their own teal style sheets (by object
        name), which beat the host's: cleared while a dark layout shows
        (their own, through _snapshot; their children's, here)."""
        for widget, _hidden, _kept in self._taken:
            if widget.parentWidget() is self.app:
                continue
            widget.setStyleSheet("")
            for child in widget.findChildren(QWidget):
                style = child.styleSheet()
                if style:
                    self._styles.append((child, style))
                    child.setStyleSheet("")
        start = self._w("start")
        if isinstance(start, QPushButton):
            # Drawn orange by the host's sheet (a property, not a new
            # object name: frame_camera finds its buttons by theirs).
            start.setProperty("tyRec", True)
            start.style().unpolish(start)
            start.style().polish(start)

    def _dark_header(self, *middle: Any) -> QFrame:
        bar = QFrame(self.host)
        bar.setObjectName("tyBar")
        bar.setFixedHeight(56)
        row = self._header(*middle)
        row.setContentsMargins(16, 8, 16, 8)
        bar.setLayout(row)
        return bar

    def _status_bar(self) -> QFrame:
        bar = QFrame(self.host)
        bar.setObjectName("tyStatusBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 4, 16, 4)
        row.setSpacing(18)
        for name in ("status", "current"):
            row.addWidget(self._take(name))
        row.addStretch(1)
        lab = self._take("folder_lbl")
        self._retext(lab, "Save to")
        folder = self._take("folder")
        folder.setMinimumWidth(340)
        row.addWidget(lab)
        row.addWidget(folder)
        return bar

    def _capture_buttons(self) -> QHBoxLayout:
        now = self._take("now")
        self._retext(now, "Capture now")
        now.setIcon(_icon("shot"))
        start = self._take("start")
        self._retext(start, "Start")
        start.setIcon(_icon("rec", "#ffffff"))
        stop = self._take("stop")
        self._retext(stop, "Stop")
        stop.setIcon(_icon("stop"))
        return _row(now, start, stop)

    # ----- E: icon rail + inspector ------------------------------------------
    def _build_rail(self, root: QVBoxLayout) -> None:
        host = self.host
        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        rail = QFrame(host)
        rail.setObjectName("tyRail")
        rail.setFixedWidth(62)
        rbox = QVBoxLayout(rail)
        rbox.setContentsMargins(9, 12, 9, 12)
        rbox.setSpacing(6)
        logo = QLabel("T", rail)
        logo.setFixedSize(36, 36)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet("QLabel { background-color: #1f8a96; color: white;"
                           " border-radius: 9px; font: bold 13pt 'Segoe UI'; }")
        rbox.addWidget(logo)
        rbox.addSpacing(10)
        inspector = QFrame(host)
        inspector.setObjectName("tyInspector")
        inspector.setFixedWidth(340)
        ibox = QVBoxLayout(inspector)
        ibox.setContentsMargins(14, 14, 14, 14)
        ibox.setSpacing(10)
        title = _heading("", inspector, 12)
        ibox.addWidget(title)
        stack = QStackedWidget(inspector)
        ibox.addWidget(stack, 1)
        pages = []
        # Cameras
        page = QWidget(stack)
        pbox = QVBoxLayout(page)
        pbox.setContentsMargins(0, 0, 0, 0)
        pbox.addWidget(self._cameras(page, title=""))
        pbox.addStretch(1)
        pages.append(("cam", "Cameras", page))
        # Camera settings + presets
        page = QWidget(stack)
        pbox = QVBoxLayout(page)
        pbox.setContentsMargins(0, 0, 0, 0)
        pbox.setSpacing(10)
        tabs = self._take("tabs")
        tabs.setMinimumHeight(300)
        tabs.setMaximumHeight(380)
        pbox.addWidget(tabs)
        pbox.addWidget(self._presets(page))
        pbox.addStretch(1)
        pages.append(("sliders", "Camera settings", page))
        # Region
        page = QWidget(stack)
        pbox = QVBoxLayout(page)
        pbox.setContentsMargins(0, 0, 0, 0)
        pbox.addWidget(self._region(page, title=""))
        pbox.addStretch(1)
        pages.append(("crop", "Region", page))
        # Datasets
        page = QWidget(stack)
        pbox = QVBoxLayout(page)
        pbox.setContentsMargins(0, 0, 0, 0)
        pbox.addWidget(self._datasets(page, title=""))
        pbox.addStretch(1)
        pages.append(("stack", "Datasets", page))
        # Checks
        page = QWidget(stack)
        pbox = QVBoxLayout(page)
        pbox.setContentsMargins(0, 0, 0, 0)
        pbox.addWidget(self._checks(page, title=""), 1)
        pages.append(("pulse", "Checks", page))
        buttons: List[QToolButton] = []
        # U: the pinned plugins below the sections, each opening its panel
        # in the inspector, and More (every plugin, search, pins).
        plug_page = QWidget(stack)
        pp = QVBoxLayout(plug_page)
        pp.setContentsMargins(0, 0, 0, 0)
        pp.setSpacing(8)
        pop_out = QPushButton("Pop out", plug_page)
        pop_out.setIcon(_icon("pop"))
        pop_out.setToolTip("Open this plugin in its own window")
        pp.addLayout(_row("stretch", pop_out))
        plug_area = QScrollArea(plug_page)
        plug_area.setWidgetResizable(True)
        plug_area.setFrameShape(QFrame.Shape.NoFrame)
        # The panel sits in our holder: a scroll area deletes what it holds.
        plug_holder = QWidget(plug_area)
        plug_box = QVBoxLayout(plug_holder)
        plug_box.setContentsMargins(0, 0, 0, 0)
        plug_area.setWidget(plug_holder)
        pp.addWidget(plug_area, 1)
        shown: Dict[str, Any] = {"pid": None}
        plug_buttons: Dict[str, QToolButton] = {}

        def let_go() -> None:
            if shown["pid"] is not None:
                self.hub.give_back(shown["pid"])
                shown["pid"] = None
            for b in plug_buttons.values():
                b.setChecked(False)
            inspector.setFixedWidth(340)

        def pick(index: int) -> None:
            same = inspector.isVisible() and stack.currentIndex() == index
            let_go()
            for i, b in enumerate(buttons):
                b.setChecked(i == index and not same)
            if same:
                inspector.hide()
            else:
                stack.setCurrentIndex(index)
                title.setText(pages[index][1])
                inspector.show()
            self._after()

        def show_plugin(pid: str) -> bool:
            if shown["pid"] == pid and inspector.isVisible() and \
                    stack.currentWidget() is plug_page:
                let_go()
                inspector.hide()
                self._after()
                return True
            let_go()
            entry = self.hub.entry(pid)
            panel = self.hub.borrow(pid, plug_holder)
            if entry is None or panel is None:
                return False
            plug_box.addWidget(panel)
            shown["pid"] = pid
            for b in buttons:
                b.setChecked(False)
            if pid in plug_buttons:
                plug_buttons[pid].setChecked(True)
            stack.setCurrentWidget(plug_page)
            title.setText(entry.name)
            inspector.setFixedWidth(max(340, min(
                520, panel.sizeHint().width() + 30)))
            inspector.show()
            self._after()
            return True

        pop_out.clicked.connect(lambda _c=False: (
            self.hub.pop_out(shown["pid"]) if shown["pid"] else None,
            shown.update(pid=None), pick(2)))

        for i, (icon, name, page) in enumerate(pages):
            stack.addWidget(page)
            b = QToolButton(rail)
            b.setObjectName("tyRailButton")
            b.setIcon(_icon(icon, "#c9d3dd", 22))
            b.setIconSize(QSize(22, 22))
            b.setFixedSize(44, 44)
            b.setCheckable(True)
            b.setToolTip(name)
            b.setAccessibleName(name)
            b.clicked.connect(lambda _c=False, i=i: pick(i))
            rbox.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            buttons.append(b)
        stack.addWidget(plug_page)
        line = QFrame(rail)
        line.setFixedSize(30, 1)
        line.setStyleSheet(f"background-color: {DARK['line']};")
        rbox.addSpacing(4)
        rbox.addWidget(line, 0, Qt.AlignmentFlag.AlignHCenter)
        rbox.addSpacing(4)
        pins = QWidget(rail)
        pins_box = QVBoxLayout(pins)
        pins_box.setContentsMargins(0, 0, 0, 0)
        pins_box.setSpacing(6)
        rbox.addWidget(pins, 0, Qt.AlignmentFlag.AlignHCenter)
        more = QToolButton(rail)
        more.setObjectName("tyRailButton")
        more.setIcon(_icon("more", "#c9d3dd", 22))
        more.setIconSize(QSize(22, 22))
        more.setFixedSize(44, 44)
        more.setToolTip("More plugins: every plugin, search, pins")
        more.setAccessibleName("More plugins")
        grid = self._grid(pick=show_plugin, title="Plugins")
        more.clicked.connect(lambda _c=False: grid.open_at(more))
        rbox.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)

        def fill_pins() -> None:
            from council_qt.widgets.typhon_plugin_hub import _clear
            _clear(pins_box)
            plug_buttons.clear()
            for pid in self.hub.pinned():
                entry = self.hub.entry(pid)
                if entry is None:
                    continue
                b = QToolButton(pins)
                b.setObjectName("tyRailButton")
                b.setIcon(_icon(entry.icon, "#2bb3c0", 22))
                b.setIconSize(QSize(22, 22))
                b.setFixedSize(44, 44)
                b.setCheckable(True)
                b.setChecked(pid == shown["pid"])
                b.setToolTip(entry.name)
                b.setAccessibleName(entry.name)
                b.clicked.connect(lambda _c=False, p=pid: show_plugin(p))
                pins_box.addWidget(b)
                plug_buttons[pid] = b
            if shown["pid"] is not None and \
                    self.hub.entry(shown["pid"]) is None:
                shown["pid"] = None
                pick(2)

        fill_pins()
        self.hub.listen(fill_pins)
        self._focus_fn = show_plugin
        rbox.addStretch(1)
        outer.addWidget(rail)
        outer.addWidget(inspector)
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        main.addWidget(self._dark_header(_sep(host), self._capture_buttons()))
        view = QVBoxLayout()
        view.setContentsMargins(16, 12, 16, 10)
        view.setSpacing(8)
        view.addLayout(self._viewer(), 1)
        # V's timeline under the slider (Andy, 17 December 2026): the
        # filmstrip of saved frames, as in G.
        self._film = self._filmstrip()
        view.addWidget(self._film)
        main.addLayout(view, 1)
        main.addWidget(self._status_bar())
        outer.addLayout(main, 1)
        root.addLayout(outer, 1)
        pick(2)                       # Region open at first
        self._rail = (buttons, inspector, stack)
        self._rail_plugins = (plug_buttons, show_plugin, grid, more)

    def _filmstrip(self) -> "_Filmstrip":
        """The strip of saved frames (E, G), its cache beside the layout
        file (Typhon's own folder), else in the temporary folder."""
        import tempfile
        folder = Path(self.setup_path).parent if self.setup_path else \
            Path(tempfile.gettempdir()) / "typhon"
        return _Filmstrip(self.host, self.app, folder, self.frames_source,
                          self.tiles)

    # ----- the modern layouts' shared inspector --------------------------
    def _inspector_r(self, before: Tuple[Tuple[str, QWidget], ...] = (),
                     after: Tuple[Tuple[str, QWidget], ...] = (),
                     first: int = 1, width: int = 350) -> QFrame:
        """The right inspector: tabs Camera, Region, Cameras, Data, with
        `before` / `after` pages around them; `first` shown first (an
        index among them all). self._inspector is (tab bar, stack)."""
        host = self.host
        inspector = QFrame(host)
        inspector.setObjectName("tyInspectorR")
        inspector.setFixedWidth(width)
        ibox = QVBoxLayout(inspector)
        ibox.setContentsMargins(14, 14, 14, 14)
        ibox.setSpacing(10)
        bar = QTabBar(inspector)
        bar.setDrawBase(False)
        bar.setExpanding(False)
        bar.setUsesScrollButtons(True)
        ibox.addWidget(bar)
        stack = QStackedWidget(inspector)
        ibox.addWidget(stack, 1)
        for name, page in before:
            bar.addTab(name)
            page.setParent(stack)
            stack.addWidget(page)
        cam = QWidget(stack)
        c = QVBoxLayout(cam)
        c.setContentsMargins(0, 0, 0, 0)
        c.setSpacing(10)
        tabs = self._take("tabs")
        tabs.setMinimumHeight(300)
        tabs.setMaximumHeight(380)
        c.addWidget(tabs)
        c.addWidget(self._presets(cam))
        c.addStretch(1)
        reg = QWidget(stack)
        r = QVBoxLayout(reg)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(self._region(reg))
        r.addStretch(1)
        cams = QWidget(stack)
        k = QVBoxLayout(cams)
        k.setContentsMargins(0, 0, 0, 0)
        k.addWidget(self._cameras(cams))
        k.addStretch(1)
        data = QWidget(stack)
        dl = QVBoxLayout(data)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(10)
        dl.addWidget(self._datasets(data))
        dl.addWidget(self._checks(data), 1)
        for name, page in (("Camera", cam), ("Region", reg),
                           ("Cameras", cams), ("Data", data)) + tuple(after):
            bar.addTab(name)
            page.setParent(stack)
            stack.addWidget(page)
        bar.currentChanged.connect(lambda i: (stack.setCurrentIndex(i),
                                              self._after()))
        bar.setCurrentIndex(first)
        stack.setCurrentIndex(first)
        self._inspector = (bar, stack)
        return inspector

    def _show_tab(self, name: str) -> bool:
        """The inspector's tab called `name` to the front."""
        bar = getattr(self, "_inspector", (None, None))[0]
        if bar is None:
            return False
        for i in range(bar.count()):
            if bar.tabText(i) == name:
                bar.setCurrentIndex(i)
                return True
        return False

    def _modern_body(self, root: QVBoxLayout, inspector: QFrame,
                     below: Optional[QWidget] = None) -> None:
        """Picture (and `below` it) on the left, `inspector` on the right,
        the status bar under both."""
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        left = QVBoxLayout()
        left.setContentsMargins(16, 12, 16, 10)
        left.setSpacing(8)
        left.addLayout(self._viewer(self._take("add_ds")), 1)
        if below is not None:
            left.addWidget(below)
        body.addLayout(left, 1)
        body.addWidget(inspector)
        root.addLayout(body, 1)
        root.addWidget(self._status_bar())

    def _plugin_button(self, entry: Any, parent: QWidget,
                       fn: Optional[Callable[[str], Any]] = None
                       ) -> QPushButton:
        """A plugin's button: its icon and name; opens it."""
        b = QPushButton(entry.name, parent)
        b.setObjectName("tyPluginButton")
        b.setIcon(_icon(entry.icon, DARK["accent"]))
        b.setToolTip(f"Open {entry.name}")
        b.setMaximumWidth(190)
        go = fn or self.hub.open
        b.clicked.connect(lambda _c=False, p=entry.pid: go(p))
        return b

    def _pinned_bar(self, key: str = "pinned") -> QWidget:
        """The pinned plugins as buttons, kept in step with the pins."""
        from council_qt.widgets.typhon_plugin_hub import _clear
        bar = QWidget(self.host)
        bar.setObjectName("tyPinned")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        def fill() -> None:
            _clear(row)
            for pid in self.hub.pinned(key):
                entry = self.hub.entry(pid)
                if entry is not None:
                    row.addWidget(self._plugin_button(entry, bar))

        fill()
        self.hub.listen(fill)
        return bar

    def _grid(self, **kw: Any) -> Any:
        from council_qt.widgets.typhon_plugin_hub import PluginGrid
        grid = PluginGrid(self.hub, _icon, self.host, **kw)
        self._popups.append(grid)
        return grid

    def _icon_button(self, icon: str, text: str, tip: str) -> QPushButton:
        b = QPushButton(text, self.host)
        b.setIcon(_icon(icon))
        b.setToolTip(tip)
        return b

    # ----- G: inspector + filmstrip + Plugins tab (V) ----------------------
    def _build_film(self, root: QVBoxLayout) -> None:
        from council_qt.widgets.typhon_plugin_hub import PanelFolds
        host = self.host
        root.addWidget(self._dark_header(_sep(host), self._capture_buttons()))
        self._film = self._filmstrip()
        folds = PanelFolds(self.hub, _icon, host)
        self._folds = folds
        inspector = self._inspector_r(after=(("Plugins", folds),), first=1,
                                      width=410)

        def focus(pid: str) -> bool:
            self._show_tab("Plugins")
            return folds.focus(pid)

        self._focus_fn = focus
        self._modern_body(root, inspector, self._film)

    # ----- I: plugin launcher grid -----------------------------------------
    def _build_launcher(self, root: QVBoxLayout) -> None:
        host = self.host
        grid = self._grid(title="All plugins")
        button = self._icon_button("grid", "All plugins",
                                   "Every plugin, by kind, with search; "
                                   "star one to pin it here")
        button.setObjectName("tyAllPlugins")
        button.clicked.connect(lambda _c=False: grid.open_at(button))
        self._launcher = (grid, button)
        root.addWidget(self._dark_header(self._pinned_bar(), button,
                                         _sep(host), self._capture_buttons()))
        self._modern_body(root, self._inspector_r())

    # ----- J: Ctrl+K command palette ----------------------------------------
    def _commands(self) -> List[Any]:
        """Everything the palette finds: plugins, the window's actions,
        the inspector's tabs and the other layouts."""
        from council_qt.widgets.typhon_plugin_hub import Command
        out: List[Any] = []
        for e in self.hub.entries():
            out.append(Command("Plugins", e.name,
                               lambda p=e.pid: self.hub.open(p),
                               f"{e.group} · {e.note}", e.icon))
        canvas = self._w("canvas")
        actions = (("Start capture", "start", "rec"),
                   ("Stop capture", "stop", "stop"),
                   ("Capture now (F9)", "now", "shot"),
                   ("Scan for cameras", "scan", "cam"),
                   ("Connect camera", "connect", "cam"),
                   ("Disconnect camera", "disconnect", "cam"),
                   ("Camera setup…", "setup", "cam"),
                   ("Camera settings…", "cam_settings", "sliders"),
                   ("Save preset", "save_preset", "sliders"),
                   ("Set camera area to the region", "apply_area", "crop"),
                   ("Full sensor", "full", "crop"),
                   ("Save cropped copy of the run", "save_crop", "crop"),
                   ("Add frame to dataset…", "add_ds", "stack"),
                   ("Datasets…", "datasets", "stack"),
                   ("Scan for bad timings", "bad_scan", "pulse"),
                   ("Play / pause", "play", "play"),
                   ("PNG / Raw", "pngraw", "stack"),
                   ("Pop out the picture", "popout", "pop"),
                   ("Settings", "settings", "sliders"))
        for text, name, icon in actions:
            widget = self._w(name)
            if isinstance(widget, QPushButton) and widget.isEnabled():
                out.append(Command("Actions", text, self._click(name), "",
                                   icon if icon in ICONS else ""))
        for text, fn in (("Draw a region", "arm_roi"),
                         ("Zoom to the region", "apply_roi"),
                         ("Clear the region", "clear_roi")):
            if callable(getattr(canvas, fn, None)):
                out.append(Command("Actions", text, getattr(canvas, fn), "",
                                   "crop"))
        out.append(Command("Actions", "Switch plugins on or off…",
                           self.hub.manage, "", "puzzle"))
        for tab in ("Camera", "Region", "Cameras", "Data"):
            out.append(Command("Show", f"Show {tab.lower()}",
                               lambda t=tab: self._show_tab(t),
                               "right panel", ""))
        for key, label in LAYOUTS:
            if key != self.current:
                out.append(Command("Layouts", f"Layout: {label}",
                                   lambda k=key: QTimer.singleShot(
                                       0, lambda: self.choose(k)), "", ""))
        return out

    def _build_palette(self, root: QVBoxLayout) -> None:
        from council_qt.widgets.typhon_plugin_hub import Palette
        host = self.host
        palette = Palette(self.hub, _icon, self._commands, host)
        self._popups.append(palette)
        find = QPushButton("Search plugins, settings, actions      Ctrl+K",
                           host)
        find.setObjectName("tyFind")
        find.setIcon(_icon("search", DARK["muted"]))
        find.setMinimumWidth(330)
        find.setStyleSheet("QPushButton#tyFind { text-align: left;"
                           f" color: {DARK['muted']};"
                           f" background-color: {DARK['field']}; }}")
        find.clicked.connect(lambda _c=False: palette.open_at(find))
        key = QShortcut(QKeySequence("Ctrl+K"), host)
        key.setContext(Qt.ShortcutContext.WindowShortcut)
        key.activated.connect(lambda: palette.open_at(find))
        self._palette = (palette, find, key)
        root.addWidget(self._dark_header(find, _sep(host),
                                         self._capture_buttons()))
        self._modern_body(root, self._inspector_r())

    # ----- L: plugins as tabs in a bottom dock ---------------------------------
    def _build_docktabs(self, root: QVBoxLayout) -> None:
        host = self.host
        root.addWidget(self._dark_header(_sep(host), self._capture_buttons()))
        split = QSplitter(Qt.Orientation.Vertical, host)
        split.setChildrenCollapsible(False)
        top = QWidget(split)
        tbox = QHBoxLayout(top)
        tbox.setContentsMargins(0, 0, 0, 0)
        tbox.setSpacing(0)
        left = QVBoxLayout()
        left.setContentsMargins(16, 12, 16, 6)
        left.addLayout(self._viewer(self._take("add_ds")), 1)
        tbox.addLayout(left, 1)
        tbox.addWidget(self._inspector_r())
        dock = QTabWidget(split)
        dock.setObjectName("tyDock")
        dock.setTabsClosable(True)
        dock.setMovable(True)
        dock.setDocumentMode(True)
        dock.setUsesScrollButtons(True)
        dock.setMinimumHeight(150)
        corner = QWidget(dock)
        crow = QHBoxLayout(corner)
        crow.setContentsMargins(0, 0, 6, 0)
        crow.setSpacing(4)
        grid = self._grid(pick=lambda pid: self._dock_open(pid),
                          title="Open a plugin in the dock")
        add = QToolButton(corner)
        add.setText("+")
        add.setToolTip("Open a plugin as a tab")
        add.clicked.connect(lambda _c=False: grid.open_at(add))
        every = QToolButton(corner)
        every.setText("All open ▾")
        every.setToolTip("Every open tab")
        every.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(every)
        every.setMenu(menu)

        def list_tabs() -> None:
            menu.clear()
            for i in range(dock.count()):
                menu.addAction(dock.tabText(i),
                               lambda i=i: dock.setCurrentIndex(i))

        menu.aboutToShow.connect(list_tabs)
        pop = QToolButton(corner)
        pop.setText("Pop out")
        pop.setToolTip("Put this tab's plugin in its own window")
        pop.clicked.connect(lambda _c=False: self._dock_pop())
        for b in (add, every, pop):
            crow.addWidget(b)
        dock.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        dock.tabCloseRequested.connect(lambda i: self._dock_close(i))
        dock.tabBar().tabMoved.connect(lambda _a, _b: self._dock_save())
        self._dock = dock
        self._dock_grid = grid
        self._dock_hint = QLabel("Open a plugin with + : each one becomes a "
                                 "tab here.", dock)
        self._dock_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        split.addWidget(top)
        split.addWidget(dock)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        split.setSizes([620, 250])
        root.addWidget(split, 1)
        root.addWidget(self._status_bar())
        saved = self.store.get("dock", None)
        want = saved if isinstance(saved, list) else self.hub.pinned()[:2]
        alive = {e.pid for e in self.hub.entries()}
        for pid in want:
            if pid in alive:
                self._dock_open(pid, save=False)
        if dock.count():
            dock.setCurrentIndex(0)
        self._dock_hint_place()
        self.hub.listen(self._dock_prune)
        self._focus_fn = self._dock_open

    def _dock_index(self, pid: str) -> int:
        for i in range(self._dock.count()):
            if getattr(self._dock.widget(i), "pid", None) == pid:
                return i
        return -1

    def _dock_open(self, pid: str, save: bool = True) -> bool:
        """Plugin `pid` as a dock tab (the one it has, if open)."""
        i = self._dock_index(pid)
        if i >= 0:
            self._dock.setCurrentIndex(i)
            return True
        entry = self.hub.entry(pid)
        if entry is None:
            return False
        area = QScrollArea(self._dock)
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        # The panel sits in a holder of ours: a scroll area deletes the
        # widget it holds, and the panel goes back to its window.
        holder = QWidget(area)
        hbox = QVBoxLayout(holder)
        hbox.setContentsMargins(10, 8, 10, 8)
        panel = self.hub.borrow(pid, holder)
        if panel is None:
            area.deleteLater()
            return False
        hbox.addWidget(panel)
        area.setWidget(holder)
        area.pid = pid
        area.panel_holder = holder
        i = self._dock.addTab(area, _icon(entry.icon, DARK["accent"]),
                              entry.name)
        self._dock.setCurrentIndex(i)
        self._dock_hint_place()
        if save:
            self._dock_save()
        return True

    def _dock_close(self, index: int, pop: bool = False) -> None:
        area = self._dock.widget(index)
        pid = getattr(area, "pid", None)
        self._dock.removeTab(index)
        if pid:
            if pop:
                self.hub.pop_out(pid)
            else:
                self.hub.give_back(pid)
        if area is not None:
            area.deleteLater()
        self._dock_hint_place()
        self._dock_save()

    def _dock_pop(self) -> None:
        if self._dock.count():
            self._dock_close(self._dock.currentIndex(), pop=True)

    def _dock_save(self) -> None:
        self.store.put("dock", [getattr(self._dock.widget(i), "pid", "")
                                for i in range(self._dock.count())])

    def _dock_prune(self) -> None:
        """A plugin switched off: its tab goes."""
        alive = {e.pid for e in self.hub.entries()}
        for i in reversed(range(self._dock.count())):
            if getattr(self._dock.widget(i), "pid", None) not in alive:
                area = self._dock.widget(i)
                self._dock.removeTab(i)
                area.deleteLater()
        self._dock_hint_place()

    def _dock_hint_place(self) -> None:
        hint = self._dock_hint
        hint.setVisible(self._dock.count() == 0)
        hint.setGeometry(0, 30, max(self._dock.width(), 400), 60)

    # ----- O: plugin chips per camera ----------------------------------------
    def _camera_now(self) -> Dict[str, Any]:
        info: Any = None
        if self.camera_fn is not None:
            try:
                info = self.camera_fn()
            except Exception:                             # noqa: BLE001
                info = None
        if not isinstance(info, dict):
            return {"name": "", "label": "No camera", "kind": "frame"}
        info.setdefault("kind", "frame")
        return info

    def _chips_for(self, key: str, only: Callable[[Any], bool]) -> List[str]:
        """The chips under `key`: saved, else every plugin that fits."""
        fits = [e.pid for e in self.hub.entries() if only(e)]
        saved = self.store.get(key, None)
        if not isinstance(saved, list):
            return fits
        return [p for p in saved if p in fits]

    def _build_chips(self, root: QVBoxLayout) -> None:
        host = self.host
        root.addWidget(self._dark_header(_sep(host), self._capture_buttons()))
        chips = QFrame(host)
        chips.setObjectName("tyChips")
        cbox = QVBoxLayout(chips)
        cbox.setContentsMargins(0, 4, 0, 0)
        cbox.setSpacing(6)
        cam_row = QHBoxLayout()
        rig_row = QHBoxLayout()
        cbox.addLayout(cam_row)
        cbox.addLayout(rig_row)
        self._chip_rows = (cam_row, rig_row)
        self._chip_kind = None
        self._chips_box = chips
        self.hub.listen(self._fill_chips)
        self._fill_chips()
        timer = QTimer(host)
        timer.setInterval(1000)
        timer.timeout.connect(self._chips_follow)
        timer.start()
        self._timers.append(timer)
        self._modern_body(root, self._inspector_r(), chips)

    def _chip_rules(self) -> Tuple[Tuple[str, str, Callable[[Any], bool]],
                                   ...]:
        cam = self._camera_now()
        kind = cam.get("kind") or "frame"
        label = cam.get("label") or cam.get("name") or "No camera"
        name = cam.get("name") or ""
        head = f"{name} · {label}" if name and name not in label else label
        return ((f"chips_{kind}", head,
                 lambda e, k=kind: e.group != "Triggers"
                 and e.fits in ("", k)),
                ("chips_rig", "Whole rig",
                 lambda e: e.group == "Triggers"))

    def _chips_follow(self) -> None:
        kind = (self._camera_now().get("kind"), self._camera_now().get(
            "name"))
        if kind != self._chip_kind:
            self._fill_chips()

    def _fill_chips(self) -> None:
        from council_qt.widgets.typhon_plugin_hub import _clear
        cam = self._camera_now()
        self._chip_kind = (cam.get("kind"), cam.get("name"))
        box = self._chips_box
        for row, (key, head, only) in zip(self._chip_rows,
                                           self._chip_rules()):
            _clear(row)
            row.setSpacing(6)
            lab = QLabel(f"{head}:", box)
            lab.setStyleSheet(f"QLabel {{ color: {DARK['muted']}; }}")
            lab.setMinimumWidth(120)
            row.addWidget(lab)
            for pid in self._chips_for(key, only):
                entry = self.hub.entry(pid)
                if entry is None:
                    continue
                chip = self._plugin_button(entry, box)
                chip.setObjectName("tyChip")
                chip.setStyleSheet("QPushButton#tyChip { border-radius:"
                                   " 13px; padding: 3px 11px; }")
                chip.setContextMenuPolicy(
                    Qt.ContextMenuPolicy.CustomContextMenu)
                chip.customContextMenuRequested.connect(
                    lambda _p, k=key, p=pid, o=only, c=chip:
                    self._chip_menu(k, p, o, c))
                chip.setToolTip(f"Open {entry.name} (right-click to remove "
                                "it from this row)")
                row.addWidget(chip)
            add = QPushButton("+  Add", box)
            add.setObjectName("tyChipAdd")
            add.setToolTip("Plugins that work here (the others are not "
                           "listed)")
            add.clicked.connect(lambda _c=False, k=key, o=only, b=add,
                                h=head: self._chip_add(k, o, b, h))
            row.addWidget(add)
            row.addStretch(1)

    def _chip_add(self, key: str, only: Callable[[Any], bool],
                  anchor: QWidget, head: str) -> None:
        def pick(pid: str) -> None:
            pids = self._chips_for(key, only)
            if pid not in pids:
                pids.append(pid)
            self.store.put(key, pids)
            self._fill_chips()

        grid = self._grid(pick=pick, only=only, pin_key=None,
                          title=f"Add a plugin to {head}")
        self._chip_grid = grid
        grid.open_at(anchor)

    def _chip_menu(self, key: str, pid: str, only: Callable[[Any], bool],
                   chip: QWidget) -> None:
        menu = QMenu(chip)
        menu.addAction("Open", lambda: self.hub.open(pid))
        menu.addAction("Remove from this row", lambda: (
            self.store.put(key, [p for p in self._chips_for(key, only)
                                 if p != pid]),
            QTimer.singleShot(0, self._fill_chips)))
        menu.popup(chip.mapToGlobal(QPoint(0, chip.height())))

    # ----- S: plugin card stack -----------------------------------------------
    def _build_cards(self, root: QVBoxLayout) -> None:
        from council_qt.widgets.typhon_plugin_hub import PanelFolds
        host = self.host
        root.addWidget(self._dark_header(_sep(host), self._capture_buttons()))
        holder: Dict[str, Any] = {}

        def add(anchor: QWidget) -> None:
            grid = self._grid(pick=lambda pid: holder["f"].add_card(pid),
                              pin_key=None, title="Add a plugin card")
            holder["grid"] = grid
            grid.open_at(anchor)

        folds = PanelFolds(self.hub, _icon, host, cards_key="cards", add=add)
        holder["f"] = folds
        self._folds = folds
        self._cards_holder = holder
        inspector = self._inspector_r(before=(("Cards", folds),),
                                      first=0, width=440)

        def focus(pid: str) -> bool:
            self._show_tab("Cards")
            folds.add_card(pid)
            return True

        self._focus_fn = focus
        self._modern_body(root, inspector)

    def _popup_button(self, text: str, panel: QWidget,
                      width: int) -> QPushButton:
        """A toolbar button opening `panel` as a pop-over under it."""
        pop = QFrame(self.host, Qt.WindowType.Popup)
        pop.setObjectName("tyPop")
        pop.setStyleSheet(f"QFrame#tyPop {{ background-color: {BG};"
                          " border: 1px solid #ffb35c; }")
        box = QVBoxLayout(pop)
        box.setContentsMargins(8, 8, 8, 8)
        box.addWidget(panel)
        pop.setFixedWidth(width)
        self._popups.append(pop)
        button = QPushButton(text, self.host)
        _theme(button)

        def open_() -> None:
            pop.adjustSize()
            at = button.mapToGlobal(QPoint(0, button.height() + 2))
            pop.move(at)
            pop.show()
            pop.raise_()

        button.clicked.connect(lambda _c=False: open_())
        button.popup = pop
        return button


def attach(app: Any, setup_path: Optional[Path] = None,
           tiles: Any = None,
           camera: Optional[Callable[[], Any]] = None,
           frames: Any = None) -> Optional[TyphonLayouts]:
    """The Layout dropdown on a Typhon (plugins) window, laid out as last
    chosen. None for any other app (left exactly as it is)."""
    if not fits(app):
        return None
    old = getattr(app, "_typhon_layouts", None)
    if old is not None:
        return old
    layouts = TyphonLayouts(app, setup_path, tiles, camera, frames)
    app._typhon_layouts = layouts
    start = load_choice(setup_path)
    if start != "classic":
        layouts.choose(start, save=False)
    return layouts
