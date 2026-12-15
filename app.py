"""Click-and-run shipwreck hunter: a small web app that runs on your own PC (nothing leaves it).

    .\\.venv\\Scripts\\python.exe app.py        then open http://127.0.0.1:8766

Tabs:
  New Hunt            click Florida (or type a spot), tick what to run, watch the output live.
  Results & Training  the results page; Boat / Not / Maybe clicks save straight to results\\labels.csv,
                      plus a Retrain button (learn_from_labels + rebuild the page) and an LM Studio light.
  Storage             each data\\ folder with its size and hit count, and a button that deletes the raw
                      .bag/.tif maps of NOAA survey folders that found nothing (run_batch can download them again).

Only Python's own http.server: no extra installs. It listens on 127.0.0.1 only, refuses other Host names, and
every change (POST) needs a header a web page on another site can't send, so other sites can't drive it.
"""
import csv
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

CODE = Path(__file__).resolve().parent
PORT = 8766
PROTECTED = {"reference", "H13283", "H13284"}  # answer-key surveys and your reference files: never cleared
RAW = {".bag", ".tif", ".tiff"}
LABEL_COLS = ["survey", "pass", "rank", "lat", "lon", "label", "name", "length_m", "width_m", "bump_height_m",
              "depth_m", "drop_sides"]
PLACE_OK = re.compile(r"[A-Za-z .,'-]{2,60}")
SURVEY_OK = re.compile(r"[A-Za-z0-9_]{1,40}")
TYPES = {".html": "text/html; charset=utf-8", ".png": "image/png", ".csv": "text/csv; charset=utf-8",
         ".md": "text/plain; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json"}


LABEL_LOCK = threading.Lock()  # two quick clicks must not both read the old file and lose one label


class BadRequest(ValueError):
    pass


def number(v, lo, hi, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BadRequest(f"{what} must be a number") from None
    if not lo <= x <= hi:
        raise BadRequest(f"{what} must be between {lo} and {hi}")
    return x


def hunt_commands(o):
    """The commands a New Hunt runs, in order, from the form's choices. Raises BadRequest on bad input."""
    lat, lon = number(o.get("lat"), 24, 31.5, "Latitude"), number(o.get("lon"), -88, -79, "Longitude")
    radius = number(o.get("radius", 5000), 100, 100_000, "Radius (m)")
    dry, py = bool(o.get("dry_run")), [sys.executable, "-m"]
    where = [f"--lat={lat:.6f}", f"--lon={lon:.6f}", f"--radius={radius:.0f}"]  # "=": a negative lon can't look like a flag
    cmds = []
    if o.get("newspapers"):
        place = str(o.get("place", "")).strip()
        if not PLACE_OK.fullmatch(place):
            raise BadRequest("Old Newspapers needs a place name (letters only), like Cedar Key")
        cmds.append(py + ["hunter.find_history", "--place", place])
    if o.get("lidar"):  # shallow maps: Army Corps channel surveys + NOAA BlueTopo for the circle
        for kind in ("ehydro", "bluetopo"):
            cmds.append(py + ["hunter.fetch_maps", kind] + where + (["--dry-run"] if dry else []))
    if o.get("sonar"):  # NOAA multibeam + sonar surveys: hunt.py downloads, hunts, fact-checks, rebuilds the page
        cmds.append([sys.executable, "hunt.py"] + where + (["--dry-run"] if dry else [])
                    + (["--grade"] if o.get("grade") else []))
    elif o.get("grade") and not dry:
        cmds.append(py + ["hunter.grade_cards"])
    if not cmds:
        raise BadRequest("Tick at least one thing to run")
    return cmds


# ---------- labels ----------

def read_labels(results):
    path = Path(results) / "labels.csv"
    if not path.exists():
        return {"cols": LABEL_COLS[:], "rows": []}
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        return {"cols": r.fieldnames or LABEL_COLS[:], "rows": list(r)}


def save_label(results, o):
    """Set (or with label "" remove) your label for one hit in results\\labels.csv. Returns the new file contents."""
    label = str(o.get("label", "")).lower()
    if label not in ("boat", "not", "maybe", ""):
        raise BadRequest("label must be boat, not, maybe or empty")
    survey, pas = str(o.get("survey", "")), str(o.get("pass", ""))
    if not SURVEY_OK.fullmatch(survey) or not re.fullmatch(r"[0-9.]{1,5} m|chart", pas):
        raise BadRequest("unknown hit")
    rank = int(number(o.get("rank"), 1, 100_000, "rank"))
    lat, lon = number(o.get("lat"), -90, 90, "lat"), number(o.get("lon"), -180, 180, "lon")
    with LABEL_LOCK:
        return write_label(results, survey, pas, rank, lat, lon, label)


def write_label(results, survey, pas, rank, lat, lon, label):
    data = read_labels(results)
    cols = data["cols"] + [c for c in LABEL_COLS[:7] if c not in data["cols"]]

    def same(r):
        if (r.get("survey"), r.get("pass"), str(r.get("rank"))) != (survey, pas, str(rank)):
            return False
        try:
            return abs(float(r["lat"]) - lat) < 1e-4 and abs(float(r["lon"]) - lon) < 1e-4
        except (KeyError, TypeError, ValueError):
            return True  # an old row saved without its spot
    rows = [r for r in data["rows"] if not same(r)]
    if label:
        old = next((r for r in data["rows"] if same(r)), {})
        rows.append({**old, "survey": survey, "pass": pas, "rank": str(rank), "lat": f"{lat}", "lon": f"{lon}",
                     "label": label, "name": old.get("name") or "labeled in the app"})
    path = Path(results) / "labels.csv"
    part = path.with_name("labels.csv.part")
    with open(part, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    part.replace(path)  # a crash mid-write can't leave a cut-off labels file
    return {"cols": cols, "rows": rows}


def lmstudio():
    """Is LM Studio's local server answering, and with which models? (localhost only, like grade_cards.py)"""
    from hunter.grade_cards import api_url
    try:
        with urllib.request.urlopen(api_url() + "/models", timeout=2) as r:
            return {"up": True, "models": [m.get("id", "?") for m in json.load(r).get("data", [])]}
    except (OSError, ValueError):
        return {"up": False, "models": []}


# ---------- storage ----------

def read_csv(path):
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def keep_surveys(results):
    """Surveys with a favorite or a shortlist hit (nothing known within 1 km, 1+ m tall, 2x longer than wide)."""
    keep = set()
    fav = Path(results) / "favorites.json"
    if fav.exists():
        keep |= set(re.findall(r"H\d{5}", fav.read_text(encoding="utf-8")))
    for r in read_csv(Path(results) / "master_hits_checked.csv"):
        try:
            if (r.get("known_within_1km") == "False" and float(r["bump_height_m"]) >= 1
                    and float(r["length_m"]) >= 2 * float(r["width_m"])):
                keep.add(r["survey"])
        except (KeyError, ValueError):
            continue
    return keep


def summary(results):
    """The spots already on your hit list (for the hunt map) and how many of each label you've given."""
    spots = []
    for r in read_csv(Path(results) / "master_hits.csv"):
        try:
            spots.append([round(float(r["lat"]), 4), round(float(r["lon"]), 4), r["survey"]])
        except (KeyError, ValueError):
            continue
    counts = {"boat": 0, "not": 0, "maybe": 0}
    for r in read_labels(results)["rows"]:
        if r.get("label") in counts:
            counts[r["label"]] += 1
    return {"hits": spots, "labels": counts}


def storage(data, results):
    hits = {}
    for r in read_csv(Path(results) / "master_hits.csv"):
        hits[r["survey"]] = hits.get(r["survey"], 0) + 1
    keep = keep_surveys(results)
    # a results\H12061_sonar-style folder = a saved close look (often at its sonar picture): keep its maps too
    studied = {p.name[:6] for p in Path(results).glob("H[0-9][0-9][0-9][0-9][0-9]_*")} if Path(results).exists() else set()
    out = []
    for d in sorted(p for p in Path(data).iterdir() if p.is_dir()):
        files = [f for f in d.rglob("*") if f.is_file()]
        raw = [f for f in files if f.suffix.lower() in RAW]
        survey = re.fullmatch(r"H\d{5}", d.name) is not None
        n = hits.get(d.name, 0)
        why = ("protected" if d.name in PROTECTED else "not a NOAA survey folder" if not survey
               else "has hits" if n else "favorite or shortlist" if d.name in keep
               else "used in a saved study" if d.name in studied else "no raw maps" if not raw else "")
        out.append({"folder": d.name, "bytes": sum(f.stat().st_size for f in files), "hits": n if survey else None,
                    "raw_bytes": sum(f.stat().st_size for f in raw), "can_clear": not why, "why": why})
    return out


def clear_raw(data, results, folder):
    """Delete the raw .bag/.tif maps of one zero-hit NOAA survey folder (PDFs and pins stay). Returns bytes freed."""
    row = next((r for r in storage(data, results) if r["folder"] == folder), None)
    if row is None or not row["can_clear"]:
        raise BadRequest(f"{folder}: can't clear ({row['why'] if row else 'no such folder'})")
    freed = 0
    for f in (Path(data) / folder).rglob("*"):
        if f.is_file() and f.suffix.lower() in RAW:
            freed += f.stat().st_size
            f.unlink()
    return freed


# ---------- jobs (one at a time, so RAM stays low) ----------

class Jobs:
    def __init__(self, cwd):
        self.cwd, self.lock, self.all, self.running = cwd, threading.Lock(), {}, None

    def start(self, cmds):
        with self.lock:
            if self.running and not self.all[self.running]["done"]:
                raise BadRequest("Another job is still running: wait for it to finish")
            jid = str(len(self.all) + 1)
            self.all[jid] = {"lines": [], "done": False, "code": None}
            self.running = jid
        threading.Thread(target=self._run, args=(jid, cmds), daemon=True).start()
        return jid

    def _run(self, jid, cmds):
        job = self.all[jid]
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg",
               "PYTHONPATH": str(CODE) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        code = 0
        for cmd in cmds:
            job["lines"].append("> " + " ".join(Path(c).name if c == sys.executable else c for c in cmd))
            try:
                p = subprocess.Popen(cmd, cwd=self.cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace")
                for line in p.stdout:
                    job["lines"].append(line.rstrip())
                code = p.wait()
            except OSError as e:
                job["lines"].append(f"Couldn't start it: {e}")
                code = 1
            if code:
                job["lines"].append(f"Stopped: that step failed (exit code {code}).")
                break
        job["code"], job["done"] = code, True


# ---------- web server ----------

def make_server(root=CODE, port=PORT):
    root = Path(root).resolve()
    data, results = root / "data", root / "results"
    jobs = Jobs(root)
    page = (CODE / "hunter" / "app_page.html").read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # keep the console quiet
            pass

        def send(self, code, body, ctype="application/json"):
            body = json.dumps(body).encode() if ctype == "application/json" else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def local_host(self):
            host = self.headers.get("Host", "")
            return host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")

        def do_GET(self):
            if not self.local_host():
                return self.send(403, {"error": "only http://127.0.0.1 is allowed"})
            url = urlparse(self.path)
            try:
                if url.path == "/":
                    return self.send(200, page.replace("{FLORIDA}", florida()).encode(), TYPES[".html"])
                if url.path == "/api/summary":
                    return self.send(200, summary(results))
                if url.path == "/api/lmstudio":
                    return self.send(200, lmstudio())
                if url.path == "/api/storage":
                    return self.send(200, storage(data, results))
                if url.path == "/api/job":
                    q = parse_qs(url.query)
                    job = jobs.all.get(q.get("id", [""])[0])
                    if not job:
                        return self.send(404, {"error": "no such job"})
                    start = int(q.get("from", ["0"])[0])
                    return self.send(200, {"lines": job["lines"][start:], "next": len(job["lines"]),
                                           "done": job["done"], "code": job["code"]})
                if url.path.startswith("/results/"):
                    return self.file(results, unquote(url.path[len("/results/"):]))
            except (OSError, ValueError) as e:
                return self.send(500, {"error": str(e)})
            self.send(404, {"error": "not found"})

        def file(self, base, rel):
            p = (base / rel).resolve()
            if not p.is_relative_to(base) or not p.is_file() or p.suffix.lower() not in TYPES:
                return self.send(404, {"error": "not found"})
            body = p.read_bytes()
            if p.name == "index.html":  # tell the page it runs inside the app, so labels save to disk
                body = body.replace(b"<head>", b'<head><meta name="hunter-app" content="1">', 1)
            self.send(200, body, TYPES[p.suffix.lower()])

        def do_POST(self):
            if not self.local_host() or self.headers.get("X-Hunter") != "1":
                return self.send(403, {"error": "only this app's own page may change things"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if n > 10_000:
                    raise BadRequest("request too big")
                o = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(o, dict):
                    raise BadRequest("send a JSON object")
                path = urlparse(self.path).path
                if path == "/api/label":
                    return self.send(200, {"labels": save_label(results, o)})
                if path == "/api/hunt":
                    return self.send(200, {"job": jobs.start(hunt_commands(o))})
                if path == "/api/retrain":
                    py = [sys.executable, "-m"]
                    return self.send(200, {"job": jobs.start([py + ["hunter.learn_from_labels"],
                                                              py + ["hunter.make_index"]])})
                if path == "/api/storage/clear":
                    return self.send(200, {"freed": clear_raw(data, results, str(o.get("folder", "")))})
                self.send(404, {"error": "not found"})
            except BadRequest as e:
                self.send(400, {"error": str(e)})
            except (OSError, ValueError) as e:  # bad JSON, a locked file...: say what went wrong
                self.send(500, {"error": str(e)})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def florida():
    from hunter.make_index import florida_svg
    return florida_svg().replace('aria-label="Map of Florida with a dot for every hit"',
                                 'aria-label="Map of Florida: click to pick the hunt spot"')


if __name__ == "__main__":
    try:
        srv = make_server()
    except OSError as e:
        sys.exit(f"Can't open port {PORT} (is the app already running?): {e}")
    print(f"Shipwreck hunter app: open http://127.0.0.1:{srv.server_port} (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
