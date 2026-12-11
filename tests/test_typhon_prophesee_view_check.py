"""
The EVK4 density view, its window, and the settings check (Andy, 10
December 2026: setting changes showed no difference in the live view).

  * council_core/event_density.py: a pixel's brightness is its event
    count, on a fixed scale;
  * typhon_plugins/prophesee/view.py: Density on redraws the live picture
    from the window's events, off passes the frame on as it came; the
    frame's numbers are unchanged either way;
  * typhon_plugins/evk_view (its window, a feature plugin: a camera
    plugin may not import Qt): the box and scale, kept in the project's
    settings, and each EVK4's events/window and kev/s;
  * typhon_plugins/prophesee/evk_check.py: each setting changed, the rate
    measured before and after, everything put back, a camera that ignores
    its settings caught.
A fake EVK4 HAL (tests/fake_rig) stands in for the camera.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import app_export, cameras, event_density  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from tests import fake_rig  # noqa: E402
from typhon_plugins.evk_view.plugin import EvkViewPlugin  # noqa: E402
from typhon_plugins.prophesee import evk_check, view  # noqa: E402
from typhon_plugins.prophesee.plugin import PropheseePlugin  # noqa: E402

SERIAL = "00051234"


# ----------------------------------------------------------------------
# The density picture
# ----------------------------------------------------------------------
def test_density_counts_events_on_a_fixed_scale():
    xs = np.array([1, 1, 1, 1, 2, 9], dtype=np.uint16)
    ys = np.array([0, 0, 0, 0, 0, 0], dtype=np.uint16)
    pols = np.array([1, 1, 0, 0, 1, 1])
    img = event_density.density(xs, ys, pols, 4, 2, full=4)
    assert img.dtype == np.uint8 and img.shape == (2, 4)
    assert img[0, 1] == 255 and img[0, 2] == 63 and img[0, 0] == 0
    on = event_density.density(xs, ys, pols, 4, 2, shown="ON only", full=4)
    assert on[0, 1] == 127


def test_density_takes_the_area_corner_off_unsigned_coordinates():
    xs = np.array([10, 11], dtype=np.uint16)
    ys = np.array([5, 5], dtype=np.uint16)
    img = event_density.density(xs, ys, [1, 1], 4, 2, full=1,
                                origin=(10, 5))
    assert img[0, 0] == 255 and img[0, 1] == 255
    # an event left of the corner is dropped, not wrapped to the far edge
    img = event_density.density(np.array([9], dtype=np.uint16),
                                np.array([5], dtype=np.uint16), [1], 4, 2,
                                origin=(10, 5))
    assert not img.any()


def test_the_polarity_words_are_the_cameras():
    assert (event_density.SHOW_BOTH, event_density.SHOW_ON,
            event_density.SHOW_OFF) == (cameras.SHOW_BOTH, cameras.SHOW_ON,
                                        cameras.SHOW_OFF)


# ----------------------------------------------------------------------
# The live view through the plugin
# ----------------------------------------------------------------------
@pytest.fixture
def evk():
    plugin = PropheseePlugin()
    plugin.sdk = fake_rig.FakeHalModule([SERIAL])
    device = plugin.open(fake_rig.unit_info(SERIAL))
    device.start()
    yield plugin, device
    device.stop()
    device.close()
    view.STATE.density = False
    view.STATE.full = view.DEFAULT_FULL


def frames(device, n=3):
    out = []
    while len(out) < n:
        f = device.read(200)
        if f is not None:
            out.append(f)
    return out


def test_off_the_frame_is_the_usual_picture_and_on_it_is_density(evk):
    _plugin, device = evk
    usual = frames(device)[-1]
    view.STATE.density = True
    view.STATE.full = 255
    dense = frames(device)[-1]
    assert dense.image.shape == usual.image.shape
    assert dense.meta["events"] == usual.meta["events"]
    assert set(np.unique(usual.image)) != set(np.unique(dense.image))
    assert dense.image.min() == 0, "no events is black"
    assert view.VIEWS[device].failed == ""
    events, rate = view.VIEWS[device].numbers
    assert events == dense.meta["events"] and rate > 0
    assert any(f"{events:,} events/window" in x for x in view.lines({}))


def test_the_settings_log_still_follows_the_raw_clock(evk):
    plugin, device = evk
    view.STATE.density = True
    watch = plugin._watches[device]
    frames(device, 1)
    assert watch.device is device


def test_the_window_is_an_optional_feature_plugin_of_its_own():
    from council_core import plugin_host as ph

    m = pm.read(ROOT / "typhon_plugins" / "evk_view", builtin=True)
    assert m.kind == "feature" and m.contributes == ("panel",)
    assert "typhon.evk_view" in ph.OPTIONAL_BUILTINS
    cam = pm.read(ROOT / "typhon_plugins" / "prophesee", builtin=True)
    assert "panel" not in cam.contributes and cam.version == "0.4.0"


def test_the_window_sets_density_and_keeps_it(evk):
    from PySide6.QtWidgets import QApplication

    from typhon_plugins.evk_view.panel import EvkViewPanel

    QApplication.instance() or QApplication([])
    _camera, _device = evk
    plugin = EvkViewPlugin()
    saved = {}

    class Ctx:
        def settings(self):
            return dict(saved)

        def save_settings(self, values):
            saved.update(values)

        def cameras(self):
            return {}

        def say(self, text):
            pass
    plugin.activate(Ctx())
    panel = EvkViewPanel(plugin)
    panel.full.setValue(20)
    panel.density.setChecked(True)
    assert view.STATE.density and view.STATE.full == 20
    assert saved == {"density": True, "density_full": 20}
    panel.refresh()
    assert "kev/s" in panel.rates.text()
    plugin.deactivate()
    assert not view.STATE.density, "switched off, Density goes off"
    again = EvkViewPlugin()
    again.activate(Ctx())
    assert view.STATE.density and view.STATE.full == 20


# ----------------------------------------------------------------------
# The settings check
# ----------------------------------------------------------------------
@dataclass
class S:
    key: str
    value: object
    label: str = ""
    minimum: object = None
    maximum: object = None
    read_only: bool = False


@dataclass
class Change:
    value: object
    ok: bool = True
    note: str = ""


class StubEvk:
    """Events a second that follow the settings — or ignore them."""

    def __init__(self, obeys=True):
        self.obeys = obeys
        self.values = {"bias.bias_diff_on": 0, "bias.bias_diff_off": 0,
                       "erc.enabled": False, "erc.rate": 20_000_000,
                       "trail.enabled": False}
        self.area = cameras.Roi(0, 0, 1280, 720)
        self.writes = []

    def settings_provider(self):
        stub = self

        class P:
            def describe(self):
                return [S("bias.bias_diff_on", stub.values["bias.bias_diff_on"],
                          minimum=-85, maximum=140),
                        S("bias.bias_diff_off",
                          stub.values["bias.bias_diff_off"],
                          minimum=-35, maximum=190),
                        S("erc.enabled", stub.values["erc.enabled"]),
                        S("erc.rate", stub.values["erc.rate"],
                          minimum=50_000, maximum=320_000_000),
                        S("trail.enabled", stub.values["trail.enabled"]),
                        S("camera.serial", SERIAL, label="Serial")]

            def set(self, key, value):
                stub.writes.append((key, value))
                stub.values[key] = value
                return Change(value)
        return P()

    def rate(self):
        v = self.values
        if not self.obeys:
            return 1_000_000.0
        r = 1_000_000.0 * (2.0 ** (-v["bias.bias_diff_on"] / 30.0)) \
            * (2.0 ** (-v["bias.bias_diff_off"] / 60.0))
        if v["erc.enabled"]:
            r = min(r, v["erc.rate"])
        if v["trail.enabled"]:
            r *= 0.9
        return r * (self.area.w * self.area.h) / (1280 * 720)

    def read(self, timeout_ms=0):
        return cameras.Frame(image=None, index=0,
                             meta={"events": int(self.rate() / 100)})

    def roi(self):
        return self.area

    def limits(self):
        return cameras.Limits(width=1280, height=720)

    def set_roi(self, roi):
        if self.obeys:
            self.area = roi
        return roi


def run(device, monkeypatch):
    """evk_check.run with a fake clock: 100 windows a second."""
    said = []
    tick = [0.0]

    def clock():
        tick[0] += 0.01
        return tick[0]

    original = evk_check.measure
    monkeypatch.setattr(evk_check, "measure",
                        lambda dev, seconds: original(dev, seconds, clock))
    code = evk_check.run(device, seconds=1.0, settle=0, say=said.append,
                         sleep=lambda s: None)
    return code, said


def test_the_check_passes_a_camera_that_takes_its_settings(monkeypatch):
    device = StubEvk()
    code, said = run(device, monkeypatch)
    text = "\n".join(said)
    assert code == 0, text
    assert "bias_diff_on raised:" in text and "bias_diff_off raised:" in text
    assert "event rate controller on" in text
    assert "area set to the middle quarter" in text
    assert "Every setting reached the camera." in text
    # every setting is put back
    assert device.values == {"bias.bias_diff_on": 0, "bias.bias_diff_off": 0,
                             "erc.enabled": False, "erc.rate": 20_000_000,
                             "trail.enabled": False}
    assert device.area == cameras.Roi(0, 0, 1280, 720)


def test_the_check_catches_a_camera_that_ignores_them(monkeypatch):
    code, said = run(StubEvk(obeys=False), monkeypatch)
    text = "\n".join(said)
    assert code == 1
    assert "NO CLEAR CHANGE" in text and "Send this text to Claude" in text
    assert "no clear change" in text, "a filter is not called a fault"


def test_the_check_says_when_there_is_no_camera():
    class NoCamera:
        install_hint = "install it"

        def available(self):
            return True

        def discover(self):
            return []
    assert evk_check.main([], backend=NoCamera()) == 2


def test_an_export_gets_check_evk_bat():
    bat = app_export._evk_check_bat()
    assert "-m typhon_plugins.prophesee.evk_check" in bat
    assert "\r\n" in bat and "_council" in bat
