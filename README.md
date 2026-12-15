# <img src="docs/readme-banner.jpg" alt="Desk Shipwreck Hunt" width="100%">

**Hunt for uncharted shipwrecks from your desk, using free NOAA seafloor maps and a little Python.**

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![No API keys](https://img.shields.io/badge/API%20keys-none%20needed-brightgreen)
![Self-tests: 9](https://img.shields.io/badge/self--tests-9%20offline-brightgreen)

NOAA ships have already mapped huge parts of the seafloor with sonar. A sunken boat shows up as a small,
sharp bump on those maps, and as a bright echo with a dark shadow on sonar pictures. NOAA also keeps lists of
the wrecks it already knows about. So:

> **bumps on the seafloor − wrecks that are already known = mystery spots worth a closer look**

Everything here is free: no paid accounts, no API keys, no cloud. It runs on an ordinary Windows PC.

<p align="center">
  <img src="docs/demo.gif" width="1000" height="660"
       alt="15-second demo: make_index.py builds the results page, the charted wreck's report card opens, and the table is filtered to survey H13177">
  <br>
  <em>15-second demo with one charted wreck and two made-up examples.
  <a href="docs/dashboard.png">Still picture of the results page</a>.</em>
</p>

> [!IMPORTANT]
> **Look, don't touch.** Many wrecks are protected by law, and some are war graves. This project is for
> finding and studying wrecks on maps only. See [Be a good wreck hunter](#-be-a-good-wreck-hunter).

---

<a name="-contents"></a>

## <img src="docs/icons/contents.svg" width="26" height="26" alt=""> Contents

- [How it works](#-how-it-works)
- [What's in the box](#-whats-in-the-box)
- [Quick start](#-quick-start)
- [Your first hunt: Tampa Bay](#-your-first-hunt-tampa-bay)
- [More ways to hunt](#-more-ways-to-hunt)
- [Is it a boat?](#-is-it-a-boat-or-just-a-rock-coral-or-sand)
- [Known limits](#-known-limits-help-welcome)
- [Be a good wreck hunter](#-be-a-good-wreck-hunter)
- [Contributing](#-contributing)

---

<a name="-how-it-works"></a>

## <img src="docs/icons/scan.svg" width="26" height="26" alt=""> How it works

![Scan NOAA depth maps and sonar, check known sites and rank the remaining candidates.](docs/workflow.png)

<details>
<summary>View the data sources and processing steps</summary>

```mermaid
flowchart LR
    A["NOAA depth map<br/>(BAG / GeoTIFF / LiDAR)"] --> B["Find boat-sized bumps"]
    C["NOAA sonar picture<br/>(side-scan / backscatter)"] --> D["Find echo + shadow pairs"]
    B --> E["Fact-check: chart pins,<br/>FWC reefs, old AWOIS list"]
    D --> E
    E --> F["Report cards +<br/>results page"]
```

</details>

1. **Find bumps.** Every spot on the depth map is asked: "Do you stick up clearly above the floor around
   you, and are you about the size of a boat?" Big gentle hills and long sand ridges fail. Boat-sized lumps pass.
2. **Find sonar targets.** On sonar pictures, a solid object makes a bright echo, then a black shadow
   behind it where no sound reaches. The finder looks for that pair.
3. **Fact-check.** Anything near a charted wreck, an artificial reef or an old wreck record is marked
   as known. What's left gets a `boat_score` from 0 to 100.
4. **Look closer.** Each top spot gets a **report card**: a close-up of the depth map and the sonar picture,
   side by side with a known wreck for comparison. Everything lands on one page you can double-click.

---

<a name="-whats-in-the-box"></a>

## <img src="docs/icons/tools.svg" width="26" height="26" alt=""> What's in the box

| Script | What it does |
|--------|--------------|
| `hunt.py` | **One command:** finds NOAA surveys in a circle, hunts them, fact-checks, and rebuilds the results page |
| `run_batch.py` | Downloads and hunts whole surveys by name (`H13287 H13283 ...`) |
| `find_bumps.py` | Finds boat-sized bumps on one depth map and skips known wrecks |
| `find_sonar_targets.py` | Finds bright-echo + dark-shadow pairs on sonar pictures |
| `inspect_bump.py` | Draws a close-up report card of one spot |
| `check_hits.py` | Fact-checks every hit against chart pins, reefs and old wreck records; adds `boat_score` |
| `make_index.py` | Builds `results\index.html`: favorites, top hits, a searchable table and a command cheat sheet |
| `find_mag_anomalies.py` | Finds iron "spikes" in free magnetometer ship lines |
| `grade_cards.py` | Optional: a local AI on your own PC gives each report card a second opinion |
| `depth_io.py` | Shared helper that opens every kind of depth map |
| `test_*.py` | Nine quick offline self-tests with fake seafloors (no downloads) |

---

<a name="-quick-start"></a>

## <img src="docs/icons/start.svg" width="26" height="26" alt=""> Quick start

You need **Windows**, **Python 3.12** and about **1 GB of free memory**. Open **PowerShell** in this folder.

**1. Make a private toolbox for this project:**

```powershell
py -3.12 -m venv .venv
```

**2. Put the tools in it** (takes a few minutes):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**3. Check that everything works** with a fake seafloor (no downloads needed):

```powershell
.\.venv\Scripts\python.exe test_find_bumps.py
```

If you see **SELF-TEST PASSED**, you're ready.

**4. See which NOAA surveys cover a spot** (this example circle is around a known, charted wreck):

```powershell
.\.venv\Scripts\python.exe hunt.py --lat 27.538056 --lon -82.869908 --radius 5000 --dry-run
```

Leave out `--dry-run` to really hunt: it downloads the maps, hunts them, fact-checks every hit, makes report
cards and rebuilds `results\index.html`. Add `--grade` to let a local AI grade the cards.

> [!NOTE]
> Python 3.12 is used on purpose. Newer versions can be too new for some of the map tools.

---

<a name="-your-first-hunt-tampa-bay"></a>

## <img src="docs/icons/map.svg" width="26" height="26" alt=""> Your first hunt: Tampa Bay

Want to see each step by hand? This walk-through hunts a small box just west of **Egmont Key**, at the
mouth of Tampa Bay. It uses survey **H13177** ("6 NM West of Egmont Key"), mapped in 2019 with modern
multibeam sonar.

| Edge | North | South | West | East |
|------|-------|-------|------|------|
| Value | 27.62 | 27.57 | -82.90 | -82.85 |

The box is about 5 km × 5 km. Sonar maps are huge, and a small box keeps your computer fast and happy.

### Step 1: Download the seafloor map

Make a folder called `data`. Download this file from
[H13177's BAG folder](https://data.ngdc.noaa.gov/platforms/ocean/nos/coast/H12001-H14000/H13177/BAG/) and put it there:

- `H13177_MB_1m_MLLW_1of2.bag` (264 MB, 1-meter squares)

> [!TIP]
> **What's a BAG file?** A grid of depth numbers, like a giant spreadsheet where every square says
> "the seafloor here is 9.4 meters deep." **MLLW** means depths are measured from average low tide, the
> same way nautical charts do it. Skip the "Ellipsoid" twins.

Handy extras in the same survey folder:

| Folder | File | What it is |
|--------|------|------------|
| `DR/` | `H13177_DR.pdf` (18 MB) | The crew's **report**: what they found and checked |
| `TIFF/` | `H13177_SSSAB_1m_455kHz_1of2.tiff` (224 MB) | A **side-scan sonar picture**, almost like a black-and-white photo taken with sound |

<details>
<summary><b>Pick a different place by clicking around NOAA's map</b></summary>

1. Open **NOAA's Bathymetric Data Viewer**: https://www.ncei.noaa.gov/maps/bathymetry/
2. Zoom to your spot.
3. In the layer list, turn on **NOS Hydrographic Surveys** and **BAG**. Colored patches are places a NOAA
   ship mapped the seafloor up close.
4. Use the **select/identify tool** to draw a box over your spot.
5. Pick a survey that **has BAG files**. Newer surveys (names starting with **H12** or **H13**) are usually
   the sharpest.
6. Download **one** `.bag` file. Pick the **smallest number in meters** (`1m`, `2m`): smaller means sharper.

NOAA's buttons move around now and then. If something has a slightly different name, look for the closest match.

**No BAG?** NOAA's **BlueTopo** maps are GeoTIFFs and work too: https://nauticalcharts.noaa.gov/data/bluetopo.html.
They're blurrier, so you'll only spot big wrecks.

</details>

### Step 2: Download the known wrecks

The up-to-date list of charted wrecks lives in NOAA's **ENC Direct**. These commands ask it for the wreck
and obstruction pins around the box and save them as map files:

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

In December 2026 that gave **1** dangerous wreck, **14** obstruction pins and **5** obstruction areas
(one is a **fish haven**, an artificial reef).

<details>
<summary><b>Or download the pins by clicking</b></summary>

1. Open **ENC Direct to GIS**: https://encdirect.noaa.gov/
2. Zoom to the same spot and choose the **Approach** or **Harbor** map group.
3. Open **Extract / Download data** and draw a box a little **bigger** than your patch, so you also catch
   pins just outside it.
4. Tick **Wrecks** and **Obstructions**, pick **Shapefile**, and download the zip.
5. Unzip it into `data\wrecks`. The files ending in `.shp` are the ones you need.

</details>

### Step 3: Hunt!

One long line:

```powershell
.\.venv\Scripts\python.exe find_bumps.py data\H13177_MB_1m_MLLW_1of2.bag data\wrecks\wrecks.geojson data\wrecks\obstruction_points.geojson data\wrecks\obstruction_areas.geojson --box -82.90 27.57 -82.85 27.62
```

`--box` (west, south, east, north) tells the script to look only inside your patch. The whole survey is
over 100 million squares, too much for most home computers at once.

**What it does:**

1. Loads the seafloor map and the wreck pins onto the same map.
2. Finds bumps that stick up at least 1 m and are narrower than 60 m.
3. Throws out bumps within 100 m of a known wreck pin: those are already found.
4. Ranks what's left by height and saves the top 10 in `results\`:
   - `mystery_bumps.png`: a shaded seafloor picture, with yellow circles for mystery bumps and red X's for known wrecks
   - `mystery_bumps.csv`: latitude, longitude, height and size of each bump

<details>
<summary><b>Knobs you can turn</b> (add them to the end of the command)</summary>

| Knob | What it does | Default |
|------|--------------|---------|
| `--min-height 0.5` | Catch smaller bumps (and more junk) | 1 m |
| `--min-distance 200` | Stay farther from known wrecks | 100 m |
| `--max-length 80` | Skip bumps longer than this (long sand ridges are), measured halfway down from the top. `0` turns it off | 60 m |
| `--max-width 30` | Skip bumps wider than this, measured the same way | 25 m |
| `--min-length 8` | Skip bumps shorter than this (1-2 square spikes are usually sonar noise). `0` turns it off | 6 m |
| `--min-drop-sides 2` | Skip bumps that don't stand clearly above at least this many of their 4 sides. Stair-step ledges have high ground behind them. The seafloor's tilt is taken out first, so a boat on a slope still counts. `0` turns it off | 3 |
| `--merge-dist 40` | Hits closer than this count as one object; the tallest is kept. `0` turns it off | 25 m |
| `--window 100` | Only things narrower than this count as "sticking up" | 60 m |
| `--top 25` | List more bumps | 10 |
| `--box W S E N` | Only look inside this lon/lat box | whole file |
| `--edge-buffer 10` | Skip bumps this close to an empty edge, where sonar is noisiest. `0` turns it off | 5 m |

The settings that worked best on real surveys:
`--max-length 60 --max-width 25 --min-length 6 --edge-buffer 12 --min-drop-sides 3 --merge-dist 25`.

</details>

### Step 4: Make a report card

`inspect_bump.py` draws an 80 m × 80 m close-up: the **depth map** on the left (with contour lines, a compass
arrow, a scale bar and the object's measured size) and, optionally, the **sonar picture** on the right.

<p align="center">
  <img src="docs/demo_card.png" width="1376" height="691"
       alt="Report card of the charted wreck H13177 DtoN1: a 34 by 18 meter block standing 3.2 m above the seafloor on the depth map, and a bright echo with a black shadow on the sonar picture">
  <br>
  <em>A report card of a known, charted wreck (H13177 DtoN1, off Tampa Bay): the depth map on the left
  shows a 34 × 18 m object standing 3.2 m tall; the sonar picture on the right shows its bright echo and black shadow.</em>
</p>

Bump #3 from your list:

```powershell
.\.venv\Scripts\python.exe inspect_bump.py data\H13177_MB_1m_MLLW_1of2.bag --csv results\mystery_bumps.csv --rank 3
```

Any spot by latitude and longitude (**latitude first**), with a sonar picture and a known wreck underneath
for comparison:

```powershell
.\.venv\Scripts\python.exe inspect_bump.py data\H13177_MB_50cm_MLLW_2of2.bag --sidescan data\sidescan\H13177_SSSAB_1m_455kHz_1of2.tiff --at 27.538056 -82.869908 --name "#124" --compare 27.538082 -82.869977 --compare-name "DtoN1 (known wreck)"
```

The card is saved as `results\inspect_<name>.png`. Use `--width 150` to zoom out, and `--res 1` or
`--res 0.5` for finer squares on variable-resolution (VR) maps.

> [!TIP]
> **A real object shows up in both pictures.** A bump in the depth map with nothing in the sonar picture
> is usually bad data. Sonar pictures live in each survey's `TIFF/` folder (**side-scan**) or `MBAB/`
> folder (**backscatter**, which shows hard things like metal and rock as bright).

### Step 5: Look around in QGIS (optional)

1. Install [QGIS](https://qgis.org) (free) and drag in your `.bag` file.
2. **Layer → Add Layer → Add Delimited Text Layer**, pick `results\mystery_bumps.csv`, and set
   **X = lon**, **Y = lat**, coordinate system **EPSG:4326**.
3. Drag in your wreck files too, and zoom in on each mystery bump.

If a BAG won't open in Python, open it in QGIS, right-click the layer, **Export → Save As… → GeoTIFF**,
and hunt the `.tif` instead.

---

<a name="-more-ways-to-hunt"></a>

## <img src="docs/icons/compass.svg" width="26" height="26" alt=""> More ways to hunt

### Hunt many surveys at once

```powershell
.\.venv\Scripts\python.exe run_batch.py H13287 H13283
```

For each survey it:

1. Downloads the depth map and sonar picture into `data\<SURVEY>\` (skipped if they're already there).
2. Traces the survey's **real** mapped outline and grabs chart pins and FWC reefs inside it.
3. Hunts at 0.5 m with the best settings. If nothing survives, it tries once more at 0.3 m for tight,
   boat-sized blobs. Huge maps are scanned in overlapping tiles so they fit in memory.
4. Makes report cards for up to 3 hits per survey (`results\<SURVEY>\card_<rank>.png`).
5. Adds every hit to `results\master_hits.csv`. Running a survey again replaces only its own rows.

> [!WARNING]
> **"Complete coverage" doesn't always mean a complete depth map.** In some surveys only the side-scan
> covered everything while the multibeam ran in stripes. In the survey's report (the `DR/` PDF), look for
> **"complete coverage MBES"** or **"complete coverage multibeam"**.

### Sonar pictures: echo + shadow

```powershell
.\.venv\Scripts\python.exe find_sonar_targets.py data\sidescan\H13177_SSSAB_1m_455kHz_1of2.tiff --center 27.538056 -82.869908 --size 4000
```

It looks in a square box of a side-scan or backscatter picture for a **bright echo touching a dark shadow**,
8-120 m long. Targets with a **hard shadow** (darker than 95% of the seafloor within 150 m) are listed first,
because that's what a real object does: it blocks the sound. Results go to `sonar_targets.csv`.

- Leave out `--center` to sweep the whole picture in tiles.
- Add `--depth <BAG>` to see how much of each target the depth map covers.
- Answer key: the charted wreck **H13177 DtoN1** comes out **#1**, a few meters from its chart pin.

### Fact-check and the results page

```powershell
.\.venv\Scripts\python.exe check_hits.py
```

```powershell
.\.venv\Scripts\python.exe make_index.py
```

`check_hits.py` looks 1 km around every hit in `results\master_hits.csv` for chart pins, FWC artificial reefs
and old **AWOIS** wreck records (which catches pins that were plotted in the wrong place). It lists other NOAA
surveys over each spot, adds a `boat_score` from 0 to 100, and prints a **shortlist**: nothing known within
1 km, at least 1 m tall, and at least twice as long as wide.

`make_index.py` builds `results\index.html`, a page you can double-click. It shows your pinned favorites, the
top 8 mystery hits picked automatically, a searchable table of every hit, and a command cheat sheet.

**Pin your favorites** in `results\favorites.json`. Each entry needs these fields (`cards` are picture paths
inside `results\`):

```json
[{"name": "H13177 DtoN1 (charted wreck)", "lat": 27.538056, "lon": -82.869908, "depth": "about 12 m",
  "size": "about 40 x 40 m", "note": "known wreck, used as the answer key", "cards": []}]
```

### Shallow water: airplane LiDAR maps

Ships can't map water only 1-10 m deep very well, so for beaches, inlets and passes NOAA and the Army Corps
fly an airplane with a green laser that sees through clear water. These **topobathy** maps cover land **and**
shallow seafloor, usually with 1 m squares.

**Where to get them (free):**

- **NOAA Data Access Viewer:** https://coast.noaa.gov/dataviewer/ → Elevation → draw a box → pick a dataset
  with **"Topobathy"** and **"DEM"** in its name. Ask for **GeoTIFF**, **UTM**, **meters** and **meters**. A
  download link is emailed to you. Put the `.tif` in `data\lidar\`.
- **Faster, no email:** NOAA's open storage https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/index.html →
  `dem/` → a `USACE_...Topobathy...` or `NGS_...Topobathy...` folder. These tiles are in degrees, which is fine.
- **USGS CoNED topobathy models:** https://www.usgs.gov/special-topics/coastal-national-elevation-database-applications-project

```powershell
.\.venv\Scripts\python.exe find_bumps.py data\lidar\egmont_topobathy.tif data\wrecks\wrecks.geojson data\wrecks\obstruction_points.geojson --min-height 0.5 --min-length 6 --max-length 60 --max-width 25 --edge-buffer 12 --min-drop-sides 3 --merge-dist 25 --out results\lidar_egmont
```

The hunter automatically hides everything above 0 m (beach, dunes, docks), fills thin cracks between laser
flight lines, turns degree maps into meters on the fly, and refuses maps in **feet** (download them again in
meters). Big degree maps (over 16 million squares) need `--box`. The laser only sees through **clear** water,
so murky spots come out as holes.

### Buried iron: magnetometer lines

A magnetometer towed behind a boat feels iron (cannons, anchors, ship hardware) even under sand, but only within
about 20-50 m (a whole steel ship: a few hundred meters). NCEI gives ship lines away free:

1. Request a survey at the [NCEI trackline page](https://www.ngdc.noaa.gov/trackline/request/?surveyIds=BOEM-2015-L1)
   (this example is a 2015 sand survey along Florida's Atlantic coast with 420,913 readings). The data is emailed to you.
2. Unzip it and put the `.m77t` files in `data\mag\`.
3. Run `.\.venv\Scripts\python.exe find_mag_anomalies.py`. Spikes go to `results\mag_anomalies.csv`, each with
   the nearest depth hit and sonar target.

### A local AI second opinion (optional)

1. Install [LM Studio](https://lmstudio.ai) and download a **vision** model (one that can see pictures, like
   Qwen2.5-VL 7B or Gemma 3 4B).
2. Load it and press **Developer → Start Server**.
3. Run `.\.venv\Scripts\python.exe grade_cards.py`, then `make_index.py`.

Each card gets **Likely Hull**, **Man-Made Object**, **Coral/Rock** or **Sand/Noise**, plus a one-sentence
reason. Everything stays on your PC: the grader only talks to `localhost`. It's a second opinion, so always
look at the card yourself.

---

<a name="-is-it-a-boat-or-just-a-rock-coral-or-sand"></a>

## <img src="docs/icons/compare.svg" width="26" height="26" alt=""> Is it a boat, or just a rock, coral, or sand?

Most bumps turn out to be natural. That's normal!

![A charted wreck has a rectangular outline. Simulated rocks form a cluster and simulated sand forms parallel ripples.](docs/comparison.png)

The first panel uses NOAA survey H13177. The other two show simulated terrain at the same scale. Shape alone cannot confirm a wreck.

| It's probably… | If it looks like… |
|----------------|-------------------|
| 🚢 **A boat hull** | **Long and straight-sided**, with a pointy or boxy end. Usually 15-100 m long and 2-6 m tall. Often has a **scoured dip** (a moat) dug around it by currents, and sometimes **scattered debris** nearby. |
| 🪨 **A rock or ledge** | Lumpy and **uneven**, with no straight lines. Often part of a longer ridge. |
| 🪸 **A coral head** | **Round blobs**, often in **clusters**. |
| 🏖️ **Sand ripples or waves** | **Rows** of bumps that **repeat**, evenly spaced, like a washboard. |
| 🏗️ **An artificial reef** | Very common in Florida! Counties sink old boats, concrete and bridge pieces on purpose to make fish habitat. Check the **Florida FWC artificial reef list** before getting excited. |

**More ways to double-check:**

- **Change the sun.** In QGIS, set the layer to Hillshade and change the light direction. Straight edges pop out from some angles.
- **Measure it.** A 300-meter-long bump is not a boat.
- **Read the survey's report.** Every NOAA survey has a Descriptive Report PDF. The crew often lists features they checked out.
- **Compare years.** Sand moves over time, but a wreck stays put.
- **Check the nautical chart.** NOAA's online chart viewer may show a symbol that wasn't in your download.

---

<a name="-known-limits-help-welcome"></a>

## <img src="docs/icons/limits.svg" width="26" height="26" alt=""> Known limits (help welcome)

- **Stitched sonar mosaics.** Where sonar strips were glued together, the sharp light/dark triangles at the
  seams can look like an echo + shadow. Hard-shadow targets are listed first, which helps on clean pictures,
  but on noisy mosaics seams can still have black corners. Always look at the cards.
- **Magnetometer files.** `find_mag_anomalies.py` has only been tested on made-up lines so far.
- **AI grades** are a second opinion. The model sometimes describes things that aren't on the card.
- **Memory.** Made for a PC with about 1 GB free: big maps are scanned in tiles, and big degree-based LiDAR
  maps need `--box`.
- **Windows first.** Commands are written for PowerShell. The Python itself is plain and should run elsewhere.
- **Next big idea:** once enough bumps have been labeled "boat" or "not boat" by eye, a small AI model could
  learn the shape of a hull and rank bumps better than height alone.

---

<a name="-be-a-good-wreck-hunter"></a>

## <img src="docs/icons/anchor.svg" width="26" height="26" alt=""> Be a good wreck hunter

- **Look, don't touch.** Shipwrecks in Florida state waters belong to the state, and some are war graves.
  Old abandoned wrecks are also covered by the federal **Abandoned Shipwreck Act** (1987). Don't dive a wreck
  and take things.
- **Report real finds** to the **Florida Bureau of Archaeological Research**.
- **Share the tool, not the treasure map.** Your hits and favorites live in `results\`, which `.gitignore`
  keeps out of git. Don't post exact positions of possible uncharted wrecks online.

---

<a name="-contributing"></a>

## <img src="docs/icons/contribute.svg" width="26" height="26" alt=""> Contributing

Ideas, bug reports and fixes are welcome. Before sending a change, run all nine offline self-tests:

```powershell
foreach ($t in Get-ChildItem test_*.py) { .\.venv\Scripts\python.exe $t.Name }
```

Each one should end by saying it passed. Please never put real candidate coordinates in code, tests or examples:
use the public, charted wreck **H13177 DtoN1** (27.538056, -82.869908) instead.

<a name="-license"></a>

## <img src="docs/icons/license.svg" width="26" height="26" alt=""> License

[MIT](LICENSE). The seafloor data comes from NOAA and is free to use.
