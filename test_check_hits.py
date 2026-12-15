"""Offline self-check for check_hits.py. Run:  python test_check_hits.py

Hit A has a chart wreck 380 m away (like the USS Thunderbolt's shifted pin): it must be flagged.
Hit B is 5.5 km from everything: it must stay a mystery. A 2010 survey with side-scan covers both,
and the hits' own survey must not be listed as "another" survey. The hit list must not change.
"""
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, box

import check_hits

LAT, LON = 28.0, -80.0


def fake_fetch(url, bbox):
    if url in check_hits.SOURCES["chart"][:1]:
        return gpd.GeoDataFrame({"CATWRK": ["non-dangerous wreck"]}, geometry=[Point(LON, LAT + 380 / 111_320)],
                                crs="EPSG:4326")
    if url == check_hits.SURVEYS[0]:
        return gpd.GeoDataFrame({"SURVEY_ID": ["H99998", "H11111"], "SURVEY_YEAR": [2021, 2010],
                                 "BAGS_EXIST": ["Y", "Y"], "SSSAB_EXISTS": ["Y", "Y"], "MBAB_EXISTS": [None, None],
                                 "DIGITAL_DATA": ["Yes", "Yes"]},
                                geometry=[box(-80.1, 27.9, -79.9, 28.1)] * 2, crs="EPSG:4326")
    return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")


def online_awois(url, bbox):
    raise AssertionError("AWOIS must come from the local snapshot when it exists")


check_hits.fetch = lambda url, bbox: online_awois(url, bbox) if url == check_hits.AWOIS else fake_fetch(url, bbox)
with tempfile.TemporaryDirectory() as tmp:
    hits_csv, out_csv = Path(tmp) / "master_hits.csv", Path(tmp) / "checked.csv"
    # frozen AWOIS copy: one old record 300 m from hit B, which must stay a hint, never "known"
    check_hits.AWOIS_SNAPSHOT = Path(tmp) / "awois_snapshot.geojson"
    gpd.GeoDataFrame({"vesselTerm": ["OLD SCHOONER"]}, geometry=[Point(LON, LAT + 0.05 + 300 / 111_320)],
                     crs="EPSG:4326").to_file(check_hits.AWOIS_SNAPSHOT, driver="GeoJSON")
    pd.DataFrame({"survey": ["H99998", "H99998"], "pass": ["0.5 m", "0.5 m"], "rank": [1, 2],
                  "lat": [LAT, LAT + 0.05], "lon": [LON, LON], "bump_height_m": [2.0, 1.5],
                  "length_m": [14, 16], "width_m": [6, 5], "depth_m": [30, 31]}).to_csv(hits_csv, index=False)
    before = hits_csv.read_bytes()
    check_hits.main(["--hits", str(hits_csv), "--out", str(out_csv)])
    assert hits_csv.read_bytes() == before, "the hit list must never change"
    t = pd.read_csv(out_csv)
    a, b = t.iloc[0], t.iloc[1]
    assert bool(a["known_within_1km"]) and abs(a["nearest_chart_m"] - 380) <= 5, f"hit A: {a.to_dict()}"
    assert a["nearest_chart"] == "non-dangerous wreck", a["nearest_chart"]
    assert not bool(b["known_within_1km"]) and b["chart_within_1km"] == 0, f"hit B: {b.to_dict()}"
    assert a["other_surveys"] == "H11111 (2010: depth map, side-scan)", a["other_surveys"]
    assert abs(b["nearest_awois_m"] - 300) <= 5 and "OLD SCHOONER" in b["awois_hint"], b["awois_hint"]
    short = check_hits.shortlist(t, "1km")
    assert short["rank"].tolist() == [2], f"only the far, boat-shaped hit B makes the shortlist: {short['rank'].tolist()}"
    assert check_hits.boat_gps(27.538056, -82.869908) == "27° 32.283' N, 082° 52.194' W", "boat GPS format"

    assert "boat_score" in t.columns, "check() adds the boat score"

# boat score: a tall boat-shaped hit far from everything beats a round one, a short one, and one next to a pin
s = check_hits.boat_score(pd.DataFrame({
    "length_m": [30, 10, 30, 30, 30, 40],
    "width_m": [8, 10, 8, 8, 8, 10],
    "bump_height_m": [2.0, 2.0, 0.4, 2.0, 0, 0],  # last two: sonar-only hits have no height
    "contrast": [None, None, None, None, 12, 3],
    "nearest_chart_m": [None, None, None, 150, None, None],
    "nearest_fwc_m": [5000, None, None, None, None, None],
    "nearest_awois_m": [2500, None, None, None, None, None]}))
assert s.tolist()[0] == 100, s.tolist()                  # boat-shaped, tall, clear of everything
assert s[1] < s[0] and s[2] < s[0] and s[3] < s[0], s.tolist()  # round / short / 150 m from a chart pin
assert s[4] == 100 and s[5] < s[4], s.tolist()           # sonar-only: strong echo beats weak echo
assert s.between(0, 100).all(), s.tolist()
sonar_only = pd.DataFrame({"survey": ["S"], "rank": [1], "known_within_1km": [False], "length_m": [30], "width_m": [8]})
assert check_hits.shortlist(sonar_only, "1km").empty  # a sonar list (no heights) used to crash the printout

print("\nSELF-TEST PASSED: flagged the shifted pin at 380 m, kept the far hit (AWOIS only as a hint), listed the "
      "other survey, made the shortlist, didn't touch the hit list, and scored boats 0-100.")
