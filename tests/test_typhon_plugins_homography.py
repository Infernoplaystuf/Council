"""
The Basler homography plugin (typhon_plugins/homography/, Andy, 14
December 2026): the dot grid found and fitted (council_core/homography.py),
the matrix for other pictures of the camera, the build's homography files,
the frame tap (frames handed back unchanged), the display-only view stage
(live_display), and end to end in Typhon (plugins) with the simulated
camera: the corrected picture in the window and the main view, the raw
pictures saved, the homography kept with the build.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import typhon_plugin_api as api  # noqa: E402
from council_core import homography as hg  # noqa: E402
from council_core import live_display  # noqa: E402
from council_core import plugin_host as ph  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from typhon_plugins.homography import tap  # noqa: E402
from typhon_plugins.homography.plugin import (  # noqa: E402
    HomographyPlugin, wait_for)

PID = "typhon.homography"
ROWS, COLS, SPACING = 7, 9, 5.0
PX_PER_MM = 20


def dot_target(rows=ROWS, cols=COLS, spacing=SPACING, k=PX_PER_MM,
               dark=True):
    """A flat target (k px per mm, one spacing of margin) and its
    canvas-pixel -> mm matrix."""
    w = int((cols + 1) * spacing * k)
    h = int((rows + 1) * spacing * k)
    ground, dot = (230, 30) if dark else (25, 220)
    canvas = np.full((h, w), ground, np.uint8)
    for r in range(rows):
        for c in range(cols):
            cv2.circle(canvas, (int((c + 1) * spacing * k),
                                int((r + 1) * spacing * k)),
                       int(1.2 * k), dot, -1, lineType=cv2.LINE_AA)
    to_mm = np.array([[1 / k, 0, -spacing], [0, 1 / k, -spacing], [0, 0, 1]])
    return canvas, to_mm, ground


def photographed(size=(4000, 3000), dark=True):
    """The target seen at an angle: the picture and its TRUE pixels -> mm."""
    canvas, to_mm, ground = dot_target(dark=dark)
    h, w = canvas.shape
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    dst = np.float32([[300, 200], [3700, 420], [3500, 2800], [150, 2500]])
    dst *= np.float32([size[0] / 4000.0, size[1] / 3000.0])
    P = cv2.getPerspectiveTransform(src, dst)
    image = cv2.warpPerspective(canvas, P, size, borderValue=ground)
    truth = to_mm @ np.linalg.inv(P)
    return image, truth / truth[2, 2]


def mm(H, x, y):
    return cv2.perspectiveTransform(np.array([[[x, y]]], float), H)[0, 0]


# ======================================================================
# Finding and fitting
# ======================================================================
@pytest.mark.parametrize("dark", [True, False])
def test_the_grid_is_found_and_the_fit_is_true(dark):
    image, truth = photographed(dark=dark)
    grid = hg.find_grid(image, ROWS, COLS)
    assert grid.shape == (ROWS, COLS, 2)
    # (0, 0) is the top-left dot, columns run right, rows down
    assert grid[0, 0, 0] < grid[0, -1, 0] and grid[0, 0, 1] < grid[-1, 0, 1]
    result = hg.fit(grid, SPACING)
    assert result["rms"] < 0.01 and result["points"] == ROWS * COLS
    for x, y in ((500, 400), (2000, 1500), (3300, 2400)):
        assert np.allclose(mm(result["H"], x, y), mm(truth, x, y),
                           atol=0.02)


def test_a_10_bit_frame_is_found_too():
    image, _truth = photographed()
    ten = image.astype(np.uint16) << 2
    grid = hg.find_grid(ten, ROWS, COLS, fmt="Mono10")
    assert np.allclose(grid, hg.find_grid(image, ROWS, COLS), atol=0.05)


def test_wrong_rows_and_columns_are_said():
    image, _truth = photographed()
    with pytest.raises(ValueError, match="more dots past"):
        hg.find_grid(image, 5, 5)


def test_four_clicked_corners_find_the_rest():
    image, truth = photographed()
    found = hg.find_grid(image, ROWS, COLS)
    clicks = [found[0, 0] + 4, found[0, -1] - 3, found[-1, -1] + 3,
              found[-1, 0] - 4]
    grid = hg.grid_from_corners(image, clicks, ROWS, COLS)
    assert np.isfinite(grid).all()
    assert np.allclose(grid, found, atol=0.05)
    assert hg.fit(grid, SPACING)["rms"] < 0.01


def test_a_bad_spacing_is_refused():
    image, _truth = photographed()
    grid = hg.find_grid(image, ROWS, COLS)
    with pytest.raises(ValueError, match="spacing"):
        hg.fit(grid, 0)


# ======================================================================
# Pixels: the live frame, the sensor, the saved picture
# ======================================================================
def test_a_saved_picture_gets_its_own_matrix():
    image, truth = photographed()
    result = hg.fit(hg.find_grid(image, ROWS, COLS), SPACING)
    live = hg.Geometry(area_x=100, area_y=50)
    rec = hg.record(result, width=4000, height=3000, geometry=live)
    sensor = np.asarray(rec["Sensor Homography Matrix"])
    # sensor pixel (x + 100, y + 50) is live pixel (x, y)
    assert np.allclose(mm(sensor, 1100, 1050), mm(result["H"], 1000, 1000))
    # Typhon's Downsample 2: saved pixel (x, y) covers live (2x .. 2x+1)
    half = hg.for_picture(sensor, hg.Geometry(100, 50, 1, 2))
    assert np.allclose(mm(half, 500, 500), mm(result["H"], 1000.5, 1000.5))
    # the camera binning 2 (camera pixels, its area in binned pixels)
    binned = hg.for_picture(sensor, hg.geometry_of_run((50, 25, 0, 0), 2,
                                                       api.CAMERA_DOWNSAMPLE))
    assert np.allclose(mm(binned, 500, 500), mm(result["H"], 1000.5, 1000.5))


def test_the_frame_geometry_reads_the_meta():
    g = hg.geometry_of_frame({"aoi": (8, 4, 100, 100), "downsample": 2,
                              "downsample_method": api.TYPHON_DOWNSAMPLE})
    assert g == hg.Geometry(8.0, 4.0, 1, 1), "a live frame is full size"
    g = hg.geometry_of_frame({"aoi": (8, 4, 100, 100), "downsample": 2,
                              "downsample_method": api.CAMERA_DOWNSAMPLE})
    assert g == hg.Geometry(8.0, 4.0, 2, 1)


def test_the_record_is_read_by_the_event_analysis_too(tmp_path):
    ea = pytest.importorskip("council_core.event_analysis")
    image, _truth = photographed()
    grid = hg.find_grid(image, ROWS, COLS)
    rec = hg.record(hg.fit(grid, SPACING), width=4000, height=3000,
                    geometry=hg.Geometry(), camera="cam1", grid=grid)
    path = hg.save(tmp_path / "cal.json", rec)
    data, H = ea.load_calibration(str(path))
    assert data["target"] == "dot_grid" and H.shape == (3, 3)
    assert len(data["observations"]) == ROWS * COLS
    again = hg.save(tmp_path / "cal.json", rec)
    assert again.name == "cal_2.json", "never written over"


# ======================================================================
# The build
# ======================================================================
def calibration():
    image, _truth = photographed()
    grid = hg.find_grid(image, ROWS, COLS)
    return hg.record(hg.fit(grid, SPACING), width=4000, height=3000,
                     geometry=hg.Geometry(), camera="cam1", grid=grid)


def test_the_build_is_the_folder_above_the_camera_folders(tmp_path):
    assert hg.build_folder([tmp_path / "b" / "run1" / "cam1",
                            tmp_path / "b" / "run1" / "cam2"]) == \
        tmp_path / "b" / "run1"
    assert hg.build_folder([tmp_path / "b"]) == tmp_path / "b"
    assert hg.build_folder([]) is None


def test_the_build_keeps_one_file_per_matrix_and_says_which_run_used_it(
        tmp_path):
    cal = calibration()
    saved = hg.Geometry(0, 0, 1, 2)
    first = hg.record_for_build(tmp_path, "cam1", cal, saved, run="r1",
                                width=2000, height=1500)
    again = hg.record_for_build(tmp_path, "cam1", cal, saved, run="r2",
                                width=2000, height=1500)
    assert first == again == tmp_path / "homography" / "cam1_homography.json"
    data = hg.load(first)
    H = np.asarray(data["Homography Matrix"])
    raw = np.asarray(cal["Homography Matrix"])
    assert np.allclose(mm(H, 500, 500), mm(raw, 1000.5, 1000.5))
    assert data["image_width"] == 2000 and \
        data["calibration_picture"]["image_width"] == 4000
    # a full-size run: another matrix, a new file, the old one kept
    full = hg.record_for_build(tmp_path, "cam1", cal, hg.Geometry(),
                               run="r3", width=4000, height=3000)
    assert full.name == "cam1_homography_2.json" and first.exists()
    rows = hg.build_index(tmp_path)
    assert [(r["run"], r["file"]) for r in rows] == [
        ("r1", "cam1_homography.json"), ("r2", "cam1_homography.json"),
        ("r3", "cam1_homography_2.json")]
    assert hg.newest_for(tmp_path, "cam1") == full


# ======================================================================
# Warping, and the batch command for Dream3D
# ======================================================================
def test_the_corrected_picture_is_square_on():
    image, _truth = photographed()
    result = hg.fit(hg.find_grid(image, ROWS, COLS), SPACING)
    grid = hg.output_grid(result["H"], 4000, 3000, pixel_mm=0.05,
                          region=(-5, -5, 45, 35))
    fixed = hg.warp(image, result["H"], grid)
    # every dot centre lands where its mm say, within a pixel
    found = hg.find_grid(fixed, ROWS, COLS)
    want = np.dstack(np.meshgrid(np.arange(COLS) * SPACING,
                                 np.arange(ROWS) * SPACING))
    got = found * grid.pixel_mm + np.array([grid.x0, grid.y0])
    assert np.abs(got - want).max() < 0.05


def test_the_view_picture_is_small_whatever_the_frame():
    image, _truth = photographed()
    result = hg.fit(hg.find_grid(image, ROWS, COLS), SPACING)
    picture, grid = hg.view_picture(image, result["H"], side=600)
    assert picture.dtype == np.uint8 and max(picture.shape) <= 601


def test_the_batch_command_corrects_copies_and_leaves_the_raw(tmp_path):
    image, _truth = photographed(size=(2000, 1500))
    cam = tmp_path / "build" / "cam1"
    cam.mkdir(parents=True)
    for i in range(2):
        cv2.imwrite(str(cam / f"run_frame_{i:06d}.png"), image)
    before = sorted((p.name, p.read_bytes()) for p in cam.iterdir())
    grid = hg.find_grid(image, ROWS, COLS)
    rec = hg.record(hg.fit(grid, SPACING), width=2000, height=1500,
                    geometry=hg.Geometry(), camera="cam1")
    hg.record_for_build(tmp_path / "build", "cam1", rec, hg.Geometry(),
                        run="run", width=2000, height=1500)
    assert hg.main([str(cam), "--pixel-mm", "0.1"]) == 0
    out = tmp_path / "build" / "cam1_corrected"
    assert sorted(p.name for p in out.iterdir()) == [
        "grid.json", "run_frame_000000.tif", "run_frame_000001.tif"]
    info = json.loads((out / "grid.json").read_text())
    assert info["dream3d"]["spacing"] == [0.1, 0.1, 1.0]
    assert sorted((p.name, p.read_bytes()) for p in cam.iterdir()) == before


def test_a_picture_of_another_size_is_refused(tmp_path):
    image, _truth = photographed(size=(2000, 1500))
    cam = tmp_path / "cam1"
    cam.mkdir()
    cv2.imwrite(str(cam / "a.png"), image[:1000])
    grid = hg.find_grid(image, ROWS, COLS)
    rec = hg.record(hg.fit(grid, SPACING), width=2000, height=1500,
                    geometry=hg.Geometry())
    with pytest.raises(ValueError, match="made for 2000 x 1500"):
        hg.apply_to_folder(cam, rec)


# ======================================================================
# The frame tap and the view stage
# ======================================================================
class Dev:
    def __init__(self, image):
        self.info = SimpleNamespace(backend="sim", key="k1", label="Sim")
        self.image = image

    def read(self, timeout_ms=1000):
        return SimpleNamespace(image=self.image, meta={"aoi": (0, 0, 4, 3)})


def test_the_tap_hands_back_the_very_frame():
    image = np.zeros((3, 4), np.uint8)
    dev = Dev(image)
    t = tap.attach(dev)
    assert tap.attach(dev) is t, "never wrapped twice"
    got = []
    t.listener = got.append
    frame = dev.read()
    assert frame.image is image and got == [frame]
    assert tap.tap_of(image) is t and tap.tap_of(np.zeros(1)) is None


def test_a_listener_that_raises_never_costs_a_frame():
    dev = Dev(np.zeros((3, 4), np.uint8))
    t = tap.attach(dev)

    def boom(frame):
        raise RuntimeError("no")
    t.listener = boom
    assert dev.read() is not None and "no" in t.failed


def test_the_view_stage_changes_only_what_is_shown():
    image = np.zeros((4, 4), np.uint8)
    shown = np.full((2, 2), 9, np.uint8)
    prep = live_display.DisplayPrep()

    def stage(img, meta):
        return shown if img is image else None
    live_display.add_view_stage(stage)
    try:
        assert prep(image) is shown
        other = np.ones((4, 4), np.uint8)
        assert prep(other) is other

        def boom(img, meta):
            raise RuntimeError("no")
        live_display.add_view_stage(boom)
        assert live_display.view_stage(other) is other
        live_display.remove_view_stage(boom)
    finally:
        live_display.remove_view_stage(stage)
    assert prep(image) is image
    assert not image.any(), "the frame itself is never changed"


# ======================================================================
# The plugin
# ======================================================================
def test_it_is_an_optional_built_in_with_a_window_and_run_hooks():
    m = pm.read(ROOT / "typhon_plugins" / "homography", builtin=True)
    assert m.kind == "feature" and m.contributes == ("panel", "run_hooks")
    assert (PID, "homography") in ph.BUILTIN_PLUGINS
    assert PID in ph.OPTIONAL_BUILTINS


def test_the_run_hooks_write_the_build_file(tmp_path):
    plugin = HomographyPlugin()
    plugin.corrector("cam1").set_calibration(calibration())
    plan = api.RunPlan(base="r1", cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame",
                              area=(0, 0, 4000, 3000), downsample=2,
                              downsample_method=api.TYPHON_DOWNSAMPLE),
        "cam2": api.RunCamera(name="cam2", kind="event")})
    assert plugin.check_start(plan) == ""
    build = tmp_path / "build"
    run = api.RunInfo(run="r1", folders={"cam1": build / "r1" / "cam1",
                                         "cam2": build / "r1" / "cam2"})
    plugin.on_run_started(run)
    block = plugin.on_run_finished(run)
    assert block["files"] == {"cam1": str(Path("homography") /
                                          "cam1_homography.json")}
    data = hg.load(build / "r1" / "homography" / "cam1_homography.json")
    assert data["image_width"] == 2000 and data["picture_geometry"][
        "reduce"] == 2
    assert plugin.on_run_finished(run) is None, "said once"


def test_find_in_a_saved_picture_then_use(tmp_path):
    image, truth = photographed(size=(2000, 1500))
    path = tmp_path / "grid.png"
    cv2.imwrite(str(path), image)
    plugin = HomographyPlugin()
    plugin.values.update(rows=ROWS, cols=COLS, spacing_mm=SPACING)
    assert plugin.find_picture("cam1", str(path))
    wait_for(plugin)
    assert plugin.job_error == ""
    data = plugin.job_result
    assert data["rms_error_mm"] < 0.01
    assert np.allclose(mm(np.asarray(data["Homography Matrix"]), 700, 600),
                       mm(truth, 700, 600), atol=0.03)


# ======================================================================
# End to end: Typhon (plugins), the simulated camera
# ======================================================================
from tests.test_typhon_plugins_classify_panel import (  # noqa: E402,F401
    built, pump, qapp, ui)


def known_calibration(width, height):
    """A made-up homography for the simulated camera's picture (a slight
    tilt), as a record the plugin can use."""
    H = np.array([[0.02, 0.001, -1.0], [0.0005, 0.021, -2.0],
                  [1e-6, 2e-6, 1.0]])
    result = {"H": H, "rows": ROWS, "cols": COLS, "spacing": SPACING,
              "rms": 0.001, "max_error": 0.002, "points": ROWS * COLS,
              "inliers": ROWS * COLS}
    return hg.record(result, width=width, height=height,
                     geometry=hg.Geometry(), camera="cam1")


def test_the_window_and_main_view_show_corrected_and_the_run_saves_raw(
        ui, monkeypatch, tmp_path):
    import frame_camera
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    assert PID not in strip.buttons, "off in a new project"
    strip.switch(PID, True)
    try:
        rows = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows, "frame"))
        strip.buttons[PID].click()
        panel = strip.windows[PID].inner
        plugin = panel.plugin
        assert pump(5.0, until=lambda: panel.camera.count() >= 1)
        camera = panel.chosen()
        t = plugin.tap_for(camera)
        assert t is not None, "the simulated camera was tapped at open"
        assert pump(10.0, until=lambda: plugin.corrector(camera).last_frame
                    is not None), "the window sees live frames"
        frame = plugin.corrector(camera).last_frame
        h, w = frame.image.shape[:2]
        plugin.use(camera, known_calibration(w, h))
        c = plugin.corrector(camera)
        assert pump(10.0, until=lambda: c.picture is not None), c.failed
        assert panel.status.text().startswith("Using:") or pump(
            1.0, until=lambda: panel.status.text() != "")
        # the main view: off until ticked, then the corrected picture
        newest = c.last_frame
        assert live_display.view_stage(newest.image, newest.meta) is \
            newest.image
        panel.main_view.setChecked(True)
        assert plugin.values["main_view"] is True
        assert pump(5.0, until=lambda: live_display.view_stage(
            c.last_frame.image, c.last_frame.meta) is c.picture)
        # a run saves the camera's own pictures and keeps the homography
        folder = tmp_path / "frames"
        frame_camera.start(str(folder))
        session = frame_camera._LIVE.session
        assert pump(10.0, until=lambda: session.stats().recorded >= 3)
        frame_camera.stop()
        assert pump(10.0, until=lambda: any(folder.glob("*_run_end.json")))
        pngs = sorted(folder.glob("*.png"))
        assert pngs
        saved = cv2.imread(str(pngs[0]), cv2.IMREAD_UNCHANGED)
        assert saved.shape[:2] == (h, w), "raw, not the corrected picture"
        kept = folder / "homography" / f"{camera}_homography.json"
        assert kept.is_file(), sorted(p.name for p in folder.iterdir())
        end = json.loads(next(folder.glob("*_run_end.json")).read_text())
        block = end["plugins"][PID]
        assert block["files"][camera].endswith(f"{camera}_homography.json")
        panel.main_view.setChecked(False)
    finally:
        frame_camera.disconnect()
        strip.switch(PID, False)
    assert PID not in strip.buttons


# ======================================================================
# The DREAM3D-NX filter's warp (tools/dream3d/TyphonHomography): the same
# picture as council_core.homography's, with or without OpenCV. Its
# simplnx side is checked in DREAM3D-NX's own Python (docs say how); here
# simplnx is a stand-in when it is not installed.
# ======================================================================
@pytest.fixture
def nx_filter(monkeypatch):
    import importlib.util
    import types

    if importlib.util.find_spec("simplnx") is None:
        monkeypatch.setitem(sys.modules, "simplnx",
                            types.ModuleType("simplnx"))
    path = ROOT / "tools" / "dream3d" / "TyphonHomography" / \
        "ApplyHomography.py"
    spec = importlib.util.spec_from_file_location("_typhon_nx_filter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("with_cv2", [True, False])
def test_the_dream3d_filter_warps_as_typhon_does(nx_filter, monkeypatch,
                                                  tmp_path, with_cv2):
    if not with_cv2:
        monkeypatch.setattr(nx_filter, "cv2", None)
    image, _truth = photographed(size=(1000, 750))
    result = hg.fit(hg.find_grid(image, ROWS, COLS), SPACING)
    H = result["H"]
    x0, y0, px, cols, rows = nx_filter.output_grid(H, 1000, 750, 0.1)
    ours = hg.output_grid(H, 1000, 750, pixel_mm=0.1)
    assert (x0, y0, px, cols, rows) == pytest.approx(
        (ours.x0, ours.y0, ours.pixel_mm, ours.width, ours.height))
    theirs = nx_filter.warp_plane(image, H, (x0, y0, px, cols, rows), False)
    want = hg.warp(image, H, ours)
    assert theirs.shape == want.shape and theirs.dtype == want.dtype
    diff = np.abs(theirs.astype(int) - want.astype(int))
    assert np.percentile(diff, 99) <= 2, "bilinear alike"
    data = hg.record(result, width=1000, height=750, geometry=hg.Geometry())
    H2, _ = nx_filter.load_homography(str(hg.save(tmp_path / "h.json",
                                                  data)))
    assert np.allclose(H2, H / H[2, 2])
