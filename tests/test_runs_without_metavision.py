"""
Council and Typhon run without the Metavision SDK / OpenEB (Andy,
2026-12-16: "make it so it will run without the meta vision sdk it just has
limited functionality"). The SDK is not on PyPI, so requirements.txt cannot
install it: every Typhon plugin must still import, and the Prophesee camera
must say it is unavailable (with how to install it) rather than fail.
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SDK = ("metavision_hal", "metavision_core", "metavision_sdk_core",
       "metavision_sdk_stream")


@pytest.fixture
def no_sdk(monkeypatch):
    for name in SDK:
        monkeypatch.setitem(sys.modules, name, None)   # import -> ImportError
    from council_core import openeb_env
    monkeypatch.setattr(openeb_env, "prepare", lambda *a, **k: None)


def test_every_typhon_plugin_imports_without_the_sdk(no_sdk):
    for path in sorted((ROOT / "typhon_plugins").glob("*/plugin.py")):
        name = f"typhon_plugins.{path.parent.name}.plugin"
        sys.modules.pop(name, None)
        importlib.import_module(name)


def test_no_plugin_lists_the_sdk_as_a_python_requirement():
    for manifest in (ROOT / "typhon_plugins").glob("*/plugin.json"):
        needs = json.loads(manifest.read_text(encoding="utf-8")).get(
            "python", [])
        assert not [n for n in needs if n.startswith("metavision")], manifest


def test_the_prophesee_camera_is_unavailable_not_broken(no_sdk):
    from typhon_plugins.prophesee.plugin import PropheseePlugin

    ok, why = PropheseePlugin().available()
    assert ok is False
    assert why, "it says how to install the SDK"
