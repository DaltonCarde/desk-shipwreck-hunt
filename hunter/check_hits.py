"""Fact-check every hit in results/master_hits.csv. Read-only: the hunting scripts and the master list stay untouched.

For each hit it looks 1 km around (much wider than the hunter's 100 m skip, so a known wreck whose pin sits a few
hundred meters off, like the USS Thunderbolt's 380 m, still gets flagged) in:
  - NOAA chart pins (ENC Direct wrecks and obstructions)
  - Florida FWC artificial reefs
  - an archived copy of NOAA's retired AWOIS wreck list: a HINT only (old, rough positions), never counted as "known".
    Read from the frozen local copy data/reference/awois_snapshot.geojson when it exists (make it with --snapshot-awois).
and lists every other NOAA survey that ever covered the spot, so we know if a second boat passed over it.
If you keep a hand-filled list of old wreck reports in data/reference/history_clues.csv (copy examples/history_clues_example.csv;
fill rows from newspapers, Life-Saving Service reports, old charts, fishermen's hang lists), each hit also gets a
history_hint: the nearest report whose rough circle reaches it. Like AWOIS it is a HINT only and never counts as "known".
Then it prints the shortlist: nothing known within 1 km, at least 1 m tall, and boat-shaped (2x longer than wide).

Usage:  python -m hunter.check_hits   [--hits results/master_hits.csv] [--out results/master_hits_checked.csv] [--radius 1000]
        python -m hunter.check_hits --snapshot-awois      (save today's AWOIS copy locally, then check as usual)
"""
import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from hunter.run_batch import ENC, FWC, PIN_LAYERS, fetch

AWOIS = "https://services5.arcgis.com/HDRa0B57OVrv2E1q/arcgis/rest/services/Wrecks_and_Obstructions/FeatureServer/0"
AWOIS_SNAPSHOT = Path("data/reference/awois_snapshot.geojson")
SHORTLIST_MIN_HEIGHT_M, SHORTLIST_MIN_ASPECT = 1.0, 2.0
SURVEYS = ["https://gis.ngdc.noaa.gov/arcgis/rest/services/web_mercator/nos_hydro_dynamic/MapServer/1",  # digital data
           "https://gis.ngdc.noaa.gov/arcgis/rest/services/web_mercator/nos_hydro_dynamic/MapServer/2"]  # paper only
SOURCES = {"chart": [ENC.format(scale, n) for ids in PIN_LAYERS.values() for scale, n in ids.items()],
           "fwc": [FWC], "awois": [AWOIS]}
KNOWN = ("chart", "fwc")  # sources that make a hit "known"; AWOIS is only a hint
NAME_FIELDS = ["OBJNAM", "Name", "vesselTerm", "CATWRK", "CATOBS", "Description"]
FOCUS = ("H13351", "0.5 m", 1)  # summarized first
HISTORY_CLUES = Path("data/reference/history_clues.csv")
CLUE_COLUMNS = ["name", "year", "lat", "lon", "accuracy_m", "source", "note"]
CLUE_MARGIN_M = 100  # a little slack on top of each clue's own "how rough is this spot" circle


def save_awois_snapshot(path=AWOIS_SNAPSHOT, page=1000):
    """Download the whole archived AWOIS list once and freeze it locally, with its row count and today's date."""
    def ask(**params):
        q = urllib.parse.urlencode(dict(where="1=1", f="geojson", **params))
        with urllib.request.urlopen(f"{AWOIS}/query?{q}", timeout=120) as r:
            data = json.load(r)
        if "error" in data:
            raise RuntimeError(f"AWOIS: {data['error']}")
        return data

    total = ask(returnCountOnly="true")
    total = total.get("count", total.get("properties", {}).get("count"))
    feats = []
    while len(feats) < total:
        chunk = ask(outFields="*", outSR=4326, orderByFields="OBJECTID_1", resultOffset=len(feats),
                    resultRecordCount=page)["features"]
        if not chunk:
            break
        feats += chunk
    if len(feats) != total:
        raise RuntimeError(f"AWOIS snapshot got {len(feats)} of {total} rows; nothing saved")
    snap = {"type": "FeatureCollection",
            "snapshot": {"source": AWOIS, "rows": total, "date": date.today().isoformat(),
                         "note": "archived copy of NOAA's retired AWOIS list; positions can be rough"},
            "features": feats}
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")  # a half-written snapshot never looks like a real one
    part.write_text(json.dumps(snap), encoding="utf-8")
    part.replace(path)
    print(f"Saved {total} AWOIS rows to {path} ({snap['snapshot']['date']})")
    return path


_awois_local = None


def local_or_fetch(url, bbox):
    """AWOIS comes from the frozen local copy when there is one; everything else from the map services."""
    global _awois_local
    if url != AWOIS or not AWOIS_SNAPSHOT.exists():
        return fetch(url, bbox)
    if _awois_local is None:
        _awois_local = gpd.read_file(AWOIS_SNAPSHOT)
    w, s, e, n = bbox
    return _awois_local.cx[w:e, s:n]


def gather(urls, bbox, unique_shapes=True):
    """Every feature from these layers inside a lon/lat box. unique_shapes drops repeats (a pin can sit on two
    chart scales); survey outlines keep them, since two surveys can share one outline."""
    frames = [g for g in (local_or_fetch(u, bbox) for u in urls) if not g.empty]
    if not frames:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    g = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:4326")
    return g[~g.geometry.to_wkb().duplicated()] if unique_shapes else g


def label(row):
    """A short name for a pin, from whichever name field it has."""
    for f in NAME_FIELDS:
        v = row.get(f)
        if isinstance(v, str) and v.strip() and v.strip().upper() != "UNKNOWN":
            return v.strip()[:60]
    return "unnamed"


def survey_text(r):
    parts = ["depth map" if r.get("BAGS_EXIST") == "Y" else "old soundings" if r.get("DIGITAL_DATA") == "Yes"
             else "paper only"]
    parts += [name for field, name in (("SSSAB_EXISTS", "side-scan"), ("MBAB_EXISTS", "backscatter")) if r.get(field) == "Y"]
    year = r.get("SURVEY_YEAR")
    return f"{r['SURVEY_ID']} ({year if pd.notna(year) else '?'}: {', '.join(parts)})"


def check(hits, radius_m=1000, clues=None):
    """hits: a table with survey, lat, lon. Returns a copy with the fact-check columns added.
    clues: the history clue table (load_clues), or None to leave the history_hint column out."""
    km = f"{radius_m / 1000:g}km"
    pts = gpd.GeoDataFrame(hits, geometry=gpd.points_from_xy(hits.lon, hits.lat), crs="EPSG:4326")
    rows = {}
    for survey, group in pts.groupby("survey", sort=False):  # one lookup per survey, not per hit
        utm = group.estimate_utm_crs()
        local = group.to_crs(utm)
        bbox = tuple(local.buffer(radius_m).to_crs("EPSG:4326").total_bounds)
        found = {k: gather(urls, bbox).to_crs(utm) for k, urls in SOURCES.items()}
        w, s, e, n = group.total_bounds
        others = gather(SURVEYS, (w - 1e-5, s - 1e-5, e + 1e-5, n + 1e-5), unique_shapes=False).to_crs(utm)
        others = others[others["SURVEY_ID"] != survey] if not others.empty else others
        for i, p in local.geometry.items():
            row = {}
            for k, g in found.items():
                d = g.distance(p)
                row[f"{k}_within_{km}"] = int((d <= radius_m).sum())
                row[f"nearest_{k}_m"] = round(d.min()) if len(d) else None
                row[f"nearest_{k}"] = label(g.loc[d.idxmin()]) if len(d) else ""
            known = [row[f"nearest_{k}_m"] for k in KNOWN if row[f"nearest_{k}_m"] is not None]
            row["nearest_known_m"] = min(known) if known else None
            row[f"known_within_{km}"] = bool(known) and min(known) <= radius_m  # AWOIS never counts: hint only
            row["awois_hint"] = (f"AWOIS record {row['nearest_awois_m']} m away ({row['nearest_awois']})"
                                 if row["awois_within_" + km] else "")
            over = others[others.intersects(p)].drop_duplicates("SURVEY_ID") if not others.empty else others
            row["other_surveys"] = "; ".join(sorted(survey_text(r) for r in over.to_dict("records"))) or "none"
            rows[i] = row
    out = hits.join(pd.DataFrame.from_dict(rows, orient="index"))
    out["boat_score"] = boat_score(out)
    if clues is not None:  # added after the score on purpose: history is a hint, it never changes known or boat_score
        out["history_hint"] = [history_hint(la, lo, clues) for la, lo in zip(out["lat"], out["lon"])]
    return out


def load_clues(path):
    """The hand-filled history clue list, checked row by row. None when there is no file yet."""
    if not path.exists():
        return None
    clues = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in CLUE_COLUMNS if c not in clues.columns]
    if missing:
        raise ValueError(f"{path} is missing column(s) {', '.join(missing)}; copy the header from examples/history_clues_example.csv")
    for c in ("lat", "lon", "accuracy_m"):
        clues[c] = pd.to_numeric(clues[c], errors="coerce")  # words or blanks become NaN, which fails the check below
    bad = ~(clues["lat"].between(-90, 90) & clues["lon"].between(-180, 180) & (clues["accuracy_m"] > 0))
    if bad.any():
        i = bad.idxmax()
        raise ValueError(f"{path} line {i + 2} ({clues.at[i, 'name'] or 'no name'}): lat must be a number from -90 to "
                         "90, lon from -180 to 180, and accuracy_m a number of meters above 0")
    return clues


def meters_apart(lat1, lon1, lat2, lon2):
    """Distance over the round Earth (the haversine formula), in meters."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 6_371_000 * 2 * np.arcsin(np.sqrt(a))


def history_hint(lat, lon, clues):
    """The nearest clue whose rough circle reaches this spot, as one line of text; "" when none does."""
    d = meters_apart(lat, lon, clues["lat"], clues["lon"])
    reach = d <= clues["accuracy_m"] + CLUE_MARGIN_M
    if not reach.any():
        return ""
    i = d[reach].idxmin()
    c = clues.loc[i]
    return (f"{c['name']} ({c['year'] or '?'}, {c['source']}, ~{c['accuracy_m'] / 1000:.3g} km circle, "
            f"{d[i] / 1000:.1f} km away)")


def boat_score(t):
    """0-100: how boat-like a hit looks. Four parts, each 0-1:
    shape (30): 2x-6x longer than wide is full marks, fading to 0 at 1x (round) and 12x (skinny ridge);
    height (25): full at 1 m+; sonar (20): echo/shadow contrast, full at 10 (only if the hit has one);
    clear (25): full when chart pins, FWC reefs AND AWOIS records are all over 1 km away.
    A part a hit can't have (no sonar contrast; no height for a sonar-only hit) is left out and the rest rescaled."""
    def col(name):
        return pd.to_numeric(t[name], errors="coerce") if name in t else pd.Series(np.nan, index=t.index)
    aspect = col("length_m") / col("width_m")
    shape = np.where(aspect < 2, (aspect - 1).clip(0, 1), np.where(aspect <= 6, 1, ((12 - aspect) / 6).clip(0, 1)))
    height = col("bump_height_m").where(col("bump_height_m") > 0) / 1.0
    sonar = col("contrast") / 10
    nearest = pd.concat([col(f"nearest_{k}_m") for k in ("chart", "fwc", "awois")], axis=1).min(axis=1)
    clear = (nearest / 1000).fillna(1.0)  # nothing found at all = clear
    parts = pd.DataFrame({"shape": pd.Series(shape, index=t.index).where(aspect.notna()), "height": height,
                          "sonar": sonar, "clear": clear}).clip(0, 1)
    weight = pd.Series({"shape": 30, "height": 25, "sonar": 20, "clear": 25})
    have = parts.notna()
    return ((parts.fillna(0) * weight).sum(axis=1) / (have * weight).sum(axis=1).replace(0, np.nan) * 100).round()


def summary(row, km):
    lines = [f"{row['survey']} #{row['rank']} ({row['pass']} pass) at {row['lat']}, {row['lon']}:"]
    for k, what in (("chart", "chart pin"), ("fwc", "FWC reef"), ("awois", "AWOIS wreck")):
        dist = row[f"nearest_{k}_m"]
        lines.append(f"  nearest {what}: " + (f"{dist:.0f} m away ({row[f'nearest_{k}']}), {row[f'{k}_within_{km}']} within {km}"
                                               if pd.notna(dist) else "none nearby"))
    lines.append(f"  other surveys over this spot: {row['other_surveys']}")
    lines.append("  VERDICT: something known is within " + km if row[f"known_within_{km}"]
                 else f"  VERDICT: nothing known within {km}: still a mystery")
    if row["awois_hint"]:
        lines.append(f"  HINT (not counted): {row['awois_hint']}")
    if row.get("history_hint"):
        lines.append(f"  HISTORY HINT (not counted): {row['history_hint']}")
    return "\n".join(lines)


def boat_gps(lat, lon):
    """Degrees and decimal minutes, the way a boat GPS shows a spot: 28° 03.524' N, 080° 09.291' W."""
    def dm(v, width, pos, neg):
        d, m = divmod(abs(v) * 60, 60)
        return f"{int(d):0{width}d}° {m:06.3f}' {pos if v >= 0 else neg}"
    return f"{dm(lat, 2, 'N', 'S')}, {dm(lon, 3, 'E', 'W')}"


def shortlist(checked, km):
    """Nothing known within the radius, at least 1 m tall, and boat-shaped (2x longer than wide), tallest first."""
    if "bump_height_m" not in checked:  # sonar-only targets have no height, so none can make the 1 m+ rule
        return checked.iloc[0:0]
    keep = (~checked[f"known_within_{km}"].astype(bool) & (checked["bump_height_m"] >= SHORTLIST_MIN_HEIGHT_M)
            & (checked["length_m"] >= SHORTLIST_MIN_ASPECT * checked["width_m"]))
    return checked[keep].sort_values("bump_height_m", ascending=False)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hits", default="results/master_hits.csv", help="hit list to check (only read, never changed)")
    p.add_argument("--out", default="results/master_hits_checked.csv", help="where to save the checked copy")
    p.add_argument("--radius", type=float, default=1000, help="how far to look around each hit, meters (default 1000)")
    p.add_argument("--snapshot-awois", action="store_true", help=f"first save today's AWOIS list to {AWOIS_SNAPSHOT}")
    a = p.parse_args(argv)
    if not 100 <= a.radius <= 20000:
        sys.exit("--radius should be between 100 and 20000 meters.")
    if Path(a.out).resolve() == Path(a.hits).resolve():
        sys.exit("--out must be a different file: the hit list is never overwritten.")
    if not Path(a.hits).exists():
        sys.exit(f"Can't find the hit list: {a.hits}")
    hits = pd.read_csv(a.hits)
    if hits.empty:
        sys.exit(f"No hits to check yet in {a.hits}: nothing saved.")
    if not {"survey", "pass", "rank", "lat", "lon"} <= set(hits.columns):
        sys.exit(f"{a.hits} needs survey, pass, rank, lat and lon columns (like run_batch.py makes).")
    km = f"{a.radius / 1000:g}km"
    try:
        clues = load_clues(HISTORY_CLUES)
    except ValueError as e:  # also catches a broken or empty CSV file
        sys.exit(f"Problem in the history clue file, nothing saved: {e}")
    if clues is None:
        print(f"(No history clues yet: copy examples/history_clues_example.csv to {HISTORY_CLUES} and add old wreck reports "
              "to get a history_hint for each hit.)")
    try:
        if a.snapshot_awois:
            save_awois_snapshot()
        checked = check(hits, a.radius, clues)
    except (OSError, RuntimeError) as e:  # a map service is down or refused: say which, save nothing half-done
        sys.exit(f"Couldn't finish the fact-check, nothing saved: {e}")
    checked.to_csv(a.out, index=False)

    focus = checked[(checked["survey"] == FOCUS[0]) & (checked["pass"] == FOCUS[1]) & (checked["rank"] == FOCUS[2])]
    first = focus.iloc[0] if len(focus) else checked.iloc[0]
    print(summary(first, km))
    flagged = checked[checked[f"known_within_{km}"]]
    print(f"\n{len(flagged)} of {len(checked)} hits have something known within {km}:")
    for _, r in flagged.iterrows():
        k = min(KNOWN, key=lambda k: r[f"nearest_{k}_m"] if pd.notna(r[f"nearest_{k}_m"]) else 1e12)
        print(f"  {r['survey']} #{r['rank']} ({r['pass']}): {r[f'nearest_{k}']} {r[f'nearest_{k}_m']:.0f} m away")

    short = shortlist(checked, km)
    print(f"\nSHORTLIST: {len(short)} hits with nothing known within {km}, {SHORTLIST_MIN_HEIGHT_M:g}+ m tall, "
          f"{SHORTLIST_MIN_ASPECT:g}x longer than wide (tallest first)")
    if len(short):
        table = pd.DataFrame({
            "hit": short["survey"] + " #" + short["rank"].astype(str) + " (" + short["pass"] + ")",
            "lat, lon": short["lat"].map("{:.6f}".format) + ", " + short["lon"].map("{:.6f}".format),
            "boat GPS": [boat_gps(la, lo) for la, lo in zip(short["lat"], short["lon"])],
            "size": short["length_m"].map("{:.0f}".format) + " x " + short["width_m"].map("{:.0f}".format) + " m",
            "height": short["bump_height_m"].map("{:.2f} m".format),
            "depth": short["depth_m"].map("{:.1f} m".format),
            "nearest known": short["nearest_known_m"].map(lambda d: f"{d:.0f} m" if pd.notna(d) else "none"),
            "hint": short["awois_hint"].fillna("")})
        print(table.to_string(index=False))
    print(f"\nSaved {a.out} (the hit list itself was not changed)")
    return a.out


if __name__ == "__main__":
    main()
