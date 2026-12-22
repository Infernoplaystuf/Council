"""
The PLC's exposure modes, per camera (Andy, 1 December 2026: "the cxp is
just take an image while the Ace is start exposure and then another signal
to stop exposure"; camera model unsaid, exposure length changing; modes A
and B built together, plugin-only): typhon_plugins/plc/exposure.py.

  * settings: one mode per camera, kept flat in the project;
  * mode A (expose while the PLC's output is on): Start checks the camera
    is Triggered: exact from one of its inputs, says what Typhon cannot
    check, and compares the PLC's exposures with the pictures saved;
  * mode B (start / stop counts): the frames between a start and its stop
    added up (sum, max), a start or stop seen late, the hold, the memory
    limit, max time, the next start before a stop, the files;
  * the PLC's counts read from the simulated PLC;
  * the plugin end to end without a window: a gate from Triggering's
    wrappers, a run, the simulated PLC.

Offscreen, in temporary folders.
"""
from __future__ import annotations

import csv
import os
import sys
import threading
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
from typhon_plugins.buffer_pick import core as files  # noqa: E402
from typhon_plugins.plc import exposure as ex  # noqa: E402
from typhon_plugins.plc import timing  # noqa: E402
from typhon_plugins.plc.plugin import PlcPlugin  # noqa: E402
from typhon_plugins.plc.simulator import SimulatedPlc  # noqa: E402
from typhon_plugins.trigger import gate_wraps  # noqa: E402


# ======================================================================
# Helpers
# ======================================================================
@pytest.fixture(autouse=True)
def _room_for_every_buffer():
    """These tests are about one gate's own Memory limit: the shared
    ceiling (council_core.frame_memory, tests/test_typhon_frame_memory.py)
    is lifted, so gates other tests left open in this process take no share
    of it."""
    from council_core import frame_memory

    frame_memory.set_ceiling(1 << 50)
    yield
    frame_memory.set_ceiling(None)


class Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Books:
    def __init__(self) -> None:
        self.tagged = []

    def tag(self, frame):
        self.tagged.append(frame.index)
        return {"trigger": "1"} if frame.index == 2 else None

    def confirm_saves(self):
        return "confirmed"


def frame(index, value=None, shape=(4, 5), dtype=np.uint16):
    image = np.full(shape, index if value is None else value, dtype=dtype)
    return SimpleNamespace(image=image, index=index, timestamp_us=0, meta={})


def gate_at(clock, tmp_path=None, **values):
    settings = ex.ExposureSettings.from_values(values)
    return ex.ExposureGate("cam1", Books(), "runA", tmp_path, settings,
                           clock=clock)


def feed(gate, clock, at):
    """Frames handed over at the times `at` (index i+1, value i+1)."""
    for i, t in enumerate(at, 1):
        clock.t = t
        gate.tag(frame(i))


def added(gate, now):
    got = []
    done = gate.process(now, lambda w, h: (got.append((w.number,
                                                       h.frame.index)),
                                           ex.add_frame(gate, w, h)))
    return got, done


# ======================================================================
# Settings
# ======================================================================
def test_one_mode_per_camera_kept_flat():
    s = ex.ExposureSettings()
    assert s.mode_of("cam1") == ex.CODE_PULSE and not s.used
    s = s.with_mode("cam2", ex.CODE_WIDTH).with_mode("cam1", ex.CODE_WINDOW)
    assert s.modes == "cam1=window, cam2=width"
    assert s.cameras(ex.CODE_WINDOW) == ("cam1",)
    flat = s.flat()
    assert flat["exp_modes"] == "cam1=window, cam2=width"
    assert all(isinstance(v, (str, int, float, bool)) for v in flat.values())
    again = ex.ExposureSettings.from_flat({**flat, "fan_rpm": 3.0,
                                           "host": "x"})
    assert again == s
    assert again.with_mode("cam2", ex.CODE_PULSE).modes == "cam1=window"
    junk = ex.ExposureSettings.from_values({"modes": "cam1=zzz, =width, x"})
    assert junk.modes == ""


def test_register_problems_are_said():
    plc = timing.PlcSettings()
    s = ex.ExposureSettings()
    assert s.problem(plc, True) == ""
    assert "start and stop registers" in ex.ExposureSettings(
        start_register="").problem(plc, True)
    assert ex.ExposureSettings(start_register="").problem(plc, False) == ""
    assert "must differ" in ex.ExposureSettings(
        start_register="MHR7").problem(plc, True)
    assert "count register" in ex.ExposureSettings(
        start_register="MHR1").problem(plc, True)
    assert "timer register" in ex.ExposureSettings(
        stop_register="MHR5").problem(plc, True)


# ======================================================================
# Mode B: the gate
# ======================================================================
def test_only_the_frames_between_start_and_stop_are_added(tmp_path):
    clock = Clock()
    gate = gate_at(clock, tmp_path)
    feed(gate, clock, [0.9, 1.1, 1.2, 1.5])
    gate.open(1, 1.0, time.time())
    gate.close(1.3)
    got, done = added(gate, now=2.0)
    assert got == [(1, 2), (1, 3)]
    assert [w.number for w in done] == [1]
    w = done[0]
    assert w.frames == 2 and w.first_index == 2 and w.last_index == 3
    assert int(w.total[0, 0]) == 5 and w.total.dtype == np.uint64
    assert int(w.top[0, 0]) == 3
    # the run's own books answered every frame, as without the plugin
    assert gate.books.tagged == [1, 2, 3, 4]
    assert gate.queued() == 0


def test_the_books_answer_is_passed_through():
    gate = gate_at(Clock())
    assert gate.tag(frame(2)) == {"trigger": "1"}
    assert gate.tag(frame(3)) is None
    assert gate.confirm_saves() == "confirmed"


def test_a_start_seen_late_still_gets_its_frames():
    clock = Clock()
    gate = gate_at(clock)
    feed(gate, clock, [1.1, 1.2])
    got, _ = added(gate, now=1.25)
    assert got == [] and gate.queued() == 2, "kept: a start may come"
    gate.open(1, 1.05, time.time())          # seen at the next poll
    gate.close(1.3)
    got, done = added(gate, now=2.0)
    assert got == [(1, 1), (1, 2)] and len(done) == 1


def test_a_frame_waits_until_no_stop_can_leave_it_out():
    clock = Clock()
    gate = gate_at(clock)
    gate.open(1, 1.0, time.time())
    feed(gate, clock, [1.1])
    assert added(gate, now=1.2)[0] == [], "inside the hold"
    assert added(gate, now=1.1 + ex.HOLD_S + 0.01)[0] == [(1, 1)]


def test_frames_long_before_any_start_are_let_go():
    clock = Clock()
    gate = gate_at(clock)
    feed(gate, clock, [1.0, 1.1])
    assert added(gate, now=5.0)[0] == []
    assert gate.queued() == 0


def test_the_next_start_closes_the_open_exposure():
    clock = Clock()
    gate = gate_at(clock)
    feed(gate, clock, [1.1, 1.2, 2.1, 2.2])
    gate.open(1, 1.0, time.time())
    gate.open(2, 2.0, time.time())
    gate.close(2.5)
    got, done = added(gate, now=3.0)
    assert got == [(1, 1), (1, 2), (2, 3), (2, 4)]
    status = {w.number: w.status for w in done}
    assert status == {1: ex.NEXT_START, 2: ex.OK}


def test_over_the_memory_limit_frames_are_let_go_and_counted():
    clock = Clock()
    gate = gate_at(clock, memory_gb=0.05)
    gate._limit = 3 * frame(1).image.nbytes       # three frames' worth
    gate.open(1, 1.0, time.time())
    feed(gate, clock, [1.1, 1.2, 1.3, 1.4, 1.5])
    gate.close(2.0)
    got, done = added(gate, now=3.0)
    w = done[0]
    assert w.left_out == 2 and w.frames == 3
    assert [i for _, i in got] == [3, 4, 5]


def test_a_frame_of_another_size_is_left_out():
    clock = Clock()
    gate = gate_at(clock)
    gate.open(1, 1.0, time.time())
    clock.t = 1.1
    gate.tag(frame(1))
    clock.t = 1.2
    gate.tag(frame(2, shape=(2, 2)))
    gate.close(1.5)
    _, done = added(gate, now=3.0)
    assert done[0].frames == 1 and done[0].left_out == 1


def test_the_run_ended_closes_an_open_exposure():
    clock = Clock()
    gate = gate_at(clock)
    gate.open(1, 1.0, time.time())
    feed(gate, clock, [1.1, 1.2])
    gate.end(1.15)
    assert gate.tag(frame(9)) is None and gate.queued() == 2, \
        "no frames kept once closed"
    got, done = added(gate, now=1.16)
    assert got == [(1, 1)] and done[0].status == ex.RUN_ENDED


# ======================================================================
# Mode B: the files
# ======================================================================
def test_an_exposure_saves_sum_max_and_its_row(tmp_path):
    clock = Clock()
    gate = gate_at(clock, tmp_path, save_frames=True)
    gate.open(1, 1.0, time.time())
    feed(gate, clock, [1.1, 1.2, 1.3])
    gate.close(1.4)
    _, done = added(gate, now=3.0)
    row = ex.save_window(gate, done[0])
    folder = tmp_path / "runA_exposures" / "exposure_0001"
    assert row["status"] == ex.OK and row["frames"] == 3
    assert row["sum_file"] == "sum.tif" and row["sum_type"] == "uint32"
    assert (folder / "sum.tif").exists()
    assert (folder / "sum_preview.png").exists()
    assert (folder / "max.png").exists()
    assert sorted(p.name for p in folder.glob("frame_*.png")) == [
        "frame_1.png", "frame_2.png", "frame_3.png"]
    shape = files.read_tiff((folder / "sum.tif").read_bytes())[0]
    assert shape[:2] == (4, 5)
    with open(tmp_path / "runA_exposures" / ex.CSV_NAME,
              encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["exposure"] == "1" and rows[0]["frames"] == "3"
    assert float(rows[0]["seconds"]) == pytest.approx(0.4)


def test_a_second_exposure_of_the_same_number_never_overwrites(tmp_path):
    for _ in range(2):
        clock = Clock()
        gate = gate_at(clock, tmp_path)
        gate.open(1, 1.0, time.time())
        feed(gate, clock, [1.1])
        gate.close(1.2)
        _, done = added(gate, now=3.0)
        ex.save_window(gate, done[0])
    top = tmp_path / "runA_exposures"
    assert sorted(p.name for p in top.iterdir() if p.is_dir()) == [
        "exposure_0001", "exposure_0001_2"]


def test_an_exposure_with_no_frame_says_so(tmp_path):
    clock = Clock()
    gate = gate_at(clock, tmp_path)
    gate.open(1, 1.0, time.time())
    gate.close(1.01)
    _, done = added(gate, now=3.0)
    row = ex.save_window(gate, done[0])
    assert row["frames"] == 0 and "no frame" in row["note"]


# ======================================================================
# Max time, and one run over several cameras
# ======================================================================
def test_an_exposure_with_no_stop_ends_at_max_time(tmp_path):
    clock = Clock(1.0)
    run = ex.ExposureRun("runA", ex.ExposureSettings(max_s=0.5),
                         clock=clock)
    gate = ex.ExposureGate("cam1", Books(), "runA", tmp_path, run.settings,
                           clock=clock)
    run.add_gate(gate)
    try:
        run.started(1.0, time.time())
        clock.t = 1.2
        gate.tag(frame(1))
        clock.t = 1.7
        gate.tag(frame(2))
        clock.t = 2.0
        run.step()
        assert not run.is_open()
        w = gate.windows[0]
        assert w.status == ex.NO_STOP and w.stop == pytest.approx(1.5)
    finally:
        clock.t = 5.0
        run.finish(5.0)
    out = run.summary()
    assert out["no_stop"] == 1 and out["exposures"] == 1
    assert out["rows"][0]["frames"] == 1 and out["still_saving"] == 0


def test_a_start_reaches_every_camera_and_a_late_gate(tmp_path):
    clock = Clock(1.0)
    run = ex.ExposureRun("runA", ex.ExposureSettings(), clock=clock)
    one = ex.ExposureGate("cam1", Books(), "runA", tmp_path / "c1",
                          run.settings, clock=clock)
    run.add_gate(one)
    try:
        run.started(1.0, time.time())
        two = ex.ExposureGate("cam2", Books(), "runA", tmp_path / "c2",
                              run.settings, clock=clock)
        run.add_gate(two)
        assert two.open_window() is not None, "the open exposure reached it"
        clock.t = 1.1
        one.tag(frame(1))
        two.tag(frame(1))
        run.stopped(1.2)
    finally:
        clock.t = 3.0
        run.finish(5.0)
    assert {r["camera"] for r in run.summary()["rows"]} == {"cam1", "cam2"}
    assert (tmp_path / "c2" / "runA_exposures" / "exposure_0001"
            / "sum.tif").exists()


# ======================================================================
# The PLC's counts
# ======================================================================
def test_when_a_count_rose():
    assert ex.event_time(1.0, 1.01, 0.002) == pytest.approx(1.004)


def test_a_whole_exposure_inside_one_poll_spans_the_poll():
    seen = []
    w = ex.CountWatcher.__new__(ex.CountWatcher)
    w.on_start = lambda t, wall: seen.append(("start", t))
    w.on_stop = lambda t: seen.append(("stop", t))
    w.is_open = lambda: False
    w._clock = time.perf_counter
    w.starts = w.stops = w.merged = 0
    w._step(1, 1, 1.0, 1.01, 0.0)
    assert seen == [("start", 1.0), ("stop", 1.01)]
    seen.clear()
    w.is_open = lambda: True
    w._step(1, 1, 2.0, 2.01, 0.0)
    assert [k for k, _ in seen] == ["stop", "start"]
    w._step(3, 0, 3.0, 3.01, 0.0)
    assert w.merged == 2


def test_the_counts_are_read_from_the_simulated_plc():
    plugin = PlcPlugin()
    plugin.settings = timing.PlcSettings(simulated=True, poll_ms=2.0)
    events = []
    try:
        sim = plugin._ensure_sim()
        sim.belt_running = False
        watcher = ex.CountWatcher(
            plugin.make_link, plugin.settings, ex.ExposureSettings(),
            lambda t, wall: events.append(("start", t)),
            lambda t: events.append(("stop", t)),
            lambda: bool(events) and events[-1][0] == "start").start()
        try:
            time.sleep(0.1)
            began = sim.exposure_start()
            time.sleep(0.2)
            ended = sim.exposure_stop()
            deadline = time.monotonic() + 3
            while len(events) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            watcher.stop()
        assert [k for k, _ in events] == ["start", "stop"]
        assert abs(events[0][1] - began) < 0.05
        assert abs(events[1][1] - ended) < 0.05
        assert watcher.summary()["starts"] == 1
    finally:
        plugin._stop_sim()


# ======================================================================
# The plugin
# ======================================================================
def _plan(**cams):
    return api.RunPlan(base="r", cameras={
        name: api.RunCamera(name=name, kind="frame", capture=capture)
        for name, capture in cams.items()})


EXACT_LINE = {"mode": api.MODE_EXACT, "source": "Line1"}
EXACT_CXP = {"mode": api.MODE_EXACT, "source": "CxpTrigger0"}
SNAPSHOT = {"mode": api.MODE_SNAPSHOT, "source": "Software"}
CONTINUOUS = {"mode": api.MODE_CONTINUOUS}


def test_start_checks_each_cameras_mode():
    plugin = PlcPlugin()
    plugin.settings = timing.PlcSettings(simulated=True)
    # one picture per pulse: nothing checked, whatever the capture
    assert plugin.check_start(_plan(cam1=CONTINUOUS)) == ""
    plugin.exposure = ex.ExposureSettings().with_mode("cam2", ex.CODE_WIDTH)
    assert plugin.check_start(_plan(cam1=EXACT_CXP, cam2=EXACT_LINE)) == ""
    said = plugin.check_start(_plan(cam2=SNAPSHOT))
    assert "cam2" in said and "Triggered: exact" in said
    said = plugin.check_start(_plan(cam2={"mode": api.MODE_EXACT,
                                          "source": "Software"}))
    assert "Line1" in said
    plugin.exposure = plugin.exposure.with_mode("cam1", ex.CODE_WINDOW)
    assert plugin.check_start(_plan(cam1=SNAPSHOT, cam2=EXACT_LINE)) == ""
    said = plugin.check_start(_plan(cam1=CONTINUOUS))
    assert "Triggered: snapshot" in said
    plugin.settings = timing.PlcSettings(simulated=False, host="")
    assert "PLC's address" in plugin.check_start(_plan(cam1=SNAPSHOT))
    plugin.settings = timing.PlcSettings(simulated=True)
    plugin.exposure = ex.ExposureSettings(
        stop_register="").with_mode("cam1", ex.CODE_WINDOW)
    assert "start and stop registers" in plugin.check_start(
        _plan(cam1=SNAPSHOT))


def _activated(tmp_path, said, **values):
    plugin = PlcPlugin()
    kept = {}
    ctx = SimpleNamespace(
        settings=lambda: dict(kept), save_settings=kept.update,
        say=said.append, cameras=lambda: {
            "cam1": SimpleNamespace(kind="frame"),
            "cam2": SimpleNamespace(kind="frame"),
            "cam3": SimpleNamespace(kind="event")},
        call_in_ui=lambda fn: fn(), active_camera=lambda: "cam1",
        capture_setup=lambda cam=None: None,
        data_dir=lambda: tmp_path)
    plugin.activate(ctx)
    plugin.update_settings({"simulated": True, "poll_ms": 2.0, **values})
    return plugin, kept


def test_only_a_start_stop_camera_is_wrapped(tmp_path):
    said = []
    plugin, kept = _activated(tmp_path, said)
    try:
        assert plugin.frame_cameras() == ["cam1", "cam2"]
        assert plugin.set_exposure_mode("cam1", ex.CODE_WINDOW) == ""
        assert kept["exp_modes"] == "cam1=window"
        books1, books2 = Books(), Books()
        gate1, _ = gate_wraps.wrap("cam1", books1, "run1", tmp_path, 30.0)
        gate2, _ = gate_wraps.wrap("cam2", books2, "run1", tmp_path, 30.0)
        assert isinstance(gate1, ex.ExposureGate)
        assert gate2 is books2
    finally:
        plugin.deactivate()
    assert "typhon.plc" not in gate_wraps.registered()


def test_a_run_adds_up_the_frames_between_the_plcs_start_and_stop(
        tmp_path):
    said = []
    plugin, _ = _activated(tmp_path, said)
    stop_frames = threading.Event()
    try:
        sim = plugin._ensure_sim()
        sim.belt_running = False
        plugin.set_exposure_mode("cam1", ex.CODE_WINDOW)
        plugin.set_exposure_mode("cam2", ex.CODE_WIDTH)
        folder = tmp_path / "cam1"
        gate, problem = gate_wraps.wrap("cam1", Books(), "runA", folder,
                                        30.0)
        assert problem == "" and isinstance(gate, ex.ExposureGate)
        run = api.RunInfo(run="runA", folders={"cam1": folder,
                                               "cam2": tmp_path / "cam2"})
        plugin.on_run_started(run)
        assert any("TriggerWidth" in s for s in said), said

        def camera():
            n = 0
            while not stop_frames.is_set():
                n += 1
                gate.tag(frame(n, value=10))
                time.sleep(0.02)

        t = threading.Thread(target=camera, daemon=True)
        t.start()
        time.sleep(0.2)
        sim.exposure_start()
        time.sleep(0.4)
        sim.exposure_stop()
        time.sleep(ex.HOLD_S + 0.3)
        stop_frames.set()
        t.join(2)
        out = plugin.on_run_finished(api.RunInfo(
            run="runA", folders=run.folders,
            counts={"cam2": {"frames_saved": 0}}))
        block = out["exposure"]
        assert block["exposures"] == 1 and block["plc"]["starts"] == 1
        assert "cam2 saved 0 picture(s) for 1 exposure(s)" in block["words"]
        deadline = time.monotonic() + 10
        sums = []
        while not sums and time.monotonic() < deadline:
            sums = list(folder.rglob("sum.tif"))
            time.sleep(0.05)
        assert sums, list(folder.rglob("*"))
        rows = list(csv.DictReader(open(
            folder / "runA_exposures" / ex.CSV_NAME, encoding="utf-8")))
        frames = int(rows[0]["frames"])
        # about 0.4 s of frames at 50 a second, give or take a poll
        assert 15 <= frames <= 25, rows[0]
        assert rows[0]["status"] == ex.OK
    finally:
        stop_frames.set()
        plugin.deactivate()


# ======================================================================
# The window's section
# ======================================================================
def test_the_window_sets_each_cameras_mode(tmp_path):
    from PySide6.QtWidgets import QApplication

    from typhon_plugins.plc.exposure_panel import ExposurePanel

    app = QApplication.instance() or QApplication([])
    said = []
    plugin, kept = _activated(tmp_path, said)
    try:
        panel = ExposurePanel(plugin)
        assert list(panel.combos) == ["cam1", "cam2"], "frame cameras only"
        box = panel.combos["cam2"]
        assert box.currentData() == ex.CODE_PULSE
        box.setCurrentIndex(ex.CODES.index(ex.CODE_WINDOW))
        assert plugin.exposure.mode_of("cam2") == ex.CODE_WINDOW
        assert kept["exp_modes"] == "cam2=window"
        panel.max_s.setValue(12.5)
        panel.save_frames.setChecked(True)
        assert plugin.exposure.max_s == 12.5 and kept["exp_save_frames"]
        panel.stop_register.setText("MHR1")
        panel.save()
        assert "count register" in panel.info.text()
        panel.stop_register.setText("MHR7")
        panel.save()
        assert panel.info.text() == ""
        panel.list_cameras()
        assert panel.combos["cam2"].currentData() == ex.CODE_WINDOW
        panel.deleteLater()
        app.processEvents()
    finally:
        plugin.deactivate()


# ======================================================================
# End to end: Typhon (plugins), a simulated camera, the simulated PLC
# ======================================================================
from tests.test_typhon_plugins_classify_panel import (  # noqa: E402,F401
    built, pump, qapp, ui)

PLC = "typhon.plc"


def test_a_real_run_adds_up_the_frames_between_start_and_stop(
        ui, monkeypatch, tmp_path):
    import frame_camera
    from council_core import triggered as tg
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    strip.switch(PLC, True)
    try:
        strip.buttons[PLC].click()
        panel = strip.windows[PLC].inner
        plugin = panel.plugin
        plugin.update_settings({"simulated": True, "poll_ms": 2.0})
        sim = plugin._ensure_sim()
        sim.belt_running = False
        rows = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows, "frame"))
        cams = plugin.frame_cameras()
        assert cams, "the simulated camera is listed"
        plugin.set_exposure_mode(cams[0], ex.CODE_WINDOW)
        panel.exposure_panel.list_cameras()
        assert panel.exposure_panel.combos[cams[0]].currentData() == \
            ex.CODE_WINDOW
        for key, value in ((tg.MODE_KEY, tg.MODE_SNAPSHOT),
                           (tg.SOURCE_KEY, tg.SOFTWARE)):
            assert frame_camera.set_camera_setting(key, value)["ok"]
        folder = tmp_path / "frames"
        said = frame_camera.start(str(folder))
        assert pump(10.0, until=lambda: plugin.exp_run is not None and any(
            g.frames_seen >= 5 for g in plugin.exp_run.gates.values())), said
        sim.exposure_start()
        pump(0.6)
        sim.exposure_stop()
        pump(ex.HOLD_S + 0.4)
        frame_camera.stop()
        deadline = time.monotonic() + 10
        sums = []
        while not sums and time.monotonic() < deadline:
            sums = list(folder.rglob("sum.tif"))
            pump(0.05)
        assert sums, sorted(str(p) for p in folder.rglob("*"))
        table = next(folder.rglob(ex.CSV_NAME))
        row = list(csv.DictReader(open(table, encoding="utf-8")))[0]
        assert int(row["frames"]) >= 2 and row["status"] == ex.OK, row
        assert plugin.exp_last.get("exposures") == 1
    finally:
        frame_camera.disconnect()
        strip.switch(PLC, False)
