"""Offline self-check for fetch_maps.py. Run:  python test_fetch_maps.py

A tiny made-up eHydro zip (depths in US feet, Florida West State Plane feet) must become a GeoTIFF in meters,
negative down, UTM, shallowest reading per square, empty squares left empty. Fake tile and survey lists check
that the circle picks the right ones and that a dry run downloads nothing. Nothing touches the internet.
"""
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import CRS, Transformer
from shapely.geometry import box

from hunter import fetch_maps
from hunter.depth_io import open_depth, read_depth

LAT, LON = 27.76, -82.625  # St. Petersburg harbor, a public Corps channel
FT = 1200 / 3937


def offline(*args, **kwargs):
    raise AssertionError("the self-test must not use the internet")


def fake_zip(path):
    """Points in feet: two in the same 1 m square (10 ft and 8 ft deep), a third 30 ft east, a few more around."""
    to_sp = Transformer.from_crs("EPSG:4326", "EPSG:2237", always_xy=True)
    x0, y0 = to_sp.transform(LON, LAT)
    x0, y0 = np.floor(x0 / 30) * 30 + 0.3, np.floor(y0 / 30) * 30 + 0.3  # away from square edges
    rows = [(x0, y0, 10.0), (x0 + 0.5, y0 + 0.5, 8.0), (x0 + 30, y0, 12.0)]
    rows += [(x0 + dx, y0 + 3, 11.0) for dx in (0, 3, 6, 9)]  # 3 ft apart, so the squares come out 1 m
    xyz = "Survey_Number==TEST\nSurvey_Type==Fake\n" + "".join(f"{x:.2f} {y:.2f} {z:.2f}\n" for x, y, z in rows)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("FAKE_A.XYZ", xyz)
        z.writestr("FAKE_tin/prj.adf", CRS("EPSG:2237").to_wkt("WKT1_ESRI"))
        z.writestr("FAKE_tin/metadata.xml", "<metadata/>")  # decoy: the survey's own XML must win
        z.writestr("FAKE.XML", "<metadata><altunits>US Survey Foot</altunits></metadata>")


def fake_download(url, dest):
    fake_zip(dest) if dest.suffix.upper() == ".ZIP" else dest.write_bytes(b"tile")
    downloads.append(dest.name)


downloads = []
fetch_maps.urllib.request.urlopen = offline
fetch_maps.remote_size_mb = lambda url: 1.5
fetch_maps.download = fake_download

# --- the gridder alone: shallowest kept, empty squares NaN
g, t = fetch_maps.grid_points(np.array([0.2, 0.7, 2.5]), np.array([0.5, 0.6, 0.5]), np.array([-5.0, -3.0, -9.0]), 1)
assert g.shape == (1, 3) and g[0, 0] == -3.0 and np.isnan(g[0, 1]) and g[0, 2] == -9.0, g

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)

    # --- a real conversion of the fake zip
    zp, tif = tmp / "FAKE.ZIP", tmp / "FAKE_2024-01-02_depth.tif"
    fake_zip(zp)
    fetch_maps.xyz_to_tif(zp, tif)
    with open_depth(tif) as s:
        a = read_depth(s)
        assert s.crs.is_projected and "metre" in s.crs.linear_units, s.crs
        assert s.res == (1.0, 1.0), s.res
    assert np.isclose(a.max(), -8 * FT, atol=1e-3), a.max()  # 8 ft is the shallowest: kept, in meters, negative
    assert np.isclose(a.min(), -12 * FT, atol=1e-3), a.min()
    assert (a < 0).all() and a.mask.any(), "every reading is below the water and the gap has empty squares"
    assert a.count() == 6, a.count()  # 7 points, two share a square

    # --- BlueTopo: only tiles touching the circle with a download link; dry run downloads nothing
    tiles = gpd.GeoDataFrame({
        "tile": ["IN", "FAR", "NOLINK"], "Resolution": ["4m"] * 3, "UTM": ["17"] * 3,
        "Delivered_Date": ["2026-01-01"] * 3,
        "GeoTIFF_Link": ["https://x/BlueTopo/IN/BlueTopo_IN_2026.tiff", "https://x/BlueTopo_FAR_2026.tiff", None]},
        geometry=[box(LON - 0.05, LAT - 0.05, LON + 0.05, LAT + 0.05), box(LON + 1, LAT, LON + 1.1, LAT + 0.1),
                  box(LON - 0.05, LAT - 0.05, LON + 0.05, LAT + 0.05)], crs="EPSG:4326")
    fetch_maps.tile_scheme = lambda folder: tiles
    plan = fetch_maps.bluetopo(LAT, LON, 2000, tmp / "data", dry_run=True)
    assert [d.name for _, d in plan] == ["BlueTopo_IN_2026.tiff"], plan
    assert not downloads and not (tmp / "data").exists(), "a dry run must not download"
    fetch_maps.bluetopo(LAT, LON, 2000, tmp / "data")
    assert downloads == ["BlueTopo_IN_2026.tiff"], downloads
    fetch_maps.bluetopo(LAT, LON, 2000, tmp / "data")
    assert downloads == ["BlueTopo_IN_2026.tiff"], "a tile that is already here must be skipped"

    # --- eHydro: surveys touching the circle, --since, dry run, then real run -> dated depth maps
    downloads.clear()
    ms = lambda day: pd.Timestamp(day, tz="UTC").value // 10 ** 6 + 4 * 3600 * 1000  # how the server sends dates
    url = "https://x/CESAJ/CESAJ_DIS_{}.ZIP"
    surveys = gpd.GeoDataFrame({
        "surveyjobidpk": ["NEW", "OLD", "FAR"], "sdsfeaturename": ["HARBOR"] * 3,
        "surveydatestart": [ms("2025-07-23"), ms("2012-03-04"), ms("2025-01-01")],
        "sourcedatalocation": [url.format(n) for n in ("NEW", "OLD", "FAR")]},
        geometry=[box(LON - 0.01, LAT - 0.01, LON + 0.01, LAT + 0.01)] * 2 + [box(LON + 1, LAT, LON + 1.1, LAT + 0.1)],
        crs="EPSG:4326")
    fetch_maps.fetch = lambda u, bbox: surveys.cx[bbox[0]:bbox[2], bbox[1]:bbox[3]]
    s = fetch_maps.ehydro(LAT, LON, 1500, data_dir=tmp / "data", dry_run=True)
    assert list(s["surveyjobidpk"]) == ["OLD", "NEW"] and list(s["date"]) == ["2012-03-04", "2025-07-23"], s
    assert not downloads and not (tmp / "data" / "ehydro").exists(), "a dry run must not download"
    s = fetch_maps.ehydro(LAT, LON, 1500, since=2015, data_dir=tmp / "data")
    assert list(s["surveyjobidpk"]) == ["NEW"] and downloads == ["CESAJ_DIS_NEW.ZIP"], (s, downloads)
    made = tmp / "data" / "ehydro" / "NEW" / "NEW_2025-07-23_depth.tif"
    assert made.exists(), list((tmp / "data" / "ehydro").rglob("*"))
    fetch_maps.fetch = lambda u, bbox: gpd.GeoDataFrame.from_features([])  # open sea: the server sends nothing
    assert fetch_maps.ehydro(LAT, LON, 1500, data_dir=tmp / "data", dry_run=True).empty
print("\nSELF-TEST PASSED: feet became meters below the water, the shallowest reading per square was kept, empty "
      "squares stayed empty, the map is in UTM meters, the circle picked the right tiles and surveys, --since "
      "worked, dry runs downloaded nothing and existing files were skipped.")
