"""Builds results\\index.html: one double-clickable page with the top candidates, a searchable hit table and a
command cheat sheet. Rerun after new hunts: python -m hunter.make_index"""
import csv
import html
import json
from pathlib import Path

from PIL import Image

from hunter.check_hits import boat_gps

RESULTS = Path("results")

FAVORITES = RESULTS / "favorites.json"  # your pinned spots: private (results\ stays out of git)
FIELDS = {"name", "lat", "lon", "depth", "size", "note", "cards"}  # cards: paths relative to results\


def load_favorites(path=FAVORITES):
    """Pinned top candidates from a private JSON list of {name, lat, lon, depth, size, note, cards}; none if missing."""
    if not Path(path).exists():
        return []
    with open(path, encoding="utf-8") as f:
        favs = json.load(f)
    bad = [i for i, c in enumerate(favs) if not isinstance(c, dict) or not FIELDS <= set(c)]
    if bad:
        raise ValueError(f"{path}: entries {bad} need all of {sorted(FIELDS)}")
    return favs


CANDIDATES = load_favorites()

AUTO_TOP = 8  # how many top-scoring mystery hits get their own card

COMMANDS = [
    ("Hunt a new survey (downloads it, hunts, fact-checks pins, makes cards)",
     r".venv\Scripts\python.exe -m hunter.run_batch H13287"),
    ("Close-up report card of any spot, next to a known wreck",
     r".venv\Scripts\python.exe -m hunter.inspect_bump data\H13283\H13283_MB_2m_MLLW_1of1.bag --at 29.329587 -84.917205"
     r" --name spot --width 120 --out results\spot.png"),
    ("Fact-check every hit (chart pins, FWC reefs, AWOIS, other surveys)",
     r".venv\Scripts\python.exe -m hunter.check_hits"),
    ("Look for sonar echoes + shadows in a 4 km box",
     r".venv\Scripts\python.exe -m hunter.find_sonar_targets SIDESCAN.tif --center LAT LON --size 4000 --depth DEPTH.bag"),
    ("Let the local vision AI grade every card (LM Studio server running)", r".venv\Scripts\python.exe -m hunter.grade_cards"),
    ("Same spot, different years: is each hit in the other maps too?", r".venv\Scripts\python.exe -m hunter.repeat_check"),
    ("Score every hit from your own boat/not labels (results\\labels.csv)",
     r".venv\Scripts\python.exe -m hunter.learn_from_labels"),
    ("Satellite pictures of the shallow hits", r".venv\Scripts\python.exe -m hunter.satellite_check "
     r"--hits results\master_hits_checked.csv --max-depth 15"),
    ("Rebuild this page", r".venv\Scripts\python.exe -m hunter.make_index"),
]


def card_html(c, grades=None):
    imgs = []
    for rel in c["cards"]:
        p = RESULTS / rel
        if not p.exists():
            imgs.append(f"<p>Missing card: {html.escape(rel)}</p>")
            continue
        w, h = Image.open(p).size
        src = html.escape(rel)
        imgs.append(f'<a href="{src}"><img src="{src}" width="{w}" height="{h}" loading="lazy" '
                    f'alt="Report card for {html.escape(c["name"])}"></a>')
    rows = [("Decimal degrees", f'{c["lat"]:.6f}, {c["lon"]:.6f}'), ("Boat GPS", boat_gps(c["lat"], c["lon"])),
            ("Depth", c["depth"]), ("Size", c["size"]), ("Notes", c["note"])]
    rows += [("AI grade", grades[k]) for k in c["cards"] if grades and k in grades][:1]
    dl = "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in rows)
    return f'<article class="card"><h3>{html.escape(c["name"])}</h3><dl>{dl}</dl>{"".join(imgs)}</article>'


def rel(card):
    """A card path as the page uses it: relative to results\\, forward slashes."""
    c = str(card or "").replace("\\", "/")
    if Path(c).is_absolute():
        try:
            return Path(c).resolve().relative_to(RESULTS.resolve()).as_posix()
        except ValueError:
            return c
    return c[len("results/"):] if c.startswith("results/") else c


def load_grades(path):
    """{card: "Tag: reason"} from grade_cards.py's results, if it was run."""
    if not Path(path).exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["card"]: f'{r["tag"]}: {r["reason"]}' for r in csv.DictReader(f)}


EXTRAS = {"repeat_check.csv": ["looks_seen", "years_seen"], "label_scores.csv": ["ml_score"]}  # optional add-ons


def add_extras(rows, folder):
    """Copy columns from the optional add-on files (repeat_check.py, learn_from_labels.py) onto each hit row."""
    for name, cols in EXTRAS.items():
        path = Path(folder) / name
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as f:
            extra = {(e["survey"], e["pass"], e["rank"]): e for e in csv.DictReader(f)}
        for r in rows:
            e = extra.get((r["survey"], r["pass"], r["rank"]), {})
            if not (abs(num(e.get("lat")) - num(r["lat"])) <= 1e-5 and abs(num(e.get("lon")) - num(r["lon"])) <= 1e-5):
                e = {}  # made before a re-hunt renumbered the hits (or has no spot): belongs to some other bump
            r.update({c: e.get(c, "") for c in cols})


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float("nan")


def auto_candidates(rows, n=AUTO_TOP, skip_m=50):
    """Top-scoring mystery hits (nothing known within 1 km), not already pinned above, as card dicts."""
    pinned = [(c["lat"], c["lon"]) for c in CANDIDATES]
    out = []
    def score(r):  # best boat score first, ties broken by height; no score (NaN) sorts last
        s, h = num(r.get("boat_score")), num(r.get("bump_height_m"))
        return (-1 if s != s else s, 0 if h != h else h)
    for r in sorted(rows, key=score, reverse=True):
        lat, lon = num(r["lat"]), num(r["lon"])
        known = num(r.get("nearest_known_m")) <= 1000 or "True" in (  # any --radius check_hits was run with
            v for k, v in r.items() if k.startswith("known_within_"))
        if known or any(
                abs(lat - a) * 111_320 < skip_m and abs(lon - b) * 101_000 < skip_m for a, b in pinned):
            continue
        card = rel(r.get("card"))
        out.append(dict(
            name=f'{r["survey"]} #{r["rank"]} ({r["pass"]} pass), boat score {r.get("boat_score") or "?"}',
            lat=lat, lon=lon, depth=f'{r["depth_m"]} m to its top',
            size=f'{r["length_m"]} x {r["width_m"]} m, {r["bump_height_m"]} m tall',
            note=" ".join(filter(None, [r.get("awois_hint") or "Nothing known within 1 km.",
                                        r.get("history_hint") and f'History clue: {r["history_hint"]}.',
                                        num(r.get("looks_seen")) >= 2 and f'Seen in {r["looks_seen"]} separate looks.',
                                        r.get("ml_score") and f'Your-labels score {r["ml_score"]}.'])) + ("" if card else
                  f' No report card yet: inspect_bump.py ... --at {lat} {lon}'),
            cards=[card] if card else []))
        if len(out) == n:
            break
    return out


def build(hits_csv=RESULTS / "master_hits_checked.csv", out=RESULTS / "index.html",
          grades_csv=RESULTS / "card_grades.csv"):
    with open(hits_csv, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    grades = load_grades(grades_csv)
    for r in rows:
        r["ai_grade"] = grades.get(rel(r.get("card")), "")
    add_extras(rows, Path(hits_csv).parent)
    cols = ["boat_score", "ml_score", "ai_grade", "looks_seen", "survey", "pass", "rank", "lat", "lon", "bump_height_m",
            "depth_m", "length_m", "width_m", "nearest_known_m", "known_within_1km", "awois_hint", "history_hint",
            "years_seen"]
    auto = auto_candidates(rows)
    data = json.dumps([[r.get(k, "") for k in cols] for r in rows]).replace("<", "\\u003c")  # can't close <script>
    head = "".join(f"<th scope=col>{html.escape(k)}</th>" for k in cols)
    cmds = "".join(f"<li><p>{html.escape(t)}</p><pre><code>{html.escape(c)}</code></pre></li>" for t, c in COMMANDS)
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shipwreck hunt results</title>
<link rel="icon" type="image/svg+xml" href="../docs/brand/favicon.svg">
<meta name="claude:search" content="A hobby shipwreck hunt across Florida seafloor maps. Shows the top mystery spots with close-up report cards of depth maps and sonar pictures, a searchable table of every hit, and a command cheat sheet. Like a treasure-hunt logbook.">
<style>
body{{font:16px/1.5 system-ui,sans-serif;margin:0;color:#1b2430;background:#f6f8fa}}
header,main{{max-width:1200px;margin:auto;padding:0 16px}}
h1{{margin:24px 0 4px}} .cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:16px}}
.card{{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:12px}}
.card h3{{margin:0 0 8px}} dl{{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;margin:0 0 8px}}
dt{{font-weight:600}} dd{{margin:0}} img{{max-width:100%;height:auto;border:1px solid #d0d7de}}
.wrap{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;background:#fff;font-size:14px}}
th,td{{border:1px solid #d0d7de;padding:4px 6px;text-align:left;white-space:nowrap}} th{{background:#eaeef2}}
input{{font:inherit;padding:6px 8px;width:min(400px,100%)}} pre{{background:#fff;border:1px solid #d0d7de;
padding:8px;overflow-x:auto}} :focus-visible{{outline:3px solid #0969da;outline-offset:2px}}
</style></head><body>
<header><h1>Shipwreck hunt results</h1><p>Wrecks are protected: look, don't touch. Full notes:
<a href="shortlist.md">shortlist.md</a>.</p></header>
<main>
<section aria-labelledby="top"><h2 id="top">Top candidates</h2>
<div class="cards">{"".join(card_html(c, grades) for c in CANDIDATES)}</div></section>
<section aria-labelledby="auto"><h2 id="auto">Top boat scores (picked automatically, nothing known within 1 km)</h2>
<p>Score 0-100: boat-shaped (2-6x longer than wide), 1 m+ tall, strong sonar echo + shadow, far from known pins.
High scores still need a look at the report card. "AI grade" (from grade_cards.py, a local vision AI) is a second
opinion only.</p>
<div class="cards">{"".join(card_html(c, grades) for c in auto) or "<p>No mystery hits yet.</p>"}</div></section>
<section aria-labelledby="hits"><h2 id="hits">All checked hits ({len(rows)})</h2>
<label for="q">Search (survey, place, anything):</label> <input id="q" type="search">
<p id="count" aria-live="polite"></p>
<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody id="rows"></tbody></table></div></section>
<section aria-labelledby="cmd"><h2 id="cmd">Cheat sheet (run in PowerShell inside the project folder)</h2>
<ol>{cmds}</ol></section>
</main>
<script id="data" type="application/json">{data}</script>
<script>
const rows = JSON.parse(document.getElementById("data").textContent);
const body = document.getElementById("rows"), q = document.getElementById("q"), count = document.getElementById("count");
function show() {{
  const term = q.value.trim().toLowerCase();
  body.replaceChildren();
  let n = 0;
  for (const r of rows) {{
    if (term && !r.join(" ").toLowerCase().includes(term)) continue;
    const tr = document.createElement("tr");
    for (const v of r) {{ const td = document.createElement("td"); td.textContent = v; tr.append(td); }}
    body.append(tr); n++;
  }}
  count.textContent = n + " of " + rows.length + " hits shown";
}}
q.addEventListener("input", show); show();
</script></body></html>
"""
    out.write_text(page, encoding="utf-8")
    return out, len(rows)


if __name__ == "__main__":
    out, n = build()
    print(f"Saved {out} with {len(CANDIDATES)} candidates and {n} hits. Double-click it to open.")
