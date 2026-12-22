# run_all: alone
"""
Hardening for long recordings (Andy, 22 December 2026: "any possible memory
issues that could cause the program to crash after 6 hours of 6 different
types of cameras recording").

  * six cameras (and more) fit in one window;
  * the list of files a recording saved costs a number a frame, not a Path
    (measured: 460 MB per million frames before);
  * a session lets go of the writers of earlier runs;
  * the PLC fan lock reads only what was added to the frames CSV;
  * the Optris videos' Stop cannot hang on a stuck writer;
  * a short soak of several cameras: no thread, file or object keeps
    growing (tools/typhon_soak.py runs the long one).
"""
from __future__ import annotations

import csv
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import camera_rig, capture, cameras  # noqa: E402


# ======================================================================
# Six cameras
# ======================================================================
def test_a_window_takes_six_cameras():
    assert camera_rig.MAX_SLOTS >= 6


# ======================================================================
# The saved files' list
# ======================================================================
def test_saved_paths_read_back_as_the_paths_written(tmp_path):
    made = [tmp_path / "run" / f"20261222_120000_frame_{i:06d}.png"
            for i in (1, 2, 3, 999_999, 1_000_000, 12_345_678)]
    odd = tmp_path / "elsewhere" / "picture.png"
    saved = capture.SavedPaths()
    for p in made[:3]:
        saved.append(p)
    saved.append(odd)
    for p in made[3:]:
        saved.append(p)
    want = made[:3] + [odd] + made[3:]
    assert list(saved) == want and len(saved) == len(want)
    assert saved[0] == want[0] and saved[-1] == want[-1]
    assert saved[2:5] == want[2:5] and saved[5:] == want[5:]
    assert saved == want and saved != want[:-1]
    assert capture.SavedPaths() == []
    with pytest.raises(IndexError):
        saved[len(want)]


def test_saved_paths_keep_names_that_are_not_numbered_alike(tmp_path):
    saved = capture.SavedPaths()
    names = ["frame_0001.png", "frame_02.png", "frame_0003.tif",
             "other_0004.png", "frame_0005.png", "noext_0006",
             "frame_0007.png"]
    for n in names:
        saved.append(tmp_path / n)
    assert [p.name for p in saved] == names


def test_a_million_saved_files_cost_a_few_megabytes(tmp_path):
    saved = capture.SavedPaths()
    folder = tmp_path / "20261222_120000" / "cam1"
    for i in range(1, 200_001):
        saved.append(folder / f"20261222_120000_frame_{i:06d}.png")
    # A Path a frame was ~640 bytes (128 MB for these); here it is one
    # 8-byte number a frame, and nothing kept whole. Counted from what it
    # holds, not by tracing allocations: other tests' threads in the same
    # process allocate meanwhile.
    held = sys.getsizeof(saved._numbers) + sys.getsizeof(saved._odd)
    assert held < 4 * 1024 * 1024, held
    assert not saved._odd
    assert saved[-1].name == "20261222_120000_frame_200000.png"


class _Frames(cameras.Device):
    """A tiny camera that sends frames as fast as asked."""

    def __init__(self):
        self.i = 0

    def start(self):
        pass

    def stop(self):
        pass

    def read(self, timeout_ms=1000):
        import numpy as np

        time.sleep(0.001)
        self.i += 1
        return cameras.Frame(image=np.zeros((4, 4), np.uint8), index=self.i,
                             timestamp_us=self.i)


def test_the_writer_lists_its_files_compactly_and_in_order(tmp_path):
    session = capture.CaptureSession(_Frames(), timeout_ms=5)
    session.start()
    try:
        assert session.record_to(capture.Recorder(tmp_path, stem="r_frame"))
        deadline = time.monotonic() + 10
        while session.stats().recorded < 30 and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        session.stop()
        session.record_to(None)
    files = session.written()
    assert isinstance(session._writers[-1].paths, capture.SavedPaths)
    assert len(files) >= 30
    assert all(p.is_file() for p in files)
    numbers = [int(p.stem.rsplit("_", 1)[1]) for p in files]
    assert numbers == sorted(numbers)
    assert session.written(len(files) - 2) == files[-2:]
    session.close()


def test_a_session_lets_go_of_the_writers_of_earlier_runs(tmp_path):
    session = capture.CaptureSession(_Frames(), timeout_ms=5)
    session.start()
    try:
        for n in range(8):
            session.record_to(capture.Recorder(tmp_path / f"run{n}"),
                              reset=True)
            time.sleep(0.03)
            session.record_to(None)
        session.record_to(capture.Recorder(tmp_path / "last"), reset=True)
        time.sleep(0.03)
        # Earlier runs' writers are done: only the running one is kept.
        assert len(session._writers) <= 2, session._writers
        assert session._writers[-1] is session.writer
        assert session.stats().recorded >= 1
    finally:
        session.stop()
        session.close()


def test_the_rate_marks_are_a_deque():
    import collections

    session = capture.CaptureSession(_Frames())
    assert isinstance(session._marks, collections.deque)
    session.reset_stats()
    assert isinstance(session._marks, collections.deque)


# ======================================================================
# The PLC fan lock reads only what is new
# ======================================================================
def test_the_fan_lock_reads_only_the_rows_added_since_it_last_looked(
        tmp_path):
    from typhon_plugins.plc import fan

    index = tmp_path / f"run{fan.INDEX_SUFFIX}"
    with open(index, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "index"])
        for i in range(3):
            w.writerow([f"run_frame_{i:06d}.png", i])
    lock = fan.FanRun.__new__(fan.FanRun)
    lock.folder, lock.run = tmp_path, "run"
    lock._offset, lock._header, lock._seen_rows = 0, None, 0
    assert [r["index"] for r in lock.new_rows()] == ["0", "1", "2"]
    assert lock.new_rows() == []
    with open(index, "a", newline="", encoding="utf-8") as f:
        f.write("run_frame_000003.png,3\nrun_frame_0000")   # half a line
    assert [r["file"] for r in lock.new_rows()] == ["run_frame_000003.png"]
    with open(index, "a", newline="", encoding="utf-8") as f:
        f.write("04.png,4\n")
    assert [r["index"] for r in lock.new_rows()] == ["4"]
    assert lock._seen_rows == 5


# ======================================================================
# The Optris videos' Stop
# ======================================================================
def test_optris_videos_stop_returns_even_when_the_writer_is_stuck(tmp_path):
    from council_core import optris_camera as thermal

    videos = thermal.RunVideos()
    gate = threading.Event()

    class Stuck:
        path = str(tmp_path / "x.mkv")
        fps = 0.0
        skipped = 0
        error = ""

        def add(self, *a):
            gate.wait(30)

        def close(self):
            return 0

    videos.videos = [Stuck()]
    for _ in range(videos.QUEUE_FRAMES + 5):
        videos.put(None, {}, 0.0)
    began = time.monotonic()
    out = videos.stop(timeout=0.5)
    took = time.monotonic() - began
    gate.set()
    assert took < 5.0, took
    assert out.get("still_writing") is True
    assert out["frames_left_out_busy"] >= 4


# ======================================================================
# A short soak of several cameras
# ======================================================================
def test_a_short_soak_of_several_cameras_grows_nothing(tmp_path, monkeypatch):
    """Four cameras of three kinds (two fake EVK4s through the real
    EvkDevice, the simulated frame and event cameras) recording for a
    while: threads, open files and Python objects stay level."""
    monkeypatch.setenv("TYPHON_NO_SPEED_CHECK", "1")
    import frame_camera
    from tools import typhon_soak

    kept = (cameras.discover, cameras.open_camera)
    try:
        report = typhon_soak.soak(0.5, 4, 60.0, 5.0, tmp_path, prune=True,
                                  baslers=0, evk4=2, quiet=True)
    finally:
        cameras.discover, cameras.open_camera = kept
        frame_camera._LIVE.found = None
    samples = report["samples"]
    assert len(report["cameras"]) == 4, report["cameras"]
    assert report["stop"].startswith("Stopped 4 cameras"), report["stop"]
    later = samples[2:]
    assert later, samples
    assert len({s["threads"] for s in later}) == 1, later
    assert max(s["files"] for s in later) - min(s["files"]
                                                for s in later) <= 8, later
    grabbed = later[-1]["grabbed"] - later[0]["grabbed"]
    grew = later[-1]["objects"] - later[0]["objects"]
    assert grabbed > 500, later
    # Before: one Path (and its parts) a frame kept for the whole run.
    assert grew < grabbed // 4, (grew, grabbed)
