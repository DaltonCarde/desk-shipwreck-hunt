"""Offline self-test for find_sonar_targets.find_targets on a fake sonar picture."""
import numpy as np
import pandas as pd

from hunter.find_sonar_targets import find_targets

rng = np.random.default_rng(1)
img = rng.normal(33, 2, (400, 400))
img[100:130, 100:108] += 12   # hull: bright echo 30 x 8 m ...
img[100:130, 108:120] -= 12   # ... with its shadow right beside it
img[:, 300:302] += 12         # nadir line: long skinny bright stripe ...
img[:, 302:304] -= 12         # ... with a dark stripe beside it
img[250:290, 100:140] -= 12   # dark sand patch, no echo
img[200:230, 2:10] += 12      # echo + shadow touching the empty left edge
img[200:230, 10:20] -= 12
mask = np.zeros_like(img, bool)
mask[:, :2] = True            # empty edge

t = find_targets(np.ma.array(img, mask=mask), 1.0)
assert len(t) == 1, t
r = t.iloc[0]
assert 100 <= r.py <= 130 and 100 <= r.px <= 120, r
assert 28 <= r.length_m <= 34 and 18 <= r.width_m <= 24, r
assert r.echo_m2 > 150 and r.shadow_m2 > 250, r
assert r.hard_shadow and r.shadow_pct <= 5 and not r.on_seam, r

# Stitching seam (Pensacola H12061): a big lighter strip meets a big darker one. It can out-score a real hull, but its
# "shadow" is only as dark as lots of the seafloor around it, so the hull with a truly black shadow must rank first.
seam = rng.normal(33, 2, (400, 400))
seam[:, :150] -= 5                 # wide lower-gain strip far away: this darkness is common in the picture
seam[150:180, 220:245] += 6        # stitched patch: a lighter piece ...
seam[150:180, 245:270] -= 5        # ... meets a darker piece (no darker than the strip: not a real shadow)
seam[300:315, 300:306] += 8        # small real hull ...
seam[300:315, 306:312] -= 9        # ... with a black shadow
t = find_targets(np.ma.array(seam), 1.0)
soft = t[~t.hard_shadow]
assert len(soft) and soft.score.max() > t.score[t.hard_shadow].max(), t  # the seam scores higher ...
assert t.iloc[0].hard_shadow and 295 <= t.iloc[0].py <= 320 and t.iloc[0].px > 295, t  # ... but the hull is #1
assert not t.iloc[0].on_seam, t

# Long straight seam: a lighter strip (left) glued to a darker one (right) all the way down column 200. Where the seam
# is extra sharp it looks like a big echo + black shadow, but the light/dark step runs on far past it: on_seam, and
# it must rank below a smaller real hull whose echo and shadow stop where it stops.
strip = rng.normal(33, 2, (400, 400))
strip[:, :200] += 1                # lighter strip ...
strip[:, 200:] -= 1                # ... darker strip (too faint to be a target by itself)
strip[150:190, 190:200] += 8       # sharp bit of the seam: "echo" on the light side ...
strip[150:190, 200:212] -= 12      # ... and a black "shadow" on the dark side
strip[300:315, 300:306] += 8       # small real hull ...
strip[300:315, 306:312] -= 9       # ... with a black shadow
t = find_targets(np.ma.array(strip), 1.0)
fake = t[(t.py.between(150, 190)) & (t.px.between(185, 215))]
hull = t[(t.py.between(295, 320)) & (t.px > 295)]
assert len(fake) == 1 and len(hull) == 1, t
assert fake.on_seam.all() and fake.hard_shadow.all() and fake.score.max() > hull.score.max(), t  # beats it on score
assert not hull.on_seam.any() and hull.index[0] == 0, t  # ... but the real hull is #1
assert t[(t.px - 200).abs() < 15].on_seam.all(), t  # every piece along the seam line is flagged
# 8-bit picture with no empty-flag: a hole of zeros next to a bright patch must not look like echo + shadow
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import rasterio  # noqa: E402
import rasterio.warp  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402

from hunter.find_sonar_targets import depth_coverage, run  # noqa: E402

pic = np.clip(rng.normal(130, 6, (400, 400)), 1, 255)
pic[100:130, 100:108] += 60    # real hull echo ...
pic[100:130, 108:120] -= 60    # ... and shadow
pic[250:280, 200:220] = 0      # hole with no sonar
pic[250:280, 220:228] += 60    # bright patch touching the hole
pic[320:360, 280:310] = 253    # solid white "no sonar" paint ...
pic[320:360, 310:320] -= 60    # ... next to a dark patch
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "fake_sss.tif"
    with rasterio.open(f, "w", driver="GTiff", width=400, height=400, count=1, dtype="uint8", crs="EPSG:32617",
                       transform=from_origin(500000, 3000400, 1, 1)) as w:
        w.write(pic.astype("uint8"), 1)
    (lon,), (lat,) = rasterio.warp.transform("EPSG:32617", "EPSG:4326", [500200], [3000200])
    t = run(f, lat, lon, 400, d)
assert len(t) == 1 and t.iloc[0].length_m < 40, t

# A picture WITH an alpha band already marks "no sonar", so a solid-white (255) hull echo must stay (H13177 DtoN1).
rgba = np.clip(rng.normal(130, 6, (4, 400, 400)), 1, 254)
rgba[:3, 100:130, 100:108] = 255   # hull echo painted solid white ...
rgba[:3, 100:130, 108:120] -= 60   # ... and its shadow
rgba[3] = 255                      # alpha: everything has sonar ...
rgba[3, :, :20] = 0                # ... except an empty strip
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "fake_rgba.tif"
    with rasterio.open(f, "w", driver="GTiff", width=400, height=400, count=4, dtype="uint8", crs="EPSG:32617",
                       transform=from_origin(500000, 3000400, 1, 1), photometric="RGB", alpha="YES") as w:
        w.write(rgba.astype("uint8"))
    t = run(f, lat, lon, 400, d)
assert len(t) == 1 and t.iloc[0].echo_m2 > 150, t

# Whole-picture sweep: tiles, a hull on a tile seam counted once, an empty corner skipped, a depth-gap flag.
n, tile = 1500, 500
big = rng.normal(-30, 2, (n, n)).astype("float32")
hulls = {"A": (300, 300), "B": (1000, 495), "C": (1200, 1200)}  # B straddles the tile seam at column 500
for r, c in hulls.values():
    big[r:r + 30, c:c + 8] += 12
    big[r:r + 30, c + 8:c + 20] -= 12
big[660:760, 600:608] += 12        # hull D: 100 m long, crossing the outer (padded) edge of the tile below it
big[660:760, 608:620] -= 12
big[:, 900:902] += 12              # nadir stripe the whole way down
big[:400, 1100:] = -9999           # empty corner
depth = np.full((n, n), -20, "float32")
depth[1150:1280, 1150:1280] = -9999  # depth-map gap over hull C
with tempfile.TemporaryDirectory() as d:
    f, dep = Path(d) / "mosaic.tif", Path(d) / "depth.tif"
    for path, arr in ((f, big), (dep, depth)):
        with rasterio.open(path, "w", driver="GTiff", width=n, height=n, count=1, dtype="float32", nodata=-9999,
                           crs="EPSG:32617", transform=from_origin(500000, 3001500, 1, 1)) as w:
            w.write(arr, 1)
    t = run(f, None, None, 0, d, depth=dep, top=20, tile_px=tile)
    saved = pd.read_csv(Path(d) / "sonar_targets.csv")
assert len(t) == 4 and not t.on_seam.any(), t  # D once (not also as a cut-off piece); the tile edge at B is no seam
xy = rasterio.warp.transform("EPSG:4326", "EPSG:32617", t.lon.tolist(), t.lat.tolist())
got = sorted((round(3001500 - y), round(x - 500000)) for x, y in zip(*xy))  # (row, col) of each target
for (r, c), (gr, gc) in zip(sorted([(r + 15, c + 10) for r, c in hulls.values()] + [(710, 610)]), got):
    assert abs(gr - r) < 10 and abs(gc - c) < 10, got
gap = {round(3001500 - y) > 1100: g for y, g in zip(xy[1], t.in_depth_gap)}
assert gap == {True: True, False: False}, t
assert "dist_to_center_m" not in saved and "in_depth_gap" in saved
# A depth map stored in degrees: the coverage window must stay meters (it used to read a 15-degree window).
with tempfile.TemporaryDirectory() as d:
    deg = Path(d) / "lidar_degrees.tif"
    with rasterio.open(deg, "w", driver="GTiff", width=400, height=400, count=1, dtype="float32", nodata=-9999,
                       crs="EPSG:4326", transform=from_origin(-81.002, 27.002, 0.00001, 0.00001)) as w:
        w.write(np.full((400, 400), -5, "float32"), 1)
    (x,), (y,) = rasterio.warp.transform("EPSG:4326", "EPSG:32617", [-81.0], [27.0])
    assert depth_coverage(deg, [(x, y)], "EPSG:32617", [15]) == [1.0]
print("test_find_sonar_targets: all checks passed")
