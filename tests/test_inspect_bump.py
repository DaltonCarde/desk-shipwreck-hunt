"""Self-check for inspect_bump.py on the same fake seafloor. Run:  python test_inspect_bump.py"""
import contextlib
import io
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio

from hunter.find_bumps import run
from hunter.inspect_bump import crop, inspect, measure, spot_from_csv
from test_find_bumps import CRS, make_fake_data, make_ridge_and_hull, near, to_lonlat

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tif, wrecks, t = make_fake_data(tmp)

        # a fake side-scan picture: plain gray, 3 colour bands, same place
        sss = tmp / "fake_sidescan.tif"
        with rasterio.open(tif) as src:
            prof = dict(driver="GTiff", height=src.height, width=src.width, count=3, dtype="uint8",
                        crs=CRS, transform=src.transform)
        with rasterio.open(sss, "w", **prof) as dst:
            dst.write(np.full((3, prof["height"], prof["width"]), 128, "uint8"))

        # the CSV route finds the same spot find_bumps ranked #1 (boat A, the tallest)
        run(tif, [wrecks], out_dir=tmp / "results")
        lat, lon = spot_from_csv(tmp / "results" / "mystery_bumps.csv", 1)
        a_lon, a_lat = to_lonlat(t, 100, 100)
        assert near(pd.DataFrame({"lat": [lat], "lon": [lon]}), (a_lon, a_lat)), \
            f"rank 1 should be boat A, got {lat}, {lon}"

        # measuring boat A: it was planted 3 m tall and round
        data, _, px = crop(tif, lat, lon, 40, 1)
        length, width, height = measure(data.filled(np.nan), px)
        assert abs(height - 3) < 0.3, f"boat A is 3 m tall, measured {height:.2f}"
        assert length / width < 1.3, f"boat A is round, measured {length:.0f} x {width:.0f} m"

        # flat spot (no object) gives no measurement
        f_lon, f_lat = to_lonlat(t, 450, 450)
        data, _, px = crop(tif, f_lat, f_lon, 20, 1)
        assert measure(data.filled(np.nan), px) is None, "flat seafloor should have no object"

        # full picture: two spots, depth + side-scan
        out = inspect(tif, [("#1", lat, lon), ("flat", f_lat, f_lon)], sidescan=sss, out=tmp / "pic.png")
        assert out.stat().st_size > 10_000

        # compare spot from another survey: the hull exists only in the second file
        other, _, t2 = make_ridge_and_hull(tmp)
        h_lon, h_lat = to_lonlat(t2, 132.5, 99.5)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            inspect(tif, [("#1", lat, lon), ("hull", h_lat, h_lon, other, None)], sidescan=sss, out=tmp / "two.png")
        hull_line = [s for s in said.getvalue().splitlines() if s.startswith("hull:")][0]
        assert "no clear object" not in hull_line, f"compare spot should be read from its own file: {hull_line}"

        # a spot outside the map stops with a friendly message
        try:
            crop(tif, 30.0, -80.0, 40, 1)
            raise AssertionError("a spot outside the map should stop")
        except SystemExit as e:
            assert "outside" in str(e)

        # a sonar picture that covers only part of the survey: the card still gets drawn (blank sonar panel)
        part = tmp / "half_sidescan.tif"
        with rasterio.open(part, "w", **{**prof, "height": 100, "width": 100}) as dst:
            dst.write(np.full((3, 100, 100), 128, "uint8"))  # top-left corner only; spot "flat" is far outside
        out = inspect(tif, [("flat", f_lat, f_lon)], sidescan=part, out=tmp / "part.png")
        assert out.stat().st_size > 10_000
    print("\nSELF-TEST PASSED: found bump #1 from the CSV, measured it, drew the picture.")
