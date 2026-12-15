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
        imgs.append(f'<a href="{src}" target="_blank"><img src="{src}" width="{w}" height="{h}" loading="lazy" '
                    f'alt="Report card for {html.escape(c["name"])}"></a>')
    rows = [("Decimal degrees", f'{c["lat"]:.6f}, {c["lon"]:.6f}'), ("Boat GPS", boat_gps(c["lat"], c["lon"])),
            ("Depth", c["depth"]), ("Size", c["size"]), ("Notes", c["note"])]
    rows += [("AI grade", grades[k]) for k in c["cards"] if grades and k in grades][:1]
    dl = "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in rows)
    lab = f'<div class="lab" data-key="{html.escape(c["key"])}"></div>' if c.get("key") else ""
    return f'<article class="card"><h3>{html.escape(c["name"])}</h3><dl>{dl}</dl>{lab}{"".join(imgs)}</article>'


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


def key_of(r):
    """The same key the page's script uses to remember a label: survey|pass|rank|lat|lon as written in the CSV."""
    return "|".join(str(r[k]) for k in ("survey", "pass", "rank", "lat", "lon"))


def load_label_file(folder):
    """Your results\\labels.csv (if any), so the page can show those labels and keep every row in its download."""
    path = Path(folder) / "labels.csv"
    if not path.exists():
        return {"cols": [], "rows": []}
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return {"cols": reader.fieldnames or [], "rows": list(reader)}


# shortcut: a rough hand-drawn Florida outline (lon, lat), good to a few km; a real coastline file is only worth it
# if the map ever needs zooming. Drawn inside the page, so no map website ever sees your spots.
FLORIDA = [(-87.6, 30.27), (-87.2, 30.33), (-86.5, 30.38), (-85.7, 30.12), (-85.36, 29.67), (-85.0, 29.72),
           (-84.4, 29.9), (-84.2, 30.07), (-83.4, 29.67), (-83.03, 29.13), (-82.7, 28.9), (-82.8, 28.15),
           (-82.83, 27.8), (-82.75, 27.6), (-82.6, 27.3), (-82.45, 27.1), (-82.27, 26.7), (-81.95, 26.45),
           (-81.8, 26.13), (-81.7, 25.85), (-81.15, 25.35), (-81.15, 25.12), (-80.92, 25.14), (-80.45, 25.2),
           (-80.3, 25.4), (-80.13, 25.77), (-80.1, 26.12), (-80.03, 26.7), (-80.07, 26.95), (-80.17, 27.2),
           (-80.3, 27.45), (-80.37, 27.64), (-80.45, 27.85), (-80.55, 28.1), (-80.58, 28.45), (-80.9, 29.0),
           (-81.0, 29.2), (-81.28, 29.9), (-81.39, 30.3), (-81.45, 30.7), (-81.9, 30.75), (-82.2, 30.57),
           (-83.3, 30.64), (-84.86, 30.71), (-85.0, 31.0), (-87.6, 31.0)]
KEYS = [(-80.43, 25.1), (-80.63, 24.92), (-81.08, 24.71), (-81.36, 24.67), (-81.78, 24.55)]
MAP_W, MAP_H = 754, 680  # lon -88..-79.5, lat 24.3..31.1, squashed by cos(27.5 deg) so Florida isn't stretched


def xy(lon, lat):
    return round((lon + 88) * 88.7, 1), round((31.1 - lat) * 100, 1)


def florida_svg():
    pts = lambda line: " ".join(f"{x},{y}" for x, y in (xy(*p) for p in line))
    return (f'<svg id="map" viewBox="0 0 {MAP_W} {MAP_H}" role="group" aria-label="Map of Florida with a dot for '
            f'every hit"><polygon points="{pts(FLORIDA)}" fill="#e6ddc4" stroke="#8c7b55"/>'
            f'<polyline points="{pts(KEYS)}" fill="none" stroke="#8c7b55" stroke-width="3"/><g id="dots"></g></svg>')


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
            cards=[card] if card else [], key=key_of(r)))
        if len(out) == n:
            break
    return out


SCRIPT = r"""
const D = JSON.parse(document.getElementById("data").textContent);
const cols = D.cols, rows = D.rows, I = Object.fromEntries(cols.map((c, i) => [c, i]));
const STORE = "shipwreck-labels-v1", NAMES = {boat: "Boat", not: "Not", maybe: "Maybe"};
// inside app.py the page saves each click straight to results\labels.csv; opened by itself it uses this browser
const APP = !!document.querySelector('meta[name="hunter-app"]');
let clicks = {};
if (!APP) try { clicks = JSON.parse(localStorage.getItem(STORE) || "{}"); } catch (e) { clicks = {}; }
const keyOf = r => [r[I.survey], r[I.pass], r[I.rank], r[I.lat], r[I.lon]].join("|");
const near = (a, b) => Math.abs(Number(a) - Number(b)) < 1e-4;
const byKey = Object.fromEntries(rows.map(r => [keyOf(r), r]));
// labels already in results\labels.csv, matched to hits by survey, pass, rank and (if saved) the spot
let fileRow = {}, matched = new Set();
function matchLabels() {
  fileRow = {}; matched = new Set();
  D.labels.rows.forEach((l, j) => {
    const r = rows.find(r => r[I.survey] === l.survey && r[I.pass] === l.pass && String(r[I.rank]) === String(l.rank)
      && (!l.lat || (near(r[I.lat], l.lat) && near(r[I.lon], l.lon))));
    if (r) { fileRow[keyOf(r)] = l; matched.add(j); }
  });
}
matchLabels();
function labelOf(k) {
  if (k in clicks) return clicks[k];
  return fileRow[k] ? String(fileRow[k].label || "").trim().toLowerCase() : "";
}
async function saveLabel(k, v) {
  const r = byKey[k];
  try {
    const res = await fetch("/api/label", {method: "POST", headers: {"Content-Type": "application/json", "X-Hunter": "1"},
      body: JSON.stringify({survey: r[I.survey], pass: r[I.pass], rank: r[I.rank], lat: r[I.lat], lon: r[I.lon], label: v})});
    const out = await res.json();
    if (!res.ok) throw new Error(out.error || res.status);
    D.labels = out.labels; matchLabels(); refresh();
  } catch (e) { alert("Couldn't save that label: " + e.message); }
}
function setLabel(k, v) {
  if (APP) return saveLabel(k, labelOf(k) === v ? "" : v);
  clicks[k] = labelOf(k) === v ? "" : v;
  try { localStorage.setItem(STORE, JSON.stringify(clicks)); } catch (e) { alert("This browser won't save labels: " + e); }
  refresh();
}
function buttons(k, holder) {
  holder.replaceChildren();
  holder.setAttribute("role", "group"); holder.setAttribute("aria-label", "Your label");
  for (const v of ["boat", "not", "maybe"]) {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.v = v; b.textContent = NAMES[v];
    b.setAttribute("aria-pressed", String(labelOf(k) === v));
    b.addEventListener("click", () => setLabel(k, v));
    holder.append(b);
  }
}
const body = document.getElementById("rows"), q = document.getElementById("q"), count = document.getElementById("count");
const sort = document.getElementById("sort"), tally = document.getElementById("tally");
let filter = "all";
const grade = r => String(r[I.ai_grade] || "");
const keep = {all: () => true, unlabeled: r => !labelOf(keyOf(r)), hull: r => grade(r).startsWith("Likely Hull"),
  nocoral: r => !grade(r).startsWith("Coral/Rock") && labelOf(keyOf(r)) !== "not"};
const n = v => (v === "" || v == null || isNaN(Number(v))) ? -Infinity : Number(v);
function show() {
  const term = q.value.trim().toLowerCase(), col = I[sort.value];
  const list = rows.filter(r => keep[filter](r) && (!term || r.join(" ").toLowerCase().includes(term)))
    .sort((a, b) => n(b[col]) - n(a[col]));
  body.replaceChildren();
  for (const r of list) {
    const tr = document.createElement("tr"), td = document.createElement("td"), div = document.createElement("div");
    div.className = "lab"; buttons(keyOf(r), div); td.append(div); tr.append(td);
    r.forEach((v, i) => {
      const c = document.createElement("td");
      if (cols[i] === "card" && v) {
        const a = document.createElement("a"); a.href = v; a.target = "_blank"; a.textContent = "open card"; c.append(a);
      } else c.textContent = v;
      tr.append(c);
    });
    body.append(tr);
  }
  count.textContent = list.length + " of " + rows.length + " hits shown";
}
function drawMap() {
  const g = document.getElementById("dots"), ns = "http://www.w3.org/2000/svg";
  g.replaceChildren();
  for (const r of rows) {
    const lat = Number(r[I.lat]), lon = Number(r[I.lon]);
    if (!isFinite(lat) || !isFinite(lon)) continue;
    const c = document.createElementNS(ns, "circle"), lab = labelOf(keyOf(r)) || "none";
    c.setAttribute("cx", ((lon + 88) * 88.7).toFixed(1)); c.setAttribute("cy", ((31.1 - lat) * 100).toFixed(1));
    c.setAttribute("r", "6"); c.setAttribute("class", lab); c.setAttribute("tabindex", "0"); c.setAttribute("role", "button");
    c.style.fill = {boat: "#1a7f37", not: "#57606a", maybe: "#bf8700", none: "#0969da"}[lab];
    const name = r[I.survey] + " #" + r[I.rank] + " (" + (NAMES[lab] || "not labeled") + ")";
    c.setAttribute("aria-label", name);
    const t = document.createElementNS(ns, "title"); t.textContent = name; c.append(t);
    const pick = () => { q.value = r[I.survey]; show(); document.getElementById("hits").scrollIntoView(); };
    c.addEventListener("click", pick);
    c.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    g.append(c);
  }
}
function refresh() {
  for (const h of document.querySelectorAll(".card .lab[data-key]")) buttons(h.dataset.key, h);
  const counts = {boat: 0, not: 0, maybe: 0};
  for (const k in byKey) { const v = labelOf(k); if (v in counts) counts[v]++; }
  tally.textContent = "Your labels on these hits: " + counts.boat + " boat, " + counts.not + " not, " + counts.maybe + " maybe.";
  show(); drawMap();
}
const cell = v => { v = v == null ? "" : String(v); return /[",\r\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
document.getElementById("dl").addEventListener("click", () => {
  const out = D.labels.cols.slice();
  for (const c of ["survey", "pass", "rank", "lat", "lon", "label", "name"]) if (!out.includes(c)) out.push(c);
  const lines = [out.join(",")];
  // rows that aren't hits here (charted wrecks with their own numbers) are kept exactly as they were
  D.labels.rows.forEach((l, j) => { if (!matched.has(j)) lines.push(out.map(c => cell(l[c])).join(",")); });
  for (const r of rows) {
    const k = keyOf(r), v = labelOf(k), old = fileRow[k];
    if (v !== "boat" && v !== "not") continue;  // maybe and unlabeled stay out: the learner needs boat or not
    const keepName = old && String(old.label).trim().toLowerCase() === v;
    const rec = Object.assign({}, keepName ? old : {name: "labeled on the results page"},
      {survey: r[I.survey], pass: r[I.pass], rank: r[I.rank], lat: r[I.lat], lon: r[I.lon], label: v});
    lines.push(out.map(c => cell(rec[c])).join(","));
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\r\n") + "\r\n"], {type: "text/csv"}));
  a.download = "labels.csv"; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});
for (const b of document.querySelectorAll(".pill")) b.addEventListener("click", () => {
  filter = b.dataset.f;
  for (const o of document.querySelectorAll(".pill")) o.setAttribute("aria-pressed", String(o === b));
  show();
});
q.addEventListener("input", show); sort.addEventListener("change", show); refresh();
if (APP) {
  document.getElementById("dlnote").textContent = "In the app, every click is saved to results\\labels.csv right away.";
  fetch("/api/lmstudio").then(r => r.json()).then(s => {
    document.getElementById("lm").textContent = s.up ? "LM Studio: on (" + (s.models.join(", ") || "no model loaded") + ")"
      : "LM Studio: off";
  }).catch(() => {});
}
"""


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
            "years_seen", "card"]
    auto = auto_candidates(rows)
    favs = [dict(c, key=next((key_of(r) for r in rows if abs(num(r["lat"]) - c["lat"]) < 1e-5
                              and abs(num(r["lon"]) - c["lon"]) < 1e-5), "")) for c in CANDIDATES]
    data = json.dumps({"cols": cols, "rows": [[rel(r.get(k)) if k == "card" else r.get(k, "") for k in cols] for r in rows],
                       "labels": load_label_file(Path(hits_csv).parent)}).replace("<", "\\u003c")  # can't close <script>
    head = "<th scope=col>Your label</th>" + "".join(f"<th scope=col>{html.escape(k)}</th>" for k in cols)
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
button{{font:inherit;padding:4px 10px;border:1px solid #8c959f;border-radius:6px;background:#fff;cursor:pointer}}
.lab button{{min-width:44px;padding:2px 8px;font-size:14px}} .lab{{display:flex;gap:4px;margin:4px 0}}
.lab [data-v=boat][aria-pressed=true]{{background:#1a7f37;color:#fff}} .lab [data-v=not][aria-pressed=true]{{background:#57606a;color:#fff}}
.lab [data-v=maybe][aria-pressed=true]{{background:#bf8700;color:#fff}} .pill{{border-radius:999px}}
.pill[aria-pressed=true]{{background:#0969da;color:#fff;border-color:#0969da}} #dl{{background:#1a7f37;color:#fff;border-color:#1a7f37}}
.tools{{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin:8px 0}} .tools div{{display:flex;flex-wrap:wrap;gap:6px}}
select{{font:inherit;padding:4px}} .map svg{{width:100%;max-width:560px;height:auto;background:#d6e9f5;border:1px solid #d0d7de}}
#dots circle{{cursor:pointer;stroke:#fff;stroke-width:1.5}} .legend{{font-size:14px}}
.dot{{display:inline-block;width:12px;height:12px;border-radius:50%;margin:0 4px 0 8px;vertical-align:-1px}}
.boat{{background:#1a7f37}} .not{{background:#57606a}} .maybe{{background:#bf8700}} .none{{background:#0969da}}
</style></head><body>
<header><h1>Shipwreck hunt results</h1><p>Wrecks are protected: look, don't touch. Full notes:
<a href="shortlist.md">shortlist.md</a>.</p></header>
<main>
<section aria-labelledby="top"><h2 id="top">Top candidates</h2>
<div class="cards">{"".join(card_html(c, grades) for c in favs)}</div></section>
<section aria-labelledby="auto"><h2 id="auto">Top boat scores (picked automatically, nothing known within 1 km)</h2>
<p>Score 0-100: boat-shaped (2-6x longer than wide), 1 m+ tall, strong sonar echo + shadow, far from known pins.
High scores still need a look at the report card. "AI grade" (from grade_cards.py, a local vision AI) is a second
opinion only.</p>
<div class="cards">{"".join(card_html(c, grades) for c in auto) or "<p>No mystery hits yet.</p>"}</div></section>
<section aria-labelledby="hits"><h2 id="hits">All checked hits ({len(rows)})</h2>
<p>Click <b>Boat</b>, <b>Not</b> or <b>Maybe</b> on any card or row (click again to undo). Your clicks stay in
this browser. <b>Download labels.csv</b>, save it as <code>results\\labels.csv</code>, then run
<code>python -m hunter.learn_from_labels</code> and rebuild this page. "Maybe" is not downloaded: the learner only
takes boat or not.</p>
<p><button type="button" id="dl">Download labels.csv</button> <span id="tally" aria-live="polite"></span>
<span id="dlnote"></span> <span id="lm" aria-live="polite"></span></p>
<div class="map">{florida_svg()}<p class="legend"><span class="dot boat"></span>Boat <span class="dot not"></span>Not
<span class="dot maybe"></span>Maybe <span class="dot none"></span>Not labeled yet. Rough outline; click a dot to
show its survey below.</p></div>
<div class="tools"><div role="group" aria-label="Show">
<button type="button" class="pill" data-f="all" aria-pressed="true">All</button>
<button type="button" class="pill" data-f="unlabeled" aria-pressed="false">Unlabeled</button>
<button type="button" class="pill" data-f="hull" aria-pressed="false">AI: Likely Hull</button>
<button type="button" class="pill" data-f="nocoral" aria-pressed="false" title="hides AI Coral/Rock grades and hits you labeled Not">Hide Coral/Rock</button></div>
<label>Sort by <select id="sort"><option value="ml_score">Trained score (ml_score)</option>
<option value="boat_score">Boat score</option><option value="bump_height_m">Height</option>
<option value="nearest_known_m">Nearest known pin (farthest first)</option></select></label></div>
<label for="q">Search (survey, place, anything):</label> <input id="q" type="search">
<p id="count" aria-live="polite"></p>
<div class="wrap"><table><thead><tr>{head}</tr></thead><tbody id="rows"></tbody></table></div></section>
<section aria-labelledby="cmd"><h2 id="cmd">Cheat sheet (run in PowerShell inside the project folder)</h2>
<ol>{cmds}</ol></section>
</main>
<script id="data" type="application/json">{data}</script>
<script>
{SCRIPT}
</script></body></html>
"""
    out.write_text(page, encoding="utf-8")
    return out, len(rows)


if __name__ == "__main__":
    out, n = build()
    print(f"Saved {out} with {len(CANDIDATES)} candidates and {n} hits. Double-click it to open.")
