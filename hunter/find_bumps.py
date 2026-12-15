"""Find sharp seafloor bumps that are NOT near any known wreck.

Usage:
    python -m hunter.find_bumps DEPTH_FILE WRECK_FILE [MORE_WRECK_FILES ...]

DEPTH_FILE  a seafloor depth grid: .bag (NOAA survey) or .tif (BlueTopo / DEM).
            Values must be elevation: underwater = negative numbers (NOAA's are).
WRECK_FILE  known wrecks / obstructions from ENC Direct (.shp, .gpkg, .geojson, .kml).

Writes into the "results" folder:
    mystery_bumps.png  a shaded seafloor picture with the bumps circled
    mystery_bumps.csv  top bumps with latitude / longitude (opens in QGIS)
"""
import argparse
import sys
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use("Agg")  # save pictures without opening a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.errors import WindowError
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds
from scipy import ndimage

from hunter.depth_io import open_depth, read_depth


def load_depth(path, box=None):
    """Read the depth grid, or only the part inside box = (west, south, east, north) in lon/lat.
    Returns (elevation array with NaN for no-data, raster info)."""
    with open_depth(path) as src:
        if src.crs is None:
            sys.exit(f"{path} has no map location info (CRS). Try a different file.")
        window = None
        if box:
            bounds = transform_bounds("EPSG:4326", src.crs, *box)
            full = Window(0, 0, src.width, src.height)
            try:
                window = from_bounds(*bounds, src.transform).round_offsets().round_lengths().intersection(full)
            except WindowError:
                sys.exit(f"The --box {box} does not overlap {path}.")
        elev = read_depth(src, window=window).astype("float32").filled(np.nan)
        transform = src.window_transform(window) if window is not None else src.transform
        info = {"transform": transform, "crs": src.crs, "res": src.res}
    if np.all(np.isnan(elev)):
        sys.exit(f"{path} has no depth values in it.")
    if np.nanmedian(elev) > 0:
        print("WARNING: most values are positive. This script expects underwater = negative.")
    return elev, info


def pixel_size_m(info, elev):
    """How many meters wide one grid square is."""
    size = abs(info["res"][0])
    if info["crs"].is_geographic:  # grid is in degrees, not meters
        rows = np.where(~np.isnan(elev).all(axis=1))[0]
        lat = (info["transform"] * (0, rows.mean()))[1]
        size *= 111_320 * np.cos(np.radians(lat))
    return size


def near_edge(elev, px_m, buffer_m):
    """True for squares within buffer_m of no-data or the grid's outer border (sonar is noisiest there)."""
    has_data = np.pad(~np.isnan(elev), 1, constant_values=False)  # treat the outer border as no-data too
    return ndimage.distance_transform_edt(has_data)[1:-1, 1:-1] * px_m <= buffer_m


def footprint(height, elev, row, col, px_m, reach_m):
    """For the bump at row,col: length and width (m) measured halfway down from its peak, and on how many of
    its 4 sides the seafloor just outside drops clearly below it.
    Returns (inf, inf, 0) if it runs past reach_m in any direction: longer than anything we want."""
    r = int(reach_m / px_m) + 2
    win = np.s_[max(row - r, 0):row + r + 1, max(col - r, 0):col + r + 1]
    blobs, _ = ndimage.label(height[win] >= height[row, col] / 2)
    mask = blobs == blobs[row - win[0].start, col - win[1].start]
    rows, cols = np.nonzero(mask)
    if rows.min() == 0 or cols.min() == 0 or rows.max() == mask.shape[0] - 1 or cols.max() == mask.shape[1] - 1:
        return np.inf, np.inf, 0
    pts = np.c_[cols, rows] * px_m
    axes = np.linalg.eigh(np.cov(pts.T))[1] if len(pts) > 2 else np.eye(2)  # short, long directions
    sides = drop_sides(elev[win], mask, (row - win[0].start, col - win[1].start), height[row, col], px_m)
    return np.ptp(pts @ axes[:, 1]) + px_m, np.ptp(pts @ axes[:, 0]) + px_m, sides


def drop_sides(elev, mask, peak, h, px_m, ring_m=6):
    """Count the sides (north, east, south, west) where nearly all (90%) of the seafloor in a ring just outside
    the bump sits at least half the bump's height below its top (peak = its row, col in this window).
    A real object stands above everything around it; a piece of a ledge has high ground behind it,
    and its corners rise toward it too. Heights are measured from the area's overall tilt, so a boat
    lying on a slope isn't mistaken for a ledge."""
    skip = ndimage.binary_dilation(mask)  # the squares touching the bump are still halfway up its side
    yy, xx = np.nonzero(~skip & ~np.isnan(elev))
    a, b, c = np.linalg.lstsq(np.c_[yy, xx, np.ones(len(yy))], elev[yy, xx], rcond=None)[0]  # best flat tilted plane
    flat = elev - (a * np.arange(elev.shape[0])[:, None] + b * np.arange(elev.shape[1]) + c)
    ring = ndimage.binary_dilation(mask, iterations=1 + max(1, round(ring_m / px_m))) & ~skip & ~np.isnan(elev)
    rr, cc = np.nonzero(ring)
    my, mx = np.argwhere(mask).mean(axis=0)
    side = ((np.degrees(np.arctan2(my - rr, cc - mx)) + 45) // 90).astype(int) % 4  # 0 E, 1 N, 2 W, 3 S
    lower = flat[rr, cc] <= flat[peak] - h / 2
    return int(sum(lower[side == s].mean() >= 0.9 for s in range(4) if (side == s).any()))  # 0.75 lets ledge "thumbs" in


def merge_close(df, px_m, dist_m):
    """Of hits closer than dist_m to each other (twin peaks of one object), keep only the tallest."""
    df = df.sort_values("bump_height_m", ascending=False)
    pts = df[["row", "col"]].to_numpy(float) * px_m
    kept = []
    for i, p in enumerate(pts):
        if all(np.hypot(*(p - pts[j])) > dist_m for j in kept):
            kept.append(i)
    return df.iloc[kept]


def find_bumps(elev, px_m, window_m, min_height_m, edge_buffer_m=5, max_length_m=60, max_width_m=25,
               min_drop_sides=3, merge_dist_m=25, min_length_m=6):
    """Spot things that stick up and are narrower than window_m (a 'top-hat' filter). Then drop any whose
    half-height footprint is longer than max_length_m or wider than max_width_m, any shorter than
    min_length_m (1-2 square spikes), and any that stand clearly above fewer than min_drop_sides of
    their 4 sides (ledges); merge hits within merge_dist_m. None or 0 turns a check off."""
    window = max(3, int(round(window_m / px_m)) | 1)  # odd number of pixels
    filled = np.where(np.isnan(elev), np.nanmax(elev), elev)
    height = ndimage.white_tophat(filled, size=window)  # how far each spot rises above its surroundings
    height[np.isnan(elev)] = 0
    if edge_buffer_m > 0:
        height[near_edge(elev, px_m, edge_buffer_m)] = 0

    blobs, count = ndimage.label(height >= min_height_m)
    if count == 0:
        return pd.DataFrame(columns=["row", "col", "bump_height_m", "depth_m", "length_m", "width_m", "drop_sides"])
    ids = np.arange(1, count + 1)
    tops = ndimage.maximum_position(height, blobs, ids)
    sizes = np.bincount(blobs.ravel())[1:]  # pixels in each bump
    df = pd.DataFrame(tops, columns=["row", "col"])
    df["bump_height_m"] = [height[r, c] for r, c in tops]
    df["depth_m"] = [-elev[r, c] for r, c in tops]
    df = df[sizes >= 2].reset_index(drop=True)  # a single pixel is usually just noise
    reach = max(max_length_m or 0, max_width_m or 0, window_m)
    shapes = [footprint(height, elev, r, c, px_m, reach) for r, c in zip(df["row"], df["col"])]
    df["length_m"] = [s[0] for s in shapes]
    df["width_m"] = [s[1] for s in shapes]
    df["drop_sides"] = [s[2] for s in shapes]
    size_ok = np.ones(len(df), bool)
    if max_length_m:
        size_ok &= df["length_m"] <= max_length_m
    if max_width_m:
        size_ok &= df["width_m"] <= max_width_m
    long_ok = (np.maximum(df["length_m"], df["width_m"]) >= min_length_m).to_numpy() if min_length_m \
        else np.ones(len(df), bool)
    sides_ok = (df["drop_sides"] >= min_drop_sides).to_numpy() if min_drop_sides else np.ones(len(df), bool)
    out = df[size_ok & long_ok & sides_ok]
    if merge_dist_m:
        out = merge_close(out, px_m, merge_dist_m)
    out = out.reset_index(drop=True)
    out.attrs.update(too_big=int((~size_ok).sum()), too_small=int((size_ok & ~long_ok).sum()),
                     ledges=int((size_ok & long_ok & ~sides_ok).sum()),
                     merged=int((size_ok & long_ok & sides_ok).sum()) - len(out))
    return out


def load_wrecks(paths, crs):
    frames = [gpd.read_file(p) for p in paths]
    frames = [f.set_crs("EPSG:4326") if f.crs is None else f for f in frames if not f.empty]
    if not frames:
        return gpd.GeoDataFrame(geometry=[], crs=crs)
    return pd.concat([f.to_crs(crs)[["geometry"]] for f in frames], ignore_index=True)


def add_wreck_distance(bumps, info, wreck_paths):
    """Give each bump its lat/lon and the distance (meters) to the nearest known wreck."""
    xs, ys = rasterio.transform.xy(info["transform"], bumps["row"], bumps["col"])
    pts = gpd.GeoDataFrame(bumps, geometry=gpd.points_from_xy(xs, ys), crs=info["crs"])
    meters_crs = pts.to_crs("EPSG:4326").estimate_utm_crs()
    pts = pts.to_crs(meters_crs)
    wrecks = load_wrecks(wreck_paths, meters_crs)
    if wrecks.empty:
        print("NOTE: no known wrecks found in the wreck file(s). Every bump counts as a mystery.")
        pts["dist_to_known_m"] = np.inf
    else:
        pts["dist_to_known_m"] = pts.distance(wrecks.geometry.union_all())
    lonlat = pts.to_crs("EPSG:4326").geometry
    pts["lon"], pts["lat"] = lonlat.x, lonlat.y
    return pts, wrecks


def hillshade(elev, px_m):
    """Fake sunlight from the northwest so bumps cast shadows and are easy to see."""
    dy, dx = np.gradient(np.nan_to_num(elev, nan=np.nanmean(elev)), px_m)
    slope = np.pi / 2 - np.arctan(np.hypot(dx, dy))
    aspect = np.arctan2(-dx, dy)
    az, alt = np.radians(315), np.radians(45)
    shade = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
    return np.where(np.isnan(elev), np.nan, shade)


def save_picture(elev, px_m, info, top, wrecks, out_png):
    fig, ax = plt.subplots(figsize=(10, 10))
    ax.imshow(hillshade(elev, px_m), cmap="gray")
    if not wrecks.empty:
        inv = ~info["transform"]
        w = wrecks.to_crs(info["crs"]).geometry.centroid
        cols, rows = inv * (w.x.to_numpy(), w.y.to_numpy())
        ax.scatter(cols, rows, marker="x", c="red", s=40, label="known wreck / obstruction")
    ax.scatter(top["col"], top["row"], facecolors="none", edgecolors="yellow", s=250, linewidths=2,
               label="mystery bump")
    for _, b in top.iterrows():
        ax.annotate(str(b["rank"]), (b["col"], b["row"]), color="yellow", fontsize=12,
                    xytext=(8, 8), textcoords="offset points")
    ax.set_xlim(0, elev.shape[1])
    ax.set_ylim(elev.shape[0], 0)
    ax.set_axis_off()
    ax.legend(loc="lower right")
    ax.set_title("Mystery bumps (yellow) vs. known wrecks (red)")
    fig.savefig(out_png, dpi=150, bbox_inches="tight")
    plt.close(fig)


def run(depth_path, wreck_paths, out_dir="results", min_distance_m=100, window_m=60,
        min_height_m=1.0, top_n=10, box=None, edge_buffer_m=5, max_length_m=60, max_width_m=25,
        min_drop_sides=3, merge_dist_m=25, min_length_m=6):
    elev, info = load_depth(depth_path, box)
    px_m = pixel_size_m(info, elev)
    print(f"Loaded {elev.shape[1]} x {elev.shape[0]} grid, each square ~{px_m:.1f} m wide.")
    if px_m > 10:
        print("WARNING: squares wider than 10 m are too blurry to see most shipwrecks.")

    bumps = find_bumps(elev, px_m, window_m, min_height_m, edge_buffer_m, max_length_m, max_width_m,
                       min_drop_sides, merge_dist_m, min_length_m)
    print(f"Found {len(bumps)} bumps at least {min_height_m} m tall "
          f"(ignoring anything within {edge_buffer_m} m of an empty edge).")
    if bumps.attrs.get("too_big"):
        print(f"Threw out {bumps.attrs['too_big']} more that were longer than {max_length_m} m "
              f"or wider than {max_width_m} m halfway down (sand ridges, ledges).")
    if bumps.attrs.get("too_small"):
        print(f"Threw out {bumps.attrs['too_small']} more that were shorter than {min_length_m} m "
              f"(1-2 square spikes, usually sonar noise).")
    if bumps.attrs.get("ledges"):
        print(f"Threw out {bumps.attrs['ledges']} more that stood clearly above fewer than {min_drop_sides} "
              f"of their 4 sides (stair-step ledges).")
    if bumps.attrs.get("merged"):
        print(f"Merged away {bumps.attrs['merged']} twin peaks within {merge_dist_m} m of a taller hit.")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if bumps.empty:
        print("Nothing to save. Try a smaller --min-height.")
        return bumps

    pts, wrecks = add_wreck_distance(bumps, info, wreck_paths)
    mystery = pts[pts["dist_to_known_m"] >= min_distance_m]
    top = mystery.nlargest(top_n, "bump_height_m").reset_index(drop=True)
    top.insert(0, "rank", range(1, len(top) + 1))
    cols = ["rank", "lat", "lon", "bump_height_m", "depth_m", "length_m", "width_m", "drop_sides", "dist_to_known_m"]
    top[cols].round({"lat": 6, "lon": 6, "bump_height_m": 2, "depth_m": 1, "length_m": 0, "width_m": 0,
                     "dist_to_known_m": 0}) \
        .to_csv(out / "mystery_bumps.csv", index=False)
    save_picture(elev, px_m, info, top, wrecks, out / "mystery_bumps.png")
    print(f"{len(mystery)} bumps are {min_distance_m}+ m from any known wreck. "
          f"Saved the top {len(top)} to {out / 'mystery_bumps.csv'} and {out / 'mystery_bumps.png'}")
    return top[cols]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("depth_file")
    p.add_argument("wreck_files", nargs="+")
    p.add_argument("--min-distance", type=float, default=100, help="meters from known wrecks (default 100)")
    p.add_argument("--min-height", type=float, default=1.0, help="how tall a bump must be, meters (default 1)")
    p.add_argument("--window", type=float, default=60,
                   help="search window: only things narrower than this count as sticking up, meters (default 60)")
    p.add_argument("--max-length", type=float, default=60,
                   help="skip bumps longer than this halfway down, meters (default 60, 0 = no limit)")
    p.add_argument("--max-width", type=float, default=25,
                   help="skip bumps wider than this halfway down, meters (default 25, 0 = no limit)")
    p.add_argument("--min-length", type=float, default=6,
                   help="skip bumps shorter than this halfway down (1-2 square spikes), meters (default 6, 0 = off)")
    p.add_argument("--min-drop-sides", type=int, default=3, choices=range(5), metavar="0-4",
                   help="skip bumps that don't stand clearly above at least this many of their 4 sides "
                        "(stair-step ledges), default 3, 0 = off")
    p.add_argument("--merge-dist", type=float, default=25,
                   help="merge hits closer than this, keeping the tallest, meters (default 25, 0 = off)")
    p.add_argument("--top", type=int, default=10, help="how many bumps to list (default 10)")
    p.add_argument("--out", default="results", help="output folder (default results)")
    p.add_argument("--box", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"),
                   help="only look inside this lon/lat box, e.g. --box -82.90 27.57 -82.85 27.62")
    p.add_argument("--edge-buffer", type=float, default=5,
                   help="ignore bumps this close to an empty edge, meters (default 5, 0 = off)")
    a = p.parse_args()
    for f in [a.depth_file, *a.wreck_files]:
        if not Path(f).exists():
            sys.exit(f"Can't find the file: {f}")
    if a.window <= 0 or min(a.max_length, a.max_width, a.merge_dist, a.min_length) < 0:
        sys.exit("--window must be above 0, and --max-length / --max-width / --min-length / --merge-dist "
                 "can't be negative (0 = off).")
    if a.box and not (a.box[0] < a.box[2] and a.box[1] < a.box[3]):
        sys.exit("--box must be WEST SOUTH EAST NORTH (west smaller than east, south smaller than north).")
    run(a.depth_file, a.wreck_files, a.out, a.min_distance, a.window, a.min_height, a.top, a.box,
        a.edge_buffer, a.max_length, a.max_width, a.min_drop_sides, a.merge_dist, a.min_length)
