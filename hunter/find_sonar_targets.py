"""Find "echo + shadow" targets in a side-scan or backscatter picture.

Something standing on the seafloor (a hull, a ballast pile) bounces the sonar back hard (a bright patch) and blocks
the sound behind it (a dark shadow right next to it). This looks for bright and dark patches that touch, sized like
a boat, and skips empty edges and the long skinny stripes under the tow fish (nadir lines). Targets whose shadow is
darker than 95% of the picture around it (hard_shadow: sound truly blocked) are listed first. Seams where two glued
sonar strips meet (a light/dark step that runs on in a straight line far past the target: on_seam) go last, but stay.

Example (the Dunham Wheeler box):
  python -m hunter.find_sonar_targets data\\H13350\\H13350_SSSAB_1m_500kHz_1of1.tif --center 28.1864 -80.3275 --size 4000 ^
      --depth data\\H13350\\H13350_MB_VR_MLLW_1of1.bag --out results\\H13350_dunham
Leave out --center to sweep the whole picture in overlapping tiles (empty tiles skipped, each target listed once).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.enums import ColorInterp
from rasterio.warp import transform
from rasterio.windows import Window, from_bounds
from scipy import ndimage
from scipy.spatial import cKDTree

from hunter.depth_io import open_depth, read_padded

TILE_PX, OVERLAP_M = 2000, 300  # whole-picture sweep: tile size (2000 keeps one tile near 0.35 GB), tile overlap
# A real shadow is where no sound comes back: darker than nearly all the seafloor around it. On H13177 every charted
# wreck's shadow was darker than 98% of the seafloor within 150 m; the Pensacola (H12061) seams, sand ridge and fish
# school checked by eye were mostly 17-64%, though seams in that noisy mosaic can have black corners too.
# Hard-shadow targets are listed first; the rest are kept (noisy pictures blur real shadows as well).
HARD_SHADOW_PCT, LOCAL_M = 5, 300  # "around it" = a 300 m square, so big tiles and small boxes agree
# Stitching seam: where two glued strips of different brightness meet, the light/dark step runs on in a straight line
# far past any boat; a boat's echo and shadow stop where the boat stops. So for lines through the target (every 5
# degrees) we stop every 10 m from 10 m past its end out to 150 m past it, and ask: is the echo side still brighter
# than the shadow side by 1.5x the typical speckle? Yes at 70% of the stops on either end = a seam piece (on_seam).
# 150 m: past any boat, while the Pensacola (H12061) strip edges run for kilometers. 1.5x speckle: at 1x, the charted
# H13177 DtoN2 wreck (next to a brighter sonar strip) got flagged; at 2x, more Pensacola seams slipped through.
# Sample spots stay at least 5 m off the line so a 9 m average never straddles it. Seams are listed last but kept.
SEAM_GAP_M, SEAM_RUN_M, SEAM_STEP_M, SEAM_SHARE, SEAM_ANGLE_DEG, SEAM_SIDE_M, SEAM_K = 10, 150, 10, 0.7, 5, 5, 1.5
RANK, RANK_UP = ["on_seam", "hard_shadow", "score"], [True, False, False]  # not seam first, then hard shadow, score



def smooth(a, valid, px):
    """Average over a px-wide square, ignoring empty squares."""
    num = ndimage.uniform_filter(np.where(valid, a, 0.0), px)
    den = ndimage.uniform_filter(valid.astype(float), px)
    return np.where(den > 0, num / np.maximum(den, 1e-9), 0.0)


def background(a, valid, px):
    """Typical brightness around each square: median over a px-wide window, done on 5x-shrunk blocks for speed.
    A median (unlike an average) ignores patches smaller than about half the window, so no fake halos."""
    b = 5
    h, w = -(-a.shape[0] // b) * b, -(-a.shape[1] // b) * b
    num = np.pad(np.where(valid, a, 0.0), ((0, h - a.shape[0]), (0, w - a.shape[1])))
    den = np.pad(valid.astype(float), ((0, h - a.shape[0]), (0, w - a.shape[1])))
    num, den = (v.reshape(h // b, b, w // b, b).sum(axis=(1, 3)) for v in (num, den))
    blocks = np.where(den > 0, num / np.maximum(den, 1e-9), np.median(a[valid]))
    blocks = ndimage.median_filter(blocks, max(3, round(px / b)), mode="nearest")
    return np.repeat(np.repeat(blocks, b, axis=0), b, axis=1)[:a.shape[0], :a.shape[1]]


def on_seam(box, valid, pts, mid, echo, shadow, min_step, res_m):
    """True if the target's light/dark step runs on in a straight line far past its ends (a stitching seam).
    Tries lines through the target every SEAM_ANGLE_DEG degrees, because a chunky seam piece's own shape doesn't show
    which way the seam runs. pts: the target's squares as (x, y) offsets from mid; mid/echo/shadow: (x, y) pixels."""
    ang = np.radians(np.arange(0, 180, SEAM_ANGLE_DEG))
    axes = np.c_[np.cos(ang), np.sin(ang)]  # (A, 2) unit directions along each line
    normal = np.c_[-axes[:, 1], axes[:, 0]]  # square to each line
    half = np.abs(pts @ axes.T).max(axis=0) + SEAM_GAP_M / res_m  # first stop: just past the target's end
    stops = half[:, None] + np.arange(0, SEAM_RUN_M, SEAM_STEP_M) / res_m  # (A, S) distances along each line
    off_e, off_s = normal @ (echo - mid), normal @ (shadow - mid)  # how far each sits to the side of each line
    split = off_e * off_s < 0  # only lines that pass between the echo and the shadow can be the seam
    best = 0.0
    for side in (1, -1):
        sides = []
        for off in (off_e, off_s):  # keep the two sample spots at least SEAM_SIDE_M out, so they never straddle
            start = mid + (np.sign(off) * np.maximum(np.abs(off), SEAM_SIDE_M / res_m))[:, None] * normal
            spots = start[:, None, :] + side * stops[..., None] * axes[:, None, :]  # (A, S, 2)
            x, y = np.rint(spots).astype(int).transpose(2, 0, 1)
            inb = (x >= 0) & (y >= 0) & (x < box.shape[1]) & (y < box.shape[0])
            x, y = np.where(inb, x, 0), np.where(inb, y, 0)
            sides.append(np.where(inb & valid[y, x], box[y, x], np.nan))
        share = np.mean(sides[0] - sides[1] > min_step, axis=1)  # empty/off-picture stops count as "no"
        best = max(best, share[split].max(initial=0.0))
    return bool(best >= SEAM_SHARE)


def find_targets(img, res_m, min_len=8, max_len=120, max_aspect=8, edge_m=10, bg_m=61, k_bright=3.0, k_dark=2.5):
    """img: masked 2-D array (empty squares masked). Returns a table of echo+shadow pairs in pixel coordinates."""
    valid = ~np.ma.getmaskarray(img)
    a = np.ma.filled(img, 0).astype(float)
    level = smooth(a, valid, 3)
    diff = level - background(a, valid, bg_m / res_m)  # local brightness vs its surroundings
    near = max(1, round(LOCAL_M / 2 / res_m))

    def pct(v, cy, cx):  # how much of the seafloor within LOCAL_M around (cy, cx) is darker than v, 0-100
        box = (slice(max(0, cy - near), cy + near), slice(max(0, cx - near), cx + near))
        return round(100 * float((level[box][valid[box]] < v).mean()), 1)
    sigma = 1.4826 * np.median(np.abs(diff[valid] - np.median(diff[valid])))  # typical speckle, robust to targets
    inside = ndimage.binary_erosion(valid, iterations=max(1, round(edge_m / res_m)), border_value=0)
    bright, dark = inside & (diff > k_bright * sigma), inside & (diff < -k_dark * sigma)
    labels, n = ndimage.label(ndimage.binary_closing(bright | dark, iterations=2) & inside)
    box = smooth(a, valid, max(3, round(9 / res_m))).astype(np.float32)  # 9 m averages for the seam check
    rows = []
    for i, sl in enumerate(ndimage.find_objects(labels), 1):
        part = labels[sl] == i
        nb, nd = (bright[sl] & part).sum(), (dark[sl] & part).sum()
        if min(nb, nd) * res_m ** 2 < 4:  # needs both a real echo and a real shadow
            continue
        yy, xx = np.nonzero(part)
        pts = np.c_[xx, yy] - [xx.mean(), yy.mean()]
        _, vecs = np.linalg.eigh(np.cov(pts.T) if len(pts) > 2 else np.eye(2))
        along, across = pts @ vecs[:, 1], pts @ vecs[:, 0]
        length, width = (np.ptp(along) + 1) * res_m, (np.ptp(across) + 1) * res_m
        if not min_len <= length <= max_len or length / width > max_aspect:
            continue
        d = diff[sl][part]
        contrast = (d[bright[sl][part]].mean() - d[dark[sl][part]].mean()) / sigma
        cy, cx = sl[0].start + yy.mean(), sl[1].start + xx.mean()
        echo, shadow = (np.array([sl[1].start + m.nonzero()[1].mean(), sl[0].start + m.nonzero()[0].mean()])
                        for m in (bright[sl] & part, dark[sl] & part))
        seam = on_seam(box, valid, pts, np.array([cx, cy]), echo, shadow, SEAM_K * sigma, res_m)
        rows.append(dict(px=cx, py=cy, length_m=round(length),
                         width_m=round(width), echo_m2=round(nb * res_m ** 2), shadow_m2=round(nd * res_m ** 2),
                         contrast=round(contrast, 1), score=round(contrast * np.sqrt(min(nb, nd) * res_m ** 2), 1),
                         echo_pct=pct(np.median(level[sl][part & bright[sl]]), round(cy), round(cx)),
                         shadow_pct=pct(np.median(level[sl][part & dark[sl]]), round(cy), round(cx)), on_seam=seam))
    cols = ["px", "py", "length_m", "width_m", "echo_m2", "shadow_m2", "contrast", "score", "echo_pct", "shadow_pct",
            "on_seam"]
    t = pd.DataFrame(rows, columns=cols).astype({"on_seam": bool})
    t["hard_shadow"] = t.shadow_pct <= HARD_SHADOW_PCT
    return t.sort_values(RANK, ascending=RANK_UP, ignore_index=True)


def depth_coverage(depth_file, xy, crs, radius_m):
    """Share of depth squares with a reading within radius_m of each (x, y) point (same CRS as crs)."""
    out = []
    with open_depth(depth_file) as d:  # degree LiDAR shows up in meters, so r stays meters
        for (x, y), r in zip(xy, radius_m):
            (dx,), (dy,) = transform(crs, d.crs, [x], [y])
            win = from_bounds(dx - r, dy - r, dx + r, dy + r, d.transform).round_offsets().round_lengths()
            a = read_padded(d, 1, win)
            out.append(round(a.count() / a.size, 2) if a.size else 0.0)
    return out


def read_sonar(s, win):
    """One window of the picture as a masked float array, with every kind of "no sonar here" masked."""
    img = s.read(1, window=win, boundless=True, masked=True).astype(float)  # masked=True also honors alpha bands
    empty = ~np.isfinite(img.filled(np.nan)) | (img.filled(0) > 1e30)
    no_flag = s.nodata is None and ColorInterp.alpha not in s.colorinterp  # an alpha band already marks empty
    if no_flag and s.dtypes[0] == "uint8":  # 8-bit pictures with no empty-flag paint "no sonar here"
        raw = img.filled(0)                          # as black (0) or as solid white blocks (253-255)
        empty |= (raw == 0) | ndimage.binary_opening(raw >= 253, np.ones((5, 5)))  # lone bright echoes stay
    return np.ma.masked_where(empty, img)


def targets_in(s, win, res, min_len, max_len):
    """find_targets on one window, with map x/y added (the picture's own meters)."""
    t = find_targets(read_sonar(s, win), res, min_len, max_len)
    t["x"], t["y"] = rasterio.transform.xy(s.window_transform(win), t.py, t.px) if len(t) else ([], [])
    return t


def merge_near(t, dist_m):
    """The same target seen twice (overlapping tiles) counts once: keep the best score within dist_m."""
    t = t.sort_values("score", ascending=False, ignore_index=True)
    tree, keep, gone = cKDTree(t[["x", "y"]].to_numpy()), [], set()
    for i, xy in enumerate(t[["x", "y"]].to_numpy()):
        if i not in gone:
            keep.append(i)
            gone.update(tree.query_ball_point(xy, dist_m))
    return t.loc[keep].reset_index(drop=True)


def sweep(s, res, min_len, max_len, tile_px=TILE_PX):
    """Whole picture in overlapping tiles, skipping tiles with no sonar. Each tile keeps only the targets whose middle
    is in its own core (not its overlap), so a target is listed once and never as a cut-off piece."""
    pad = round(OVERLAP_M / res)
    full = Window(0, 0, s.width, s.height)
    tiles = [(r, c, Window(c - pad, r - pad, tile_px + 2 * pad, tile_px + 2 * pad).intersection(full))
             for r in range(0, s.height, tile_px) for c in range(0, s.width, tile_px)]
    found, used = [], 0
    for r, c, win in tiles:
        if not s.read_masks(1, window=win).any():
            continue
        used += 1
        t = targets_in(s, win, res, min_len, max_len)
        row, col = t.py + win.row_off, t.px + win.col_off
        found.append(t[(row >= r) & (row < r + tile_px) & (col >= c) & (col < c + tile_px)])
    print(f"Swept the whole picture ({s.width} x {s.height} squares, {res:g} m each) in {used} tiles, "
          f"skipping {len(tiles) - used} empty ones.")
    found = [f for f in found if len(f)]
    return pd.concat(found, ignore_index=True) if found else pd.DataFrame()


def run(sss, lat, lon, size_m, out, depth=None, top=10, min_len=8, max_len=120, tile_px=TILE_PX):
    """lat/lon None = sweep the whole picture; otherwise a size_m box around lat/lon."""
    with rasterio.open(sss) as s:
        crs, res = s.crs, abs(s.res[0])
        if lat is None:
            t = sweep(s, res, min_len, max_len, tile_px)
        else:
            (cx,), (cy,) = transform("EPSG:4326", crs, [lon], [lat])
            h = size_m / 2
            win = from_bounds(cx - h, cy - h, cx + h, cy + h, s.transform).round_offsets().round_lengths()
            img = read_sonar(s, win)
            if img.count() == 0:
                sys.exit("The side-scan picture has no readings inside that box.")
            print(f"Cropped {img.shape[1]} x {img.shape[0]} squares ({res:g} m each); "
                  f"{img.count() / img.size:.0%} of the box has sonar readings.")
            t = targets_in(s, win, res, min_len, max_len)
    t = t.sort_values(RANK, ascending=RANK_UP, ignore_index=True).head(top) if len(t) else t
    if t.empty:
        print("No echo + shadow pairs found.")
        return t
    x, y = t.x.to_numpy(), t.y.to_numpy()
    t["lon"], t["lat"] = (np.round(v, 6) for v in transform(crs, "EPSG:4326", x, y))
    if lat is not None:
        t["dist_to_center_m"] = np.round(np.hypot(x - cx, y - cy)).astype(int)
    if depth:
        t["depth_coverage"] = depth_coverage(depth, zip(x, y), crs, np.maximum(t.length_m / 2, 6))
        t["in_depth_gap"] = t.depth_coverage < 0.5  # the depth map can't measure its height: worth a look
    t.insert(0, "rank", range(1, len(t) + 1))
    Path(out).mkdir(parents=True, exist_ok=True)
    t = t.drop(columns=["px", "py", "x", "y"])
    t.to_csv(Path(out) / "sonar_targets.csv", index=False)
    print(t.to_string(index=False))
    print(f"Saved {Path(out) / 'sonar_targets.csv'}")
    return t


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("sidescan")
    p.add_argument("--center", type=float, nargs=2, metavar=("LAT", "LON"),
                   help="look in a box around this spot (leave out to sweep the whole picture)")
    p.add_argument("--size", type=float, default=4000, help="box width in meters (default 4000)")
    p.add_argument("--depth", help="depth map of the same area, to report how much of each target it covers")
    p.add_argument("--min-length", type=float, default=8)
    p.add_argument("--max-length", type=float, default=120)
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--out", default="results")
    a = p.parse_args()
    for f in [a.sidescan] + ([a.depth] if a.depth else []):
        if not Path(f).exists():
            sys.exit(f"Can't find the file: {f}")
    if not (0 < a.min_length < a.max_length and a.size > 0 and a.top > 0):
        sys.exit("Need 0 < --min-length < --max-length, and --size / --top above 0.")
    run(a.sidescan, *(a.center or (None, None)), a.size, a.out, a.depth, a.top, a.min_length, a.max_length)
