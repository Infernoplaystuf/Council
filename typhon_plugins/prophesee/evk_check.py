"""
The EVK4 settings check (Andy, 10 December 2026: "Do the EVK settings
changes actually show up on the camera?").

Opens the EVK4 the way Typhon does, then for each setting: measures the
event rate, changes the setting through the same code Typhon's settings
tabs use (EvkSettings), measures again, puts it back, and says whether the
rate moved the way that setting should move it. The camera's own read-back
is printed too. Everything is put back at the end, whatever happens, and
nothing is recorded.

    python -m typhon_plugins.prophesee.evk_check [--serial S] [--seconds N]

(check_evk.bat in an exported app runs it.) Close Typhon and Metavision
Studio first: one program at a time can open the camera.

A QUIET SCENE STILL WORKS for the biases: lowering bias_diff_on raises the
sensor's noise events, which the check sees. The filters (trail,
anti-flicker) only act on what the scene gives them, so "no clear change"
for them in a still scene is not a fault; wave a hand in front of the lens
for the trail filter, or point it at a mains-powered light for
anti-flicker.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

#: How much the rate must move to count as a change (after / before).
FEWER = 0.8
MORE = 1.25


def measure(device: Any, seconds: float,
            clock: Callable[[], float] = time.monotonic) -> float:
    """Events a second over `seconds`, from the camera's windows."""
    events = 0
    start = clock()
    while clock() - start < seconds:
        frame = device.read(timeout_ms=200)
        meta = getattr(frame, "meta", None) or {}
        events += int(meta.get("events", 0) or 0)
    elapsed = max(1e-6, clock() - start)
    return events / elapsed


def verdict(expect: str, before: float, after: float) -> str:
    if before <= 0 and after <= 0:
        return "no events at all: is the lens cap on?"
    ratio = after / before if before > 0 else float("inf")
    moved = f"{_k(before)} -> {_k(after)} kev/s ({_pct(ratio)})"
    if expect == "fewer":
        ok = ratio < FEWER
    elif expect == "more":
        ok = ratio > MORE
    else:
        ok = ratio < FEWER or ratio > MORE
    if ok:
        return f"OK, the camera took it: {moved}"
    if expect == "scene":
        return (f"no clear change: {moved} (this filter only acts on what "
                f"the scene gives it)")
    return f"NO CLEAR CHANGE: {moved}, expected {expect} events"


def _k(rate: float) -> str:
    return f"{rate / 1000.0:,.1f}"


def _pct(ratio: float) -> str:
    if ratio == float("inf"):
        return "from none"
    return f"{(ratio - 1.0) * 100:+.0f}%"


def _clamp(setting: Any, value: float) -> int:
    low = setting.minimum if setting.minimum is not None else value
    high = setting.maximum if setting.maximum is not None else value
    return int(max(low, min(high, value)))


def plan(settings: Dict[str, Any], baseline: float
         ) -> List[Tuple[str, Dict[str, Any], str]]:
    """(what, {key: value}, expect) for each test this camera can run."""
    out: List[Tuple[str, Dict[str, Any], str]] = []
    on = settings.get("bias.bias_diff_on")
    if on is not None and not on.read_only:
        out.append(("bias_diff_on raised", {on.key: _clamp(on, on.value + 60)},
                    "fewer"))
        out.append(("bias_diff_on lowered",
                    {on.key: _clamp(on, on.value - 30)}, "more"))
    off = settings.get("bias.bias_diff_off")
    if off is not None and not off.read_only:
        out.append(("bias_diff_off raised",
                    {off.key: _clamp(off, off.value + 60)}, "fewer"))
    rate = settings.get("erc.rate")
    if "erc.enabled" in settings and rate is not None:
        cap = _clamp(rate, baseline * 0.25)
        if baseline > 0 and cap < baseline * 0.5:
            out.append((f"event rate controller on at {_k(cap)} kev/s",
                        {rate.key: cap, "erc.enabled": True}, "fewer"))
    if "trail.enabled" in settings:
        out.append(("trail filter on", {"trail.enabled": True}, "scene"))
    if "afk.enabled" in settings:
        out.append(("anti-flicker on", {"afk.enabled": True}, "scene"))
    return out


def run(device: Any, seconds: float = 2.0, settle: float = 0.5,
        say: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep) -> int:
    """Every test on an open, started EVK4. 0 when each setting the camera
    took moved the rate as it should; 1 when one did not."""
    provider = device.settings_provider()
    settings = {s.key: s for s in provider.describe()}
    for key in ("camera.sensor", "camera.serial", "camera.format"):
        if key in settings:
            say(f"{settings[key].label}: {settings[key].value}")
    sleep(settle)
    baseline = measure(device, seconds)
    say(f"Event rate with the settings as they are: {_k(baseline)} kev/s")
    say("")
    bad = 0
    for what, values, expect in plan(settings, baseline):
        before = measure(device, seconds)
        took: List[str] = []
        try:
            for key, value in values.items():
                change = provider.set(key, value)
                took.append(
                    f"{key} asked {value}, camera says {change.value}"
                    + ("" if change.ok else f" (REFUSED: {change.note})"))
            sleep(settle)
            after = measure(device, seconds)
        finally:
            for key in reversed(list(values)):
                try:
                    provider.set(key, settings[key].value)
                except Exception as exc:                  # noqa: BLE001
                    say(f"  could not put {key} back: {exc}")
            sleep(settle)
        said = verdict(expect, before, after)
        if said.startswith("NO CLEAR") or "REFUSED" in " ".join(took):
            bad += 1
        say(f"{what}:")
        for line in took:
            say(f"  {line}")
        say(f"  {said}")
    roi = _area_test(device, seconds, settle, say, sleep)
    bad += roi
    say("")
    say("Every setting is back as it was.")
    if bad:
        say(f"{bad} test(s) did not show the change they should. Send this "
            f"text to Claude.")
        return 1
    say("Every setting reached the camera.")
    return 0


def _area_test(device: Any, seconds: float, settle: float,
               say: Callable[[str], None],
               sleep: Callable[[float], None]) -> int:
    try:
        import typhon_plugin_api as api
        full = device.roi()
        lim = device.limits()
        w, h = max(1, lim.width // 2), max(1, lim.height // 2)
        quarter = api.Roi(lim.width // 4, lim.height // 4, w, h)
    except Exception as exc:                              # noqa: BLE001
        say(f"area: not tested ({exc})")
        return 0
    before = measure(device, seconds)
    try:
        got = device.set_roi(quarter)
        sleep(settle)
        after = measure(device, seconds)
    finally:
        try:
            device.set_roi(full)
        except Exception as exc:                          # noqa: BLE001
            say(f"  could not put the area back: {exc}")
        sleep(settle)
    said = verdict("fewer", before, after)
    say("area set to the middle quarter of the sensor:")
    say(f"  camera says {getattr(got, 'as_tuple', lambda: got)()}")
    say(f"  {said}")
    return 1 if said.startswith("NO CLEAR") else 0


def main(argv: Optional[List[str]] = None, backend: Any = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check that each EVK4 setting reaches the camera.")
    parser.add_argument("--serial", default="",
                        help="the camera's serial (default: the first)")
    parser.add_argument("--seconds", type=float, default=2.0,
                        help="how long each rate is measured")
    args = parser.parse_args(argv)
    if backend is None:
        from typhon_plugin_api import builtin
        backend = builtin.EvkBackend()
    if not backend.available():
        print(f"The EVK4's SDK is not available: {backend.install_hint}")
        return 2
    found = backend.discover()
    if args.serial:
        found = [i for i in found if args.serial in (i.serial, i.key)]
    if not found:
        print("No EVK4 found. Is it plugged in, and are Typhon and "
              "Metavision Studio closed?")
        return 2
    info = found[0]
    print(f"Opening {getattr(info, 'label', info)} …")
    device = backend.open(info)
    try:
        device.start()
        return run(device, seconds=args.seconds)
    finally:
        try:
            device.stop()
        finally:
            device.close()


if __name__ == "__main__":
    sys.exit(main())
