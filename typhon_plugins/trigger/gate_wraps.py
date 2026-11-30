"""
typhon.trigger's gate wrappers: how another built-in plugin sees every
frame of a triggered run without a hook of its own in Typhon's core
(Andy, 30 November 2026: new Typhon features are plugins only).

A triggered run's record gate (the run's books, a TriggerRun) is asked on
the grab thread about EVERY frame the camera sends — which trigger it
belongs to, or None for a frame nobody asked for. A wrapper registered here
is handed those books when Triggering makes them (RunTriggers.gate) and
gives back the gate the run uses: an object whose `tag(frame)` returns what
the books' tag returns, and which passes every other call to the books
unchanged. So whatever a wrapper does, what the run saves, counts and
writes in its triggers CSV is exactly what it was.

Buffer and pick (typhon_plugins/buffer_pick) is the one wrapper: it keeps
the last frames in memory and saves the ones a serial message picks.

Nothing registered: the books are the gate, as before. A wrapper that
raises: the books are the gate for that run (the error is returned to be
said), so a wrapper can never stop Triggering from working.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Optional, Tuple

#: wrap(camera, books, run, folder, rate) -> the gate (the books, or an
#: object passing every call but tag on to them)
Wrapper = Callable[[str, Any, str, Any, float], Any]

_LOCK = threading.Lock()
_WRAPPERS: Dict[str, Wrapper] = {}


def register(owner: str, wrap: Wrapper) -> None:
    """`owner`'s wrapper (a plugin id), replacing one it registered
    before."""
    with _LOCK:
        _WRAPPERS[str(owner)] = wrap


def unregister(owner: str) -> None:
    with _LOCK:
        _WRAPPERS.pop(str(owner), None)


def registered() -> Tuple[str, ...]:
    with _LOCK:
        return tuple(sorted(_WRAPPERS))


def wrap(camera: str, books: Any, run: str, folder: Any,
         rate: float) -> Tuple[Any, str]:
    """(the gate for this run, what went wrong or ""): the books passed
    through every registered wrapper, in the owners' order."""
    with _LOCK:
        wrappers = sorted(_WRAPPERS.items())
    gate: Any = books
    problems = []
    for owner, fn in wrappers:
        try:
            made: Optional[Any] = fn(str(camera), gate, str(run), folder,
                                     float(rate or 0.0))
        except Exception as exc:                          # noqa: BLE001
            problems.append(f"{owner}: {type(exc).__name__}: {exc}")
            continue
        if made is not None and callable(getattr(made, "tag", None)):
            gate = made
    return gate, "; ".join(problems)
