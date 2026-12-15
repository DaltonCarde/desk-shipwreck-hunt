"""One command for a whole hunt around a spot:

  python hunt.py --lat 27.5381 --lon -82.8699 --radius 5000

1. finds NOAA surveys with a depth map (BAG) inside the circle,
2. hunts the ones not hunted yet (run_batch.py: download, hunt, report cards, results\\master_hits.csv),
3. fact-checks every hit (check_hits.py: chart pins, FWC reefs, AWOIS, boat_score),
4. looks for magnetic spikes if there are magnetometer files in data\\mag\\ (find_mag_anomalies.py),
5. with --grade, lets the local vision AI grade the cards (grade_cards.py, LM Studio must be running),
6. rebuilds results\\index.html and prints the best hits inside the circle.

--dry-run only shows which surveys it would hunt. Downloads can be big (hundreds of MB per survey), so at most
--max-surveys (default 3) new surveys are hunted per run, closest first.
"""
import argparse
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from hunter import find_mag_anomalies
from hunter import grade_cards
from hunter.check_hits import SURVEYS, gather, main as check_main, survey_text
from hunter.make_index import build
from hunter.run_batch import NOTHING, batch

MASTER, CHECKED = Path("results/master_hits.csv"), Path("results/master_hits_checked.csv")


def circle(lat, lon, radius_m):
    """The circle as a shape in UTM meters, and that UTM system."""
    p = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326")
    utm = p.estimate_utm_crs()
    return p.to_crs(utm).buffer(radius_m).iloc[0], utm


def surveys_in(lat, lon, radius_m):
    """NOAA surveys with a depth map touching the circle, closest first: [(id, description, distance m)]."""
    area, utm = circle(lat, lon, radius_m)
    found = gather(SURVEYS, tuple(gpd.GeoSeries([area], crs=utm).to_crs("EPSG:4326").total_bounds),
                   unique_shapes=False)
    if found.empty:
        return []
    found = found.to_crs(utm)
    if "BAGS_EXIST" not in found:
        raise RuntimeError("NOAA's survey list came back without its BAGS_EXIST column; can't tell which have depth maps.")
    found = found[found.intersects(area) & (found.BAGS_EXIST == "Y")
                  & found.SURVEY_ID.str.fullmatch(r"H\d{5}")]
    centre = area.centroid
    out = {}
    for r in found.to_dict("records"):
        d = r["geometry"].distance(centre)
        if r["SURVEY_ID"] not in out or d < out[r["SURVEY_ID"]][2]:
            out[r["SURVEY_ID"]] = (r["SURVEY_ID"], survey_text(r), round(d))
    return sorted(out.values(), key=lambda s: s[2])


def hits_inside(csv, lat, lon, radius_m):
    if not Path(csv).exists():
        return pd.DataFrame()
    h = pd.read_csv(csv)
    if h.empty:
        return h
    area, utm = circle(lat, lon, radius_m)
    pts = gpd.GeoSeries(gpd.points_from_xy(h.lon, h.lat), crs="EPSG:4326").to_crs(utm)
    inside = pts.within(area).to_numpy()
    return h[inside].assign(dist_m=pts[inside].distance(area.centroid).round().to_numpy())


def run(lat, lon, radius_m, rehunt=False, dry_run=False, grade=False, max_surveys=3):
    found = surveys_in(lat, lon, radius_m)
    done = set(pd.read_csv(MASTER).survey) if MASTER.exists() else set()
    done |= {s[0] for s in found if (MASTER.parent / s[0] / NOTHING).exists()}  # finished, but nothing survived
    todo = [s for s in found if rehunt or s[0] not in done]
    now = {s[0] for s in todo[:max_surveys]}
    print(f"{len(found)} NOAA survey(s) with a depth map inside {radius_m:g} m of {lat}, {lon}:")
    for sid, text, d in found:
        state = ("hunt now" if sid in now else "already hunted" if sid in done and not rehunt
                 else f"later (over --max-surveys {max_surveys})")
        print(f"  {text}, {d} m from the middle: {state}")
    if dry_run:
        print("Dry run: nothing downloaded or hunted.")
        return None
    if now:
        _, failed = batch([s[0] for s in todo[:max_surveys]])
        if failed:
            print(f"These surveys failed and were skipped: {', '.join(failed)}")
    if not MASTER.exists() or pd.read_csv(MASTER).empty:
        print("No hits yet anywhere, so there is nothing to fact-check.")
        return pd.DataFrame()
    check_main([])
    mag_files = sorted(Path("data/mag").glob("*.m77t"))
    if mag_files:
        find_mag_anomalies.run(mag_files)
    if grade:
        try:
            grade_cards.run(grade_cards.page_cards())
        except (OSError, ValueError) as e:  # the page still gets rebuilt without new grades
            print(f"Card grading skipped: {e}")
    build()
    near = hits_inside(CHECKED, lat, lon, radius_m)
    print(f"\n{len(near)} hits inside the circle (best boat_score first):")
    if len(near):
        cols = ["survey", "rank", "lat", "lon", "bump_height_m", "length_m", "width_m", "boat_score",
                "known_within_1km", "dist_m"]
        print(near.sort_values("boat_score", ascending=False)[[c for c in cols if c in near]].head(15)
              .to_string(index=False))
    mags = hits_inside("results/mag_anomalies.csv", lat, lon, radius_m)
    if len(mags):
        print(f"\n{len(mags)} magnetic spikes inside the circle:")
        print(mags.head(10).to_string(index=False))
    print("\nOpen results\\index.html to see the cards.")
    return near


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)
    p.add_argument("--radius", type=float, default=5000, help="meters (default 5000)")
    p.add_argument("--rehunt", action="store_true", help="hunt surveys again even if already in the master list")
    p.add_argument("--dry-run", action="store_true", help="only list the surveys, download nothing")
    p.add_argument("--grade", action="store_true", help="grade the cards with the local vision AI (LM Studio)")
    p.add_argument("--max-surveys", type=int, default=3, help="most new surveys to hunt in one run (default 3)")
    a = p.parse_args()
    if not (-90 <= a.lat <= 90 and -180 <= a.lon <= 180):
        sys.exit("--lat must be -90..90 and --lon -180..180 (latitude first, west is negative).")
    if not 100 <= a.radius <= 50_000:
        sys.exit("--radius should be between 100 and 50000 meters.")
    if not 1 <= a.max_surveys <= 20:
        sys.exit("--max-surveys should be between 1 and 20.")
    try:
        run(a.lat, a.lon, a.radius, a.rehunt, a.dry_run, a.grade, a.max_surveys)
    except (OSError, RuntimeError, ValueError) as e:
        sys.exit(f"Hunt stopped: {e}")
