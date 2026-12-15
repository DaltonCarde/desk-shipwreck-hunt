"""Offline self-test for satellite_check.py: a pretend catalog points at tiny fake satellite pictures on disk.
Run:  python test_satellite_check.py"""
import tempfile
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.transform import from_origin
from rasterio.warp import transform

from hunter import satellite_check as sc
LAT, LON = 27.538056, -82.869908  # the public, charted H13177 DtoN1 wreck
CRS = "EPSG:32617"


def write_tif(path, data, px):
    """A one-band GeoTIFF centered on LAT/LON, with the spot in the middle pixel."""
    x, y = transform("EPSG:4326", CRS, [LON], [LAT])
    n = data.shape[0]
    t = from_origin(x[0] - px * n / 2, y[0] + px * n / 2, px, px)
    with rasterio.open(path, "w", driver="GTiff", height=n, width=n, count=1, dtype=data.dtype, crs=CRS,
                       transform=t, nodata=0) as dst:
        dst.write(data, 1)
    return str(path)


def fake_scene(d, name, day, cloud, dark_blob=False, cloudy_spot=False):
    rng = np.random.default_rng(len(name))
    assets = {}
    for band, level in (("red", 300), ("green", 600), ("blue", 700)):
        dn = (level + rng.normal(0, 8, (61, 61))).astype("uint16")  # 600 m of plain water, a little noise
        if dark_blob:
            dn[29:32, 29:32] = level - 150  # a dark 3x3 (30 m) shape right at the spot
        assets[band] = {"href": write_tif(d / f"{name}_{band}.tif", dn, 10),
                        "raster:bands": [{"scale": 0.0001, "offset": -0.1}]}
    scl = np.full((31, 31), 6, "uint8")  # 6 = water
    if cloudy_spot:
        scl[13:18, 13:18] = 9  # a cloud right over the spot
    assets["scl"] = {"href": write_tif(d / f"{name}_scl.tif", scl, 20)}
    return {"id": name, "properties": {"datetime": f"{day}T16:15:43Z", "eo:cloud_cover": cloud}, "assets": assets}


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        wreck = fake_scene(d, "wreck", "2024-03-01", 0.5, dark_blob=True)
        water = fake_scene(d, "water", "2023-01-05", 1.0)
        twin = fake_scene(d, "twin", "2024-03-01", 2.0)  # same day listed twice: the cloudier copy goes
        cloudy = fake_scene(d, "cloudy", "2022-07-07", 0.1, cloudy_spot=True)  # clearest scene, but cloud at spot
        hazy = fake_scene(d, "hazy", "2021-02-02", 8.0)

        # scene picking: clearest first, one per day
        picked = sc.pick_scenes([hazy, twin, water, wreck, cloudy])
        assert [f["id"] for f in picked] == ["cloudy", "wreck", "water", "hazy"], [f["id"] for f in picked]

        # the "spot vs ring" number flags the dark blob, not plain water; a cloud at the spot skips the day
        half = 200
        rgb, good = sc.read_scene(wreck, LAT, LON, half)
        assert rgb.shape == (3, 41, 41) and good.all(), (rgb.shape, good.sum())
        assert abs(rgb[2, 0, 0] - (700 * 1e-4 - 0.1)) < 0.01, "scale and offset turn numbers into reflectance"
        dark = sc.anomaly(rgb[1] + rgb[2], good)
        rgb2, good2 = sc.read_scene(water, LAT, LON, half)
        plain = sc.anomaly(rgb2[1] + rgb2[2], good2)
        assert dark < -10 and abs(plain) < 3, (dark, plain)
        assert sc.read_scene(cloudy, LAT, LON, half) is None

        # full run through a pretend catalog: two clear days make one card and one CSV row
        asked, real_post = [], sc.post_json
        sc.post_json = lambda url, body: asked.append((url, body)) or {"features": [hazy, twin, water, wreck, cloudy]}
        out = d / "sat"
        rows = sc.run([(LAT, LON)], out, size=400, scenes=2, max_cloud=10)
        assert asked[0][0].endswith("/search") and asked[0][1]["query"]["eo:cloud_cover"] == {"lt": 10}
        assert asked[0][1]["intersects"]["coordinates"] == [round(LON, 2), round(LAT, 2)], "lon, lat, rounded to ~1 km"
        row = rows[0]
        assert row["dates"] == "2023-01-05 2024-03-01", row  # oldest first; the cloudy day and the hazy 3rd skipped
        card = Path(row["card"])
        assert card.exists() and Image.open(card).size[0] > 600, card
        saved = (out / "satellite_checks.csv").read_text(encoding="utf-8")
        assert saved.startswith("lat,lon,dates,anomaly,scene_anomalies,card,checked_on") and "2024-03-01" in saved

        # running the same spot again replaces its row instead of adding a second one
        sc.run([(LAT, LON)], out, size=400, scenes=1, max_cloud=10)
        assert (out / "satellite_checks.csv").read_text(encoding="utf-8").count("\n") == 2

        # --max-depth keeps only shallow hits (depth_m is positive, blank depth is left out)
        hits = d / "hits.csv"
        hits.write_text("survey,rank,lat,lon,depth_m\nH1,1,27.5,-82.8,9.0\nH1,2,27.6,-82.9,30\n"
                        "H2,1,27.7,-83.0,\nH2,2,27.5,-82.8,9.0\nH3,1,27.8,-83.1,15\n", encoding="utf-8")
        assert sc.spots_from_hits(hits, 15) == [(27.5, -82.8), (27.8, -83.1)], sc.spots_from_hits(hits, 15)

    # a friendly error when the catalog can't be reached (nothing listens on this port)
    sc.post_json = real_post
    sc.STAC_URL = "http://127.0.0.1:9/v1"
    try:
        sc.search(LAT, LON, 10)
        raise AssertionError("an unreachable catalog must raise")
    except ConnectionError as e:
        assert "Can't reach the satellite catalog" in str(e), e

    print("SELF-TEST PASSED: picked the clearest day of each date, skipped a cloud over the spot, flagged a dark "
          f"3x3 blob ({dark:+.1f}) but not plain water ({plain:+.1f}), made a card and CSV row, "
          "kept only shallow hits, and gave a friendly message when the catalog was unreachable.")
