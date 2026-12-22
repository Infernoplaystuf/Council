"""
One ceiling on the RAM every plugin's frame buffers hold together
(council_core.frame_memory; Andy, 22 December 2026, six cameras for six
hours): Buffer and pick, the NIR helper and the PLC exposure each have a
Memory limit PER CAMERA, and six cameras at 4 GB each could add up to more
memory than the PC has.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from council_core import frame_memory as fm  # noqa: E402

GB = 1 << 30


class Owner:
    pass


@pytest.fixture
def ceiling(monkeypatch):
    """A 10 GB ceiling, and no claims but this test's own (gates other
    tests in the same process left open stay out of it)."""
    import weakref

    monkeypatch.setattr(fm, "_claims", weakref.WeakKeyDictionary())
    monkeypatch.setattr(fm, "_told", weakref.WeakSet())
    fm.set_ceiling(10 * GB)
    yield
    fm.set_ceiling(None)


def test_under_the_ceiling_each_gets_what_it_asked(ceiling):
    a, b = Owner(), Owner()
    fm.claim(a, 4 * GB)
    fm.claim(b, 4 * GB)
    try:
        assert fm.limit(a) == 4 * GB and fm.limit(b) == 4 * GB
        assert fm.lowered(a) == ""
    finally:
        fm.release(a)
        fm.release(b)


def test_past_the_ceiling_each_gets_the_same_share_of_its_ask(ceiling):
    owners = [Owner() for _ in range(6)]
    asks = [4 * GB] * 5 + [1 * GB]
    for o, ask in zip(owners, asks):
        fm.claim(o, ask)
    try:
        limits = [fm.limit(o) for o in owners]
        assert sum(limits) <= 10 * GB
        assert sum(limits) > 9.9 * GB
        assert limits[0] == limits[1] and limits[5] < limits[0]
        said = fm.lowered(owners[0])
        assert "lowered" in said and fm.CEILING_ENV in said
        assert fm.lowered(owners[0]) == "", "said once"
    finally:
        for o in owners:
            fm.release(o)


def test_a_released_claim_gives_its_share_back(ceiling):
    a, b, c = Owner(), Owner(), Owner()
    for o in (a, b, c):
        fm.claim(o, 5 * GB)
    assert fm.limit(a) < 5 * GB
    fm.release(b)
    fm.release(c)
    try:
        assert fm.limit(a) == 5 * GB
    finally:
        fm.release(a)


def test_a_claim_let_go_without_release_goes_too(ceiling):
    import gc

    a = Owner()
    fm.claim(a, 9 * GB)
    gone = Owner()
    fm.claim(gone, 9 * GB)
    assert fm.limit(a) < 9 * GB
    del gone
    gc.collect()
    try:
        assert fm.limit(a) == 9 * GB
    finally:
        fm.release(a)


def test_the_ceiling_comes_from_the_environment(monkeypatch):
    fm.set_ceiling(None)
    monkeypatch.setenv(fm.CEILING_ENV, "3")
    try:
        assert fm.ceiling() == 3 * GB
    finally:
        fm.set_ceiling(None)
    monkeypatch.setenv(fm.CEILING_ENV, "nonsense")
    try:
        assert fm.ceiling() >= fm.MIN_CEILING
    finally:
        fm.set_ceiling(None)


def test_six_buffer_and_pick_cameras_share_one_ceiling(ceiling):
    from typhon_plugins.buffer_pick import core as bp

    gates = [bp.BufferGate(f"cam{n + 1}", None, "run", None,
                           bp.PickSettings(memory_gb=4.0), saver=bp.Saver())
             for n in range(6)]
    try:
        limits = [g._limit for g in gates]
        assert sum(limits) <= 10 * GB, sum(limits) / GB
        assert all(lim < 4 * GB for lim in limits)
        # a buffer is held to its share as frames come
        g = gates[0]
        g._ask = g._limit = 3 * 1024 * 1024        # small, for the test
        for i in range(10):
            g.tag(SimpleNamespace(image=np.zeros((1024, 1024), np.uint8),
                                  index=i, meta={}))
        frames, held = g.held()
        assert held <= g._limit and g.trimmed > 0
    finally:
        for g in gates:
            g.close()
    assert not any(g in fm._claims for g in gates)


def test_a_plc_exposure_gate_shares_it_too(ceiling, tmp_path):
    from typhon_plugins.plc import exposure as ex

    settings = ex.ExposureSettings(memory_gb=8.0)
    gates = [ex.ExposureGate(f"cam{n}", None, "run", tmp_path, settings)
             for n in range(3)]
    try:
        assert sum(g._limit for g in gates) <= 10 * GB
    finally:
        for g in gates:
            g.end(0.0)
    assert all(g not in fm._claims for g in gates)
