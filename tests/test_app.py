"""Self-test for app.py: runs the app on a spare port over a fake data\\ and results\\ folder (offline, quick)."""
import csv
import http.client
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["LMSTUDIO_URL"] = "http://127.0.0.1:9/v1"  # a closed port: LM Studio must show as off, fast
import app

with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    for folder, files in {"H00001": ["H00001_MB_1m_MLLW.bag", "H00001_report.pdf"], "H00002": ["a_MLLW.bag"],
                          "H00004": ["d_SSS.tif"],
                          "H13283": ["b_MLLW.bag"], "H00003": ["c_MLLW.tif"], "reference": ["x.tif"],
                          "ehydro": ["y_depth.tif"]}.items():
        (root / "data" / folder).mkdir(parents=True)
        for f in files:
            (root / "data" / folder / f).write_bytes(b"x" * 1000)
    (root / "results").mkdir()
    (root / "results" / "master_hits.csv").write_text("survey,pass,rank,lat,lon\nH00002,0.5 m,1,27.5,-82.8\n")
    (root / "results" / "favorites.json").write_text('[{"name": "H00003 #1", "cards": []}]')
    (root / "results" / "index.html").write_text("<!DOCTYPE html><html><head><title>t</title></head></html>")
    (root / "results" / "card_1.png").write_bytes(b"\x89PNG")
    (root / "results" / "H00004_sonar").mkdir()  # a saved close look at H00004's sonar picture
    (root / "secret.txt").write_text("not for the web")

    srv = app.make_server(root, port=0)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def call(method, path, body=None, host=f"127.0.0.1:{port}", hunter=True):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        h = {"Host": host, "Content-Type": "application/json"} | ({"X-Hunter": "1"} if hunter else {})
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        return r.status, (json.loads(data) if r.getheader("Content-Type") == "application/json" else data)

    s, page = call("GET", "/")
    assert s == 200 and b"New Hunt" in page and b"<svg id=\"map\"" in page, s
    assert call("GET", "/", host="evil.example:80")[0] == 403, "another Host name (DNS rebinding) must be refused"
    s, page = call("GET", "/results/index.html")
    assert s == 200 and b'<meta name="hunter-app"' in page, "the results page must learn it runs inside the app"
    assert call("GET", "/results/card_1.png")[0] == 200
    for bad in ("/results/../secret.txt", "/results/..%2Fsecret.txt", "/results/%2e%2e/secret.txt"):
        assert call("GET", bad)[0] == 404, bad

    # labels: saved straight to results\labels.csv, updated in place, removed with an empty label
    hit = {"survey": "H00002", "pass": "0.5 m", "rank": 1, "lat": 27.5, "lon": -82.8}
    assert call("POST", "/api/label", hit | {"label": "boat"}, hunter=False)[0] == 403, "POST needs the app's header"
    s, out = call("POST", "/api/label", hit | {"label": "boat"})
    assert s == 200 and out["labels"]["rows"][0]["label"] == "boat", out
    call("POST", "/api/label", hit | {"label": "maybe"})
    rows = list(csv.DictReader(open(root / "results" / "labels.csv", newline="", encoding="utf-8")))
    assert [(r["survey"], r["label"]) for r in rows] == [("H00002", "maybe")], rows
    call("POST", "/api/label", hit | {"label": ""})
    assert list(csv.DictReader(open(root / "results" / "labels.csv", newline="", encoding="utf-8"))) == []
    for bad in ({"label": "yes"}, {"survey": "../x", "label": "boat"}, {"lat": "north", "label": "boat"}):
        assert call("POST", "/api/label", hit | bad)[0] == 400, bad

    s, summ = call("GET", "/api/summary")
    assert s == 200 and summ["hits"] == [[27.5, -82.8, "H00002"]] and summ["labels"] == {"boat": 0, "not": 0, "maybe": 0}

    # storage: only zero-hit NOAA survey folders that aren't protected can be cleared
    s, store = call("GET", "/api/storage")
    by = {r["folder"]: r for r in store}
    assert by["H00001"]["can_clear"] and by["H00001"]["raw_bytes"] == 1000, by["H00001"]
    assert by["H00002"]["why"] == "has hits" and by["H13283"]["why"] == "protected", by
    assert by["H00003"]["why"] == "favorite or shortlist" and by["reference"]["why"] == "protected", by
    assert by["ehydro"]["why"] == "not a NOAA survey folder" and by["ehydro"]["hits"] is None, by
    assert by["H00004"]["why"] == "used in a saved study", by["H00004"]
    for folder in ("H13283", "H00002", "H00004", "ehydro", "../results", "nope"):
        assert call("POST", "/api/storage/clear", {"folder": folder})[0] == 400, folder
    assert (root / "data" / "H13283" / "b_MLLW.bag").exists()
    s, out = call("POST", "/api/storage/clear", {"folder": "H00001"})
    assert s == 200 and out["freed"] == 1000, out
    assert not (root / "data" / "H00001" / "H00001_MB_1m_MLLW.bag").exists()
    assert (root / "data" / "H00001" / "H00001_report.pdf").exists(), "PDFs stay"

    # LM Studio light, hunt choices, a real job's live output
    assert call("GET", "/api/lmstudio")[1] == {"up": False, "models": []}
    cmds = app.hunt_commands({"lat": 30.05, "lon": -81.33, "radius": 2000, "dry_run": True, "sonar": True,
                              "lidar": True, "newspapers": True, "place": "St. Augustine", "grade": True})
    flat = [" ".join(c[1:]) for c in cmds]
    assert flat[0].endswith("hunter.find_history --place St. Augustine"), flat
    assert all("--dry-run" in f for f in flat[1:]) and "--grade" in flat[3] and "hunt.py" in flat[3], flat
    for bad in ({"lat": 40, "lon": -81, "sonar": True}, {"lat": 30, "lon": -81}, {"lat": 30, "lon": -81, "radius": 1e9,
                "sonar": True}, {"lat": 30, "lon": -81, "newspapers": True, "place": "x; rm -rf"}):
        try:
            app.hunt_commands(bad)
            raise AssertionError(f"must refuse {bad}")
        except app.BadRequest:
            pass
    assert call("POST", "/api/hunt", {"lat": 99, "lon": 0, "sonar": True})[0] == 400
    s, out = call("POST", "/api/retrain")  # no labels here, so the learner stops kindly and the job says so
    assert s == 200, out
    for _ in range(120):
        s, job = call("GET", f"/api/job?id={out['job']}")
        if job["done"]:
            break
        time.sleep(0.5)
    text = "\n".join(job["lines"])
    assert job["done"] and job["code"] and "learn_from_labels" in text and "Can't find" in text, text
    srv.shutdown()
print("SELF-TEST PASSED: app serves its page and the results page, refuses other hosts, cross-site posts and "
      "../ paths, saves/updates/removes labels on disk, only clears zero-hit survey folders, and runs jobs live.")
