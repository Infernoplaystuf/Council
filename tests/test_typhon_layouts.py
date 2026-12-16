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


def test_layout_g_filmstrip_follows_and_moves_the_slider(ui, tmp_path):
    from PIL import Image
    for i in range(15):
        Image.new("L", (64, 48), i * 10).save(
            tmp_path / f"run_frame_{i:06d}.png")
    layouts = ui._typhon_layouts
    layouts.choose("film", save=False)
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
