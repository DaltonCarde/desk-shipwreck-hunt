"""Look at a spot from space: free Sentinel-2 satellite pictures, a few clear days side by side.

In clear, shallow water (Florida Keys, parts of the Gulf, roughly less than 10-15 m deep) sunlight reaches the
seafloor and bounces back, so a big wreck can show up as a dark (or odd) shape on the sand.

Be honest with yourself about what this can see:
  * Each pixel is a 10 m x 10 m square. Only big wrecks (tens of meters long) can show; a 10 m boat is one pixel.
  * Murky or deep water hides everything. "Nothing there" from space does NOT mean nothing is down there.
  * Seagrass, rocks, sand waves, boats and cloud shadows also make dark spots. It's a hint, never proof.

How it works: it asks a free public catalog (Element84 Earth Search, no key) for the clearest Sentinel-2 days over
the spot, checks each day's own cloud map (the SCL band) right at the spot, then reads ONLY a small square around
the spot straight from the cloud files (no whole scenes are downloaded, about 3-4 MB a day).
Privacy: the catalog only gets the spot rounded to about 1 km. The picture reads ask the public file server for
a ~10 km block of the scene, so that server could guess the area, but not the exact spot.
The "spot vs ring" number compares the blue+green brightness of the middle 30 m with a ring of water 50-150 m
around it, in noise units: below -3 = clearly darker than its surroundings, above +3 = clearly brighter.

Usage:  python -m hunter.satellite_check --lat 27.538056 --lon -82.869908 [--size 400] [--scenes 4] [--max-cloud 10]
        python -m hunter.satellite_check --hits results\\master_hits_checked.csv [--max-depth 15]
Saves one card per spot (<out>\\sat_<lat>_<lon>.png) and a row per spot in <out>\\satellite_checks.csv
(default out: results\\satellite).
"""
import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # save pictures without opening a window
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.warp import transform
from rasterio.windows import Window, from_bounds
from rasterio.windows import bounds as window_bounds

from hunter.inspect_bump import north_arrow, scale_bar

STAC_URL = "https://earth-search.aws.element84.com/v1"
COLLECTION = "sentinel-2-l2a"
PX_M = 10  # blue, green and red pixels are 10 m squares
# SCL cloud-map classes we can't use: no data, broken pixel, cloud shadow, plants (land), clouds, thin cirrus, snow
BAD_SCL = [0, 1, 3, 4, 8, 9, 10, 11]
SPOT_M, RING_M, CLEAR_M = 15, (50, 150), 50  # middle 3x3 pixels; ring of water; must be cloud-free this close
FIELDS = ["lat", "lon", "dates", "anomaly", "scene_anomalies", "card", "checked_on"]
GDAL_WEB = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                GDAL_HTTP_MAX_RETRY=3, GDAL_HTTP_RETRY_DELAY=2)  # ask only for the file itself, retry hiccups


def post_json(url, body, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except (urllib.error.URLError, TimeoutError) as e:  # HTTPError is a URLError too
        raise ConnectionError(f"Can't reach the satellite catalog at {url} ({getattr(e, 'reason', e)}). "
                              "Check the internet connection and try again.") from e


def search(lat, lon, max_cloud, limit=20):
    """Sentinel-2 days over the spot with less than max_cloud % cloud over the whole scene."""
    # rounded to ~1 km: a scene covers 100 km, so the catalog never needs (or sees) the exact spot
    body = {"collections": [COLLECTION], "intersects": {"type": "Point", "coordinates": [round(lon, 2), round(lat, 2)]},
            "query": {"eo:cloud_cover": {"lt": max_cloud}}, "limit": limit,
            "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}]}
    return post_json(f"{STAC_URL}/search", body).get("features", [])


def pick_scenes(features):
    """Clearest first, one per day (the catalog lists some days twice, from two processing runs)."""
    best = {}
    for f in sorted(features, key=lambda f: f["properties"].get("eo:cloud_cover", 100)):
        best.setdefault(f["properties"]["datetime"][:10], f)
    return list(best.values())


def asset(item, name):
    """(web address, scale, offset) of one band: reflectance = number * scale + offset."""
    a = item["assets"][name]
    rb = (a.get("raster:bands") or [{}])[0]
    return a["href"], rb.get("scale", 1e-4), rb.get("offset", 0)


def box(href, lat, lon, half_m):
    """Map corners and size (rows, cols) of a square around the spot, with the spot in the middle pixel."""
    with rasterio.open(href) as src:
        x, y = transform("EPSG:4326", src.crs, [lon], [lat])
        row, col = src.index(x[0], y[0])
        n = int(half_m // PX_M)
        win = Window(col - n, row - n, 2 * n + 1, 2 * n + 1)
        return window_bounds(win, src.transform), (2 * n + 1, 2 * n + 1)


def read_box(href, bounds, shape):
    """Only the pixels inside bounds (GDAL fetches just the needed pieces of the cloud file), as a shape grid."""
    with rasterio.open(href) as src:
        win = from_bounds(*bounds, transform=src.transform)
        return src.read(1, window=win, out_shape=shape, boundless=True, fill_value=0)  # 20 m SCL gets doubled up


def distance_m(shape):
    yy, xx = np.indices(shape)
    return np.hypot(yy - shape[0] // 2, xx - shape[1] // 2) * PX_M


def anomaly(bright, good):
    """How many noise units the middle is above (+) or below (-) the median of the water ring around it."""
    r = distance_m(bright.shape)
    spot = bright[(r <= SPOT_M) & good]
    ring = bright[(r >= RING_M[0]) & (r <= RING_M[1]) & good]
    if spot.size == 0 or ring.size < 20:
        return float("nan")
    mid = np.median(ring)
    noise = max(1.4826 * np.median(np.abs(ring - mid)), 1e-4)  # robust spread; floor = 1 step of the data
    return float((spot.mean() - mid) / noise)


def read_scene(item, lat, lon, half_m):
    """(red, green, blue reflectance stack, usable-pixel mask), or None if the spot is cloudy/empty that day."""
    with rasterio.Env(**GDAL_WEB):
        bounds, shape = box(asset(item, "blue")[0], lat, lon, half_m)
        scl = read_box(asset(item, "scl")[0], bounds, shape)  # the cheap cloud map first
        good = ~np.isin(scl, BAD_SCL)
        if not good[distance_m(shape) <= CLEAR_M].all():
            return None
        rgb = []
        for name in ("red", "green", "blue"):
            href, scale, offset = asset(item, name)
            dn = read_box(href, bounds, shape).astype("float32")
            rgb.append(np.where(dn == 0, np.nan, dn * scale + offset))  # 0 = no data
    rgb = np.stack(rgb)
    return rgb, good & ~np.isnan(rgb).any(axis=0)


def stretch(rgb):
    """Brighten the picture so dark water shows detail (2nd to 98th percentile -> black to white)."""
    lo, hi = np.nanpercentile(rgb, [2, 98])
    return np.nan_to_num(np.clip((np.moveaxis(rgb, 0, -1) - lo) / (hi - lo + 1e-9), 0, 1))


def crosshair(ax):
    for (x0, y0), (x1, y1) in [((-80, 0), (-30, 0)), ((30, 0), (80, 0)), ((0, -80), (0, -30)), ((0, 30), (0, 80))]:
        ax.plot([x0, x1], [y0, y1], color="red", linewidth=2)  # a gap in the middle so the spot stays visible


def draw_card(tiles, title, out):
    """tiles = [(date, rgb, anomaly), ...] side by side, north up, spot in the middle."""
    fig, axes = plt.subplots(1, len(tiles), figsize=(4.6 * len(tiles), 5.6), squeeze=False,
                             layout="constrained")  # leaves room for the big title
    for ax, (day, rgb, a) in zip(axes[0], tiles):
        half = rgb.shape[2] * PX_M / 2
        ext = (-half, half, -half, half)
        ax.imshow(stretch(rgb), extent=ext, interpolation="nearest")
        crosshair(ax)
        scale_bar(ax, ext, "white")
        north_arrow(ax, ext)
        ax.set_title(f"{day}\nspot vs ring: {a:+.1f}", fontsize=12)
        ax.set_xticks([]); ax.set_yticks([])
    fig.suptitle(title, fontsize=12, y=1.04)  # above the two-line day labels
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=100, bbox_inches="tight")
    plt.close(fig)


def check_spot(lat, lon, out_dir, size=400, scenes=4, max_cloud=10):
    """Card + CSV row for one spot. Raises LookupError if no clear day is found."""
    tiles = []
    for item in pick_scenes(search(lat, lon, max_cloud)):
        day = item["properties"]["datetime"][:10]
        try:
            got = read_scene(item, lat, lon, size / 2)
        except (rasterio.errors.RasterioIOError, KeyError) as e:  # one broken day doesn't stop the others
            print(f"  {day}: skipped, couldn't read it ({str(e)[:120]})")
            continue
        if got is None:
            print(f"  {day}: skipped, clouds or no data at the spot")
            continue
        rgb, good = got
        a = anomaly(rgb[1] + rgb[2], good)  # green + blue: the colors that reach the bottom best
        print(f"  {day} ({item['properties'].get('eo:cloud_cover', 0):.2f}% cloud): spot vs ring {a:+.1f}")
        tiles.append((day, rgb, a))
        if len(tiles) == scenes:
            break
    if not tiles:
        raise LookupError(f"No clear Sentinel-2 day at {lat}, {lon} (try a bigger --max-cloud).")
    tiles.sort(key=lambda t: t[0])
    vals = [t[2] for t in tiles]
    score = float(np.nanmedian(vals)) if np.isfinite(vals).any() else float("nan")  # the middle of the days
    out = Path(out_dir) / f"sat_{lat:.5f}_{lon:.5f}.png"
    draw_card(tiles, f"{lat:.6f}, {lon:.6f}: Sentinel-2, {size:.0f} m box, north up, 10 m pixels\n"
                     f"Middle of the days: {score:+.1f} (below -3 = darker than its surroundings)", out)
    print(f"Saved {out}")
    return dict(lat=round(lat, 6), lon=round(lon, 6), dates=" ".join(t[0] for t in tiles), anomaly=round(score, 2),
                scene_anomalies=" ".join(f"{t[2]:.2f}" for t in tiles), card=str(out),
                checked_on=date.today().isoformat())


def save_rows(rows, out_csv):
    """Add rows to the CSV, replacing older rows for the same spot (written to .part first, then swapped in)."""
    keys = {(str(r["lat"]), str(r["lon"])) for r in rows}
    old = []
    if out_csv.exists():
        with open(out_csv, newline="", encoding="utf-8") as f:
            old = [r for r in csv.DictReader(f) if (r["lat"], r["lon"]) not in keys]
    part = Path(f"{out_csv}.part")
    with open(part, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(old + rows)
    part.replace(out_csv)


def spots_from_hits(hits_csv, max_depth):
    """(lat, lon) of every hit whose top is at most max_depth meters deep (depth_m is positive)."""
    table = pd.read_csv(hits_csv)
    if not {"lat", "lon", "depth_m"} <= set(table.columns):
        sys.exit(f"{hits_csv} needs lat, lon and depth_m columns (like check_hits.py makes).")
    shallow = table[pd.to_numeric(table["depth_m"], errors="coerce") <= max_depth]
    return list(dict.fromkeys(zip(shallow["lat"].astype(float), shallow["lon"].astype(float))))


def run(spots, out_dir, size=400, scenes=4, max_cloud=10):
    out_dir = Path(out_dir)
    rows = []
    for i, (lat, lon) in enumerate(spots):
        if i:
            time.sleep(1)  # be polite to the free catalog
        print(f"Spot {lat:.6f}, {lon:.6f}:")
        try:
            rows.append(check_spot(lat, lon, out_dir, size, scenes, max_cloud))
        except LookupError as e:  # one cloudy spot doesn't lose the others
            print(f"  {e}")
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        save_rows(rows[-1:], out_dir / "satellite_checks.csv")  # saved spot by spot: a later network error keeps these
    if rows:
        print(f"Saved {out_dir / 'satellite_checks.csv'} ({len(rows)} spot(s)). A hint, not proof: look at the cards.")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lat", type=float, help="latitude of the spot, like 27.538056")
    p.add_argument("--lon", type=float, help="longitude of the spot, like -82.869908")
    p.add_argument("--hits", help="a hits CSV with lat, lon, depth_m (like results\\master_hits_checked.csv)")
    p.add_argument("--max-depth", type=float, default=15, help="with --hits: only hits this shallow, m (default 15)")
    p.add_argument("--size", type=float, default=400, help="box width in meters (default 400)")
    p.add_argument("--scenes", type=int, default=4, help="how many clear days to show (default 4)")
    p.add_argument("--max-cloud", type=float, default=10, help="most cloud allowed over a whole scene, %% (default 10)")
    p.add_argument("--out", default="results/satellite", help="folder for cards and the CSV")
    a = p.parse_args()

    if (a.lat is None) != (a.lon is None) or (a.lat is None) == (a.hits is None):
        sys.exit("Give the spot one way: --lat LAT --lon LON, or --hits FILE.")
    if not 200 <= a.size <= 2000:
        sys.exit("--size should be between 200 and 2000 meters (the ring around the spot reaches 150 m).")
    if not 1 <= a.scenes <= 8:
        sys.exit("--scenes should be between 1 and 8.")
    if not 0 < a.max_cloud <= 100:
        sys.exit("--max-cloud is a percent, between 0 and 100.")
    if a.hits and not Path(a.hits).exists():
        sys.exit(f"Can't find the file: {a.hits}")
    if a.lat is not None and not (-90 <= a.lat <= 90 and -180 <= a.lon <= 180):
        sys.exit("Latitude goes first (like 27.53), then longitude (like -82.87).")
    spots = spots_from_hits(a.hits, a.max_depth) if a.hits else [(a.lat, a.lon)]
    print(f"{len(spots)} spot(s) to check.")
    try:
        rows = run(spots, a.out, a.size, a.scenes, a.max_cloud)
    except ConnectionError as e:
        sys.exit(str(e))
    if a.lat is not None and not rows:
        sys.exit(1)
