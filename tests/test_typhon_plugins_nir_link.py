"""
NIR trigger helper (Andy, 17 December 2026: "link triggers together ... one
trigger for one camera to start acquisition for a NIR camera, a different
trigger for the other camera for the end acquisition ... then the summation
and max on the images acquired"; or every trigger of one camera switching
the NIR camera, X = start, O = stop, XOXOXO): typhon.nir_link.

  * optional: built in, off in a new project; plugin-only (it reads source
    cameras' books and wraps only the NIR camera's gate, which changes
    nothing the run saves);
  * the links (start on / stop on / toggle) and what each trigger does;
  * the Watch seeing every trigger of a camera's books, in order;
  * windows from cross-camera and toggle triggers, max and sum saved in
    <run>_nir/window_NNNN with windows.csv;
  * Start refused for a link the run cannot serve;
  * end to end in the real Typhon (plugins) window with a simulated camera
    toggling its own window by Capture now.

Offscreen, in temporary folders.
"""
from __future__ import annotations

import csv
import os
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
from typhon_plugins.buffer_pick import core as bp  # noqa: E402
from typhon_plugins.nir_link import core  # noqa: E402
from typhon_plugins.nir_link.plugin import (  # noqa: E402
    PLUGIN_ID, NirLinkPlugin)
from typhon_plugins.trigger import gate_wraps  # noqa: E402

NL = PLUGIN_ID


# ======================================================================
# Helpers
# ======================================================================
class Books:
    """A triggered run's books: counts its triggers; tag answers None."""

    def __init__(self) -> None:
        self.counts = {"triggers": 0}
        self.tagged = []

    def fire(self, n=1):
        self.counts["triggers"] += n

    def tag(self, frame):
        self.tagged.append(frame.index)
        return None


def frame(index, value=None, shape=(4, 5), dtype=np.uint16):
    image = np.full(shape, index if value is None else value, dtype=dtype)
    return SimpleNamespace(image=image, index=index, timestamp_us=index * 10,
                           meta={})


class Ctx:
    def __init__(self, values=None, cameras=("cam1", "cam2", "cam3")):
        self.values = dict(values or {})
        self.said = []
        self.handles = {c: SimpleNamespace(kind="frame", connected=True)
                        for c in cameras}

    def settings(self):
        return dict(self.values)

    def save_settings(self, values):
        self.values = dict(values)

    def cameras(self):
        return self.handles

    def say(self, text):
        self.said.append(text)


def plugin_with(**values):
    plugin = NirLinkPlugin()
    plugin.activate(Ctx({"enabled": True, **values}))
    return plugin


def run_of(plugin, tmp_path, run="run1", cameras=("cam1", "cam2", "cam3")):
    """Start a run: each camera's books through the plugin's wrap. The
    books and gates by camera."""
    books, gates = {}, {}
    for cam in cameras:
        books[cam] = Books()
        gates[cam] = plugin.wrap(cam, books[cam], run, tmp_path / cam, 30.0)
    plugin.on_run_started(api.RunInfo(run=run))
    return books, gates


def poll(plugin):
    """What the Watch's thread does every millisecond, done now."""
    plugin.watch.poll()


def feed(gate, first, last):
    for i in range(first, last + 1):
        gate.tag(frame(i))


def rows(folder, run="run1"):
    with open(folder / f"{run}_nir" / "windows.csv", newline="",
              encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture(autouse=True)
def _no_wrapper_left():
    yield
    gate_wraps.unregister(NL)


# ======================================================================
# Built in, optional, plugin-only
# ======================================================================
def test_it_is_built_in_but_not_run_by_a_new_project():
    assert NL in dict(ph.BUILTIN_PLUGINS)
    assert NL in ph.OPTIONAL_BUILTINS
    assert NL not in ph.default_plugins()


def test_off_until_use_in_runs_the_books_are_the_gate(tmp_path):
    plugin = NirLinkPlugin()
    plugin.activate(Ctx({"links": "cam2:cam1:cam3"}))
    books = Books()
    assert plugin.wrap("cam2", books, "r", tmp_path, 30.0) is books
    assert NL in gate_wraps.registered()
    plugin.deactivate()
    assert NL not in gate_wraps.registered()


def test_a_source_camera_keeps_its_own_books(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam3")
    books, gates = run_of(plugin, tmp_path)
    assert gates["cam1"] is books["cam1"], "only read, never wrapped"
    assert gates["cam3"] is books["cam3"]
    assert isinstance(gates["cam2"], core.NirGate)
    feed(gates["cam2"], 1, 3)
    assert books["cam2"].tagged == [1, 2, 3], "the books still answer"
    plugin.on_run_finished(api.RunInfo(run="run1"))


# ======================================================================
# The links
# ======================================================================
def test_links_come_back_from_plain_text():
    links = core.parse_links("cam2:cam1:cam3, cam4:cam1:cam1,bad,cam2:x:y,"
                             ":cam1:cam2")
    assert links == [core.Link("cam2", "cam1", "cam3"),
                     core.Link("cam4", "cam1", "cam1")]
    assert links[1].toggle and not links[0].toggle
    s = core.NirSettings.from_values({"links": "cam2:cam1:cam3"})
    assert s.sources() == ("cam1", "cam3")
    assert s.nir_cameras() == ("cam2",)
    assert core.NirSettings.from_values(s.values()) == s


def test_what_each_trigger_does():
    two = core.Link("nir", "a", "b")
    assert core.action(two, "a", False) == core.OPEN
    assert core.action(two, "a", True) == "", "a start while open"
    assert core.action(two, "b", True) == core.CLOSE
    assert core.action(two, "b", False) == "", "a stop while shut"
    assert core.action(two, "c", False) == ""
    toggle = core.Link("nir", "a", "a")
    assert [core.action(toggle, "a", o) for o in (False, True)] == \
        [core.OPEN, core.CLOSE]


def test_settings_problems_are_said():
    assert "no link" in core.NirSettings().problem()
    s = core.NirSettings.from_values({"links": "c2:c1:c1",
                                      "save_max": False, "save_sum": False})
    assert "nothing to save" in s.problem()
    assert core.NirSettings.from_values({"links": "c2:c1:c1"}).problem() \
        == ""


# ======================================================================
# The Watch
# ======================================================================
def test_the_watch_tells_every_trigger_once_in_order():
    told = []
    watch = core.Watch(lambda c, n, t: told.append((c, n)), clock=lambda: 1.0)
    a, b = Books(), Books()
    a.fire(2)                        # before the watch: not told
    watch.add("a", a)
    watch.add("b", b)
    assert watch.poll() == 0
    a.fire()
    b.fire(2)                        # two within one millisecond
    assert watch.poll() == 3
    assert told == [("a", 3), ("b", 1), ("b", 2)]
    assert watch.poll() == 0


def test_the_watch_reads_through_another_plugins_gate():
    """Buffer and pick's gate may sit around the books: the count is read
    through it."""
    books = Books()
    gate = bp.BufferGate("cam1", books, "r", None,
                         bp.PickSettings.from_values({}), bp.Saver())
    told = []
    watch = core.Watch(lambda c, n, t: told.append(n))
    watch.add("cam1", gate)
    books.fire()
    watch.poll()
    assert told == [1]


def test_the_watch_thread_sees_a_trigger_within_milliseconds():
    seen = []
    watch = core.Watch(lambda c, n, t: seen.append(time.perf_counter()))
    books = Books()
    watch.add("cam1", books)
    watch.start()
    try:
        time.sleep(0.02)
        fired = time.perf_counter()
        books.fire()
        end = time.monotonic() + 2.0
        while not seen and time.monotonic() < end:
            time.sleep(0.001)
        assert seen, "the trigger was never told"
        assert seen[0] - fired < 0.05
    finally:
        watch.stop()
    assert not watch.running


# ======================================================================
# Windows
# ======================================================================
def test_one_camera_starts_another_stops(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam3", save_frames=True)
    books, gates = run_of(plugin, tmp_path)
    nir = gates["cam2"]
    feed(nir, 1, 2)                              # before: not kept
    books["cam3"].fire()                         # a stop while shut
    poll(plugin)
    assert not plugin.open
    books["cam1"].fire()                         # X
    poll(plugin)
    assert plugin.open == {"cam2": 1}
    feed(nir, 3, 6)
    books["cam1"].fire()                         # a start while open
    poll(plugin)
    assert plugin.open == {"cam2": 1} and plugin.ignored == 2
    feed(nir, 7, 8)
    books["cam3"].fire()                         # O
    poll(plugin)
    assert plugin.open == {}
    feed(nir, 9, 10)                             # after: not kept
    out = plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.saver.wait(10.0)
    window = tmp_path / "cam2" / "run1_nir" / "window_0001"
    names = sorted(p.name for p in window.glob("frame_*.png"))
    assert names == [f"frame_{i}.png" for i in range(3, 9)]
    total = bp.read_tiff((window / "sum.tif").read_bytes())
    assert (window / "max.png").exists() and total
    row = rows(tmp_path / "cam2")[0]
    assert row["message"] == "cam1 trigger 1"
    assert row["stop_message"] == "cam3 trigger 2"
    assert row["between_got"] == "6" and row["kind"] == "window"
    assert out["windows"] == {"cam2": 1}
    assert out["triggers_seen"] == {"cam1": 2, "cam3": 2}
    assert not (tmp_path / "cam1" / "run1_nir").exists()


def test_the_sum_and_max_are_of_the_window_frames(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam1")
    books, gates = run_of(plugin, tmp_path)
    nir = gates["cam2"]
    books["cam1"].fire()
    poll(plugin)
    for i, value in enumerate((10, 30, 20), 1):
        nir.tag(frame(i, value))
    books["cam1"].fire()
    poll(plugin)
    plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.saver.wait(10.0)
    window = tmp_path / "cam2" / "run1_nir" / "window_0001"
    (h, w, _c), bits, _fmt, data = bp.read_tiff(
        (window / "sum.tif").read_bytes())
    sums = np.frombuffer(data, dtype="<u4").reshape(h, w)
    assert (sums == 60).all() and bits == 32
    assert not list(window.glob("frame_*.png")), "frames not ticked"


def test_toggle_makes_a_window_every_two_triggers(tmp_path):
    """XOXOXO: each trigger of cam1 starts or stops cam2 in turn."""
    plugin = plugin_with(links="cam2:cam1:cam1")
    books, gates = run_of(plugin, tmp_path, cameras=("cam1", "cam2"))
    nir = gates["cam2"]
    n = 0
    for _ in range(3):
        books["cam1"].fire()                     # X
        poll(plugin)
        feed(nir, n + 1, n + 2)
        n += 2
        books["cam1"].fire()                     # O
        poll(plugin)
        feed(nir, n + 1, n + 1)                  # between windows
        n += 1
    plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.saver.wait(10.0)
    got = rows(tmp_path / "cam2")
    assert [r["between_got"] for r in got] == ["2", "2", "2"]
    assert [r["message"] for r in got] == ["cam1 trigger 1",
                                           "cam1 trigger 3",
                                           "cam1 trigger 5"]
    assert [r["stop_message"] for r in got] == ["cam1 trigger 2",
                                                "cam1 trigger 4",
                                                "cam1 trigger 6"]


def test_two_triggers_in_one_millisecond_open_and_close(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam1")
    books, gates = run_of(plugin, tmp_path, cameras=("cam1", "cam2"))
    books["cam1"].fire(2)
    poll(plugin)
    assert plugin.windows == {"cam2": 1} and plugin.open == {}
    plugin.on_run_finished(api.RunInfo(run="run1"))


def test_a_nir_camera_can_toggle_itself(tmp_path):
    plugin = plugin_with(links="cam1:cam1:cam1")
    books, gates = run_of(plugin, tmp_path, cameras=("cam1",))
    assert isinstance(gates["cam1"], core.NirGate)
    books["cam1"].fire()
    poll(plugin)
    assert plugin.open == {"cam1": 1}
    plugin.on_run_finished(api.RunInfo(run="run1"))


def test_a_window_with_no_stop_is_saved_at_the_end(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam3")
    books, gates = run_of(plugin, tmp_path)
    books["cam1"].fire()
    poll(plugin)
    feed(gates["cam2"], 1, 3)
    out = plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.saver.wait(10.0)
    assert out["open_at_end"] == {"cam2": 1}
    assert "no stop came" in rows(tmp_path / "cam2")[0]["status"]
    assert "had no stop" in out["words"]


def test_frames_before_and_after_are_kept_if_asked(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam3", pad_before=2,
                         pad_after=1, save_frames=True)
    books, gates = run_of(plugin, tmp_path)
    nir = gates["cam2"]
    feed(nir, 1, 4)
    books["cam1"].fire()
    poll(plugin)
    feed(nir, 5, 6)
    books["cam3"].fire()
    poll(plugin)
    feed(nir, 7, 9)
    plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.saver.wait(10.0)
    window = tmp_path / "cam2" / "run1_nir" / "window_0001"
    assert sorted(int(p.stem.split("_")[1]) for p in
                  window.glob("frame_*.png")) == [3, 4, 5, 6, 7]


def test_start_now_and_stop_now(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam3")
    assert "no run" in plugin.window_now(True)
    books, gates = run_of(plugin, tmp_path)
    assert "cam2 window 1 started" in plugin.window_now(True)
    assert "already" in plugin.window_now(True)
    assert "cam2 window 1 stopped" in plugin.window_now(False)
    assert "no window" in plugin.window_now(False)
    plugin.on_run_finished(api.RunInfo(run="run1"))


def test_a_new_run_starts_fresh(tmp_path):
    plugin = plugin_with(links="cam2:cam1:cam1")
    books, gates = run_of(plugin, tmp_path)
    books["cam1"].fire()
    poll(plugin)
    plugin.on_run_finished(api.RunInfo(run="run1"))
    assert plugin.watch is None and not plugin.active
    books, gates = run_of(plugin, tmp_path, run="run2")
    assert plugin.windows == {} and plugin.triggers == {}
    books["cam1"].fire()
    poll(plugin)
    assert plugin.open == {"cam2": 1}
    plugin.on_run_finished(api.RunInfo(run="run2"))


# ======================================================================
# Start
# ======================================================================
def _plan(**modes):
    return SimpleNamespace(cameras={
        name: SimpleNamespace(kind="event" if mode == "event" else "frame",
                              capture={} if mode in ("", "event") else
                              {"mode": mode})
        for name, mode in modes.items()})


def test_start_checks_the_links():
    plugin = plugin_with(links="cam2:cam1:cam3")
    snap = api.MODE_SNAPSHOT
    assert plugin.check_start(_plan(cam1=snap, cam2=snap, cam3=snap)) == ""
    assert "cam3 (stop camera of a link) is not in this run" in \
        plugin.check_start(_plan(cam1=snap, cam2=snap))
    assert "NIR camera cam2 is on Continuous" in \
        plugin.check_start(_plan(cam1=snap, cam2="", cam3=snap))
    assert "cam1 (start camera) is on Continuous" in \
        plugin.check_start(_plan(cam1="", cam2=snap, cam3=snap))
    assert "event camera" in plugin.check_start(
        _plan(cam1="event", cam2=snap, cam3=snap))
    off = NirLinkPlugin()
    off.activate(Ctx({"links": "cam2:cam1:cam3"}))
    assert off.check_start(_plan()) == "", "off: never in the way"
    assert "no link" in plugin_with().check_start(_plan())


# ======================================================================
# The window
# ======================================================================
from tests.test_typhon_plugins_classify_panel import (  # noqa: E402,F401
    built, pump, qapp, ui)


def test_the_rows_make_the_links(qapp):
    from typhon_plugins.nir_link.panel import NirLinkPanel
    plugin = NirLinkPlugin()
    ctx = Ctx({"links": "cam2:cam1:cam3"})
    plugin.activate(ctx)
    panel = NirLinkPanel(plugin)
    try:
        nir, start, stop, words = panel.rows[0]
        assert (nir.currentText(), start.currentText(),
                stop.currentText()) == ("cam2", "cam1", "cam3")
        assert "starts cam2" in words.text()
        assert [nir.itemText(i) for i in range(nir.count())] == \
            ["", "cam1", "cam2", "cam3"]
        n2, s2, st2, w2 = panel.rows[1]
        n2.setEditText("cam3")
        s2.setEditText("cam1")                   # stop blank: toggles
        assert ctx.values["links"] == "cam2:cam1:cam3,cam3:cam1:cam1"
        assert "in turn" in w2.text()
        panel.enabled_box.setChecked(True)
        assert plugin.settings.enabled
    finally:
        panel.timer.stop()
        panel.deleteLater()
        plugin.deactivate()


def test_ticked_in_plugins_it_gets_a_button_and_a_window(ui):
    strip = ui._plugin_strip
    assert NL not in strip.buttons, "off in a new project"
    strip.switch(NL, True)
    try:
        strip.buttons[NL].click()
        win = strip.windows[NL]
        assert win.isVisible()
        assert not win.inner.enabled_box.isChecked(), "off until ticked"
    finally:
        strip.switch(NL, False)
    assert NL not in strip.buttons


def test_a_real_run_toggles_a_window_by_capture_now(ui, monkeypatch,
                                                     tmp_path):
    """The simulated camera is both the trigger camera and the NIR camera:
    Capture now (X) opens its window, Capture now (O) closes it."""
    import frame_camera
    from council_core import triggered as tg
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    strip.switch(NL, True)
    try:
        strip.buttons[NL].click()
        panel = strip.windows[NL].inner
        plugin = panel.plugin
        rows_ = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows_, "frame"))
        cam = frame_camera._RIG.active.name
        nir, start, _stop, _w = panel.rows[0]
        nir.setEditText(cam)
        start.setEditText(cam)
        panel.enabled_box.setChecked(True)
        assert plugin.settings.links == f"{cam}:{cam}:{cam}"
        for key, value in ((tg.MODE_KEY, tg.MODE_SNAPSHOT),
                           (tg.SOURCE_KEY, tg.SOFTWARE)):
            assert frame_camera.set_camera_setting(key, value)["ok"]
        folder = tmp_path / "frames"
        said = frame_camera.start(str(folder))
        assert pump(10.0, until=lambda: plugin.active and
                    bool(plugin.gates)), said
        gate = plugin.gates[cam]
        frame_camera.capture_now()                   # X
        assert pump(10.0, until=lambda: plugin.open.get(cam) == 1), \
            list(plugin.log)
        seen = gate.frames_seen
        assert pump(10.0, until=lambda: gate.frames_seen >= seen + 4)
        frame_camera.capture_now()                   # O
        assert pump(10.0, until=lambda: not plugin.open)
        assert pump(10.0, until=lambda: plugin.saver.saved >= 1)
        frame_camera.stop()
        assert plugin.saver.wait(10.0)
        window = next(folder.rglob("*_nir")) / "window_0001"
        assert (window / "max.png").exists() and (window / "sum.tif").exists()
        with open(window.parent / "windows.csv", newline="",
                  encoding="utf-8") as handle:
            row = next(csv.DictReader(handle))
        assert int(row["between_got"]) >= 4
        assert row["message"].endswith("trigger 1")
        assert row["stop_message"].endswith("trigger 2")
    finally:
        plugin.update_settings({"enabled": False, "links": ""})
        frame_camera.disconnect()
        strip.switch(NL, False)
