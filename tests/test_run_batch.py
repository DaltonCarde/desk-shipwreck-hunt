"""Offline self-check for run_batch.py on two tiny fake surveys. Run:  python test_run_batch.py

H99998: the fake seafloor with boats A, B and C (C sits by a chart wreck pin), found on the 0.5 m pass.
H99999: one low 10 m x 4 m hull, only 0.4 m tall, so only the 0.3 m backup pass finds it.
Nothing touches the internet: downloads and pin lookups are replaced by fakes.
"""
import io
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Point

from hunter import run_batch
from test_find_bumps import CRS, PX, X0, Y0, make_fake_data, near, to_lonlat


def gray_sonar(like, dest):
    with rasterio.open(like) as src:
        prof = dict(driver="GTiff", height=src.height, width=src.width, count=3, dtype="uint8",
                    crs=CRS, transform=src.transform)
    with rasterio.open(dest, "w", **prof) as dst:
        dst.write(np.full((3, prof["height"], prof["width"]), 128, "uint8"))


def offline(*args, **kwargs):
    raise AssertionError("the self-test must not use the internet")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        data, results = tmp / "data", tmp / "results"

        # survey 1: boats, named like real NOAA files so run_batch finds them without downloading
        s1 = data / "H99998"
        s1.mkdir(parents=True)
        tif, pin_file, t = make_fake_data(s1)
        depth1 = tif.rename(s1 / "H99998_MB_2m_MLLW_1of1.tif")
        sonar1 = s1 / "H99998_MBAB_2m_400kHz_1of1.tif"
        gray_sonar(depth1, sonar1)
        boat_c_pin = gpd.read_file(pin_file)
        far_reef = gpd.GeoDataFrame(geometry=[Point(-80.0, 25.0)], crs="EPSG:4326")  # Miami: outside the outline

        # survey 2: flat seafloor, one low hull, an empty strip on the west side
        s2 = data / "H99999"
        s2.mkdir()
        rng = np.random.default_rng(2)
        elev = -15 + rng.normal(0, 0.02, (200, 200))
        elev[98:103, 99:101] += 0.4  # 5 x 2 squares = 10 m x 4 m
        elev[:, :10] = np.nan
        depth2 = s2 / "H99999_MB_2m_MLLW_1of1.tif"
        with rasterio.open(depth2, "w", driver="GTiff", height=200, width=200, count=1, dtype="float32",
                           crs=CRS, transform=from_origin(X0, Y0, PX, PX), nodata=np.nan) as dst:
            dst.write(elev.astype("float32"), 1)
        gray_sonar(depth2, s2 / "H99999_MBAB_2m_400kHz_1of1.tif")

        def fake_fetch(url, bbox):
            if url == run_batch.ENC.format("coastal", 33):
                return boat_c_pin  # chart wreck pin by boat C (H99999 is in the same place, far from the hull)
            if url == run_batch.FWC:
                return far_reef
            return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")

        real_download = run_batch.download
        real_fetch = run_batch.fetch
        run_batch.fetch, run_batch.remote_files, run_batch.download = fake_fetch, offline, offline
        a_lon, a_lat = to_lonlat(t, 100, 100)
        ref = ("fake reference boat", a_lat, a_lon, str(depth1), str(sonar1))

        master, failed = run_batch.batch(["H99998", "H99999"], data, results, ref)
        assert failed == [], f"no survey should fail, got {failed}"

        one = master[master["survey"] == "H99998"]
        assert len(one) == 2 and (one["pass"] == "0.5 m").all(), f"H99998: boats A and B on the 0.5 m pass:\n{one}"
        assert near(one, to_lonlat(t, 100, 100)) and near(one, to_lonlat(t, 300, 350)), "missed boat A or B"
        assert not near(one, to_lonlat(t, 400, 100)), "boat C is by a chart pin and should be skipped"
        assert len(gpd.read_file(s1 / "wrecks" / "wrecks.geojson")) == 1, "the chart pin should be saved"
        assert not (s1 / "wrecks" / "fwc_reefs.geojson").exists(), "the far-away reef is outside the outline"

        two = master[master["survey"] == "H99999"]
        assert len(two) == 1 and two["pass"].iloc[0] == "0.3 m", f"H99999: hull only on the 0.3 m backup pass:\n{two}"
        assert near(two, to_lonlat(t, 100, 100), meters=8), f"H99999 hit should be the hull:\n{two}"

        assert all(Path(c).stat().st_size > 10_000 for c in master["card"]), "every hit needs a report card"
        on_disk = pd.read_csv(results / "master_hits.csv")
        assert list(on_disk.columns[:3]) == ["survey", "pass", "rank"] and len(on_disk) == 3
        assert on_disk["rank"].dtype.kind == "i", f"ranks should be whole numbers:\n{on_disk}"

        # re-running one survey replaces only its own rows in the master list
        master, _ = run_batch.batch(["H99999"], data, results, ref)
        assert sorted(master["survey"]) == ["H99998", "H99998", "H99999"], f"master list lost rows:\n{master}"

        # if a rerun finds nothing, that survey's old report cards must go too
        with rasterio.open(depth2, "r+") as dst:
            dst.write(np.where(np.isnan(elev), np.nan, -15).astype("float32"), 1)  # hull removed
        master, _ = run_batch.batch(["H99999"], data, results, ref)
        assert sorted(master["survey"]) == ["H99998", "H99998"], f"H99999 rows should be gone:\n{master}"
        assert not list((results / "H99999").glob("card_*.png")), "old H99999 report cards were left behind"
        assert (results / "H99999" / run_batch.NOTHING).exists(), "a finished empty hunt must say so for hunt.py"

        # a survey in two overlapping map pieces: both get hunted, a hull in the overlap counts once
        s4 = data / "H99996"
        s4.mkdir()
        world = -15 + rng.normal(0, 0.02, (200, 350))
        hulls = [(60, 60), (100, 175), (140, 300)]  # piece 1 only, overlap, piece 2 only
        for r, c in hulls:
            world[r - 3:r + 3, c - 1:c + 1] += 1.0  # 12 m x 4 m
        for name, c0 in (("H99996_MB_2m_MLLW_1of2.tif", 0), ("H99996_MB_2m_MLLW_2of2.tif", 150)):
            with rasterio.open(s4 / name, "w", driver="GTiff", height=200, width=200, count=1, dtype="float32",
                               crs=CRS, transform=from_origin(X0 + c0 * PX, Y0, PX, PX), nodata=np.nan) as dst:
                dst.write(world[:, c0:c0 + 200].astype("float32"), 1)
        gray_sonar(s4 / "H99996_MB_2m_MLLW_1of2.tif", s4 / "H99996_MBAB_2m_400kHz_1of1.tif")
        master, failed = run_batch.batch(["H99996"], data, results, ref)
        four = master[master["survey"] == "H99996"]
        world_t = from_origin(X0, Y0, PX, PX)
        assert failed == [] and len(four) == 3, f"want 3 hulls from 2 pieces, overlap once:\n{four}"
        assert all(near(four, to_lonlat(world_t, r, c)) for r, c in hulls), f"a hull is missing:\n{four}"
        assert sorted(four["rank"]) == [1, 2, 3] and "depth_file" not in four.columns
        assert all(Path(c).exists() for c in four["card"]), "each piece's hit needs a report card"

        # a skinny diagonal survey in a big empty rectangle is scanned in tiles; a hull sitting where 4 tiles
        # overlap is still listed once, and a 2-square spike is skipped as too short
        s3 = data / "H99997"
        s3.mkdir()
        rr, cc = np.mgrid[0:300, 0:300]
        strip = -15 + rng.normal(0, 0.02, rr.shape)
        strip[97:103, 99:101] += 1.0  # 12 m x 4 m hull right on a tile line
        strip[200, 200:202] += 1.5    # 2-square spike
        strip[abs(rr - cc) >= 20] = np.nan  # data only along the diagonal
        depth3 = s3 / "H99997_MB_2m_MLLW_1of1.tif"
        with rasterio.open(depth3, "w", driver="GTiff", height=300, width=300, count=1, dtype="float32",
                           crs=CRS, transform=from_origin(X0, Y0, PX, PX), nodata=np.nan) as dst:
            dst.write(strip.astype("float32"), 1)
        gray_sonar(depth3, s3 / "H99997_MBAB_2m_400kHz_1of1.tif")
        run_batch.MAX_CELLS, run_batch.TILE_PX, run_batch.OVERLAP_M = 50_000, 100, 80  # 9 tiles, 2 empty
        master, failed = run_batch.batch(["H99997"], data, results, ref)
        three = master[master["survey"] == "H99997"]
        assert failed == [] and len(three) == 1 and three["pass"].iloc[0] == "0.5 m", f"want the hull once:\n{three}"
        assert near(three, to_lonlat(t, 100, 100), meters=8), f"the tiled hit should be the hull:\n{three}"
        assert Path(three["card"].iloc[0]).exists(), "the tiled hit needs a report card"

        # a download whose connection drops quietly must fail and leave no file behind
        class FakeReply(io.BytesIO):
            headers = {"Content-Length": "10"}

        real_urlopen = run_batch.urllib.request.urlopen
        try:
            run_batch.urllib.request.urlopen = lambda url, timeout: FakeReply(b"12345")  # 5 of 10 bytes
            try:
                real_download("http://x/half.tif", data / "half.tif")
                raise AssertionError("a half-finished download should raise")
            except OSError as e:
                assert "5 of 10 bytes" in str(e), e
            assert not list(data.glob("half.tif*")), "half a file was left behind"
            run_batch.urllib.request.urlopen = lambda url, timeout: FakeReply(b"1234567890")
            real_download("http://x/full.tif", data / "full.tif")
            assert (data / "full.tif").read_bytes() == b"1234567890"
        finally:
            run_batch.urllib.request.urlopen = real_urlopen

        # a map server that stops at its row limit must not pass for "these are all the known spots"
        run_batch.urllib.request.urlopen = lambda *a, **k: io.BytesIO(
            b'{"type": "FeatureCollection", "features": [], "properties": {"exceededTransferLimit": true}}')
        try:
            real_fetch("https://example.test/layer", (0, 0, 1, 1))
            raise AssertionError("a cut-off pin list must stop the hunt")
        except RuntimeError as e:
            assert "cut the list short" in str(e)
        finally:
            run_batch.urllib.request.urlopen = real_urlopen
    print("\nSELF-TEST PASSED: batch found the boats, used the backup pass, skipped pins, made report cards, "
          "scanned both pieces of a two-piece survey, scanned a skinny survey in tiles, and caught a half-finished download.")
