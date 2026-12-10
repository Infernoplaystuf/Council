"""
typhon.evk_view's window: the density view's box and scale, and each open
EVK4's events per window and kev/s, read again twice a second while shown
(plugin.py; the picture itself: typhon_plugins/prophesee/view.py).

Qt widgets only (QtCore, QtWidgets: design 3.11's rule for panels).
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QSpinBox,
                               QVBoxLayout, QWidget)

REFRESH_MS = 500
INTRO = ("Density: each pixel of the live picture is as bright as the "
         "number of events it had in the window (black none, the number "
         "below or more white), so a bias change shows. Off, a pixel is lit "
         "by one event or fifty alike. The .raw is never changed.")
RATE_TIP = ("Watch the event rate while you change a setting: raising "
            "bias_diff_on or bias_diff_off should lower it, lowering them "
            "should raise it. To test each setting on its own, close Typhon "
            "and run check_evk.bat (python -m "
            "typhon_plugins.prophesee.evk_check).")
NO_CAMERA = "No EVK4 open."


class EvkViewPanel(QWidget):
    def __init__(self, plugin: Any, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("evk_view_panel")
        self.plugin = plugin
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        intro = QLabel(INTRO, self)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        state = plugin.state
        self.density = QCheckBox("Density view", self)
        self.density.setObjectName("evk_density")
        self.density.setChecked(bool(state.density))
        layout.addWidget(self.density)
        row = QHBoxLayout()
        row.addWidget(QLabel("Events for full white", self))
        self.full = QSpinBox(self)
        self.full.setObjectName("evk_density_full")
        self.full.setRange(1, 255)
        self.full.setValue(int(state.full))
        row.addWidget(self.full)
        row.addStretch(1)
        layout.addLayout(row)
        self.density.toggled.connect(self.changed)
        self.full.valueChanged.connect(self.changed)
        self.rates = QLabel(NO_CAMERA, self)
        self.rates.setObjectName("evk_rates")
        self.rates.setWordWrap(True)
        layout.addWidget(self.rates)
        tip = QLabel(RATE_TIP, self)
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addStretch(1)
        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event: Any) -> None:              # noqa: N802
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event: Any) -> None:              # noqa: N802
        super().hideEvent(event)
        self.timer.stop()

    def changed(self, *_args: Any) -> None:
        self.plugin.set_density(self.density.isChecked(), self.full.value())

    def refresh(self) -> None:
        try:
            lines = list(self.plugin.lines())
        except Exception as exc:                          # noqa: BLE001
            lines = [f"Could not read the cameras: {exc}"]
        self.rates.setText("\n".join(lines) or NO_CAMERA)
