"""Self-check on a fake seafloor. Run:  python test_find_bumps.py

Plants 3 "boats", 1 wide sand hill and 1 edge spike on a flat, slightly noisy seafloor.
One boat sits next to a known wreck pin, so it should be skipped.
The wide hill is not sharp, so it should be skipped too.
The spike hugs an empty edge (sonar noise), so the edge filter should drop it.
"""
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import rasterio.warp
from rasterio.transform import from_origin
from shapely.geometry import Point

from hunter.depth_io import depth_open_options, fill_seams
from hunter.find_bumps import find_bumps, run

PX = 2.0  # meters per pixel
X0, Y0 = 330_000, 3_055_000  # a spot off Tampa Bay, in UTM zone 17N meters
CRS = "EPSG:32617"


def bump(rr, cc, row, col, height, radius_px):
    return height * np.exp(-((rr - row) ** 2 + (cc - col) ** 2) / (2 * (radius_px / 2) ** 2))


def make_fake_data(folder):
    rng = np.random.default_rng(0)
    rr, cc = np.mgrid[0:500, 0:500]
    elev = -10 + rng.normal(0, 0.05, (500, 500))
    elev += bump(rr, cc, 100, 100, 3.0, 8)    # boat A: tall, far from wrecks
    elev += bump(rr, cc, 300, 350, 2.0, 8)    # boat B: far from wrecks
    elev += bump(rr, cc, 400, 100, 2.5, 8)    # boat C: next to a known wreck
    elev += bump(rr, cc, 250, 250, 2.0, 100)  # wide sand hill (~200 m): not sharp
    elev += bump(rr, cc, 250, 20, 3.0, 2)     # noise spike hugging the no-data edge below
    elev[:, :20] = np.nan                     # an edge with no data, like real surveys
    transform = from_origin(X0, Y0, PX, PX)

    tif = folder / "fake_depth.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=500, width=500, count=1, dtype="float32",
                       crs=CRS, transform=transform, nodata=np.nan) as dst:
        dst.write(elev.astype("float32"), 1)

    wx, wy = transform * (100 + 15, 400)  # pin 30 m from boat C
    wrecks = folder / "fake_wrecks.geojson"
    gpd.GeoDataFrame(geometry=[Point(wx, wy)], crs=CRS).to_crs("EPSG:4326").to_file(wrecks)
    return tif, wrecks, transform


def make_ridge_and_hull(folder):
    """A long sand ridge (90 m x 15 m, 3 m tall) next to a shorter boat hull (12 m x 4 m box, 2 m tall)."""
    rng = np.random.default_rng(1)
    rr, cc = np.mgrid[0:200, 0:200]
    elev = -20 + rng.normal(0, 0.05, (200, 200))
    elev += 3.0 * np.exp(-((rr - 60) ** 2 / (2 * 3.2 ** 2) + (cc - 100) ** 2 / (2 * 19 ** 2)))  # ridge, runs east-west
    elev[130:136, 99:101] += 2.0  # hull: 6 x 2 squares = 12 m x 4 m, runs north-south
    transform = from_origin(X0, Y0, PX, PX)
    tif = folder / "ridge_and_hull.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=200, width=200, count=1, dtype="float32",
                       crs=CRS, transform=transform) as dst:
        dst.write(elev.astype("float32"), 1)
    pin = folder / "far_pin.geojson"  # one known wreck, far away from both
    gpd.GeoDataFrame(geometry=[Point(transform * (5, 195))], crs=CRS).to_crs("EPSG:4326").to_file(pin)
    return tif, pin, transform


def make_ledge_and_twin(folder):
    """A wiggly 1 m stair-step ledge (high ground north of a wavy line) and, far south of it,
    a 16 m x 4 m hull with a tall bow and a slightly lower stern (two peaks, one boat)."""
    rng = np.random.default_rng(3)
    rr, cc = np.mgrid[0:200, 0:200]
    edge = 60 + 4 * np.sin(2 * np.pi * cc / 18)                   # wavy ledge line: 8 m wiggles every 36 m
    elev = -21 + 1 / (1 + np.exp((rr - edge) / 0.7)) + rng.normal(0, 0.02, (200, 200))
    elev[150:152, 96:104] += 0.3                                  # low hull body: 2 x 8 squares = 4 m x 16 m
    elev += bump(rr, cc, 150.5, 96, 1.4, 3) + bump(rr, cc, 150.5, 104, 1.1, 3)  # bow and stern, 16 m apart
    transform = from_origin(X0, Y0, PX, PX)
    tif = folder / "ledge_and_twin.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=200, width=200, count=1, dtype="float32",
                       crs=CRS, transform=transform) as dst:
        dst.write(elev.astype("float32"), 1)
    pin = folder / "far_pin2.geojson"
    gpd.GeoDataFrame(geometry=[Point(transform * (5, 195))], crs=CRS).to_crs("EPSG:4326").to_file(pin)
    return tif, pin, transform


def real_object_found(depth, lat, lon, half_deg=0.003, meters=15):
    """Does find_bumps (default checks, 0.5 m) keep a hit on a known real object? Reads only a small box."""
    from rasterio.warp import transform as warp
    from hunter.find_bumps import find_bumps, load_depth, pixel_size_m
    elev, info = load_depth(depth, (lon - half_deg, lat - half_deg, lon + half_deg, lat + half_deg))
    px = pixel_size_m(info, elev)
    hits = find_bumps(elev, px, 60, 0.5, 5)
    x, y = warp("EPSG:4326", info["crs"], [lon], [lat])
    col, row = ~info["transform"] * (x[0], y[0])
    return ((np.hypot(hits["row"] - row, hits["col"] - col) * px) < meters).any(), hits


def to_lonlat(transform, row, col):
    x, y = transform * (col, row)
    p = gpd.GeoSeries([Point(x, y)], crs=CRS).to_crs("EPSG:4326").iloc[0]
    return p.x, p.y


def near(df, lonlat, meters=10):
    return ((np.hypot(df["lon"] - lonlat[0], df["lat"] - lonlat[1]) * 111_000) < meters).any()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        tif, wrecks, t = make_fake_data(tmp)
        top = run(tif, [wrecks], out_dir=tmp / "results")

        assert len(top) == 2, f"expected 2 mystery bumps, got {len(top)}:\n{top}"
        assert near(top, to_lonlat(t, 100, 100)), "missed boat A"
        assert near(top, to_lonlat(t, 300, 350)), "missed boat B"
        assert not near(top, to_lonlat(t, 400, 100)), "boat C is next to a known wreck, should be skipped"
        assert top.iloc[0]["bump_height_m"] > top.iloc[1]["bump_height_m"], "tallest should be rank 1"
        assert (tmp / "results" / "mystery_bumps.png").stat().st_size > 0
        assert (tmp / "results" / "mystery_bumps.csv").read_text().startswith("rank,lat,lon")

        # edge filter off: the edge spike sneaks back in
        unfiltered = run(tif, [wrecks], out_dir=tmp / "unfiltered", edge_buffer_m=0)
        assert len(unfiltered) == 3 and near(unfiltered, to_lonlat(t, 250, 20), meters=12), \
            f"with the edge filter off, the edge spike should appear:\n{unfiltered}"

        # --box: only the top-left corner (rows/cols 0-200) holds boat A
        west, north = to_lonlat(t, 0, 0)
        east, south = to_lonlat(t, 200, 200)
        boxed = run(tif, [wrecks], out_dir=tmp / "boxed", box=(west, south, east, north))
        assert len(boxed) == 1 and near(boxed, to_lonlat(t, 100, 100)), f"box should find only boat A:\n{boxed}"

        # footprint filter: the taller 90 m ridge is thrown out, the 12 m x 4 m hull stays #1
        tif, pin, t = make_ridge_and_hull(tmp)
        hull, ridge = to_lonlat(t, 132.5, 99.5), to_lonlat(t, 60, 100)
        sized = run(tif, [pin], out_dir=tmp / "sized")
        assert near(sized.iloc[:1], hull, meters=8), f"hull should be #1:\n{sized}"
        assert not near(sized, ridge, meters=20), f"the ridge should be thrown out:\n{sized}"
        assert 10 <= sized.iloc[0]["length_m"] <= 14 and 3 <= sized.iloc[0]["width_m"] <= 5, \
            f"hull should measure about 12 m x 4 m:\n{sized}"
        no_limit = run(tif, [pin], out_dir=tmp / "no_limit", max_length_m=None, max_width_m=None)
        assert near(no_limit.iloc[:1], ridge, meters=20), f"with no size limit the taller ridge is #1:\n{no_limit}"

        # ledge check + merge: the wiggly ledge is dropped, the twin-peaked hull stays exactly once
        tif, pin, t = make_ledge_and_twin(tmp)
        boat = to_lonlat(t, 150.5, 100)
        on_ledge = lambda df: (df["lat"] > to_lonlat(t, 85, 0)[1]).sum()  # noqa: E731  hits north of row 85
        loose = run(tif, [pin], out_dir=tmp / "ledge_loose", min_height_m=0.5, min_drop_sides=0, merge_dist_m=0)
        assert on_ledge(loose) > 0, f"with the ledge check off, ledge pieces should sneak in:\n{loose}"
        assert near(loose, boat, meters=12) and len(loose) - on_ledge(loose) == 2, \
            f"with merging off, the hull's two peaks should be two hits:\n{loose}"
        strict = run(tif, [pin], out_dir=tmp / "ledge_strict", min_height_m=0.5)
        assert on_ledge(strict) == 0, f"the ledge pieces should be thrown out:\n{strict}"
        assert len(strict) == 1 and near(strict, boat, meters=12), f"the hull should stay exactly once:\n{strict}"

    # a 1 m hull on seafloor tilted 5% (a sand-wave flank) must not be mistaken for a ledge
    rr, cc = np.mgrid[0:200, 0:200]
    sloped = -20 + 0.05 * PX * (100 - rr) + np.random.default_rng(1).normal(0, 0.02, rr.shape)
    sloped[97:103, 99:101] += 1.0  # 12 m x 4 m
    hits = find_bumps(sloped, PX, 60, 0.5)
    assert len(hits) == 1 and abs(hits.row[0] - 100) < 6 and abs(hits.col[0] - 100) < 4, \
        f"the hull on a slope should be found once:\n{hits}"

    # a 2-square spike (4 m x 2 m) is skipped as sonar noise; with --min-length 0 it comes back
    spiky = sloped.copy()
    spiky[150, 60:62] += 1.5
    assert len(find_bumps(spiky, PX, 60, 0.5)) == 1, "the 2-square spike should be skipped"
    assert len(find_bumps(spiky, PX, 60, 0.5, min_length_m=0)) == 2, "with the length check off the spike counts"

    # VR reader: 2 m resampling kicks in only for a .bag that says it has VR supergrids, keeping the shallowest
    # reading (biggest value when underwater is negative, smallest when depths are stored positive)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name, tags, sign in [("plain.tif", {"MIN_RESOLUTION_X": "2"}, -1), ("regular.bag", {}, -1),
                                 ("vr.bag", {"MIN_RESOLUTION_X": "2.003346"}, -1),
                                 ("vr_positive.bag", {"HAS_SUPERGRIDS": "TRUE"}, 1)]:
            with rasterio.open(tmp / name, "w", driver="GTiff", height=10, width=10, count=1, dtype="float32",
                               crs=CRS, transform=from_origin(X0, Y0, PX, PX)) as dst:
                dst.write(np.full((1, 10, 10), 20.0 * sign, "float32"))
                dst.update_tags(**tags)
        assert depth_open_options(tmp / "plain.tif") == {}, "a GeoTIFF is never treated as VR"
        assert depth_open_options(tmp / "regular.bag") == {}, "a regular BAG opens as-is"
        vr = depth_open_options(tmp / "vr.bag")
        assert vr == dict(MODE="RESAMPLED_GRID", RESX="2", RESY="2", VALUE_POPULATION="MAX"), f"VR options: {vr}"
        assert depth_open_options(tmp / "vr_positive.bag")["VALUE_POPULATION"] == "MIN", "positive depths: keep MIN"
        assert depth_open_options(tmp / "vr.bag", 1)["RESX"] == "2.00335", "can't go finer than the file's finest"
        assert depth_open_options(tmp / "regular.bag", 0.5) == {}, "a regular BAG ignores the square size"

    # VR seams: 1- and 2-square cracks inside the map get filled with the average of both sides;
    # a 3-square gap and the empty outer border stay empty so the edge buffer still sees them
    grid = np.ma.masked_invalid(np.pad(np.full((20, 20), -30.0, "float32"), 2, constant_values=np.nan))
    grid[2:22, 9] = -31.0                                    # right side of the 1-square crack is a bit deeper
    grid[2:22, 8] = np.ma.masked                             # 1-square crack (a VR seam)
    grid[6:8, 2:22] = np.ma.masked                           # 2-square crack crossing it
    grid[2:22, 15:18] = np.ma.masked                         # 3-square gap: too wide, must stay
    filled = fill_seams(grid)
    assert not filled.mask[2:22, 8].any() and not filled.mask[6:8, 2:15].any(), "thin cracks get filled"
    assert abs(filled[12, 8] - (-30.5)) < 1e-6, "a crack is the average of the readings on its two sides"
    assert filled.mask[2:22, 15:18].all(), "a 3-square gap is not a seam"
    assert filled.mask[:2].all() and filled.mask[:, :2].all(), "the outer border stays empty"

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # airplane topobathy LiDAR GeoTIFF (1 m): land with a house, seafloor with a hull, a 1-square flight-line crack
        rng = np.random.default_rng(2)
        rr, cc = np.mgrid[0:300, 0:300]
        lid = np.where(cc < 100, 2.0, -4.0) + rng.normal(0, 0.03, (300, 300))  # beach (above 0 m), then seafloor
        lid += np.where((abs(rr - 150) < 6) & (abs(cc - 50) < 4), 4.0, 0)       # a house on the beach: never hunted
        lid += bump(rr, cc, 150, 220, 2.0, 8)                                    # a hull on the seafloor
        lid[:, 221] = np.nan                                                     # crack right through the hull
        pin = tmp / "no_pins.geojson"
        gpd.GeoDataFrame(geometry=[Point(X0 + 5000, Y0 + 5000)], crs=CRS).to_crs("EPSG:4326").to_file(pin)
        for name, crs in (("lidar.tif", CRS), ("lidar_feet.tif", "EPSG:2882")):  # 2882 = Florida West, US feet
            with rasterio.open(tmp / name, "w", driver="GTiff", width=300, height=300, count=1, dtype="float32",
                               nodata=np.nan, crs=crs, transform=from_origin(X0, Y0, 1, 1)) as w:
                w.write(lid.astype("float32"), 1)
        hits = run(tmp / "lidar.tif", [pin], tmp / "lidar_out", min_height_m=0.5, edge_buffer_m=12)
        assert len(hits) == 1, f"only the hull should be found, not the house or the shoreline:\n{hits}"
        (hx,), (hy,) = rasterio.warp.transform("EPSG:4326", CRS, [hits.iloc[0].lon], [hits.iloc[0].lat])
        assert abs(hx - (X0 + 220.5)) < 4 and abs(hy - (Y0 - 150.5)) < 4, hits
        assert hits.iloc[0].bump_height_m > 1.5, "the crack through the hull was filled, so its top survives"
        try:
            run(tmp / "lidar_feet.tif", [pin], tmp / "lidar_out_ft")
            raise AssertionError("a map in feet must be refused")
        except ValueError as e:
            assert "feet" in str(e)
        print("LiDAR check OK: hunted the hull, hid the beach house, filled the crack, refused feet")

    # the same LiDAR map laid out in DEGREES (like NOAA's S3 tiles): shown in UTM meters, hunted only with --box
    from hunter import depth_io
    from hunter.inspect_bump import crop
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        lon0, lat0, step = -80.30, 27.47, 9e-6                      # ~0.9 m x 1.0 m squares near Fort Pierce
        deg, pin = tmp / "lidar_degrees.tif", tmp / "far_pin.geojson"
        gpd.GeoDataFrame(geometry=[Point(lon0 + 0.05, lat0)], crs="EPSG:4326").to_file(pin)
        with rasterio.open(deg, "w", driver="GTiff", width=300, height=300, count=1, dtype="float32", nodata=np.nan,
                           crs="EPSG:6318", transform=from_origin(lon0, lat0, step, step)) as w:
            w.write(lid.astype("float32"), 1)
        with depth_io.open_depth(deg) as s:
            assert s.crs.to_epsg() == 6346 and s.res == (1.0, 1.0), (s.crs, s.res)  # NAD83(2011) UTM 17N, 1 m
            assert abs(s.width - 300 * step * 111_320 * np.cos(np.radians(lat0))) < 3, s.width  # ~268 m wide
        box = (lon0, lat0 - 300 * step, lon0 + 300 * step, lat0)
        hits = run(deg, [pin], tmp / "deg_out", min_height_m=0.5, edge_buffer_m=12, box=box)
        assert len(hits) == 1, hits
        (hx,), (hy,) = rasterio.warp.transform("EPSG:4326", "EPSG:6318", [hits.iloc[0].lon], [hits.iloc[0].lat])
        assert abs(hx - (lon0 + 220.5 * step)) < 5 * step and abs(hy - (lat0 - 150.5 * step)) < 5 * step, hits
        assert hits.iloc[0].bump_height_m > 1.5, hits
        data, _, px = crop(deg, hits.iloc[0].lat, hits.iloc[0].lon, 100, 1)  # card square hangs past the edge
        assert px == 1.0 and data.shape == (200, 200) and data.mask.any() and data.count() > 10_000, data.shape
        depth_io.DEGREE_MAX_CELLS, keep = 1000, depth_io.DEGREE_MAX_CELLS
        try:
            run(deg, [pin], tmp / "deg_whole")
            raise AssertionError("a big degree map without --box must be refused")
        except ValueError as e:
            assert "--box" in str(e)
        finally:
            depth_io.DEGREE_MAX_CELLS = keep
        bare = tmp / "deg_no_empty_value.tif"  # no nodata tag: the tilted corners must come out empty, not 0 m
        with rasterio.open(bare, "w", driver="GTiff", width=300, height=200, count=1, dtype="float32",
                           crs="EPSG:4269", transform=from_origin(-80.30, 27.47, 9e-6, 9e-6)) as w:
            w.write(np.full((200, 300), -10, "float32"), 1)
        with depth_io.open_depth(bare) as v:
            a = depth_io.read_depth(v)
        assert a.mask.any() and a.min() == a.max() == -10, (a.mask.sum(), a.min(), a.max())
    print("Degree LiDAR check OK: shown in UTM meters, hull found with --box, card read past the edge, "
          "big map without --box refused")

    # real objects we already know (only if their survey files are downloaded): both must survive the checks
    real = [("H13283 charted wreck", "data/H13283/H13283_MB_2m_MLLW_1of1.bag", 29.329587, -84.917205),
            ("H13284 crew obstruction", "data/H13284/H13284_MB_2m_MLLW_2of2.bag", 29.399307, -84.960940)]
    for name, depth, lat, lon in real:
        if not Path(depth).exists():
            print(f"(skipped real check: {name}, its file isn't downloaded)")
            continue
        ok, hits = real_object_found(depth, lat, lon)
        assert ok, f"{name} should pass the size and ledge checks:\n{hits}"
        print(f"real check OK: {name}")
    print("\nSELF-TEST PASSED: found both hidden boats, skipped the known wreck, the sand hill, the long ridge "
          "and the ledge, kept the twin-peaked hull once.")
