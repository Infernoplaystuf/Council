# Layer defects (typhon.layer_defects)

`typhon_plugins/layer_defects/` is a built-in Typhon (plugins) feature, added
15 December 2026 at Andy's request: "a plugin similar to the classifier model
inside of peregrine to annotate defects in print layers. Maybe we can use
napari for the annotations?", and "link two basler cameras together to have
the same annotations so I draw on one and it applies to the other".

It works like ORNL's Peregrine. You paint defect classes over each pixel of
a print-layer picture, a pixel model learns from the paint, and the model
then marks defects on new layers. Typhon's own classifier (`typhon.classify`)
gives a whole frame one class, so the two plugins do different jobs. They
share the same datasets.

It is optional: tick **Layer defects** in Plugins…, then press its button on
the toolbar strip. Nothing in Typhon's core changed for it.

## What you need

- numpy, scipy, scikit-learn and Pillow (Council's requirements already have
  them).
- napari, for painting: `pip install "napari[all]"`. Install it in Typhon's
  Python, or in another environment and set **Python for napari** in the
  window to that environment's `python.exe`. napari runs as a program of its
  own, so its Qt (PyQt6 by default) never meets Typhon's PySide6. Without
  napari, Train and Find defects still work on masks you already have.

## The window

**Pictures** chooses what every button works on: the picture on the slider,
every picture in the Image folder, or a dataset (sending a dataset from
Datasets… picks it here).

**Classes.** The list starts with Peregrine's kinds of layer anomaly:
Powder, Part, Recoater streaking, Recoater hopping, Incomplete spreading,
Super-elevation, Spatter, Debris, Soot, Porosity, Swelling. Rename one by
typing over its name, change its colour by typing a colour such as
`#ff8800`, and untick Defect for the classes that are not defects (Powder
and Part). Add and Remove are below the list. A removed class's number is
not given to a new class while saved paint still uses it. Paint some Powder
and Part as well as defects, or the model has only defects to choose from.

**Annotate.**

- **Set**: masks are kept in a named set (`main` at first). Type a new name
  to start another.
- **Linked cameras**: `(not linked)`, or a link group (below).
- **Annotate in napari** opens napari on the pictures, one layer at a time.
  Pick a class on the right, paint with the brush (napari's fill, eraser
  and polygon tools work too), then press **Save** or **Save and next**.
  Moving to another layer, or closing napari, saves paint you changed.

**Train** learns from every saved mask in the set and keeps the model under
its name. Work at **Half size** or **Quarter size** is faster on large
pictures (the boA9344's 65 MP); results come back at full size.

**Find defects** runs the chosen model on the pictures. For each picture it
writes, in a folder `layer_defects_<model>/` beside the picture:

- `<picture>_defects.png`: the class of every pixel (0 to 60), the same
  size as the picture;
- `<picture>_colour.png`: the classes coloured over the picture, at most
  2048 pixels on the longer side, to look at;
- a row per class in `defects.csv`: picture, camera, run, frame, class
  number and name, defect yes or no, pixels, percent of the picture, model,
  and when it was found.

**Find defects after each run** queues the same job for each run's pictures
when the run ends. **Stop** stops the running and waiting jobs.

**Check results in napari** opens the model's results as paint. Correct
them, Save, and train again: the corrected layers become training data, so
the model improves the more you use it.

**3-D view** stacks the layers' results (or your paint, if there are no
results) into a volume, bottom layer first, so you see where defects line
up through the build.

## Linked cameras

Two or more cameras that see the same build plate can share one paint.

1. Calibrate each camera with the **Homography** plugin (dot grid). It
   keeps `<build>/homography/<camera>_homography.json` with the build, and
   its "Homography Matrix" maps the saved picture's pixels to mm on the
   plate.
2. In Layer defects, type a link name (for example `Top pair`) and the
   cameras' names as Typhon saves them (`cam1, cam2`: the folder names in
   `<folder>/<run>/<camera>/`), then press **Save link**.
3. Pick the link under **Linked cameras** and press **Annotate in napari**.
   Each camera's picture of the layer is drawn onto the plate in mm and
   shown overlaid. Paint on **defects (all linked)**: one stroke lands on
   every linked camera in the right place.
4. For paint that belongs to one camera only (glare, a shadow, something
   the other camera cannot see), tick the eye of that camera's
   **only <camera>** layer, select it, and paint there. **(not on this
   camera)** clears shared paint on that camera.
5. Save writes each camera's own mask in its own pixels. Training and Find
   defects then work per camera as usual.

Pictures pair by run and frame number. A layer that one camera has no
picture of says so; that camera is left out of the layer. The plate grid
uses the finest camera's pixel size, and is made coarser if its longer side
would pass 4096 pixels.

Limits: the mapping is exact only on the plate's plane, which suits powder
and melt-surface defects. Anything above the surface (spatter in flight,
tall super-elevation) is a little off between cameras. Paint saved from the
plate is as fine as the plate grid, so a camera with finer pixels than the
grid gets slightly blockier edges. Lens distortion is not corrected (the
homography plugin does not correct it either).

## Where things are kept

In the plugin's data folder in the Typhon project
(`<project>/plugin_data/typhon.layer_defects/`):

    classes.json                 the classes
    links.json                   the link groups
    sets/<set>/index.json        mask -> picture, camera, run, frame, classes
    sets/<set>/masks/<name>.png  0 = not painted, else the class number
    models/<name>/model.npz      the sampled features and classes (no pickle)
    models/<name>/about.json     classes, pixels per class, scale, when

A mask's name is `<camera>__<picture stem>__<8 hex of the picture's full
path>`, so two folders' `frame_000001.png` never share a mask. Pictures are
only read: never copied, moved or written.

## How it works

- **The model.** Each pixel is described by its own value and 13
  filtered copies of the picture around it: smoothing at 1, 2, 4 and 8 pixels, edge strength at
  each, three Laplacians, a difference of two smoothings and the local
  roughness. A random forest (60 trees, depth 18, scikit-learn) learns
  which class each description belongs to. Train samples at most 40,000
  painted pixels per class. This is the idea ilastik and napari's pixel
  classifiers use: a few roughly painted layers are enough to start. A
  deep network (U-Net) trained from scratch is the planned next step once
  there are a few dozen painted layers.
- **No pickle.** Train keeps the sampled features and classes in a plain
  `model.npz` (read with `allow_pickle=False`). The forest is fitted again
  from them, with a fixed seed, the first time a process uses the model.
- **Large pictures.** Features are worked out in 1024-pixel tiles with a
  margin as wide as the largest filter, so a 65 MP picture never needs its
  whole feature stack in memory.
- **Processes.** napari is `council_core/layer_defects_napari.py`. Train
  and Find defects are `council_core/layer_defects_worker.py`, one job at a
  time, below normal priority. The plugin starts both through
  `council_core.child_proc`, which stops the whole process tree on Stop.
  The working code is `council_core/layer_defects.py` (classes, store,
  links, plate warps, results) and `council_core/layer_defects_model.py`
  (features, train, predict), reached through
  `typhon_plugin_api.builtin.layer_defects()`: a built-in plugin's folder
  imports only the standard library and the plugin API.
- **Pictures** are PNG, TIFF, JPEG or BMP. A `.tyraw` raw recording must be
  turned into pictures first (`raw_frames.py convert`).
- **Export app…** carries the plugin, its council_core modules and the two
  programs. napari itself is not carried; install it on the other PC.

## Tests

`tests/test_typhon_plugins_layer_defects.py`: the store, links, the plate
warps both ways, "only this camera" paint, train and find on synthetic
layers, the worker and the after-run queue, the napari session on napari's
ViewerModel (skipped where napari is not installed), and the window
offscreen.
