"""
typhon.setups — Setups (Andy, 22 December 2026): pick a set-up and one
click fills every camera and plugin setting that job needs ("Optris:
record video", "NIR: sum + max between triggers", "RTC arm codes: Optris +
NIR", or one the user saved from the rig as it is set now).

OPTIONAL
Built in, off in a new project (council_core/plugin_host.OPTIONAL_BUILTINS):
tick "Setups" in Plugins… and its button opens its window.

PLUGIN-ONLY, WITH PLUGIN API 1.3 (Andy picked "Setups plugin + small API
add", 22 December 2026)
A plugin could not change a camera's settings or another plugin's before:
API 1.3 adds four context calls for a plugin whose manifest contributes
"setups" — camera_values / apply_camera_values (the settings window's own
Apply, so the camera's safe order and stream restart are Typhon's) and
plugin_settings / set_plugin_settings (this project's settings of another
plugin, switching it on; a running one is told through its
settings_changed hook). Nothing else of Typhon's core changed.

WHAT APPLY DOES (core.py has the rules)
Each role gets a camera (remembered per set-up; the window lists the ones
that fit). The window shows every change before it is made — "cam2 ·
Capture: Continuous → Triggered: snapshot" — and Apply writes the cameras
one at a time, then the plugins. What it changed is kept for Undo (this
session). Nothing is changed while a run is in progress.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import typhon_plugin_api as api

from . import core

PLUGIN_ID = core.PLUGIN_ID


class SetupsPlugin:
    """Setups (feature plugin, rig scope, a window)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self._lock = threading.Lock()
        #: What the last Apply changed, to put back: (setup name, Plan).
        self.undo: Optional[Tuple[str, core.Plan]] = None
        self.last_said = ""

    # -- life ---------------------------------------------------------------
    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx

    def deactivate(self) -> None:
        self.ctx = None

    def _settings(self) -> Dict[str, Any]:
        try:
            return dict(self.ctx.settings()) if self.ctx is not None else {}
        except Exception:                                 # noqa: BLE001
            return {}

    def _save(self, values: Mapping[str, Any]) -> None:
        if self.ctx is not None:
            self.ctx.save_settings(dict(values))

    # -- the list -----------------------------------------------------------
    def saved(self) -> Tuple[List[core.Setup], List[str]]:
        return core.load_saved(self._settings())

    def setups(self) -> List[core.Setup]:
        """The starters, then the user's own."""
        return list(core.STARTERS) + self.saved()[0]

    def find(self, name: str) -> Optional[core.Setup]:
        key = str(name).casefold()
        return next((s for s in self.setups()
                     if s.name.casefold() == key), None)

    def last(self) -> str:
        return str(self._settings().get(core.LAST_KEY) or "")

    # -- cameras ------------------------------------------------------------
    def cams(self) -> List[core.Cam]:
        if self.ctx is None:
            return []
        try:
            return core.cams_from_handles(self.ctx.cameras())
        except Exception:                                 # noqa: BLE001
            return []

    def camera_names(self) -> Dict[str, str]:
        """Each connected slot as the window names it: "cam2 (Optris ...)"."""
        return {c.name: f"{c.name} ({c.label})" if c.label else c.name
                for c in self.cams()}

    def picks(self, setup: core.Setup) -> Dict[str, str]:
        remembered = core.load_picks(self._settings()).get(setup.name, {})
        cams = self.cams()
        if setup.builtin:
            return core.picks_for(setup, cams, remembered)
        return core.picks_for_saved(setup, cams, remembered)

    def remember_picks(self, setup: core.Setup,
                       picks: Mapping[str, str]) -> None:
        all_picks = core.load_picks(self._settings())
        all_picks[setup.name] = {k: str(v) for k, v in picks.items()}
        try:
            self._save({core.PICKS_KEY: core.picks_text(all_picks),
                        core.LAST_KEY: setup.name})
        except Exception:                                 # noqa: BLE001
            pass

    # -- reading what is set now ----------------------------------------------
    def _read(self, the_plan: core.Plan
              ) -> Tuple[Dict[str, Dict[str, Any]],
                         Dict[str, Dict[str, Any]], List[str]]:
        """The values now of every camera and plugin the plan touches, and
        what could not be read."""
        problems: List[str] = []
        cams: Dict[str, Dict[str, Any]] = {}
        plugins: Dict[str, Dict[str, Any]] = {}
        ctx = self.ctx
        if ctx is None:
            return cams, plugins, ["Setups is not running"]
        for slot, values in the_plan.cameras.items():
            try:
                cams[slot] = dict(ctx.camera_values(slot, list(values)))
            except Exception as exc:                      # noqa: BLE001
                problems.append(f"{slot}: {exc}")
        for pid in the_plan.plugins:
            try:
                plugins[pid] = {**core.plugin_defaults(pid),
                                **dict(ctx.plugin_settings(pid))}
            except KeyError:
                problems.append(f"{core.PLUGIN_NAMES.get(pid, pid)} is not "
                                f"in this Typhon")
            except Exception as exc:                      # noqa: BLE001
                problems.append(f"{core.PLUGIN_NAMES.get(pid, pid)}: {exc}")
        return cams, plugins, problems

    def preview(self, setup: core.Setup, picks: Mapping[str, str]
                ) -> Tuple[List[core.Change], List[str]]:
        """Every change `setup` would make with these cameras, and what is
        in the way (no camera for a role, a camera that cannot be read)."""
        try:
            the_plan = core.plan(setup, picks)
        except core.SetupError as exc:
            return [], [str(exc)]
        cams, plugins, problems = self._read(the_plan)
        changes = core.changes(the_plan, cams, plugins, self.camera_names())
        return changes, problems

    # -- apply / undo ---------------------------------------------------------
    def apply(self, setup: core.Setup, picks: Mapping[str, str]) -> str:
        """Apply `setup` with these cameras: each camera's settings, then
        each plugin's. What was changed is kept for Undo. Returns what
        happened, in words."""
        if self.ctx is None:
            return self._said("Setups is not running.")
        try:
            the_plan = core.plan(setup, picks)
        except core.SetupError as exc:
            return self._said(f"{setup.name}: {exc}.")
        cams, plugins, problems = self._read(the_plan)
        if problems:
            return self._said(f"{setup.name} not applied — "
                              + "; ".join(problems) + ".")
        self.remember_picks(setup, picks)
        undo = core.undo_plan(the_plan, cams, plugins)
        said, done = self._write(the_plan, cams)
        with self._lock:
            self.undo = (setup.name, _part(undo, done))
        head = (f"{setup.name} applied" if not said[1] else
                f"{setup.name} partly applied")
        return self._said(f"{head}: " + " ".join(said[0]))

    def _write(self, the_plan: core.Plan,
               cams_now: Mapping[str, Mapping[str, Any]]
               ) -> Tuple[Tuple[List[str], bool], Dict[str, set]]:
        """Write `the_plan`: cameras first (only the keys each camera has
        and that differ), then plugins. Stops at the first refusal.
        Returns (words, stopped) and what was done, by camera slot / plugin
        id -> keys."""
        ctx = self.ctx
        words: List[str] = []
        done: Dict[str, set] = {}
        for slot, values in the_plan.cameras.items():
            now = dict(cams_now.get(slot) or {})
            todo = {k: v for k, v in values.items()
                    if k in now and not core.same_value(now[k], v)}
            left = [core.label(k) for k in values if k not in now]
            if left:
                words.append(f"{slot} has no {', '.join(left)}; left out.")
            if not todo:
                words.append(f"{slot}: already set.")
                continue
            try:
                said = ctx.apply_camera_values(slot, todo)
            except Exception as exc:                      # noqa: BLE001
                words.append(f"{slot}: NOT changed — {exc}. Stopped here; "
                             f"Undo puts back what was changed.")
                return (words, True), done
            done[slot] = set(todo)
            words.append(f"{slot}: " + (_sentence(said).replace(
                "Camera settings: ", "", 1) or "changed."))
        for pid, values in the_plan.plugins.items():
            try:
                said = ctx.set_plugin_settings(pid, values)
            except Exception as exc:                      # noqa: BLE001
                words.append(f"{core.PLUGIN_NAMES.get(pid, pid)}: NOT "
                             f"changed — {exc}. Stopped here; Undo puts back "
                             f"what was changed.")
                return (words, True), done
            done[pid] = set(values)
            words.append(_sentence(said))
        return (words, False), done

    def can_undo(self) -> str:
        with self._lock:
            return self.undo[0] if self.undo is not None else ""

    def undo_last(self) -> str:
        """Put back what the last Apply changed (plugins it switched on stay
        on; what they do is their settings, put back too)."""
        with self._lock:
            got, self.undo = self.undo, None
        if got is None:
            return self._said("Nothing to undo.")
        name, back = got
        if not back.cameras and not back.plugins:
            return self._said(f"{name} changed nothing to put back.")
        cams, _plugins, problems = self._read(back)
        if problems:
            with self._lock:
                self.undo = got                   # kept for another try
            return self._said(f"Undo {name} not done — "
                              + "; ".join(problems) + ".")
        said, _done = self._write(back, cams)
        return self._said(f"Undo {name}: " + " ".join(said[0]))

    # -- saving ----------------------------------------------------------------
    def save_current(self, name: str) -> str:
        """The rig as it is set now, saved as set-up `name` (one of that
        name replaced)."""
        if self.ctx is None:
            return self._said("Setups is not running.")
        try:
            name = core.tidy_name(name)
            cams = self.cams()
            camera_values: Dict[str, Dict[str, Any]] = {}
            for cam in cams:
                try:
                    camera_values[cam.name] = dict(self.ctx.camera_values(
                        cam.name, list(core.SAVED_CAMERA_KEYS)))
                except Exception:                         # noqa: BLE001
                    camera_values[cam.name] = {}
            plugin_values: Dict[str, Dict[str, Any]] = {}
            for pid in core.SAVED_PLUGINS:
                try:
                    plugin_values[pid] = {
                        **core.plugin_defaults(pid),
                        **dict(self.ctx.plugin_settings(pid))}
                except Exception:                         # noqa: BLE001
                    pass
            setup = core.capture_current(name, cams, camera_values,
                                         plugin_values)
            saved = core.with_saved(self.saved()[0], setup)
            self._save({core.SAVED_KEY: core.saved_text(saved),
                        core.LAST_KEY: setup.name})
        except core.SetupError as exc:
            return self._said(f"Not saved: {exc}.")
        except Exception as exc:                          # noqa: BLE001
            return self._said(f"Not saved: {exc}")
        return self._said(f"Saved \"{setup.name}\": {setup.about}.")

    def delete(self, name: str) -> str:
        setup = self.find(name)
        if setup is None:
            return self._said(f"There is no set-up \"{name}\".")
        if setup.builtin:
            return self._said(f"\"{setup.name}\" is a starter set-up; it "
                              f"cannot be deleted.")
        try:
            self._save({core.SAVED_KEY: core.saved_text(
                core.without(self.saved()[0], setup.name))})
        except Exception as exc:                          # noqa: BLE001
            return self._said(f"Not deleted: {exc}")
        return self._said(f"Deleted \"{setup.name}\".")

    # -- the window -------------------------------------------------------------
    def _said(self, text: str) -> str:
        self.last_said = text
        if self.ctx is not None:
            try:
                self.ctx.say(text if len(text) <= 190 else text[:189] + "…")
            except Exception:                             # noqa: BLE001
                pass
        return text

    def panel(self, parent: Any = None) -> Any:
        from .panel import SetupsPanel
        return SetupsPanel(self, parent)


def _part(back: core.Plan, done: Mapping[str, set]) -> core.Plan:
    """Only the part of `back` (the values before) that was changed."""
    return core.Plan(
        {slot: {k: v for k, v in values.items() if k in done.get(slot, ())}
         for slot, values in back.cameras.items() if slot in done},
        {pid: {k: v for k, v in values.items() if k in done.get(pid, ())}
         for pid, values in back.plugins.items() if pid in done})


def _sentence(text: Any) -> str:
    text = " ".join(str(text or "").split())
    if text and not text.endswith((".", "!", "?")):
        text += "."
    return text
