"""
_shadow — the shared state of a shadow run (council_core.trigger_shadow):
the virtual clock, the test pictures, what was triggered or kept, and the
files that appear for a while. The stand-in camera libraries in fakes/
and shadow_child.py all import it. Standard library only; numpy for the
pictures.

THE VIRTUAL CLOCK
time.sleep, time.time, time.monotonic, time.perf_counter (and their _ns
forms) are replaced: sleep moves the clock on at once, and each reading
moves it 50 microseconds so that a busy wait still ends. Past LIMIT (plus
GRACE for a converted script, which must have stopped by then) the clock
raises End, a BaseException, so `except Exception` does not swallow it.
"""
import os
import time as _time

BASE_EPOCH = 1_765_000_000.0     # what time.time() says at 0 s
TICK = 0.00005                   # each clock reading moves it this much

NOW = [0.0]
LIMIT = [30.0]
GRACE = [0.0]
FPS = [10.0]
VARIANT = ["mono8"]              # mono8 | mono12 | color
WIDTH, HEIGHT = 320, 240
EVENTS = []                      # {"kind", "t", "frame"}
FRAME = [-1]                     # the last picture handed out
POLLED = {}                      # relpath -> first time asked (absent then)
WINDOWS = []                     # (relpath, start, end): the file is there
SERIAL = []                      # [t, text] lines a serial port sends
CWD = [os.getcwd()]
_HOOKS = []                      # called after every move of the clock
_IN_HOOK = [False]

_real_sleep = _time.sleep
_real_exists = os.path.exists
_real_isfile = os.path.isfile


class End(BaseException):
    """The shadow run's time is up."""


def now():
    return NOW[0]


def advance(dt):
    NOW[0] += max(0.0, float(dt))
    if NOW[0] > LIMIT[0] + GRACE[0]:
        raise End()
    if _HOOKS and not _IN_HOOK[0]:
        _IN_HOOK[0] = True
        try:
            for hook in list(_HOOKS):
                hook()
        finally:
            _IN_HOOK[0] = False


def add_hook(fn):
    _HOOKS.append(fn)


def record(kind, frame=None, **extra):
    doc = {"kind": kind, "t": round(NOW[0], 4),
           "frame": FRAME[0] if frame is None else frame}
    doc.update(extra)
    EVENTS.append(doc)


# -- the clock --------------------------------------------------------------
def _sleep(seconds):
    advance(seconds)


def _mono():
    advance(TICK)
    return NOW[0]


def _wall():
    return BASE_EPOCH + _mono()


def install_clock():
    _time.sleep = _sleep
    _time.monotonic = _mono
    _time.perf_counter = _mono
    _time.time = _wall
    _time.monotonic_ns = lambda: int(_mono() * 1e9)
    _time.perf_counter_ns = lambda: int(_mono() * 1e9)
    _time.time_ns = lambda: int(_wall() * 1e9)


# -- files that appear for a while ------------------------------------------
def rel(path):
    try:
        path = os.fspath(path)
    except TypeError:
        return None
    full = os.path.abspath(path)
    try:
        r = os.path.relpath(full, CWD[0])
    except ValueError:
        return os.path.normcase(os.path.normpath(full))
    if r.startswith(".."):
        return os.path.normcase(os.path.normpath(full))
    return os.path.normpath(r).replace("\\", "/")


def there(path, real):
    """Whether `path` is there: really, or in one of its windows now."""
    if real:
        return True
    r = rel(path)
    if r is None:
        return False
    if r not in POLLED:
        POLLED[r] = round(NOW[0], 4)
    return any(r == w and s <= NOW[0] < e for w, s, e in WINDOWS)


def install_files():
    import pathlib

    def exists(path):
        return there(path, _real_exists(path))

    def isfile(path):
        return there(path, _real_isfile(path))
    os.path.exists = exists
    os.path.isfile = isfile
    real_p_exists = pathlib.Path.exists
    real_p_isfile = pathlib.Path.is_file

    def p_exists(self, *a, **k):
        return there(self, real_p_exists(self, *a, **k))

    def p_isfile(self, *a, **k):
        return there(self, real_p_isfile(self, *a, **k))
    pathlib.Path.exists = p_exists
    pathlib.Path.is_file = p_isfile
    real_remove = os.remove
    real_unlink = pathlib.Path.unlink

    def gone(path):
        """A file that is there only in a window: removing it ends the
        window (True), as deleting the real file would."""
        if _real_exists(path):
            return False
        r = rel(path)
        for i, (w, s, e) in enumerate(WINDOWS):
            if r == w and s <= NOW[0] < e:
                WINDOWS[i] = (w, s, NOW[0])
                record("removed", path=r)
                return True
        return False

    def remove(path, *a, **k):
        if not gone(path):
            real_remove(path, *a, **k)

    def p_unlink(self, *a, **k):
        if not gone(self):
            real_unlink(self, *a, **k)
    os.remove = remove
    os.unlink = remove
    pathlib.Path.unlink = p_unlink


# -- the test pictures --------------------------------------------------------
def square_on(k):
    """Pictures with the bright square: 20-25, 70-75, 120-125, ..."""
    return k % 50 in range(20, 26)


def picture(k, variant=None, channels=None):
    """Test picture k: dark, a faint gradient, and a bright 48x48 square
    moving along on pictures 20-25 of every 50. mono8: uint8 (H, W);
    mono12: uint16 (H, W), values to 4095; color: uint8 (H, W, 3) BGR."""
    import numpy as np
    variant = variant or VARIANT[0]
    img = np.full((HEIGHT, WIDTH), 30, dtype=np.uint8)
    img += (np.arange(WIDTH, dtype=np.uint16) * 20 // WIDTH).astype(np.uint8)
    if square_on(k):
        x = (k * 9) % (WIDTH - 48)
        img[96:144, x:x + 48] = 210
    if variant == "mono12":
        return img.astype(np.uint16) * 16 + 7
    if variant == "color" or channels == 3:
        bgr = np.stack([img, (img * 0.8).astype(np.uint8),
                        (img * 0.6).astype(np.uint8)], axis=2)
        if variant != "color":
            bgr = np.stack([img, img, img], axis=2)
        return np.ascontiguousarray(bgr)
    return img


def next_frame_free_run():
    """The next picture of a camera running on its own clock: wait for it,
    then hand it out."""
    k = max(FRAME[0] + 1, int(NOW[0] * FPS[0] + 0.999999))
    t = k / FPS[0]
    if t > NOW[0]:
        advance(t - NOW[0])
    FRAME[0] = k
    return k
