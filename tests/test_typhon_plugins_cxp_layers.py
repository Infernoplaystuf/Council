"""
The CXP pulse layers plugin (typhon_plugins/cxp_layers/, Andy, 16 December
2026, from his script cxp_db15_io_exemplar.py): the frame grabber set as the
script set it and put back, its pulse count toggling start / stop with the
cooldown, frames of an open layer saved into LayerNNNN at most N a second,
layers.csv, nothing written over; and end to end in Typhon (plugins) with
the simulated camera and Pulse now.
"""
from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import plugin_host as ph  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from typhon_plugins.buffer_pick import core as files  # noqa: E402
from typhon_plugins.cxp_layers import core  # noqa: E402
from typhon_plugins.cxp_layers.plugin import CxpLayersPlugin  # noqa: E402
from typhon_plugins.homography import tap  # noqa: E402

PID = "typhon.cxp_layers"


# ======================================================================
# A pretend CXP grabber (the camera's TL node map) and Basler device
# ======================================================================
class Node:
    def __init__(self, value, symbolics=()):
        self.value = value
        self.Symbolics = tuple(symbolics)
        self.refuse = False

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        if self.refuse:
            raise RuntimeError("access denied")
        if self.Symbolics and value not in self.Symbolics:
            raise RuntimeError(f"{value} is not an entry")
        self.value = value

    def ToString(self):
        return str(self.value)


INPUTS = ("TriggerInSourceNone", "TriggerInSourceFrontGPI0",
          "TriggerInSourceFrontGPI2")


class Grabber:
    def __init__(self):
        self.nodes = {
            "TriggerInStatisticsSource": Node("TriggerInSourceNone", INPUTS),
            "TriggerInSource": Node("TriggerInSourceNone", INPUTS),
            "AreaTriggerMode": Node("Immediate", ("Immediate", "External")),
            "TriggerState": Node("Off", ("Off", "Active")),
            "TriggerInDebounce": Node(1.0),
            "TriggerInStatisticsPulseCount": Node(7),
        }

    def GetNode(self, name):
        return self.nodes.get(name)

    def pulse(self, n=1):
        self.nodes["TriggerInStatisticsPulseCount"].value += n


class Cam:
    def __init__(self, grabber):
        self.grabber = grabber

    def GetTLNodeMap(self):
        return self.grabber


class Dev:
    def __init__(self, info, grabber=None, shape=(6, 8), dtype=np.uint16):
        self.info = info
        self._cam = Cam(grabber) if grabber is not None else None
        self.image = np.arange(np.prod(shape), dtype=dtype).reshape(shape)
        self.n = 0

    def read(self, timeout_ms=1000):
        self.n += 1
        return SimpleNamespace(image=self.image, index=self.n, meta={})


class Ctx:
    def __init__(self, handles):
        self.handles = handles
        self.saved = {}

    def settings(self):
        return dict(self.saved)

    def save_settings(self, values):
        self.saved.update(values)

    def cameras(self):
        return self.handles


def wait_for(fn, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return True
        time.sleep(0.01)
    return fn()


@pytest.fixture
def rig(tmp_path):
    info = SimpleNamespace(backend="basler", key="boA9344-1", label="boA")
    grabber = Grabber()
    dev = Dev(info, grabber)
    tap.attach(dev)
    ctx = Ctx({"cam1": SimpleNamespace(connected=True, info=info)})
    plugin = CxpLayersPlugin()
    plugin.activate(ctx)
    plugin.set_values({"folder": str(tmp_path / "out"), "max_fps": 0.0,
                       "cooldown_s": 0.0})
    yield SimpleNamespace(plugin=plugin, grabber=grabber, dev=dev,
                          root=tmp_path / "out", ctx=ctx)
    plugin.deactivate()


# ======================================================================
# The parts
# ======================================================================
def test_it_is_an_optional_built_in_with_a_window():
    m = pm.read(ROOT / "typhon_plugins" / "cxp_layers", builtin=True)
    assert m.kind == "feature" and m.contributes == ("panel",)
    assert (PID, "cxp_layers") in ph.BUILTIN_PLUGINS
    assert PID in ph.OPTIONAL_BUILTINS


def test_bad_settings_fall_back_to_the_scripts():
    v = core.clean({"debounce_ms": "x", "cooldown_s": -3, "format": "jpg",
                    "input": "  ", "max_fps": float("nan")})
    assert v["debounce_ms"] == 200.0 and v["cooldown_s"] == 0.0
    assert v["format"] == "png" and v["input"] == core.DEFAULT_INPUT
    assert v["max_fps"] == 1.0


def test_the_grabber_is_set_as_the_script_set_it_and_put_back():
    g = Grabber()
    grabber = core.Grabber(g)
    assert grabber.inputs() == INPUTS
    lines = grabber.configure("TriggerInSourceFrontGPI2", 200.0)
    assert g.nodes["TriggerInSource"].value == "TriggerInSourceFrontGPI2"
    assert g.nodes["TriggerInStatisticsSource"].value == \
        "TriggerInSourceFrontGPI2"
    assert g.nodes["AreaTriggerMode"].value == "External"
    assert g.nodes["TriggerState"].value == "Active"
    assert g.nodes["TriggerInDebounce"].value == 200.0
    assert any("TriggerInDebounce -> 200.0" in line for line in lines)
    assert grabber.count() == 7
    grabber.restore()
    assert g.nodes["TriggerInSource"].value == "TriggerInSourceNone"
    assert g.nodes["AreaTriggerMode"].value == "Immediate"
    assert g.nodes["TriggerInDebounce"].value == 1.0


def test_the_area_trigger_is_left_alone_when_unticked():
    g = Grabber()
    core.Grabber(g).configure("TriggerInSourceFrontGPI2", 50.0,
                              area_trigger=False)
    assert g.nodes["AreaTriggerMode"].value == "Immediate"
    assert g.nodes["TriggerState"].value == "Off"


def test_a_refused_node_puts_back_what_was_set():
    g = Grabber()
    g.nodes["TriggerState"].refuse = True
    with pytest.raises(core.GrabberError, match="TriggerState"):
        core.Grabber(g).configure("TriggerInSourceFrontGPI2", 200.0)
    assert g.nodes["TriggerInSource"].value == "TriggerInSourceNone"
    assert g.nodes["AreaTriggerMode"].value == "Immediate"


def test_a_camera_without_a_grabber_counter_has_none():
    assert core.grabber_of(SimpleNamespace()) is None
    g = Grabber()
    del g.nodes["TriggerInStatisticsPulseCount"]
    assert core.grabber_of(SimpleNamespace(_cam=Cam(g))) is None
    assert core.grabber_of(SimpleNamespace(_cam=Cam(Grabber()))) is not None


def test_pulses_toggle_start_stop_with_the_cooldown():
    t = core.Toggle(1.5, first_count=10)
    assert t.seen(10, 0.0) is None, "no new pulse"
    assert t.seen(11, 0.0) == "start"
    assert t.seen(12, 0.5) is None, "inside the cooldown"
    assert t.ignored == 1
    assert t.seen(13, 2.0) == "stop"
    assert t.seen(14, 4.0) == "start"
    assert t.seen(3, 5.0) is None, "a counter reset is followed"
    assert t.seen(4, 6.0) == "stop"


def test_layers_continue_after_those_already_there(tmp_path):
    (tmp_path / "Layer0000").mkdir()
    (tmp_path / "Layer0004").mkdir()
    (tmp_path / "Layer0009.txt").write_text("")
    assert core.next_layer(tmp_path) == 5
    assert core.next_layer(tmp_path / "missing") == 0


def test_the_writer_saves_at_most_n_a_second(tmp_path):
    w = core.LayerWriter(tmp_path, max_fps=2.0, say=lambda s: None)
    image = np.full((4, 5), 1000, np.uint16)
    assert not w.offer(SimpleNamespace(image=image)), "no layer open"
    w.start(1, 5, "pulse")
    took = sum(w.offer(SimpleNamespace(image=image)) for _ in range(20))
    assert took == 1
    time.sleep(0.5)
    assert w.offer(SimpleNamespace(image=image))
    w.stop(2, 6)
    w.close()
    saved = sorted((tmp_path / "Layer0000").glob("*.png"))
    assert [p.name for p in saved] == ["frame_000000.png",
                                       "frame_000001.png"]
    rows = list(csv.DictReader(open(tmp_path / core.LAYERS_CSV)))
    assert rows[0]["frames_saved"] == "2" and rows[0]["hw_pulses_start"] \
        == "5" and rows[0]["hw_pulses_stop"] == "6"


def test_tiff_keeps_the_10_bit_values(tmp_path):
    w = core.LayerWriter(tmp_path, max_fps=0, fmt="tiff", say=lambda s: None)
    image = np.array([[0, 1023], [512, 7]], np.uint16)
    w.start(1, None, "Pulse now")
    w.offer(SimpleNamespace(image=image))
    w.stop(2, None)
    w.close()
    data = (tmp_path / "Layer0000" / "frame_000000.tif").read_bytes()
    shape, bits, _fmt, pixels = files.read_tiff(data)
    assert shape == (2, 2, 1) and bits == 16
    assert np.frombuffer(pixels, "<u2").tolist() == [0, 1023, 512, 7]


# ======================================================================
# The plugin with a pretend boA on a CXP grabber
# ======================================================================
def test_arm_pulse_pulse_saves_one_layer_and_disarm_puts_back(rig):
    p, g = rig.plugin, rig.grabber
    assert p.cameras() == ["cam1"]
    assert p.arm() == ""
    assert g.nodes["TriggerInSource"].value == "TriggerInSourceFrontGPI2"
    assert p.status()["grabber"] and p.status()["hw_pulses"] == 7
    for _ in range(3):
        rig.dev.read()
    assert not rig.root.joinpath("Layer0000").exists(), "nothing before"
    g.pulse()
    assert wait_for(lambda: p.status()["layer"] == "Layer0000")
    for _ in range(3):
        rig.dev.read()
    assert wait_for(lambda: p.status()["layer_saved"] == 3)
    g.pulse()
    assert wait_for(lambda: p.status()["layer"] == "")
    rig.dev.read()
    g.pulse()
    assert wait_for(lambda: p.status()["layer"] == "Layer0001")
    rig.dev.read()
    p.disarm()
    assert g.nodes["TriggerInSource"].value == "TriggerInSourceNone"
    assert g.nodes["TriggerInDebounce"].value == 1.0
    assert len(list((rig.root / "Layer0000").glob("*.png"))) == 3
    assert len(list((rig.root / "Layer0001").glob("*.png"))) == 1
    rows = list(csv.DictReader(open(rig.root / core.LAYERS_CSV)))
    assert [r["folder"] for r in rows] == ["Layer0000", "Layer0001"]
    assert rows[0]["hw_pulses_start"] == "8" and rows[0]["how"] == "pulse"
    assert rows[1]["stop_pulse"] == "3", "Disarm stopped the open layer"
    saved = (rig.root / "Layer0000" / "frame_000000.png").read_bytes()
    assert saved == files.png_bytes(rig.dev.image), "the camera's own frame"


def test_arming_again_never_writes_over(rig):
    p = rig.plugin
    assert p.arm() == ""
    p.pulse_now()
    rig.dev.read()
    p.disarm()
    assert p.arm() == ""
    assert p.pulse_now() == "start"
    assert p.status()["layer"] == "Layer0001"
    p.disarm()


def test_arm_is_refused_without_a_folder(rig):
    rig.plugin.set_values({"folder": ""})
    assert "folder" in rig.plugin.arm()
    assert not rig.plugin.armed


def test_a_camera_with_no_grabber_works_with_pulse_now(tmp_path):
    info = SimpleNamespace(backend="simulated", key="sim-9", label="sim")
    dev = Dev(info, None, dtype=np.uint8)
    tap.attach(dev)
    plugin = CxpLayersPlugin()
    plugin.activate(Ctx({"sim": SimpleNamespace(connected=True,
                                                info=info)}))
    plugin.set_values({"folder": str(tmp_path), "max_fps": 0,
                       "cooldown_s": 0})
    try:
        assert plugin.arm("sim") == ""
        assert not plugin.status()["grabber"]
        assert plugin.pulse_now() == "start"
        dev.read()
        assert plugin.pulse_now() == "stop"
        dev.read()
        plugin.disarm()
        assert len(list((tmp_path / "Layer0000").glob("*.png"))) == 1
    finally:
        plugin.deactivate()


def test_other_cameras_frames_are_not_saved(rig, tmp_path):
    other = Dev(SimpleNamespace(backend="basler", key="other", label="o"))
    tap.attach(other)
    p = rig.plugin
    assert p.arm("cam1") == ""
    p.pulse_now()
    other.read()
    other.read()
    rig.dev.read()
    p.disarm()
    assert len(list((rig.root / "Layer0000").glob("*.png"))) == 1


# ======================================================================
# End to end: Typhon (plugins), the simulated camera, the window
# ======================================================================
from tests.test_typhon_plugins_classify_panel import (  # noqa: E402,F401
    built, pump, qapp, ui)


def test_the_window_arms_and_pulse_now_saves_layers(ui, monkeypatch,
                                                     tmp_path):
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
        panel.folder.setText(str(tmp_path / "layers"))
        panel.fps.setValue(0.0)
        panel.cooldown.setValue(0.0)
        panel.changed()
        panel.arm.click()
        assert plugin.armed, panel.log.toPlainText()
        assert "Pulse now only" in panel.state.text() or pump(
            1.0, until=lambda: "Pulse now only" in panel.state.text())
        panel.pulse.click()
        assert pump(10.0, until=lambda: plugin.status()["layer_saved"] >= 3)
        panel.pulse.click()
        assert plugin.status()["layer"] == ""
        panel.disarm.click()
        assert not plugin.armed
        saved = list((tmp_path / "layers" / "Layer0000").glob("*.png"))
        assert len(saved) >= 3
        assert (tmp_path / "layers" / core.LAYERS_CSV).is_file()
        assert "START" in panel.log.toPlainText()
    finally:
        frame_camera.disconnect()
        strip.switch(PID, False)
    assert PID not in strip.buttons
