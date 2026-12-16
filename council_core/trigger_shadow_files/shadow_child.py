"""
shadow_child — runs ONE script for a shadow run (council_core.trigger_
shadow) on the virtual clock of _shadow.py, and prints what it triggered.

    <python> -I -u shadow_child.py <job.json>

mode "original": the user's own script, run as __main__ with no arguments
(its argparse defaults), against the stand-in camera libraries in fakes/
(pypylon, pyserial with the user's sample) and the real OpenCV / Pillow
with their windows, captures and saves replaced. What it triggers or keeps
is recorded.
mode "converted": the converted trigger script, imported; check(settings)
asked once; look() given every test picture as the camera would make it;
watch() run with a fire() that records and a stopping() that turns True
at the end of the run.

The last line it prints is MARK + JSON: {"events", "polled", "ended",
"at", "error", "check"}. Standard library only, numpy for pictures.
"""
import importlib.util
import inspect
import json
import os
import runpy
import sys
import traceback

MARK = "\x1eSHADOW "


def _patch_opencv(sh):
    try:
        import cv2
    except Exception:                                     # noqa: BLE001
        return

    class VideoCapture:
        def __init__(self, *a, **k):
            self._open = True

        def isOpened(self):
            return self._open

        def read(self, *a):
            k = sh.next_frame_free_run()
            return True, sh.picture(k, "color" if sh.VARIANT[0] == "color"
                                    else "mono8", channels=3)

        def grab(self):
            sh.next_frame_free_run()
            return True

        def retrieve(self, *a):
            return True, sh.picture(sh.FRAME[0], channels=3)

        def release(self):
            self._open = False

        def set(self, *a):
            return True

        def get(self, prop):
            return {3: sh.WIDTH, 4: sh.HEIGHT, 5: sh.FPS[0]}.get(int(prop),
                                                                 0.0)

    def imwrite(path, image, *a):
        sh.record("keep")
        return True

    def wait_key(ms=0):
        sh.advance(max(1, int(ms or 1)) / 1000.0)
        return -1

    cv2.VideoCapture = VideoCapture
    cv2.imwrite = imwrite
    cv2.imshow = lambda *a, **k: None
    cv2.waitKey = wait_key
    cv2.waitKeyEx = wait_key
    cv2.pollKey = lambda: -1
    for name in ("namedWindow", "destroyAllWindows", "destroyWindow",
                 "resizeWindow", "moveWindow", "setMouseCallback",
                 "setWindowTitle", "setWindowProperty"):
        setattr(cv2, name, lambda *a, **k: None)


def _patch_pillow(sh):
    try:
        from PIL import Image
    except Exception:                                     # noqa: BLE001
        return
    Image.Image.save = lambda self, *a, **k: sh.record("keep")
    Image.Image.show = lambda self, *a, **k: None


def _takes(fn, count):
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    return len(params) >= count or any(
        p.kind == p.VAR_POSITIONAL for p in params)


def run_original(job, sh, out):
    sys.argv = [job["script"]]
    try:
        runpy.run_path(job["script"], run_name="__main__")
        out["ended"] = "exit"
    except sh.End:
        out["ended"] = "limit"
    except SystemExit:
        out["ended"] = "exit"


def run_converted(job, sh, out):
    spec = importlib.util.spec_from_file_location("script", job["script"])
    module = importlib.util.module_from_spec(spec)
    sys.modules["script"] = module
    spec.loader.exec_module(module)
    settings = dict(job.get("settings") or {})
    say = lambda *a, **k: None                            # noqa: E731
    check = getattr(module, "check", None)
    if callable(check):
        try:
            answer = check(dict(settings))
            out["check"] = "" if not answer else str(answer)
        except sh.End:
            raise
        except Exception as exc:                          # noqa: BLE001
            out["check"] = f"check() failed: {type(exc).__name__}: {exc}"
    look = getattr(module, "look", None)
    watch = getattr(module, "watch", None)
    if callable(look):
        with_report = _takes(look, 3)
        nxt = [0]

        def deliver():
            while nxt[0] / sh.FPS[0] <= sh.NOW[0] + 1e-9 and \
                    nxt[0] / sh.FPS[0] < sh.LIMIT[0]:
                k = nxt[0]
                nxt[0] += 1
                sh.FRAME[0] = k
                pic = sh.picture(k)
                res = look(pic, dict(settings), say) if with_report \
                    else look(pic, dict(settings))
                if res is not None and res is not False:
                    sh.record("fire", frame=k,
                              note=res if isinstance(res, str) else "")
        sh.add_hook(deliver)
        deliver()

    def fire(note=""):
        sh.record("fire", note=str(note or ""))

    def stopping():
        sh.advance(0.0001)
        return sh.NOW[0] >= sh.LIMIT[0]

    if callable(watch):
        if _takes(watch, 4):
            watch(dict(settings), fire, stopping, say)
        else:
            watch(dict(settings), fire, stopping)
        out["ended"] = "stopped" if sh.NOW[0] >= sh.LIMIT[0] \
            else "returned"
        out["at"] = round(sh.NOW[0], 4)
    while sh.NOW[0] + 1.0 / sh.FPS[0] < sh.LIMIT[0]:
        sh.advance(1.0 / sh.FPS[0])
    if not callable(watch):
        out["ended"] = "stopped"


def main():
    job = json.loads(open(sys.argv[1], encoding="utf-8").read())
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:0] = [os.path.join(here, "fakes"), here,
                    os.path.dirname(os.path.abspath(job["script"]))]
    import _shadow as sh
    sh.LIMIT[0] = float(job.get("limit", 30.0))
    sh.GRACE[0] = float(job.get("grace", 0.0))
    sh.FPS[0] = float(job.get("fps", 10.0))
    sh.VARIANT[0] = job.get("variant", "mono8")
    sh.WINDOWS[:] = [tuple(w) for w in job.get("windows", [])]
    sh.SERIAL[:] = [tuple(x) for x in job.get("serial") or []]
    os.chdir(job["cwd"])
    sh.CWD[0] = os.getcwd()
    out = {"events": sh.EVENTS, "polled": sh.POLLED, "ended": "",
           "at": None, "error": "", "check": None}
    real_stdout = sys.stdout
    import builtins
    builtins.input = lambda *a, **k: ""
    _patch_opencv(sh)
    _patch_pillow(sh)
    sh.install_clock()
    sh.install_files()
    try:
        if job["mode"] == "original":
            run_original(job, sh, out)
        else:
            run_converted(job, sh, out)
    except sh.End:
        out["ended"] = "late" if job["mode"] != "original" else "limit"
        out["at"] = round(sh.NOW[0], 4)
    except BaseException as exc:                          # noqa: BLE001
        tb = traceback.extract_tb(exc.__traceback__)
        where = ""
        for frame in reversed(tb):
            if os.path.abspath(frame.filename) == os.path.abspath(
                    job["script"]):
                where = f" (line {frame.lineno}: {(frame.line or '').strip()})"
                break
        out["error"] = f"{type(exc).__name__}: {exc}{where}"
        out["at"] = round(sh.NOW[0], 4)
    sys.stdout = real_stdout
    real_stdout.write("\n" + MARK + json.dumps(out, default=str) + "\n")
    real_stdout.flush()


if __name__ == "__main__":
    main()
