# EVK4 settings log and event-analysis settings files (2026-12-09)

Andy asked for "an active setting change log" for event-camera work.
Settings were changed often during a recording, and afterwards it was hard
to tell what they were at a given moment of the video. The work is all in
plugins. The only core edit is one name added to the registry of built-in
run files (`plugin_manifest.EVK_SETTINGS_LOG_FILE` in `BUILTIN_FILES`, as the
PLC plugin did for `_blade_phase.csv`), so that no other plugin can claim
the ending. It changes no behaviour.

## The settings log (typhon.prophesee)

While a run records, each EVK4 writes `<run>_evk_settings_log.csv` beside
`<run>_events.raw`. It has one row per event:

| event | what |
|---|---|
| `start` | every setting the camera describes, and the area (ROI), when the run starts |
| `change` | one setting written during the run: old, asked, new, and result (`took`, `adjusted`, `left`, `refused`), plus the camera's note |
| `area` | the crop area set during the run, as x,y,w,h |
| `end` | every setting and the area again at Stop |

Every row has three clocks:
- `wall_time`: the PC's local time, to the millisecond.
- `run_s`: seconds since Start.
- `raw_s`: seconds into the .raw, counted from its first event, which is
  the time a replay shows. It is the newest picture window's last event
  plus the time since that window was read, so it is good to about one
  picture window. It stays empty until the .raw has its first event.

A preset or Reset writes one row per setting. Nothing is logged between
runs. The next run's `start` rows say where everything stands.

### How it sees changes

The plugin API has no "setting changed" event, and a feature plugin never
gets the Device, so the log lives in the Prophesee camera plugin. In
`open()` it wraps three methods on that one device object, never on the
class:
- `settings_provider()`, whose returned provider has `set` wrapped. This
  catches the settings tabs, pop-outs, presets, Reset and
  `camera_settings.apply`.
- `set_roi()`
- `read()`, for the .raw clock (`meta["raw_t_us"]`).

The display attributes (`accumulate_ms`, `display_events`,
`display_palette`, `save_pictures`) are also checked every 0.2 s while a
run records. The manifest gains `"run_hooks"` and the file ending
`_evk_settings_log.csv`. A camera is matched to its slot by `CameraInfo`
backend and key.

If writing a row fails, the status line says so once, and the setting is
still written.

## The analysis settings file (typhon.event_analysis)

Every analysis except calibration writes `<name>_settings.json` beside its
outputs. It holds:
- the tab and the start time;
- the recording;
- the tab's boxes as typed;
- the values the analysis ran with;
- `camera_settings_log`: the EVK4 log beside the recording, or null.

A file is never written over.

## Tests

- `tests/test_typhon_prophesee_settings_log.py` (fake EVK4 HAL, through
  the real plugin host's run lifecycle; in the Typhon gate).
- Two tests in `tests/test_typhon_plugins_event_analysis.py`.

Neither has been run on a real EVK4.

## 2026-12-10: "settings don't show in the live view"

Andy changed EVK4 settings and saw no difference in the live view. Each
write does go to the HAL facility and is read back, and a refusal shows in
the status line. The likely cause is the live picture itself.
`cameras.accumulate_events` lights a pixel for ANY event, so in a busy
scene almost every pixel is lit whatever the biases are. Small bias steps
also do little. Andy picked both remedies; both live in plugins:

- **Density view.** `typhon_plugins/prophesee/view.py` wraps `_poll`
  (remembering the batch) and `read` (redrawing `image` with
  `council_core/event_density.py`, through `builtin.event_density`) on
  each opened EVK4. A pixel's brightness is its event count, with
  "Events for full white" (default 8) or more shown white, on a fixed
  scale. The frame's `meta` is unchanged, the .raw is untouched, and saved
  pictures are what the view shows.
- **Its window.** A new optional built-in, `typhon.evk_view` ("EVK4 view",
  `typhon_plugins/evk_view/`, in OPTIONAL_BUILTINS). It holds the Density
  box and scale, kept in the project's settings, and shows each EVK4's
  events/window and kev/s. It is a feature plugin because a camera
  plugin's code may not import Qt (the camera contract test). It shares
  `view.STATE` and `view.VIEWS` with the Prophesee plugin. Switching it
  off turns Density off.
- **Settings check.** `typhon_plugins/prophesee/evk_check.py` runs with
  `python -m typhon_plugins.prophesee.evk_check [--serial S]
  [--seconds N]`, or `check_evk.bat` in an exported camera app. Close
  Typhon and Metavision Studio first. It runs these tests in turn,
  measuring the event rate before and after each:
  - bias_diff_on raised by 60 and lowered by 30;
  - bias_diff_off raised by 60;
  - the ERC on at a quarter of the rate;
  - the trail filter and anti-flicker on, which depend on the scene;
  - the area set to the middle quarter.

  It prints the camera's read-back, puts everything back, and exits 1
  when a change did not show.

## Possible next steps (not built)

- A "Settings at…" lookup in the raw slider (right-click a moment, see
  every setting then).
- The same log for Baslers.
