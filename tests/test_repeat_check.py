"""Offline self-test for repeat_check.py: three made-up depth maps from different years over two made-up hits."""
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform

from hunter import repeat_check
CRS, X0, Y0 = "EPSG:32617", 500_000, 3_000_000
(lon_a, lon_b), (lat_a, lat_b) = transform(CRS, "EPSG:4326", [X0 + 100, X0 + 300], [Y0 - 100, Y0 - 100])


def save(path, bump_at_a, sign=-1, base=-15.0):
    """A 400 x 200 m map, 1 m squares; optionally a 3 m tall box at hit A. sign=+1 for positive-up LiDAR heights."""
    z = np.full((200, 400), base, "float32") + np.random.default_rng(1).normal(0, 0.05, (200, 400)).astype("float32")
    if bump_at_a:
        z[95:105, 96:104] += 3
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", width=400, height=200, count=1, dtype="float32", nodata=-9999,
                       crs=CRS, transform=from_origin(X0, Y0, 1, 1)) as w:
        w.write(z if sign < 0 else z + 30, 1)


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    save(d / "data" / "H99990" / "H99990_MB_1m_MLLW_1of1.tif", True)                  # the survey that found it
    save(d / "data" / "ehydro" / "TP_01" / "TP_01_2019-05-02_depth.tif", True)      # still there in 2019
    save(d / "data" / "lidar" / "2023_FL_BareEarth_1mGrid.tif", False, sign=1)       # gone in 2023 (sand moved?)
    save(d / "data" / "H99990" / "H99990_SSSAB_1m_455kHz_1of1.tif", True)            # sonar picture: not a depth map
    maps = repeat_check.find_maps(d / "data")
    assert sorted(m.name for m in maps) == ["2023_FL_BareEarth_1mGrid.tif", "H99990_MB_1m_MLLW_1of1.tif",
                                            "TP_01_2019-05-02_depth.tif"], maps  # not the SSSAB sonar picture
    assert repeat_check.year_of("TP_01_2019-05-02_depth.tif") == "2019" and repeat_check.year_of("H13177.bag") == ""

    hits = pd.DataFrame({"survey": ["H99990", "H99990", "H99990"], "pass": "0.5 m", "rank": [1, 2, 3],
                         "lat": [lat_a, lat_b, 10.0], "lon": [lon_a, lon_b, -50.0]})  # hit 3 is off every map
    hits.to_csv(d / "hits.csv", index=False)
    t = repeat_check.run(d / "hits.csv", maps, d / "repeat_check.csv")
    a, b, off = t.iloc[0], t.iloc[1], t.iloc[2]
    assert a.maps_covering == 3 and a.looks_covering == 3 and a.looks_seen == 2, a  # H99990 + 2019; 2023 flat
    assert a.years_seen == "2019", a
    assert "(2023): 0." in a.detail and "(2019): 3." in a.detail, a.detail  # ~0 m in 2023, ~3 m in 2019
    assert b.maps_covering == 3 and b.looks_seen == 0, b                                # plain sand everywhere
    assert off.maps_covering == 0 and off.looks_seen == 0, off
    assert list(pd.read_csv(d / "repeat_check.csv").columns) == ["survey", "pass", "rank", "lat", "lon", "maps_covering",
                                                                  "looks_covering", "looks_seen",
                                                                  "years_seen", "detail"]
    look = repeat_check.look_of
    assert look("H13177_MB_50cm_MLLW_2of2.bag") == look("H13177_MB_1m_MLLW_1of2.bag") == "H13177"  # one survey
    assert look("data/lidar/2016_NCMP_FL_17RNL7038_BareEarth_1mGrid.tif") == look("fortpierce_2016_degrees.tif")
    assert look("data/bluetopo/BlueTopo_BH4RZ577_20240315.tiff") is None and look("egmont_swchannel_utm.tif") is None
print("SELF-TEST PASSED: found the 3 depth maps (not the sonar picture), saw the bump in 2 maps but not in the "
      "2023 LiDAR, saw nothing on plain sand, and skipped a hit no map covers.")
