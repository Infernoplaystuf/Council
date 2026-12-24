# Adding a camera to Typhon: the plugin guide

Typhon finds, opens and records cameras through **camera plugins**. Basler
(USB3, GigE, CoaXPress), Prophesee EVK4, Optris thermal cameras (optional:
tick it in Plugins…) and the simulated cameras are plugins that ship with
Typhon. You can add support for any other camera by
writing a plugin for it: one folder holding a small `plugin.json` and some
Python. You don't need to change any of Typhon's own code.

This guide covers plugin API **1.3** (1.0 plus the post-processing kit of
section 11.1, the trigger-script kit of section 11.2 and the set-up calls
of section 11.3). It walks through a complete working
example, a plugin for any USB webcam that OpenCV can open:
[`examples/typhon_plugins/example_webcam/`](../examples/typhon_plugins/example_webcam/).

> **Where plugins run.** Plugins run in projects made from the **Typhon
> (plugins)** example (`typhon_plugins` in the Designer's "New from example").
> The older classic `typhon` example doesn't load plugins.

---

## 1. The short version

1. **Copy** `examples/typhon_plugins/example_webcam/` and give it a new
   name, for example `acme_thermal/`.
2. **Edit `plugin.json`.** Set a new `id` (`acme.thermal`), `short`
   (`therm`), `name`, `author`, `description` and `licence`.
3. **Edit `plugin.py`.** Replace the OpenCV calls with your camera SDK's
   calls. Set `BACKEND` to your id (`"acme.thermal"`).
4. **Check it** (no camera needed for most checks) from a Council checkout:

   ```
   python -m typhon_plugin_api.check path\to\acme_thermal
   ```

5. **Install it.** In Typhon (plugins), open **Plugins…**, press **Open
   plugins folder**, drag your folder in, and press **Rescan**.
6. **Approve it.** Press **Review and approve…** and read what it shows,
   then press **Approve**. That turns the plugin on in the open project.
   Your cameras appear the next time you press **Connect**.

You approve each plugin once. If you later drag a new version over it, the
new version runs at the next start without asking again.

---

## 2. The folder

```
acme_thermal/              any folder name works; Typhon goes by the id
  plugin.json              the manifest: what the plugin is
  plugin.py                the code the manifest's "entry" names
  helper.py                more modules if you want (relative imports)
  data/lut.json            data files, read with ctx.read_data()
  tests/test_thermal.py    your own tests (optional, recommended)
```

Typhon refuses a folder that holds compiled code (`__pycache__`, `.pyc`,
`.pyd`, `.dll`, `.so`) or more than 2,000 files. Ship source only. Native
code comes from the SDK you install into Python yourself, such as pypylon or
OpenCV.

---

## 3. `plugin.json`

The example's manifest:

```json
{
  "schema": 1,
  "id": "example.webcam",
  "short": "webcam",
  "name": "USB webcams (example)",
  "version": "1.0.0",
  "api": "1.0",
  "kind": "camera",
  "entry": "plugin:WebcamPlugin",
  "author": "The Council examples",
  "description": "Any webcam OpenCV can open, as a Typhon camera.",
  "licence": "MIT",
  "network": "none",
  "capabilities": ["frames", "restartable"]
}
```

| Field | Required | What to put |
|---|---|---|
| `schema` | yes | `1` |
| `id` | yes | Reverse-domain, lower-case letters and digits between dots: `acme.thermal`. **No underscores and no hyphens.** `typhon.` is reserved for built-in plugins. |
| `short` | yes | 2 to 12 lower-case letters or digits, unique. It's used in the names of any run files the plugin writes. |
| `name` | yes | Shown on screen. |
| `version` | yes | `major.minor.patch` |
| `api` | yes | `"1.0"`: the lowest plugin API the plugin needs. A plugin for 1.x runs on any Typhon with API 1.x where x is the same or later. |
| `kind` | yes | `"camera"` for a camera plugin. (`"feature"` and `"source"` are the other kinds; see section 11.) |
| `entry` | yes | `module:object` inside the folder. Typhon calls the object with no arguments to make the plugin. |
| `author`, `description`, `licence` | yes, for your plugin | Shown in the review before approval. |
| `capabilities` | camera plugins | What your cameras **can** have (section 7). Each opened camera confirms its own. It may never confirm one that isn't listed here. |
| `network` | no | `"none"` (the default), `"camera-link"` (a camera on this PC's local network, such as GigE), or `"internet"` (refused unless the user ticks **Allow internet** for the plugin). |
| `python` | no | Python packages the plugin can't load without, as **import names** with optional bounds: `["numpy>=1.24", "cv2"]`. A missing one turns the plugin off and the Plugins window says what to install. Typhon never installs anything. For a camera SDK, it's usually better to leave it out and have `available()` say what to install (the example does this). |
| `contributes` | no | For a camera plugin: `"setup"` puts your camera family in the set-up wizard (section 8); `"review_source"` gives the review slider a raw file of the camera's own; `"presets"` keeps values of your own in each camera's presets; `"run_hooks"` gives the plugin `on_run_started(run)` and `on_run_finished(run)` (section 4.1), as a feature plugin gets them. |
| `files` | no | Run-file endings your plugin writes: `_<short>_<what>.<ext>`, for example `_therm_temps.csv`. |

Typhon rejects a manifest with unknown fields, duplicate keys, NaN, or text
that isn't UTF-8, and the error names the field.

---

## 4. The plugin object (`CameraPlugin`)

This is the object the manifest's `entry` names. Typhon makes one per
window.

```python
import typhon_plugin_api as api

class AcmePlugin:
    backend = "acme.thermal"            # your cameras' family: WITH A DOT

    def activate(self, ctx): self.ctx = ctx
    def deactivate(self): self.ctx = None

    def available(self):                # -> (ready?, what to install)
    def discover(self):                 # -> [api.CameraInfo, ...]
    def open(self, info):               # -> your api.Device subclass
    def capabilities(self, device):     # -> frozenset of capability names
    def facet(self, device, name):      # -> a facet, or None
    def categories(self):               # -> api.CategoryHints
    def record_fields(self, device):    # -> plain JSON for the run record
    def review_source(self):            # -> api.ReviewSource or None
```

| Method | What Typhon expects |
|---|---|
| `backend` | Your cameras' `CameraInfo.backend`. Use your id. A plugin that isn't built in **must** use a name with a dot, so it can never take over a built-in's presets. |
| `available()` | `(True, "")`, or `(False, "what to install")`. **Never raise** for a missing SDK: import it inside a function, not at the top of the file. The camera scan shows your hint. |
| `discover()` | Every camera of yours this PC can see, as `api.CameraInfo(backend, key, model, serial, vendor, kind)`, **without keeping any open**. `key` must be stable and unique; `kind` is `"frame"` (or `"event"` for an event camera). |
| `open(info)` | Open that camera and return your `api.Device`. If the camera refuses (in use, unplugged), raise `api.CameraError("why, in plain words")`. The user sees that as the camera's answer, not as your plugin failing. |
| `capabilities(device)` | Usually `frozenset(api.device_capabilities(device))`: Typhon reads the basics off your device's flags. Add trigger or binning names only when this camera really has them (section 7). |
| `facet(device, name)` | `None` unless you support triggers or binning (section 7). |
| `categories()` | Which settings tab each settings group goes in. `api.CategoryHints()` with no arguments gives each group a tab of its own. |
| `record_fields(device)` | A small dict of plain JSON (numbers, text, lists, dicts) saved into each run's camera record: firmware, sensor temperature, and so on. |
| `review_source()` | `None`, unless your camera writes its own raw file that the review slider should show (the Prophesee plugin's `.raw`). |

### 4.1 Run hooks in a camera plugin: a run file of the camera's own

A camera plugin may also list `"run_hooks"` in `contributes`. Typhon then
calls `on_run_started(run)` once the recording has begun and
`on_run_finished(run)` once it has ended (`run` is an `api.RunInfo`: the
run's name, its folders by camera slot, and when it started). In
`on_run_started`, `self.ctx.create_file(run.folders[slot],
f"{run.run}<ending>")` makes a run file beside the camera's other files,
once, never over an existing one. Declare the ending in `files`. To find the
slots that hold your cameras, compare `self.ctx.cameras()[slot].info` with
the `CameraInfo` of each device you opened. Its `backend` and `key` match,
though the opened camera's info may have more fields filled in.

The built-in Prophesee plugin uses this for its **settings log**,
`<run>_evk_settings_log.csv` (`typhon_plugins/prophesee/settings_log.py`).
It writes every setting at Start, each change while the run records (with
the old value, the new value, the PC's time, the seconds into the run and
into the .raw), and every setting at Stop. The plugin sees each change by
wrapping `settings_provider()` and `set_roi()` on the one device object
that `open()` returned, never on the class, and only writes down what
happened. A plugin of yours can do the same for its own cameras.

The same plugin also draws an optional **density** live picture
(`typhon_plugins/prophesee/view.py`, 10 December 2026). It wraps `read()`
and the device's own `_poll()` on that device, remembers the window's
events, and hands back the same frame with `image` redrawn, using
`dataclasses.replace`, when Density is on. The frame's `meta` is left as it
was. A camera plugin's code may not import Qt (the camera contract
checks this), so the switch is in a small feature plugin of its own,
**EVK4 view** (`typhon_plugins/evk_view/`). It sets the state that
`view.py` shares between the two built-ins (`view.STATE`). Its standalone
check, `python -m typhon_plugins.prophesee.evk_check`, changes each setting
in turn and measures the event rate before and after. It is a pattern for
proving that a camera's settings reach the hardware.

It also switches the EVK4's **Trigger In** (`typhon_plugins/prophesee/
layers.py`, 14 December 2026), so the edges of a layer signal are recorded
in the .raw. It reaches two HAL facilities on the device it opened,
`get_i_trigger_in()` (`enable`, `disable` and `is_enabled`, given the
facility's `Channel.MAIN`, or 0) and `get_i_event_ext_trigger_decoder()`,
where it adds a callback that only counts edges. A camera with neither
records as before. The switch is in another small feature plugin,
**EVK4 layers** (`typhon_plugins/evk_layers/`), which shares
`layers.STATE` the same way and cuts a recording into layers afterwards
(`builtin.event_layers()`, `council_core/event_layers.py`). The camera
plugin's `on_run_finished` returns a `layer_signal` block, which shows how
a camera plugin puts its own facts in the run's end record. The whole
feature is described in `docs/typhon_evk_layers.md`.

The Basler and simulated plugins attach a **frame tap** in `open()`
(`typhon_plugins/homography/tap.py`, 14 December 2026). It wraps `read()`
on the device and hands back the very frame, unchanged and not copied. It
only remembers the ids of the last pictures read and, when a listener is
set, gives it each frame. The built-in **Basler homography** feature
(`typhon_plugins/homography/`, guide `docs/typhon_homography.md`) uses it
to show a corrected picture while the saved pictures stay the camera's
own. A camera plugin of yours can call `tap.attach(device)` the same way
only if it is built in; a plugin from someone else gets none of this.
Several built-ins can watch the same frames at once with `tap.watch(fn)`
(`fn(tap, frame)` on the grab thread, keeping only a reference): the
built-in **CXP pulse layers** feature (`typhon_plugins/cxp_layers/`, guide
`docs/typhon_cxp_layers.md`, 16 December 2026) does, saving one folder of
frames per layer started and stopped by pulses into a Basler CXP frame
grabber. It reaches the grabber through the transport-layer node map of
the camera Typhon holds open (`GetTLNodeMap()`), sets only the grabber's
trigger input and puts it back at Disarm.

### 4.2 Input lines without a trigger: the Optris plugin's PIF

A camera whose frames run free can still have inputs worth watching. The
built-in **Optris** plugin (`typhon_plugins/optris/`, guide
`docs/typhon_optris.md`, 21 December 2026) shows how. Its PIF (process
interface) digital inputs carry the RTC laser card's signal, so it returns
a `hardware_trigger` facet from `facet()` **without confirming the
`hardware_trigger` capability**:

- `lines()`, `states(lines)`, `can_watch()` and `watch(lines, fire, edge)`
  (the optional line methods of `api.HardwareTrigger`) read and watch the
  inputs, named `PIF DI1`, `PIF DI2` …. The watcher has the same surface as
  the Basler's: `lines`, `counts`, `method`, `note`, `error`, `running`,
  `start()` and `stop()`.
- `problem(setup)` returns `""` for a run Typhon fires and saves frames of
  (Triggered: snapshot from Software or the Timer), and a reason for an
  exact run. `arm()` raises `api.CameraError`, and `count_edges()` returns
  `(None, why)`.

Buffer and pick (a camera input line, or pulse codes from a line) and any
other feature that asks a camera for `lines()` / `states()` / `watch()`
then work with that camera unchanged. A plugin of yours can do the same.

The Optris frames are temperatures, saved as 16-bit codes (`°C = code /
10 - 100`, code 0 = no reading), because a frame is `uint8` or `uint16`.
The live view draws them in colour through a display-only view stage
(`builtin.add_view_stage`), keyed on the frame's own `meta`. The plugin
also writes a per-frame run file, `<run>_optris_log.csv` (camera time,
min/max/mean °C, PIF levels), through its run hooks, and (22 December
2026) every frame of the run as video: `<run>_optris_video.mkv`, lossless
16-bit (FFV1), and `<run>_optris_video.mp4` to watch. Each file is made
with `ctx.create_file(folder, name, binary=True)` (so it is declared in
`plugin.json` "files" and never written over), closed, and then written by
OpenCV on a thread of its own, fed from the camera's `read()` without
waiting (a frame is left out and counted if it falls behind). A camera
plugin of yours can keep a run's frames as one video the same way. Being
built in, it
reaches numpy and Optris's SDK through `builtin.optris()`
(`council_core/optris_camera.py`), because a built-in plugin's folder
imports only `typhon_plugin_api` and the standard library. A plugin from
someone else imports its SDK and numpy itself, as the webcam example
imports OpenCV.

**Threads and time limits.** `activate`, `deactivate` and `discover` run on
the UI thread, so keep them quick (`discover` may take a second or two).
`record_fields` runs at Start, and Typhon stops waiting for it after 2 s.
A call that hangs for more than 2 s is switched off by Typhon's watchdog.

**Failures.** If your plugin raises anything other than `CameraError`, it's
logged to `<project>/plugin_errors.log`, the status line says so, and a
plugin you added is switched off for the rest of the session. A failing
plugin never stops a recording that's already running.

---

## 5. The camera (`Device`)

Subclass `api.Device`. These are what you **must** write:

```python
class AcmeDevice(api.Device):
    restartable = True       # stop() then start() on one connection is fine
    area_live = False        # set_roi only while stopped

    def __init__(self, info, sdk):
        self.info = info                   # required
        ...open the camera...

    def limits(self):        # -> api.Limits(width=, height=, inc_x=, ...)
    def roi(self):           # -> api.Roi(x, y, w, h), the area in use now
    def set_roi(self, roi):  # -> the api.Roi actually set
    def start(self):         # begin streaming; set self._started = True
    def stop(self):          # end streaming; set self._started = False
    def read(self, timeout_ms=1000):   # -> api.Frame or None
    def close(self):         # release the camera
```

The rules that matter:

- **`read(timeout_ms)`** is called only from Typhon's grab thread. Return
  the next frame, or `None` if none arrived within the timeout. It must
  return **within the timeout plus 100 ms**, even when the camera has
  stopped sending.
- **A frame owns its array.** Give `api.Frame(image=..., index=...,
  timestamp_us=..., meta={...})` an `image` that is a numpy array you own
  outright: a **copy**, never a view into an SDK buffer that the SDK will
  reuse. Use `uint8` or `uint16`, with shape `(h, w)` for grey or `(h, w, 3)`
  for colour. `index` counts up from 1. `timestamp_us` is the camera's own
  clock if it has one (say in `record_fields` what unit it is in).
  `meta["aoi"]` is the area `(x, y, w, h)` the frame was taken with, and
  `meta["format"]` is the pixel format name (`"Mono8"`, `"Mono12"`).
- **The area.** `set_roi` gets an `api.Roi` in sensor pixels and returns
  the area the camera actually took, after snapping it to the camera's
  increments. An empty `Roi` means the full sensor. If the camera can't
  change its area while streaming, raise `api.NeedsStop("roi")` **before
  writing anything**. Typhon then stops the stream, retries and restarts.
- **`streaming`** comes from `self._started`. Set it in `start` and `stop`.
- **Optional:** `set_exposure_us`, `set_gain`, `set_frame_rate` (each
  returns the value in effect), `prepare(recording)`, and
  `settings_provider()` (section 6).

When a grab fails but the stream carries on, raise `api.GrabFailed(why,
index)` so the frame number is used up and the run's counts stay true.
When the camera is gone for good (unplugged), raise
`api.CameraError`.

---

## 6. Settings (`Provider` and `Setting`)

Typhon's settings tabs are built from what the camera says about itself.
Return a `Provider` from `settings_provider()`:

```python
class AcmeSettings(api.Provider):
    def describe(self):     # -> [api.Setting, ...], with current values
    def read(self, key):    # -> the camera's value now
    def write(self, setting, value, batch):   # write it, or raise
```

A setting:

```python
api.Setting(key="ExposureTime", label="Exposure", group="Exposure",
            kind="float", value=5000.0, minimum=20.0, maximum=1e6,
            unit="µs", live=True, help="How long each picture collects light.")
```

- `kind` is one of `"float"`, `"int"`, `"bool"`, `"choice"` (give
  `choices=(...)`), or `"text"` (shown, not saved in presets).
- `read_only=True` means the value is never writable (a temperature).
  `live=False` means it's writable only while stopped: raise
  `api.NeedsStop(key)` from `write` while streaming.
- Typhon's own `set()` does the rest: it fits the value to the range,
  writes it, reads it back, says what the camera actually took, and saves
  it in presets.
- `group` names the settings tab. Use `categories()` to put several groups
  on one tab.
- Raise `api.SettingError` for a key you don't have.

If your camera speaks GenICam, read the Basler plugin and
`council_core/camera_settings.py`'s `BaslerSettings` for how nodes, ranges
and trigger selectors become settings.

---

## 7. Capabilities, triggers and binning

`capabilities` in the manifest lists what your cameras can have. Typhon
knows these names:

| Name | Meaning | How it's confirmed |
|---|---|---|
| `frames` / `events` | picture frames, or an event stream | `CameraInfo.kind` |
| `restartable` | stop then start on one connection is safe | `Device.restartable` |
| `area_live` | the area can change while streaming | `Device.area_live` |
| `grab_failures` | failed grabs are counted | `Device.counts_grab_failures` |
| `raw_recording` | the camera records its own raw file | `Device.records_raw` |
| `software_trigger` | Typhon can fire the camera | your `capabilities()` and the `SoftwareTrigger` facet |
| `hardware_trigger` | the camera waits for an input line | your `capabilities()` and the `HardwareTrigger` facet |
| `binning` | the camera averages its own pixels | your `capabilities()` and the `Binning` facet |
| `camera_clock` | frames carry a usable camera time stamp | your `capabilities()` |

`api.device_capabilities(device)` reads the first five off your device's
flags. For the trigger and binning ones, give the device a **capture
set-up** (`device.capture = api.CaptureSetup()`), implement the trigger
methods of `api.Device` (`capture_options`, `trigger_problem`,
`arm_trigger`, `disarm_trigger`, `trigger_ready`, `fire_trigger`, and
`count_edges` for a hardware input), add the name in `capabilities()`, and
return the facet from `facet()`. The Basler plugin does all of this:
`typhon_plugins/basler/plugin.py` with `council_core/cameras.py`'s
`BaslerDevice`. A camera with no capture set-up still gets Typhon's
Continuous and Snapshot runs, and Downsample by averaging.

Never confirm a capability your manifest doesn't declare. The check (section
9) fails a plugin that does.

**Several cameras in one window (16 November 2026).** A Typhon window can
run up to four cameras at once, in any mix. Your plugin's `open_camera` is
then called once for each of your cameras the user connects, each time
with its own `camera` name (`cam1`, `cam2`, ...). Each open must return a
`Device` of its own that shares nothing with the others. Each camera keeps
its own capture set-up: one can be triggered from its input line while
another records continuously. One Start records them all, into
`<folder>/<run>/<camera name>/`. Typhon opens an event camera's recording
(`records_raw`, not `restartable`) before the frame cameras start, and
closes it after they stop. Nothing new is needed in the plugin API (still
1.0). A camera that can only be opened once per PC should raise from its
second open, with a reason; Typhon shows that reason.

**An event camera's .raw alone (17 November 2026).** A device with
`records_raw` may also set `save_pictures`. When it is False, a run
records the raw file only: Typhon draws and saves no picture while it
records, and the run's frames CSV still gets one row per picture window
(its camera time, `raw_t_us`, its events) with an empty `file` column. The
slider opens such a run in its raw view, and right-clicking the picture
offers "Make pictures from .raw…" (`council_core/raw_pictures.py`), which
writes the PNGs afterwards and fills in the CSV. `api.Device.save_pictures`
is True. The built-in EVK4 sets it False, and its settings window has a
"Save pictures while recording" box (`record.pictures`) to turn the PNGs
back on. A frame camera, such as the webcam example, leaves it True: its
pictures are its data. Nothing new is needed in the plugin API (still 1.0).

---

## 8. The set-up wizard (optional)

A camera plugin whose manifest lists `"setup"` in `contributes` becomes a
check box in the project's camera set-up wizard. It brings install steps,
checks and an optional scan page. A plugin **without** `"setup"` is always
scanned, which is simpler and what the example does. To add one, implement
`setup_label`, `setup_guide(python)` (returns an `api.Guide` of
`api.Step`s) and `setup_checks()` (returns an `api.Readiness` of
`api.Check`s), as the Basler plugin does. Once a project's set-up has been
run, a plugin with `"setup"` is scanned only if its box is ticked.

Today's Typhon (no plugins) uses the same check-box wizard since 16
November 2026, for its built-in Basler and Prophesee EVK4
(`camera_setup.builtin_families`): tick both for a rig with one of each.
A step can carry a whole installer as its command, as the EVK4's does
(`python -m council_core.openeb_install`, also `install_openeb.bat` in
an exported Typhon: it builds OpenEB for the app's own Python, and
`council_core.openeb_env` finds the build before `metavision_hal` is
imported). A plugin whose SDK must be built can do the same; the plugin
API is unchanged.

---

## 9. Testing your plugin

**The check command.** Run it from a Council checkout, or with one on
`PYTHONPATH`:

```
python -m typhon_plugin_api.check path\to\acme_thermal
```

It reads your folder the way Typhon will (manifest rules, no compiled code,
imports only through `typhon_plugin_api`), loads it into the **fake host**
(a stand-in Typhon with a temporary project and vault, no window), and then:

- checks `available()`, `discover()`, and for the first camera found: open,
  area, settings, start, read (timing, dtype, a frame that owns its array),
  stop, close (twice), capabilities against your manifest, categories,
  record fields and review source;
- has **Typhon itself** connect that camera and record 3 frames, then checks
  that the saved pictures, the frames CSV and the end record all agree;
- runs your folder's own `tests/` with pytest.

With no camera connected, the open and record checks are skipped and the
output says so. If your SDK isn't installed, the camera checks are skipped
and the output shows your install hint. The command exits 0 when nothing
failed.

**Your own tests, with no camera.** Give the plugin object an attribute for
its SDK (the example's `cv2 = None`), and in tests put a small stand-in
there. `examples/typhon_plugins/example_webcam/tests/test_webcam.py` does
this with a `FakeCv2` and then drives the plugin through Typhon:

```python
from typhon_plugin_api.fake_host import FakeHost

def test_typhon_captures_from_it(tmp_path):
    with FakeHost(tmp_path) as fake:
        fake.load(PLUGIN_FOLDER)
        fake.instance("acme.thermal").sdk = FakeSdk()
        fake.connect("frame", label="Acme")      # as the Connect button does
        run = fake.capture(frames=3)             # Start, 3 frames, Stop
        assert run.problems() == []
```

---

## 10. Installing, approving, updating

**Where plugins go.** Plugins go in the `plugins` folder of Typhon's plugin
home. **Plugins… → Open plugins folder** opens it. The default is
`~/.council/typhon/plugins/`. When Typhon (plugins) runs beside today's
Typhon through `run-typhon-plugins.bat`, it's
`~\Typhon-plugins-app\typhon\plugins\`. Each plugin is its own folder, and
the folder can have any name.

**Typhon (plugins) in the Council's own Designer (24 November 2026).** The
second Council of `run-typhon-plugins.bat` is no longer needed. The Council's
Designer makes the project `typhon_plugins` by itself the first time it opens
on a vault (once: delete it and it stays deleted), and New from example
builds more. Its classifiers live in `<vault>/classifiers_typhon_plugins`,
never in `<vault>/classifiers`, the library the other apps share.

**On and off.** **Plugins…** lists every plugin, built in or from someone
else, of every kind (feature, trigger source, camera), each with a tick box.
The Designer's **Export app…** asks the same: a tick box per plugin, written
into the exported copy's plugin list. Every built-in plugin's code goes
with the export either way, so one left off can be ticked later. A plugin
of your own in the plugin home's `plugins` folder (copied in, or made by
the Build tab) is listed there too once it is **approved**, named
"(post-processing)" or "(your plugin)"; it goes only when ticked: its
folder is copied into the export's `data/plugin_home/plugins/` (no
`__pycache__`) and approved there as it was here, so the other PC asks
nothing. A plugin not yet approved is not offered.

**What Typhon reads, and when.** When Typhon starts (or opens a project, or
you press **Rescan**), it reads every file of every plugin folder and
records each file's sha256. **Those exact bytes are what run.** Editing a
file while Typhon is running changes nothing until the next start, and a
data file changed mid-session is refused by `ctx.read_data()`. Typhon never
writes bytecode into your folder.

**Approval.** A new plugin shows **needs approval**. **Review and
approve…** shows its manifest, the packages it needs and whether this
Python has them, every file with its size and sha256, and a scan for lines
worth a look (subprocess, file deletion, network, ctypes...). Approval is
kept by the plugin's **id** in the plugin home's `approvals.json` and is
never asked for again. **Withdraw approval** takes it back.

> An approved plugin is ordinary Python running with Typhon's rights. The
> review and the network tripwire catch mistakes; they don't fence in a
> plugin written to do harm. Approve only plugins whose author you trust.

**Network.** A plugin's code is watched for socket connections. `none`
allows only this PC, `camera-link` also allows private and link-local
addresses (GigE cameras), and `internet` allows anything once the user has
ticked **Allow internet**. A refused connection raises `PermissionError`
inside your plugin and the status line says so. A camera SDK's own native
traffic isn't affected.

**Updating.** Drag the new version's folder over the old one, or replace its
files. It runs at the next start with no new approval. Only one version of a
plugin is installed at a time. Two folders with the same id are both
refused until you take one out. Each run's camera record names the plugins
that made it, with each one's version and a sha256 of its files.

**Data files.** Read them with `self.ctx.read_data("data/lut.json")`, which
returns the bytes as read at start-up. Don't `open()` your own folder.

---

## 11. Other kinds of plugin

The same folder, manifest, review and approval apply to:

- **feature** plugins: pop-out panels, toolbar buttons, run hooks
  (`check_start`, `on_run_started`, `on_run_finished`), live frames
  (`on_frame`) and datasets. See the built-in Classification
  (`typhon_plugins/classify/`) and Send trigger (`typhon_plugins/send_trigger/`).
- **source** plugins: a trigger box that says "capture now" (`sources()`,
  `make_source(name)`). See `docs/handoff/typhon_triggering_2026-11-02.md`.
  The built-in PLC trigger (`typhon_plugins/plc/`, guide
  `docs/typhon_plc_trigger.md`) is a full example: a source that reads a
  PLC over Modbus TCP (`"network": "camera-link"`, which allows addresses
  on the local network only) or Modbus RTU on a serial port (pyserial,
  optional), plus a panel and run hooks. A source plugin
  may offer no source at times: it offers its source only in network mode.
  Since 11 December 2026 it works for any setup, not only parts on a belt:
  its source fires on a count going up, a bit turning on or off (Modbus
  coils and discrete inputs, functions 1 and 2, or one bit of a register),
  a register changing or crossing a value, or a timer while a bit is on,
  with a delay of none, a time, a distance at a speed (mm, inches or
  degrees at rpm) or encoder counts (`timing.EventWatch`,
  `timing.base_wait_s`). It shows how a plugin grows without breaking
  saved projects: every new setting has a default that gives the old
  behaviour, and its run-end block keeps its old key (`bottles`) beside the
  new one (`events`).
  Its fan-blade strobe lock (section 9 of that guide) shows a run hook that
  follows the run's frames CSV as pictures are saved, streams a run file
  of its own (`create_file`, `"files": ["_blade_phase.csv"]`), keeps a
  file in its data folder (`write_new(data_dir(), ...)`: a project's
  settings hold plain values only, so a long list goes in a file), and
  changes a camera setting mid-run from its thread (through `call_in_ui`).
  The built-in Event analysis (`typhon_plugins/event_analysis/`, guide
  `docs/typhon_event_analysis.md`) is a panel-only feature that works on
  recordings already on disk. It runs long work on its own thread, and its
  window polls that thread on a timer. Its numpy and OpenCV code is in
  `council_core/event_analysis.py`, reached through
  `typhon_plugin_api.builtin.event_analysis()`, because a built-in plugin's
  folder imports only the standard library and `typhon_plugin_api`. A
  plugin from someone else may import numpy and its SDK directly (section
  12).
  The built-in Buffer and pick (`typhon_plugins/buffer_pick/`, guide
  `docs/typhon_buffer_pick.md`) shows how a built-in feature sees EVERY
  frame of a triggered run without touching Typhon's core. Triggering
  (`typhon.trigger`) lets another built-in plugin wrap a run's record gate
  (`typhon_plugins/trigger/gate_wraps.py`: `register(owner, wrap)`). The
  wrapper's `tag(frame)` is called on the grab thread for every frame. It
  must return whatever the books' own `tag` returns and pass every other
  call on to the books, so the run saves exactly what it would have. A
  wrapper that raises is skipped for that run, and the books are the gate.
  This is for built-in plugins only, like `record_gate` itself. Buffer and
  pick also shows numpy arrays used with no `import numpy` (their own
  methods: `astype`, `copy`, `max`, `tobytes`, comparisons and `+=`), and
  PNG and TIFF written with `zlib` and `struct`.
  Its start-to-stop windows (15 December 2026) show how a feature plugin
  watches a camera's input line with no core change: the camera's
  `CameraHandle.facet("hardware_trigger")` gives `lines()`,
  `states([line])` (True high, False low, None unknown) and
  `watch([line], fire, edge)`, a started watcher whose `fire(line)` runs on
  its own thread once per edge until `stop()`. `edge` is `"RisingEdge"`,
  `"FallingEdge"` or `"AnyEdge"`. A Basler counts the edges with a free
  counter of its own where it has one (a pulse is never missed), else
  reads the line's level every 2 ms (the watcher's `note` says so).
  Buffer and pick watches `"AnyEdge"`, turns its window on and off at each
  edge, and checks the level every 0.1 s to put the window right if an
  edge was missed. Facets are for built-in camera plugins' cameras; a
  camera with none gives `None`. A window's frames go to the saver thread
  one by one as they come (`Saver.put_call`), so they are written and added
  to the max and sum without the window being held in memory.
  Its pulse codes (21 December 2026) show a plugin timing pulses on a
  line by reading `states([line])` itself, about every millisecond on a
  thread of its own, rather than counting edges, so it knows a rising
  edge from a falling one. A frame waits in the buffer for a set lag
  before picks and windows see it, so a code known only when its pulse
  ends can still act from when the pulse started. Its arm codes (21
  December 2026) act on the pulse AFTER a code, at that pulse's edges,
  on chosen cameras (`pick(..., cameras=)`, `open_window(..., cameras=)`),
  and a window whose frames carry the Optris thermal view is also saved as
  a video and a summed colour picture through `builtin.optris()`
  (`ThermalVideo`, `summed_picture`), its frames as one lossless video
  (`LosslessVideo`, `frames.mkv`) instead of a PNG each.
  The built-in Layer defects (`typhon_plugins/layer_defects/`, guide
  `docs/typhon_layer_defects.md`) is a panel, datasets and run-hooks
  feature whose numpy, scipy and scikit-learn code is in
  `council_core/layer_defects.py` and `layer_defects_model.py`, reached
  through `typhon_plugin_api.builtin.layer_defects()`. It runs napari and
  its long work as programs of their own (`council_core/
  layer_defects_napari.py`, `layer_defects_worker.py`) through
  `builtin.child_proc()`, so a GUI with another Qt binding and heavy CPU
  work never run inside Typhon's process. `on_run_finished` only queues
  work and returns.
  The built-in EVK4 view (`typhon_plugins/evk_view/`) is a panel that
  sets state another built-in reads: `typhon_plugins/prophesee/view.py`'s
  `STATE`, imported as `from ..prophesee import view`. Built-in plugins may
  share modules like this (Buffer and pick uses Triggering's gate wraps the
  same way). A plugin from someone else may not, and uses the API instead.
  EVK4 layers (`typhon_plugins/evk_layers/`) is the same, with
  `typhon_plugins/prophesee/layers.py`'s `STATE`. Its `on_run_finished`
  queues the slow work, cutting the run's .raw into layers, on a thread of
  its own and returns at once. That is the way to do slow work after a run,
  inside the 2 s that a run hook has.
  The PLC trigger is a second wrapper (section 10 of its guide: exposure
  from the PLC, per camera). Wrappers chain in their owners' order, so
  Buffer and pick and the PLC can both watch the same run. Its "start /
  stop" mode keeps a frame for a moment (`exposure.HOLD_S`) before adding
  it up, because the PLC's start and stop are seen only at the next poll.
  The adding up runs on a worker thread of its own, never the grab thread,
  and the worker and saver threads are not daemons, so closing Typhon waits
  for a half-written sum. A run hook has 2 s (`RUN_HOOK_SECONDS`):
  `on_run_finished` waits up to 1 s and leaves the rest of the saving to
  those threads. A plugin cannot read or set a camera setting that
  Typhon's settings list does not describe (ExposureMode, for one). That
  is why the PLC's "expose while on" mode asks for it to be set in the
  pylon Viewer.
  The built-in NIR trigger helper (`typhon_plugins/nir_link/`, guide
  `docs/typhon_nir_link.md`, 17 December 2026) shows a wrapper that
  READS another camera's books without wrapping them: its `wrap` returns
  a source camera's books unchanged and keeps them, and a thread of its
  own reads their `counts["triggers"]` every millisecond (`core.Watch`),
  so every trigger of that camera, whatever fired it, is seen with no
  work on the grab thread. Only the NIR camera's gate is wrapped, with
  Buffer and pick's `BufferGate` subclassed (`csv_name`,
  `picked_folder()`) to keep its windows in `<run>_nir/`.
  The built-in Basler homography (`typhon_plugins/homography/`, guide
  `docs/typhon_homography.md`) shows a picture other than the one
  saved: Typhon's **display-only view stage**
  (`council_core/live_display.py`: `add_view_stage(stage)`, reached as
  `typhon_plugin_api.builtin.add_view_stage`). A stage is
  `stage(image, meta) -> picture or None`, asked for every live frame the
  main view, a pop-out's Live or a Multicam tile is about to show: a
  picture returned is shown instead, None leaves the frame as it is, and
  one that raises is passed over. The frame and everything saved are
  never touched. Built-in plugins only, and a stage runs on the UI thread,
  so it must return at once: the homography's is a look-up of a picture
  its own worker thread made. It also shows a run hook writing outside
  the run's camera folder (the build: the folder above the camera
  folders) with names of its own, never over a file.

### 11.1 Post-processing plugins: a plain Python script

Post-processing (anything done to a recording after it is saved) is added
as a plugin made from **one ordinary Python script**. The script never
imports Typhon or the Council, so you can write, run and debug it anywhere.
A small kit, `typhon_plugin_api.postprocess`, turns it into a Typhon
plugin: a toolbar button, a window with a settings form drawn from the
script, Run and Stop, and "Run after each recording". The worked example is
[`examples/typhon_plugins/example_postprocess/`](../examples/typhon_plugins/example_postprocess/)
(the brightness of every picture of a run, as a CSV).

**The script** (`script.py`):

```python
"""Smoke plume area per frame.           <- first line: the plugin's name

The rest of the docstring is shown under the name in its window.
"""
from pathlib import Path

NEEDS = ["numpy", "opencv-python|opencv-python-headless"]   # pip names
INPUT = "frames"                         # "frames", "events" or "any"

SETTINGS = {
    "threshold": 40,                     # whole number -> whole-number box
    "min_area_px": 25.0,                 # number       -> number box
    "label": "plume",                    # text         -> text box
    "save_overlay": True,                # True / False -> tick box
    "method": ["otsu", "fixed"],         # list         -> drop-down (first)
    "mask_file": Path(""),               # Path("...")  -> file box + Browse
}
SETTINGS_HELP = {"threshold": "Pixel level counted as smoke"}   # tooltips

def process(recording, output, settings, report=print):
    """recording: the run; output: a new, empty folder for the results."""
    frames = recording.frames            # this run's pictures, in order
    for i, frame in enumerate(frames):
        ...
        report(f"{i + 1}/{len(frames)} frames", (i + 1) / len(frames))
    return {"frames": len(frames)}       # optional: a JSON-able summary
```

The rules:

1. `SETTINGS` is a dict written out in the script, of plain values only:
   a whole number, a number, text, `True`/`False`, a list of choices (the
   first is the default), or `Path("...")`. Typhon reads it from the text
   with `ast`; the script is **never imported into Typhon**. `NAME = "..."`
   overrides the docstring's first line.
2. `process(recording, output, settings[, report])` is at the top level.
   `settings` holds every key of `SETTINGS` with the user's values, a
   `Path` for a path box. It writes only into `output`: a new folder
   `<run>_<name>` beside the run (`_2`, `_3` ... on a rerun), so nothing is
   written over. What it returns goes into `output/result.json`, with the
   settings, the script's sha256, the Python used and the times. A raised
   error is shown in the window and written there too.
3. `recording` is path-like (`open`, `Path`, `os.fspath` take it): the
   run's folder, or for `INPUT = "events"` the run's `<run>_events.raw`. It
   also knows the run: `.folder`, `.run`, `.frames`, `.frames_csv`,
   `.end_record` (a dict), `.events`, `.tyraw` (a raw-format run's frame
   stack) and `.camera_record`. Run on its own, a script gets a plain path;
   `typhon_plugin_api.postprocess_child.recording_info(path)` (standard
   library only) gives the same object outside Typhon.
4. `report(text, fraction)` drives the window's progress bar; `print()`
   goes into the window's output pane.
5. `NEEDS` lists pip package names, `"a|b"` for either. An import name
   whose pip name differs (`"cv2"`, `"PIL"`, `"serial"`) breaks the
   contract. Any OpenCV build (`opencv-python`, `-headless`, `-contrib`)
   meets `"opencv-python"`. Typhon checks them
   in the chosen Python before each run and says what to install. It never
   installs anything. Leave them **out** of `plugin.json`'s `"python"`,
   which is checked against Typhon's own Python.

**The plugin folder**:

```
smoke_area/
  plugin.json        kind "feature", "api": "1.1",
                     "contributes": ["panel", "run_hooks"], "network": "none"
  plugin.py          the four lines below
  script.py          the script
  tests/test_script.py   (recommended) process() on a simulated recording
```

```python
from typhon_plugin_api.postprocess import ScriptPlugin

class Plugin(ScriptPlugin):
    SCRIPT = "script.py"      # OUTPUT = "area" names the output folders
```

**How it runs.** Every run is a **child process** under the window's
**Python to use** (Typhon's own by default, or, say, an Anaconda env's
`python.exe` that has the camera maker's SDK). The child runs at below-normal
priority, so a recording keeps the CPU; with `"network": "none"` it refuses
connections off the PC; Stop, closing the window's plugin, or closing
Typhon ends it with everything it started. It runs the **approved bytes**
of `script.py` (read through `ctx.read_data`): an edited script runs from
the next start. A script that crashes, hangs or eats memory cannot take
Typhon or a recording down. It is still ordinary Python with your rights
on the PC, like any plugin you approve.

**In Typhon.** The plugin's toolbar button opens its window: the recording
(**Latest recording**, the **Slider's folder**, **Browse folder…** or
**Browse file…**), the settings, Python to use with **Check packages**,
**Run after each recording** (off at first), **Wait until a recording
stops before starting** (on), **Run**, **Stop**, **Open results**, a
progress bar and the script's output. The window's values are kept in the
project (`set.<key>`, `python`, `after_run`, `wait_for_stop`). With Run
after each recording on, `on_run_finished` queues the script on each
camera's part of the run and returns at once; the run's end record gets a
block naming the output folders. Jobs run one at a time per plugin.

**From the Council's Build tab.** **Typhon plugin from script…** (on the
Build tab's top row) does all of this for you, offline, with the Council's
own coder model (US-made models only):

1. **Script**: the open `.py` file, or **Browse…**; or tick **New from a
   description** and say what it should do. Your file is never changed.
2. **Read**: a script that already follows the contract needs no model.
3. **Convert with the coder model**: the model rewrites a copy into the
   contract (hard-coded paths and constants, `argparse` options and Tk
   boxes become `SETTINGS`; windows go; a shown plot becomes a saved PNG).
   The copy is run on the **Sample recording** you give (a simulated
   5-picture run when you give none); a problem goes back to the model,
   three rounds at most, and it stops when the same problem comes back.
4. **Side by side**: your script and the converted one (which you may
   edit), and a table of every setting and the line it came from
   ("line 6: THRESH = 40").
5. **Test** runs it again as Typhon would. **Make plugin** writes the
   plugin folder into `<vault>/typhon_postprocess/` and runs the check on
   it. **Install into Typhon** copies it into the plugins folder; an
   installed plugin of the same id is moved to
   `<plugin home>/plugins_replaced/`, never written over. Then press
   **Rescan** and **Review and approve…** in Typhon's Plugins….

The code is `council_core/postprocess_maker.py` and
`council_qt/widgets/postprocess_maker.py`.

**From a command line** (a Council checkout on `PYTHONPATH`):

```
python -m typhon_plugin_api.postprocess contract script.py     what Typhon reads
python -m typhon_plugin_api.postprocess sample  some\folder    a 5-frame test run
python -m typhon_plugin_api.postprocess run     script.py <run folder or file>
        [--set threshold=50] [--python C:\envs\evk\python.exe] [--out folder]
```

`python -m typhon_plugin_api.check <folder>` also checks a post-processing
plugin: the script follows the contract, runs in a child process on a
5-frame simulated recording writing only into its output folder, and runs
after a 3-frame recording with Run after each recording on (skipped, and
said, when its `NEEDS` are not installed, or for `INPUT = "events"`).

Exported apps (Designer **Export app…**) carry the kit. Each approved
post-processing plugin is a tick box in Export app…: ticked, it is copied
into the export's own plugin home, approved and switched on there, and its
`NEEDS` are listed at the end of the export's `requirements.txt` (they are
installed into the Python its window uses). Left unticked, copy its folder
into the plugins folder on that PC by hand and approve it there.

### 11.2 Trigger scripts: a plain Python script that decides when to take a picture

A trigger (anything that says "take a picture now") is added the same way:
as a plugin made from **one ordinary Python script** that never imports
Typhon or the Council. The kit, `typhon_plugin_api.trigger_script` (plugin
API 1.2, `api.has("kit.trigger_script")`), makes it a **trigger-source
plugin**: its name appears under **Trigger from** in Triggering, and each
time the script calls `fire()`, Typhon fires the cameras exactly as for
the PLC trigger or Capture now. In a Triggered: exact run that is the
camera's software trigger; in a snapshot or record run it is the frames
Typhon saves. The script never opens the camera: Typhon owns it. The
contract check enforces that: a script that imports a camera library
(`pypylon`, `harvesters`, Metavision, `PySpin`, `vmbpy`, `ids_peak` and
the like), lists one in `NEEDS` or calls `cv2.VideoCapture` does not
pass, and neither does a `look()` that can only return `None` or `False`
(it would be sent live pictures for nothing). For trigger and
post-processing scripts alike, the check also refuses a name the script
uses but never imports or defines (a forgotten `import cv2` on a branch a
test never reaches, or one imported only in the `if __name__ == "__main__":`
block, which Typhon never runs) and a package it imports that `NEEDS` leaves out (the
standard library, and imports inside `try: ... except ImportError`, are
fine; `NEEDS` takes pip names, so `cv2` is `opencv-python` and `PIL` is
`pillow`). The
worked example is
[`examples/typhon_plugins/example_trigger/`](../examples/typhon_plugins/example_trigger/)
(one trigger each time a new file lands in a folder; standard library
only).

**The script** (`script.py`) has `watch()` for an outside signal,
`look()` for the live pictures, or both:

```python
"""Photodiode trigger.                    <- first line: the plugin's name

Fires when the photodiode reading crosses the threshold.
"""
NEEDS = ["pyserial"]                      # pip names, as in 11.1
SOURCE = "Photodiode"                     # optional: its name under Trigger from
SETTINGS = {"port": "COM3", "baud": 115200, "threshold": 512}
SETTINGS_HELP = {"threshold": "Reading counted as light on"}

def check(settings):                      # optional, quick (under 1.5 s)
    return ""                             # "" = ready; words refuse Start

def watch(settings, fire, stopping, report=print):
    import serial
    with serial.Serial(settings["port"], settings["baud"], timeout=0.05) as s:
        while not stopping():             # until Stop, then return within 1 s
            line = s.readline()
            if line and int(line) > settings["threshold"]:
                fire("light on")          # one trigger; returns at once
```

```python
"""Bright spark."""
NEEDS = ["numpy"]
PICTURE_SIZE = 320                        # longest side handed to look(), px
PICTURE_RATE = 10                         # pictures a second, at most
SETTINGS = {"level": 200}

def look(picture, settings, report=print):
    return picture.max() > settings["level"]   # True or a note fires
```

The rules:

1. `SETTINGS`, `SETTINGS_HELP`, `NEEDS` and `NAME` follow 11.1's rules
   (read with `ast`; the script is never imported into Typhon).
   `SOURCE` may not start like one of Typhon's or a camera's own sources
   (Line, CC, CxpTrigger, Counter, Timer, Software, PeriodicSignal,
   Action).
2. `watch(settings, fire, stopping[, report])` runs from Start to Stop of
   a run whose Trigger from is its source. Loop `while not stopping():`
   with short timeouts on every read, and return within **1 s** of Stop:
   after that the process is ended. `fire(note="")` asks for one trigger.
   If `watch` returns early, the run goes on without it (Capture now still
   fires).
3. `look(picture, settings[, report])` is handed the newest live picture of
   the **Picture camera** (a Basler or the simulated camera: the frame tap
   of `typhon_plugins/homography/tap.py`) at most `PICTURE_RATE` times a
   second, every Nth pixel kept so its longest side is at most
   `PICTURE_SIZE`. Values are the camera's own (uint8 or uint16, never
   rescaled), a numpy array when the script's Python has numpy. A camera
   in a **Triggered: exact** run sends no frame until it is triggered, so
   watch with a free-running camera: a snapshot or record run, or a second
   camera that watches. An event camera gives `look()` nothing.
4. `check(settings)` runs at Start (in its own short process) when a
   camera's Trigger from is this source: words refuse Start with them.
   Start also refuses a script that does not follow the contract and
   `NEEDS` known to be missing.
5. Neither function may drive the camera (pypylon, Metavision, OpenCV
   capture...).

**The plugin folder**:

```
photodiode/
  plugin.json        kind "source", "api": "1.2",
                     "contributes": ["panel", "run_hooks"],
                     "files": ["_<short>_fires.csv"], "network": "none"
                     ("camera-link": it may reach the local network too)
  plugin.py          the four lines below
  script.py          the script
  tests/test_script.py   (recommended)
```

```python
from typhon_plugin_api.trigger_script import TriggerScriptPlugin

class Plugin(TriggerScriptPlugin):
    SCRIPT = "script.py"
```

**How it runs.** At Start the script runs in a **child process** under the
window's **Python to use** (Typhon's own by default, or an environment
with your DAQ's SDK), at normal priority, because a trigger is about time.
Each `fire()` is one line on the child's output, read at once by a thread
of Typhon's. Several cameras of one rig that pick the same source share
one child, so a serial port is opened once. With `"network": "none"` the
child refuses connections off this PC; with `"camera-link"` it may reach
the local network (10.x, 172.16-31.x, 192.168.x, link-local) but never the
internet. Measured on the simulated camera in the cloud test machine, the
time from `fire()` to Typhon firing was about **0.2 ms** median (0.5 ms
worst); expect a little more on Windows, plus however often your script
polls its sensor. For microsecond timing, wire the signal into the
camera's Line or the CXP grabber instead.

**Safety.** **Max triggers a second** (50 by default) drops triggers
closer together than that and counts them, so a fault cannot flood the
camera. A script that raises or crashes mid-run is said in the status
line and in the end record, the run goes on from Capture now, and the
plugin is not switched off. It runs the **approved bytes** of `script.py`.

**What a run records.** Typhon's own `<run>_capture_triggers.csv` counts
every trigger as for any source. The plugin adds
`<run>_<short>_fires.csv` beside the first camera's files (each fire:
number, kept or dropped, the script's time, Typhon's time, the lag in ms,
its note) and a block in the run's end record: the script's name and
sha256, the Python, fired, dropped, the cap, how long the script took to
be ready, the median and worst lag, `pictures_looked` for `look()`, and
any error.

**In Typhon.** The plugin's toolbar button opens its window: the
settings, **Max triggers a second**, **Picture camera** (for `look()`;
"the camera the main window shows" by default), the Python to use with
**Check packages**, the network it may reach, and **Test (10 s, no
trigger sent)**: the script runs as in a run, with the Picture camera's
live pictures (simulated pictures when there are none), and the window
lists every fire with its lag. The values are kept in the project
(`set.<key>`, `python`, `max_rate`, `picture_camera`). To use it, set
**Trigger from** to its name in Triggering.

**From the Council's Build tab.** **Typhon plugin from script…** makes
these too. Its **Kind** drop-down is **Auto** at first: a script with
`watch` or `look`, or one that triggers a camera itself or reads a serial
port, a DAQ, GPIO or Modbus, is taken as a trigger script; anything else
as post-processing. The coder model (US-made models only) is told to keep
the sensor code, turn every call that triggers or grabs from the camera
into `fire()` or `look()`, move ports, thresholds and timings into
`SETTINGS`, and keep a `__main__` block. The copy is run for 5 s with no
camera (simulated pictures for `look()`) and must return within 1 s of
Stop; a script that fired nothing is allowed but said, as the test has no
real sensor. When packages in `NEEDS` are not installed in the Python
it tests with, the maker stops there (another model round cannot install
them) and says **not run** with the `pip install` line; the same goes for
post-processing scripts. Make plugin then says when the check skipped
running the script, so a plugin that was never run is not taken for a
tested one. **New from a description** with Kind **Trigger** writes one
from scratch. Tick **A trigger script may reach the local network** for
`"camera-link"`. Make plugin and Install work as in 11.1.

**The shadow camera.** A 5 s run with no sensor cannot tell a right copy
from a wrong one, so the maker also runs the user's *original* script,
unchanged, on a shadow camera: stand-ins for `pypylon`, `cv2.VideoCapture`
and `serial` (`council_core/trigger_shadow_files/`) on a virtual clock of
30 s, which record every `ExecuteSoftwareTrigger()` and every picture the
script keeps (`cv2.imwrite`, Pillow `save`, `PylonImage.Save`). Files the
original polls are made to appear for the middle 10 s (and vanish when it
deletes them); a script whose trigger comes from a serial port needs the
**Serial sample** box (lines like `1.5 GO`). For a script that decides from
pictures it is run again with 12-bit and colour pictures. The converted
copy runs through the same scenes (`watch()` with the same clock and files,
`look()` with the same pictures), and the two trigger timelines are
compared within 0.06 s (frame numbers for picture scripts). The original's
timeline goes into the first request to the model; each difference ("fires
10 times, the copy fires 30", "the copy fires 2 at 9.0 s that the original
does not"), each `SETTINGS` key the copy never reads, and a `check()` that
refuses the default settings over a path or port go back to the model. It
gets up to 3 rounds, and up to 5 while the differences keep shrinking.
**Make plugin** stays blocked while the copy differs; **Make anyway** makes
it and writes the differences into `MADE_ANYWAY.txt` in the plugin folder.
Scripts using a library with no stand-in yet (DAQ, GPIO, Modbus, sockets)
are tested as before and the window says they were not compared. The
coder model's size is shown; under 14B a warning says to expect more
rounds.

**A second opinion** (both kinds, 11.1 too). With **Second opinion**
ticked, the Council's Skeptic (its own model in the Models tab: a
different US model from the Coder's gives a real second opinion; the
window says when it is the same) reads the original and the copy and
answers in `PROBLEM:` / `QUESTION:` lines, or `AGREE`. When the test still
found a difference, it is told what and asked which line causes it. The
Coder answers each question, and for each problem fixes the copy or says
why it is not one; a fix is tested again and kept only when it passes (or,
for a failing copy, fails less). Up to 2 exchanges
(`council_core/maker_council.py`). The test still decides: the Skeptic's
concerns never block Make, but they are shown, and Make plugin writes the
whole discussion into the plugin as `REVIEW.md`.

**The benchmark.** `python tools/maker_bench.py --model ollama:<name>
[--reviewer ollama:<name>]` runs the scripts in `tests/maker_bench/`
through the maker and writes a pass-rate report (`report.md`), to compare
models: 8 trigger scripts on the shadow camera, and 3 post-processing
scripts (`pp_*`), which run with the copy on the same simulated
recording, the CSV rows and pictures each writes compared
(`council_core/postprocess_compare.py`; the original run unchanged but for
its bench.json command line or paths, with windows made harmless).
`--reviewer` adds the Skeptic and reports what it changed.

**From a command line** (a Council checkout on `PYTHONPATH`):

```
python -m typhon_plugin_api.trigger_script contract script.py
python -m typhon_plugin_api.trigger_script test script.py [--seconds 10]
        [--set threshold=600] [--python C:\envs\daq\python.exe]
        [--network none|camera-link]
```

`python -m typhon_plugin_api.check <folder>` checks a trigger-script
plugin: the contract and manifest, the script for 3 s in a child process
with no camera and back within 1 s of Stop, and a Triggered: snapshot run
on the simulated camera from its source (a Start its `check()` refuses
with the default settings passes, with the words shown; such a refusal,
a port or device not on this PC, also skips the 3 s run, which could only
fail opening it). Exported apps
carry the kit, and each approved trigger-script plugin is a tick box in
Export app…, as in 11.1.

The full API reference is `typhon_plugin_api/__init__.py`, and its working
notes are `docs/typhon_plugin_api_notes.md`.

### 11.3 Set-ups: changing camera and plugin settings (API 1.3)

Added 22 December 2026 for the built-in **Setups** plugin
(`typhon_plugins/setups/`, guide `docs/typhon_setups.md`), which fills
every setting a job needs with one click. A feature plugin whose
`plugin.json` lists **`"setups"`** in `contributes` gets four more context
calls (the Plugins window's review says, before approval, that such a
plugin may change your cameras' and other plugins' settings; without
`"setups"` each call raises `PermissionError`):

| Call | What it does |
|---|---|
| `ctx.camera_values(camera, keys=None)` | The camera slot's settings now, `{key: value}`, keyed as the settings window keys them (`"capture.mode"`, `"capture.source"`, `"ExposureTime"`, an Optris's `"RunVideo"` ...); only `keys` when given. A key the camera does not describe is left out. |
| `ctx.apply_camera_values(camera, values)` | Writes `values` as the settings window's **Apply** does (Typhon's safe order; the stream stopped and started once if a change needs it, waited for). The window shows the camera it showed before. Returns what happened, in words. Raises `RuntimeError` during a run or for a value the camera refuses. Call it on the UI thread (a panel's button). |
| `ctx.plugin_settings(plugin_id)` | Another plugin's settings in this project (its defaults from the base set, its project values over them). A key the plugin never saved is not there: it uses its own default. `KeyError` for a plugin this Typhon does not have. |
| `ctx.set_plugin_settings(plugin_id, values, switch_on=True)` | Saves `values` (plain values) as this project's settings of that plugin, switching it on first when it is off (its strip button appears). A running plugin that has the hook **`settings_changed(values)`** is handed its whole settings at once; one without it uses them from Typhon's next start. Refused during a run. Returns what happened, in words. |

`settings_changed(values)` is an optional hook of any feature plugin
(API 1.3): keep the new settings and show them in your window without
saving them again. Buffer and pick and the NIR trigger helper have it
(their panels' `show_settings`).

`has("context.apply_camera_values")` (and the other three names, and
`"hook.settings_changed"`) says whether this Typhon offers them; set
`"api": "1.3"` in a plugin that uses them.

---

## 12. House rules

- Import Typhon only through `typhon_plugin_api` (plus the standard library,
  numpy and your SDK). Only a panel module, never the entry module, may
  import PySide6's `QtCore`, `QtGui` and `QtWidgets`.
- Offline: nothing leaves the PC unless the user opts in. No telemetry.
- Nothing downloaded or installed. No pickle. No `QSettings`.
- Never write over or delete user data. Write run files only through
  `ctx.create_file` and `ctx.write_new`, and your own files only into
  `ctx.data_dir()`.
- Ask `api.has("feature.name")` for optional features instead of comparing
  version numbers.

---

## 13. When something is wrong

| What the Plugins window says | What to do |
|---|---|
| *needs approval* | Press **Review and approve…**. |
| *it asks to use the internet...* | Tick **Allow internet** in the review, or remove `"internet"` from the manifest. |
| *its id ... holds an underscore* | Use dots and plain letters: `acme.thermal`, not `acme_thermal`. |
| *another folder ... holds a plugin with the id ...* | Two copies are in the plugins folder; take one out. |
| *it holds compiled code* | Delete `__pycache__`, `.pyc` and `.dll` files from the folder. |
| *it was written for plugin API X* | Set `"api"` to the version this Typhon has (`1.3`; `1.0` works too unless the plugin uses the post-processing kit, which needs `1.1`, the trigger-script kit, which needs `1.2`, or the set-up calls, which need `1.3`). |
| *needs Python package ...* | Install it into the Python that Typhon runs under. Typhon never installs anything. |
| *faulted* | Look in `<project>/plugin_errors.log` for the traceback. The plugin is off until the next start. |
| *its backend name ... has no dot* | Set `backend` to your id. |
| The plugin is on but no camera appears | Press **Connect**: the scan notes say what's missing (`available()`'s hint). If your manifest contributes `"setup"`, tick your family in the camera set-up wizard. |

---

## Keeping this guide current

**Your panel may move.** In the modern layouts of Typhon's Layout
dropdown (E, G, L and S; `docs/handoff/typhon_layouts_2026-12-16.md`) the
panel your `panel(parent)` hook returned is lent to the main window: it is
reparented into a tab, a card or the inspector and given back to its own
window later. It is still built once. Don't keep `parent` and assume it is
the panel's window, and don't call `window()` once to remember it; size
the panel with layouts, not fixed widths, so it fits a narrow column. A
plugin's kind and the camera kind it fits are guessed from its name,
description and `needs` (an `events` need: event cameras only).

This guide must match the code. **Any change to Typhon's camera or plugin
code updates this guide and the webcam example in the same change.** That
covers `typhon_plugin_api/`, `typhon_plugins/`,
`council_core/plugin_host.py`, `plugin_loader.py`, `plugin_manifest.py`,
`plugin_lists.py`, `cameras.py` (`Device`, `Frame`, `CameraInfo`),
`camera_settings.py` (`Provider`, `Setting`), `camera_capabilities.py`,
`live_display.py`'s view stages, the Optris plugin's
`council_core/optris_camera.py`, the frame tap
(`typhon_plugins/homography/tap.py`),
`council_qt/widgets/plugin_panels.py`, the fake host, the check command and
the post-processing kit (`typhon_plugin_api/postprocess*.py`, with its
example `examples/typhon_plugins/example_postprocess/`, and the Build tab's
maker, `council_core/postprocess_maker.py`, whose prompt restates the
contract).
`tests/test_typhon_plugins_check.py` runs the example through the check, so a
change that breaks the example fails the suite.

Plugin API history: 0.1 to 0.3 were working versions while the built-in
plugins shaped it (October 2026). **1.0** (9 November 2026) froze the API.
**1.1** (11 December 2026) added the post-processing kit
(`typhon_plugin_api.postprocess`, `has("kit.postprocess")`, section 11.1).
**1.2** (15 December 2026) added the trigger-script kit
(`typhon_plugin_api.trigger_script`, `has("kit.trigger_script")`, section
11.2). **1.3** (22 December 2026) added the set-up calls (section 11.3:
`camera_values`, `apply_camera_values`, `plugin_settings`,
`set_plugin_settings`, the `settings_changed` hook, the `"setups"`
contribution). A 1.0, 1.1 or 1.2 plugin runs unchanged.
From 1.0, an addition raises the minor number and a removal or change raises
the major.
