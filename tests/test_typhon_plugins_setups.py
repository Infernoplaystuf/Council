"""
Setups (Andy, 22 December 2026: "a simple settings setup that we can
select like record video on optris or the NIR settings auto fill"; Andy
picked "Setups plugin + small API add"): typhon.setups and plugin API 1.3.

  * the API: 1.3, the four context calls and the settings_changed hook
    named by has(); "setups" a contribution; a plugin without it refused;
  * the starters' values match what the cameras and plugins call them;
  * roles: which camera fits, remembered and default picks, "{role}"
    filled, a camera list keeping each camera once;
  * the changes shown before Apply, and Undo putting back what changed;
  * saved set-ups: "Save current as setup", read back, replaced by name,
    deleted, starters kept;
  * end to end through Typhon's own window code (the fake host): the NIR
    set-up written to a simulated camera and the NIR trigger helper,
    switched on from off, undone; a running Buffer and pick and its window
    shown the new settings; nothing changed during a run; the RTC set-up
    across a simulated frame camera and a simulated Optris;
  * the window built offscreen, showing the changes.

Offscreen, in temporary folders.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import typhon_plugin_api as api  # noqa: E402
from council_core import plugin_host as ph  # noqa: E402
from council_core import plugin_manifest as pm  # noqa: E402
from typhon_plugins.buffer_pick import core as bp  # noqa: E402
from typhon_plugins.setups import core  # noqa: E402
from typhon_plugins.setups.plugin import SetupsPlugin  # noqa: E402

PID = core.PLUGIN_ID

try:
    import optris_sdk  # noqa: F401
    NO_SDK = ""
except Exception as exc:                                    # noqa: BLE001
    NO_SDK = f"optris_sdk is not importable here ({exc})"


def _cam(name, thermal=False, kind="frame", label=""):
    return core.Cam(name, label or name, kind, thermal)


def _starter(name):
    return next(s for s in core.STARTERS if s.name == name)


OPTRIS = "Optris: record video"
NIR = "NIR: sum + max between triggers"
RTC = "RTC arm codes: Optris + NIR"


# ======================================================================
# The API and the manifest
# ======================================================================
def test_api_1_3_names_the_set_up_calls():
    assert api.API_VERSION == pm.API_VERSION == "1.3"
    for name in ("context.camera_values", "context.apply_camera_values",
                 "context.plugin_settings", "context.set_plugin_settings",
                 "hook.settings_changed"):
        assert api.has(name), name
    for name in ("camera_values", "apply_camera_values", "plugin_settings",
                 "set_plugin_settings"):
        assert hasattr(api.PluginContext, name)
        assert hasattr(ph.Context, name)
    assert "setups" in pm.CONTRIBUTIONS


def test_it_is_an_optional_built_in_that_contributes_setups():
    assert (PID, "setups") in ph.BUILTIN_PLUGINS
    assert PID in ph.OPTIONAL_BUILTINS
    m = pm.read(ph.BUILTIN_DIR / "setups", builtin=True)
    assert m.kind == "feature" and m.scope == "rig"
    assert set(m.contributes) == {"panel", "setups"}
    assert m.api == "1.3" and m.network == "none"


def test_the_starters_use_the_names_typhon_uses():
    from council_core import triggered
    from typhon_plugins.optris import plugin as op

    assert core.SNAPSHOT == triggered.MODE_SNAPSHOT
    assert core.SOFTWARE == triggered.SOFTWARE
    assert core.MODE_KEY == triggered.MODE_KEY
    assert core.SOURCE_KEY == triggered.SOURCE_KEY
    assert set(core.CAPTURE_KEYS) == set(triggered.KEYS)
    assert core.RUN_VIDEO_BOTH == op.RUN_VIDEO_BOTH
    assert core.OPTRIS_BACKEND == op.BACKEND
    assert _starter(RTC).plugins[core.BUFFER_PICK]["mode"] == bp.MODE_ARM
    # every plugin key a starter sets is one the plugin has
    have = {core.BUFFER_PICK: set(bp.PickSettings().values()),
            core.NIR_LINK: set(core.plugin_defaults(core.NIR_LINK))}
    for s in core.STARTERS:
        for pid, values in s.plugins.items():
            assert set(values) <= have[pid], (s.name, pid)
        for role in s.cameras:
            assert s.role(role) is not None, (s.name, role)


# ======================================================================
# Roles
# ======================================================================
def test_an_optris_fills_the_thermal_role_and_not_the_nir_one_first():
    cams = [_cam("cam1", thermal=True), _cam("cam2"), _cam("cam3",
                                                           kind="event")]
    rtc = _starter(RTC)
    picks = core.picks_for(rtc, cams)
    assert picks == {"thermal": "cam1", "nir": "cam2", "line": "cam2",
                     "capture": "cam2"}
    nir_role = rtc.role("nir")
    assert core.candidates(nir_role, cams) == ["cam2", "cam1"]
    assert core.candidates(rtc.role("thermal"), cams) == ["cam1"]


def test_a_remembered_pick_wins_while_it_still_fits():
    cams = [_cam("cam1", thermal=True), _cam("cam2"), _cam("cam3")]
    rtc = _starter(RTC)
    picks = core.picks_for(rtc, cams, {"nir": "cam3", "line": "cam2",
                                       "thermal": "cam2"})
    assert picks["nir"] == "cam3" and picks["line"] == "cam2"
    assert picks["thermal"] == "cam1"          # cam2 is no Optris
    assert picks["capture"] == "cam3"          # follows the NIR camera


def test_no_camera_for_a_role_is_said_and_nothing_is_planned():
    picks = core.picks_for(_starter(OPTRIS), [_cam("cam1")])
    assert picks == {"thermal": ""}
    with pytest.raises(core.SetupError, match="Optris camera"):
        core.plan(_starter(OPTRIS), picks)


def test_roles_are_filled_and_a_camera_list_keeps_each_once():
    assert core.fill("{thermal},{nir},{capture}",
                     {"thermal": "cam1", "nir": "cam2",
                      "capture": "cam2"}) == "cam1,cam2"
    assert core.fill("{nir}:{trigger}:{trigger}",
                     {"nir": "cam2", "trigger": "cam1"}) == "cam2:cam1:cam1"
    assert core.fill(True, {}) is True
    the_plan = core.plan(_starter(RTC), {"thermal": "cam1", "nir": "cam2",
                                         "line": "cam2", "capture": "cam2"})
    assert set(the_plan.cameras) == {"cam1", "cam2"}
    bp_values = the_plan.plugins[core.BUFFER_PICK]
    assert bp_values["cameras"] == "cam1,cam2"
    assert bp_values["record_cameras"] == "cam1,cam2"
    assert bp_values["line_camera"] == "cam2"
    assert bp_values["capture_cameras"] == "cam2"


# ======================================================================
# Changes and Undo
# ======================================================================
def test_the_changes_say_what_is_now_and_what_it_becomes():
    the_plan = core.plan(_starter(OPTRIS), {"thermal": "cam2"})
    changes = core.changes(
        the_plan, {"cam2": {"capture.mode": "Continuous",
                            "capture.source": "Software"}}, {},
        {"cam2": "cam2 (Optris PI 450i)"})
    words = [c.words() for c in changes]
    assert ("cam2 (Optris PI 450i) · Capture: Continuous → Triggered: "
            "snapshot") in words
    assert "cam2 (Optris PI 450i) · Trigger from: Software (already)" in words
    assert any("no such setting" in w and "Save a run as" in w
               for w in words)


def test_undo_puts_back_only_what_changed():
    the_plan = core.plan(_starter(NIR), {"nir": "cam2", "trigger": "cam1"})
    before_cams = {"cam2": {"capture.mode": "Continuous",
                            "capture.source": "Software"}}
    before_plugins = {core.NIR_LINK: core.plugin_defaults(core.NIR_LINK)}
    back = core.undo_plan(the_plan, before_cams, before_plugins)
    assert back.cameras == {"cam2": {"capture.mode": "Continuous"}}
    assert back.plugins[core.NIR_LINK] == {"enabled": False, "links": ""}


def test_values_compare_by_meaning():
    assert core.same_value(True, "true") and core.same_value(1, 1.0)
    assert core.same_value("10", 10.0) and not core.same_value("a", "b")
    assert core.shown(True) == "on" and core.shown("") == "(none)"


# ======================================================================
# Saved set-ups
# ======================================================================
def test_save_current_keeps_cameras_and_plugins_in_use_by_role():
    cams = [_cam("cam1", thermal=True, label="Optris PI 450i"),
            _cam("cam2", label="Basler")]
    setup = core.capture_current(
        "  Layer   test ", cams,
        {"cam1": {"capture.mode": core.SNAPSHOT, "RunVideo": "Off",
                  "ExposureTime": 5.0},
         "cam2": {"capture.mode": "Continuous"}},
        {core.BUFFER_PICK: {"enabled": True, "port": "COM3",
                            "cameras": "cam1,cam2", "line_camera": "cam2",
                            "mode": bp.MODE_ARM},
         core.NIR_LINK: {"enabled": False, "links": "cam2:cam1:cam1"}})
    assert setup.name == "Layer test"
    assert setup.cameras == {"cam1": {"capture.mode": core.SNAPSHOT,
                                      "RunVideo": "Off"},
                             "cam2": {"capture.mode": "Continuous"}}
    assert list(setup.plugins) == [core.BUFFER_PICK]   # NIR not in use
    saved_bp = setup.plugins[core.BUFFER_PICK]
    assert "port" not in saved_bp                       # this PC's
    assert saved_bp["cameras"] == "{cam1},{cam2}"
    assert setup.role("cam1").fits == core.FITS_THERMAL
    # and back on the same rig, every role fills itself
    picks = core.picks_for_saved(setup, cams)
    assert picks == {"cam1": "cam1", "cam2": "cam2"}
    assert core.plan(setup, picks).plugins[core.BUFFER_PICK]["cameras"] \
        == "cam1,cam2"


def test_saved_set_ups_round_trip_and_replace_by_name():
    cams = [_cam("cam1")]
    one = core.capture_current("A", cams, {"cam1": {"capture.mode": "x"}},
                               {})
    two = core.capture_current("a", cams, {"cam1": {"capture.mode": "y"}},
                               {})
    saved = core.with_saved(core.with_saved([], one), two)
    assert [s.cameras["cam1"]["capture.mode"] for s in saved] == ["y"]
    text = core.saved_text(saved)
    back, problems = core.load_saved({core.SAVED_KEY: text})
    assert problems == [] and back[0].cameras == saved[0].cameras
    with pytest.raises(core.SetupError, match="starter"):
        core.with_saved([], core.Setup(OPTRIS))
    assert core.without(saved, "A") == []


def test_a_damaged_saved_set_up_is_skipped_and_named():
    text = json.dumps([{"name": "ok", "roles": [], "cameras": {}},
                       {"name": "bad", "roles": [{"key": "r"}],
                        "cameras": {"r": {"k": [1, 2]}}},
                       {"name": "", "roles": []}])
    back, problems = core.load_saved({core.SAVED_KEY: text})
    assert [s.name for s in back] == ["ok"]
    assert len(problems) == 2
    assert core.load_saved({core.SAVED_KEY: "{nope"})[0] == []


def test_nothing_to_save_is_said():
    with pytest.raises(core.SetupError, match="nothing to save"):
        core.capture_current("x", [], {}, {})


# ======================================================================
# The host's rules for the new calls
# ======================================================================
class _Stub:
    def activate(self, ctx):
        self.ctx = ctx


def test_a_plugin_without_setups_may_not_change_other_settings(tmp_path):
    from typhon_plugin_api.fake_host import FakeHost

    with FakeHost(tmp_path / "fake") as fake:
        stub = _Stub()
        fake.adopt({"schema": 1, "id": "typhon.nosytest", "short": "nosytest",
                    "name": "Nosy", "version": "1.0.0", "api": "1.3",
                    "kind": "feature", "scope": "rig",
                    "entry": "plugin:X", "contributes": []}, stub)
        assert fake.host.instance("typhon.nosytest") is stub
        fake.connect("frame")
        with pytest.raises(PermissionError, match="setups"):
            stub.ctx.plugin_settings(core.NIR_LINK)
        with pytest.raises(PermissionError):
            stub.ctx.set_plugin_settings(core.NIR_LINK, {"enabled": True})
        with pytest.raises(PermissionError):
            stub.ctx.apply_camera_values(fake.camera,
                                         {"capture.mode": core.SNAPSHOT})
        with pytest.raises(PermissionError):
            stub.ctx.camera_values(fake.camera)


def test_the_review_says_a_set_up_plugin_may_change_settings(tmp_path):
    from typhon_plugin_api.fake_host import FakeHost

    with FakeHost(tmp_path / "fake") as fake:
        lines = fake.host.review(PID)
        assert any("may change your cameras' settings" in l for l in lines)


# ======================================================================
# Through Typhon (the fake host)
# ======================================================================
@pytest.fixture
def fake(tmp_path):
    from typhon_plugin_api.fake_host import FakeHost

    made = FakeHost(tmp_path / "fake")
    made.host.switch_on(PID)
    yield made
    made.close()


def _plugin(fake) -> SetupsPlugin:
    made = fake.host.instance(PID)
    assert isinstance(made, SetupsPlugin)
    return made


def test_the_nir_set_up_writes_the_camera_and_the_helper_then_undoes(fake):
    fake.connect("frame")
    host = fake.host
    host.switch_off(core.NIR_LINK)
    sp = _plugin(fake)
    setup = sp.find(NIR)
    picks = sp.picks(setup)
    assert picks == {"nir": fake.camera, "trigger": fake.camera}
    changes, problems = sp.preview(setup, picks)
    assert problems == []
    words = [c.words() for c in changes]
    assert any("Capture: Continuous → Triggered: snapshot" in w
               for w in words)
    assert any("Use in runs: off → on" in w for w in words)

    said = sp.apply(setup, picks)
    assert "applied" in said and "switched on" in said, said
    assert host.state(core.NIR_LINK)[0] in (ph.ON, ph.ACTIVE)
    now = host.settings(core.NIR_LINK)
    assert now["enabled"] is True
    assert now["links"] == f"{fake.camera}:{fake.camera}:{fake.camera}"
    assert fake.device.capture.mode == core.SNAPSHOT
    # remembered for next time
    assert sp.last() == NIR

    said = sp.undo_last()
    assert said.startswith("Undo"), said
    assert fake.device.capture.mode == "Continuous"
    assert host.settings(core.NIR_LINK)["enabled"] is False
    assert sp.undo_last() == "Nothing to undo."


def test_a_running_buffer_and_pick_and_its_window_get_the_settings(fake):
    from PySide6.QtWidgets import QApplication, QWidget

    QApplication.instance() or QApplication([])
    fake.connect("frame")
    host = fake.host
    host.switch_on(core.BUFFER_PICK)
    pick = host.instance(core.BUFFER_PICK)
    parent = QWidget()
    panel = pick.panel(parent)
    sp = _plugin(fake)
    said = sp.ctx.set_plugin_settings(core.BUFFER_PICK,
                                      {"enabled": True, "mode": bp.MODE_ARM,
                                       "record_cameras": "cam1"})
    assert "3 settings saved" in said and "next start" not in said
    assert pick.settings.enabled and pick.settings.mode == bp.MODE_ARM
    assert panel.enabled_box.isChecked()
    assert panel.mode_box.currentText() == bp.MODE_ARM
    assert panel.record_on_edit.text() == "cam1"
    # shown, not saved again by the window's own edit handler
    assert host.settings(core.BUFFER_PICK)["record_cameras"] == "cam1"
    parent.deleteLater()


def test_nothing_is_changed_during_a_run(fake):
    fake.connect("frame")
    sp = _plugin(fake)
    setup = sp.find(NIR)
    picks = sp.picks(setup)
    fake.start(fake.runs)
    try:
        said = sp.apply(setup, picks)
    finally:
        fake.stop()
    assert "NOT changed" in said and "capture" in said.lower(), said
    assert fake.device.capture.mode == "Continuous"
    with pytest.raises(RuntimeError, match="run"):
        fake.start(fake.runs)
        try:
            sp.ctx.set_plugin_settings(core.NIR_LINK, {"enabled": True})
        finally:
            fake.stop()


def test_save_current_then_apply_it_back(fake):
    fake.connect("frame")
    sp = _plugin(fake)
    fake.set("capture.mode", core.SNAPSHOT)
    said = sp.save_current("Bench")
    assert said.startswith("Saved \"Bench\""), said
    fake.set("capture.mode", "Continuous")
    setup = sp.find("Bench")
    assert setup is not None and not setup.builtin
    said = sp.apply(setup, sp.picks(setup))
    assert "applied" in said, said
    assert fake.device.capture.mode == core.SNAPSHOT
    assert sp.delete(OPTRIS).endswith("cannot be deleted.")
    assert sp.delete("Bench") == "Deleted \"Bench\"."
    assert sp.find("Bench") is None


def test_the_window_shows_the_changes_and_applies(fake):
    from PySide6.QtWidgets import QApplication, QWidget

    QApplication.instance() or QApplication([])
    fake.connect("frame")
    sp = _plugin(fake)
    parent = QWidget()
    panel = sp.panel(parent)
    panel.choose(NIR)
    assert set(panel.role_boxes) == {"nir", "trigger"}
    lines = panel.preview_lines()
    assert any("Triggered: snapshot" in l for l in lines)
    said = panel.apply()
    assert "applied" in said
    assert any("(already)" in l for l in panel.preview_lines())
    assert panel.undo_button.isEnabled()
    panel.choose(OPTRIS)
    assert any("Cannot apply" in l for l in panel.preview_lines())
    assert not panel.apply_button.isEnabled()
    panel.name_edit.setText("Mine")
    assert panel.save_current().startswith("Saved")
    assert panel.setup_box.currentText() == "Mine"
    parent.deleteLater()


class _SimulatedOnly:
    simulated_cameras = 1

    def __init__(self):
        import optris_sdk
        self._sdk = optris_sdk

    def __getattr__(self, name):
        return getattr(self._sdk, name)


@pytest.mark.skipif(bool(NO_SDK), reason=NO_SDK or "x")
def test_the_rtc_set_up_across_an_optris_and_a_frame_camera(fake):
    import frame_camera as fc

    fake.host.switch_on("typhon.optris")
    fake.instance("typhon.optris").sdk = _SimulatedOnly()
    fake.connect("frame")
    fake.connect("frame", label="Optris simulated")
    optris = fc._RIG.active.name
    other = next(s.name for s in fc._RIG.connected() if s.name != optris)
    sp = _plugin(fake)
    setup = sp.find(RTC)
    picks = sp.picks(setup)
    assert picks["thermal"] == optris and picks["nir"] == other
    said = sp.apply(setup, picks)
    assert "applied" in said, said
    assert fc._RIG.active.name == optris          # the shown one is kept
    for slot in fc._RIG.connected():
        assert slot.device.capture.mode == core.SNAPSHOT, slot.name
    now = fake.host.settings(core.BUFFER_PICK)
    assert now["mode"] == bp.MODE_ARM and now["enabled"] is True
    assert now["record_cameras"] == f"{optris},{other}"
    assert now["line_camera"] == other
    assert sp.undo_last().startswith("Undo")
    assert all(s.device.capture.mode == "Continuous"
               for s in fc._RIG.connected())
    assert fc._RIG.active.name == optris
