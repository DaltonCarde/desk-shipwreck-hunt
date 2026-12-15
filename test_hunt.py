"""Offline self-test for hunt.py: fake survey outlines and fake helper scripts, so nothing is downloaded."""
import os
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import box

import hunt

LAT, LON = 28.06, -80.15
outlines = gpd.GeoDataFrame({
    "SURVEY_ID": ["H10001", "H10002", "H10003", "H10004", "W00123"],
    "BAGS_EXIST": ["Y", "Y", "N", "Y", "Y"],   # H10003 is paper only; W00123 isn't an H-survey
    "SURVEY_YEAR": [2020, 2021, 1950, 2022, 2019]},
    geometry=[box(-80.16, 28.05, -80.14, 28.07),   # over the spot, already hunted
              box(-80.20, 28.00, -80.12, 28.10),   # over the spot, new
              box(-80.16, 28.05, -80.14, 28.07),   # over the spot but no depth map
              box(-79.50, 28.50, -79.40, 28.60),   # far away
              box(-80.16, 28.05, -80.14, 28.07)], crs="EPSG:4326")
calls = []
hunt.gather = lambda urls, bbox, unique_shapes=True: outlines.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]
hunt.batch = lambda ids: calls.append(("batch", ids)) or (None, [])
hunt.check_main = lambda argv: calls.append(("check", argv)) or pd.read_csv(hunt.MASTER).assign(
    boat_score=[80, 40], known_within_1km=False).to_csv(hunt.CHECKED, index=False)
hunt.build = lambda: calls.append(("build",))

with tempfile.TemporaryDirectory() as d:
    here = os.getcwd()
    os.chdir(d)
    try:
        Path("results").mkdir()
        pd.DataFrame({"survey": ["H10001", "H10001"], "pass": "0.5 m", "rank": [1, 2],
                      "lat": [LAT + 0.001, 28.5], "lon": [LON, -79.0]}).to_csv(hunt.MASTER, index=False)
        assert [s[0] for s in hunt.surveys_in(LAT, LON, 3000)] == ["H10001", "H10002"]
        assert hunt.run(LAT, LON, 3000, dry_run=True) is None and calls == [], calls
        near = hunt.run(LAT, LON, 3000)
        assert calls == [("batch", ["H10002"]), ("check", []), ("build",)], calls  # H10001 skipped: done
        assert near.survey.tolist() == ["H10001"] and near["rank"].tolist() == [1], near  # far hit left out
        assert near.dist_m.iloc[0] < 150, near
        calls.clear()
        Path("results/H10002").mkdir()  # a folder alone (a hunt that crashed halfway) isn't "done"
        hunt.run(LAT, LON, 3000)
        assert calls[0] == ("batch", ["H10002"]), calls
        calls.clear()
        Path("results/H10002/nothing_survived.txt").write_text("x")  # finished, no hit survived: done
        hunt.run(LAT, LON, 3000)
        assert calls == [("check", []), ("build",)], calls
        calls.clear()
        hunt.run(LAT, LON, 3000, rehunt=True, max_surveys=1)
        assert calls[0] == ("batch", ["H10001"]), calls  # rehunt, closest first, only 1
    finally:
        os.chdir(here)
print("SELF-TEST PASSED: picked the two depth-map surveys over the spot, skipped the one already hunted, "
      "dry run touched nothing, listed only hits inside the circle, and --rehunt/--max-surveys worked.")
