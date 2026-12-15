# Desk Shipwreck Hunt: Tampa Bay Starter

**The big idea:** NOAA has already mapped the seafloor with sonar. A sunken boat shows up as a small, sharp
bump on the seafloor. NOAA also keeps a list of wrecks it already knows about. So:

> bumps on the seafloor − bumps that are already known = **mystery bumps worth a closer look**

Everything here is free. No paid accounts, no API keys.

---

## Step 0: Pick your starter patch

Use a small box just west of **Egmont Key**, at the mouth of Tampa Bay. It's about 5 km × 5 km:

| Edge  | Value |
|-------|-------|
| North | 27.62 |
| South | 27.57 |
| West  | -82.90 |
| East  | -82.85 |

Why so small? Sonar maps are huge. A small box keeps your computer fast and happy.

**Good news, we already checked:** NOAA has 7 detailed surveys touching this box. The best one is
**H13177, "6 NM West of Egmont Key"**, mapped in 2019 with modern multibeam sonar. It sits right on top
of the box.

---

## Step 1: Download the seafloor map (Sheet 1)

**Shortcut, straight to the file:** Make a folder called `data` inside this project folder. Then download
this file from survey H13177's folder at
https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/H12001-H14000/H13177/BAG/ and put it in `data`:

- `H13177_MB_1m_MLLW_1of2.bag` (264 MB, 1-meter squares, covers the whole survey)

> **Why "MLLW"?** It means depths are measured from average low tide, the same way nautical charts
> do it. Skip the "Ellipsoid" twins.

**Bonus files in the same survey folder** (handy later, for Step 6):

| Folder | File | What it is |
|--------|------|------------|
| `DR/` | `H13177_DR.pdf` (18 MB) | The crew's **report**: what they found and checked |
| `TIFF/` | `H13177_SSSAB_1m_455kHz_1of2.tiff` (224 MB) | A **side-scan sonar picture**, almost like a black-and-white photo of the seafloor |

**Or click your way there** (good practice for picking other places later):

1. Go to **NOAA's Bathymetric Data Viewer**: https://www.ncei.noaa.gov/maps/bathymetry/
2. Zoom in to Tampa Bay and find Egmont Key (the small island at the bay mouth).
3. In the layer list, turn on **NOS Hydrographic Surveys** and **BAG** (the shaded-relief one).
   - Colored patches = places a NOAA ship mapped the seafloor up close.
4. Use the **select/identify tool** to draw a box over your starter patch.
5. You'll see a list of surveys. Pick one that **has BAG files**. Newer surveys (names starting with
   **H12** or **H13**) are usually the sharpest.
6. Download **one** `.bag` file that covers your box. Choose the **smallest number in meters**
   (like `1m` or `2m`) you can find, because smaller numbers mean a sharper picture.
7. Make a folder called `data` inside this project folder and put the file there.

> **What's a BAG file?** It's a grid of depth numbers, like a giant spreadsheet where every square
> says "the seafloor here is 9.4 meters deep."

> The buttons on NOAA's site get moved around now and then. If something has a slightly different
> name, look for the closest match.

**Backup plan:** If you can't find a BAG, NOAA's **BlueTopo** maps are GeoTIFF files (`.tif`) and work too:
https://nauticalcharts.noaa.gov/data/bluetopo.html. They're blurrier, so you'll only spot big wrecks.

---

## Step 2: Download the known wrecks (Sheet 2)

NOAA retired its old wreck database (AWOIS). The up-to-date list now lives in **ENC Direct**.

1. Go to **ENC Direct to GIS**: https://encdirect.noaa.gov/
2. Zoom to the same spot near Egmont Key.
3. Choose the **Approach** or **Harbor** map group. These are the detailed ones near the bay.
4. Open the **Extract / Download data** tool and draw a box a little **bigger** than your patch.
   Bigger is better here, because you want wreck pins just outside your box too.
5. Tick the layers for **Wrecks** and **Obstructions**.
6. Pick **Shapefile** as the format and download the zip.
7. Unzip it into `data\wrecks`. You'll see files ending in `.shp`. Those are the ones you need.

> **What's a shapefile?** It's a list of map pins. Each pin is one known wreck or obstruction.

**Shortcut, no clicking:** these three commands ask ENC Direct for the pins around the box and save
them as map files. Run them in PowerShell from this folder:

```powershell
New-Item -ItemType Directory -Force data\wrecks
```

```powershell
Invoke-WebRequest "https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_approach/MapServer/39/query?geometry=-82.92,27.55,-82.83,27.64&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=*&outSR=4326&f=geojson" -OutFile data\wrecks\wrecks.geojson
```

```powershell
Invoke-WebRequest "https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_approach/MapServer/36/query?geometry=-82.92,27.55,-82.83,27.64&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=*&outSR=4326&f=geojson" -OutFile data\wrecks\obstruction_points.geojson
```

```powershell
Invoke-WebRequest "https://encdirect.noaa.gov/arcgis/rest/services/encdirect/enc_approach/MapServer/161/query?geometry=-82.92,27.55,-82.83,27.64&geometryType=esriGeometryEnvelope&inSR=4326&spatialRel=esriSpatialRelIntersects&outFields=*&outSR=4326&f=geojson" -OutFile data\wrecks\obstruction_areas.geojson
```

**What's in there** (checked December 2026): **1** "dangerous wreck", **14** obstruction pins, and
**5** obstruction areas. One of the areas is a **fish haven**, which is an artificial reef. One pin is
named **DtoN11**, short for "danger to navigation," a spot a survey crew reported.

---

## Step 3: Set up Python (one time only)

Open **PowerShell** in this folder and run these one at a time.

Make a private toolbox for this project:

```powershell
py -3.12 -m venv .venv
```

Put the tools in the toolbox (takes a few minutes):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Check that everything works with a fake seafloor (no downloads needed):

```powershell
.\.venv\Scripts\python.exe test_find_bumps.py
```

If you see **SELF-TEST PASSED**, you're ready.

> Python 3.12 is used on purpose. Your newer Python 3.15 is too new for some of these map tools.

---

## Step 4: Hunt!

If you used both shortcuts, run this. It's one long line:

```powershell
.\.venv\Scripts\python.exe find_bumps.py data\H13177_MB_1m_MLLW_1of2.bag data\wrecks\wrecks.geojson data\wrecks\obstruction_points.geojson data\wrecks\obstruction_areas.geojson --box -82.90 27.57 -82.85 27.62
```

If you clicked through ENC Direct instead, swap in your `.shp` file names.

> **What's `--box`?** The survey file covers about 150 km², which is over 100 million squares, too much
> for most home computers at once. `--box` tells the script to look **only inside your starter patch**.
> To explore more later, move the box (west, south, east, north).

**What the script does, in plain words:**

1. **Loads the seafloor map** and the **wreck pins**, and puts them on the same map.
2. **Looks for sharp bumps.** It asks every spot: "Do you stick up at least 1 meter higher than
   the floor around you, and are you narrower than 60 meters?" Big gentle hills fail that test.
   Boat-sized lumps pass.
3. **Throws out bumps within 100 meters of a known wreck pin.** Those are already found.
4. **Ranks what's left** by height and keeps the top 10.
5. **Saves two files** in the `results` folder:
   - `mystery_bumps.png`: a shaded seafloor picture. Yellow circles are mystery bumps and red X's
     are known wrecks.
   - `mystery_bumps.csv`: the top 10 with latitude, longitude, height, and length × width.

**Knobs you can turn** (add them to the end of the command):

| Knob | What it does | Default |
|------|--------------|---------|
| `--min-height 0.5` | Catch smaller bumps (and more junk) | 1 m |
| `--min-distance 200` | Stay farther from known wrecks | 100 m |
| `--max-length 80` | Skip bumps longer than this, measured halfway down from the top (long sand ridges are; `0` turns it off) | 60 m |
| `--max-width 30` | Skip bumps wider than this, measured the same way | 25 m |
| `--min-length 8` | Skip bumps shorter than this (1–2 square spikes are usually sonar noise). `0` turns it off | 6 m |
| `--min-drop-sides 2` | Skip bumps that don't stand clearly above at least this many of their 4 sides (north, east, south, west). Stair-step ledges have high ground behind them. The seafloor's overall tilt is taken out first, so a boat lying on a slope still counts. `0` turns it off | 3 |
| `--merge-dist 40` | Hits closer than this count as one object; keep the tallest (`0` turns it off) | 25 m |
| `--window 100` | Search window: only things narrower than this count as "sticking up" | 60 m |
| `--top 25` | List more bumps | 10 |
| `--box W S E N` | Only look inside this lon/lat box | whole file |
| `--edge-buffer 10` | Skip bumps this close to an empty edge (sonar is noisiest at the edges; `0` turns it off) | 5 m |

**If the BAG file won't open:** open it in QGIS, right-click the layer, choose **Export → Save As…**,
pick **GeoTIFF**, and run the script on that `.tif` file instead. (On this PC it opens fine, because
the installed tools can read BAG files.)

---

## Step 5: Look at your bumps in QGIS

1. Install QGIS (free): https://qgis.org
2. Drag your `.bag` (or `.tif`) file into QGIS.
3. Go to **Layer → Add Layer → Add Delimited Text Layer**, pick `results\mystery_bumps.csv`, and set
   **X = lon** and **Y = lat** with coordinate system **EPSG:4326**.
4. Drag in your wreck `.shp` files too.
5. Zoom in close on each mystery bump.

---

## Step 5½: Make a close-up picture of one bump

`inspect_bump.py` makes an 80 m × 80 m close-up of a bump. The left side shows the **depth map**, with
contour lines, a compass arrow, a scale bar and the object's measured size. The right side (optional)
shows the **sonar picture** of the same spot.

Look at bump #3 from your list:

```powershell
.\.venv\Scripts\python.exe inspect_bump.py data\H13177_MB_1m_MLLW_1of2.bag --csv results\mystery_bumps.csv --rank 3
```

Look at any spot by latitude and longitude (**latitude first**), with a sonar picture next to it and a known
wreck underneath for comparison:

```powershell
.\.venv\Scripts\python.exe inspect_bump.py data\H13177_MB_50cm_MLLW_2of2.bag --sidescan data\sidescan\H13177_SSSAB_1m_455kHz_1of2.tiff --at 27.538056 -82.869908 --name "#124" --compare 27.538082 -82.869977 --compare-name "DtoN1 (known wreck)"
```

The picture is saved as `results\inspect_<name>.png`. Use `--width 150` to zoom out. For a variable-resolution (VR) BAG, `--res 1` or `--res 0.5` asks for finer squares (capped at the finest detail the file really has).

**Where do sonar pictures come from?** Each survey's folder on NOAA's site has one of these:
- `TIFF/` holds **side-scan** pictures, like a black-and-white photo taken with sound.
- `MBAB/` holds **backscatter** pictures, which show how hard or soft the seafloor is. Metal and rock
  show up bright.

**How to read the pair:** a real object shows up in **both** pictures. A bump that's only in the depth map,
with nothing in the sonar picture, is usually bad data.

---

## Step 6: Is it a boat, or just a rock, coral, or sand?

Most bumps will turn out to be natural. That's normal. Here's how to tell them apart:

| It's probably… | If it looks like… |
|----------------|-------------------|
| 🚢 **A boat hull** | **Long and straight-sided**, with a pointy or boxy end. Usually 15–100 m long and 2–6 m tall. Often has a **scoured dip** (a moat) dug around it by currents, and sometimes **scattered debris** nearby. |
| 🪨 **A rock or ledge** | Lumpy and **uneven**, with no straight lines. Often part of a longer ridge. |
| 🪸 **A coral head** | **Round blobs**, often in **clusters** of several. |
| 🏖️ **Sand ripples or waves** | **Rows** of bumps that **repeat**, evenly spaced and parallel, like a washboard. |
| 🏗️ **An artificial reef** | Very common near Tampa Bay! Counties sink old boats, concrete, and bridge pieces on purpose to make fish habitat. Check the **Florida FWC artificial reef locations** list before getting excited. |

**More ways to double-check:**

- **Change the sun.** In QGIS, set the layer to Hillshade and change the light direction. Straight
  edges pop out from some angles.
- **Measure it.** Use QGIS's ruler tool. A 300-meter-long bump is not a boat.
- **Read the survey's report.** Every NOAA survey comes with a **Descriptive Report** (a PDF, on the
  same Data Viewer page). The ship's crew often lists features they checked out.
- **Compare years.** If two surveys from different years cover the same spot, check both. Sand moves
  over time, but a wreck stays put.
- **Check the nautical chart.** NOAA's online chart viewer may show a small symbol that didn't make
  it into your download.

## Be a good wreck hunter

Many Florida wrecks are **protected by law**. Shipwrecks in Florida state waters belong to the state,
and some are war graves. Finding a wreck on a map is great. **Don't dive it and take things.** If you
think you've found something real, report it to the **Florida Bureau of Archaeological Research**.
Old abandoned wrecks in state waters are also covered by the federal **Abandoned Shipwreck Act** (1987).

**Keep your finds private.** Your hits and favorites live in `results\` (and pinned spots in
`results\favorites.json`), which `.gitignore` keeps out of git. Don't post exact positions of possible
uncharted wrecks online: share the tool, not the treasure map.

---

## Next hunts: fresh ground with no stripes

**Watch out for this trick:** "complete coverage" in a report doesn't always mean the **depth map** is
complete. In H13177, "complete coverage" meant **side-scan** covered everything while the multibeam ran in
stripes. Look for **"complete coverage MBES"** or **"complete coverage multibeam"**. MBES means multibeam.

These three 2019 surveys sit next to each other **13–19 miles south of Cape St. George** (off Apalachicola).
Each report says "complete coverage multibeam", and the coastal charts show **no fish havens** inside them.
None is in a ship channel. Each one's folder is at
`https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/H12001-H14000/<SURVEY>/`.

| Survey | Depth map (`BAG/`) | Sonar picture (`MBAB/`) | Known wrecks inside |
|--------|--------------------|-------------------------|---------------------|
| **H13284** (16 mi S of Cape St. George) | `H13284_MB_2m_MLLW_2of2.bag` (161 MB) | `H13284_MBAB_1m_GoLiberty_400kHz_1of1.tif` (164 MB) | 0 (the charted wreck at 29.40326, -85.01341 sits just outside the mapped area). A crew-found obstruction at 29.399307, -84.960940 is inside. |
| **H13287** (13 mi S of St. George Island) | `H13287_MB_2m_MLLW_2of2.bag` (242 MB) | `H13287_MBAB_1m_MV_GoLiberty_Pelagos_400kHz_1of1.tif` (238 MB) | 0 |
| **H13283** (19 mi S of Cape St. George) | `H13283_MB_2m_MLLW_1of1.bag` (188 MB) | `H13283_MBAB_2m_400kHz_1of1.tif` (42 MB) | 1, at 29.329587, -84.917205 (4.2 m tall, found in 2019). **Great for comparing!** |

Good to know:
- These maps use **2 m squares**, so they're blurrier than H13177's 50 cm patch. Boats shorter than about
  15 m may look like a smudge, so lower `--min-height` to around `0.5`.
- Use `--box` to pick a starter patch about 5 km wide, just like before.
- Fetch wreck pins with the same ENC Direct commands, but use `enc_coastal` in place of `enc_approach`,
  and change the box numbers to match the survey.
- Check the **FWC artificial reef list** too. Not every reef is on the charts.

### Hunt many surveys at once: `run_batch.py`

```powershell
.\.venv\Scripts\python.exe run_batch.py H13287 H13283
```

For each survey it does everything above by itself:
1. Downloads the depth map and sonar picture into `data\<SURVEY>\` (skipped if they're already there).
2. Traces the survey's **real** mapped outline and grabs chart pins and FWC reefs inside it (plus 100 m).
3. Hunts at 0.5 m (no longer than 60 m, no wider than 25 m, 12 m from empty edges, 100 m from pins).
   If nothing survives, it tries once more at 0.3 m for tight boat-sized blobs (25 m × 12 m).
   A huge map (like a skinny diagonal strip inside a giant rectangle) is cut into overlapping tiles,
   empty tiles are skipped, and the same bump seen by two tiles is counted once.
4. Makes a report card for up to 3 hits per survey (`results\<SURVEY>\card_<rank>.png`), with
   H13283's charted wreck underneath for comparison. Download H13283 once for that.
5. Adds every hit to **`results\master_hits.csv`**, with the survey and the pass it came from.
   Running a survey again replaces only its own rows.

---

## Shallow spots: airplane LiDAR maps (beaches, inlets, passes)

Ships can't map water only 1-10 m deep very well, so for beaches and passes NOAA and the Army Corps fly an
airplane with a green laser that sees through clear water. These "topobathy" maps cover land **and** shallow
seafloor in one picture, usually with 1 m squares.

**Where to get them (free):**
1. **NOAA Data Access Viewer:** https://coast.noaa.gov/dataviewer/ → Elevation → draw a box over your spot
   (Egmont Key and the Tampa Bay passes, Destin, the Treasure Coast...) → pick a dataset with **"Topobathy"**
   and **"DEM"** in its name (for example "2022 USACE NCMP Topobathy Lidar DEM: Gulf Coast (FL)").
   When it asks how you want it: **GeoTIFF**, **UTM**, horizontal **meters**, vertical **meters**.
   It's emailed to you as a download link. Put the `.tif` in `data\lidar\`.
   Faster, no email: NOAA's open storage https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/index.html →
   `dem/` → a `USACE_...Topobathy...` or `NGS_...Topobathy...` folder. Those tiles come in **degrees**
   (lat/lon), which is fine: see below.
2. **USGS CoNED topobathy models:** https://www.usgs.gov/special-topics/coastal-national-elevation-database-applications-project
   (viewer: https://topotools.cr.usgs.gov/topobathy_viewer/, downloads through USGS EarthExplorer).

**Hunt it** (the same rules as our survey hunts):

```powershell
.venv\Scripts\python.exe find_bumps.py data\lidar\egmont_topobathy.tif data\wrecks\wrecks.geojson data\wrecks\obstruction_points.geojson --min-height 0.5 --min-length 6 --max-length 60 --max-width 25 --edge-buffer 12 --min-drop-sides 3 --merge-dist 25 --out results\lidar_egmont
```

What the hunter does for you automatically:
- Everything above 0 m (beach, dunes, docks, buildings) is hidden, so only the seafloor gets hunted.
- Thin 1-2 square cracks between laser flight lines get filled.
- A map in **feet** is refused with a message. Download it again in meters.
- A map laid out in **degrees** (lat/lon) is turned into UTM meters on the fly (1 m squares, keeping the
  highest reading in each). Only the part being hunted gets converted; a big degree map (over 16 million
  squares) must be hunted with `--box` so it fits in memory. Report cards work on it too.

Good to know: the laser only sees through **clear** water, so murky spots come out as holes. Big tiles can
be slow; add `--box WEST SOUTH EAST NORTH` to hunt one part at a time. Shallow wrecks are often popular dive
sites and many are protected: look, don't touch.

---

## One command: hunt a spot

```powershell
.venv\Scripts\python.exe hunt.py --lat 27.538056 --lon -82.869908 --radius 5000 --dry-run
```

It lists the NOAA surveys with depth maps inside the circle. Leave out `--dry-run` to hunt the new ones
(downloads, hunt, report cards), fact-check every hit, look for magnetic spikes, rebuild `results\index.html`
and print the hits inside the circle. Add `--grade` to let the local vision AI grade the cards.

## Buried iron: magnetometer lines

A magnetometer towed behind a boat feels iron (cannons, anchors, ship hardware) even under sand, but only when
it passes within about 20-50 m (a whole steel ship: a few hundred meters). NCEI keeps free ship lines:
1. Open https://www.ngdc.noaa.gov/trackline/request/?surveyIds=BOEM-2015-L1 (a 2015 sand survey along
   Florida's Atlantic coast with 420,913 magnetometer readings), type your email and press Request Data.
2. Unzip the emailed files and put the `.m77t` files in `data\mag\`.
3. Run `.venv\Scripts\python.exe find_mag_anomalies.py`. Spikes go to `results\mag_anomalies.csv`, each
   with the nearest depth hit and sonar target.

## Local AI second opinion on the cards (optional)

Install LM Studio, download a **vision** model (it can see pictures, e.g. Qwen2.5-VL 7B or Gemma 3 4B), load it,
press Developer -> Start Server, then run `.venv\Scripts\python.exe grade_cards.py` and `make_index.py`.
Each card gets Likely Hull / Man-Made Object / Coral/Rock / Sand/Noise and a one-sentence reason. Everything
stays on your PC. It is a second opinion only: always look at the card yourself.

## Pin your favorite spots

`make_index.py` shows the spots listed in `results\favorites.json` at the top of `results\index.html`.
It's a plain list; every entry needs these fields (`cards` are picture paths inside `results\`):

```json
[{"name": "H13177 DtoN1 (charted wreck)", "lat": 27.538056, "lon": -82.869908, "depth": "about 12 m",
  "size": "about 40 x 40 m", "note": "known wreck, used as the answer key", "cards": []}]
```

## Known limits (help welcome)

- **Stitched sonar mosaics.** Where sonar strips were glued together (seen badly in H12061, Pensacola) the
  sharp light/dark triangles look like echo + shadow. `find_sonar_targets.py` now lists targets with a
  *hard shadow* first (darker than 95% of the seafloor within 150 m, `shadow_pct` 5 or less): every charted
  wreck on H13177 passed, while a typical seam doesn't. On noisy mosaics, seams can still have black corners
  and real low objects can have weak shadows, so always look at the cards.
- **Magnetometer files.** `find_mag_anomalies.py` is only tested on made-up lines; no real MGD77T file has
  been run through it yet.
- **AI grades** (`grade_cards.py`) are a second opinion. The model sometimes describes things that aren't
  on the card and can give one spot two different answers.
- **Memory.** Made for a PC with about 1 GB free: big maps are scanned in tiles, and big degree-based LiDAR
  maps (over 16 million squares) need `--box`.
- **Windows first.** Commands are written for PowerShell; the Python itself is plain and should run elsewhere.

## What's next (where your RTX 3060 comes in)

This starter doesn't need your graphics card. It's simple math. Once you've checked a handful of
bumps by eye and labeled them "boat" or "not boat," you can train a small AI model on those labels.
It would learn the shape of a hull and rank bumps better than height alone. That's the step where
the GPU helps.
