"""
typhon.evk_view — EVK4 view (Andy, 10 December 2026: "I was adjusting
settings and didn't notice any differences").

WHAT IT IS
A window (the toolbar's "EVK4 view" button) with:
  * a Density box: each pixel of an EVK4's live picture as bright as the
    number of events it had in the window, on a fixed scale ("Events for
    full white"), so a bias change shows. Off, a pixel is lit by one event
    or fifty alike, which is why a busy scene looked the same whatever the
    biases were;
  * each open EVK4's events per window and kev/s, read twice a second.
Both settings are kept in the project's settings.

OPTIONAL, PLUGIN ONLY
Built in, off in a new project (OPTIONAL_BUILTINS): tick "EVK4 view" in
Plugins…. The picture is redrawn by the Prophesee camera plugin
(typhon_plugins/prophesee/view.py), which wraps the one device it opened;
this plugin only sets the shared state (prophesee/view.py: STATE), since a
camera plugin's code may not import Qt. Switched off, Density goes off.
The .raw is never touched.
"""
from __future__ import annotations

from typing import Any, List, Optional

import typhon_plugin_api as api

from ..prophesee import plugin as prophesee
from ..prophesee import view


class EvkViewPlugin:
    """EVK4 view (feature plugin, rig scope)."""

    def __init__(self) -> None:
        self.ctx: Optional[api.PluginContext] = None
        self.state = view.STATE

    def activate(self, ctx: api.PluginContext) -> None:
        self.ctx = ctx
        try:
            saved = dict(ctx.settings() or {})
        except Exception:                                 # noqa: BLE001
            saved = {}
        self.state.density = bool(saved.get("density", False))
        try:
            full = int(saved.get("density_full", view.DEFAULT_FULL))
        except (TypeError, ValueError):
            full = view.DEFAULT_FULL
        self.state.full = max(1, min(255, full))

    def deactivate(self) -> None:
        self.state.density = False
        self.ctx = None

    def set_density(self, on: bool, full: Any = None) -> None:
        """Density on or off, and the events for full white; kept in the
        project's settings."""
        self.state.density = bool(on)
        if full is not None:
            self.state.full = max(1, min(255, int(full)))
        if self.ctx is not None:
            try:
                self.ctx.save_settings({"density": self.state.density,
                                        "density_full": self.state.full})
            except Exception:                             # noqa: BLE001
                pass

    def lines(self) -> List[str]:
        """One line per open EVK4: its slot, events per window, kev/s."""
        handles = self.ctx.cameras() if self.ctx is not None else {}
        return view.lines(handles, prophesee._same_camera)

    def panel(self, parent: Any = None) -> Any:
        from .panel import EvkViewPanel
        return EvkViewPanel(self, parent)
