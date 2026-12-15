"""Open depth maps the same way everywhere.

Regular grids (GeoTIFF, single-resolution BAG) open as-is. A variable-resolution (VR) BAG is a patchwork
of small grids with different square sizes; GDAL shows only a blurry overview of it unless asked to
resample. We resample it to 2 m squares, keeping the SHALLOWEST reading in each box so the top of a
wreck isn't averaged flat into the sand. Where two patches meet, a box can land between their readings and
come out empty: read_depth fills those thin 1-2 square seams (never the map's real outer edge).

GeoTIFF depth maps, including 1 m coastal topobathy LiDAR (airplane laser maps of beaches, inlets and passes),
get the same thin-seam fill (LiDAR has small dropouts between flight lines). If the map has seafloor in it
(negative elevations), everything above 0 m is land or drying sand and is masked out, so dunes, docks and
buildings are never hunted. Maps in feet are refused: re-download them in meters.

LiDAR tiles straight from NOAA's storage are often laid out in degrees (lat/lon), not meters. open_depth shows
those through a "warped" window in UTM meters (1 m squares, on the file's own datum so nothing shifts), keeping
the HIGHEST reading per square (LiDAR is positive up, so that is the shallowest, like VR BAGs). Only the part a
script asks for gets converted; a big degree map must be hunted with --box so it never loads whole.
"""
from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio
from pyproj import CRS
from pyproj.crs import ProjectedCRS
from pyproj.crs.coordinate_operation import UTMConversion
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform
from rasterio.windows import Window, WindowError

VR_RES_M = 2
DEGREE_RES_M = 1
DEGREE_MAX_CELLS = 16_000_000  # a degree map bigger than this needs --box (seam fill peaks near 0.5 GB here)


def is_vr(tags):
    """GDAL 3.12 marks a VR BAG with MIN_RESOLUTION_X (seen on H13351); older docs name HAS_SUPERGRIDS=TRUE."""
    return "MIN_RESOLUTION_X" in tags or tags.get("HAS_SUPERGRIDS", "").upper() == "TRUE"


def vr_options(median_value, res_m=VR_RES_M):
    """GDAL open options for a VR BAG. Elevations are negative underwater (shallowest = biggest value);
    if a file stores positive depths instead, the shallowest is the smallest value."""
    keep = "MAX" if median_value < 0 else "MIN"
    return dict(MODE="RESAMPLED_GRID", RESX=f"{res_m:g}", RESY=f"{res_m:g}", VALUE_POPULATION=keep)


def depth_open_options(path, res_m=VR_RES_M):
    """{} for regular depth files; VR resampling options for a BAG that has VR supergrids.
    Asking for squares finer than the file's finest real detail just makes empty holes, so that is capped."""
    if Path(path).suffix.lower() != ".bag":
        return {}
    with rasterio.open(path) as src:
        tags = src.tags()
        if not is_vr(tags):
            return {}
        overview = src.read(1, masked=True)  # the blurry low-res grid: enough to tell negative from positive
    if overview.count() == 0:
        raise ValueError(f"{path} has no depth values in its overview grid.")
    finest = float(tags.get("MIN_RESOLUTION_X", 0))
    if res_m < finest * 0.99:
        print(f"{Path(path).name}: its finest real squares are {finest:.2f} m, so using that instead of {res_m:g} m.")
        res_m = finest
    return vr_options(float(np.ma.median(overview)), res_m)


class MetersView(WarpedVRT):
    """A degree GeoTIFF seen in UTM meters. Closing it closes the file underneath too."""
    def close(self):
        super().close()
        self.src_dataset.close()


def utm_crs(src):
    """The UTM zone over the middle of a degree map, built on the map's own datum (so no shift)."""
    b = src.bounds
    lon, lat = (b.left + b.right) / 2, (b.bottom + b.top) / 2
    zone = UTMConversion(int((lon + 180) // 6) % 60 + 1, "N" if lat >= 0 else "S")
    return rasterio.crs.CRS.from_wkt(ProjectedCRS(zone, geodetic_crs=CRS(src.crs.to_wkt()).geodetic_crs).to_wkt())


def open_depth(path, res_m=VR_RES_M):
    """rasterio.open for a depth map, with VR BAGs resampled to res_m squares (default 2 m) and degree GeoTIFFs
    shown in UTM meters (DEGREE_RES_M squares)."""
    src = rasterio.open(path, **depth_open_options(path, res_m))
    if src.driver != "GTiff" or src.crs is None or not src.crs.is_geographic:
        return src
    try:
        crs = utm_crs(src)
        t, w, h = calculate_default_transform(src.crs, crs, src.width, src.height, *src.bounds,
                                              resolution=DEGREE_RES_M)
        # no "empty" value in the file: NaN keeps the warped corners empty instead of 0 m.
        # shortcut: whole-number maps with no empty value still get 0 m corners; none seen in NOAA LiDAR so far.
        empty = np.nan if src.nodata is None and np.dtype(src.dtypes[0]).kind == "f" else src.nodata
        return MetersView(src, crs=crs, transform=t, width=w, height=h, resampling=Resampling.max, nodata=empty)
    except Exception:
        src.close()
        raise


def read_padded(src, indexes, win):
    """A boundless read for a MetersView (which can't read past its edge): the part inside, the rest empty."""
    win = win.round_offsets().round_lengths()
    shape = ((len(indexes),) if isinstance(indexes, (list, tuple)) else ()) + (win.height, win.width)
    out = np.ma.masked_all(shape, "float32")
    try:
        inside = win.intersection(Window(0, 0, src.width, src.height))
    except WindowError:
        return out
    r, c = inside.row_off - win.row_off, inside.col_off - win.col_off
    out[..., r:r + inside.height, c:c + inside.width] = src.read(indexes, window=inside, masked=True)
    return out


def _shift(v, k, axis):
    """v moved k squares along axis (k > 0 toward higher index), with NaN where nothing moved in."""
    out = np.full_like(v, np.nan)
    src, dst = [slice(None)] * 2, [slice(None)] * 2
    src[axis], dst[axis] = (slice(None, -k), slice(k, None)) if k > 0 else (slice(-k, None), slice(None, k))
    out[tuple(dst)] = v[tuple(src)]
    return out


def fill_seams(a, max_gap=2):
    """Fill empty cracks at most max_gap squares wide that have real readings on BOTH sides (left+right or
    up+down), with the average of those two readings. Wider holes and the outer edge stay empty, so the
    hunter's edge buffer still works there. A second pass fills the square where two seams cross."""
    v = np.ma.filled(np.ma.asarray(a, dtype="float32"), np.nan)
    for _ in range(2):
        hole = np.isnan(v)
        if not hole.any():
            break
        guess = np.full_like(v, np.nan)
        for axis in (0, 1):
            sides = []
            for sign in (1, -1):
                val, dist = np.full_like(v, np.nan), np.full(v.shape, max_gap + 1, dtype=np.int8)
                for k in range(max_gap, 0, -1):  # nearest real reading within max_gap squares on this side
                    s = _shift(v, sign * k, axis)
                    found = ~np.isnan(s)
                    val, dist = np.where(found, s, val), np.where(found, np.int8(k), dist)
                sides.append((val, dist))
            (v1, d1), (v2, d2) = sides
            ok = np.isnan(guess) & (d1 + d2 - 1 <= max_gap)  # the whole crack is at most max_gap wide
            guess = np.where(ok, (v1 + v2) / 2, guess)
        v = np.where(hole & ~np.isnan(guess), guess, v)
    return np.ma.masked_invalid(v)


@lru_cache(maxsize=32)
def has_seafloor(path):
    """True if a depth map's overview holds any negative (underwater) elevation. Cached: one small read per file."""
    with rasterio.open(path) as s:
        a = s.read(1, masked=True, out_shape=(max(1, s.height // 16), max(1, s.width // 16)))
    return bool((a < 0).any())


def read_depth(src, indexes=1, **kw):
    """src.read(..., masked=True) for a DEPTH map (never a sonar picture): thin seams filled in resampled VR BAGs
    and GeoTIFFs, and land (above 0 m) masked in GeoTIFFs that have seafloor. Regular BAGs come back untouched."""
    base = src.src_dataset if isinstance(src, MetersView) else src
    if base is not src and kw.get("window") is None and src.width * src.height > DEGREE_MAX_CELLS:
        raise ValueError(f"{base.name} is a big map in degrees ({src.width} x {src.height} squares of "
                         f"{DEGREE_RES_M} m). Hunt a piece of it with --box WEST SOUTH EAST NORTH so it fits in memory.")
    if base is not src and kw.pop("boundless", False):
        data = read_padded(src, indexes, kw["window"])
    else:
        data = src.read(indexes, masked=True, **kw)
    vr = src.options.get("MODE") == "RESAMPLED_GRID"  # a resampled VR map loses its VR tags; its open options stay
    if base.driver == "GTiff":
        if src.crs is not None and "foot" in (src.crs.linear_units or "").lower():
            raise ValueError(f"{src.name} is in feet. Download it again in meters (UTM, meters up and across).")
        if has_seafloor(base.name):
            data = np.ma.masked_greater(data, 0)  # land, docks and drying sand bars
    elif not vr:
        return data
    return fill_seams(data) if data.ndim == 2 else np.ma.stack([fill_seams(band) for band in data])
