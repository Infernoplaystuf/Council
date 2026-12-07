"""
Typhon's slider (council_qt.widgets.capture_review) inside the generated app.

What a real EVK4 test found: the capture was slow, the slider did nothing
after it, and there was no raw file. This covers the slider half: it follows
the capture, its end is live, dragging back reviews while the capture carries
on, Play plays, and PNG / Raw swaps to the same moment of the run.

Everything offscreen, against the Typhon the wireframe generates, driven by
the simulated camera. The raw view uses a stand-in playback here; the real
one is verified against OpenEB in test_event_playback.
"""
from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("COUNCIL_NO_DIALOGS", "1")

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import frame_camera
import run_example_gui as rex
from council_core import event_playback
from council_qt.widgets import capture_review as cr
from tests.sim_cameras import simulated_row
from PySide6.QtWidgets import QApplication

GENERATED = ("app", "handlers", "ui", "ui.main_ui", "ui.ports", "ui.widgets")
RUN = "20260924_120000"


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def typhon_dir(tmp_path_factory):
    return rex.build("typhon", project="typhon",
                     vault_dir=tmp_path_factory.mktemp("vault"), target="qt")


def construct(pdir):
    sys.path.insert(0, str(pdir))
    for name in GENERATED:
        sys.modules.pop(name, None)
    import app as generated
    return generated.App()


@pytest.fixture
def ui(qapp, typhon_dir):
    kept = list(sys.path)
    frame_camera.disconnect()
    app = construct(typhon_dir)
    app.resize(1504, 1016)
    pump(0.05)
    yield app
    app._frame_camera_live.stop()           # this window's tick, for good
    frame_camera.disconnect()
    app._capture_review.close()
    app.close()
    frame_camera._LIVE.reviewer = None
    frame_camera._LIVE.setup_path = None
    sys.path[:] = kept
    for name in GENERATED:
        sys.modules.pop(name, None)


def pump(seconds):
    end = time.monotonic() + seconds
    while True:
        QApplication.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.005)


def pump_until(condition, seconds=10.0):
    """Pump until condition() holds; every caller asserts that it does.

    Returns as soon as it holds, so a generous deadline costs a passing test
    nothing. 3 s failed under load (the whole suite running beside it)."""
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        pump(0.01)
    return condition()


def drag(rv, index):
    """What the user does: move the slider (fires the user-move listener)."""
    rv.scrubber.set(index, notify=True)


def capture_into(ui, folder):
    ui.ports.capture_folder.set(str(folder))
    pump(0.25)
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "event"))
    frame_camera.start(str(folder))


def saved_run(folder, count=10, raw_every_us=20_000, raw=True):
    """A finished run on disk: PNGs, the frames CSV, and (optionally) a .raw."""
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{RUN}_frames.csv", "w", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(("file", "index", "timestamp_us", "raw_t_us", "events"))
        for i in range(1, count + 1):
            name = f"{RUN}_frame_{i:06d}.png"
            Image.fromarray(np.full((48, 64), i, np.uint8)).save(folder / name)
            out.writerow((name, i, 0, i * raw_every_us, 5))
    if raw:
        (folder / f"{RUN}_events.raw").write_bytes(b"% end\n")
    return sorted(folder.glob("*.png"))


class FakePlayback:
    """Stands in for event_playback.RawPlayback."""

    def __init__(self, count, window_us=20_000, done=True, error=""):
        self.window_us = window_us
        self.count = count
        self.done = done
        self.error = error
        self.closed = False
        self.asked = []

    def frame(self, k):
        self.asked.append(k)
        return np.full((48, 64), 128, np.uint8)

    def close(self):
        self.closed = True


def with_playback(rv, playback):
    opened = []

    def opener(path, window_us, **kw):
        opened.append(Path(path))
        playback.opened_with = kw
        return playback

    rv._open_raw = opener
    return opened


# ======================================================================
# Who owns the slider
# ======================================================================
def test_typhon_gets_the_reviewer(ui):
    assert isinstance(ui._capture_review, cr.CaptureReviewer)
    assert getattr(ui.ports, "browse_frame", None) is None, \
        "a generated browser would fight the reviewer for the canvas"


def test_an_app_whose_slider_a_generated_browser_drives_keeps_it(
        qapp, tmp_path):
    """Barbie v5 still declares `drives`; attach must not put a second
    controller on that canvas."""
    kept = list(sys.path)
    pdir = rex.build("barbie_capture_v5", project="v5", vault_dir=tmp_path,
                     target="qt")
    try:
        app = construct(pdir)
        assert getattr(app.ports, "browse_frame", None) is not None
        assert app._capture_review is None
        app.close()
    finally:
        frame_camera._LIVE.reviewer = None
        sys.path[:] = kept
        for name in GENERATED:
            sys.modules.pop(name, None)


# ======================================================================
# During a capture
# ======================================================================
def test_the_slider_grows_while_capturing_and_its_end_is_live(ui, tmp_path):
    """The bug a real EVK4 test found: the range never changed."""
    rv = ui._capture_review
    capture_into(ui, tmp_path)
    assert pump_until(lambda: len(rv.files) >= 5)
    assert rv.live
    assert rv.scrubber.get() == len(rv.files) - 1
    assert rv.scrubber._hi == len(rv.files) - 1
    assert ui.ports.view_status.get().startswith("Live")
    assert ui.ports.current_frame.get() == "", "live is not a file"
    frame_camera.stop()


def test_dragging_back_reviews_while_the_capture_carries_on(ui, tmp_path):
    rv = ui._capture_review
    capture_into(ui, tmp_path)
    assert pump_until(lambda: len(rv.files) >= 6)
    drag(rv, 2)
    pump(0.1)
    assert not rv.live
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[2])
    grown_from = len(rv.files)
    assert pump_until(lambda: len(rv.files) > grown_from + 3)
    assert rv.scrubber.get() == 2, "the capture moved the user's place"
    assert "capturing" in ui.ports.view_status.get()
    frame_camera.stop()


def test_dragging_to_the_end_is_live_again(ui, tmp_path):
    rv = ui._capture_review
    capture_into(ui, tmp_path)
    assert pump_until(lambda: len(rv.files) >= 6)
    drag(rv, 1)
    pump(0.05)
    assert not rv.live
    drag(rv, len(rv.files) - 1)
    pump(0.05)
    assert rv.live
    at = rv.scrubber.get()
    assert pump_until(lambda: rv.scrubber.get() >= at + 3), \
        "live did not follow the new frames"
    assert rv.scrubber.get() == len(rv.files) - 1
    frame_camera.stop()


def test_after_stop_the_slider_covers_every_saved_frame(ui, tmp_path):
    """...and Stop comes back to live: the slider's end is the camera again,
    one before it the run's last saved frame."""
    rv = ui._capture_review
    capture_into(ui, tmp_path)
    assert pump_until(lambda: len(rv.files) >= 5)
    frame_camera.stop()
    assert pump_until(lambda: not rv._growing)
    assert pump_until(lambda: rv.live and frame_camera._LIVE.previewing)
    pump(0.1)
    on_disk = sorted(str(p) for p in tmp_path.glob("*.png"))
    assert sorted(rv.files) == on_disk
    assert rv.scrubber._hi == len(on_disk), "every frame, then live"
    assert ui.ports.view_status.get().startswith("Live · not saving")
    drag(rv, len(on_disk) - 1)
    pump(0.1)
    assert not rv.live
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[-1])


@pytest.mark.parametrize("show_ms", [cr.SHOW_MS, 400],
                         ids=["as-built", "restart-first"])
def test_a_frame_picked_right_after_stop_is_kept_when_the_live_view_is_back(
        ui, tmp_path, monkeypatch, show_ms):
    """Picked after Stop and before the live view is back — the run's last
    frames landing, a frame camera restarting its stream — a saved frame
    stays on screen when the live view returns, with live at the slider's
    end, as one picked a moment later does. Before, the restart took it
    away (_go_live went live), and so did the last frame landing while the
    pick's show was still due (_finished kept what was shown BEFORE it): a
    built Typhon's test lost the pick under a whole-suite run's load. The
    show's delay (SHOW_MS) at 400 ms puts the restart first every time."""
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: len(rv.files) >= 4)
    frame_camera.stop()
    frame_camera._LIVE.session.flush(30)
    assert not frame_camera._LIVE.previewing
    monkeypatch.setattr(cr, "SHOW_MS", show_ms)
    drag(rv, 0)                       # before any tick has seen the Stop
    assert pump_until(lambda: rv._previewing), "the live view did not return"
    assert pump_until(rv.showing_saved), (rv.live, rv.scrubber.get())
    pump(0.3)
    assert rv.showing_saved() and not rv.live, "the pick was taken away"
    assert rv.scrubber.get() == 0, rv.scrubber.get()
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[0])
    assert rv.scrubber._hi == len(rv.files), "live is at the end"
    drag(rv, len(rv.files))
    pump(0.1)
    assert rv.live, "dragging to the end is live again"


def _stopped_with_the_live_view_not_back(ui, tmp_path):
    """Connected, a few frames captured, Stop, the run landed — and a tick
    has seen the Stop while the live view is still to come back: where a
    user's pick almost always falls (the slider ticks 30 times a second)."""
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: len(rv.files) >= 4)
    # The restart waits for a moment the test chooses (_manage_preview
    # leaves a stopped stream alone until preview_retry_at), so the tick
    # below sees the Stop with the live view certainly not back yet.
    frame_camera._LIVE.preview_retry_at = time.monotonic() + 3600
    frame_camera.stop()
    frame_camera._LIVE.session.flush(30)
    rv.tick(None)
    assert not rv._capturing and rv._run_ended, "a tick has seen the Stop"
    assert not frame_camera._LIVE.previewing and not rv._previewing
    return rv


def test_a_frame_picked_after_a_tick_has_seen_stop_is_kept_too(ui, tmp_path):
    """The same pick as above, made after a tick has seen the Stop (the
    usual case: the case above drags before any tick has, so it never
    reaches this branch) — still kept when the live view comes back."""
    rv = _stopped_with_the_live_view_not_back(ui, tmp_path)
    drag(rv, 0)
    assert rv._keep_pick
    frame_camera._LIVE.preview_retry_at = 0.0        # let it come back
    assert pump_until(lambda: rv._previewing), "the live view did not return"
    pump(0.3)
    assert rv.showing_saved() and not rv.live, "the pick was taken away"
    assert rv.scrubber.get() == 0, rv.scrubber.get()
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[0])
    assert rv.scrubber._hi == len(rv.files), "live is at the end"


def test_a_pick_after_stop_does_not_outlive_a_disconnect(ui, tmp_path):
    """Picked after Stop, then Disconnect before the live view is back: the
    pick belonged to that connection. The next Connect is live ("connected
    means live"), as it is with no pick — not the old saved frame."""
    rv = _stopped_with_the_live_view_not_back(ui, tmp_path)
    drag(rv, 0)
    assert pump_until(rv.showing_saved)
    frame_camera.disconnect()
    pump(0.2)
    assert not rv._run_ended and not rv._keep_pick, \
        "the Disconnect ended the after-Stop gap"
    connect_frame_camera()
    assert pump_until(lambda: rv._previewing), "the live view did not start"
    assert pump_until(lambda: rv.live), (rv.live, rv.showing_saved(),
                                         rv.scrubber.get(), len(rv.files))
    assert not rv.showing_saved()
    assert rv.scrubber.get() == len(rv.files), "at the live end"


def test_a_pick_after_stop_does_not_outlive_another_folder(ui, tmp_path):
    """Picked after Stop, then another folder chosen before the live view is
    back: the pick was a frame of the old folder, and choosing the new one
    showed its first frame instead. The live view coming back is live, as it
    is in a folder chosen with no pick — not that first frame. Before, the
    folder change reset the frame on screen but left the pick set, and
    _go_live kept it."""
    other = tmp_path / "other"
    saved_run(other)
    run = tmp_path / "run"
    run.mkdir()
    rv = _stopped_with_the_live_view_not_back(ui, run)
    drag(rv, 0)
    assert rv._keep_pick
    ui.ports.capture_folder.set(str(other))
    assert pump_until(lambda: rv._root_key == cr._key(other)
                      and len(rv.files) == 10), (rv.root, len(rv.files))
    assert not rv._previewing, "the live view is still to come back"
    frame_camera._LIVE.preview_retry_at = 0.0        # let it come back
    assert pump_until(lambda: rv._previewing), "the live view did not return"
    assert pump_until(lambda: rv.live), (rv.live, rv.showing_saved(),
                                         rv.scrubber.get(), len(rv.files))
    pump(0.3)
    assert rv.live and not rv.showing_saved(), "the old pick was kept"
    assert rv.scrubber.get() == len(rv.files) == rv.scrubber._hi, \
        "at the live end"
    assert ui.ports.current_frame.get() == "", "live is not a file"


@pytest.mark.parametrize("wait", [0.0, 1.5], ids=["at-once", "after-1.5s"])
def test_a_disconnect_during_a_capture_then_a_pick_still_connects_live(
        ui, tmp_path, wait):
    """Disconnect in the middle of a capture (no Stop), move the slider —
    straight away or a while later — and Connect: live, as it always was.
    Before, the one tick that saw the Disconnect cleared the after-Stop gap
    on the run's change (frame_camera clears the run) and then opened it
    again because capturing went False in the same tick; the live view had
    not been running during the capture, so _live_lost never closed it, and
    the pick was kept past the Connect, on a saved frame."""
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: len(rv.files) >= 4)
    frame_camera.disconnect()                 # no Stop
    pump(0.2)
    assert not rv._capturing and not rv._previewing
    assert not rv._run_ended, "a Disconnect is not a Stop"
    if wait:
        pump(wait)
    drag(rv, 0)
    assert not rv._keep_pick, "a pick after a Disconnect is not kept"
    pump(0.2)
    connect_frame_camera()
    assert pump_until(lambda: rv._previewing), "the live view did not start"
    assert pump_until(lambda: rv.live), (rv.live, rv.showing_saved(),
                                         rv.scrubber.get(), len(rv.files))
    pump(0.3)
    assert rv.live and not rv.showing_saved()
    assert rv.scrubber.get() == len(rv.files), "at the live end"


class StillCapturing:
    """A capture that is running but, for the moment, saving nothing new —
    so playback can catch up with it. (At a steady 50 windows a second a
    30 fps playback never would, any more than a DVR playing at 1x does.)"""

    def capturing(self):
        return True

    def saving(self):
        return False

    def run(self):
        return "held"

    def written(self, start=0):
        return []

    def raw_growing(self, path):
        return False


class SavingAfterStop:
    """Stopped, with frames still landing one at a time."""

    def __init__(self, folder, count):
        self.folder = folder
        self.pending = [folder / f"{RUN}_frame_{i:06d}.png"
                        for i in range(count + 1, count + 4)]
        self.landed = []

    def capturing(self):
        return False

    def saving(self):
        return bool(self.pending)

    def run(self):
        return RUN

    def written(self, start=0):
        return self.landed[start:]

    def raw_growing(self, path):
        return False

    def land_one(self):
        from PIL import Image

        path = self.pending.pop(0)
        Image.fromarray(np.zeros((48, 64), np.uint8)).save(path)
        self.landed.append(path)


def test_a_stop_while_saving_follows_the_end_until_it_is_all_down(ui, tmp_path):
    """Live at Stop means "show me the end" — the REAL end, once the frames
    still queued have landed, not the last one that existed at Stop."""
    rv = ui._capture_review
    saved_run(tmp_path, count=5)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    rv.feed = StillCapturing()
    assert pump_until(lambda: rv.live)
    feed = SavingAfterStop(tmp_path, 5)
    rv.feed = feed
    pump(0.1)                                     # stopped, still saving
    for _ in range(3):
        feed.land_one()
        pump(0.1)
    pump(0.1)                                     # all down: _finished
    assert len(rv.files) == 8
    assert rv.scrubber.get() == 7
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[7])


def test_a_note_clears_itself(ui, tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "NOTE_SECONDS", 0.2)
    saved_run(tmp_path, raw=False)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    ui._capture_review.toggle_view()
    assert "No raw file" in ui.ports.view_status.get()
    pump(0.5)
    assert ui.ports.view_status.get().startswith("PNG")


def test_playing_during_a_capture_catches_up_to_live(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=8)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    rv.feed = StillCapturing()
    assert pump_until(lambda: rv.live)
    drag(rv, 4)
    pump(0.05)
    assert not rv.live
    rv.play_pause()
    assert pump_until(lambda: rv.live)
    assert not rv.playing
    assert ui.ports.current_frame.get() == ""


def test_the_raw_being_written_is_not_opened(ui, tmp_path):
    """A .raw still being written can be read only to its flushed end, and
    its last window may be partial."""
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)

    class Writing:
        def capturing(self):
            return False

        def saving(self):
            return False

        def run(self):
            return ""

        def written(self, start=0):
            return []

        def raw_growing(self, path):
            return True

    rv.feed = Writing()
    opened = with_playback(rv, FakePlayback(10))
    assert "after Stop" in rv.toggle_view()
    assert opened == [] and rv.mode == cr.PNG


# ======================================================================
# Playing
# ======================================================================
def test_play_advances_and_stops_at_the_end(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=8)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert "Playing" in frame_camera.play_pause()["summary"]
    assert pump_until(lambda: not rv.playing)
    assert rv.scrubber.get() == 7
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[7])


def test_play_at_the_end_starts_over(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=8)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    drag(rv, 7)
    pump(0.05)
    rv.play_pause()
    pump(0.08)
    assert rv.scrubber.get() < 7
    rv.play_pause()


def test_pause_stops_where_it_is(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=40)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    rv.play_pause()
    pump(0.2)
    assert "Paused" in frame_camera.play_pause()["summary"]
    at = rv.scrubber.get()
    pump(0.2)
    assert rv.scrubber.get() == at and 0 < at < 39


def test_png_playback_runs_near_thirty_frames_a_second(ui, tmp_path):
    """A fixed 33 ms AFTER each decode measured 17 fps."""
    rv = ui._capture_review
    saved_run(tmp_path, count=200)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    rv.play_pause()
    pump(1.0)
    rv.play_pause()
    assert rv.scrubber.get() >= 26, rv.scrubber.get()


def test_nothing_to_play_says_so(ui, tmp_path):
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert "No frames" in ui._capture_review.play_pause()


# ======================================================================
# PNG <-> raw
# ======================================================================
def test_toggle_without_a_raw_says_so(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, raw=False)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert "No raw file" in frame_camera.toggle_view()["summary"]
    assert rv.mode == cr.PNG


def test_png_to_raw_lands_on_the_same_moment(ui, tmp_path):
    """From the CSV: PNG 6's last event was 120 ms into the .raw."""
    rv = ui._capture_review
    saved_run(tmp_path, count=10)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(50)
    opened = with_playback(rv, playback)
    drag(rv, 5)
    pump(0.1)
    rv.toggle_view()
    pump(0.05)
    assert opened == [tmp_path / f"{RUN}_events.raw"]
    assert rv.mode == cr.RAW
    assert rv.scrubber.get() == event_playback.window_for(6 * 20_000, 20_000)
    assert rv.scrubber._hi == 49
    assert ui.ports.current_frame.get() == "", "a raw window is not a file"
    assert ui.ports.view_status.get().startswith("Raw")


def test_raw_to_png_lands_back_on_the_same_png(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=10)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(50)
    with_playback(rv, playback)
    drag(rv, 5)
    pump(0.1)
    rv.toggle_view()
    pump(0.05)
    rv.toggle_view()
    pump(0.05)
    assert rv.mode == cr.PNG
    assert rv.scrubber.get() == 5
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[5])
    assert playback.closed, "the raw file was left open"


def test_the_raw_view_fills_in_while_it_is_read(ui, tmp_path):
    """A long recording opens at once; the place you asked for is shown as
    soon as the reader gets there."""
    rv = ui._capture_review
    saved_run(tmp_path, count=10)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(0, done=False)
    with_playback(rv, playback)
    drag(rv, 8)
    pump(0.1)
    rv.toggle_view()
    target = event_playback.window_for(9 * 20_000, 20_000)
    assert rv.mode == cr.RAW and playback.asked == []
    assert "reading" in rv.view_text()
    playback.count = target - 2
    pump(0.1)
    assert playback.asked == [], "showed a window before the one asked for"
    playback.count = target + 5
    pump(0.1)
    assert rv.scrubber.get() == target and playback.asked[-1] == target
    playback.done = True
    pump(0.1)
    assert "reading" not in rv.view_text()


def test_raw_playback_runs_in_real_time(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    with_playback(rv, FakePlayback(500))
    rv.toggle_view()
    pump(0.05)
    drag(rv, 0)
    pump(0.05)
    rv.play_pause()
    pump(1.0)
    rv.play_pause()
    assert 35 <= rv.scrubber.get() <= 60, rv.scrubber.get()


def test_an_empty_raw_goes_back_to_the_pngs(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    with_playback(rv, FakePlayback(0, done=True))
    rv.toggle_view()
    pump(0.1)
    assert rv.mode == cr.PNG
    assert "no events" in rv.view_text()


def test_a_raw_that_cannot_be_opened_says_why(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)

    def refuse(path, window_us, **kw):
        raise event_playback.RawUnavailable("the raw view needs the Metavision SDK")

    rv._open_raw = refuse
    assert "Metavision SDK" in rv.toggle_view()
    assert rv.mode == cr.PNG


def test_changing_folder_closes_the_raw(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path / "a")
    ui.ports.capture_folder.set(str(tmp_path / "a"))
    pump(0.3)
    playback = FakePlayback(20)
    with_playback(rv, playback)
    rv.toggle_view()
    saved_run(tmp_path / "b", count=3)
    ui.ports.capture_folder.set(str(tmp_path / "b"))
    pump(0.3)
    assert playback.closed and rv.mode == cr.PNG
    assert len(rv.files) == 3


def test_a_new_capture_leaves_the_raw_view(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(20)
    with_playback(rv, playback)
    rv.toggle_view()
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "event"))
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: rv.live)
    assert playback.closed and rv.mode == cr.PNG
    frame_camera.stop()


# ======================================================================
# Showing a saved frame, and the ROI box
# ======================================================================
def test_a_12_bit_frame_is_shown_as_the_camera_saw_it(tmp_path):
    """Divided by 256 (the generated browser's rule), 0..4095 shows almost
    black; shifted by the bits it uses, it fills the display range."""
    from PIL import Image

    data = np.linspace(0, 4095, 64 * 48).astype(np.uint16).reshape(48, 64)
    path = tmp_path / "mono12.png"
    Image.fromarray(data).save(path)
    shown = cr.DisplayDecoder()(str(path))
    assert shown.dtype == np.uint8
    assert shown.max() == 255


def test_the_display_shift_never_shrinks_within_a_folder(tmp_path):
    """Per frame, a dark frame would get a smaller shift and flash brighter."""
    from PIL import Image

    bright = np.full((8, 8), 4095, np.uint16)
    dark = np.full((8, 8), 200, np.uint16)
    Image.fromarray(bright).save(tmp_path / "a.png")
    Image.fromarray(dark).save(tmp_path / "b.png")
    decode = cr.DisplayDecoder()
    decode(str(tmp_path / "a.png"))
    assert int(decode(str(tmp_path / "b.png")).max()) == 200 >> 4


def test_the_roi_box_goes_both_ways(ui, tmp_path):
    """"Save cropped frames" and "Apply area to camera" read the entry; the
    box is drawn on the canvas."""
    canvas = ui.ports.live_view.widget
    canvas.set_roi((10, 20, 30, 40), notify=True)
    assert ui.ports.roi.get() == "10, 20, 30, 40"
    ui.ports.roi.set("1, 2, 33, 44")
    pump(0.05)
    assert canvas.get_roi() == (1, 2, 33, 44)


def test_natural_order_matches_the_generated_browser():
    names = ["f_10.png", "f_9.png", "f_100.png"]
    assert sorted(names, key=cr.natural_key) == ["f_9.png", "f_10.png",
                                                 "f_100.png"]


def test_a_run_name_is_read_from_its_files():
    assert cr.run_of("20260924_120000_frame_000003.png") == "20260924_120000"
    assert cr.run_of("20260924_120000_2_frame_000003.png") == "20260924_120000_2"
    assert cr.run_of("holiday.png") == ""
    assert cr.run_of_raw("20260924_120000_2_events.raw") == "20260924_120000_2"


# ======================================================================
# The live preview inside Typhon
# ======================================================================
def connect_event_camera():
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "event"))


def test_connected_with_an_empty_folder_shows_the_camera_live(ui, tmp_path):
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    canvas = ui.ports.live_view.widget
    assert pump_until(lambda: canvas._base is not None), "no live frame"
    assert ui.ports.view_status.get() == "Live · not saving"
    assert ui.ports.current_frame.get() == ""
    assert ui.ports.capture_status.get().startswith("Live view — not saving")
    pump(0.3)
    assert list(tmp_path.iterdir()) == [], "the preview saved something"


def test_a_folder_with_frames_still_shows_the_camera_live(ui, tmp_path):
    """The user's request: connected means live, whatever the folder holds.
    The saved frames are behind it on the slider (the DVR rule)."""
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert ui.ports.view_status.get().startswith("PNG 1 / 10")
    connect_event_camera()
    assert pump_until(lambda: rv.live and frame_camera._LIVE.previewing)
    assert frame_camera._LIVE.session.running
    assert rv.scrubber._hi == 10 and rv.scrubber.get() == 10
    assert ui.ports.view_status.get() == \
        "Live · not saving · drag back for 10 saved"
    canvas = ui.ports.live_view.widget
    assert pump_until(lambda: canvas._base is not None
                      and canvas._base.width() == 640), "no live frame"
    assert len(list(tmp_path.glob("*.png"))) == 10, \
        "the live view saved something"


def test_dragging_back_reviews_while_the_camera_stays_live(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: rv.live)
    drag(rv, 3)
    pump(0.1)
    assert not rv.live and rv.showing_saved()
    assert ui.ports.current_frame.get() == os.path.basename(rv.files[3])
    assert ui.ports.view_status.get() == "PNG 4 / 10 · live at the end"
    assert frame_camera._LIVE.session.running, "reviewing stopped the camera"
    canvas = ui.ports.live_view.widget
    shown = canvas._base
    pump(0.2)
    assert canvas._base is shown, "a live frame replaced the reviewed one"
    drag(rv, 10)
    pump(0.1)
    assert rv.live and not rv.showing_saved()
    assert ui.ports.current_frame.get() == ""


def test_playing_to_the_end_of_the_saved_frames_goes_live(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path, count=6)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: rv.live)
    drag(rv, 2)
    pump(0.05)
    rv.play_pause()
    assert pump_until(lambda: rv.live)
    assert rv.scrubber.get() == 6


def test_back_from_the_raw_view_stays_on_its_png_with_live_at_the_end(
        ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: rv.live)
    drag(rv, 4)
    pump(0.1)
    with_playback(rv, FakePlayback(20))
    rv.toggle_view()
    assert pump_until(lambda: not frame_camera._LIVE.previewing)
    rv.toggle_view()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    pump(0.1)
    assert not rv.live and rv.mode == cr.PNG
    assert rv.scrubber._hi == 10, "the live end came back"
    assert ui.ports.current_frame.get() != ""


def test_choosing_another_folder_keeps_the_live_view(ui, tmp_path):
    rv = ui._capture_review
    saved_run(tmp_path / "old")
    ui.ports.capture_folder.set(str(tmp_path / "old"))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: rv.live)
    (tmp_path / "new").mkdir()
    ui.ports.capture_folder.set(str(tmp_path / "new"))
    assert pump_until(lambda: ui.ports.view_status.get() == "Live · not saving")
    assert frame_camera._LIVE.previewing and rv.scrubber._hi == 0


def test_start_capture_from_the_preview_goes_live_and_saves(ui, tmp_path):
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: len(rv.files) >= 5)
    assert rv.live and ui.ports.view_status.get().startswith("Live")
    frame_camera.stop()
    assert pump_until(lambda: rv.live and frame_camera._LIVE.previewing), \
        "Stop did not come back to the live view"
    assert ui.ports.capture_status.get().startswith("Live view — not saving")
    assert "last run:" in ui.ports.capture_status.get()


def test_after_stop_the_live_line_counts_what_the_run_saved(ui, tmp_path):
    """Before: "last run: 0 saved" after a run that saved every frame. The
    live view coming back after Stop starts its counts afresh, and the note
    read the run's numbers from those - after the reset. A frame camera's
    stream (and a Basler's) is restarted for the live view; an EVK4's is
    not, which is why only some runs said 0."""
    import re

    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    frame_camera.start(str(tmp_path))
    assert pump_until(lambda: len(list(tmp_path.rglob("*.png"))) >= 5)
    frame_camera.stop()
    assert pump_until(lambda: frame_camera._LIVE.previewing), \
        "Stop did not come back to the live view"
    pump(0.3)
    line = ui.ports.capture_status.get()
    said = re.search(r"last run: (\d+) saved", line)
    assert said, line
    saved = len(list(tmp_path.rglob("*.png")))
    assert int(said.group(1)) == saved > 0, line


def test_disconnecting_during_the_preview_clears_the_picture(ui, tmp_path):
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    canvas = ui.ports.live_view.widget
    assert pump_until(lambda: canvas._base is not None)
    frame_camera.disconnect()
    pump(0.2)
    assert canvas._base is None, "the last preview frame was left looking live"
    assert ui.ports.view_status.get() == "No frames yet"


def test_the_raw_view_turns_the_preview_off(ui, tmp_path):
    """No preview over a raw file being looked at."""
    rv = ui._capture_review
    (tmp_path / f"{RUN}_events.raw").write_bytes(b"% end\n")
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_event_camera()
    assert pump_until(lambda: frame_camera._LIVE.previewing)
    with_playback(rv, FakePlayback(20))
    rv.toggle_view()
    assert pump_until(lambda: not frame_camera._LIVE.session.running)
    assert rv.mode == cr.RAW


def test_the_raw_view_is_anchored_at_the_runs_origin(ui, tmp_path):
    """The origin comes from the run's CSV (timestamp_us - raw_t_us)."""
    rv = ui._capture_review
    saved_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(50)
    with_playback(rv, playback)
    rv.toggle_view()
    assert playback.opened_with == {"origin_us": 0 - 20_000}



# ======================================================================
# Pop out, and the run's own window in the raw view
# ======================================================================
def test_pop_out_copies_the_picture_into_its_own_window(ui, tmp_path):
    from council_qt.widgets import pop_out as popping

    saved_run(tmp_path, count=3)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    canvas = ui.ports.live_view.widget
    out = frame_camera.pop_out()
    window = frame_camera._LIVE.popouts[-1]
    assert "Popped out" in out["summary"]
    assert window.windowTitle() == f"{RUN}_frame_000001.png"
    assert window.canvas._base == canvas._base            # same pixels ...
    drag(ui._capture_review, 2)
    pump(0.1)
    assert window.canvas._base != canvas._base            # ... its own copy
    window.close()


def test_a_popped_out_window_goes_full_screen_and_back(ui, tmp_path):
    saved_run(tmp_path, count=2)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    frame_camera.pop_out()
    window = frame_camera._LIVE.popouts[-1]
    window.toggle_full_screen()
    pump(0.05)
    assert window.isFullScreen()
    window.leave_full_screen()
    pump(0.05)
    assert not window.isFullScreen()
    window.close()


def test_nothing_to_pop_out_says_so(ui, tmp_path):
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert "Nothing to pop out" in frame_camera.pop_out()["summary"]


def test_a_pop_out_slides_through_saved_pictures_of_its_own(ui, tmp_path):
    """Picture + slider (Andy, 7 December 2026): the window's own slider
    picks saved pictures; the main view stays where it was."""
    saved_run(tmp_path, count=5, raw=False)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    drag(ui._capture_review, 1)
    pump(0.1)
    frame_camera.pop_out()
    window = frame_camera._LIVE.popouts[-1]
    assert window.mode == "picture"
    assert window.slider.maximum() == 4 and window.slider.value() == 1
    assert not window.live_btn.isEnabled(), "no camera to watch live"
    window.slider.setValue(3)
    pump(0.05)
    assert window.windowTitle() == f"{RUN}_frame_000004.png"
    assert "4 / 5" in window.where.text()
    assert ui._capture_review.scrubber.get() == 1, "main slider untouched"
    window.set_mode("live")                   # nothing to watch: stays put
    assert window.mode == "picture"
    window.close()


def test_pop_outs_show_each_camera_live_in_its_own_window(ui, tmp_path):
    """Live (Andy, 7 December 2026): one pop-out per camera, each fed its
    own camera's frames, larger than a Multicam tile."""
    ui.ports.capture_folder.set(str(tmp_path))
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "frame"))
    frame_camera.connect(simulated_row(rows, "event"))
    try:
        assert pump_until(lambda: ui._capture_review.live)
        frame_camera.pop_out()
        second = frame_camera._LIVE.popouts[-1]
        assert second.mode == "live" and second.camera == "cam2"
        frame_camera.pop_out()
        first = frame_camera._LIVE.popouts[-1]
        first.set_camera("cam1")
        assert first.windowTitle() == "cam1 · live"
        assert not first.camera_box.isHidden()
        for window in (first, second):
            window._base_before = window.canvas._base
            window._last_live = 0.0
        assert pump_until(lambda: all(
            w.canvas._base is not None and w.canvas._base is not
            w._base_before for w in (first, second)))
        # Each shows its own camera: the frame camera's picture is not the
        # event camera's.
        assert first.canvas._base.size() != second.canvas._base.size() or \
            first.canvas._base != second.canvas._base
        assert first.where.text().startswith("Live · cam1")
        # Back to a saved picture, and live again.
        first.set_mode("picture")
        assert first.mode == "picture" and first.slider.isVisibleTo(first)
        first.set_mode("live")
        assert first.mode == "live" and not first.slider.isVisibleTo(first)
        first.close()
        second.close()
        pump(0.05)
        assert frame_camera._live_popouts() == []
    finally:
        frame_camera.shutdown()


def test_only_a_live_pop_out_asks_for_its_cameras_stream(ui):
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "frame"))
    try:
        assert pump_until(lambda: ui._capture_review.live)
        frame_camera.pop_out()
        window = frame_camera._LIVE.popouts[-1]
        assert frame_camera._popout_wants_live(frame_camera._RIG.active.name)
        window.set_mode("picture")
        assert not frame_camera._popout_wants_live(
            frame_camera._RIG.active.name)
        window.close()
    finally:
        frame_camera.shutdown()


def test_the_raw_view_uses_the_runs_own_window(ui, tmp_path):
    """A run captured at 200 fps has 5 ms pictures; its raw view too."""
    rv = ui._capture_review
    saved_run(tmp_path)
    text = (tmp_path / f"{RUN}_frames.csv").read_text()
    lines = text.splitlines()
    lines[0] += ",window_us"
    lines[1:] = [l + ",5000" for l in lines[1:]]
    (tmp_path / f"{RUN}_frames.csv").write_text("\n".join(lines) + "\n")
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    opened = []

    def opener(path, window_us, **kw):
        opened.append(window_us)
        return FakePlayback(50, window_us=window_us)

    rv._open_raw = opener
    rv.toggle_view()
    assert opened == [5000]


def test_the_raw_view_shows_the_runs_area_from_its_camera_record(
        ui, tmp_path):
    """A bird-bath run: the .raw holds the whole sensor, the PNGs the area
    around the bath. The raw view is opened with the area the run's camera
    record names, so it shows what the PNGs show; a run with a damaged
    record (or none — the test above) is shown whole, as before."""
    from council_core import camera_record

    rv = ui._capture_review
    saved_run(tmp_path)
    camera_record.write(tmp_path, RUN, camera_record.build(
        run=RUN, camera={"model": "IMX636", "kind": "event"},
        sensor=(1280, 720), area=(400, 200, 64, 48)))
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    playback = FakePlayback(50)
    with_playback(rv, playback)
    rv.toggle_view()
    assert playback.opened_with == {"origin_us": 0 - 20_000,
                                    "area": (400, 200, 64, 48)}
    rv.toggle_view()
    (tmp_path / f"{RUN}_camera.json").write_text("{damaged",
                                                 encoding="utf-8")
    playback = FakePlayback(50)
    with_playback(rv, playback)
    rv.toggle_view()
    assert playback.opened_with == {"origin_us": 0 - 20_000}


# ======================================================================
# The live picture and the camera's area, inside Typhon
# ======================================================================
def connect_frame_camera():
    rows = frame_camera.list_cameras()["rows"]
    frame_camera.connect(simulated_row(rows, "frame"))


def test_a_12_bit_live_frame_is_shown_as_the_camera_saw_it(ui, tmp_path):
    """Before: a uint16 frame went to a Grayscale8 QImage as raw bytes —
    the 12-bit value 640 showed as 128 and 2, side by side."""
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: rv.live)
    frame_camera.set_camera_setting("PixelFormat", "Mono12")
    canvas = ui.ports.live_view.widget
    assert pump_until(lambda: rv.prep.shift == 4)
    pump(0.1)
    image = canvas._base
    band = image.height() // 2                     # the +40 band, x16
    # Many pixels, so the moving bright column cannot decide it; shown as
    # bytes, they alternate 128 / 2.
    values = sorted(image.pixelColor(x, band).red() for x in range(300, 341))
    assert values[len(values) // 2] == 40, values
    assert values.count(40) >= len(values) - 2, values


def test_drawing_on_the_live_view_sets_that_part_of_the_sensor(ui, tmp_path):
    """The user's flow: draw a box on the live picture, Apply area to
    camera, then draw a smaller one inside the new picture — each lands
    where it was drawn, and the crop box is cleared, never filled with the
    camera's area."""
    rv = ui._capture_review
    canvas = ui.ports.live_view.widget
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    connect_frame_camera()
    assert pump_until(lambda: rv.live and canvas._base is not None)
    canvas.set_roi((100, 60, 320, 240), notify=True)
    assert ui.ports.roi.get() == "100, 60, 320, 240"
    ui.on_btn_apply_area_to_camera()
    device = frame_camera._LIVE.device
    assert device.roi().as_tuple() == (100, 60, 320, 240)
    assert ui.ports.roi.get() == "", "the crop box kept a stale box"
    assert pump_until(lambda: canvas._base.width() == 320)
    pump(0.1)
    canvas.set_roi((8, 10, 64, 32), notify=True)
    ui.on_btn_apply_area_to_camera()
    assert device.roi().as_tuple() == (108, 70, 64, 32)
    ui.on_btn_full_sensor()
    assert device.roi().as_tuple() == (0, 0, 640, 480)


def test_a_lower_bit_depth_after_a_higher_one_is_not_shown_dark(ui):
    """The live view's shift is per pixel format (Frame.meta["format"]):
    after Mono16 the same shift made a Mono12 picture 1/16 as bright."""
    from council_core.cameras import Frame

    rv = ui._capture_review
    rv.live = True
    canvas = ui.ports.live_view.widget
    for fmt, value in (("Mono16", 65280), ("Mono12", 4080)):
        frame = Frame(np.full((48, 64), value, np.uint16), 1, 0,
                      {"kind": "frame", "format": fmt})
        assert rv.tick(frame)
    assert canvas._base.pixelColor(10, 10).red() == 255


def test_saved_runs_of_two_bit_depths_each_fill_the_display(tmp_path):
    """One folder, a Mono16 run then a Mono10 run (a preset changed the
    format between them): reviewed with the first run's shift, the second
    was 1/64 as bright."""
    from PIL import Image

    Image.fromarray(np.full((8, 8), 65280, np.uint16)).save(
        tmp_path / "20261005_100000_frame_000001.png")
    Image.fromarray(np.full((8, 8), 1020, np.uint16)).save(
        tmp_path / "20261005_110000_frame_000001.png")
    decode = cr.DisplayDecoder()
    decode(str(tmp_path / "20261005_100000_frame_000001.png"))
    shown = decode(str(tmp_path / "20261005_110000_frame_000001.png"))
    assert int(shown.max()) == 255


# ======================================================================
# A run that recorded its .raw alone (Andy, 17 November 2026)
# ======================================================================
def raw_only_run(folder, count=10, raw_every_us=20_000):
    """An EVK4 run with "Save pictures while recording" off: the .raw and
    a frames CSV whose rows name no file."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / f"{RUN}_frames.csv", "w", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(("file", "index", "timestamp_us", "raw_t_us", "events",
                      "window_us"))
        for i in range(1, count + 1):
            out.writerow(("", i, 1_000_000 + i * raw_every_us,
                          i * raw_every_us, 5, raw_every_us))
    (folder / f"{RUN}_events.raw").write_bytes(b"% end\n")


class ScriptedFeed:
    def __init__(self):
        self.capturing_now = False
        self.growing = False

    def capturing(self):
        return self.capturing_now

    def saving(self):
        return False

    def run(self):
        return RUN

    def written(self, start=0):
        return []

    def raw_growing(self, path):
        return self.growing

    def previewing(self):
        return False


def test_a_run_with_no_pictures_opens_in_the_raw_view(ui, tmp_path):
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    feed = ScriptedFeed()
    rv.feed = feed
    opened = with_playback(rv, FakePlayback(30))
    feed.capturing_now = True
    rv.tick()
    raw_only_run(tmp_path)
    feed.capturing_now = False
    feed.growing = True                 # the camera has not closed it yet
    rv.tick()
    assert opened == [] and rv.mode == cr.PNG
    feed.growing = False
    rv.tick()
    assert opened == [tmp_path / f"{RUN}_events.raw"]
    assert rv.mode == cr.RAW
    assert "No pictures saved" in ui.ports.view_status.get()


def test_a_run_with_pictures_stays_in_the_png_view(ui, tmp_path):
    rv = ui._capture_review
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    feed = ScriptedFeed()
    rv.feed = feed
    opened = with_playback(rv, FakePlayback(30))
    feed.capturing_now = True
    rv.tick()
    saved_run(tmp_path)
    feed.capturing_now = False
    rv.tick()
    rv.tick()
    assert opened == [] and rv.mode == cr.PNG


def test_make_pictures_from_raw_fills_the_slider(ui, tmp_path):
    rv = ui._capture_review
    raw_only_run(tmp_path, count=8)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    assert rv.files == []
    with_playback(rv, FakePlayback(30))
    rv.toggle_view()
    pump(0.05)
    assert "right-click to make them" in rv.view_text()
    said = rv.make_pictures()
    assert said.startswith("Making 8 pictures")
    assert pump_until(lambda: rv._making is None and len(rv.files) == 8)
    assert "8 pictures made" in ui.ports.view_status.get()
    assert "right-click" not in rv.view_text()
    assert rv.make_pictures().endswith("every picture is made already")


def test_the_canvas_offers_make_pictures_on_a_right_click(ui, tmp_path):
    rv = ui._capture_review
    raw_only_run(tmp_path)
    ui.ports.capture_folder.set(str(tmp_path))
    pump(0.3)
    from PySide6.QtCore import QPoint, Qt

    assert rv.canvas.contextMenuPolicy() == Qt.CustomContextMenu
    rv._canvas_menu(QPoint(5, 5))
    actions = rv._menu.actions()
    assert [a.text() for a in actions] == ["Make pictures from .raw…"]
    assert actions[0].isEnabled()
