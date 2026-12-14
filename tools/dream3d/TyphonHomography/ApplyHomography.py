"""
Apply Homography (Typhon) — a DREAM3D-NX Python filter.

Typhon saves the camera's RAW pictures and keeps the camera's homography
with the build: <build>/homography/<camera>_homography.json (written by
the "Basler homography" Typhon plugin, council_core/homography.py). Its
"Homography Matrix" maps a SAVED picture's pixel (x = column, y = row,
pixel centres at whole numbers) to millimetres on the target plane (X
right, Y down, 0 at the target's top-left dot).

This filter resamples an Image Geometry holding those pictures (one per Z
slice, e.g. a layer stack read with an image-stack reader) onto a new
Image Geometry in mm: square cells of "Pixel size" mm (0: the picture's own
pixel size at its centre), covering the whole picture, origin and spacing
in mm. Bilinear, or nearest for labels / masks. Every component and every
Z slice gets the same warp; Z spacing and origin are kept.

Self-contained: numpy only (OpenCV used when the environment has it), no
Council code, so it runs in DREAM3D-NX's own Python.
"""
from __future__ import annotations

import json
import math
from typing import List

import numpy as np
import simplnx as nx

try:                                    # faster when present; not required
    import cv2
except ImportError:                     # pragma: no cover
    cv2 = None

DIRECTION = 'image_pixels_to_world_mm'
#: Rows warped at a time without OpenCV (memory: rows x width x 8 bytes x 4).
CHUNK_ROWS = 256
MAX_CELLS = 400_000_000


def load_homography(path: str):
    """The JSON's picture matrix and the JSON itself; ValueError when it is
    not a pixels -> mm homography."""
    with open(path, 'r', encoding='utf-8') as handle:
        data = json.load(handle)
    H = np.asarray(data.get('Homography Matrix'), np.float64)
    if H.shape != (3, 3) or not np.isfinite(H).all() or \
            abs(np.linalg.det(H)) < 1e-14:
        raise ValueError('The file holds no valid "Homography Matrix".')
    if data.get('homography_direction', DIRECTION) != DIRECTION:
        raise ValueError('Expected a pixels-to-mm homography.')
    return H / H[2, 2], data


def mm_per_pixel(H, x: float, y: float) -> float:
    pts = np.array([[x, y, 1.0], [x + 1, y, 1.0], [x, y + 1, 1.0]]) @ H.T
    pts = pts[:, :2] / pts[:, 2:3]
    return float(0.5 * (np.hypot(*(pts[1] - pts[0])) +
                        np.hypot(*(pts[2] - pts[0]))))


def output_grid(H, width: int, height: int, pixel_mm: float, data=None):
    """(x0, y0, pixel, cols, rows): the first cell's CENTRE in mm, the cell
    size, and the grid's size, covering the whole picture (the target with
    half its size around it when part of the picture is past the
    horizon)."""
    corners = np.array([[0, 0, 1], [width - 1, 0, 1],
                        [width - 1, height - 1, 1], [0, height - 1, 1]],
                       np.float64) @ H.T
    if (corners[:, 2] > 0).all() and \
            (corners[:, 2] / corners[:, 2].max() >= 1e-3).all():
        pts = corners[:, :2] / corners[:, 2:3]
        x0, y0 = pts.min(0)
        x1, y1 = pts.max(0)
    else:
        w = float((data or {}).get('grid_width_mm') or 0)
        h = float((data or {}).get('grid_height_mm') or 0)
        if not (w > 0 and h > 0):
            raise ValueError('Part of the picture lies beyond the horizon '
                             'and the file gives no target size.')
        x0, y0, x1, y1 = -0.5 * w, -0.5 * h, 1.5 * w, 1.5 * h
    px = float(pixel_mm) if pixel_mm and pixel_mm > 0 else \
        mm_per_pixel(H, width / 2.0, height / 2.0)
    cols = int(math.floor((x1 - x0) / px)) + 1
    rows = int(math.floor((y1 - y0) / px)) + 1
    return float(x0), float(y0), px, cols, rows


def warp_plane(plane, H, grid, nearest: bool):
    """One 2-D plane (rows x cols of the picture) onto `grid`."""
    x0, y0, px, cols, rows = grid
    A = np.array([[1 / px, 0, -x0 / px], [0, 1 / px, -y0 / px], [0, 0, 1]])
    M = A @ H                           # picture pixel -> output cell
    if cv2 is not None and plane.dtype in (np.uint8, np.uint16, np.int16,
                                           np.float32, np.float64):
        flag = cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR
        return cv2.warpPerspective(np.ascontiguousarray(plane), M,
                                   (cols, rows), flags=flag,
                                   borderMode=cv2.BORDER_CONSTANT,
                                   borderValue=0)
    inv = np.linalg.inv(M)
    out = np.zeros((rows, cols), plane.dtype)
    h, w = plane.shape
    xs = np.arange(cols, dtype=np.float64)
    src = plane.astype(np.float64)
    for r0 in range(0, rows, CHUNK_ROWS):
        r = np.arange(r0, min(rows, r0 + CHUNK_ROWS), dtype=np.float64)
        gx, gy = np.meshgrid(xs, r)
        d = inv[2, 0] * gx + inv[2, 1] * gy + inv[2, 2]
        sx = (inv[0, 0] * gx + inv[0, 1] * gy + inv[0, 2]) / d
        sy = (inv[1, 0] * gx + inv[1, 1] * gy + inv[1, 2]) / d
        if nearest:
            ix, iy = np.rint(sx).astype(np.int64), np.rint(sy).astype(np.int64)
            ok = (ix >= 0) & (iy >= 0) & (ix < w) & (iy < h) & (d > 0)
            vals = np.zeros(ix.shape, np.float64)
            vals[ok] = src[iy[ok], ix[ok]]
        else:
            ix, iy = np.floor(sx).astype(np.int64), np.floor(sy).astype(np.int64)
            fx, fy = sx - ix, sy - iy
            ok = (ix >= 0) & (iy >= 0) & (ix < w - 1) & (iy < h - 1) & (d > 0)
            vals = np.zeros(ix.shape, np.float64)
            a, b = ix[ok], iy[ok]
            u, v = fx[ok], fy[ok]
            vals[ok] = (src[b, a] * (1 - u) * (1 - v) + src[b, a + 1] * u *
                        (1 - v) + src[b + 1, a] * (1 - u) * v +
                        src[b + 1, a + 1] * u * v)
        if np.issubdtype(plane.dtype, np.integer):
            info = np.iinfo(plane.dtype)
            vals = np.clip(np.rint(vals), info.min, info.max)
        out[r0:r0 + len(r)] = vals.astype(plane.dtype)
    return out


class ApplyHomography:
    HOMOGRAPHY_FILE_KEY = 'homography_file'
    INPUT_GEOMETRY_KEY = 'input_image_geometry_path'
    INPUT_ARRAY_KEY = 'input_array_path'
    PIXEL_SIZE_KEY = 'pixel_size_mm'
    NEAREST_KEY = 'nearest_neighbour'
    OUTPUT_GEOMETRY_KEY = 'output_image_geometry_path'
    CELL_DATA_NAME_KEY = 'cell_data_name'
    OUTPUT_ARRAY_NAME_KEY = 'output_array_name'

    def uuid(self) -> nx.Uuid:
        return nx.Uuid('8c6f2a41-3d5e-4b7a-9e10-2f4c8d6b1a73')

    def human_name(self) -> str:
        return 'Apply Homography (Typhon)'

    def class_name(self) -> str:
        return 'ApplyHomography'

    def name(self) -> str:
        return 'ApplyHomography'

    def default_tags(self) -> List[str]:
        return ['python', 'Typhon', 'homography', 'perspective', 'warp',
                'image']

    def clone(self):
        return ApplyHomography()

    def parameters(self) -> nx.Parameters:
        params = nx.Parameters()
        params.insert(params.Separator('Input Parameters'))
        params.insert(nx.FileSystemPathParameter(
            ApplyHomography.HOMOGRAPHY_FILE_KEY, 'Homography File (.json)',
            "The build's <camera>_homography.json from Typhon (its "
            "homography/index.csv says which run used which file).", '',
            {'.json'}, nx.FileSystemPathParameter.PathType.InputFile))
        params.insert(nx.Float64Parameter(
            ApplyHomography.PIXEL_SIZE_KEY, 'Pixel Size (mm)',
            "The corrected cells' size in mm; 0 uses the picture's own "
            "pixel size at its centre.", 0.0))
        params.insert(nx.BoolParameter(
            ApplyHomography.NEAREST_KEY, 'Nearest Neighbour',
            'Nearest-neighbour sampling (for labels and masks); off is '
            'bilinear.', False))
        params.insert(params.Separator('Input Data'))
        params.insert(nx.GeometrySelectionParameter(
            ApplyHomography.INPUT_GEOMETRY_KEY, 'Input Image Geometry',
            'The raw camera pictures (one per Z slice).', nx.DataPath(),
            {nx.IGeometry.Type.Image}))
        params.insert(nx.ArraySelectionParameter(
            ApplyHomography.INPUT_ARRAY_KEY, 'Input Cell Array',
            "The pictures' cell data to correct.", nx.DataPath(),
            nx.get_all_data_types()))
        params.insert(params.Separator('Output Data'))
        params.insert(nx.DataGroupCreationParameter(
            ApplyHomography.OUTPUT_GEOMETRY_KEY, 'Output Image Geometry',
            'The corrected geometry, in mm.',
            nx.DataPath('Corrected Image')))
        params.insert(nx.DataObjectNameParameter(
            ApplyHomography.CELL_DATA_NAME_KEY, 'Cell Data Name',
            "The output geometry's cell attribute matrix.", 'Cell Data'))
        params.insert(nx.DataObjectNameParameter(
            ApplyHomography.OUTPUT_ARRAY_NAME_KEY, 'Output Array Name',
            'The corrected array.', 'Corrected'))
        return params

    def parameters_version(self) -> int:
        return 1

    # ------------------------------------------------------------------
    def _plan(self, data_structure, args):
        """(H, data, grid, input geometry, input array) or an nx.Error."""
        path = str(args[ApplyHomography.HOMOGRAPHY_FILE_KEY])
        try:
            H, data = load_homography(path)
        except (OSError, ValueError) as exc:
            return nx.Error(-9301, f'Homography file: {exc}')
        geom = data_structure[args[ApplyHomography.INPUT_GEOMETRY_KEY]]
        array = data_structure[args[ApplyHomography.INPUT_ARRAY_KEY]]
        nx_, ny, nz = (int(v) for v in geom.dimensions)
        tdims = list(array.tdims)
        if tdims != [nz, ny, nx_]:
            return nx.Error(-9302, f'The input array ({tdims}) is not the '
                                   f"geometry's cell data ({[nz, ny, nx_]}).")
        want = (data.get('image_width'), data.get('image_height'))
        if all(want) and (int(want[0]), int(want[1])) != (nx_, ny):
            return nx.Error(
                -9303, f'The pictures are {nx_} x {ny} but this homography '
                       f'was made for {want[0]} x {want[1]}: use the file '
                       f'the run wrote (homography/index.csv).')
        try:
            grid = output_grid(H, nx_, ny,
                               float(args[ApplyHomography.PIXEL_SIZE_KEY]),
                               data)
        except ValueError as exc:
            return nx.Error(-9304, str(exc))
        if grid[3] * grid[4] * nz > MAX_CELLS:
            return nx.Error(-9305, f'The corrected geometry would be '
                                   f'{grid[3]} x {grid[4]} x {nz} cells: '
                                   f'choose a larger pixel size.')
        return H, data, grid, geom, array

    def preflight_impl(self, data_structure: nx.DataStructure, args: dict,
                       message_handler: nx.IFilter.MessageHandler,
                       should_cancel: nx.AtomicBoolProxy
                       ) -> nx.IFilter.PreflightResult:
        planned = self._plan(data_structure, args)
        if isinstance(planned, nx.Error):
            return nx.IFilter.PreflightResult(errors=[planned])
        H, data, grid, geom, array = planned
        x0, y0, px, cols, rows = grid
        nz = int(geom.dimensions[2])
        out_geom = args[ApplyHomography.OUTPUT_GEOMETRY_KEY]
        cell = args[ApplyHomography.CELL_DATA_NAME_KEY]
        name = args[ApplyHomography.OUTPUT_ARRAY_NAME_KEY]
        z_origin = float(geom.origin[2])
        z_spacing = float(geom.spacing[2])
        actions = nx.OutputActions()
        # the origin is the first cell's corner: its centre less half a cell
        actions.append_action(nx.CreateImageGeometryAction(
            out_geom, [cols, rows, nz], [x0 - px / 2, y0 - px / 2, z_origin],
            [px, px, z_spacing], cell))
        actions.append_action(nx.CreateArrayAction(
            array.data_type, [nz, rows, cols], list(array.cdims),
            out_geom.create_child_path(cell).create_child_path(name)))
        values = [nx.IFilter.PreflightValue('Corrected size (cells)',
                                            f'{cols} x {rows} x {nz}'),
                  nx.IFilter.PreflightValue('Pixel size (mm)', f'{px:.6g}'),
                  nx.IFilter.PreflightValue(
                      'Origin (mm)', f'{x0 - px / 2:.6g}, {y0 - px / 2:.6g}'),
                  nx.IFilter.PreflightValue(
                      'Fit error (mm rms)', str(data.get('rms_error_mm')))]
        return nx.IFilter.PreflightResult(output_actions=actions,
                                          preflight_values=values)

    def execute_impl(self, data_structure: nx.DataStructure, args: dict,
                     message_handler: nx.IFilter.MessageHandler,
                     should_cancel: nx.AtomicBoolProxy
                     ) -> nx.IFilter.ExecuteResult:
        planned = self._plan(data_structure, args)
        if isinstance(planned, nx.Error):
            return nx.Result(errors=[planned])
        H, _data, grid, _geom, array = planned
        out_geom = args[ApplyHomography.OUTPUT_GEOMETRY_KEY]
        cell = args[ApplyHomography.CELL_DATA_NAME_KEY]
        name = args[ApplyHomography.OUTPUT_ARRAY_NAME_KEY]
        nearest = bool(args[ApplyHomography.NEAREST_KEY])
        src = array.npview()
        dst = data_structure[out_geom.create_child_path(cell)
                             .create_child_path(name)].npview()
        nz = src.shape[0]
        comps = src.shape[3] if src.ndim == 4 else 1
        for z in range(nz):
            if should_cancel:
                return nx.Result()
            for c in range(comps):
                plane = src[z, :, :, c] if src.ndim == 4 else src[z]
                fixed = warp_plane(np.ascontiguousarray(plane), H, grid,
                                   nearest)
                if dst.ndim == 4:
                    dst[z, :, :, c] = fixed
                else:
                    dst[z] = fixed
            message_handler(nx.IFilter.Message(
                nx.IFilter.Message.Type.Info,
                f'Corrected slice {z + 1} of {nz}'))
        return nx.Result()
