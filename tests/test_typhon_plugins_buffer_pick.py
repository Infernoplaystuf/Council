"""
Buffer and pick (Andy, 30 November 2026: "a rolling buffer that looks for a
serial connection input to then choose which images to save from the
buffer"; the device and baud differ between machines and the user enters
them, the baud rate an editable drop-down; before / after in frames or
seconds; frames not picked are let go; a max frame and a sum frame of each
pick): typhon.buffer_pick.

  * optional: built in, off in a new project; plugin-only (it sees frames
    through Triggering's gate wrapper, which changes nothing the run saves);
  * the buffer, the picks (frames and seconds), the memory limit;
  * max and sum (32-bit, no overflow), the PNG and TIFF files;
  * the serial side: baud parsing, endings, matching, the simulated port;
  * end to end in the real Typhon (plugins) window with a simulated camera
    and the simulated port.

Offscreen, in temporary vaults and plugin homes.
"""
from __future__ import annotations

import csv
import io
import os
import struct
import sys
import time
import zlib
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
from typhon_plugins.buffer_pick import core  # noqa: E402
from typhon_plugins.buffer_pick.plugin import (  # noqa: E402
    PLUGIN_ID, BufferPickPlugin)
from typhon_plugins.trigger import gate_wraps  # noqa: E402

BP = PLUGIN_ID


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
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


class Books:
    """A triggered run's books: tag answers None (a frame nobody asked
    for) except the frame numbers in `asked`."""

    def __init__(self, asked=()) -> None:
        self.asked = set(asked)
        self.tagged = []
        self.summary = {"triggers": 0}

    def tag(self, frame):
        self.tagged.append(frame.index)
        return {"trigger": "1"} if frame.index in self.asked else None

    def confirm_saves(self):
        return "confirmed"


class ListSaver:
    def __init__(self) -> None:
        self.got = []

    def put(self, gate, pick):
        self.got.append(pick)


def frame(index, value=None, shape=(4, 5), dtype=np.uint16):
    image = np.full(shape, index if value is None else value, dtype=dtype)
    return SimpleNamespace(image=image, index=index, timestamp_us=index * 10,
                           meta={})


def gate_with(clock, tmp_path=None, books=None, **values):
    settings = core.PickSettings.from_values({"port": core.SIMULATED_PORT,
                                              "enabled": True, **values})
    saver = ListSaver()
    folder = tmp_path if tmp_path is not None else None
    gate = core.BufferGate("cam1", books or Books(), "run1", folder,
                           settings, saver, clock=clock)
    return gate, saver


def feed(gate, clock, first, last, dt=0.01):
    for i in range(first, last + 1):
        clock.t += dt
        gate.tag(frame(i))


def png_array(data):
    """A PNG png_bytes wrote, decoded (filter 0 rows), checking CRCs."""
    pos, idat = 8, b""
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        crc = struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0]
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == crc
        if kind == b"IHDR":
            w, h, depth, colour = struct.unpack(">IIBB", body[:10])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = zlib.decompress(idat)
    ch = {0: 1, 2: 3, 6: 4}[colour]
    step = 1 + w * ch * depth // 8
    rows = b"".join(raw[r * step + 1:(r + 1) * step] for r in range(h))
    out = np.frombuffer(rows, dtype=">u2" if depth == 16 else "u1")
    return out.reshape((h, w, ch) if ch > 1 else (h, w))


# ======================================================================
# Built in, optional, plugin-only
# ======================================================================
def test_it_is_built_in_but_not_run_by_a_new_project():
    assert BP in dict(ph.BUILTIN_PLUGINS)
    assert BP in ph.OPTIONAL_BUILTINS
    assert BP not in ph.default_plugins()


def test_with_no_wrapper_the_books_are_the_gate():
    books = Books()
    assert gate_wraps.registered() == () or BP not in gate_wraps.registered()
    gate, problem = gate_wraps.wrap("cam1", books, "run1", None, 30.0)
    assert gate is books and problem == ""


def test_a_wrapper_that_raises_leaves_the_books_as_the_gate():
    books = Books()
    gate_wraps.register("zz.bad", lambda *a: 1 / 0)
    try:
        gate, problem = gate_wraps.wrap("cam1", books, "run1", None, 30.0)
    finally:
        gate_wraps.unregister("zz.bad")
    assert gate is books and "ZeroDivisionError" in problem


def test_the_gate_answers_exactly_as_the_books_do():
    clock = Clock()
    books = Books(asked={3, 4})
    gate, _ = gate_with(clock, books=books)
    answers = []
    for i in range(1, 7):
        clock.t += 0.01
        answers.append(gate.tag(frame(i)))
    assert answers == [None, None, {"trigger": "1"}, {"trigger": "1"},
                       None, None]
    assert books.tagged == [1, 2, 3, 4, 5, 6]
    # every other call reaches the books
    assert gate.summary is books.summary
    assert gate.confirm_saves() == "confirmed"


def test_activating_registers_the_wrapper_and_off_unregisters_it():
    plugin = BufferPickPlugin()
    ctx = SimpleNamespace(settings=lambda: {}, save_settings=lambda v: None,
                          say=lambda t: None)
    plugin.activate(ctx)
    try:
        assert BP in gate_wraps.registered()
        books = Books()
        gate, _ = gate_wraps.wrap("cam1", books, "run0", None, 10.0)
        assert gate is books, "off until Use in runs is ticked"
        plugin.update_settings({"enabled": True})
        gate, _ = gate_wraps.wrap("cam1", Books(), "run1", None, 10.0)
        assert isinstance(gate, core.BufferGate)
        plugin.update_settings({"enabled": False})
        books = Books()
        gate, _ = gate_wraps.wrap("cam1", books, "run2", None, 10.0)
        assert gate is books, "Use in runs unticked: no buffer"
    finally:
        plugin.deactivate()
    assert BP not in gate_wraps.registered()


# ======================================================================
# The buffer and the picks
# ======================================================================
def test_frames_before_and_after_a_pick():
    clock = Clock()
    gate, saver = gate_with(clock, before=3, after=2)
    feed(gate, clock, 1, 10)
    assert gate.held()[0] == 3, "only what a pick may need is held"
    pick = gate.pick(1, "TRIG")
    assert [h.frame.index for h in pick.before] == [8, 9, 10]
    feed(gate, clock, 11, 15)
    assert saver.got == [pick]
    assert [h.frame.index for h in pick.after] == [11, 12]
    assert pick.status == "ok" and pick.short_before == 0


def test_a_pick_right_after_start_says_it_had_fewer_before():
    clock = Clock()
    gate, saver = gate_with(clock, before=5, after=1)
    feed(gate, clock, 1, 2)
    pick = gate.pick(1, "x")
    feed(gate, clock, 3, 3)
    assert len(pick.before) == 2 and pick.short_before == 3
    assert saver.got[0].status == "ok, fewer before than asked"


def test_seconds_before_and_after():
    clock = Clock()
    gate, saver = gate_with(clock, unit=core.UNIT_SECONDS, before=0.05,
                            after=0.03)
    feed(gate, clock, 1, 20)          # 10 ms apart
    pick = gate.pick(1, "x")
    # a frame exactly 0.05 s before is within it
    assert [h.frame.index for h in pick.before] == [15, 16, 17, 18, 19, 20]
    feed(gate, clock, 21, 30)
    assert saver.got == [pick]
    assert [h.frame.index for h in pick.after] == [21, 22, 23]


def test_a_seconds_pick_finishes_on_time_with_no_later_frame():
    clock = Clock()
    gate, saver = gate_with(clock, unit=core.UNIT_SECONDS, before=0.02,
                            after=0.5)
    feed(gate, clock, 1, 5)
    gate.pick(1, "x")
    feed(gate, clock, 6, 7)
    assert gate.expire() == 0 and not saver.got
    clock.t += 1.0
    assert gate.expire() == 1
    assert [h.frame.index for h in saver.got[0].after] == [6, 7]


def test_overlapping_picks_each_get_their_frames():
    clock = Clock()
    gate, saver = gate_with(clock, before=2, after=3)
    feed(gate, clock, 1, 5)
    first = gate.pick(1, "a")
    feed(gate, clock, 6, 6)
    second = gate.pick(2, "b")
    feed(gate, clock, 7, 12)
    assert [h.frame.index for h in first.frames] == [4, 5, 6, 7, 8]
    assert [h.frame.index for h in second.frames] == [5, 6, 7, 8, 9]
    assert saver.got == [first, second]


def test_after_zero_is_saved_at_once():
    clock = Clock()
    gate, saver = gate_with(clock, before=2, after=0)
    feed(gate, clock, 1, 4)
    pick = gate.pick(1, "x")
    assert saver.got == [pick] and len(pick.frames) == 2


def test_the_memory_limit_lets_the_oldest_go():
    clock = Clock()
    # 4 x 5 x 2 bytes = 40 bytes a frame; the limit holds 3
    gate, saver = gate_with(clock, before=10, after=0)
    gate._limit = 120
    feed(gate, clock, 1, 10)
    assert gate.held() == (3, 120) and gate.trimmed == 7
    pick = gate.pick(1, "x")
    assert len(pick.before) == 3 and pick.short_before == 7


def test_the_end_of_the_run_saves_what_a_pick_has_marked_cut_short():
    clock = Clock()
    gate, saver = gate_with(clock, before=1, after=10)
    feed(gate, clock, 1, 3)
    gate.pick(1, "x")
    feed(gate, clock, 4, 5)
    assert gate.close() == 1
    assert saver.got[0].status.startswith("cut short")
    assert gate.held() == (0, 0)
    gate.tag(frame(6))
    assert gate.held() == (0, 0), "closed: nothing more is held"


def test_the_buffer_never_stops_the_books_answering():
    books = Books(asked={1})
    clock = Clock()
    gate, _ = gate_with(clock, books=books)
    bad = SimpleNamespace(image=object(), index=1)   # no nbytes, no shape
    assert gate.tag(bad) == {"trigger": "1"}


# ======================================================================
# Max, sum and the files
# ======================================================================
def test_max_and_sum_pixel_by_pixel():
    a = np.array([[1, 9], [4, 0]], np.uint16)
    b = np.array([[5, 2], [4, 7]], np.uint16)
    c = np.array([[3, 3], [9, 1]], np.uint16)
    top, total, used, skipped = core.stack([a, b, c], True, True)
    assert top.tolist() == [[5, 9], [9, 7]] and top.dtype == np.uint16
    assert total.tolist() == [[9, 14], [17, 8]] and total.dtype == np.uint32
    assert (used, skipped) == (3, 0)
    assert a.tolist() == [[1, 9], [4, 0]], "the frames are not changed"


def test_a_sum_of_many_16_bit_frames_does_not_overflow():
    frames = [np.full((2, 2), 65535, np.uint16) for _ in range(300)]
    _, total, used, _ = core.stack(frames, False, True)
    assert total.dtype == np.uint32 and int(total[0, 0]) == 65535 * 300


def test_a_frame_of_another_size_is_left_out_and_counted():
    frames = [np.ones((2, 2), np.uint8), np.ones((3, 3), np.uint8),
              np.ones((2, 2), np.uint8)]
    top, total, used, skipped = core.stack(frames, True, True)
    assert (used, skipped) == (2, 1) and total.tolist() == [[2, 2], [2, 2]]


@pytest.mark.parametrize("image", [
    np.arange(20, dtype=np.uint8).reshape(4, 5),
    (np.arange(20, dtype=np.uint16) * 3000).reshape(4, 5),
    np.arange(60, dtype=np.uint8).reshape(4, 5, 3),
    (np.arange(60, dtype=np.uint16) * 1000).reshape(4, 5, 3)])
def test_png_holds_the_pixels_exactly(image):
    data = core.png_bytes(image)
    assert (png_array(data) == image).all()
    if image.ndim == 2:
        from PIL import Image
        assert (np.array(Image.open(io.BytesIO(data))) == image).all()


@pytest.mark.parametrize("image", [
    np.array([[0, 1], [2**32 - 1, 123456789]], np.uint32),
    np.arange(24, dtype=np.uint32).reshape(2, 4, 3),
    np.array([[0.5, 1e20]], np.float64)])
def test_tiff_holds_the_values_exactly(image):
    shape, bits, fmt, data = core.read_tiff(core.tiff_bytes(image))
    kind = image.dtype
    back = np.frombuffer(data, dtype=kind.newbyteorder("<")).reshape(
        image.shape)
    assert (back == image).all()
    assert bits == 8 * kind.itemsize and fmt == (3 if kind.kind == "f"
                                                 else 1)


def test_a_pick_saves_frames_max_sum_and_its_row(tmp_path):
    clock = Clock()
    settings = core.PickSettings.from_values({"port": core.SIMULATED_PORT,
                                              "before": 2, "after": 1})
    gate = core.BufferGate("cam1", Books(), "run1", tmp_path, settings,
                           ListSaver(), clock=clock)
    for i, value in ((1, 10), (2, 40), (3, 30), (4, 20)):
        clock.t += 0.01
        gate.tag(frame(i, value))
    pick = gate.pick(7, "TRIG 42")
    clock.t += 0.01
    gate.tag(frame(5, 5))
    row = core.save_pick(gate, pick)
    folder = tmp_path / "run1_picked" / "pick_0007"
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["frame_3.png", "frame_4.png", "frame_5.png", "max.png",
                     "sum.tif", "sum_preview.png"]
    assert (png_array((folder / "max.png").read_bytes()) == 30).all()
    shape, bits, _, data = core.read_tiff((folder / "sum.tif").read_bytes())
    assert bits == 32 and shape == (4, 5, 1)
    assert set(np.frombuffer(data, "<u4").tolist()) == {55}
    assert (png_array((folder / "sum_preview.png").read_bytes())
            == 65535).all()
    with open(tmp_path / "run1_picked" / core.PICKS_CSV,
              encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1 and rows[0]["message"] == "TRIG 42"
    assert rows[0]["before_got"] == "2" and rows[0]["after_got"] == "1"
    assert rows[0]["first_frame"] == "3" and rows[0]["last_frame"] == "5"
    assert row["frames_saved"] == 3 and rows[0]["sum_type"] == "uint32"


def test_a_second_pick_of_the_same_number_never_overwrites(tmp_path):
    clock = Clock()
    gate, _ = gate_with(clock, tmp_path=tmp_path, before=1, after=0)
    feed(gate, clock, 1, 2)
    core.save_pick(gate, gate.pick(1, "a"))
    core.save_pick(gate, gate.pick(1, "b"))
    folders = sorted(p.name for p in (tmp_path / "run1_picked").iterdir()
                     if p.is_dir())
    assert folders == ["pick_0001", "pick_0001_2"]


def test_only_what_is_ticked_is_saved(tmp_path):
    clock = Clock()
    gate, _ = gate_with(clock, tmp_path=tmp_path, before=2, after=0,
                        save_frames=False, save_max=False, save_sum=True)
    feed(gate, clock, 1, 3)
    core.save_pick(gate, gate.pick(1, "x"))
    names = sorted(p.name for p in
                   (tmp_path / "run1_picked" / "pick_0001").iterdir())
    assert names == ["sum.tif", "sum_preview.png"]


def test_the_saver_lets_the_frames_go_once_saved(tmp_path):
    clock = Clock()
    settings = core.PickSettings.from_values({"port": core.SIMULATED_PORT,
                                              "before": 2, "after": 0})
    saver = core.Saver()
    gate = core.BufferGate("cam1", Books(), "run1", tmp_path, settings,
                           saver, clock=clock)
    feed(gate, clock, 1, 3)
    pick = gate.pick(1, "x")
    assert saver.wait(10.0)
    assert saver.saved == 1 and pick.before == [] and pick.after == []
    assert (tmp_path / "run1_picked" / "pick_0001" / "max.png").exists()


# ======================================================================
# The serial side
# ======================================================================
@pytest.mark.parametrize("text,want", [("9600", 9600), ("115200", 115200),
                                       ("250000", 250000), (" 31250 ", 31250),
                                       ("1,000,000", 1000000)])
def test_any_whole_baud_rate_can_be_typed(text, want):
    assert core.parse_baud(text) == want


@pytest.mark.parametrize("text", ["", "fast", "9600.5", "10", "-9600"])
def test_a_baud_rate_that_is_not_one_is_refused(text):
    with pytest.raises(ValueError, match="baud"):
        core.parse_baud(text)


def test_the_usual_baud_rates_are_offered():
    for rate in (9600, 19200, 38400, 57600, 115200):
        assert rate in core.BAUD_RATES


def test_endings_and_custom_endings():
    assert core.parse_ending("\\x03") == b"\x03"
    assert core.parse_ending("END\\r\\n") == b"END\r\n"
    with pytest.raises(ValueError):
        core.parse_ending("")
    split = core.Splitter(b"\x03")
    assert split.feed(b"ONE\x03TW") == ["ONE"]
    assert split.feed(b"O\x03") == ["TWO"]


def test_messages_split_across_reads_and_crlf():
    split = core.Splitter(b"\n")
    assert split.feed(b"a\r") == []
    assert split.feed(b"\nb\nc") == ["a", "b"]


def test_which_messages_pick():
    any_ = core.PickSettings(match=core.MATCH_ANY)
    text = core.PickSettings(match=core.MATCH_TEXT, match_text="fail")
    assert core.matches(any_, "x") and not core.matches(any_, "  ")
    assert core.matches(text, "PART 7 FAIL") and not core.matches(text, "ok")


def test_settings_problems_are_said():
    assert "port" in core.PickSettings().problem()
    s = core.PickSettings(port="COM3", match=core.MATCH_TEXT)
    assert "text" in s.problem()
    s = core.PickSettings(port="COM3", save_frames=False, save_max=False,
                          save_sum=False)
    assert "nothing to save" in s.problem()
    assert core.PickSettings(port="COM3").problem() == ""


def test_settings_come_back_from_plain_values():
    s = core.PickSettings(port="COM7", baud=250000, data_bits=7,
                          parity="Even", stop_bits=2, unit=core.UNIT_SECONDS,
                          before=1.5, after=0.25, save_sum=False)
    again = core.PickSettings.from_values(s.values())
    assert again == s
    junk = core.PickSettings.from_values({"baud": "fast", "parity": "Mark",
                                          "unit": "hours"})
    assert (junk.baud, junk.parity, junk.unit) == (115200, "None",
                                                   core.UNIT_FRAMES)


def test_the_simulated_port_sends_on_time_and_on_demand():
    clock = Clock()
    port = core.SimulatedPort(2.0, "TRIG", b"\n", clock=clock)
    port.timeout = 0.0
    assert port.read(64) == b""
    port.send("HELLO")
    assert port.read(64) == b"HELLO\n"
    clock.t += 2.5
    assert port.read(64) == b"TRIG\n"


def test_the_plugin_picks_on_matching_messages_only(tmp_path):
    plugin = BufferPickPlugin()
    said = []
    ctx = SimpleNamespace(settings=lambda: {}, save_settings=lambda v: None,
                          say=said.append)
    plugin.activate(ctx)
    try:
        plugin.update_settings({"port": core.SIMULATED_PORT,
                                "enabled": True,
                                "simulated_every_s": 3600,
                                "match": core.MATCH_TEXT,
                                "match_text": "fail", "before": 2,
                                "after": 0})
        gate, _ = gate_wraps.wrap("cam1", Books(), "runA", tmp_path, 30.0)
        for i in range(1, 6):
            gate.tag(frame(i))
        plan = api.RunPlan(base="runA", cameras={
            "cam1": api.RunCamera(name="cam1", kind="frame", capture={
                "mode": api.MODE_SNAPSHOT})})
        assert plugin.check_start(plan) == ""
        plugin.on_run_started(api.RunInfo(run="runA",
                                          folders={"cam1": tmp_path}))
        assert plugin.send_test("PART 1 OK") == "sent"
        assert plugin.send_test("PART 2 FAIL") == "sent"
        deadline = time.monotonic() + 5
        while plugin.saver.saved < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        out = plugin.on_run_finished(api.RunInfo(run="runA",
                                                 folders={"cam1": tmp_path}))
        assert plugin.saver.wait(5.0)
        assert out["picks"] == 1 and out["messages"] == 2
        log = "\n".join(plugin.log)
        assert "'PART 2 FAIL' -> pick" in log and "'PART 1 OK'" in log
        assert (tmp_path / "runA_picked" / "pick_0001" / "max.png").exists()
    finally:
        plugin.deactivate()


def test_start_is_refused_for_a_continuous_capture():
    plugin = BufferPickPlugin()
    plugin.settings = core.PickSettings(port=core.SIMULATED_PORT,
                                        enabled=True)
    plan = api.RunPlan(base="r", cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame",
                              capture={"mode": api.MODE_CONTINUOUS})})
    assert "Triggered: snapshot" in plugin.check_start(plan)
    plugin.settings = core.PickSettings(port="", enabled=True)
    assert "no serial port" in plugin.check_start(plan)
    plugin.settings = core.PickSettings(port="", enabled=False)
    assert plugin.check_start(plan) == ""


def test_a_port_that_will_not_open_refuses_start(monkeypatch):
    plugin = BufferPickPlugin()
    plugin.settings = core.PickSettings(port="COM99", enabled=True)

    def fail(*a, **k):
        raise OSError("could not open port 'COM99'")

    from typhon_plugin_api import builtin
    monkeypatch.setattr(builtin, "open_serial_port", fail, raising=False)
    plan = api.RunPlan(base="r", cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame",
                              capture={"mode": api.MODE_SNAPSHOT})})
    assert "could not open COM99" in plugin.check_start(plan)


# ======================================================================
# End to end: Typhon (plugins), a simulated camera, the simulated port
# ======================================================================
from tests.test_typhon_plugins_classify_panel import (  # noqa: E402,F401
    built, pump, qapp, ui)


def test_ticked_in_plugins_it_gets_a_button_and_a_window(ui):
    strip = ui._plugin_strip
    assert BP not in strip.buttons, "off in a new project"
    strip.switch(BP, True)
    try:
        strip.buttons[BP].click()
        win = strip.windows[BP]
        assert win.isVisible()
        panel = win.inner
        assert panel.baud_box.isEditable()
        assert panel.baud_box.findText("115200") >= 0
        panel.baud_box.setCurrentText("250000")
        assert panel.plugin.settings.baud == 250000
        assert core.SIMULATED_PORT in [panel.port_box.itemText(i) for i in
                                       range(panel.port_box.count())]
    finally:
        strip.switch(BP, False)
    assert BP not in strip.buttons


def test_a_run_saves_the_picked_frames_and_nothing_else(ui, monkeypatch,
                                                         tmp_path):
    import frame_camera
    from council_core import triggered as tg
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    strip.switch(BP, True)
    try:
        strip.buttons[BP].click()
        panel = strip.windows[BP].inner
        panel.port_box.setCurrentText(core.SIMULATED_PORT)
        assert not panel.enabled_box.isChecked(), "off until ticked"
        panel.enabled_box.setChecked(True)
        panel.sim_every.setValue(3600.0)
        panel.before_box.setValue(3)
        panel.after_box.setValue(2)
        plugin = panel.plugin
        assert plugin.settings.port == core.SIMULATED_PORT
        rows = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows, "frame"))
        for key, value in ((tg.MODE_KEY, tg.MODE_SNAPSHOT),
                           (tg.SOURCE_KEY, tg.SOFTWARE)):
            assert frame_camera.set_camera_setting(key, value)["ok"]
        folder = tmp_path / "frames"
        said = frame_camera.start(str(folder))
        session = frame_camera._LIVE.session
        assert pump(10.0, until=lambda: plugin.listener is not None and any(
            g.held()[0] >= 3 for g in plugin.gates.values())), said
        assert plugin.send_test("TRIG") == "sent"
        assert pump(10.0, until=lambda: plugin.saver.saved >= 1)
        frame_camera.stop()
        assert plugin.saver.wait(10.0)
        picked = next(folder.rglob("*_picked"))
        pick = picked / "pick_0001"
        frames = sorted(pick.glob("frame_*.png"))
        assert len(frames) == 5, sorted(p.name for p in pick.iterdir())
        assert (pick / "max.png").exists() and (pick / "sum.tif").exists()
        assert session.stats().recorded == 0, \
            "no Capture now: the run itself saved nothing"
    finally:
        frame_camera.disconnect()
        strip.switch(BP, False)


# ======================================================================
# Buffer these cameras (Andy, 30 November 2026: one Basler picked by
# serial while another takes the PLC's triggers and an EVK4 records)
# ======================================================================
def test_the_cameras_setting():
    assert core.PickSettings().chosen() == ()
    assert core.PickSettings().buffers("cam2"), "nothing ticked off: all"
    s = core.PickSettings(cameras="cam1, cam3")
    assert s.chosen() == ("cam1", "cam3")
    assert s.buffers("cam1") and not s.buffers("cam2")
    assert not core.PickSettings(cameras="(none)").buffers("cam1")
    again = core.PickSettings.from_values(s.values())
    assert again.cameras == "cam1, cam3"


def test_an_unticked_camera_runs_as_without_the_plugin(tmp_path):
    plugin = BufferPickPlugin()
    ctx = SimpleNamespace(settings=lambda: {}, save_settings=lambda v: None,
                          say=lambda t: None)
    plugin.activate(ctx)
    try:
        plugin.update_settings({"enabled": True, "cameras": "cam1"})
        books1, books2 = Books(), Books(asked={2})
        gate1, _ = gate_wraps.wrap("cam1", books1, "run1", tmp_path, 30.0)
        gate2, _ = gate_wraps.wrap("cam2", books2, "run1", tmp_path, 30.0)
        assert isinstance(gate1, core.BufferGate)
        assert gate2 is books2, "cam2 (the PLC's Basler) is not wrapped"
        assert list(plugin.gates) == ["cam1"]
    finally:
        plugin.deactivate()


def _plan(**modes):
    return api.RunPlan(base="r", cameras={
        name: api.RunCamera(name=name, kind=kind,
                            capture={"mode": mode} if mode else {})
        for name, (kind, mode) in modes.items()})


def test_start_checks_only_the_ticked_cameras():
    plugin = BufferPickPlugin()
    plugin.settings = core.PickSettings(port=core.SIMULATED_PORT,
                                        enabled=True, cameras="cam1")
    mixed = _plan(cam1=("frame", api.MODE_SNAPSHOT),
                  cam2=("frame", api.MODE_EXACT),
                  cam3=("event", None))
    try:
        assert plugin.check_start(mixed) == ""
        assert plugin._opened is not None, "the port opened for cam1"
    finally:
        plugin._close_opened()
    # the ticked camera left on Continuous is named
    plugin.settings = core.PickSettings(port=core.SIMULATED_PORT,
                                        enabled=True, cameras="cam2")
    said = plugin.check_start(_plan(cam1=("frame", api.MODE_SNAPSHOT),
                                    cam2=("frame", api.MODE_CONTINUOUS)))
    assert "cam2" in said and "Continuous" in said
    # none of the ticked cameras in this run: nothing to do, no refusal
    plugin.settings = core.PickSettings(port="", enabled=True,
                                        cameras="cam9")
    assert plugin.check_start(_plan(cam1=("frame",
                                          api.MODE_CONTINUOUS))) == ""
    assert plugin._opened is None


def test_the_window_lists_frame_cameras_not_event_cameras():
    plugin = BufferPickPlugin()
    handles = {"cam1": SimpleNamespace(kind="frame", connected=True),
               "cam2": SimpleNamespace(kind="frame", connected=True),
               "cam3": SimpleNamespace(kind="event", connected=True),
               "cam4": SimpleNamespace(kind="frame", connected=False)}
    plugin.ctx = SimpleNamespace(cameras=lambda: handles,
                                 save_settings=lambda v: None,
                                 say=lambda t: None)
    assert plugin.frame_cameras() == ["cam1", "cam2"]


def test_the_tick_boxes_make_the_setting(qapp):
    from typhon_plugins.buffer_pick.panel import BufferPickPanel
    plugin = BufferPickPlugin()
    handles = {"cam1": SimpleNamespace(kind="frame", connected=True),
               "cam2": SimpleNamespace(kind="frame", connected=True),
               "cam3": SimpleNamespace(kind="event", connected=True)}
    saved = {}
    plugin.ctx = SimpleNamespace(cameras=lambda: handles,
                                 save_settings=saved.update,
                                 say=lambda t: None)
    panel = BufferPickPanel(plugin)
    try:
        assert list(panel.camera_boxes) == ["cam1", "cam2"]
        assert all(b.isChecked() for b in panel.camera_boxes.values())
        panel.camera_boxes["cam2"].setChecked(False)
        assert plugin.settings.cameras == "cam1" == saved["cameras"]
        panel.camera_boxes["cam1"].setChecked(False)
        assert plugin.settings.cameras == "(none)"
        panel.camera_boxes["cam1"].setChecked(True)
        panel.camera_boxes["cam2"].setChecked(True)
        assert plugin.settings.cameras == "", "all ticked: every camera"
    finally:
        panel.timer.stop()
        panel.deleteLater()


def test_an_unticked_camera_in_a_real_run_saves_no_picks(ui, monkeypatch,
                                                         tmp_path):
    import frame_camera
    from council_core import triggered as tg
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    strip.switch(BP, True)
    try:
        strip.buttons[BP].click()
        panel = strip.windows[BP].inner
        plugin = panel.plugin
        rows = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows, "frame"))
        panel.refresh()
        assert list(panel.camera_boxes), "the connected camera is listed"
        plugin.update_settings({"port": core.SIMULATED_PORT, "enabled": True,
                                "simulated_every_s": 3600,
                                "cameras": "(none)"})
        for key, value in ((tg.MODE_KEY, tg.MODE_SNAPSHOT),
                           (tg.SOURCE_KEY, tg.SOFTWARE)):
            assert frame_camera.set_camera_setting(key, value)["ok"]
        folder = tmp_path / "frames"
        frame_camera.start(str(folder))
        pump(1.0)
        assert plugin.gates == {}
        frame_camera.stop()
        assert not list(folder.rglob("*_picked"))
    finally:
        frame_camera.disconnect()
        strip.switch(BP, False)


# ======================================================================
# Start to stop (Andy, 15 December 2026: "it can be either two different
# serial messages or a hardware line going high and then low")
# ======================================================================
def window_gate(clock, tmp_path, saver=None, **values):
    settings = core.PickSettings.from_values({
        "port": core.SIMULATED_PORT, "enabled": True,
        "mode": core.MODE_WINDOW, **values})
    saver = saver if saver is not None else core.Saver()
    gate = core.BufferGate("cam1", Books(), "run1", tmp_path, settings,
                           saver, clock=clock)
    return gate, saver


def picks_rows(tmp_path, run="run1"):
    with open(tmp_path / f"{run}_picked" / core.PICKS_CSV,
              encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_start_and_stop_messages_open_and_close_a_window():
    s = core.PickSettings(mode=core.MODE_WINDOW, start_text="Start",
                          stop_text="STOP")
    assert core.window_action(s, "layer 3 START", False) == core.OPEN
    assert core.window_action(s, "layer 3 start", True) == ""
    assert core.window_action(s, "stop", True) == core.CLOSE
    assert core.window_action(s, "stop", False) == ""
    assert core.window_action(s, "hello", False) == ""
    same = core.PickSettings(mode=core.MODE_WINDOW, start_text="GO",
                             stop_text="GO")
    assert core.window_action(same, "GO", False) == core.OPEN
    assert core.window_action(same, "GO", True) == core.CLOSE


def test_window_settings_and_their_problems():
    s = core.PickSettings(port="COM3", mode=core.MODE_WINDOW)
    assert s.problem() == "" and s.window and s.uses_serial
    assert "start text" in core.PickSettings(
        port="COM3", mode=core.MODE_WINDOW, stop_text="").problem()
    line = core.PickSettings(mode=core.MODE_WINDOW,
                             window_from=core.FROM_LINE, line="Line3")
    assert line.from_line and not line.uses_serial
    assert line.problem() == "", "a line window needs no serial port"
    assert "input line" in core.PickSettings(
        mode=core.MODE_WINDOW, window_from=core.FROM_LINE,
        line="").problem()
    again = core.PickSettings.from_values(line.values())
    assert again == line
    junk = core.PickSettings.from_values({"mode": "x", "window_from": "y",
                                          "line_active": "z"})
    assert (junk.mode, junk.window_from, junk.line_active) == (
        core.MODE_AROUND, core.FROM_SERIAL, core.LINE_HIGH)
    assert "Line3" in line.words() and "high to low" in line.words()
    assert core.PickSettings(mode=core.MODE_WINDOW).simulated_texts() == (
        "START", "STOP")


def test_the_simulated_port_sends_start_and_stop_in_turn():
    clock = Clock()
    port = core.SimulatedPort(1.0, ["START", "STOP"], b"\n", clock=clock)
    port.timeout = 0.0
    clock.t += 1.5
    assert port.read(64) == b"START\n"
    clock.t += 1.5
    assert port.read(64) == b"STOP\n"
    assert port.send_next() == "START" and port.read(64) == b"START\n"


def test_a_window_saves_every_frame_from_start_to_stop(tmp_path):
    clock = Clock()
    gate, saver = window_gate(clock, tmp_path, pad_before=2, pad_after=2)
    for i in range(1, 4):                     # 1-3 before the start
        clock.t += 0.01
        gate.tag(frame(i, value=i * 10))
    win = gate.open_window(1, "START")
    for i in range(4, 9):                     # 4-8 in the window
        clock.t += 0.01
        gate.tag(frame(i, value=i * 10))
    gate.close_window("STOP")
    for i in range(9, 13):                    # 9, 10 after; 11, 12 not
        clock.t += 0.01
        gate.tag(frame(i, value=i * 10))
    assert saver.wait(10.0)
    folder = tmp_path / "run1_picked" / "window_0001"
    names = sorted(p.name for p in folder.iterdir())
    assert names == sorted([f"frame_{i}.png" for i in range(2, 11)]
                           + ["max.png", "sum.tif", "sum_preview.png"])
    assert (png_array((folder / "max.png").read_bytes()) == 100).all()
    _, bits, _, data = core.read_tiff((folder / "sum.tif").read_bytes())
    assert bits == 32
    assert set(np.frombuffer(data, "<u4").tolist()) == {
        sum(i * 10 for i in range(2, 11))}
    (row,) = picks_rows(tmp_path)
    assert row["kind"] == "window" and row["message"] == "START"
    assert row["stop_message"] == "STOP" and row["status"] == "ok"
    assert (row["before_got"], row["between_got"], row["after_got"]) == (
        "2", "5", "2")
    assert (row["first_frame"], row["last_frame"]) == ("2", "10")
    assert row["frames_saved"] == "9" and row["frames_lost"] == "0"
    assert float(row["window_s"]) == pytest.approx(0.05)
    assert win.done and gate.windows_open == 0


def test_a_window_with_nothing_after_the_stop_is_saved_at_once(tmp_path):
    clock = Clock()
    gate, saver = window_gate(clock, tmp_path, save_frames=False)
    gate.open_window(1, "START")
    feed(gate, clock, 1, 3)
    gate.close_window("STOP")
    assert saver.wait(10.0)
    names = sorted(p.name for p in
                   (tmp_path / "run1_picked" / "window_0001").iterdir())
    assert names == ["max.png", "sum.tif", "sum_preview.png"]
    assert picks_rows(tmp_path)[0]["between_got"] == "3"


def test_seconds_after_the_stop_finish_on_time(tmp_path):
    clock = Clock()
    gate, saver = window_gate(clock, tmp_path, unit=core.UNIT_SECONDS,
                              pad_after=0.5)
    gate.open_window(1, "START")
    feed(gate, clock, 1, 2)
    gate.close_window("STOP")
    feed(gate, clock, 3, 4)                   # 0.02 s after: kept
    assert gate.expire() == 0
    clock.t += 1.0                            # no frame comes
    assert gate.expire() == 1
    assert saver.wait(10.0)
    assert picks_rows(tmp_path)[0]["after_got"] == "2"


def test_a_window_with_no_stop_is_saved_at_the_end_of_the_run(tmp_path):
    clock = Clock()
    gate, saver = window_gate(clock, tmp_path)
    gate.open_window(1, "START")
    feed(gate, clock, 1, 4)
    assert gate.close("the run ended") == 1
    assert saver.wait(10.0)
    (row,) = picks_rows(tmp_path)
    assert row["status"] == "no stop came: the run ended"
    assert row["between_got"] == "4" and row["stop_message"] == ""


def test_window_frames_never_stack_up_past_the_memory_limit(tmp_path):
    class Stuck:
        """A saver that never gets round to writing."""

        def __init__(self):
            self.calls = []

        def put_call(self, fn):
            self.calls.append(fn)

    clock = Clock()
    gate, saver = window_gate(clock, tmp_path, saver=Stuck(),
                              memory_gb=0.05)
    win = gate.open_window(1, "START")
    for i in range(1, 11):                    # 10 MB each, limit ~53 MB
        clock.t += 0.01
        image = np.zeros((2500, 2000), np.uint16)
        gate.tag(SimpleNamespace(image=image, index=i, meta={}))
    assert win.between_got == 5 and win.lost == 5
    for fn in list(saver.calls):              # the disk catches up
        fn()
    clock.t += 0.01
    gate.tag(SimpleNamespace(image=np.zeros((2500, 2000), np.uint16),
                             index=11, meta={}))
    assert win.between_got == 6


def test_stack_and_stacker_agree():
    images = [np.array([[1, 9], [3, 4]], np.uint16),
              np.array([[5, 2], [7, 0]], np.uint16)]
    top, total, used, skipped = core.stack(images, True, True)
    stacker = core.Stacker(True, True)
    for image in images:
        stacker.add(image)
    top2, total2 = stacker.result()
    assert (top == top2).all() and (total == total2).all()
    assert top.tolist() == [[5, 9], [7, 4]] and used == 2 and not skipped


def serial_window_plugin(tmp_path, **values):
    plugin = BufferPickPlugin()
    said = []
    ctx = SimpleNamespace(settings=lambda: {}, save_settings=lambda v: None,
                          say=said.append, cameras=lambda: {})
    plugin.activate(ctx)
    plugin.update_settings({"port": core.SIMULATED_PORT, "enabled": True,
                            "simulated_every_s": 3600,
                            "mode": core.MODE_WINDOW, **values})
    return plugin


def wait_for(test, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not test() and time.monotonic() < deadline:
        time.sleep(0.01)
    return test()


def test_the_plugin_opens_and_closes_windows_on_serial_messages(tmp_path):
    plugin = serial_window_plugin(tmp_path, start_text="BEGIN",
                                  stop_text="END")
    try:
        gate, _ = gate_wraps.wrap("cam1", Books(), "runW", tmp_path, 30.0)
        plan = api.RunPlan(base="runW", cameras={
            "cam1": api.RunCamera(name="cam1", kind="frame", capture={
                "mode": api.MODE_SNAPSHOT})})
        assert plugin.check_start(plan) == ""
        plugin.on_run_started(api.RunInfo(run="runW",
                                          folders={"cam1": tmp_path}))
        gate.tag(frame(1))                    # before: not saved
        plugin.send_test("layer 7 BEGIN")
        assert wait_for(lambda: plugin.window == 1)
        for i in range(2, 6):
            gate.tag(frame(i))
        plugin.send_test("hello")             # neither: ignored
        plugin.send_test("layer 7 END")
        assert wait_for(lambda: plugin.window == 0)
        gate.tag(frame(6))                    # after: not saved
        out = plugin.on_run_finished(api.RunInfo(run="runW",
                                                 folders={"cam1": tmp_path}))
        assert plugin.saver.wait(5.0)
        assert out["windows"] == 1 and out["messages"] == 3
        names = sorted(p.name for p in
                       (tmp_path / "runW_picked" / "window_0001").iterdir())
        assert [n for n in names if n.startswith("frame_")] == [
            "frame_2.png", "frame_3.png", "frame_4.png", "frame_5.png"]
        log = "\n".join(plugin.log)
        assert "'layer 7 BEGIN' -> window 1 started" in log
        assert "'layer 7 END' -> window 1 stopped" in log
        assert "'hello'\n" in log + "\n"
    finally:
        plugin.deactivate()


def test_start_now_and_stop_now(tmp_path):
    plugin = serial_window_plugin(tmp_path)
    try:
        assert "no run is buffering" in plugin.window_now(True)
        gate, _ = gate_wraps.wrap("cam1", Books(), "runB", tmp_path, 30.0)
        plan = api.RunPlan(base="runB", cameras={
            "cam1": api.RunCamera(name="cam1", kind="frame", capture={
                "mode": api.MODE_SNAPSHOT})})
        assert plugin.check_start(plan) == ""
        plugin.on_run_started(api.RunInfo(run="runB",
                                          folders={"cam1": tmp_path}))
        assert plugin.window_now(False) == "no window is open"
        assert plugin.window_now(True) == "window 1 started"
        assert plugin.window_now(True) == "a window is open already"
        feed(gate, Clock(), 1, 3)
        assert plugin.window_now(False) == "window 1 stopped"
        plugin.on_run_finished(api.RunInfo(run="runB",
                                           folders={"cam1": tmp_path}))
        assert plugin.saver.wait(5.0)
        assert picks_rows(tmp_path, "runB")[0]["between_got"] == "3"
    finally:
        plugin.deactivate()


class FakeLines:
    """A Basler's hardware_trigger facet, as far as lines go."""

    def __init__(self, level=False, lines=("Line1", "Line3")):
        self.level = level
        self._lines = tuple(lines)
        self.watching = None

    def can_watch(self):
        return True

    def lines(self):
        return self._lines

    def states(self, lines=()):
        return {l: self.level for l in (lines or self._lines)}

    def watch(self, lines, fire, edge="RisingEdge"):
        self.watching = SimpleNamespace(lines=tuple(lines), fire=fire,
                                        edge=edge, note="", error="",
                                        stopped=False)
        self.watching.stop = lambda: setattr(self.watching, "stopped", True)
        return self.watching

    def go(self, level):
        """The line changes: one edge."""
        self.level = level
        self.watching.fire(self.watching.lines[0])


def line_plugin(tmp_path, hardware, **values):
    plugin = BufferPickPlugin()
    handles = {"cam1": SimpleNamespace(kind="frame", connected=True,
                                       facet=lambda n: hardware
                                       if n == "hardware_trigger" else None)}
    plugin.activate(SimpleNamespace(settings=lambda: {},
                                    save_settings=lambda v: None,
                                    say=lambda t: None,
                                    cameras=lambda: handles))
    plugin.update_settings({"enabled": True, "mode": core.MODE_WINDOW,
                            "window_from": core.FROM_LINE, "line": "Line3",
                            **values})
    return plugin


def line_run(plugin, tmp_path, run="runL"):
    gate, _ = gate_wraps.wrap("cam1", Books(), run, tmp_path, 30.0)
    plan = api.RunPlan(base=run, cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame", capture={
            "mode": api.MODE_SNAPSHOT})})
    assert plugin.check_start(plan) == ""
    plugin.on_run_started(api.RunInfo(run=run, folders={"cam1": tmp_path}))
    return gate


def test_a_line_going_high_then_low_makes_a_window(tmp_path):
    hardware = FakeLines(level=False)
    plugin = line_plugin(tmp_path, hardware)
    try:
        gate = line_run(plugin, tmp_path)
        assert plugin.listener is None, "no serial port in a line window"
        assert hardware.watching.lines == ("Line3",)
        assert hardware.watching.edge == "AnyEdge"
        gate.tag(frame(1))
        hardware.go(True)
        assert plugin.window == 1
        for i in range(2, 5):
            gate.tag(frame(i))
        hardware.go(False)
        assert plugin.window == 0
        gate.tag(frame(5))
        hardware.go(True)
        gate.tag(frame(6))
        hardware.go(False)
        out = plugin.on_run_finished(api.RunInfo(run="runL",
                                                 folders={"cam1": tmp_path}))
        assert plugin.saver.wait(5.0)
        assert out["windows"] == 2 and out["line_edges"] == 4
        assert hardware.watching.stopped
        rows = picks_rows(tmp_path, "runL")
        assert [r["between_got"] for r in rows] == ["3", "1"]
        assert rows[0]["message"] == "Line3 high"
        assert rows[0]["stop_message"] == "Line3 low"
    finally:
        plugin.deactivate()


def test_a_line_already_on_at_start_opens_a_window(tmp_path):
    hardware = FakeLines(level=True)
    plugin = line_plugin(tmp_path, hardware)
    try:
        line_run(plugin, tmp_path)
        assert plugin.window == 1
        hardware.go(False)
        assert plugin.window == 0
    finally:
        plugin.deactivate()


def test_active_low_opens_when_the_line_goes_low(tmp_path):
    hardware = FakeLines(level=True)
    plugin = line_plugin(tmp_path, hardware, line_active=core.LINE_LOW)
    try:
        line_run(plugin, tmp_path)
        assert plugin.window == 0
        hardware.go(False)
        assert plugin.window == 1
        hardware.go(True)
        assert plugin.window == 0
    finally:
        plugin.deactivate()


def test_the_window_is_put_right_from_the_lines_level(tmp_path):
    hardware = FakeLines(level=False)
    plugin = line_plugin(tmp_path, hardware)
    try:
        line_run(plugin, tmp_path)
        plugin._tick_stop.set()               # the test reads it itself
        hardware.go(True)
        assert plugin.window == 1
        hardware.level = False                # the low edge went unseen
        from typhon_plugins.buffer_pick import plugin as bp_plugin
        for _ in range(bp_plugin.RESYNC_CHECKS):
            plugin._resync()
        assert plugin.window == 0
        assert "window put right" in "\n".join(plugin.log)
    finally:
        plugin.deactivate()


def test_start_is_refused_for_a_line_the_camera_lacks(tmp_path):
    hardware = FakeLines(lines=("Line1", "Line2"))
    plugin = line_plugin(tmp_path, hardware)
    plan = api.RunPlan(base="r", cameras={
        "cam1": api.RunCamera(name="cam1", kind="frame",
                              capture={"mode": api.MODE_SNAPSHOT})})
    try:
        assert "no input line Line3" in plugin.check_start(plan)
        plugin.update_settings({"line_camera": "cam9"})
        assert "cannot be watched" in plugin.check_start(plan)
    finally:
        plugin.deactivate()


def test_the_window_settings_in_the_window(qapp):
    from typhon_plugins.buffer_pick.panel import BufferPickPanel
    hardware = FakeLines()
    plugin = line_plugin(None, hardware)
    plugin.update_settings({"mode": core.MODE_AROUND})
    panel = BufferPickPanel(plugin)
    try:
        assert panel.pick_button.isVisibleTo(panel)
        assert not panel.start_button.isVisibleTo(panel)
        panel.mode_box.setCurrentText(core.MODE_WINDOW)
        assert plugin.settings.window
        assert panel.start_button.isVisibleTo(panel)
        assert not panel.pick_button.isVisibleTo(panel)
        assert not panel.port_group.isVisibleTo(panel), \
            "a line window uses no serial port"
        panel.from_box.setCurrentText(core.FROM_SERIAL)
        assert panel.port_group.isVisibleTo(panel)
        assert panel.values()["window_from"] == core.FROM_SERIAL
        panel.from_box.setCurrentText(core.FROM_LINE)
        panel.line_camera_box.setCurrentText("cam1")
        assert [panel.line_box.itemText(i) for i in
                range(panel.line_box.count())] == ["Line1", "Line3"]
        assert panel.line_box.currentText() == "Line3"
    finally:
        panel.timer.stop()
        panel.deleteLater()
        plugin.deactivate()


def test_a_real_run_saves_a_start_to_stop_window(ui, monkeypatch, tmp_path):
    import frame_camera
    from council_core import triggered as tg
    from tests.sim_cameras import simulated_row, without_camera_sdks

    without_camera_sdks(monkeypatch)
    monkeypatch.delenv("COUNCIL_SIM_CAMERAS", raising=False)
    strip = ui._plugin_strip
    strip.switch(BP, True)
    try:
        strip.buttons[BP].click()
        panel = strip.windows[BP].inner
        panel.port_box.setCurrentText(core.SIMULATED_PORT)
        panel.enabled_box.setChecked(True)
        panel.sim_every.setValue(3600.0)
        plugin = panel.plugin
        plugin.update_settings({"cameras": ""})    # every camera buffered
        panel.mode_box.setCurrentText(core.MODE_WINDOW)
        panel.from_box.setCurrentText(core.FROM_SERIAL)
        assert plugin.settings.window and plugin.settings.problem() == ""
        rows = frame_camera.list_cameras()["rows"]
        frame_camera.connect(simulated_row(rows, "frame"))
        for key, value in ((tg.MODE_KEY, tg.MODE_SNAPSHOT),
                           (tg.SOURCE_KEY, tg.SOFTWARE)):
            assert frame_camera.set_camera_setting(key, value)["ok"]
        folder = tmp_path / "frames"
        said = frame_camera.start(str(folder))
        assert pump(10.0, until=lambda: plugin.listener is not None and
                    bool(plugin.gates)), said
        assert plugin.send_test() == "sent"           # START
        assert pump(10.0, until=lambda: plugin.window == 1)
        gate = next(iter(plugin.gates.values()))
        seen = gate.frames_seen
        assert pump(10.0, until=lambda: gate.frames_seen >= seen + 4)
        assert plugin.send_test() == "sent"           # STOP
        assert pump(10.0, until=lambda: plugin.window == 0)
        assert pump(10.0, until=lambda: plugin.saver.saved >= 1)
        frame_camera.stop()
        assert plugin.saver.wait(10.0)
        window = next(folder.rglob("*_picked")) / "window_0001"
        frames = sorted(window.glob("frame_*.png"))
        assert len(frames) >= 4, sorted(p.name for p in window.iterdir())
        assert (window / "max.png").exists() and (window / "sum.tif").exists()
    finally:
        panel.plugin.update_settings({"mode": core.MODE_AROUND})
        frame_camera.disconnect()
        strip.switch(BP, False)
