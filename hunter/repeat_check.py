"""Same spot, different maps: is each hit still there in the other depth maps we have?

Sand moves, wrecks don't. A bump seen in two maps made years apart (a NOAA survey, a USACE eHydro channel survey,
BlueTopo, airplane LiDAR) is much more likely a real object than a sand wave or a glitch in one survey.

For every hit, this opens every local depth map that covers it and measures the bump the simple way: the highest
(shallowest) reading within 10 m of the spot minus the middle (median) height of a ring 15-35 m around it. Different
maps use different zero levels (MLLW, NAVD88), but this is a height ABOVE THE SAND AROUND IT, so that doesn't matter.
A bump 0.5 m or taller (the main hunt's height) counts as "seen".

A "look" is one survey of the seafloor: one NOAA survey (its pieces, like H13177's 1 m and 50 cm files, are one
look), or one year of LiDAR / eHydro (tiles and copies of one flight are one look). BlueTopo is a blend of other
surveys (often including the one that found the hit), so it shows the bump but never counts as a new look; neither
does a file with no survey number or year in its name. looks_seen >= 2 is the real "seen again" test.

  python -m hunter.repeat_check                     # every hit in results\\master_hits_checked.csv, every map in data\\
  python -m hunter.repeat_check --hits my_hits.csv --maps data\\ehydro\\*\\*_depth.tif data\\H13177*.bag

Saves results\\repeat_check.csv (one row per hit) for make_index.py to show.
"""
import argparse
import glob
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from rasterio.warp import transform
from rasterio.windows import from_bounds

from hunter.depth_io import open_depth, read_padded

CENTER_M, RING_M, SEEN_M = 10, (15, 35), 0.5  # top within 10 m, sand ring 15-35 m, "seen" if 0.5 m+ taller
SONAR = re.compile(r"SSSAB|MBAB|backscatter", re.I)  # side-scan and backscatter pictures are not depth maps


def find_maps(root="data"):
    """Every depth map under root: NOAA survey grids (MLLW in the name), LiDAR, BlueTopo and eHydro grids."""
    root = Path(root)
    found = [p for p in root.rglob("*") if p.suffix.lower() in (".bag", ".tif", ".tiff") and not SONAR.search(p.name)
             and ("MLLW" in p.name or p.name.endswith("_depth.tif")
                  or {"lidar", "bluetopo", "ehydro"} & {q.lower() for q in p.relative_to(root).parts[:-1]})]
    return sorted(found)


def year_of(path):
    """A year in the file name (LiDAR 2016_..., eHydro ..._2019-05-02_depth.tif), else "" (NOAA names have none)."""
    m = re.search(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)", Path(path).name)
    return m.group(1) if m else ""


def look_of(path):
    """Which look a map belongs to: its NOAA survey number, else its year; None if we can't tell (or BlueTopo)."""
    path = Path(path)
    if "bluetopo" in path.as_posix().lower():
        return None
    m = re.match(r"[HFW]\d{5}", path.name)
    return m.group(0) if m else (year_of(path) or None)


def bump_at(src, lon, lat):
    """Height of the bump at lon/lat above the sand ring around it, in meters; None if the map has no
    readings there (outside the map, or a hole)."""
    (x,), (y,) = transform("EPSG:4326", src.crs, [lon], [lat])
    left, bottom, right, top = src.bounds
    if not (left <= x <= right and bottom <= y <= top):
        return None
    r = RING_M[1]
    win = from_bounds(x - r, y - r, x + r, y + r, src.transform).round_offsets().round_lengths()
    a = read_padded(src, 1, win)
    res_x, res_y = abs(src.res[0]), abs(src.res[1])
    rows, cols = np.indices(a.shape)
    d = np.hypot((cols + 0.5 - a.shape[1] / 2) * res_x, (rows + 0.5 - a.shape[0] / 2) * res_y)
    center, ring = a[d <= CENTER_M].compressed(), a[(d >= RING_M[0]) & (d <= RING_M[1])].compressed()
    if len(center) == 0 or len(ring) < 10:  # not enough readings to say anything
        return None
    return float(center.max() - np.median(ring))


def check(hits, maps):
    """One row per hit: how many maps cover it, in how many the bump shows, and each map's height."""
    seen = {i: [] for i in hits.index}
    for path in maps:
        try:
            src = open_depth(path)
        except Exception as e:  # one unreadable file shouldn't stop the others
            print(f"  skipped {path}: {e}")
            continue
        with src:
            for i, h in hits.iterrows():
                height = bump_at(src, h.lon, h.lat)
                if height is not None:
                    seen[i].append((Path(path).stem, look_of(path), year_of(path), round(height, 1)))
    rows = []
    for i, h in hits.iterrows():
        found = seen[i]
        rows.append(dict(survey=h.survey, **{"pass": h["pass"]}, rank=h["rank"], lat=h.lat, lon=h.lon,
                         maps_covering=len(found),
                         looks_covering=len({lk for _, lk, _, _ in found if lk}),
                         looks_seen=len({lk for _, lk, _, ht in found if lk and ht >= SEEN_M}),
                         years_seen=" ".join(sorted({yr for _, _, yr, ht in found if yr and ht >= SEEN_M})),
                         detail="; ".join(f"{name}{' (' + yr + ')' if yr else ''}: {ht:g} m"
                                          for name, _, yr, ht in found)))
    return pd.DataFrame(rows)


def run(hits_csv="results/master_hits_checked.csv", maps=None, out="results/repeat_check.csv"):
    if not Path(hits_csv).exists():
        sys.exit(f"Can't find the hit list {hits_csv}. Run python -m hunter.run_batch and python -m hunter.check_hits first.")
    hits = pd.read_csv(hits_csv)
    if not {"survey", "pass", "rank", "lat", "lon"} <= set(hits.columns):
        sys.exit(f"{hits_csv} needs survey, pass, rank, lat and lon columns (like check_hits.py makes).")
    maps = find_maps() if maps is None else maps
    if not maps:
        sys.exit("No depth maps found to compare with.")
    print(f"Checking {len(hits)} hits against {len(maps)} depth map(s)...")
    t = check(hits, maps)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    t.to_csv(out, index=False)
    many = t[t.looks_seen >= 2]
    print(f"{len(many)} hit(s) show up in 2 or more separate looks (good sign: sand moves, wrecks don't):")
    for _, r in many.iterrows():
        print(f"  {r.survey} #{r['rank']} ({r['pass']} pass): {r.detail}")
    print(f"Saved {out}. Run python -m hunter.make_index to show it on the page.")
    return t


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hits", default="results/master_hits_checked.csv")
    p.add_argument("--maps", nargs="+", help="depth maps to use (wildcards OK; default: every depth map in data\\)")
    p.add_argument("--out", default="results/repeat_check.csv")
    a = p.parse_args()
    maps = sorted({m for pattern in a.maps for m in glob.glob(pattern)}) if a.maps else None
    if a.maps and not maps:
        sys.exit(f"No files match {' '.join(a.maps)}")
    run(a.hits, maps, a.out)
