"""
Typhon's Layout dropdown (council_qt/widgets/typhon_layouts.py; Andy,
16 December 2026): Classic and four calmer layouts of the SAME wireframe
widgets, ROI and crop box as one Region, the choice kept beside the app.

Everything offscreen, in a temporary vault; the window is shown offscreen
so visibility can be checked.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import frame_camera
import run_example_gui as rex
from council_core import capture
from council_qt.widgets import typhon_layouts as tl
from tests.sim_cameras import simulated_index
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

NAME = "typhon_plugins"
GENERATED = ("app", "handlers", "ui", "ui.main_ui", "ui.ports", "ui.widgets")
NEW = [k for k in tl.KEYS if k != "classic"]


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def pdir(tmp_path_factory):
    vault = tmp_path_factory.mktemp("tl_vault")
    return rex.build(NAME, project=NAME, vault_dir=vault, target="qt")


def pump(seconds=0.2, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until() if until is not None else True


def _open(qapp, pdir):
    capture.warm_imports()
    frame_camera.disconnect()
    sys.path.insert(0, str(pdir))
    for name in GENERATED:
        sys.modules.pop(name, None)
    import app as generated
    window = generated.App()
    window.resize(1504, 1016)
    window.show()
    pump(0.2)
    return window


def _close(qapp, window, kept):
    frame_camera.disconnect()
    frame_camera._LIVE.setup_path = None
    frame_camera._LIVE.tabs = None
    frame_camera._LIVE.picker = None
    frame_camera._LIVE.reviewer = None
    frame_camera._LIVE.capture_button = None
    window.close()
    window.deleteLater()
    qapp.processEvents()
    sys.path[:] = kept
    for name in GENERATED:
        sys.modules.pop(name, None)


@pytest.fixture
def ui(qapp, pdir, monkeypatch):
    monkeypatch.delenv(tl.ENV, raising=False)
    store = pdir / tl.STORE_FILE
    if store.exists():
        store.unlink()
    kept = list(sys.path)
    window = _open(qapp, pdir)
    yield window
    _close(qapp, window, kept)
    if store.exists():
        store.unlink()


def _placed(window):
    """Every wireframe widget's place and visibility."""
    return {n: (getattr(window, n).geometry().getRect(),
                getattr(window, n).isVisible(), getattr(window, n).text()
                if hasattr(getattr(window, n), "text")
                and callable(getattr(window, n).text)
                and not hasattr(getattr(window, n), "currentText") else "")
            for n in tl.W.values() if isinstance(getattr(window, n, None),
                                                 QWidget)}


# ======================================================================
def test_a_typhon_plugins_window_gets_the_dropdown_and_opens_classic(ui):
    layouts = ui._typhon_layouts
    assert isinstance(layouts, tl.TyphonLayouts)
    assert layouts.current == "classic" and layouts.host is None
    assert layouts.combo.isVisible()
    assert [layouts.combo.itemText(i) for i in range(layouts.combo.count())] \
        == [f"Layout: {label}" for _k, label in tl.LAYOUTS]
    # Classic is the wireframe exactly: the ROI bar is on the picture.
    assert ui.img_image_canvas._btn_draw.isVisible()
    assert ui.lbl_crop_box_x_y_w_h.isVisible()


def test_an_app_without_typhons_widgets_is_left_alone(qapp):
    plain = QWidget()
    assert tl.attach(plain) is None
    assert not hasattr(plain, "_typhon_layouts")


@pytest.mark.parametrize("key", NEW)
def test_each_layout_moves_the_same_widgets_and_classic_puts_them_back(
        ui, key):
    layouts = ui._typhon_layouts
    before = _placed(ui)
    layouts.choose(key, save=False)
    pump(0.15)
    assert layouts.current == key and layouts.host is not None
    host = layouts.host
    # The controls a user needs are there, inside the layout, on screen
    # (D keeps some in pop-overs and the drawer: those are inside it too).
    for name in ("canvas", "scrub", "start", "stop", "toolbar", "settings",
                 "folder"):
        widget = getattr(ui, tl.W[name])
        assert host.isAncestorOf(widget) or any(
            p.isAncestorOf(widget) for p in layouts._popups), (key, name)
        if name != "folder" or key != "toolbar":
            assert widget.isVisible(), (key, name)
    # The long labels and the picture's own ROI bar are gone.
    assert not ui.lbl_crop_box_x_y_w_h.isVisible()
    assert not ui.img_image_canvas._btn_draw.isVisible()
    assert not getattr(ui, tl.TRIGGER_NOTE).isVisible()
    # Back to Classic: every widget where, as and what it was.
    layouts.choose("classic", save=False)
    pump(0.15)
    assert layouts.host is None
    assert _placed(ui) == before
    assert ui.img_image_canvas._btn_draw.isVisible()


def test_switching_between_new_layouts_directly(ui):
    layouts = ui._typhon_layouts
    before = _placed(ui)
    for key in NEW + list(reversed(NEW)):
        layouts.choose(key, save=False)
        pump(0.05)
        assert ui.img_image_canvas.isVisible(), key
    layouts.choose("classic", save=False)
    pump(0.1)
    assert _placed(ui) == before


def test_the_region_is_one_box_for_the_view_the_camera_and_the_crop(ui):
    layouts = ui._typhon_layouts
    layouts.choose("dock", save=False)
    pump(0.1)
    canvas = ui.img_image_canvas
    buttons = {b.text(): b for b in layouts.host.findChildren(QPushButton)}
    # Draw arms the picture; typing the box sets the drawn box.
    buttons["Draw"].click()
    assert canvas._roi_armed
    ui.ent_entry_2.setText("10, 20, 30, 40")
    ui.ent_entry_2.editingFinished.emit()
    pump(0.05)
    assert canvas.get_roi() == (10, 20, 30, 40)
    # A box drawn on the picture shows in the same field.
    canvas.set_roi((5, 6, 70, 80), notify=True)
    pump(0.05)
    assert ui.ent_entry_2.text().replace(" ", "") == "5,6,70,80"
    # The camera's area and the cropped copy are the wireframe's own buttons.
    assert layouts.host.isAncestorOf(ui.btn_apply_area_to_camera)
    assert ui.btn_apply_area_to_camera.text() == "Set camera area"
    assert ui.btn_save_cropped_frames.text() == "Save cropped copy"
    buttons["Clear"].click()
    assert canvas.get_roi() is None
    layouts.choose("classic", save=False)
    assert ui.btn_apply_area_to_camera.text() == "Apply area to camera"
    assert ui.btn_save_cropped_frames.text() == "Save cropped frames"


def test_layout_c_shows_the_picture_on_capture_and_on_review(ui):
    layouts = ui._typhon_layouts
    layouts.choose("steps", save=False)
    pump(0.1)
    bar, stack = layouts._steps
    assert bar.currentIndex() == 1 and ui.img_image_canvas.isVisible()
    bar.setCurrentIndex(0)
    pump(0.05)
    assert ui.nbk_camera_settings.isVisible()
    assert not ui.img_image_canvas.isVisible()
    bar.setCurrentIndex(2)
    pump(0.05)
    assert ui.img_image_canvas.isVisible() and ui.lst_listbox.isVisible()


def test_layout_d_opens_its_pop_overs_and_drawer(ui):
    layouts = ui._typhon_layouts
    layouts.choose("toolbar", save=False)
    pump(0.1)
    handle, tabs = layouts._drawer
    assert not tabs.isVisible()
    handle.setChecked(True)
    pump(0.05)
    assert tabs.isVisible()
    region = [b for b in layouts.host.findChildren(QPushButton)
              if b.text() == "Region ▾"][0]
    region.click()
    pump(0.05)
    assert region.popup.isVisible()
    assert region.popup.isAncestorOf(ui.btn_apply_area_to_camera)
    region.popup.hide()
    layouts.choose("classic", save=False)
    pump(0.05)
    assert ui.nbk_camera_settings.isVisible()


def test_the_choice_is_kept_beside_the_app_and_comes_back(qapp, pdir,
                                                         monkeypatch):
    monkeypatch.delenv(tl.ENV, raising=False)
    store = pdir / tl.STORE_FILE
    kept = list(sys.path)
    window = _open(qapp, pdir)
    try:
        window._typhon_layouts.choose("columns")
        assert json.loads(store.read_text(encoding="utf-8")) == \
            {"layout": "columns"}
    finally:
        _close(qapp, window, kept)
    kept = list(sys.path)
    window = _open(qapp, pdir)
    try:
        assert window._typhon_layouts.current == "columns"
        assert window._typhon_layouts.combo.currentIndex() == \
            tl.KEYS.index("columns")
    finally:
        _close(qapp, window, kept)
        store.unlink()


def test_typhon_layout_forces_one(monkeypatch, tmp_path):
    (tmp_path / tl.STORE_FILE).write_text('{"layout": "dock"}',
                                          encoding="utf-8")
    setup = tmp_path / "camera_setup.json"
    assert tl.load_choice(setup) == "dock"
    monkeypatch.setenv(tl.ENV, "toolbar")
    assert tl.load_choice(setup) == "toolbar"
    monkeypatch.setenv(tl.ENV, "nonsense")
    assert tl.load_choice(setup) == "dock"
    (tmp_path / tl.STORE_FILE).write_text("not json", encoding="utf-8")
    assert tl.load_choice(setup) == "classic"
    assert tl.load_choice(None) == "classic"


@pytest.mark.parametrize("key", NEW)
def test_it_captures_a_run_in_each_layout(ui, tmp_path, key):
    """Connect, Start and Stop on the simulated frame camera with the
    window in a new layout: the moved buttons still do their work."""
    ui._typhon_layouts.choose(key, save=False)
    pump(0.1)
    p = ui.ports
    ui.btn_scan_for_cameras.click()
    rows = p.cameras.items()
    p.cameras.widget.setCurrentRow(simulated_index(rows, "frame"))
    ui.btn_connect.click()
    assert p.capture_status.get().startswith("Connected")
    slot = frame_camera._RIG.active
    p.capture_folder.set(str(tmp_path))
    ui.btn_start_capture.click()
    assert pump(3.0, until=lambda: slot.session.stats().recorded >= 3)
    ui.btn_stop_capture.click()
    pump(2.0, until=lambda: not slot.session.saving)
    assert len(list(tmp_path.glob("*_frame_*.png"))) >= 3


def _styles(window):
    out = {}
    for name in tl.W.values():
        widget = getattr(window, name, None)
        if isinstance(widget, QWidget):
            out[name] = widget.styleSheet()
            for i, child in enumerate(widget.findChildren(QWidget)):
                out[f"{name}/{i}"] = child.styleSheet()
    return out


@pytest.mark.parametrize("key", tl.DARK_LAYOUTS)
def test_the_dark_look_gives_every_style_back(ui, key):
    before = _styles(ui)
    layouts = ui._typhon_layouts
    layouts.choose(key, save=False)
    pump(0.1)
    assert tl.PAL["dark"]
    assert ui.lbl_live_view.styleSheet() == ""       # the teal one cleared
    assert ui.btn_start_capture.property("tyRec")
    layouts.choose("classic", save=False)
    pump(0.05)
    assert not tl.PAL["dark"]
    assert _styles(ui) == before


def test_layout_e_rail_opens_and_hides_its_inspector(ui):
    layouts = ui._typhon_layouts
    layouts.choose("rail", save=False)
    pump(0.1)
    buttons, inspector, stack = layouts._rail
    assert inspector.isVisible() and stack.currentIndex() == 2   # Region
    assert ui.btn_apply_area_to_camera.isVisible()
    buttons[1].click()                                # Camera settings
    pump(0.05)
    assert ui.nbk_camera_settings.isVisible()
    assert not ui.btn_apply_area_to_camera.isVisible()
    buttons[1].click()                                # again: hidden
    pump(0.05)
    assert not inspector.isVisible()
    assert ui.img_image_canvas.isVisible()


@pytest.mark.parametrize("key", ["film", "rail"])
def test_the_filmstrip_follows_and_moves_the_slider(ui, tmp_path, key):
    from PIL import Image
    for i in range(15):
        Image.new("L", (64, 48), i * 10).save(
            tmp_path / f"run_frame_{i:06d}.png")
    layouts = ui._typhon_layouts
    layouts.choose(key, save=False)
    ui.ports.capture_folder.set(str(tmp_path))
    ui._capture_review.reload()
    pump(0.2)
    film = layouts._film
    assert film is not None
    film.refresh()
    shown = [c for c in film.cells if c.isVisible()]
    assert len(shown) == film.COUNT
    assert pump(5.0, until=lambda: len(film._thumbs) >= 5)
    target = shown[7]
    wanted = target.index
    target.click()
    pump(0.3)
    assert ui.scr_frame.get() == wanted
    # The strip follows: the picked frame is the checked one.
    assert [c.index for c in film.cells if c.isChecked()] == [wanted]
    layouts.choose("classic", save=False)
    assert layouts._film is None


# ======================================================================
# Round 3 (Andy, 16 December 2026): layouts that hold any number of
# plugins — I launcher grid, J Ctrl+K palette, L dock tabs, O chips per
# camera, S card stack, and E / G with pinned plugins and a Plugins tab.
# ======================================================================
from council_qt.widgets import typhon_plugin_hub as hubmod

MORE = ("typhon.plc", "typhon.send_trigger", "typhon.buffer_pick",
        "typhon.homography", "typhon.evk_view", "typhon.event_analysis",
        "typhon.layer_defects", "typhon.cxp_layers", "typhon.evk_layers")
PLUGIN_LAYOUTS = ("rail", "film", "launcher", "palette", "docktabs",
                  "chips", "cards")


@pytest.fixture
def many(ui):
    """The window with most built-in feature plugins switched on (put
    back off after)."""
    strip = ui._plugin_strip
    was = set(strip.shown())
    for pid in MORE:
        strip.switch(pid, True)
    pump(0.1)
    yield ui
    for pid in MORE:
        if pid not in was:
            strip.switch(pid, False)


def _panels_home(strip):
    """Every built plugin window holds its own panel again."""
    return all(win.inner is not None and win.inner.parentWidget() is win
               for win in strip.windows.values())


def test_the_plugin_layouts_are_in_the_dropdown():
    for key in PLUGIN_LAYOUTS:
        assert key in tl.KEYS and key in tl.DARK_LAYOUTS


@pytest.mark.parametrize("key", PLUGIN_LAYOUTS)
def test_plugin_layouts_hide_the_strip_buttons_and_classic_shows_them(
        many, key):
    ui = many
    strip = ui._plugin_strip
    assert strip.buttons and all(b.isVisible() for b in strip.buttons.values())
    host = strip.host
    layouts = ui._typhon_layouts
    layouts.choose(key, save=False)
    pump(0.1)
    assert not any(b.isVisible() for b in strip.buttons.values())
    assert strip.plugins_button.isVisible()          # Plugins… stays
    assert host.show_panel_fn == layouts.hub.open
    layouts.choose("classic", save=False)
    pump(0.1)
    assert all(b.isVisible() for b in strip.buttons.values())
    assert host.show_panel_fn == strip.open
    assert layouts.hub.borrowed() == [] and _panels_home(strip)


def test_kinds_and_fits_for_plugins_typhon_does_not_know():
    class M:
        def __init__(self, **kw):
            self.__dict__.update(kw)
    mine = hubmod.describe("x.a", M(name="Spatter count", builtin=False))
    assert mine.group == "My plugins"
    src = hubmod.describe("x.b", M(name="GPIO", kind="source"))
    assert src.group == "Triggers"
    lens = hubmod.describe("x.c", M(name="Lens fix",
                                    description="Undistort. Lens model"))
    assert lens.group == "Correct"
    ev = hubmod.describe("x.d", M(name="Odd one", needs=("events",)))
    assert ev.group == "Other" and ev.fits == "event"
    assert hubmod.describe("typhon.evk_view", None).fits == "event"
    assert hubmod.matches(lens, "lens fix") and not hubmod.matches(lens, "plc")


def test_the_layout_file_keeps_pins_beside_the_choice(tmp_path):
    setup = tmp_path / "camera_setup.json"
    store = tl._Store(setup)
    store.put("pinned", ["a", "b"])
    tl.save_choice(setup, "launcher")
    doc = json.loads((tmp_path / tl.STORE_FILE).read_text(encoding="utf-8"))
    assert doc == {"pinned": ["a", "b"], "layout": "launcher"}
    assert tl._Store(setup).get("pinned") == ["a", "b"]
    assert tl.load_choice(setup) == "launcher"


def test_layout_i_grid_searches_pins_and_opens(many):
    ui = many
    layouts = ui._typhon_layouts
    layouts.choose("launcher", save=True)
    pump(0.1)
    grid, button = layouts._launcher
    grid.open_at(button)
    pump(0.1)
    every = {t.pid for t in grid.tiles}
    assert set(ui._plugin_strip.shown()) == every
    grid.search.setText("homography")
    pump(0.05)
    assert [t.pid for t in grid.tiles] == ["typhon.homography"]
    grid._star("typhon.homography")                  # pin it
    pump(0.05)
    assert "typhon.homography" in layouts.hub.pinned()
    bar = ui.findChild(QWidget, "tyPinned")
    names = [b.text() for b in bar.findChildren(QPushButton)]
    assert "Basler homography" in names
    store = json.loads((ui._typhon_layouts.setup_path.parent
                        / tl.STORE_FILE).read_text(encoding="utf-8"))
    assert "typhon.homography" in store["pinned"]
    grid._picked("typhon.homography")                # opens its window
    pump(0.1)
    assert ui._plugin_strip.windows["typhon.homography"].isVisible()
    ui._plugin_strip.windows["typhon.homography"].hide()


def test_layout_j_palette_finds_plugins_actions_and_layouts(many):
    ui = many
    layouts = ui._typhon_layouts
    layouts.choose("palette", save=False)
    pump(0.1)
    palette, find, _key = layouts._palette
    palette.open_at(find)
    palette.search.setText("plc")
    pump(0.05)
    assert [c.text for c in palette.shown] == ["PLC trigger (Do-More)"]
    palette.search.setText("region")
    pump(0.05)
    texts = [c.text for c in palette.shown]
    assert "Draw a region" in texts and "Show region" in texts
    palette.search.setText("plc")
    pump(0.05)
    palette.run_current()
    pump(0.1)
    assert ui._plugin_strip.windows["typhon.plc"].isVisible()
    ui._plugin_strip.windows["typhon.plc"].hide()
    assert layouts.store.get("recent")[0] == "PLC trigger (Do-More)"
    palette.search.setText("layout dock tabs")
    pump(0.05)
    palette.run_current()
    pump(0.2)
    assert layouts.current == "docktabs"


def test_layout_l_docks_panels_as_tabs_and_gives_them_back(many):
    ui = many
    strip = ui._plugin_strip
    layouts = ui._typhon_layouts
    layouts.choose("docktabs", save=False)
    pump(0.1)
    dock = layouts._dock
    first = dock.count()
    assert layouts._dock_open("typhon.homography")
    assert dock.count() == first + 1
    panel = strip.windows["typhon.homography"].inner
    assert ui.isAncestorOf(panel) and panel.isVisible()
    assert not strip.windows["typhon.homography"].isVisible()
    # Asked to show (a plugin's own show_panel): the same tab, no new one.
    strip.host.show_panel("typhon.homography")
    assert dock.count() == first + 1
    # Switched off while docked: the tab goes, nothing breaks.
    strip.switch("typhon.homography", False)
    pump(0.1)
    assert layouts._dock_index("typhon.homography") == -1
    strip.switch("typhon.homography", True)
    assert layouts._dock_open("typhon.send_trigger")
    layouts._dock_pop()                       # its own window again
    pump(0.1)
    assert strip.windows["typhon.send_trigger"].isVisible()
    strip.windows["typhon.send_trigger"].hide()
    layouts.choose("classic", save=False)
    pump(0.1)
    assert layouts.hub.borrowed() == [] and _panels_home(strip)


def test_layout_o_chips_follow_the_camera_kind(many):
    ui = many
    layouts = ui._typhon_layouts
    layouts.choose("chips", save=False)
    pump(0.1)

    def chips(row):
        out = []
        for i in range(row.count()):
            w = row.itemAt(i).widget()
            if isinstance(w, QPushButton) and w.objectName() == "tyChip":
                out.append(w.text())
        return out

    cam_row, rig_row = layouts._chip_rows
    assert "EVK4 view" not in chips(cam_row)         # no camera: frames
    assert "Basler homography" in chips(cam_row)
    assert "PLC trigger (Do-More)" in chips(rig_row)
    assert "PLC trigger (Do-More)" not in chips(cam_row)
    layouts.camera_fn = lambda: {"name": "cam2", "label": "Prophesee EVK4",
                                 "kind": "event"}
    layouts._chips_follow()
    pump(0.05)
    assert "EVK4 view" in chips(cam_row)
    assert "Basler homography" not in chips(cam_row)
    # Removing one chip is kept for that kind of camera only.
    layouts.store.put("chips_event", ["typhon.evk_view"])
    layouts._fill_chips()
    assert chips(cam_row) == ["EVK4 view"]


def test_layout_s_cards_add_move_remove_and_show_panels(many):
    ui = many
    strip = ui._plugin_strip
    layouts = ui._typhon_layouts
    layouts.store.put("cards", ["typhon.plc"])
    layouts.choose("cards", save=False)
    pump(0.1)
    folds = layouts._folds
    assert folds.pids() == ["typhon.plc"]
    strip.host.show_panel("typhon.classify")         # becomes a card, open
    pump(0.1)
    assert folds.pids() == ["typhon.plc", "typhon.classify"]
    assert "typhon.classify" in layouts.hub.borrowed()
    folds.move_card("typhon.classify", -1)
    assert layouts.store.get("cards") == ["typhon.classify", "typhon.plc"]
    folds.remove_card("typhon.plc")
    assert folds.pids() == ["typhon.classify"]
    layouts.choose("classic", save=False)
    pump(0.1)
    assert layouts.hub.borrowed() == [] and _panels_home(strip)


def test_layout_g_plugins_tab_filters_and_opens_a_section(many):
    ui = many
    layouts = ui._typhon_layouts
    layouts.choose("film", save=False)
    pump(0.1)
    folds = layouts._folds
    assert set(folds.folds) == set(ui._plugin_strip.shown())
    folds.filter.setText("evk")
    visible = {p for p, f in folds.folds.items() if not f.isHidden()}
    assert visible == {"typhon.evk_view", "typhon.evk_layers"}
    layouts.hub.open("typhon.plc")
    pump(0.1)
    bar, _stack = layouts._inspector
    assert bar.tabText(bar.currentIndex()) == "Plugins"
    assert folds.folds["typhon.plc"].head.isChecked()
    assert "typhon.plc" in layouts.hub.borrowed()
    layouts.choose("classic", save=False)
    pump(0.1)
    assert _panels_home(ui._plugin_strip)


def test_layout_e_pinned_plugin_opens_in_the_inspector(many):
    ui = many
    layouts = ui._typhon_layouts
    layouts.hub.set_pinned(["typhon.plc", "typhon.trigger"])
    layouts.choose("rail", save=False)
    pump(0.1)
    plug_buttons, show_plugin, grid, more = layouts._rail_plugins
    assert list(plug_buttons) == ["typhon.plc", "typhon.trigger"]
    _buttons, inspector, _stack = layouts._rail
    plug_buttons["typhon.plc"].click()
    pump(0.1)
    assert inspector.isVisible() and layouts.hub.borrowed() == ["typhon.plc"]
    plug_buttons["typhon.trigger"].click()           # one at a time
    pump(0.1)
    assert layouts.hub.borrowed() == ["typhon.trigger"]
    plug_buttons["typhon.trigger"].click()           # again: hidden
    pump(0.1)
    assert not inspector.isVisible() and layouts.hub.borrowed() == []
    grid._picked("typhon.send_trigger")            # More: any plugin
    pump(0.1)
    assert layouts.hub.borrowed() == ["typhon.send_trigger"]
    layouts.choose("classic", save=False)
    pump(0.1)
    assert _panels_home(ui._plugin_strip)


# ======================================================================
# The filmstrip (Andy, 17 December 2026): frames deleted outside Typhon,
# a cache of small pictures that deletes itself, and which camera it shows.
# ======================================================================
def _frames(folder, n, start=0):
    from PIL import Image
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(start, start + n):
        Image.new("L", (64, 48), (i * 9) % 255).save(
            folder / f"run_frame_{i:06d}.png")


def test_frames_deleted_outside_typhon_are_dropped(ui, tmp_path):
    _frames(tmp_path, 20)
    layouts = ui._typhon_layouts
    layouts.choose("film", save=False)
    ui.ports.capture_folder.set(str(tmp_path))
    ui._capture_review.reload()
    pump(0.3)
    ui.scr_frame.set(15, notify=True)
    pump(0.3)
    for i in range(10, 20):                  # Explorer deletes the end
        (tmp_path / f"run_frame_{i:06d}.png").unlink()
    reviewer = ui._capture_review
    assert pump(5.0, until=lambda: len(reviewer.files) == 10)
    assert ui.scr_frame.get() == 9           # the nearest left
    film = layouts._film
    pump(0.4)
    shown = [c for c in film.cells if c.isVisible()]
    assert len(shown) == 10
    assert all(Path(c.shown[1]).exists() for c in shown)
    (tmp_path / "run_frame_000003.png").unlink()
    # Before the folder is listed again a gone frame says so.
    film._stats_of = None
    film.refresh()
    assert any(c.text() == "missing" for c in film.cells if c.isVisible()) \
        or pump(3.0, until=lambda: len(reviewer.files) == 9)


def test_the_cache_is_typhons_own_and_deletes_itself(ui, tmp_path):
    pics = tmp_path / "pics"
    other = tmp_path / "other"
    _frames(pics, 12)
    _frames(other, 3)
    layouts = ui._typhon_layouts
    layouts.choose("rail", save=False)
    film = layouts._film
    cache = film.cache_dir / film.CACHE
    assert pics not in cache.parents and cache.parent != pics
    ui.ports.capture_folder.set(str(pics))
    ui._capture_review.reload()
    assert pump(6.0, until=lambda: cache.is_dir() and
                len(list(cache.glob("*.jpg"))) >= 8)
    assert sorted(p.name for p in pics.iterdir()) == \
        [f"run_frame_{i:06d}.png" for i in range(12)]   # untouched
    ui.ports.capture_folder.set(str(other))             # another folder
    ui._capture_review.reload()
    pump(0.4)
    assert pump(4.0, until=lambda: not cache.exists() or
                len(list(cache.glob("*.jpg"))) <= 3)
    assert pump(6.0, until=lambda: cache.is_dir())
    layouts.choose("classic", save=False)               # the strip goes
    pump(0.1)
    assert not cache.exists()


def test_the_strip_picks_a_camera_or_multicam(ui, tmp_path):
    a, b = tmp_path / "cam1", tmp_path / "cam2"
    _frames(a, 6)
    _frames(b, 9)

    class Source:
        def cameras(self):
            return ["cam1", "cam2"]

        def files(self, name):
            from council_qt.widgets.capture_review import list_images
            return list_images(str(a if name == "cam1" else b))

    layouts = ui._typhon_layouts
    layouts.frames_source = Source()
    layouts.choose("film", save=False)
    ui.ports.capture_folder.set(str(a))
    ui._capture_review.reload()
    pump(0.3)
    film = layouts._film
    film.refresh()
    items = [film.which.itemText(i) for i in range(film.which.count())]
    assert items == ["Follow view", "cam1", "cam2", "Multicam"]
    assert sum(h.isVisible() for h in film.row_widgets) == 1
    film.which.setCurrentText("cam2")
    film._changed()
    assert len([c for c in film.cells if c.isVisible()]) == 9
    film.which.setCurrentText("Multicam")
    film._changed()
    assert [h.isVisible() for h in film.row_widgets[:2]] == [True, True]
    assert [film.labels[0].text(), film.labels[1].text()] == ["cam1", "cam2"]
    assert len([c for c in film.rows[1] if c.isVisible()]) == 9
    film.rows[1][7].click()                  # a frame of the second camera
    pump(0.1)
    assert ui.scr_frame.get() == min(7, len(ui._capture_review.files) - 1)
