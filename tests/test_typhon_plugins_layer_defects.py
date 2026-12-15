"""
Layer defects (Andy, 15 December 2026: "a plugin similar to the
classifier model inside of peregrine to annotate defects in print layers
... use napari for the annotations"; "link two basler cameras together to
have the same annotations so I draw on one and it applies to the other"):
typhon.layer_defects.

  * optional: built in, off in a new project, plugin-only;
  * the store: classes, sets, masks named by picture, links;
  * linked cameras: homography files, the plate grid, warps both ways,
    "only this camera" paint;
  * the pixel model: train (no pickle), find defects, results and CSV;
  * the worker process and the plugin's job queue, after-run finding;
  * the napari session (napari's ViewerModel, no window) when napari is
    installed, and the plain words when it is not;
  * the window, offscreen.

Offscreen, in temporary folders.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import typhon_plugin_api as api  # noqa: E402
from council_core import plugin_host as ph  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from council_core import layer_defects as core  # noqa: E402
from council_core import layer_defects_model as model  # noqa: E402
from typhon_plugins.layer_defects.plugin import (  # noqa: E402
    PLUGIN_ID, SOURCE_DATASET, SOURCE_FOLDER, SOURCE_FRAME,
    LayerDefectsPlugin)

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

RUN = "20261215_100000"


# ======================================================================
# Helpers
# ======================================================================
def layer_picture(k: int, shape=(240, 320), seed: int = 1) -> np.ndarray:
    """A powder bed: grey noise, a bright streak (moving with k) and a
    dark blob."""
    rng = np.random.default_rng(seed + k)
    a = rng.normal(100, 8, shape).clip(0, 255)
    a[:, 40 + 20 * k:46 + 20 * k] = 220
    a[120:150, 200:230] = 40
    return a.astype(np.uint8)


def save_png(path: Path, arr: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr).save(path)
    return path


def frames(folder: Path, n: int = 3, run: str = RUN, **kw):
    return [save_png(folder / f"{run}_frame_{k:06d}.png",
                     layer_picture(k, **kw)) for k in range(n)]


def painted(picture_k: int = 0, shape=(240, 320)) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    m[:, 40 + 20 * picture_k:46 + 20 * picture_k] = 3   # streaking
    m[10:60, 150:300] = 1                               # powder
    m[120:150, 200:230] = 8                             # debris
    return m


def homography(build: Path, camera: str, H, width: int, height: int,
               run: str = "", name: str = "") -> Path:
    folder = build / "homography"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name or f"{camera}_homography.json")
    path.write_text(json.dumps({"Homography Matrix": np.asarray(H).tolist(),
                                "image_width": width,
                                "image_height": height}), encoding="utf-8")
    if run:
        index = folder / "index.csv"
        new = not index.exists()
        with open(index, "a", encoding="utf-8", newline="") as handle:
            w = csv.writer(handle)
            if new:
                w.writerow(["run", "camera", "file"])
            w.writerow([run, camera, path.name])
    return path


class Ctx:
    """A stand-in PluginContext: what Layer defects asks of Typhon."""

    def __init__(self, tmp: Path, frame=None, folder=None, datasets=None,
                 cameras=("cam1", "cam2")) -> None:
        self.plugin_id = PLUGIN_ID
        self.tmp = tmp
        self.values = {}
        self.said = []
        self.frame = frame
        self.folder = folder
        self.sets = dict(datasets or {})
        self.cams = cameras
        self.shown = 0

    def settings(self):
        return dict(self.values)

    def save_settings(self, values):
        self.values = dict(values)

    def data_dir(self):
        d = self.tmp / "plugin_data"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def temp_dir(self):
        d = self.tmp / "temp"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def say(self, text):
        self.said.append(text)

    def current_frame(self):
        return self.frame

    def image_folder(self):
        return self.folder

    def datasets(self):
        return list(self.sets)

    def dataset(self, name):
        return api.Dataset(name, tuple(api.DatasetFrame(Path(p))
                                       for p in self.sets[name]))

    def show_panel(self):
        self.shown += 1
        return True

    def cameras(self):
        return {c: SimpleNamespace(kind="frame") for c in self.cams}


def wait_jobs(plugin: LayerDefectsPlugin, timeout: float = 240.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if all(j.done.is_set() for j in plugin.jobs):
            return
        time.sleep(0.1)
    raise AssertionError([j.summary() for j in plugin.jobs])


# ======================================================================
# The plugin as Typhon sees it
# ======================================================================
def test_it_is_an_optional_built_in_feature_with_a_window():
    m = pm.read(ROOT / "typhon_plugins" / "layer_defects", builtin=True)
    assert m.id == PLUGIN_ID and m.kind == "feature" and m.scope == "rig"
    assert {"panel", "datasets", "run_hooks"} <= set(m.contributes)
    assert m.network == "none"
    assert (PLUGIN_ID, "layer_defects") in ph.BUILTIN_PLUGINS
    assert PLUGIN_ID in ph.OPTIONAL_BUILTINS
    assert PLUGIN_ID not in ph.default_plugins()


def test_the_plugin_never_refuses_a_start(tmp_path):
    p = LayerDefectsPlugin()
    p.activate(Ctx(tmp_path))
    assert p.check_start(SimpleNamespace(cameras={})) == ""
    assert p.on_run_started(api.RunInfo("r")) is None


# ======================================================================
# The store
# ======================================================================
def test_the_classes_start_from_peregrines_kinds_and_are_edited(tmp_path):
    st = core.Store(tmp_path)
    names = [c.name for c in st.classes()]
    assert names[:3] == ["Powder", "Part", "Recoater streaking"]
    assert not st.classes()[0].defect and st.classes()[2].defect
    made = st.add_class("Lack of fusion")
    assert made.index == len(names) + 1
    with pytest.raises(core.DefectsError):
        st.add_class("lack of fusion")
    st.rename_class(made.index, "LOF")
    st.set_class(made.index, colour="#123456", defect=False)
    got = {c.index: c for c in st.classes()}[made.index]
    assert (got.name, got.colour, got.defect) == ("LOF", "#123456", False)
    with pytest.raises(core.DefectsError):
        st.add_class("bad/name")


def test_a_removed_class_number_is_not_given_again_while_paint_holds_it(
        tmp_path):
    st = core.Store(tmp_path / "s")
    pic = save_png(tmp_path / "cam1" / "a.png", layer_picture(0))
    m = np.zeros((240, 320), np.uint8)
    last = st.classes()[-1].index
    m[0:5, 0:5] = last
    st.save_mask("main", pic, m)
    assert st.remove_class(last) == 1
    assert st.add_class("New").index == last + 1


def test_masks_are_named_by_picture_and_an_empty_one_is_dropped(tmp_path):
    a = save_png(tmp_path / "x" / "cam1" / "f.png", layer_picture(0))
    b = save_png(tmp_path / "y" / "cam1" / "f.png", layer_picture(1))
    assert core.mask_name(a) != core.mask_name(b)
    assert core.mask_name(a) == core.mask_name(Path(str(a)))
    st = core.Store(tmp_path / "store")
    path = st.save_mask("main", a, painted())
    assert path.exists()
    e = st.entries("main")[core.mask_name(a)]
    assert e["camera"] == "cam1" and set(e["classes"]) == {1, 3, 8}
    assert np.array_equal(st.mask_for("main", a, (240, 320)), painted())
    st.save_mask("main", a, np.zeros((240, 320), np.uint8))
    assert not path.exists() and st.entries("main") == {}
    assert a.read_bytes() and b.read_bytes()        # pictures untouched


def test_links_need_two_cameras(tmp_path):
    st = core.Store(tmp_path)
    with pytest.raises(core.DefectsError):
        st.save_link("solo", ["cam1"])
    st.save_link("Top pair", ["cam1", "cam2", "cam1"])
    assert st.links() == {"Top pair": ["cam1", "cam2"]}
    st.remove_link("Top pair")
    assert st.links() == {}


def test_layers_and_partners(tmp_path):
    build = tmp_path / "build"
    one = frames(build / RUN / "cam1", 3)
    two = frames(build / RUN / "cam2", 2)
    assert core.layer_title(one[1]) == f"run {RUN}, layer 1"
    assert core.partner(one[1], "cam2") == two[1]
    assert core.partner(one[2], "cam2") is None
    assert [p.name for p in core.pictures_in(build / RUN / "cam1")] == \
        [p.name for p in one]


# ======================================================================
# Linked cameras and the plate
# ======================================================================
def test_the_homography_for_this_run_and_size(tmp_path):
    build = tmp_path / "build"
    pic = frames(build / RUN / "cam1", 1)[0]
    with pytest.raises(core.DefectsError, match="homography"):
        core.homography_for(pic, (240, 320))
    H1 = np.diag([0.1, 0.1, 1.0])
    homography(build, "cam1", H1, 320, 240, run="20261214_090000")
    H2 = np.diag([0.2, 0.2, 1.0])
    homography(build, "cam1", H2, 640, 480, run=RUN,
               name="cam1_homography_2.json")
    got = core.homography_for(pic, (240, 320))
    # This run's file, made for 640 x 480 pictures: scaled to 320 x 240.
    assert np.allclose(got, np.diag([0.4, 0.4, 1.0]))


def test_paint_on_the_plate_lands_on_each_camera_in_its_place(tmp_path):
    H1 = np.array([[0.1, 0, 0], [0, 0.1, 0], [0, 0, 1.0]])
    H2 = np.array([[0.1, 0, 5.0], [0, 0.1, 2.0], [0, 0, 1.0]])
    plate = core.plate_for([(H1, (300, 400)), (H2, (300, 400))])
    assert plate.px == pytest.approx(0.1)
    assert (plate.width, plate.height) == (450, 320)
    shared = np.zeros((plate.height, plate.width), np.uint8)
    i0 = int(round((10 - plate.y0) / plate.px))
    j0 = int(round((10 - plate.x0) / plate.px))
    shared[i0:i0 + 20, j0:j0 + 20] = 3          # 10..12 mm on the plate
    m1 = core.to_camera(shared, H1, plate, (300, 400))
    m2 = core.to_camera(shared, H2, plate, (300, 400))
    r1, r2 = np.argwhere(m1 == 3), np.argwhere(m2 == 3)
    assert (r1.min(0).tolist(), r1.max(0).tolist()) == ([100, 100],
                                                        [119, 119])
    assert (r2.min(0).tolist(), r2.max(0).tolist()) == ([80, 50], [99, 69])
    # ... and back: a camera's mask drawn on the plate.
    back = core.to_plate(m2, H2, plate, nearest=True)
    assert np.array_equal(back == 3, shared == 3)


def test_this_camera_only_paint_replaces_or_clears(tmp_path):
    shared = np.zeros((4, 4), np.uint8)
    shared[0, :] = 3
    own = np.zeros((4, 4), np.uint8)
    own[0, 0] = core.NOT_HERE
    own[1, 1] = 5
    out = core.combine(shared, own)
    assert out[0].tolist() == [0, 3, 3, 3] and out[1, 1] == 5
    assert core.combine(shared, None).tolist() == shared.tolist()


def test_linked_layers_name_missing_cameras(tmp_path):
    build = tmp_path / "build"
    one = frames(build / RUN / "cam1", 2)
    frames(build / RUN / "cam2", 1)
    for cam in ("cam1", "cam2"):
        homography(build, cam, np.diag([0.1, 0.1, 1.0]), 320, 240)
    layers = core.linked_layers(one, ["cam1", "cam2"])
    assert [len(l.views) for l in layers] == [2, 1]
    assert layers[1].missing == ["cam2"]


# ======================================================================
# The pixel model
# ======================================================================
def test_train_learns_from_paint_and_finds_defects(tmp_path):
    cam = tmp_path / "build" / RUN / "cam1"
    pics = frames(cam, 3)
    st = core.Store(tmp_path / "store")
    with pytest.raises(core.DefectsError, match="nothing painted"):
        model.train(st, "m", ["main"])
    only = np.zeros((240, 320), np.uint8)
    only[:, 40:46] = 3
    st.save_mask("main", pics[0], only)
    with pytest.raises(core.DefectsError, match="two classes"):
        model.train(st, "m", ["main"])
    st.save_mask("main", pics[0], painted(0))
    done = model.train(st, "m", ["main"])
    assert set(done.samples) == {1, 3, 8} and done.pictures == 1
    with np.load(st.model_dir("m") / "model.npz", allow_pickle=False) as z:
        assert z["X"].shape[1] == len(model.feature_names())
    assert "m" in st.models()
    found = model.find_defects(model.Model(st.model_dir("m")), pics[1:])
    assert found["done"] == 2 and not found["failed"]
    mask_path, colour_path = core.result_paths(pics[2], "m")
    res = core.read_mask(mask_path)
    assert np.bincount(res[:, 81:85].ravel()).argmax() == 3     # streak
    assert np.bincount(res[125:145, 205:225].ravel()).argmax() == 8
    assert np.bincount(res[180:230, 250:310].ravel()).argmax() == 1
    assert colour_path.exists()
    with open(mask_path.parent / core.CSV_NAME, encoding="utf-8") as h:
        rows = list(csv.DictReader(h))
    assert {r["class"] for r in rows} == {"Powder", "Recoater streaking",
                                          "Debris"}
    assert abs(sum(float(r["percent"]) for r in rows
                   if r["picture"] == pics[2].name) - 100.0) < 0.5


def test_half_size_works_and_comes_back_full_size(tmp_path):
    pics = frames(tmp_path / "cam1", 2)
    st = core.Store(tmp_path / "store")
    st.save_mask("main", pics[0], painted(0))
    model.train(st, "half", ["main"], scale=2)
    m = model.Model(st.model_dir("half"))
    out = m.predict(core.read_picture(pics[1]))
    assert out.shape == (240, 320)
    assert np.bincount(out[125:145, 205:225].ravel()).argmax() == 8


# ======================================================================
# The plugin: pictures, the worker, after a run
# ======================================================================
def test_the_pictures_each_source_names(tmp_path):
    pics = frames(tmp_path / "cam1", 3)
    ctx = Ctx(tmp_path, frame=pics[1], folder=tmp_path / "cam1",
              datasets={"picked": [pics[0], pics[2]]})
    p = LayerDefectsPlugin()
    p.activate(ctx)
    assert p.pictures(SOURCE_FRAME) == [pics[1]]
    assert p.pictures(SOURCE_FOLDER) == pics
    assert p.pictures(SOURCE_DATASET + "picked") == [pics[0], pics[2]]
    ctx.frame = None
    with pytest.raises(core.DefectsError):
        p.pictures(SOURCE_FRAME)
    assert SOURCE_DATASET + "picked" in p.sources()


def test_train_and_find_run_in_the_worker_and_after_a_run(tmp_path):
    cam = tmp_path / "build" / RUN / "cam1"
    pics = frames(cam, 3)
    ctx = Ctx(tmp_path, frame=pics[0], folder=cam)
    p = LayerDefectsPlugin()
    p.activate(ctx)
    assert "train a model" in p.find(SOURCE_FOLDER)
    p.store.save_mask("main", pics[0], painted(0))
    p.train("worker model")
    wait_jobs(p)
    assert p.jobs[-1].state == "done", p.jobs[-1].summary()
    assert p.settings["model"] == "worker_model"
    assert ctx.values["model"] == "worker_model"
    p.update_settings({"after_run": True})
    out = p.on_run_finished(api.RunInfo(RUN, folders={"cam1": cam}))
    assert out == {"queued": 3, "model": "worker_model"}
    wait_jobs(p)
    assert p.jobs[-1].state == "done", p.jobs[-1].summary()
    for pic in pics:
        assert core.result_paths(pic, "worker_model")[0].exists()
    assert "defects found on 3" in p.status()["lines"][-1]


def test_a_failing_job_says_why(tmp_path):
    pics = frames(tmp_path / "cam1", 1)
    p = LayerDefectsPlugin()
    p.activate(Ctx(tmp_path, frame=pics[0]))
    p.train("empty")                     # nothing painted
    wait_jobs(p)
    assert p.jobs[-1].state == "failed"
    assert "nothing painted" in p.jobs[-1].summary()


def test_a_dataset_sent_to_it_opens_its_window(tmp_path):
    pics = frames(tmp_path / "cam1", 2)
    ctx = Ctx(tmp_path, datasets={"bed": pics})
    p = LayerDefectsPlugin()
    p.activate(ctx)
    p.panel_widget = SimpleNamespace(used=[], use_source=lambda s: p.
                                     panel_widget.used.append(s))
    said = p.take_dataset(ctx.dataset("bed"))
    assert "'bed' is in Layer defects: 2" in said
    assert p.panel_widget.used == [SOURCE_DATASET + "bed"]


def test_napari_missing_is_said_plainly(tmp_path):
    try:
        import napari  # noqa: F401
        pytest.skip("napari is installed here")
    except ImportError:
        pass
    pics = frames(tmp_path / "cam1", 1)
    p = LayerDefectsPlugin()
    p.activate(Ctx(tmp_path, frame=pics[0]))
    p.annotate(SOURCE_FRAME)
    assert p.napari.done.wait(120)
    assert p.napari.state == "failed"
    assert "napari is not installed" in p.napari.summary()


# ======================================================================
# The napari session (no window: napari's ViewerModel)
# ======================================================================
@pytest.fixture
def viewer_model():
    napari = pytest.importorskip("napari")
    from napari.components import ViewerModel
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    return lambda: ViewerModel()


def test_the_linked_session_saves_each_camera_in_its_own_pixels(
        tmp_path, viewer_model):
    from council_core.layer_defects_napari import Annotator

    build = tmp_path / "build"
    H = {"cam1": np.array([[0.1, 0, 0], [0, 0.1, 0], [0, 0, 1.0]]),
         "cam2": np.array([[0.1, 0, 5.0], [0, 0.1, 2.0], [0, 0, 1.0]])}
    pics = {}
    for cam, h in H.items():
        homography(build, cam, h, 400, 300)
        pics[cam] = save_png(build / RUN / cam / f"{RUN}_frame_000001.png",
                             np.full((300, 400), 90, np.uint8))
    job = {"root": str(ROOT), "store": str(tmp_path / "store"),
           "set": "main", "mode": "linked", "link": "pair",
           "classes": [c.as_dict() for c in core.default_classes()],
           "pictures": [str(pics["cam1"])], "cameras": ["cam1", "cam2"]}
    a = Annotator(viewer_model(), job)
    a.make_widget()
    assert "cam1, cam2 on the plate" in a.show(0)
    lab = np.asarray(a.labels.data).copy()
    i0 = int(round((10 - a.plate.y0) / a.plate.px))
    j0 = int(round((10 - a.plate.x0) / a.plate.px))
    lab[i0:i0 + 20, j0:j0 + 20] = 3
    a.labels.data = lab
    own = np.zeros_like(lab)
    own[i0:i0 + 10, j0:j0 + 20] = core.NOT_HERE
    a.own_layers["cam2"].data = own
    assert a.changed()
    assert "for cam1, cam2" in a.save()
    st = core.Store(tmp_path / "store")
    m1 = st.mask_for("main", pics["cam1"])
    m2 = st.mask_for("main", pics["cam2"])
    assert np.argwhere(m1 == 3).min(0).tolist() == [100, 100]
    assert np.argwhere(m2 == 3).min(0).tolist() == [90, 50]   # half cleared
    assert st.entries("main")[core.mask_name(pics["cam2"])]["linked"] == \
        "pair"
    a.show(0)                            # read back from the saved masks
    assert (np.asarray(a.labels.data) == 3).sum() == 400


def test_the_single_session_starts_from_results_and_saves(tmp_path,
                                                          viewer_model):
    from council_core.layer_defects_napari import Annotator

    pics = frames(tmp_path / "cam1", 2)
    start = tmp_path / "start.png"
    core.write_mask(start, painted(1))
    job = {"root": str(ROOT), "store": str(tmp_path / "store"),
           "set": "main", "mode": "single",
           "items": [{"picture": str(pics[0])},
                     {"picture": str(pics[1]), "start": str(start)}]}
    a = Annotator(viewer_model(), job)
    a.make_widget()
    a.show(0)
    lab = np.asarray(a.labels.data).copy()
    lab[0:5, 0:5] = 2
    a.labels.data = lab
    assert "from Find defects" in a.step(+1)       # saves the first
    st = core.Store(tmp_path / "store")
    assert (st.mask_for("main", pics[0]) == 2).sum() == 25
    a.save()
    assert np.array_equal(st.mask_for("main", pics[1]), painted(1))


# ======================================================================
# The window
# ======================================================================
def test_the_window_edits_classes_links_and_settings(tmp_path):
    from PySide6.QtWidgets import QApplication

    from typhon_plugins.layer_defects.panel import LayerDefectsPanel

    app = QApplication.instance() or QApplication([])
    pics = frames(tmp_path / "cam1", 1)
    ctx = Ctx(tmp_path, frame=pics[0], folder=tmp_path / "cam1")
    p = LayerDefectsPlugin()
    p.activate(ctx)
    w = p.panel()
    assert isinstance(w, LayerDefectsPanel)
    assert w.class_table.rowCount() == len(core.DEFAULT_CLASSES)
    assert w.link_cams.text() == "cam1, cam2"
    w.new_class.setText("Lack of fusion")
    w.add_class_button.click()
    assert p.store.classes()[-1].name == "Lack of fusion"
    w.link_name.setText("Top pair")
    w.save_link_button.click()
    assert p.store.links() == {"Top pair": ["cam1", "cam2"]}
    assert w.link_box.currentData() == "Top pair"
    w.after_run.setChecked(True)
    assert ctx.values["after_run"] is True
    w.scale_box.setCurrentIndex(1)
    assert ctx.values["scale"] == 2
    w.find_button.click()
    assert "train a model" in w.status_label.text()
    w.close_down()
    app.processEvents()


def test_export_app_carries_its_code_and_programs(tmp_path):
    from council_core import app_export as ae

    (tmp_path / "app.py").write_text(
        "from council_core import plugin_host\n"
        "from typhon_plugin_api import builtin\n", encoding="utf-8")
    found = ae.council_modules(tmp_path)
    for name in ("typhon_plugins.layer_defects.plugin",
                 "typhon_plugins.layer_defects.panel",
                 "council_core.layer_defects",
                 "council_core.layer_defects_model",
                 "council_core.layer_defects_worker",
                 "council_core.layer_defects_napari",
                 "council_core.child_proc"):
        assert name in found, name
