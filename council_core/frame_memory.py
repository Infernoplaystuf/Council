"""
council_core.frame_memory — one ceiling on the RAM that plugins hold frames
in, shared by every camera (Andy, 22 December 2026: hardening for six hours
of six cameras recording).

WHY
Buffer and pick, the NIR trigger helper and the PLC exposure each keep
frames in RAM with a "Memory limit" PER CAMERA, 4 GB (1 GB for the PLC) by
default. Each limit is sensible alone; together they are not: six cameras
buffered by Buffer and pick alone may hold 24 GB, its saver another 24 GB,
on top of the core's own save queue (capture.WRITE_BUDGET_BYTES, a quarter
of RAM up to 8 GB). Nothing added them up, so a rig of several cameras could
ask for more memory than the PC has — and a PC out of memory does not slow
down, it ends the program, hours into a run.

WHAT IT DOES
Each holder of frames says how much it wants (`claim`), and asks how much
it may hold now (`limit`). While everything claimed fits under the ceiling,
each gets what it asked for — nothing changes for one or two cameras. Past
it, every holder gets the same fraction of its own ask, so their total is
the ceiling: a 65 MB Basler keeps its larger share. A holder that ends
(`release`, or is simply let go: the claims are weak) gives its share back.

THE CEILING
Of this PC's RAM, CEILING_FRACTION (60 %), less the core's save queue,
never under MIN_CEILING. TYPHON_PLUGIN_RAM_GB sets it outright.
"""
from __future__ import annotations

import os
import sys
import threading
import weakref
from typing import Any, Optional

#: Of the PC's physical memory, the most that frames may take: the core's
#: save queue and the plugins' buffers together.
CEILING_FRACTION = 0.6
#: Never less than this for the plugins' buffers.
MIN_CEILING = 512 << 20
#: The environment setting that names the ceiling in GB.
CEILING_ENV = "TYPHON_PLUGIN_RAM_GB"

_lock = threading.Lock()
_claims: "weakref.WeakKeyDictionary[Any, int]" = weakref.WeakKeyDictionary()
_told: "weakref.WeakSet[Any]" = weakref.WeakSet()
_ceiling: Optional[int] = None


def ceiling() -> int:
    """Bytes the plugins' frame buffers may hold together."""
    global _ceiling
    if _ceiling is not None:
        return _ceiling
    text = os.environ.get(CEILING_ENV, "").strip()
    value = 0
    if text:
        try:
            value = int(float(text) * (1 << 30))
        except ValueError:
            value = 0
        if value <= 0:
            print(f"[Typhon] {CEILING_ENV}={text!r} is not a positive "
                  f"number; ignored", file=sys.stderr)
    if value <= 0:
        from . import capture

        memory = capture._physical_memory()
        if memory <= 0:
            value = 8 << 30
        else:
            value = int(memory * CEILING_FRACTION) - int(
                capture.WRITE_BUDGET_BYTES)
    _ceiling = max(MIN_CEILING, value)
    return _ceiling


def set_ceiling(nbytes: Optional[int]) -> None:
    """For tests: the ceiling in bytes, or None to work it out again."""
    global _ceiling
    _ceiling = None if nbytes is None else max(1, int(nbytes))


def claim(owner: Any, wanted: int) -> None:
    """`owner` holds up to `wanted` bytes of frames until released."""
    with _lock:
        _claims[owner] = max(0, int(wanted))


def release(owner: Any) -> None:
    with _lock:
        _claims.pop(owner, None)


def limit(owner: Any, wanted: Optional[int] = None) -> int:
    """The bytes `owner` may hold now: what it claimed while every claim
    fits under the ceiling, else the same fraction of each claim."""
    with _lock:
        ask = _claims.get(owner)
        if ask is None:
            ask = max(0, int(wanted or 0))
            total = sum(_claims.values()) + ask
        else:
            total = sum(_claims.values())
    top = ceiling()
    if total <= top or total <= 0:
        return ask
    return max(1 << 20, ask * top // total)


def lowered(owner: Any) -> str:
    """Once per holder, the words for a limit lowered below what was asked
    (for its log and the Command Prompt); "" otherwise."""
    with _lock:
        ask = _claims.get(owner)
        if ask is None or owner in _told:
            return ""
        holders = len(_claims)
    now = limit(owner)
    if now >= ask:
        return ""
    with _lock:
        _told.add(owner)
    return (f"memory limit lowered to {now / (1 << 30):.2f} GB (asked "
            f"{ask / (1 << 30):.2f} GB): {holders} frame buffers together "
            f"may hold at most {ceiling() / (1 << 30):.1f} GB of this PC's "
            f"memory ({CEILING_ENV} changes it)")


def claimed() -> int:
    """Bytes claimed by every holder now (for tests and diagnostics)."""
    with _lock:
        return sum(_claims.values())
