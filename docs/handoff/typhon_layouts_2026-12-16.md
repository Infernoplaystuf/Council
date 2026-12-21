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
| `rail` | E · Icon rail + plugins + filmstrip (dark) | modern dark look; an icon rail on the left (Cameras, Camera settings + presets, Region, Datasets, Checks) opens one inspector panel at a time, a second click hides it; below a line, the pinned plugins (their panels open in the inspector, Pop out puts one back in its window) and "…" More: every plugin, search, stars to pin; G's filmstrip of saved frames under the slider (added 17 December at Andy's ask: "merge the bottom sort of timeline view from sample V into the rest of Sample U"); status bar with the save folder |
| `film` | G · Filmstrip + Plugins tab (dark) | modern dark look; picture with a filmstrip of saved frames under the slider (click one to go to it; small pictures made on a worker thread, none asked for while capturing); right inspector tabs Camera / Region / Cameras / Data / Plugins (a filter and one folding section per plugin, its panel inside) |
| `launcher` | I · Plugin launcher grid (dark) | pinned plugins as buttons in the header; "All plugins" opens a grid of every plugin by kind with search and a star to pin; inspector tabs on the right |
| `palette` | J · Ctrl+K command palette (dark) | a search box in the header (and Ctrl+K anywhere in the window): plugins, the window's actions (Start, Capture now, Scan, Draw a region, Save cropped copy…), the inspector's tabs and the other layouts in one list; the last five used come first |
| `docktabs` | L · Plugins as dock tabs (dark) | picture + inspector above, a dock of plugin panels as tabs below (a splitter between); "+" opens one, tabs close, move and scroll, "All open ▾" lists them, Pop out sends one to its own window; the open tabs come back next time |
| `chips` | O · Plugin chips per camera (dark) | under the slider, a row of chips for the camera on show (only plugins that fit its kind, frame or event) and a "Whole rig" row of trigger plugins; "+ Add" lists only the plugins that fit; right-click removes a chip; chips kept per camera kind |
| `cards` | S · Plugin card stack (dark) | a Cards tab first in the inspector: chosen plugins as folding cards with their panels inside, ↑ ↓ to reorder, ✕ to remove, "+ Add a plugin card" |

E and G were added the same day after Andy asked for more modern options
(round 2 mockups E-H on the canvas; Andy picked E and G). Round 3, also
that day: "at least 12 other more modern layouts. They have to have a way
to account for ever increasing numbers of plugins" (mockups I-V); Andy
picked I, J, L, O, S and the fusions U into E and V into G.

## Plugins in the round 3 layouts (`council_qt/widgets/typhon_plugin_hub.py`)

* The strip's plugin buttons hide in every dark layout (its Plugins…
  button stays: it switches plugins on and off); Classic shows them.
* `PluginHub`: every plugin the strip would show, each with a kind
  (Triggers, Capture, Correct, Analyze, My plugins for one not built in,
  Other), an icon, a few words and the camera kind it fits (`KNOWN`,
  `FITS` for Typhon's own; a manifest's words, kind and needs for any
  other). No manifest field was added: the plugin API is unchanged.
* Pins, cards, dock tabs, chips and recent commands live in
  `typhon_layout.json` beside the layout choice (`_Store`).
* Panels shown inside the window are BORROWED: `PluginStrip.ensure(pid)`
  builds the plugin's window once (not shown), the layout moves its
  `inner` panel in, and gives it back (`PanelWindow.hold`) when the
  layout changes, the tab or card closes or the plugin pops out. A
  plugin never builds two panels. A plugin asking to be shown
  (`host.show_panel`) goes to the layout's place for it.
  `PluginStrip.on_refresh` tells the layouts when a plugin is switched
  on or off. Panels sit in a holder of ours (a QScrollArea deletes what
  it holds) that dresses them dark; the panel's own style sheet is never
  touched.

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
* The dark look (E, G): the module palette `PAL` is DARK while they
  build; the host carries one dark style sheet; each wireframe widget's own
  teal sheet (and its children's) is cleared and given back by Classic;
  Start is drawn orange through the `tyRec` property (not a new object
  name: frame_camera finds buttons by theirs). Camera tabs added after the
  switch keep their own teal sheets.

Tests: `tests/test_typhon_layouts.py` (in the Typhon gate): each layout
and back to Classic leaves every widget where, as and what it was; the
Region keeps one box; C's picture on Capture and Review; D's pop-over and
drawer; the saved choice; a simulated capture in each layout; round 3:
strip buttons hidden and back, every borrowed panel back in its window,
the grid's search and pins, the palette's results and recent list, dock
tabs (a plugin switched off while docked), chips following the camera
kind, cards added / moved / removed, G's Plugins tab, E's pinned plugins.

## The filmstrip (E, G; fixes of 17 December 2026)

Andy, testing triggering: deleting frames from the folder in Explorer broke
the strip; it should not lag; it should show the camera the view shows, or
pick one, or Multicam. Andy picked caching small pictures made from the
saved files (not at save time), and asked that the cache delete itself.

* `CaptureReviewer` watches its folder (`QFileSystemWatcher`): files added
  or deleted outside Typhon are listed again `OUTSIDE_MS` after the folder
  goes quiet, keeping the frame on screen or, if it went, its place
  (`reload(near=...)`). Not while a run saves or the raw view is open.
  This is in every layout, Classic included.
* `_Filmstrip`: a worker thread reads the frames on screen first, then
  those either side; small JPEGs go in `filmstrip_cache/` beside
  `typhon_layout.json` (never beside the pictures), named by path, size
  and time; cells redraw only when what they show changes; a gone frame
  says "missing". The cache folder is deleted when another folder is
  picked, when the strip goes (another layout) and when Typhon quits.
* A drop-down (shown with two cameras or more): Follow view (the shown
  camera, or one row per camera while the view is on Multicam), each
  camera, Multicam (a row per camera, lined up by frame number; frames
  from `frame_camera._PopSource`, the pop-out's source).

## Open

* Not tried on Andy's PC or a real camera yet.
* Andy may pick one layout to become the default, and Classic could then
  be retired.
* Round 3 limits: cards reorder with ↑ ↓ (no drag yet); a plugin panel
  drawn for a wide window can need its own scroll in a narrow inspector
  (Pop out gives it the room); the kinds of plugins from others are
  guessed from their words until a manifest field says it (an API change,
  not made).
