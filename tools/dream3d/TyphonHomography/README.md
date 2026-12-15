# TyphonHomography: a DREAM3D-NX filter for Typhon's homography

This plugin has one filter, **Apply Homography (Typhon)**. The filter
corrects raw camera pictures with the homography that Typhon's
**Basler homography** plugin keeps with each build, at
`<build>/homography/<camera>_homography.json`. Its output is a new Image
Geometry with its origin and spacing in mm. The full guide is
`docs/typhon_homography.md`.

## Load it into DREAM3D-NX

This follows the simplnx Python plugin layout. DREAM3D-NX must run from a
Python (conda) environment that has `dream3dnx` installed.

1. Copy this `TyphonHomography` folder anywhere, for example
   `C:\dream3d_plugins\TyphonHomography`.
2. Before starting DREAM3D-NX from that environment's prompt, set two
   environment variables. `PYTHONPATH` is the folder that holds
   `TyphonHomography`:

   ```
   set PYTHONPATH=C:\dream3d_plugins
   set SIMPLNX_PYTHON_PLUGINS=TyphonHomography
   dream3dnx.exe
   ```

3. Search the filter list for **Apply Homography (Typhon)**.

The filter needs only numpy, which DREAM3D-NX's Python has. It uses OpenCV
when the environment has it, which is faster.

## In a pipeline

1. Read the camera's raw pictures into an Image Geometry, one picture per
   Z slice. An image-stack reader does this.
2. Run **Apply Homography (Typhon)** with:
   - the build's JSON for that camera (`homography/index.csv` says which
     file each run used);
   - the Image Geometry and its cell array;
   - **Pixel Size (mm)**: 0 keeps the picture's own pixel size at its
     centre;
   - **Nearest Neighbour** for labels and masks.
3. The new geometry, **Corrected Image** by default, is in mm:
   - X runs right and Y runs down;
   - (0, 0) is the centre of the calibration grid's top-left dot;
   - Z keeps the input's origin and spacing.

The filter refuses pictures whose size is not the one the file was made
for.

## Check it from Python

```python
import sys, simplnx as nx
sys.path.insert(0, r"C:\dream3d_plugins")
from TyphonHomography.ApplyHomography import ApplyHomography
result = nx.PyFilter(ApplyHomography()).execute2(
    data_structure,
    homography_file=r"D:\builds\B042\run1\homography\cam1_homography.json",
    input_image_geometry_path=nx.DataPath("Raw"),
    input_array_path=nx.DataPath("Raw/Cell Data/Image"),
    pixel_size_mm=0.0, nearest_neighbour=False,
    output_image_geometry_path=nx.DataPath("Corrected Image"),
    cell_data_name="Cell Data", output_array_name="Corrected")
```

This was tested with `dream3dnx` 26.03.23 (conda channel
`bluequartzsoftware`).
