"""Make a close-up picture of one or more spots: depth map (left) and side-scan sonar (right).

Usage examples:
    python -m hunter.inspect_bump DEPTH_FILE --at 27.538056 -82.869908
    python -m hunter.inspect_bump DEPTH_FILE --csv results/mystery_bumps.csv --rank 3
    python -m hunter.inspect_bump DEPTH_FILE --sidescan SIDESCAN.tiff --at 27.538056 -82.869908 \
        --compare 27.538082 -82.869977 --compare-name "DtoN1 (known wreck)"

DEPTH_FILE  the seafloor depth grid (.bag or .tif), the same file you gave find_bumps.py.
--sidescan  optional sonar picture (.tif/.tiff) covering the same spot: a side-scan mosaic
            (TIFF folder) or a multibeam backscatter picture (MBAB folder).
--at / --csv + --rank   the spot to look at (pick one way).
--compare   optional second spot (like a known wreck) shown underneath, for comparison.

Saves results/inspect_<name>.png (or the --out file you choose).
"""
import argparse
import re
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # save pictures without opening a window
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform
from rasterio.windows import from_bounds
from scipy import ndimage

from hunter.depth_io import VR_RES_M, open_depth, read_depth
from hunter.find_bumps import hillshade


def crop(path, lat, lon, half_m, bands, outside_ok=False, res_m=VR_RES_M, depth=True):
    """Cut a square half_m meters each way around lat/lon. Returns (masked array, extent in map meters).
    A spot outside the file stops with a message, unless outside_ok (then it comes back all blank).
    res_m only changes VR depth maps; regular files and sonar pictures keep their own squares."""
    with open_depth(path, res_m) as src:  # sonar pictures are plain TIFFs, so they open as-is
        if src.crs is None or src.crs.is_geographic:
            sys.exit(f"{path} must use a map system in meters (like UTM). BAG and BlueTopo files do.")
        x, y = transform("EPSG:4326", src.crs, [lon], [lat])
        x, y = x[0], y[0]
        b = src.bounds
        if not outside_ok and not (b.left <= x <= b.right and b.bottom <= y <= b.top):
            sys.exit(f"{lat}, {lon} is outside {Path(path).name}. (Latitude goes first, then longitude.)")
        win = from_bounds(x - half_m, y - half_m, x + half_m, y + half_m, src.transform)
        data = (read_depth(src, bands, window=win, boundless=True) if depth  # sonar pictures are read as-is
                else src.read(bands, window=win, boundless=True, masked=True))
        px = abs(src.res[0])
    return data, (x - half_m, x + half_m, y - half_m, y + half_m), px


def measure(elev, px):
    """Length, width and height of the tallest thing sticking up within 20 m of the middle (or None)."""
    filled = np.where(np.isnan(elev), np.nanmedian(elev), elev)
    rise = ndimage.white_tophat(filled, size=int(40 / px) | 1)
    rise[np.isnan(elev)] = 0
    blobs, n = ndimage.label(rise > 0.3)
    if n == 0:
        return None
    ids = np.arange(1, n + 1)
    cy, cx = np.array(elev.shape) / 2
    yy, xx = np.indices(elev.shape)
    near_mid = ndimage.minimum(np.hypot(yy - cy, xx - cx) * px, blobs, ids) <= 20
    if not near_mid.any():
        return None
    tallest = ndimage.maximum(rise, blobs, ids)
    pick = ids[near_mid][np.argmax(tallest[near_mid])]
    rows, cols = np.nonzero(blobs == pick)
    pts = np.c_[cols, rows] * px
    pts = pts - pts.mean(axis=0)
    if len(pts) < 3:
        return None
    _, axes = np.linalg.eigh(np.cov(pts.T))  # long and short directions of the blob
    return np.ptp(pts @ axes[:, 1]), np.ptp(pts @ axes[:, 0]), rise[blobs == pick].max()


def north_arrow(ax, ext):
    x = ext[0] + 0.08 * (ext[1] - ext[0])
    y0, y1 = (ext[2] + f * (ext[3] - ext[2]) for f in (0.80, 0.93))
    ax.annotate("", xy=(x, y1), xytext=(x, y0),
                arrowprops=dict(facecolor="white", edgecolor="black", width=4, headwidth=12))
    ax.text(x, y1, "N", ha="center", va="bottom", color="white", fontsize=14, fontweight="bold",
            path_effects=[pe.withStroke(linewidth=3, foreground="black")])


def scale_bar(ax, ext, color):
    width = ext[1] - ext[0]
    bar = max(b for b in (5, 10, 20, 50, 100, 200, 500, 1000) if b <= width / 3)  # a round size, ~1/4 of the view
    x0, y = ext[0] + 0.62 * width, ext[2] + 0.06 * (ext[3] - ext[2])
    outline = [pe.withStroke(linewidth=6, foreground="black")]
    ax.plot([x0, x0 + bar], [y, y], color=color, linewidth=4, path_effects=outline)
    ax.text(x0 + bar / 2, y + 0.02 * width, f"{bar} m", ha="center", color=color, fontsize=11, fontweight="bold",
            path_effects=[pe.withStroke(linewidth=3, foreground="black")])


def draw_depth(ax, fig, depth_path, name, lat, lon, half_m, res_m=VR_RES_M):
    data, ext, px = crop(depth_path, lat, lon, half_m, 1, res_m=res_m)
    elev = data.filled(np.nan).astype("float32")
    if np.all(np.isnan(elev)):
        ax.text(0.5, 0.5, "no depth data here", ha="center", transform=ax.transAxes)
        ax.set_title(f"{name}\nDepth map"); ax.set_axis_off()
        return
    depth = -elev
    ax.imshow(hillshade(elev, px), cmap="gray", extent=ext)
    im = ax.imshow(depth, cmap="viridis_r", alpha=0.45, extent=ext)
    xs = np.linspace(ext[0], ext[1], elev.shape[1])
    ys = np.linspace(ext[3], ext[2], elev.shape[0])
    levels = np.arange(np.floor(np.nanmin(depth)), np.nanmax(depth), 0.5)
    if len(levels) > 1:
        lines = ax.contour(xs, ys, depth, levels=levels, colors="white", linewidths=0.8)
        ax.clabel(lines, fmt="%.1f m", fontsize=7)
    north_arrow(ax, ext)
    scale_bar(ax, ext, "white")
    m = measure(elev, px)
    size = f"~{m[0]:.0f} m long, {m[1]:.0f} m wide, {m[2]:.1f} m tall" if m else "no clear object"
    ax.set_title(f"{name}\nDepth map ({px * 100:.0f} cm squares): {size}", fontsize=12)
    ax.set_xticks([]); ax.set_yticks([])
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.02, label="depth (m)")
    print(f"{name}: {size}")


def draw_sidescan(ax, sss_path, name, lat, lon, half_m):
    with rasterio.open(sss_path) as src:
        bands = [1, 2, 3] if src.count >= 3 else [1]
    data, ext, _ = crop(sss_path, lat, lon, half_m, bands, outside_ok=True, depth=False)  # sonar may cover only part of a survey
    if np.ma.getmaskarray(data).all():
        ax.text(0.5, 0.5, "no sonar data here", ha="center", transform=ax.transAxes)
    elif len(bands) == 3:
        ax.imshow(np.moveaxis(data.filled(255), 0, -1), extent=ext)
    else:  # one band (backscatter, often decibels): stretch brightness over the real values only
        lo, hi = np.percentile(data.compressed(), [2, 98])
        ax.imshow(data[0], cmap="gray", vmin=lo, vmax=hi, extent=ext)
    ax.set_xlim(ext[0], ext[1]); ax.set_ylim(ext[2], ext[3])
    north_arrow(ax, ext)
    scale_bar(ax, ext, "red")
    ax.set_title(f"{name}\nSonar picture ({Path(sss_path).name})", fontsize=10)
    ax.set_xticks([]); ax.set_yticks([])


def spot_from_csv(csv_path, rank):
    table = pd.read_csv(csv_path)
    if not {"rank", "lat", "lon"} <= set(table.columns):
        sys.exit(f"{csv_path} needs rank, lat and lon columns (like find_bumps.py makes).")
    row = table[table["rank"] == rank]
    if row.empty:
        sys.exit(f"No bump with rank {rank} in {csv_path}. Ranks there: {table['rank'].min()}-{table['rank'].max()}.")
    return float(row["lat"].iloc[0]), float(row["lon"].iloc[0])


def inspect(depth_path, spots, sidescan=None, width_m=80, out=None, res_m=VR_RES_M):
    """spots = [(name, lat, lon), ...]; a spot from another survey adds its own files:
    (name, lat, lon, depth_file, sidescan_file). One row per spot. Returns the saved picture's path.
    res_m: square size for VR depth maps (finer = sharper, if the file has that much detail)."""
    cols = 2 if sidescan else 1
    fig, axes = plt.subplots(len(spots), cols, figsize=(7 * cols, 7 * len(spots)), squeeze=False)
    for row, (name, lat, lon, *files) in zip(axes, spots):
        spot_depth, spot_sss = files or (depth_path, sidescan)
        draw_depth(row[0], fig, spot_depth, name, lat, lon, width_m / 2, res_m)
        if sidescan:
            draw_sidescan(row[1], spot_sss or sidescan, name, lat, lon, width_m / 2)
    fig.suptitle(f"{width_m:.0f} m x {width_m:.0f} m around each spot, north up", fontsize=14)
    fig.tight_layout()
    safe = re.sub(r"\W+", "_", spots[0][0].split()[0]).strip("_") or "spot"
    out = Path(out or f"results/inspect_{safe}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=100, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved {out}")
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("depth_file")
    p.add_argument("--sidescan", help="side-scan or backscatter picture covering the same spot")
    p.add_argument("--at", type=float, nargs=2, metavar=("LAT", "LON"), help="the spot to look at")
    p.add_argument("--csv", help="a bump list from find_bumps.py")
    p.add_argument("--rank", type=int, help="which bump in --csv to look at")
    p.add_argument("--name", help="label for the spot (default: #rank or 'spot')")
    p.add_argument("--compare", type=float, nargs=2, metavar=("LAT", "LON"), help="a second spot to compare")
    p.add_argument("--compare-name", default="compare", help="label for the second spot")
    p.add_argument("--compare-depth", help="depth file for --compare, if it's in another survey")
    p.add_argument("--compare-sidescan", help="side-scan or backscatter for --compare, if it's in another survey")
    p.add_argument("--width", type=float, default=80, help="how wide each view is, meters (default 80)")
    p.add_argument("--out", help="picture file to save (default results/inspect_<name>.png)")
    p.add_argument("--res", type=float, default=VR_RES_M,
                   help="square size in meters for VR depth maps, like 1 or 0.5 (default 2; capped at the file's finest)")
    a = p.parse_args()

    if bool(a.at) == bool(a.csv):
        sys.exit("Give the spot one way: --at LAT LON, or --csv FILE --rank N.")
    if a.csv and a.rank is None:
        sys.exit("With --csv, also give --rank N.")
    if not 5 <= a.width <= 2000:
        sys.exit("--width should be between 5 and 2000 meters.")
    if not 0.1 <= a.res <= 50:
        sys.exit("--res should be between 0.1 and 50 meters.")
    for f in [a.depth_file, a.sidescan, a.csv, a.compare_depth, a.compare_sidescan]:
        if f and not Path(f).exists():
            sys.exit(f"Can't find the file: {f}")

    lat, lon = a.at if a.at else spot_from_csv(a.csv, a.rank)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        sys.exit("Latitude goes first (like 27.53), then longitude (like -82.87).")
    spots = [(a.name or (f"#{a.rank}" if a.csv else "spot"), lat, lon)]
    if a.compare:
        spots.append((a.compare_name, *a.compare, a.compare_depth or a.depth_file, a.compare_sidescan or a.sidescan))
    inspect(a.depth_file, spots, a.sidescan, a.width, a.out, a.res)
