# Typhon's Layout dropdown (2026-12-16)

Andy, 16 December 2026: feedback said Typhon's window is "too jumbled and
busy"; asked to combine ROI and Crop box and for four sample layouts, then:
"build all 4 and have it be a toggle to select which the user likes the
best". The mockups: https://claude.ai/artifact/En2GVXLC7TQjFbfcX76f9c

## What it is

A "Layout: …" dropdown at the top of every "Typhon (plugins)" window
(and any app made or exported from it):

| Key | In the dropdown | What it looks like |
| --- | --- | --- |
| `classic` | Classic | the wireframe as drawn, exactly (the default) |
| `columns` | A · Tidy columns | Cameras / Capture / settings tabs on the left, the picture and Region in the middle, Presets / Datasets / Checks on the right |
| `dock` | B · Big view + dock | the picture takes most of the window; a right-hand dock of fold-away sections (Cameras, Camera settings, Region, Presets, Datasets, Checks); Start / Capture now / Stop in the header |
| `steps` | C · Set up / Capture / Review | three tabs: Set up (cameras, presets, settings tabs), Capture (folder, Start/Stop, Region, picture), Review (checks, datasets, picture + slider) |
| `toolbar` | D · Toolbar + full view | one header toolbar; Region, Presets, Cameras and Review open as pop-overs; the settings tabs in a drawer on the right; a status bar with the save folder |

**Region** (every new layout): ROI and crop box as one panel: Draw / Zoom /
Clear (the picture's own ROI methods), the box as `x, y, w, h` (the
wireframe's crop box entry, kept in step with the drawn box by the
CaptureReviewer), Set camera area / Full sensor (the camera's ROI buttons),
the camera's area line, and Save cropped copy with its folder. Classic
keeps the separate controls.

The choice is saved in `typhon_layout.json` beside the app's
`camera_setup.json`; `TYPHON_LAYOUT=<key>` forces one.

## How

`council_qt/widgets/typhon_layouts.py`, attached by
`frame_camera._attach_layouts` at the end of `attach()` (private on
purpose: `typhon_recreate` counts frame_camera's public functions). A
window lacking Typhon's widgets (`typhon_layouts.fits`) is left alone.

* No new ports, handlers or copies: a layout MOVES the generated MainUi's
  own widgets into Qt layouts inside a host widget over the window, so
  every link, script and plugin keeps working on the same objects.
* The generated window places widgets with resize-following event filters
  (`app._placed`). A new layout removes them from the window; Classic
  reparents everything back, restores what a layout changed (sizes,
  policies, style, font, tooltip, placeholder, word wrap, the words of
  the buttons it renamed), reinstalls the filters and replays a resize.
* The camera dropdown (camera_tiles) still places itself under the
  picture, so every layout leaves it a gap (`GAP`).
* The wireframe (`examples/gui/typhon_plugins.gspec`) and the generated
  code are untouched.

Tests: `tests/test_typhon_layouts.py` (in the Typhon gate): each layout
and back to Classic leaves every widget where, as and what it was; the
Region keeps one box; C's picture on Capture and Review; D's pop-over and
drawer; the saved choice; a simulated capture in each layout.

## Open

* Not tried on Andy's PC or a real camera yet.
* Andy may pick one layout to become the default, and Classic could then
  be retired.
