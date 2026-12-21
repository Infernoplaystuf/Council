"""
Buffer and pick's pulse codes (Andy, 21 December 2026: an RTC card's layer
signals on ONE wire into a Basler ace's input line, "capture now", "start
acquisition" and "end acquisition" told apart by how long each pulse is;
the lengths the user's to change): typhon.buffer_pick, mode
core.MODE_PULSES.

  * the codes: lengths and tolerances, overlap refused, classifying;
  * the decoder: on/off into pulses, the least gap, a line already on;
  * Learn: lengths grouped, three groups made into codes;
  * the buffer's lag: a pulse known only when it ends still acts from
    when it STARTED (capture's frame, a window's first and last frame);
  * the plugin with a stand-in line (level read, and the edge-count
    fallback), pulses.csv, the end-of-run record;
  * the window's rows.

Offscreen, in temporary folders. No real camera.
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
from typhon_plugins.buffer_pick import core  # noqa: E402
from typhon_plugins.buffer_pick.plugin import (  # noqa: E402
    BufferPickPlugin, LinePoller)
from typhon_plugins.trigger import gate_wraps  # noqa: E402


# ======================================================================
# Helpers
# ======================================================================
class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


class Books:
    def __init__(self) -> None:
        self.summary = {"triggers": 0}

    def tag(self, frame):
        return None


class ListSaver:
    def __init__(self) -> None:
        self.got = []
        self.calls = []

    def put(self, gate, pick):
        self.got.append(pick)

    def put_call(self, fn):
        self.calls.append(fn)


def frame(index):
    return SimpleNamespace(image=np.full((4, 5), index, dtype=np.uint16),
                           index=index, timestamp_us=index * 10, meta={})


def pulses_settings(**values):
    return core.PickSettings.from_values({"mode": core.MODE_PULSES,
                                          "line": "Line1", "enabled": True,
                                          **values})


def gate_with(clock, **values):
    saver = ListSaver()
    gate = core.BufferGate("cam1", Books(), "run1", None,
                           pulses_settings(**values), saver, clock=clock)
    return gate, saver


def tag_at(gate, clock, index, t):
    clock.t = t
    gate.tag(frame(index))


# ======================================================================
# The codes
# ======================================================================
def test_the_default_codes_are_told_apart_by_length():
    s = pulses_settings()
    assert s.pulses and s.from_line and not s.uses_serial and not s.window
    assert s.problem() == ""
    assert s.classify(0.005) == core.CODE_CAPTURE
    assert s.classify(0.0031) == core.CODE_CAPTURE          # 5 ms -40%
    assert s.classify(0.020) == core.CODE_START
    assert s.classify(0.050) == core.CODE_END
    assert s.classify(0.059) == core.CODE_END               # 50 ms +20%
    assert s.classify(0.010) == "", "between capture and start: none"
    assert s.classify(0.090) == "", "too long: none"
    assert "capture now 5 ms" in s.words() and "Line1" in s.words()


def test_the_user_sets_the_lengths_and_tolerances():
    s = pulses_settings(capture_ms=2, start_ms=8, end_ms=30)
    assert "at least 5 ms" in s.problem()
    s = pulses_settings(capture_ms=10, capture_tol=50, start_ms=14,
                        start_tol=10)
    assert "overlap" in s.problem()
    s = pulses_settings(capture_ms=10, start_ms=12)
    assert "less than 3 ms apart" in s.problem()
    s = pulses_settings(capture_ms=100, capture_tol=10, start_ms=10,
                        start_tol=10, end_ms=30, end_tol=10)
    assert s.problem() == "", "any order: the shortest need not be capture"
    assert s.classify(0.1) == core.CODE_CAPTURE
    assert s.classify(0.01) == core.CODE_START
    s = pulses_settings(capture_ms=5, capture_tol=70)
    assert "keep it above 2 ms" in s.problem()
    s = pulses_settings(capture_before=0, capture_after=0)
    assert "save nothing" in s.problem()
    again = core.PickSettings.from_values(
        pulses_settings(start_ms=25.5, end_tol=12).values())
    assert (again.start_ms, again.end_tol) == (25.5, 12.0)
    assert core.PickSettings.from_values(
        {"capture_tol": 400}).capture_tol == 95.0


def test_the_lag_covers_the_longest_code():
    s = pulses_settings()
    assert s.decision_lag() == pytest.approx(0.060 + core.DECIDE_MARGIN_S)
    assert core.PickSettings(mode=core.MODE_WINDOW).decision_lag() == 0.0


# ======================================================================
# The decoder
# ======================================================================
def feed_pulse(decoder, start, width):
    assert decoder.feed(start, True) is None
    return decoder.feed(start + width, False)


def test_pulses_are_decoded_when_they_end():
    d = core.PulseDecoder(pulses_settings())
    p = feed_pulse(d, 1.0, 0.0052)
    assert p.code == core.CODE_CAPTURE and p.t_start == 1.0
    assert "5.2 ms pulse: Capture now" == p.words()
    assert feed_pulse(d, 1.1, 0.021).code == core.CODE_START
    assert feed_pulse(d, 1.2, 0.049).code == core.CODE_END
    odd = feed_pulse(d, 1.3, 0.012)
    assert odd.code == "" and odd.ignored == "matches no code"
    assert d.counts == {"capture": 1, "start": 1, "end": 1}
    assert d.ignored == 1
    assert d.feed(1.4, False) is None, "no change, no pulse"


def test_a_pulse_too_soon_after_the_last_is_ignored():
    d = core.PulseDecoder(pulses_settings(min_gap_ms=10))
    feed_pulse(d, 1.0, 0.005)
    close = feed_pulse(d, 1.009, 0.005)
    assert close.code == "" and "under the 10 ms gap" in close.ignored
    assert feed_pulse(d, 1.030, 0.005).code == core.CODE_CAPTURE
    d = core.PulseDecoder(pulses_settings(min_gap_ms=0))
    feed_pulse(d, 1.0, 0.005)
    assert feed_pulse(d, 1.006, 0.005).code == core.CODE_CAPTURE


def test_a_line_already_on_at_start_is_not_a_pulse():
    d = core.PulseDecoder(pulses_settings(), on_at_start=True, t0=5.0)
    p = d.feed(5.02, False)
    assert p.code == "" and "already on" in p.ignored
    assert feed_pulse(d, 5.1, 0.02).code == core.CODE_START


# ======================================================================
# Learn
# ======================================================================
def test_learned_lengths_make_three_codes():
    widths = [0.0049, 0.0051, 0.0050, 0.0201, 0.0199, 0.0203, 0.0497,
              0.0502]
    groups = core.learn_groups(widths)
    assert [g["ms"] for g in groups] == [5.0, 20.1, 50.2]
    assert [g["count"] for g in groups] == [3, 3, 2]
    values = core.learned_settings(groups)
    s = pulses_settings(**values)
    assert s.problem() == ""
    assert (s.capture_ms, s.start_ms, s.end_ms) == (5.0, 20.1, 50.2)
    for w in widths:
        assert s.classify(w)
    assert core.learned_settings(groups[:2]) == {}


def test_close_lengths_learn_narrow_tolerances():
    groups = core.learn_groups([0.008, 0.008, 0.012, 0.012, 0.016, 0.016])
    assert [g["ms"] for g in groups] == [8.0, 12.0, 16.0]
    s = pulses_settings(**core.learned_settings(groups))
    assert s.problem() == "", s.problem()


# ======================================================================
# The buffer's lag: acting from the pulse's start
# ======================================================================
def test_capture_keeps_the_frame_from_the_pulse_start_on():
    clock = Clock()
    gate, saver = gate_with(clock, capture_before=1, capture_after=1)
    assert gate.lag == pytest.approx(0.11)
    for i in range(1, 6):                       # a frame every 10 ms
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    # A capture pulse started at 100.035 and is known at 100.05.
    gate.pick(1, "capture", t=100.035, before=1, after=1, kind="capture")
    for i in range(6, 25):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    assert len(saver.got) == 1
    pick = saver.got[0]
    assert pick.kind == "capture"
    assert [h.frame.index for h in pick.before] == [3]
    assert [h.frame.index for h in pick.after] == [4], \
        "the first frame after the pulse started, not after it was known"


def test_a_capture_known_late_still_gets_its_frame():
    clock = Clock()
    gate, saver = gate_with(clock, capture_before=0, capture_after=1)
    for i in range(1, 30):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    # known 0.165 s after it started: frame 13 is already past the lag,
    # but still in the buffer
    gate.pick(1, "capture", t=100.125, before=0, after=1, kind="capture")
    assert [h.frame.index for h in saver.got[0].after] == [13]


def test_a_window_runs_from_start_pulse_to_end_pulse():
    clock = Clock()
    gate, saver = gate_with(clock)
    for i in range(1, 6):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    gate.open_window(1, "start", t=100.042)     # known at 100.06
    for i in range(6, 12):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    gate.close_window("end", t=100.095)         # known at 100.15
    for i in range(12, 40):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    assert not gate._windows, "finished once the frames after its end came"
    sent = [c for c in saver.calls]
    # every frame sent is written by the WindowJob: run them
    written = []
    win_job = None
    for call in sent:
        cell = call.__closure__
        if cell:
            for c in cell:
                v = c.cell_contents
                if isinstance(v, core.Held):
                    written.append(v.frame.index)
                if isinstance(v, core.WindowJob):
                    win_job = v
    assert written == [5, 6, 7, 8, 9]
    assert win_job is not None and win_job.window.between_got == 5
    assert win_job.window.after_got == 0


def test_frames_wait_for_the_lag_and_go_at_the_end_of_the_run():
    clock = Clock()
    gate, saver = gate_with(clock)
    tag_at(gate, clock, 1, 100.0)
    gate.open_window(1, "start", t=99.99)
    tag_at(gate, clock, 2, 100.01)
    assert len(gate._pending) == 2 and not saver.calls
    gate.close(why="the run ended")
    assert not gate._pending
    assert len(saver.calls) == 3, "two frames, then the window's close"


def test_the_buffer_keeps_frames_through_the_lag():
    clock = Clock()
    gate, _ = gate_with(clock, capture_before=2, capture_after=1)
    for i in range(1, 50):
        tag_at(gate, clock, i, 100.0 + i * 0.01)
    held, _ = gate.held()
    assert held >= 2 + 22, "before frames plus every frame in twice the lag"
    pick = gate.pick(1, "c", t=100.0 + 40 * 0.01 + 0.005, before=2,
                     after=1, kind="capture")
    assert [h.frame.index for h in pick.before] == [39, 40]


def test_the_other_modes_have_no_lag():
    clock = Clock()
    saver = ListSaver()
    gate = core.BufferGate("cam1", Books(), "r", None,
                           core.PickSettings(mode=core.MODE_WINDOW),
                           saver, clock=clock)
    assert gate.lag == 0.0
    gate.open_window(1, "s")
    tag_at(gate, clock, 1, 100.01)
    assert len(saver.calls) == 1 and not gate._pending


# ======================================================================
# The plugin
# ======================================================================
class FakeLine:
    """A camera's hardware_trigger facet: a line whose level is read (or,
    `level_known=False`, only its edges watched)."""

    def __init__(self, level=False, level_known=True):
        self.level = level
        self.level_known = level_known
        self.watching = None

    def can_watch(self):
        return True

    def lines(self):
        return ("Line1", "Line3")

    def states(self, lines=()):
        value = self.level if self.level_known else None
        return {l: value for l in (lines or ("Line1", "Line3"))}

    def watch(self, lines, fire, edge="RisingEdge"):
        self.watching = SimpleNamespace(lines=tuple(lines), fire=fire,
                                        edge=edge, note="", error="",
                                        stopped=False)
        self.watching.stop = lambda: setattr(self.watching, "stopped", True)
        return self.watching


def pulse_plugin(hardware, **values):
    plugin = BufferPickPlugin()
    handles = {"cam1": SimpleNamespace(kind="frame", connected=True,
                                       facet=lambda n: hardware
                                       if n == "hardware_trigger" else None)}
    plugin.activate(SimpleNamespace(settings=lambda: {},
                                    save_settings=lambda v: None,
                                    say=lambda t: None,
                                    cameras=lambda: handles))
    plugin.update_settings({"enabled": True, "mode": core.MODE_PULSES,
                            "line": "Line1", **values})
    return plugin


def start_run(plugin, folder, run="runP"):
    gate, _ = gate_wraps.wrap("cam1", Books(), run, folder, 30.0)
    plan = api.RunPlan(base=run, cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame", capture={
            "mode": api.MODE_SNAPSHOT})})
    assert plugin.check_start(plan) == ""
    plugin.on_run_started(api.RunInfo(run=run, folders={"cam1": folder}))
    return gate


def rows(path):
    with open(path, encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_the_plugin_acts_on_each_code_from_its_start(tmp_path):
    hardware = FakeLine(level=False)
    plugin = pulse_plugin(hardware, capture_before=0, capture_after=1)
    clock = plugin.clock = Clock()
    try:
        gate = start_run(plugin, tmp_path)
        assert plugin.poller is not None and plugin.watcher is None
        plugin.poller.stop()                 # the test drives the line
        t = 100.0
        n = 0

        def frames_until(until):
            nonlocal t, n
            while t + 0.01 <= until + 1e-9:
                t += 0.01
                n += 1
                clock.t = t
                gate.tag(frame(n))

        def pulse(width):
            start = t + 0.005
            plugin._pulse_level(start, True)
            frames_until(start + width)
            plugin._pulse_level(start + width, False)
            return start

        frames_until(100.1)
        pulse(0.005)                        # capture
        frames_until(100.3)
        pulse(0.020)                        # start
        frames_until(100.5)
        pulse(0.050)                        # end
        frames_until(100.7)
        pulse(0.012)                        # none
        frames_until(101.0)
        assert plugin.pulses == 4
        out = plugin.on_run_finished(api.RunInfo(run="runP",
                                                 folders={"cam1": tmp_path}))
        assert plugin.saver.wait(5.0)
        assert out["pulses"] == {"seen": 4, "ignored": 1, "capture": 1,
                                 "start": 1, "end": 1}
        assert "1 capture, 1 start, 1 end, 1 ignored" in out["words"]
        picked = tmp_path / "runP_picked"
        capture = sorted(p.name for p in (picked / "capture_0001").iterdir())
        assert [c for c in capture if c.startswith("frame_")] == \
            ["frame_11.png"], "the frame after the capture pulse started"
        window = sorted(p.name for p in (picked / "window_0002").iterdir()
                        if p.name.startswith("frame_"))
        # start at 100.305 -> first frame 100.31 (31); end at 100.505 ->
        # last frame 100.50 (50)
        assert window[0] == "frame_31.png" and len(window) == 20
        assert "frame_50.png" in window and "frame_51.png" not in window
        table = rows(picked / core.PULSES_CSV)
        assert [r["taken_as"] for r in table] == [
            "Capture now", "Start acquisition", "End acquisition", ""]
        assert [r["did"] for r in table[:3]] == [
            "capture 1", "window 2 started", "window 2 stopped"]
        assert table[3]["ignored"] == "matches no code"
        assert table[0]["length_ms"] == "5.00"
        kinds = [r["kind"] for r in rows(picked / core.PICKS_CSV)]
        assert kinds == ["capture", "window"]
    finally:
        plugin.deactivate()


def test_a_start_while_open_and_an_end_while_shut_are_ignored(tmp_path):
    plugin = pulse_plugin(FakeLine())
    plugin.clock = Clock()
    try:
        start_run(plugin, tmp_path)
        plugin.poller.stop()
        plugin._pulse(core.Pulse(100.0, 100.05, core.CODE_END))
        plugin._pulse(core.Pulse(100.1, 100.12, core.CODE_START))
        plugin._pulse(core.Pulse(100.2, 100.22, core.CODE_START))
        log = "\n".join(plugin.pulse_log)
        assert "End acquisition -> ignored: no window is open" in log
        assert "-> window 1 started" in log
        assert "ignored: a window is open already" in log
    finally:
        plugin.deactivate()


def test_the_line_is_read_on_a_thread_of_its_own(tmp_path):
    hardware = FakeLine(level=False)
    seen = []
    poller = LinePoller(hardware, "Line1", True,
                        lambda t, on: seen.append(on), poll_s=0.0005)
    assert poller.start()
    try:
        hardware.level = True
        deadline = time.monotonic() + 5
        while not seen and time.monotonic() < deadline:
            time.sleep(0.005)
        hardware.level = False
        while len(seen) < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert seen == [True, False]
        assert poller.reads > 0 and "Line1 read" in poller.note
    finally:
        poller.stop()
    low = LinePoller(FakeLine(level=False), "Line1", False,
                     lambda t, on: None)
    assert low.read() is True, "active low: a low line is on"
    assert not LinePoller(FakeLine(level_known=False), "Line1", True,
                          lambda t, on: None).start()


def test_a_line_with_no_level_falls_back_to_its_edges(tmp_path):
    hardware = FakeLine(level_known=False)
    plugin = pulse_plugin(hardware)
    clock = plugin.clock = Clock()
    try:
        start_run(plugin, tmp_path)
        assert plugin.poller is None
        assert hardware.watching.edge == "AnyEdge"
        clock.t = 100.0
        hardware.watching.fire("Line1")
        clock.t = 100.02
        hardware.watching.fire("Line1")
        assert plugin.window == 1, "a 20 ms pulse: start"
        assert "edges are counted" in "\n".join(plugin.log)
    finally:
        plugin.deactivate()
    assert hardware.watching.stopped


def test_check_start_refuses_codes_that_overlap(tmp_path):
    plugin = pulse_plugin(FakeLine(), start_ms=9, start_tol=50)
    plan = api.RunPlan(base="r", cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame",
                              capture={"mode": api.MODE_SNAPSHOT})})
    try:
        assert "overlap" in plugin.check_start(plan)
    finally:
        plugin.deactivate()


def test_learn_times_the_line_and_fills_in_the_codes(tmp_path):
    plugin = pulse_plugin(FakeLine(), capture_ms=30, start_ms=60,
                          end_ms=90)
    try:
        assert "timing pulses on cam1 Line1" in plugin.learn(5)
        assert plugin.learning
        plugin.learner.stop()                    # the test sends pulses
        for start, width in ((1.0, 0.004), (1.1, 0.0041), (1.2, 0.015),
                             (1.3, 0.0152), (1.4, 0.04), (1.5, 0.041)):
            plugin._learn_level(start, True)
            plugin._learn_level(start + width, False)
        said = plugin.finish_learning()
        assert said.startswith("3 kinds of pulse")
        assert not plugin.learning
        # set, but a 4 ms capture is refused: the card must send 5 ms or
        # more
        assert "at least 5 ms" in plugin.apply_learned()
        s = plugin.settings
        assert (s.capture_ms, s.start_ms, s.end_ms) == (4.1, 15.2, 41.0)
    finally:
        plugin.deactivate()


def test_learn_needs_a_line_with_a_level():
    plugin = pulse_plugin(FakeLine(level_known=False))
    try:
        assert "Learn needs a camera input line" in plugin.learn(5)
        assert not plugin.learning
        plugin.learn_groups = core.learn_groups([0.005, 0.02])
        assert plugin.apply_learned() == "learn three kinds of pulse first"
    finally:
        plugin.deactivate()


# ======================================================================
# The window
# ======================================================================
from tests.test_typhon_plugins_classify_panel import qapp  # noqa: E402,F401


def test_the_pulse_rows_in_the_window(qapp):
    from typhon_plugins.buffer_pick.panel import BufferPickPanel
    plugin = pulse_plugin(FakeLine())
    plugin.update_settings({"mode": core.MODE_AROUND})
    panel = BufferPickPanel(plugin)
    try:
        assert not panel.codes_group.isVisibleTo(panel)
        panel.mode_box.setCurrentText(core.MODE_PULSES)
        assert plugin.settings.pulses
        assert panel.codes_group.isVisibleTo(panel)
        assert not panel.port_group.isVisibleTo(panel)
        assert panel.pick_button.text() == "Capture now"
        assert panel.start_button.isVisibleTo(panel)
        panel.code_ms[core.CODE_START].setValue(25.0)
        panel.code_tol[core.CODE_END].setValue(15.0)
        panel.gap_box.setValue(8.0)
        assert (plugin.settings.start_ms, plugin.settings.end_tol,
                plugin.settings.min_gap_ms) == (25.0, 15.0, 8.0)
        assert panel.cap_after_box.suffix() == " frames"
        assert not panel.use_learned_button.isEnabled()
        plugin.learn_groups = core.learn_groups(
            [0.006, 0.006, 0.02, 0.02, 0.05, 0.05])
        panel.refresh()
        assert panel.use_learned_button.isEnabled()
        panel.use_learned()
        assert panel.code_ms[core.CODE_CAPTURE].value() == 6.0
        plugin.pulse_log.append("pulse 1: 5.0 ms pulse: Capture now")
        panel.refresh()
        assert "Capture now" in panel.pulses_view.toPlainText()
    finally:
        panel.timer.stop()
        panel.deleteLater()
        plugin.deactivate()
