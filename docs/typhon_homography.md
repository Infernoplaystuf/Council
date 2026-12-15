# Basler homography: a corrected view, raw pictures, the matrix kept with the build

*Typhon plugin `typhon.homography` ("Basler homography"), 14 December 2026.*

Andy asked for this: "The viewer should show the homography corrected image
but save the raw images. The homography array should be kept and assigned to
a build and then later applied to the images in Dream3D."

What it does:

1. **Calibrate** each camera from a flat **dot grid** with a known
   centre-to-centre spacing.
2. **Show** the corrected picture in its own live window and, when ticked,
   in Typhon's main live view, the pop-outs and the Multicam tiles.
3. **Save raw.** The camera's own pictures are saved exactly as before.
4. **Keep the homography with the build.** Each Start writes it to
   `<build>/homography/`.
5. **Apply it later**, either in DREAM3D-NX with the filter
   *Apply Homography (Typhon)* or with `python -m council_core.homography`.

The plugin is built into Typhon and is off in a new project. Tick
**Basler homography** in **Plugins…**, then press its button on the toolbar
strip to open its window.

---

## 1. Calibrating a camera

1. Put the dot grid flat on the plane you will measure, such as the build
   plate. Make sure every dot is in the picture and in focus.
2. In the window, pick the **Camera**. Then set the grid's **rows**,
   **columns** and **spacing** (mm, dot centre to dot centre), and whether
   the dots are **dark** or **light** (or **either**).
3. Press **Find grid in live frame**. The camera must be connected and
   streaming. To use a saved picture instead, press **Find grid in
   picture…** and use a full-area picture that was not downsampled.
4. Check the result. The window shows the dots it found: green, with (0, 0)
   in red at the grid's top left. It also says:
   - the fit error in mm (rms and max), and
   - the mm per pixel at the picture's centre.
5. Press **Use this homography**. That camera then uses it from now on. It
   is kept in the project, in the plugin's data folder
   (`<project>/plugin_data/typhon.homography/<camera>_calibration.json`).

If the whole grid is not found, the window says why:

- **The rows or columns are wrong.** It also says when there are more dots
  past an edge than the rows and columns you set.
- **Part of the grid is hidden** (glare, a clamp). Press **Click 4
  corners** and click the corner dots in this order: top-left, top-right,
  bottom-right, bottom-left. The other dots are matched to the blobs
  nearest where the corners put them. A hidden dot is left out of the fit.

Other buttons:

- **Load JSON…** uses a homography made elsewhere. One example is the
  event analysis's *1. Create Homography* tab for an EVK4. The file format
  is the same.
- **Forget** removes the camera's homography. Its pictures are then shown
  and saved as they are.

**The world's axes.** (0, 0) is the centre of the top-left dot of the grid
as the picture shows it. X runs to the right and Y runs down, in mm. A
future target shape will say so in the file's `target` field (`dot_grid`
today).

**Lens distortion is not corrected.** A homography maps one flat plane.
If the lens bends straight lines, the fit error shows it.

## 2. The corrected view

- **In the plugin's window** the corrected picture of the chosen camera is
  live while the window is open. Use **Show dots** and **Show corrected**
  to switch between the found dots and the corrected picture.
- **In the main view** tick **Show corrected in the main view and
  pop-outs**. Typhon's main live view, the pop-out windows' Live mode and
  the Multicam tiles then show the corrected picture of every calibrated
  camera. Cameras with no homography show as before.
  - **Do not draw an area or a crop box on the live view while this is
    on.** The picture is in corrected pixels, not the camera's own.
  - The slider's saved pictures are always shown raw.

**How it stays out of the saved pictures.** The Basler and simulated camera
plugins attach a frame tap to each camera they open
(`typhon_plugins/homography/tap.py`).

- The tap's `read()` hands back the very frame the camera gave, unchanged
  and not copied.
- Since 15 December 2026 the tap also hands each frame to any **watcher**
  (`tap.watch(fn)`: `fn(tap, frame)` on the grab thread, which only keeps
  a reference). The trigger-script kit's `look()` gets its live pictures
  this way (`docs/typhon_camera_plugins.md` section 11.2).
- While someone is looking, it gives the newest frame to a worker thread.
  That thread shrinks the frame and warps it to the screen's size: at most
  1400 pixels a side, about 8 pictures a second. A 65 MP frame is never
  warped whole.
- The views take the newest corrected picture through Typhon's
  display-only view stage (`council_core/live_display.py`:
  `add_view_stage`). It is asked only for what is about to be shown.
- The writers save the frame itself.

## 3. The build

**The build** is the folder that holds a run's camera folders:

- **Several cameras:** `<folder>/<run>/`, which holds `cam1/`, `cam2/` and
  so on.
- **One camera:** the save folder itself.

At each **Start**, every calibrated camera's homography is written to
`<build>/homography/<camera>_homography.json`. The file is made for the
pictures that run **saves**:

- its **"Homography Matrix"** maps a saved picture's pixel to mm;
- it takes in the camera's area (AOI), Typhon's Downsample and the
  camera's binning;
- `image_width` and `image_height` are the saved pictures' size.

The file also keeps:

- **"Sensor Homography Matrix"** (unbinned sensor pixels to mm), from
  which the matrix of any other picture of that camera is made;
- **calibration_picture**, the matrix as it was fitted;
- the fit errors, the grid and the camera's model and serial.

**Nothing is written over.**

- A run with the same matrix as before uses the same file.
- A changed matrix (a new calibration, another area or Downsample) is a
  new file, `cam1_homography_2.json`.
- `<build>/homography/index.csv` has one row per run and camera, saying
  which file that run used.
- The run's end record (`<run>_run_end.json`) gets a `typhon.homography`
  block naming the files.

An EVK4 with a homography loaded through **Load JSON…** is kept with the
build the same way.

## 4. Applying it later

### In DREAM3D-NX: *Apply Homography (Typhon)*

`tools/dream3d/TyphonHomography/` is a DREAM3D-NX Python plugin with one
filter. It needs only numpy, and uses OpenCV when the environment has it.
`tools/dream3d/TyphonHomography/README.md` says how to load it.

**Inputs:**

- the homography JSON;
- the Image Geometry of the raw pictures, one picture per Z slice (for
  example a layer stack read with an image-stack reader);
- its cell array;
- the output pixel size in mm (0: the picture's own size at its centre);
- nearest-neighbour sampling, for labels and masks.

**Output:** a new Image Geometry in mm.

- Its origin and spacing are in mm.
- It covers the whole picture.
- Every Z slice and every component gets the same warp.
- The Z origin and Z spacing are kept.

**Checks:**

- A picture size that is not the file's is refused, with a pointer to
  `index.csv`.
- Preflight shows the corrected size, the pixel size, the origin and the
  fit error.

It was tested in DREAM3D-NX 26.03.23's Python (simplnx, conda channel
`bluequartzsoftware`) on a simulated tilted dot grid. Every dot of the
corrected geometry landed within 0.005 mm of its true position.

**Why a filter of its own?** DREAM3D-NX's built-in *Apply Transformation
to Geometry* takes a 4x4 matrix but re-grids Image Geometries with
rotation, scale and shear only. It does not do the perspective part of a
homography. When the camera looks almost straight down, that filter with
the homography's affine part is a fair approximation. The Typhon filter is
exact.

### From the command line: corrected TIFF copies

```
python -m council_core.homography D:\builds\B042\run1\cam1
```

This reads the build's newest homography for `cam1` from
`D:\builds\B042\run1\homography\`. You can give the file with
`--homography` instead.

It writes TIFF copies of every picture into `cam1_corrected\`, beside the
camera folder, plus a `grid.json` with:

- the origin and pixel size in mm;
- the `dream3d` origin and spacing, for an image-stack import or
  *Set Origin & Spacing*.

`--pixel-mm` sets the pixel size and `--out` sets the folder. The raw
pictures are never changed.

## 5. Where it is

| What | Where |
| --- | --- |
| The plugin | `typhon_plugins/homography/` (`plugin.py`, `panel.py`, `tap.py`) |
| The maths, the files, the warp, the command | `council_core/homography.py` (numpy, OpenCV) |
| The display-only view stage | `council_core/live_display.py` (`add_view_stage`, `view_stage`; used by `DisplayPrep` and `camera_tiles.CameraTile.show_frame`) |
| The tap's attach | `typhon_plugins/basler/plugin.py` and `typhon_plugins/simulated/plugin.py`, in `open()` |
| The Dream3D filter | `tools/dream3d/TyphonHomography/` |
| Tests | `tests/test_typhon_plugins_homography.py` (dot finding and fit, matrices for saved pictures, the build's files, the batch command, the tap, the view stage, end to end with the simulated camera, the Dream3D warp) |

**Not yet tried** on a real Basler (boA9344) or with a real target.
