"""
Buffer and pick's arm codes (Andy, 21 December 2026: the RTC card's one
wire, Y-split into a Basler's input line; a short pulse arms a capture,
a longer one a recording, and the NEXT pulse does it: its rising edge is
the capture on a chosen camera, or starts the Optris + NIR recording that
its falling edge ends; the Optris recording saved as a video, its picture
in the slider / filmstrip / Multicam the sum of the recording; the NIR's
frames as a max and a sum): typhon.buffer_pick, mode core.MODE_ARM.

  * the settings: lengths, tolerances, overlap refused, the lag;
  * the decoder: arm, then the next pulse's edges; an arm that waits too
    long; pulses that match nothing; a line already on;
  * Learn: two groups made into the two arm codes;
  * the Optris helpers: the video and the summed picture;
  * the plugin with three cameras (the line's Basler, an Optris, a NIR):
    captures only where asked, recordings only where asked, the Optris
    window's video.mp4 / picture.png and <run>_recording_NNNN.png, the
    NIR window's max and sum, pulses.csv, the end-of-run record;
  * check_start naming a camera that is not buffered;
  * the window's rows.

Offscreen, in temporary folders. No real camera.
"""
from __future__ import annotations

import csv
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import typhon_plugin_api as api  # noqa: E402
from council_core import optris_camera as oc  # noqa: E402
from typhon_plugins.buffer_pick import core  # noqa: E402
from typhon_plugins.buffer_pick.plugin import BufferPickPlugin  # noqa: E402
from typhon_plugins.trigger import gate_wraps  # noqa: E402
from tests.test_typhon_plugins_buffer_pick_pulses import (  # noqa: E402
    Books, Clock, FakeLine, rows)

cv2 = pytest.importorskip("cv2")


def arm_settings(**values):
    return core.PickSettings.from_values({"mode": core.MODE_ARM,
                                          "line": "Line1", "enabled": True,
                                          **values})


# ======================================================================
# The settings
# ======================================================================
def test_the_default_arm_codes_are_told_apart_by_length():
    s = arm_settings()
    assert s.arm and s.timed and s.from_line and not s.pulses
    assert not s.uses_serial and not s.window
    assert s.problem() == ""
    assert s.classify_arm(0.020) == core.ARM_CAPTURE
    assert s.classify_arm(0.026) == core.ARM_CAPTURE       # 20 ms +30%
    assert s.classify_arm(0.060) == core.ARM_RECORD
    assert s.classify_arm(0.049) == core.ARM_RECORD        # 60 ms -20%
    assert s.classify_arm(0.035) == "", "between the two: none"
    assert s.classify_arm(0.002) == "", "Andy's 2 ms: too short to time"
    assert s.decision_lag() == pytest.approx(0.072 + core.DECIDE_MARGIN_S)
    words = s.words()
    assert "arm capture 20 ms" in words and "arm record 60 ms" in words
    assert "every buffered camera" in words


def test_the_user_sets_the_arm_lengths():
    assert "at least 5 ms" in arm_settings(arm_capture_ms=2,
                                           arm_record_ms=4).problem()
    assert "overlap" in arm_settings(arm_capture_ms=20, arm_capture_tol=50,
                                     arm_record_ms=35,
                                     arm_record_tol=20).problem()
    assert "less than 3 ms apart" in arm_settings(
        arm_capture_ms=20, arm_record_ms=21, arm_capture_tol=1,
        arm_record_tol=1).problem()
    assert "save nothing" in arm_settings(capture_before=0,
                                          capture_after=0).problem()
    s = arm_settings(capture_cameras="cam1", record_cameras="cam2, cam3",
                     arm_timeout_s=0)
    assert s.capture_on() == ("cam1",)
    assert s.record_on() == ("cam2", "cam3")
    assert s.arm_timeout_s == 0.1, "never 0: an arm must wait a little"
    again = core.PickSettings.from_values(s.values())
    assert again.values() == s.values()


# ======================================================================
# The decoder
# ======================================================================
def feed(decoder, *steps):
    out = []
    for t, on in steps:
        out += decoder.feed(t, on)
    return out


def test_an_arm_capture_then_the_next_rising_edge_captures():
    d = core.ArmDecoder(arm_settings(), False, 0.0)
    ev = feed(d, (1.0, True), (1.020, False))
    assert [(e.kind, e.code) for e in ev] == [(core.EV_ARMED,
                                               core.ARM_CAPTURE)]
    assert ev[0].t == 1.0 and ev[0].width_s == pytest.approx(0.020)
    ev = feed(d, (1.5, True))
    assert [(e.kind, e.t) for e in ev] == [(core.EV_CAPTURE, 1.5)]
    assert feed(d, (1.52, False)) == [], "the capture's pulse is not a code"
    assert (d.captures, d.recordings, d.armed) == (1, 0, "")


def test_an_arm_record_then_the_next_pulse_is_the_recording():
    d = core.ArmDecoder(arm_settings(), False, 0.0)
    feed(d, (1.0, True), (1.060, False))
    assert d.armed == core.ARM_RECORD
    start = feed(d, (2.0, True))
    end = feed(d, (5.25, False))
    assert [(e.kind, e.t) for e in start] == [(core.EV_RECORD_START, 2.0)]
    assert [(e.kind, e.t) for e in end] == [(core.EV_RECORD_END, 5.25)]
    assert end[0].width_s == pytest.approx(3.25)
    # an armed pulse is done whatever its length, even an arm code's
    feed(d, (6.0, True), (6.020, False))
    ev = feed(d, (6.5, True), (6.560, False))
    assert [e.kind for e in ev] == [core.EV_CAPTURE]
    assert d.armed == "", "the 60 ms pulse captured; it did not arm"


def test_pulses_that_match_nothing_and_a_line_on_at_start_are_ignored():
    d = core.ArmDecoder(arm_settings(), True, 0.0)
    ev = feed(d, (0.5, False))
    assert ev[0].kind == core.EV_IGNORED and "already on" in ev[0].why
    ev = feed(d, (1.0, True), (1.035, False))
    assert ev[0].kind == core.EV_IGNORED and ev[0].why == \
        "matches no arm code"
    assert feed(d, (2.0, True), (2.01, False))[0].kind == core.EV_IGNORED
    assert d.ignored == 3 and d.armed == ""


def test_an_arm_left_waiting_is_dropped():
    d = core.ArmDecoder(arm_settings(arm_timeout_s=2.0), False, 0.0)
    feed(d, (1.0, True), (1.020, False))
    assert d.expire(2.5) is None, "still within its time"
    gone = d.expire(3.1)
    assert gone.kind == core.EV_IGNORED and "waited more than 2 s" in \
        gone.why
    assert d.armed == "" and d.expired == 1
    # the next pulse is timed again: a 60 ms one arms a recording
    ev = feed(d, (4.0, True), (4.060, False))
    assert [(e.kind, e.code) for e in ev] == [(core.EV_ARMED,
                                               core.ARM_RECORD)]
    # and a late rising edge drops a stale arm before it is timed
    ev = feed(d, (9.0, True))
    assert [e.kind for e in ev] == [core.EV_IGNORED]
    assert feed(d, (9.020, False))[0].code == core.ARM_CAPTURE


def test_two_learned_groups_make_the_arm_codes():
    groups = core.learn_groups([0.019, 0.020, 0.021, 0.059, 0.060, 0.062])
    values = core.learned_arm_settings(groups)
    assert values["arm_capture_ms"] == 20.0
    assert values["arm_record_ms"] == 60.0
    s = arm_settings(**values)
    assert s.problem() == ""
    assert s.classify_arm(0.0205) == core.ARM_CAPTURE
    assert core.learned_arm_settings(core.learn_groups(
        [0.005, 0.02, 0.06])) == {}, "three kinds: which two is the user's"


# ======================================================================
# The Optris helpers
# ======================================================================
def thermal_frame(index, hot_c, shape=(16, 20)):
    temps = np.full(shape, 25.0, dtype=np.float32)
    temps[4:8, 5:9] = hot_c
    codes = oc.encode(temps)
    codes[0, 0] = oc.NO_READING
    lo, hi = oc.scale_codes(oc.SCALE_AUTO, 0, 100, 25.0, float(hot_c))
    meta = {"aoi": (0, 0, shape[1], shape[0]), "format": "Mono16",
            "encoding": "optris_c10", oc.VIEW_KEY: ("Iron", lo, hi)}
    return SimpleNamespace(image=codes, index=index, timestamp_us=index,
                           meta=meta)


def test_a_thermal_video_is_written_frame_by_frame(tmp_path):
    video = oc.ThermalVideo(tmp_path / "v.mp4")
    for n in range(25):
        f = thermal_frame(n, 200.0 + n, shape=(15, 21))
        video.add(f.image, f.meta, 10.0 + n / 50.0)
    assert video.close() == 25
    assert video.fps == pytest.approx(50.0)
    got = cv2.VideoCapture(str(tmp_path / "v.mp4"))
    try:
        assert int(got.get(cv2.CAP_PROP_FRAME_COUNT)) == 25
        ok, first = got.read()
        assert ok and first.shape == (14, 20, 3), "cropped to even sides"
    finally:
        got.release()
    assert oc.is_thermal(thermal_frame(0, 30).meta)
    assert not oc.is_thermal({"aoi": (0, 0, 1, 1)}) and not oc.is_thermal({})


def test_a_short_video_still_gets_its_frames(tmp_path):
    video = oc.ThermalVideo(tmp_path / "v.mp4")
    for n in range(3):
        f = thermal_frame(n, 300.0)
        video.add(f.image, f.meta, n / 10.0)
    assert video.close() == 3 and video.fps == pytest.approx(10.0)


def test_the_summed_picture_is_the_recordings_mean_in_colour():
    frames = [thermal_frame(n, 100.0 + 50 * n).image for n in range(3)]
    total = np.sum([f.astype(np.uint64) for f in frames], axis=0)
    picture = oc.summed_picture(total, 3, "Iron")
    assert picture.shape == (16, 20, 3) and picture.dtype == np.uint8
    hottest = tuple(int(v) for v in picture[5, 6])
    coolest = tuple(int(v) for v in picture[10, 10])
    assert hottest == tuple(oc.lut("Iron")[255])
    assert coolest == tuple(oc.lut("Iron")[0])
    assert tuple(picture[0, 0]) == (0, 0, 0), "never read: black"


# ======================================================================
# The plugin: the line's Basler, an Optris and a NIR camera
# ======================================================================
CAMS = ("cam1", "cam2", "cam3")       # Basler (line), Optris, NIR


def arm_plugin(hardware, **values):
    plugin = BufferPickPlugin()
    handles = {name: SimpleNamespace(
        kind="frame", connected=True,
        facet=(lambda n: hardware if n == "hardware_trigger" else None)
        if name == "cam1" else (lambda n: None)) for name in CAMS}
    plugin.activate(SimpleNamespace(settings=lambda: {},
                                    save_settings=lambda v: None,
                                    say=lambda t: None,
                                    cameras=lambda: handles))
    assert plugin.update_settings(
        {"enabled": True, "mode": core.MODE_ARM, "line": "Line1",
         "line_camera": "cam1", "capture_cameras": "cam1",
         "record_cameras": "cam2,cam3", **values}) == ""
    return plugin


def start_arm_run(plugin, root, run="runA"):
    folders = {name: root / name for name in CAMS}
    gates = {}
    for name, folder in folders.items():
        folder.mkdir(parents=True, exist_ok=True)
        gates[name], _ = gate_wraps.wrap(name, Books(), run, folder, 30.0)
    plan = api.RunPlan(base=run, cameras={
        name: api.RunCamera(name=name, kind="frame", capture={
            "mode": api.MODE_SNAPSHOT}) for name in CAMS})
    assert plugin.check_start(plan) == ""
    plugin.on_run_started(api.RunInfo(run=run, folders=folders))
    return gates, folders


def grey(index):
    return SimpleNamespace(image=np.full((4, 6), index, dtype=np.uint16),
                           index=index, timestamp_us=index, meta={})


def test_captures_and_recordings_go_to_their_own_cameras(tmp_path):
    hardware = FakeLine(level=False)
    plugin = arm_plugin(hardware, capture_before=0, capture_after=1)
    clock = plugin.clock = Clock()
    try:
        gates, folders = start_arm_run(plugin, tmp_path)
        assert plugin.poller is not None
        plugin.poller.stop()                 # the test drives the line
        t = 100.0
        n = 0

        def frames_until(until):
            nonlocal t, n
            while t + 0.01 <= until + 1e-9:
                t += 0.01
                n += 1
                clock.t = t
                gates["cam1"].tag(grey(n))
                gates["cam2"].tag(thermal_frame(n, 100.0 + n))
                gates["cam3"].tag(grey(n))

        def pulse(width):
            start = t + 0.005
            plugin._pulse_level(start, True)
            frames_until(start + width)
            plugin._pulse_level(start + width, False)
            return start

        frames_until(100.1)
        pulse(0.020)                        # arm capture
        frames_until(100.3)
        pulse(0.004)                        # captures at its rising edge
        frames_until(100.5)
        pulse(0.060)                        # arm record
        frames_until(100.7)
        pulse(0.300)                        # the recording: 100.705-101.005
        frames_until(101.2)
        pulse(0.035)                        # nothing
        frames_until(101.5)
        out = plugin.on_run_finished(api.RunInfo(run="runA",
                                                 folders=folders))
        assert plugin.saver.wait(10.0)
        assert out["arm_codes"]["captures"] == 1
        assert out["arm_codes"]["recordings"] == 1
        assert out["arm_codes"]["ignored"] == 1
        assert "1 capture(s), 1 recording(s)" in out["words"]

        picked = {c: folders[c] / "runA_picked" for c in CAMS}
        # the capture: on cam1 only, the frame after the rising edge
        # (100.305 -> frame 31)
        shot = sorted(p.name for p in (picked["cam1"] /
                                       "capture_0001").iterdir())
        assert [s for s in shot if s.startswith("frame_")] == \
            ["frame_31.png"]
        assert not (picked["cam2"] / "capture_0001").exists()
        assert not (picked["cam3"] / "capture_0001").exists()
        # the recording: cam2 and cam3 only, 100.705 to 101.005 ->
        # frames 71..100
        assert not (picked["cam1"] / "window_0002").exists()
        nir = picked["cam3"] / "window_0002"
        nir_frames = sorted(p.name for p in nir.iterdir()
                            if p.name.startswith("frame_"))
        assert len(nir_frames) == 30 and "frame_71.png" in nir_frames
        assert (nir / "max.png").exists() and (nir / "sum.tif").exists()
        assert not (nir / "video.mp4").exists(), "a NIR camera: no video"
        optris = picked["cam2"] / "window_0002"
        assert (optris / "video.mp4").exists()
        assert (optris / "picture.png").exists()
        got = cv2.VideoCapture(str(optris / "video.mp4"))
        try:
            assert int(got.get(cv2.CAP_PROP_FRAME_COUNT)) == 30
        finally:
            got.release()
        beside = folders["cam2"] / "runA_recording_0002.png"
        assert beside.exists(), "the slider / filmstrip / Multicam picture"
        assert beside.read_bytes() == (optris / "picture.png").read_bytes()
        assert not (folders["cam3"] / "runA_recording_0002.png").exists()
        table = rows(picked["cam2"] / core.PICKS_CSV)
        assert table[0]["video_file"] == "video.mp4"
        assert table[0]["picture_file"] == "picture.png"
        assert table[0]["between_got"] == "30"
        # its frames, exactly, as one lossless video, not a PNG each
        assert not [p for p in optris.iterdir()
                    if p.name.startswith("frame_")]
        assert table[0]["frames_file"] == core.FRAMES_FILE
        assert table[0]["frames_saved"] == "30"
        exact = list(oc.read_codes(optris / core.FRAMES_FILE))
        assert len(exact) == 30 and exact[0].dtype == np.uint16
        pulses = rows(picked["cam1"] / core.PULSES_CSV)
        assert [r["taken_as"] for r in pulses] == [
            "Arm capture", "", "Arm record", "", ""]
        assert [r["did"] for r in pulses] == [
            "armed: the next pulse captures", "capture 1",
            "armed: the next pulse records", "recording 2 ended", ""]
        assert pulses[3]["length_ms"] == "300.00"
        assert pulses[4]["ignored"] == "matches no arm code"
    finally:
        plugin.deactivate()


def test_the_recording_picture_can_be_left_out(tmp_path):
    plugin = arm_plugin(FakeLine(), recording_picture=False)
    clock = plugin.clock = Clock()
    try:
        gates, folders = start_arm_run(plugin, tmp_path, "runB")
        plugin.poller.stop()
        assert plugin.window_now(True).startswith("window")
        for n in range(1, 6):
            clock.t = 100.0 + n
            gates["cam2"].tag(thermal_frame(n, 80.0))
        assert plugin.window_now(False).startswith("window")
        plugin.on_run_finished(api.RunInfo(run="runB", folders=folders))
        assert plugin.saver.wait(10.0)
        window = folders["cam2"] / "runB_picked" / "window_0001"
        assert (window / "picture.png").exists()
        assert (window / "video.mp4").exists()
        assert not list(folders["cam2"].glob("*_recording_*.png"))
        assert not (folders["cam1"] / "runB_picked" /
                    "window_0001").exists(), "Start now records on cam2, 3"
    finally:
        plugin.deactivate()


def test_an_arm_that_waits_too_long_is_dropped_by_the_ticker(tmp_path):
    plugin = arm_plugin(FakeLine(), arm_timeout_s=0.5)
    clock = plugin.clock = Clock()
    try:
        start_arm_run(plugin, tmp_path, "runC")
        plugin.poller.stop()
        plugin._pulse_level(100.0, True)
        plugin._pulse_level(100.02, False)
        assert plugin.decoder.armed == core.ARM_CAPTURE
        clock.t = 101.0
        import time
        deadline = time.monotonic() + 3.0
        while plugin.decoder.armed and time.monotonic() < deadline:
            time.sleep(0.05)
        assert plugin.decoder.armed == ""
        assert "dropped" in "\n".join(plugin.pulse_log)
    finally:
        plugin.deactivate()


def test_check_start_refuses_a_camera_that_is_not_buffered(tmp_path):
    plugin = arm_plugin(FakeLine(), record_cameras="cam2,cam9")
    try:
        plan = api.RunPlan(base="r", cameras={
            name: api.RunCamera(name=name, kind="frame", capture={
                "mode": api.MODE_SNAPSHOT}) for name in CAMS})
        why = plugin.check_start(plan)
        assert "cam9 is set to record on" in why
        plugin.update_settings({"record_cameras": "cam2,cam3",
                                "arm_capture_ms": 2})
        assert "at least 5 ms" in plugin.check_start(plan)
    finally:
        plugin.deactivate()


def test_learn_fills_in_the_two_arm_codes():
    plugin = arm_plugin(FakeLine())
    try:
        plugin.learned = [0.021, 0.02, 0.061, 0.06]
        plugin.learn_groups = core.learn_groups(plugin.learned)
        assert "2 kinds of pulse" in plugin.learned_words()
        assert "the learned lengths are set" in plugin.apply_learned()
        assert (plugin.settings.arm_capture_ms,
                plugin.settings.arm_record_ms) == (21.0, 61.0)
        plugin.learn_groups = core.learn_groups([0.005, 0.02, 0.06])
        assert "exactly two" in plugin.apply_learned()
    finally:
        plugin.deactivate()


# ======================================================================
# The window
# ======================================================================
from tests.test_typhon_plugins_classify_panel import qapp  # noqa: E402,F401


def test_the_arm_rows_in_the_window(qapp):
    from typhon_plugins.buffer_pick.panel import BufferPickPanel
    plugin = arm_plugin(FakeLine())
    plugin.update_settings({"mode": core.MODE_PULSES})
    panel = BufferPickPanel(plugin)
    try:
        assert panel.code_rows[core.CODE_START].isVisibleTo(panel)
        assert not panel.code_rows[core.ARM_RECORD].isVisibleTo(panel)
        panel.mode_box.setCurrentText(core.MODE_ARM)
        assert plugin.settings.arm
        assert panel.codes_group.title() == "Arm codes (one wire)"
        assert panel.code_rows[core.ARM_RECORD].isVisibleTo(panel)
        assert not panel.code_rows[core.CODE_START].isVisibleTo(panel)
        assert not panel.gap_box.isVisibleTo(panel)
        assert panel.record_on_edit.isVisibleTo(panel)
        assert panel.recording_picture_box.isVisibleTo(panel)
        assert not panel.port_group.isVisibleTo(panel)
        assert panel.pick_button.text() == "Capture now"
        panel.code_ms[core.ARM_RECORD].setValue(80.0)
        panel.record_on_edit.setText("cam2")
        panel.record_on_edit.editingFinished.emit()
        panel.recording_picture_box.setChecked(False)
        assert plugin.settings.arm_record_ms == 80.0
        assert plugin.settings.record_cameras == "cam2"
        assert plugin.settings.recording_picture is False
        plugin.learn_groups = core.learn_groups([0.02, 0.02, 0.06, 0.06])
        panel.refresh()
        assert panel.use_learned_button.isEnabled()
    finally:
        panel.timer.stop()
        panel.deleteLater()
        plugin.deactivate()
