"""
A long-run soak of Typhon's recording path: several cameras of different
kinds recording at once in one window, for as long as asked, with what the
process holds measured as it goes (Andy, 22 December 2026: "any possible
memory issues that could cause the program to crash after 6 hours of 6
different types of cameras recording").

WHAT IT RUNS
frame_camera itself, with no window (the functions the Typhon window calls):
connect every camera, one Start, the window's timer work for the cameras not
shown (_tend_others), the slider's feed of new frames, and one Stop. The
cameras are what this PC has without hardware:

  * the simulated frame camera and the simulated event camera,
  * fake EVK4s (tests/fake_rig.py) opened by the REAL cameras.EvkDevice,
  * emulated Baslers (pylon's camera emulator, PYLON_CAMEMU) when pypylon
    is installed, opened by the REAL cameras.BaslerDevice.

Every RAM figure that matters is sampled every --every seconds: the
process's resident memory, its threads and open files, Python's own
allocations (tracemalloc), and the save queues. At the end it prints how
each grew per hour of recording and per million frames, and the lines of
code whose allocations grew most — what would still be growing at hour 6.

FRAMES ARE DELETED BEHIND THE RUN (--prune, on by default): six cameras
for hours fill any disk, and what is measured here is the program, not the
disk. Rows, end records and .raw files are left.

    python tools/typhon_soak.py --minutes 10 --cameras 6 --fps 120
    python tools/typhon_soak.py --real --minutes 360    # the PC's cameras

Not a test: it takes as long as it is told to. tests/test_typhon_soak.py
runs a short one.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("TYPHON_NO_SPEED_CHECK", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / 1e6
    except Exception:                                     # noqa: BLE001
        return 0.0


def _open_files() -> int:
    try:
        import psutil

        proc = psutil.Process()
        return (proc.num_handles() if hasattr(proc, "num_handles")
                else proc.num_fds())
    except Exception:                                     # noqa: BLE001
        return 0


def _cameras(evk4: int, baslers: int) -> List[str]:
    """Make frame_camera's scan list the simulated cameras, `evk4` fake
    EVK4s and up to `baslers` emulated Baslers; returns the rows to
    connect, the different kinds first."""
    import frame_camera
    from council_core import cameras
    from tests import fake_rig

    serials = [f"0005{1000 + i:04d}" for i in range(evk4)]
    hal = fake_rig.FakeHalModule(serials)
    evk = cameras.EvkBackend(sdk=hal)
    backends: List[Any] = [evk, cameras.SyntheticBackend()]
    if baslers:
        os.environ.setdefault("PYLON_CAMEMU", str(max(1, baslers)))
        try:
            basler = cameras.BaslerBackend()
            if basler.discover():
                backends.insert(0, basler)
        except Exception as exc:                          # noqa: BLE001
            print(f"[soak] no emulated Basler: {exc}")

    def discover(known=None):
        listed: List[Any] = []
        for backend in backends:
            try:
                listed += backend.discover()
            except Exception as exc:                      # noqa: BLE001
                print(f"[soak] {backend.name}: {exc}")
        return cameras.Discovery(listed, [])

    def open_camera(chosen, known=None):
        for backend in backends:
            if backend.name == chosen.backend:
                return backend.open(chosen)
        raise cameras.CameraError(f"no backend {chosen.backend}")

    cameras.discover = discover
    cameras.open_camera = open_camera
    frame_camera._LIVE.found = None
    rows = [str(r) for r in frame_camera.list_cameras()["rows"]]
    # One of each kind first, then the rest: "six different types".
    order, seen = [], set()
    for row in rows:
        kind = row.split("·")[-1].strip() + row.split()[1]
        if kind not in seen:
            seen.add(kind)
            order.append(row)
    order += [r for r in rows if r not in order]
    return order


def _prune(top: Path, keep_newest: int = 50) -> int:
    """Delete saved pictures behind the run, keeping the newest few per
    camera folder. Returns how many went."""
    gone = 0
    for folder in [p for p in top.iterdir() if p.is_dir()]:
        try:
            pngs = sorted(folder.glob("*_frame_*.png"))
        except OSError:
            continue
        for path in pngs[:-keep_newest]:
            try:
                path.unlink()
                gone += 1
            except OSError:
                pass
    return gone


def soak(minutes: float, cameras_wanted: int, fps: float, every: float,
         folder: Path, prune: bool = True, baslers: int = 2,
         evk4: int = 2, quiet: bool = False,
         real: bool = False) -> Dict[str, Any]:
    import frame_camera
    from council_core import capture

    capture.warm_imports()
    if real:
        # The cameras this PC's own scan finds, as Typhon's Connect lists
        # them (the lab PC with its cameras plugged in).
        frame_camera._LIVE.found = None
        rows = [str(r) for r in frame_camera.list_cameras()["rows"]
                if "Simulated" not in str(r)]
    else:
        rows = _cameras(evk4=evk4, baslers=baslers)
    connected = []
    for row in rows[:cameras_wanted]:
        try:
            frame_camera.connect(row)
            connected.append(row)
        except Exception as exc:                          # noqa: BLE001
            print(f"[soak] could not connect {row}: {exc}")
    rig = frame_camera._RIG
    if not quiet:
        print(f"[soak] {len(rig.connected())} camera(s):")
        for slot in rig.connected():
            print(f"         {slot.name}: {slot.info.backend} "
                  f"{getattr(slot.info, 'model', '')} ({slot.info.kind})")

    # 0: the cameras' own frame rates, as set (a real rig's).
    out = frame_camera.start(str(folder), frame_rate=fps or None)
    top = Path(out["folder"])
    tracemalloc.start(8)
    samples: List[Dict[str, Any]] = []
    started = time.monotonic()
    end_at = started + minutes * 60.0
    next_sample = started
    baseline = None
    pruned = 0
    seen = 0
    feed = frame_camera._LIVE
    try:
        while time.monotonic() < end_at:
            # The window's timer: the cameras not shown, the shown one.
            frame_camera._tend_others()
            frame_camera.latest()
            session = feed.session
            if session is not None:
                new = session.written(seen)
                seen += len(new)
            now = time.monotonic()
            if now >= next_sample:
                gc.collect()
                frames = sum(s.session.stats().grabbed
                             for s in rig.connected() if s.session)
                saved = sum(s.session.stats().recorded
                            for s in rig.connected() if s.session)
                waiting = sum(s.session.stats().waiting
                              for s in rig.connected() if s.session)
                skipped = sum(s.session.stats().skipped
                              for s in rig.connected() if s.session)
                traced, _peak = tracemalloc.get_traced_memory()
                sample = {"t": round(now - started, 1),
                          "rss_mb": round(_rss_mb(), 1),
                          "py_mb": round(traced / 1e6, 2),
                          "threads": threading.active_count(),
                          "files": _open_files(),
                          "grabbed": frames, "saved": saved,
                          "waiting": waiting, "skipped": skipped,
                          "objects": len(gc.get_objects())}
                samples.append(sample)
                if baseline is None and now - started >= min(
                        60.0, minutes * 60.0 / 4):
                    baseline = (tracemalloc.take_snapshot(), sample)
                if not quiet:
                    print("[soak] " + json.dumps(sample), flush=True)
                if prune:
                    pruned += _prune(top)
                next_sample = now + every
            time.sleep(0.03)
    finally:
        final_snapshot = tracemalloc.take_snapshot()
        stopped = frame_camera.stop()
        if prune:
            pruned += _prune(top, keep_newest=0)
    report = {"cameras": [f"{s.name}: {s.info.backend} ({s.info.kind})"
                          for s in rig.connected()],
              "fps_asked": fps, "minutes": minutes, "folder": str(top),
              "stop": stopped.get("summary", ""), "pruned": pruned,
              "samples": samples}
    if baseline is not None and samples:
        snap0, s0 = baseline
        s1 = samples[-1]
        hours = max(1e-9, (s1["t"] - s0["t"]) / 3600.0)
        mframes = max(1e-9, (s1["grabbed"] - s0["grabbed"]) / 1e6)
        report["growth"] = {
            "rss_mb_per_hour": round((s1["rss_mb"] - s0["rss_mb"]) / hours,
                                     1),
            "py_mb_per_hour": round((s1["py_mb"] - s0["py_mb"]) / hours, 2),
            "py_mb_per_million_frames": round(
                (s1["py_mb"] - s0["py_mb"]) / mframes, 2),
            "threads": (s0["threads"], s1["threads"]),
            "files": (s0["files"], s1["files"]),
            "frames_per_second": round(
                (s1["grabbed"] - s0["grabbed"]) / max(1e-9,
                                                      s1["t"] - s0["t"]), 1),
        }
        top_lines = []
        for stat in final_snapshot.compare_to(snap0, "traceback")[:12]:
            if stat.size_diff <= 0:
                continue
            frame = stat.traceback.format(limit=4)
            top_lines.append({"kb": round(stat.size_diff / 1024, 1),
                              "count": stat.count_diff,
                              "where": [ln.strip() for ln in frame
                                        if ln.strip()][-8:]})
        report["grew_most"] = top_lines
    tracemalloc.stop()
    frame_camera.shutdown()
    return report


def main(argv: Any = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--minutes", type=float, default=5.0)
    parser.add_argument("--cameras", type=int, default=6)
    parser.add_argument("--fps", type=float, default=None,
                        help="frame rate asked of each frame camera "
                             "(default 60; with --real, as each is set)")
    parser.add_argument("--every", type=float, default=15.0,
                        help="seconds between samples")
    parser.add_argument("--folder", default="")
    parser.add_argument("--keep", action="store_true",
                        help="keep every saved picture (needs the disk)")
    parser.add_argument("--baslers", type=int, default=2)
    parser.add_argument("--evk4", type=int, default=2)
    parser.add_argument("--real", action="store_true",
                        help="the cameras this PC's scan finds (real ones)")
    parser.add_argument("--json", default="", help="write the report here")
    args = parser.parse_args(argv)
    folder = Path(args.folder) if args.folder else Path(
        tempfile.mkdtemp(prefix="typhon_soak_"))
    fps = args.fps if args.fps is not None else (0.0 if args.real else 60.0)
    report = soak(args.minutes, args.cameras, fps, args.every, folder,
                  prune=not args.keep, baslers=args.baslers, evk4=args.evk4,
                  real=args.real)
    text = json.dumps({k: v for k, v in report.items() if k != "samples"},
                      indent=2)
    print(text)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
