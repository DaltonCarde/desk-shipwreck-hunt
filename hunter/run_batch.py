"""Hunt several NOAA surveys in one go.

For each survey ID it: downloads the depth map + sonar picture (only if missing from data\\<ID>\\),
traces the real mapped outline, fetches chart pins + Florida's artificial reefs inside it (plus a
100 m rim), hunts at 0.5 m (backup pass at 0.3 m for tight boat-sized blobs if nothing survives),
draws a report card for up to 3 survivors, and adds every survivor to results\\master_hits.csv.

    python -m hunter.run_batch H13287 H13283
"""
import argparse
import json
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio.enums import Resampling
from rasterio.features import shapes
from rasterio.warp import transform_bounds
from rasterio.windows import Window
from rasterio.windows import bounds as window_bounds
from shapely.geometry import shape
from shapely.ops import unary_union

from hunter.depth_io import open_depth
from hunter.find_bumps import merge_close
from hunter.find_bumps import run as hunt
from hunter.inspect_bump import inspect

ARCHIVE = "https://data.ngdc.noaa.gov/platforms/ocean/nos/coast"
ENC = "https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_{}/MapServer/{}"
FWC = "https://gis.myfwc.com/mapping/rest/services/Open_Data/Artificial_Reef_Locations_in_Florida/MapServer/12"
PIN_LAYERS = {  # chart layer numbers on the "approach" and "coastal" chart scales
    "wrecks": {"approach": 39, "coastal": 33}, "wreck_areas": {"approach": 163, "coastal": 120},
    "obstruction_points": {"approach": 36, "coastal": 30}, "obstruction_lines": {"approach": 103, "coastal": 78},
    "obstruction_areas": {"approach": 161, "coastal": 118}}
PASSES = [("0.5 m", dict(min_height_m=0.5, max_length_m=60, max_width_m=25)),
          ("0.3 m", dict(min_height_m=0.3, max_length_m=25, max_width_m=12))]  # backup: tight boat-sized blobs
EDGE_BUFFER_M, PIN_SKIP_M, RIM_M, CARDS_PER_SURVEY = 12, 100, 100, 3
NOTHING = "nothing_survived.txt"  # left in results\<ID>\ when a finished hunt kept no hits (hunt.py reads it)
TOP_N, MERGE_DIST_M = 10, 25  # same as hunt_tiled's defaults
# maps bigger than this get scanned in overlapping tiles; hunting needs ~45 bytes a square, so 11M stays under ~0.5 GB
MAX_CELLS, TILE_PX, OVERLAP_M = 11_000_000, 3000, 300
REF = ("H13283 charted wreck", 29.329587, -84.917205,
       "data/H13283/H13283_MB_2m_MLLW_1of1.bag", "data/H13283/H13283_MBAB_2m_400kHz_1of1.tif")
ROUND = {"lat": 6, "lon": 6, "bump_height_m": 2, "depth_m": 1, "length_m": 0, "width_m": 0, "dist_to_known_m": 0}


def survey_url(sid):
    lo = (int(sid[1:]) - 1) // 2000 * 2000 + 1  # NOAA files surveys in folders of 2000
    return f"{ARCHIVE}/H{lo:05d}-H{lo + 1999:05d}/{sid}"


def remote_files(url):
    """{file name: size in MB} from a NOAA archive folder page."""
    with urllib.request.urlopen(url + "/", timeout=60) as r:
        text = re.sub(r"<[^>]+>", " ", r.read().decode("utf-8", "replace"))
    unit = {"": 1e-6, "K": 1e-3, "M": 1, "G": 1e3}
    found = re.findall(r"(\S+\.(?:bag|tiff?))\s+\d{4}-\d\d-\d\d \d\d:\d\d\s+([\d.]+)([KMG]?)", text)
    return {name: float(size) * unit[u] for name, size, u in found}


def download(url, dest):
    print(f"  downloading {dest.name} ...")
    part = dest.with_name(dest.name + ".part")  # half-finished downloads never look like real files
    with urllib.request.urlopen(url, timeout=120) as r, open(part, "wb") as f:
        want = int(r.headers.get("Content-Length") or -1)
        shutil.copyfileobj(r, f, 1 << 20)
    got = part.stat().st_size
    if want >= 0 and got != want:  # a dropped connection can end quietly, leaving half a file
        part.unlink()
        raise OSError(f"{dest.name}: got {got:,} of {want:,} bytes (connection dropped); run again to retry")
    part.replace(dest)


def get_files(sid, folder):
    """Depth map (biggest MLLW grid) and sonar picture (backscatter, else side-scan). Downloads what's missing."""
    folder.mkdir(parents=True, exist_ok=True)

    def local(pattern):
        hits = [p for p in folder.glob(pattern) if p.suffix.lower() in (".bag", ".tif", ".tiff")]
        return max(hits, key=lambda p: p.stat().st_size) if hits else None

    depth, sonar = local("*MLLW*"), local("*MBAB*") or local("*SSS*")
    url = survey_url(sid)
    if depth is None:
        maps = {k: v for k, v in remote_files(f"{url}/BAG").items() if "MLLW" in k and k.endswith(".bag")}
        if not maps:
            raise RuntimeError(f"no MLLW depth map in {url}/BAG")
        name = max(maps, key=maps.get)
        depth = folder / name
        download(f"{url}/BAG/{name}", depth)
    if sonar is None:
        for sub in ("MBAB", "TIFF"):
            try:
                pics = remote_files(f"{url}/{sub}")
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    continue  # this survey has no such folder
                raise
            if pics:
                name = max(pics, key=pics.get)
                sonar = folder / name
                download(f"{url}/{sub}/{name}", sonar)
                break
        else:
            print("  no sonar picture for this survey: report cards will show depth only")
    return depth, sonar


def outline(depth_path, step=8):
    """The real mapped area (where the depth map has data), in the map's own meters."""
    with open_depth(depth_path) as s:
        h, w = max(s.height // step, 1), max(s.width // step, 1)
        a = s.read(1, out_shape=(h, w), resampling=Resampling.nearest, masked=True)
        t = s.transform * s.transform.scale(s.width / w, s.height / h)
        b, crs = s.bounds, s.crs
    has = (~np.ma.getmaskarray(a)).astype("uint8")
    area = unary_union([shape(g) for g, _ in shapes(has, mask=has.astype(bool), transform=t)]).buffer(0)
    print(f"  real mapped area {area.area / 1e6:.1f} km2 = {100 * area.area / ((b.right - b.left) * (b.top - b.bottom)):.0f}% "
          f"of its outer rectangle")
    return gpd.GeoSeries([area], crs=crs)


def fetch(url, bbox):
    """Everything in one ArcGIS layer inside a lon/lat box."""
    q = urllib.parse.urlencode(dict(geometry=",".join(map(str, bbox)), geometryType="esriGeometryEnvelope", inSR=4326,
                                    spatialRel="esriSpatialRelIntersects", outFields="*", outSR=4326, f="geojson"))
    with urllib.request.urlopen(f"{url}/query?{q}", timeout=60) as r:
        data = json.load(r)
    if "error" in data:
        raise RuntimeError(f"{url}: {data['error']}")
    if data.get("exceededTransferLimit") or data.get("properties", {}).get("exceededTransferLimit"):
        raise RuntimeError(f"{url}: the server cut the list short (too many items in this box), "
                           "so some known spots would be missing")
    return gpd.GeoDataFrame.from_features(data["features"], crs="EPSG:4326")


def fetch_pins(area, out):
    """Save chart wrecks/obstructions and FWC reefs that touch `area`. Returns the saved files."""
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.geojson"):
        old.unlink()  # stale pins from an earlier run must not linger
    shape_ = area.to_crs("EPSG:4326").iloc[0]
    layers = {kind: [ENC.format(scale, n) for scale, n in ids.items()] for kind, ids in PIN_LAYERS.items()}
    layers["fwc_reefs"] = [FWC]
    saved = []
    for kind, urls in layers.items():
        frames = [g for g in (fetch(u, shape_.bounds) for u in urls) if not g.empty]
        g = pd.concat(frames, ignore_index=True) if frames else gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
        g = g[g.intersects(shape_)]
        print(f"  {kind}: {len(g)}")
        if len(g):
            saved.append(out / f"{kind}.geojson")
            g.to_file(saved[-1])
    return saved


def hunt_tiled(depth, pins, out_dir, top_n=10, merge_dist_m=25, **knobs):
    """Same as find_bumps.run, but a map with more than MAX_CELLS squares (like a long diagonal strip in a
    huge rectangle) is scanned in overlapping tiles, skipping empty ones, so it fits in memory."""
    with open_depth(depth) as s:
        w, h, t, crs = s.width, s.height, s.transform, s.crs
        if w * h <= MAX_CELLS:
            return hunt(depth, pins, out_dir, top_n=top_n, merge_dist_m=merge_dist_m, **knobs)
        pad = int(OVERLAP_M / (abs(s.res[0]) * (111_320 if crs.is_geographic else 1)))  # overlap in squares
        tiles = [Window(c - pad, r - pad, TILE_PX + 2 * pad, TILE_PX + 2 * pad).intersection(Window(0, 0, w, h))
                 for r in range(0, h, TILE_PX) for c in range(0, w, TILE_PX)]
        full = [win for win in tiles if s.read_masks(1, window=win).any()]
    print(f"  big map ({w} x {h} squares): scanning {len(full)} tiles, skipping {len(tiles) - len(full)} empty ones")
    found = []
    for i, win in enumerate(full):
        print(f"  tile {i + 1} of {len(full)}")
        box = transform_bounds(crs, "EPSG:4326", *window_bounds(win, t))
        found.append(hunt(depth, pins, out_dir / f"tile_{i + 1}", top_n=10 ** 9, box=box, merge_dist_m=merge_dist_m,
                          **knobs))
    hits = merge_ranked(found, merge_dist_m, top_n)
    if len(hits):
        hits.round(ROUND).to_csv(out_dir / "mystery_bumps.csv", index=False)
        print(f"  merged the tiles: top {len(hits)} saved to {out_dir / 'mystery_bumps.csv'}")
    return hits


def merge_ranked(found, merge_dist_m, top_n):
    """Join hit tables (overlapping tiles or map pieces): the same bump seen twice counts once. Top top_n, ranked."""
    found = [f for f in found if len(f)]
    if not found:
        return pd.DataFrame()
    hits = pd.concat(found, ignore_index=True)
    pts = gpd.GeoSeries(gpd.points_from_xy(hits["lon"], hits["lat"]), crs="EPSG:4326")
    xy = pts.to_crs(pts.estimate_utm_crs())
    hits["row"], hits["col"] = xy.y.to_numpy(), xy.x.to_numpy()  # meters, so merge_close's px_m is 1
    if merge_dist_m:
        hits = merge_close(hits, 1, merge_dist_m)
    hits = hits.nlargest(top_n, "bump_height_m").drop(columns=["row", "col"])
    hits["rank"] = range(1, len(hits) + 1)
    return hits.reset_index(drop=True)


def hunt_survey(sid, data_dir, results_dir, ref):
    print(f"\n===== {sid} =====")
    depth, sonar = get_files(sid, data_dir / sid)
    # every downloaded MLLW piece gets hunted (big surveys come in several), not just the biggest
    pieces = sorted(p for p in (data_dir / sid).glob("*MLLW*") if p.suffix.lower() in (".bag", ".tif", ".tiff"))
    outs = [outline(p) for p in pieces]
    area = gpd.GeoSeries([unary_union([o.to_crs(outs[0].crs).iloc[0] for o in outs])], crs=outs[0].crs)
    pins = fetch_pins(area.buffer(RIM_M), data_dir / sid / "wrecks")
    for label, knobs in PASSES:
        print(f"  --- {label} pass")
        out = results_dir / sid / f"pass_{label.split()[0]}"
        found = []
        for p in pieces:
            if len(pieces) > 1:
                print(f"  piece {p.name}")
            hits = hunt_tiled(p, pins, out / p.stem if len(pieces) > 1 else out, min_distance_m=PIN_SKIP_M,
                              edge_buffer_m=EDGE_BUFFER_M, **knobs)
            found.append(hits.assign(depth_file=str(p)) if len(hits) else hits)
        top = found[0] if len(pieces) == 1 else merge_ranked(found, MERGE_DIST_M, TOP_N)
        if len(top):
            break
    for old in (results_dir / sid).glob("card_*.png"):
        old.unlink()  # only now: a hunt that crashed above keeps its old cards (its old rows stay in the master list)
    (results_dir / sid / NOTHING).unlink(missing_ok=True)
    if not len(top):
        (results_dir / sid / NOTHING).write_text("This survey was hunted and no hit survived the filters.\n")
        return pd.DataFrame()
    top = top.round(ROUND)
    top.insert(0, "pass", label)
    top.insert(0, "survey", sid)
    cards = []
    for _, b in top.head(CARDS_PER_SURVEY).iterrows():
        spots = [(f"{sid} #{b['rank']} ({label} pass)", b["lat"], b["lon"])] + ([ref] if ref else [])
        cards.append(str(inspect(b["depth_file"], spots, sonar and str(sonar),
                                 out=results_dir / sid / f"card_{b['rank']}.png")))
    top["card"] = cards + [""] * (len(top) - len(cards))
    return top.drop(columns="depth_file")


def batch(surveys, data_dir=Path("data"), results_dir=Path("results"), ref=REF):
    """Hunt each survey; merge survivors into results_dir/master_hits.csv. Returns (master table, failed IDs)."""
    if ref and not all(Path(f).exists() for f in ref[3:]):
        print(f"NOTE: comparison files for '{ref[0]}' not found, so report cards will show the hit only.")
        ref = None
    hits, done, failed = [], [], []
    for sid in surveys:
        try:
            hits.append(hunt_survey(sid, Path(data_dir), Path(results_dir), ref))
            done.append(sid)
        except (Exception, SystemExit) as e:  # one bad survey (network, odd file) shouldn't stop the rest
            print(f"  FAILED {sid}: {e}")
            failed.append(sid)
    master_csv = Path(results_dir) / "master_hits.csv"
    old = pd.read_csv(master_csv) if master_csv.exists() else pd.DataFrame(columns=["survey"])
    keep = [f for f in [old[~old["survey"].isin(done)], *hits] if not f.empty]  # empty frames turn ranks into 1.0
    master = pd.concat(keep, ignore_index=True) if keep else old.iloc[0:0]
    master_csv.parent.mkdir(parents=True, exist_ok=True)
    part = master_csv.with_name(master_csv.name + ".part")
    master.to_csv(part, index=False)
    part.replace(master_csv)  # a crash mid-write can't leave a cut-off master list
    print(f"\nMaster list: {len(master)} hits in {master_csv}" + (f". FAILED: {', '.join(failed)}" if failed else ""))
    return master, failed


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("surveys", nargs="+", help="NOAA survey IDs, like H13287")
    p.add_argument("--data", default="data", help="where survey files live (default data)")
    p.add_argument("--results", default="results", help="where results go (default results)")
    a = p.parse_args()
    ids = [s.upper() for s in a.surveys]
    bad = [s for s in ids if not re.fullmatch(r"H\d{5}", s)]
    if bad:
        sys.exit(f"Survey IDs look like H13287 (H + 5 digits). Not understood: {', '.join(bad)}")
    _, failed = batch(ids, Path(a.data), Path(a.results))
    sys.exit(1 if failed else 0)
