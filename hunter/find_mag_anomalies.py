"""Find sharp magnetic spikes ("dipoles") along ship-towed magnetometer lines.

Iron (cannons, anchors, ship hardware) bends the Earth's magnetic field, even when it is buried under flat sand.
A towed magnetometer passing over it sees a quick up-and-down wiggle tens of meters wide. Rocks and the daily
change in the field are much slower (hundreds of meters or hours), so a running median takes them away and
what is left over is checked for short, strong wiggles.

Data: NCEI Marine Trackline Geophysics, MGD77T format (tab-separated text with a header row: LAT, LON, MAG_TOT or
MAG_RES). Order it free at https://www.ngdc.noaa.gov/trackline/request/?surveyIds=BOEM-2015-L1 (they email a
link), unzip, and put the .m77t files in data\\mag\\.

Each spike is matched to the nearest depth hit (results\\master_hits_checked.csv) and side-scan target
(results\\**\\sonar_targets.csv). Iron only shows up when the boat passed within about 20-50 m (a whole steel
ship: a few hundred), so the script also says how many of our hits a magnetometer line came that close to.

Usage:  python -m hunter.find_mag_anomalies [data\\mag\\*.m77t ...] [--out results\\mag_anomalies.csv] [--match 100]
"""
import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import ndimage
from scipy.spatial import cKDTree

from hunter.find_sonar_targets import merge_near

BREAK_M = 200       # a jump bigger than this between readings starts a new line
BACKGROUND_M = 400  # rocks and the daily field change slowly: a running median this long takes them away
MAX_WIDTH_M = 80    # a spike wider than this is geology, not an object
MIN_NT, SIGMAS = 3.0, 5.0  # a spike must beat both 3 nT and 5x the line's own noise
MIN_SAMPLES = 2     # one odd reading alone is a glitch
COARSE_M = 30       # readings farther apart than this can step right over a cannon
MERGE_M, MATCH_M = 25, 100


def read_tracks(paths):
    """All readings from MGD77T files as one table: file, lat, lon, mag (nT)."""
    frames = []
    for p in paths:
        t = pd.read_csv(p, sep="\t", dtype=str)
        cols = [c for c in ("MAG_TOT", "MAG_RES") if c in t.columns]
        if not {"LAT", "LON"} <= set(t.columns) or not cols:
            raise ValueError(f"{p} doesn't look like an MGD77T file (it needs LAT, LON and MAG_TOT or MAG_RES columns).")
        mag = pd.to_numeric(t[cols[0]], errors="coerce")
        if mag.isna().all() and len(cols) > 1:
            mag = pd.to_numeric(t[cols[1]], errors="coerce")
        f = pd.DataFrame({"file": Path(p).name, "lat": pd.to_numeric(t.LAT, errors="coerce"),
                          "lon": pd.to_numeric(t.LON, errors="coerce"), "mag": mag}).dropna()
        frames.append(f[f.lat.between(-90, 90) & f.lon.between(-180, 180)])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["file", "lat", "lon", "mag"])


def add_xy(t, crs):
    p = gpd.GeoSeries(gpd.points_from_xy(t.lon, t.lat), crs="EPSG:4326").to_crs(crs)
    return t.assign(x=p.x.to_numpy(), y=p.y.to_numpy())


def spikes_on_line(line):
    """Short strong wiggles on one straight run of readings (a DataFrame with x, y, mag)."""
    if len(line) < 10:
        return []
    step = np.hypot(np.diff(line.x), np.diff(line.y))
    s = np.r_[0, np.cumsum(step)]
    spacing = float(np.median(step))
    if spacing <= 0:
        return []
    r = line.mag.to_numpy() - ndimage.median_filter(line.mag.to_numpy(), size=int(BACKGROUND_M / spacing) | 1,
                                                    mode="nearest")
    noise = 1.4826 * float(np.median(np.abs(r - np.median(r))))
    strong = np.abs(r) > max(MIN_NT, SIGMAS * noise)
    groups, n = ndimage.label(ndimage.binary_dilation(strong, iterations=max(1, round(MAX_WIDTH_M / 4 / spacing))))
    out = []
    for g in range(1, n + 1):
        idx = np.flatnonzero((groups == g) & strong)
        width = s[idx[-1]] - s[idx[0]]
        if len(idx) < MIN_SAMPLES or width > MAX_WIDTH_M:
            continue
        hi, lo = idx[np.argmax(r[idx])], idx[np.argmin(r[idx])]
        dipole = r[hi] > 0 > r[lo]
        mid = [hi, lo] if dipole else [idx[np.argmax(np.abs(r[idx]))]]
        out.append(dict(file=line.file.iloc[0], x=float(line.x.iloc[mid].mean()), y=float(line.y.iloc[mid].mean()),
                        peak_to_peak_nT=round(float(r[hi] - r[lo] if dipole else np.abs(r[idx]).max()), 1),
                        width_m=round(float(width)),
                        dipole=bool(dipole), samples=len(idx), spacing_m=round(spacing, 1), noise_nT=round(noise, 2)))
    return out


def nearest(anoms, things, label, max_m):
    """Name and distance of the closest thing (a hit or sonar target) within max_m of each anomaly."""
    if things.empty or anoms.empty:
        return anoms.assign(**{f"nearest_{label}": "", f"nearest_{label}_m": np.nan})
    d, i = cKDTree(things[["x", "y"]].to_numpy()).query(anoms[["x", "y"]].to_numpy())
    near = d <= max_m
    return anoms.assign(**{f"nearest_{label}": np.where(near, things.name.to_numpy()[i], ""),
                           f"nearest_{label}_m": np.where(near, d.round(), np.nan)})


def load_hits(hits_csv, sonar_glob, crs):
    hits = pd.read_csv(hits_csv) if Path(hits_csv).exists() else pd.DataFrame(columns=["survey", "rank", "lat", "lon"])
    hits = add_xy(hits.dropna(subset=["lat", "lon"]), crs).assign(name=lambda t: t.survey.astype(str) + " #" + t["rank"].astype(str))
    sonar = [pd.read_csv(f).assign(name=lambda t, f=f: f.parent.name + " #" + t["rank"].astype(str))
             for f in sorted(Path("results").glob(sonar_glob))]
    sonar = pd.concat(sonar, ignore_index=True) if sonar else pd.DataFrame(columns=["lat", "lon", "name"])
    return hits, add_xy(sonar.dropna(subset=["lat", "lon"]), crs)


def run(paths, out="results/mag_anomalies.csv", hits_csv="results/master_hits_checked.csv",
        sonar_glob="**/sonar_targets.csv", match_m=MATCH_M):
    tracks = read_tracks(paths)
    if tracks.empty:
        raise ValueError("No usable magnetometer readings in those files.")
    crs = gpd.GeoSeries(gpd.points_from_xy(tracks.lon, tracks.lat), crs="EPSG:4326").estimate_utm_crs()
    tracks = add_xy(tracks, crs)
    jump = np.r_[True, np.hypot(np.diff(tracks.x), np.diff(tracks.y)) > BREAK_M] | (tracks.file != tracks.file.shift())
    tracks["line"] = np.cumsum(jump)
    found = [a for _, line in tracks.groupby("line") for a in spikes_on_line(line)]
    anoms = pd.DataFrame(found, columns=["file", "x", "y", "peak_to_peak_nT", "width_m", "dipole", "samples",
                                         "spacing_m", "noise_nT"])
    if len(anoms):
        anoms = merge_near(anoms.assign(score=anoms.peak_to_peak_nT), MERGE_M).drop(columns="score")
    hits, sonar = load_hits(hits_csv, sonar_glob, crs)
    anoms = nearest(nearest(anoms, hits, "hit", match_m), sonar, "sonar", match_m)
    ll = gpd.GeoSeries(gpd.points_from_xy(anoms.x, anoms.y), crs=crs).to_crs("EPSG:4326")
    anoms = anoms.assign(lat=ll.y.round(6), lon=ll.x.round(6)).drop(columns=["x", "y"])
    anoms.insert(0, "rank", range(1, len(anoms) + 1))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    anoms.to_csv(out, index=False)

    coarse = tracks.groupby("line").apply(lambda l: np.median(np.hypot(np.diff(l.x), np.diff(l.y))) if len(l) > 1
                                          else np.inf, include_groups=False)  # a lone reading: gaps on both sides
    print(f"Read {len(tracks)} readings on {tracks.line.nunique()} straight runs from {len(paths)} file(s).")
    if (coarse > COARSE_M).any():
        print(f"NOTE: {int((coarse > COARSE_M).sum())} run(s) have readings more than {COARSE_M} m apart: "
              "small iron like a cannon can hide between them.")
    reach = cKDTree(tracks[["x", "y"]].to_numpy())
    for name, t in (("depth hits", hits), ("sonar targets", sonar)):
        if len(t):
            d, _ = reach.query(t[["x", "y"]].to_numpy())
            print(f"{(d <= 50).sum()} of {len(t)} {name} had a magnetometer reading within 50 m "
                  f"({(d <= 300).sum()} within 300 m).")
    print(f"Found {len(anoms)} sharp magnetic spikes ({int(anoms.dipole.sum()) if len(anoms) else 0} up-and-down "
          f"dipoles). Saved {out}")
    if len(anoms):
        print(anoms.head(10).to_string(index=False))
    return anoms


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="*", help="MGD77T files (default: every .m77t in data\\mag)")
    p.add_argument("--out", default="results/mag_anomalies.csv")
    p.add_argument("--hits", default="results/master_hits_checked.csv", help="depth hits to match against")
    p.add_argument("--match", type=float, default=MATCH_M, help="how close a hit must be to count as a match, m")
    a = p.parse_args()
    files = a.files or sorted(Path("data/mag").glob("*.m77t"))
    if not files:
        sys.exit("No magnetometer files yet. Order them free (they email a link):\n"
                 "  https://www.ngdc.noaa.gov/trackline/request/?surveyIds=BOEM-2015-L1\n"
                 "then unzip the .m77t files into data\\mag\\ and run this again.")
    if not 10 <= a.match <= 5000:
        sys.exit("--match should be between 10 and 5000 meters.")
    try:
        run(files, a.out, a.hits, match_m=a.match)
    except KeyError as e:
        sys.exit(f"A hit or sonar list is missing the column {e} (it needs rank, lat and lon).")
    except ValueError as e:
        sys.exit(str(e))
