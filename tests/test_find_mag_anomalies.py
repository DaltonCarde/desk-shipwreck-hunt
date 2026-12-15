"""Offline self-test for find_mag_anomalies.py on a fake magnetometer survey (two lines, MGD77T files)."""
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio.warp

from hunter.find_mag_anomalies import read_tracks, run

rng = np.random.default_rng(3)
X0, Y0, CRS = 560_000, 3_100_000, "EPSG:32617"  # off Melbourne, UTM 17N meters


def latlon(x, y):
    lon, lat = rasterio.warp.transform(CRS, "EPSG:4326", list(x), list(y))
    return np.round(lat, 7), np.round(lon, 7)


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    x = X0 + np.arange(0, 3000, 2.0)                        # line 1 runs east, a reading every 2 m
    s = x - X0
    mag = 47_000 + 0.05 * s + rng.normal(0, 0.3, len(s))     # slow rise across the area (rocks, daily change)
    mag += 30 * np.exp(-((s - 1000) / 8) ** 2) - 25 * np.exp(-((s - 1020) / 8) ** 2)  # iron: up then down
    mag += 40 * np.exp(-((s - 2200) / 150) ** 2)             # a wide hump from deeper rock: not an object
    mag[800] += 50                                           # one glitchy reading alone (at 1600 m)
    lat1, lon1 = latlon(x, np.full_like(x, Y0))
    lat2, lon2 = latlon(x, np.full_like(x, Y0 + 500))        # line 2, 500 m north: quiet
    rows = pd.DataFrame({"SURVEY_ID": "FAKE", "LAT": np.r_[lat1, lat2], "LON": np.r_[lon1, lon2],
                         "MAG_TOT": np.r_[mag, 47_000 + rng.normal(0, 0.3, len(x))].round(1), "MAG_RES": ""})
    rows.to_csv(d / "fake.m77t", sep="\t", index=False)
    (hlat,), (hlon,) = latlon([X0 + 1030], [Y0 + 20])        # a depth hit ~22 m from the iron
    pd.DataFrame({"survey": ["H1"], "rank": [3], "lat": [hlat], "lon": [hlon]}).to_csv(d / "hits.csv", index=False)
    (son,), (soff,) = latlon([X0 + 2600], [Y0 + 250])        # a sonar target far from any spike
    (d / "results" / "Hfake").mkdir(parents=True)
    pd.DataFrame({"rank": [1], "lat": [son], "lon": [soff]}).to_csv(d / "results/Hfake/sonar_targets.csv", index=False)

    import os
    here = os.getcwd()
    os.chdir(d)  # the sonar targets are looked up under results\
    try:
        a = run([d / "fake.m77t"], d / "mag.csv", d / "hits.csv")
    finally:
        os.chdir(here)
    assert len(a) == 1, a                                    # only the iron: not the hump, the glitch or line 2
    r = a.iloc[0]
    assert r.dipole and 45 < r.peak_to_peak_nT < 70 and r.width_m <= 60, r
    (ax,), (ay,) = rasterio.warp.transform("EPSG:4326", CRS, [r.lon], [r.lat])
    assert abs(ax - (X0 + 1010)) < 15 and abs(ay - Y0) < 3, (ax, ay)
    assert r.nearest_hit == "H1 #3" and r.nearest_hit_m < 40, r
    assert r.nearest_sonar == "" and np.isnan(r.nearest_sonar_m), r
    assert pd.read_csv(d / "mag.csv").shape[0] == 1

    (d / "bad.m77t").write_text("a\tb\n1\t2\n")
    try:
        read_tracks([d / "bad.m77t"])
        raise AssertionError("a file without LAT/LON/MAG columns must be refused")
    except ValueError as e:
        assert "MGD77T" in str(e)

    # an old cruise with a reading every 250 m: every reading stands alone, so it must warn instead of a quiet "0"
    xs = X0 + np.arange(0, 20_000, 250.0)
    la, lo = latlon(xs, np.full_like(xs, Y0))
    pd.DataFrame({"SURVEY_ID": "OLD", "LAT": la, "LON": lo, "MAG_TOT": 47_000.0, "MAG_RES": ""}).to_csv(
        d / "sparse.m77t", sep="\t", index=False)
    import contextlib
    import io
    import warnings
    out = io.StringIO()
    os.chdir(d)
    try:
        with contextlib.redirect_stdout(out), warnings.catch_warnings():
            warnings.simplefilter("error")  # no "Mean of empty slice" noise
            run([d / "sparse.m77t"], d / "mag_sparse.csv", d / "hits.csv")
    finally:
        os.chdir(here)
    assert "NOTE: 80 run(s) have readings more than" in out.getvalue(), out.getvalue()

print("SELF-TEST PASSED: found the iron dipole once, ignored the wide rock hump, the glitch and the quiet line, "
      "matched it to the nearby depth hit, and refused a bad file.")
