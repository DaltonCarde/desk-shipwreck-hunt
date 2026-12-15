"""Bring two more FREE seafloor map sources into the project, saved as GeoTIFF depth maps find_bumps.py opens.

  python -m hunter.fetch_maps bluetopo --lat 27.538056 --lon -82.869908 --radius 2000 [--dry-run]
  python -m hunter.fetch_maps ehydro --lat 27.76 --lon -82.62 --radius 1500 [--since 2015] [--dry-run]

bluetopo: NOAA's BlueTopo, one seamless "best depth we have" map of US waters cut into tiles (2-16 m squares),
    from the public AWS bucket noaa-ocs-nationalbathymetry-pds. Tiles touching the circle go into data\\bluetopo\\
    as-is: already meters, UTM, negative down, empty = NaN. Band 1 is elevation (the band depth_io reads), band 2
    uncertainty, band 3 which survey each square came from. Heights are on NAVD88 (a land datum), NOT the MLLW
    (low tide) of NOAA survey BAGs, so absolute depths differ by a few tenths of a meter; bump heights don't.
    BlueTopo mixes surveys and fills gaps by interpolation, so smooth areas may be guesses: check band 2.
ehydro: US Army Corps of Engineers channel surveys. Channels are re-surveyed every year or two, so the same spot
    shows up across years. Each survey's zip goes into data\\ehydro\\<SURVEY>\\ and its sounding points (feet,
    State Plane, positive = depth below MLLW) become <SURVEY>_<YYYY-MM-DD>_depth.tif: meters, negative down,
    UTM, 1-3 m squares keeping the SHALLOWEST reading in each (a wreck is the shallow thing), empty squares NaN.

--dry-run lists what would be downloaded (names, sizes) and downloads no maps. BlueTopo still keeps its tile
list (an 8 MB index of every tile) in data\\bluetopo\\_tile_scheme\\, because that is how tiles are found.
Files that already exist are skipped.
"""
import argparse
import re
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import CRS, Transformer
from rasterio.transform import from_origin
from scipy.spatial import cKDTree
from shapely.geometry import Point

from hunter.run_batch import download, fetch

BUCKET = "https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com"
SCHEME_PREFIX = "BlueTopo/_BlueTopo_Tile_Scheme/"
EHYDRO = "https://services7.arcgis.com/n1YM8pTrFmm7L4hs/arcgis/rest/services/eHydro_Survey_Data/FeatureServer/0"
FOOT_US = 1200 / 3937  # meters in one US survey foot
UNITS_M = {"us survey foot": FOOT_US, "international foot": 0.3048, "foot": 0.3048, "meter": 1.0, "metre": 1.0}
MIN_CELL_M, MAX_CELL_M = 1, 3
MAX_SQUARES = 30_000_000  # a long channel's box at 1 m can be 100M+ squares; bigger squares keep it near 120 MB


def circle(lat, lon, radius_m):
    """The circle as a shape in lon/lat (drawn in UTM meters so it is really round)."""
    p = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326")
    return p.to_crs(p.estimate_utm_crs()).buffer(radius_m).to_crs("EPSG:4326").iloc[0]


def remote_size_mb(url):
    """File size in MB the server reports (a HEAD request: asks without downloading), or None if it won't say."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as r:
            n = r.headers.get("Content-Length")
    except OSError:  # some servers refuse HEAD or are slow: the size is just unknown
        return None
    return int(n) / 1e6 if n else None


def get_all(todo, dry_run):
    """todo = [(url, destination file)]. Lists them; downloads the missing ones unless dry_run."""
    new = [(u, d) for u, d in todo if not d.exists()]
    print(f"{len(todo)} file(s) in the circle, {len(todo) - len(new)} already here, {len(new)} to download:")
    total = 0
    for url, dest in new:
        mb = remote_size_mb(url)
        total += mb or 0
        print(f"  {dest.name}  {f'{mb:.1f} MB' if mb is not None else 'size unknown'}")
    print(f"  about {total:.0f} MB in all")
    if dry_run:
        print("Dry run: nothing downloaded.")
        return
    for url, dest in new:
        dest.parent.mkdir(parents=True, exist_ok=True)
        download(url, dest)


# ---------- BlueTopo ----------

def latest_scheme_key():
    """Name of the newest BlueTopo tile list in the bucket (NOAA posts a fresh dated one when tiles change)."""
    with urllib.request.urlopen(f"{BUCKET}/?list-type=2&prefix={SCHEME_PREFIX}", timeout=60) as r:
        keys = re.findall(r"<Key>([^<]+\.gpkg)</Key>", r.read().decode("utf-8", "replace"))
    if not keys:
        raise RuntimeError(f"no BlueTopo tile list found in {BUCKET}/{SCHEME_PREFIX}")
    return max(keys)  # names end in _YYYYMMDD_HHMMSS, so the biggest name is the newest


def tile_scheme(folder):
    """The BlueTopo tile list (one outline + download link per tile), downloaded once and kept."""
    key = latest_scheme_key()
    path = folder / "_tile_scheme" / key.rsplit("/", 1)[-1]
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        print("Getting the BlueTopo tile list (index of all tiles, about 8 MB) ...")
        download(f"{BUCKET}/{key}", path)
    return gpd.read_file(path)


def bluetopo(lat, lon, radius_m, data_dir=Path("data"), dry_run=False):
    """Download BlueTopo tiles touching the circle. Returns the list of (url, file) it planned."""
    folder = Path(data_dir) / "bluetopo"
    tiles = tile_scheme(folder).to_crs("EPSG:4326")  # the circle is in lat/lon
    area = circle(lat, lon, radius_m)
    hit = tiles[tiles.intersects(area)]
    waiting = hit["GeoTIFF_Link"].isna()  # tiles NOAA has outlined but not delivered yet have no link
    if waiting.any():
        print(f"{waiting.sum()} tile(s) in the circle have no map yet: {', '.join(hit.loc[waiting, 'tile'])}")
    hit = hit[~waiting]
    todo = [(u, folder / u.rsplit("/", 1)[-1]) for u in hit["GeoTIFF_Link"]]
    for _, t in hit.iterrows():
        print(f"  tile {t['tile']}: {t['Resolution']} squares, UTM zone {t['UTM']}, delivered {t['Delivered_Date']}")
    get_all(todo, dry_run)
    return todo


# ---------- eHydro ----------

def ehydro_surveys(lat, lon, radius_m, since=None):
    """Corps channel surveys touching the circle, oldest first, with a 'date' column (YYYY-MM-DD)."""
    area = circle(lat, lon, radius_m)
    s = fetch(EHYDRO, area.bounds)
    if s.empty:  # nothing in the box (usual offshore): the server sends no columns at all
        return pd.DataFrame(columns=["date", "surveyjobidpk", "sdsfeaturename", "sourcedatalocation"])
    s = s[s.intersects(area)].copy()
    s["date"] = [datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d") for ms in s["surveydatestart"]]
    if since:
        s = s[s["date"].str[:4].astype(int) >= since]
    return s.sort_values(["date", "surveyjobidpk"]).reset_index(drop=True)


def pick(names, ending):
    """The zip member whose name ends with `ending` (case ignored), least deep in folders (the survey's own
    .XML, not the TIN's metadata.xml), or None."""
    found = [n for n in names if n.upper().endswith(ending.upper())]
    return min(found, key=lambda n: n.count("/")) if found else None


def read_points(zip_path):
    """Sounding points straight from an eHydro zip (nothing unpacked): x, y in the survey's CRS, elevation in
    meters (negative down), and that CRS. Uses the densest XYZ file there is (_FULL, then _A, then thinned)."""
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        xyz = pick(names, "_FULL.XYZ") or pick(names, "_A.XYZ") or pick(names, ".XYZ")
        prj, xml = pick(names, "_tin/prj.adf"), pick(names, ".XML")
        if xyz is None or prj is None:
            raise ValueError(f"{zip_path.name}: no .XYZ points or no _tin/prj.adf map projection inside")
        crs = CRS.from_wkt(z.read(prj).decode("utf-8", "replace"))
        # header lines like "Survey_Number==2026-180" turn into blanks and are dropped
        pts = pd.read_csv(z.open(xyz), sep=r"\s+", header=None, names=["x", "y", "z"], usecols=[0, 1, 2]
                          ).apply(pd.to_numeric, errors="coerce").dropna()
        meta = z.read(xml).decode("latin-1") if xml else ""
    if pts.empty:
        raise ValueError(f"{zip_path.name}: {xyz} has no readable x y z numbers")
    unit = re.search(r"<altunits>([^<]+)</altunits>", meta)
    if unit:  # the metadata says what unit the depths are in
        z_to_m = UNITS_M.get(unit.group(1).strip().lower())
        if z_to_m is None:
            raise ValueError(f"{zip_path.name}: depth unit '{unit.group(1)}' not understood")
    else:  # no metadata: the Corps writes depths in the same unit as the map coordinates
        z_to_m = crs.axis_info[0].unit_conversion_factor
        print(f"  no depth unit in the metadata, using the map's unit ({crs.axis_info[0].unit_name})")
    # eHydro depths are positive numbers below MLLW; if most are negative they are already elevations
    sign = -1 if pts["z"].median() > 0 else 1
    return pts["x"].to_numpy(), pts["y"].to_numpy(), sign * pts["z"].to_numpy() * z_to_m, crs


def grid_points(x, y, elev, cell):
    """Drop points into cell x cell squares (meters), keeping the HIGHEST elevation (= shallowest) per square.
    Squares with no point stay NaN. Returns (2D float32 array, rasterio transform)."""
    left, top = np.floor(x.min() / cell) * cell, np.ceil(y.max() / cell) * cell
    col, row = ((x - left) // cell).astype(int), ((top - y) // cell).astype(int)
    out = np.full((row.max() + 1, col.max() + 1), np.nan, "float32")
    np.fmax.at(out, (row, col), elev.astype("float32"))  # fmax ignores the starting NaN
    return out, from_origin(left, top, cell, cell)


def xyz_to_tif(zip_path, dest):
    """Turn an eHydro zip's points into a GeoTIFF depth map in UTM meters."""
    x, y, elev, crs = read_points(zip_path)
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(x.mean(), y.mean())
    utm = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326").estimate_utm_crs(datum_name="NAD83")
    ux, uy = Transformer.from_crs(crs, utm, always_xy=True).transform(x, y)
    spacing = np.median(cKDTree(np.c_[ux, uy]).query(np.c_[ux, uy], k=2)[0][:, 1])  # typical gap to a neighbor
    cell = int(min(MAX_CELL_M, max(MIN_CELL_M, np.ceil(spacing))))
    while (np.ptp(ux) / cell + 1) * (np.ptp(uy) / cell + 1) > MAX_SQUARES:  # keep a long survey's box in memory
        cell += 1
    grid, transform = grid_points(ux, uy, elev, cell)
    part = dest.with_name(dest.name + ".part")  # a crash mid-write must not leave a "finished" map
    with rasterio.open(part, "w", driver="GTiff", height=grid.shape[0], width=grid.shape[1], count=1,
                       dtype="float32", crs=utm.to_wkt(), transform=transform, nodata=np.nan, compress="deflate") as d:
        d.write(grid, 1)
        d.update_tags(VERTICAL_DATUM="MLLW (from the survey metadata)", SOURCE=zip_path.name)
    part.replace(dest)
    print(f"  made {dest.name}: {len(x):,} points, {cell} m squares, points {spacing:.1f} m apart, "
          f"{np.nanmin(grid):.1f} to {np.nanmax(grid):.1f} m")


def ehydro(lat, lon, radius_m, since=None, data_dir=Path("data"), dry_run=False):
    """List Corps surveys in the circle; download each zip and turn it into a dated depth map. Returns the list."""
    s = ehydro_surveys(lat, lon, radius_m, since)
    print(f"{len(s)} Corps survey(s) touch the circle" + (f" since {since}" if since else "") + ":")
    for _, r in s.iterrows():
        print(f"  {r['date']}  {r['surveyjobidpk']}  ({r['sdsfeaturename']})")
    folder = Path(data_dir) / "ehydro"
    todo = [(r["sourcedatalocation"], folder / r["surveyjobidpk"] / r["sourcedatalocation"].rsplit("/", 1)[-1])
            for _, r in s.iterrows()]
    get_all(todo, dry_run)
    if dry_run:
        return s
    for (_, r), (_, zp) in zip(s.iterrows(), todo):
        tif = zp.parent / f"{r['surveyjobidpk']}_{r['date']}_depth.tif"
        if not tif.exists():
            try:
                xyz_to_tif(zp, tif)
            except (ValueError, OSError, zipfile.BadZipFile) as e:  # one odd zip shouldn't stop the rest
                print(f"  skipped {r['surveyjobidpk']}: {e}")
    return s


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source", choices=["bluetopo", "ehydro"])
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)
    p.add_argument("--radius", type=float, required=True, help="circle radius in meters")
    p.add_argument("--since", type=int, help="ehydro only: skip surveys before this year")
    p.add_argument("--data", default="data", help="where files go (default data)")
    p.add_argument("--dry-run", action="store_true", help="only list what would be downloaded (BlueTopo still fetches its 8 MB tile list)")
    a = p.parse_args()
    if not (-90 <= a.lat <= 90 and -180 <= a.lon <= 180) or not 0 < a.radius <= 50_000:
        sys.exit("Use --lat -90..90, --lon -180..180 and a --radius between 1 and 50000 meters.")
    if a.source == "bluetopo":
        bluetopo(a.lat, a.lon, a.radius, Path(a.data), a.dry_run)
    else:
        ehydro(a.lat, a.lon, a.radius, a.since, Path(a.data), a.dry_run)
