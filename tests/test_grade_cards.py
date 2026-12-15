"""Offline self-test for grade_cards.py: a pretend LM Studio server on this computer answers two cards."""
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from PIL import Image

from hunter import grade_cards
from hunter import make_index
ANSWERS = iter(['{"tag": "Likely Hull", "reason": "Straight sides and a sharp shadow. Looks like a barge."}',
                "I am not sure what this is.", "BREAK"])
seen = []


class FakeLMStudio(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply({"data": [{"id": "fake-vision-7b"}]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(req)
        answer = next(ANSWERS)
        if answer == "BREAK":  # the model crashed on this card
            self.send_error(500)
            return
        self.reply({"choices": [{"message": {"content": answer}}]})


server = HTTPServer(("127.0.0.1", 0), FakeLMStudio)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ["LMSTUDIO_URL"] = f"http://127.0.0.1:{server.server_port}/v1"

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    grade_cards.RESULTS = make_index.RESULTS = d
    for name in ("H1/card_1.png", "H2/card_2.png", "H3/card_3.png"):
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (2000, 1500), "navy").save(d / name)
    (d / "card_grades.csv").write_text("card,tag,reason,model,graded_on\n"
                                       "H3/card_3.png,Coral/Rock,Lumpy.,old-model,2026-01-01\n", encoding="utf-8")
    rows = grade_cards.run(["H1/card_1.png", "H2/card_2.png", str(d / "H3/card_3.png")], out=d / "card_grades.csv")
    assert [r["tag"] for r in rows] == ["Likely Hull", "Unclear", "Unclear"], rows
    assert rows[2]["card"] == "H3/card_3.png" and rows[2]["reason"].startswith("Grading failed"), rows[2]
    assert rows[0]["reason"] == "Straight sides and a sharp shadow." and rows[0]["model"] == "fake-vision-7b", rows
    saved = (d / "card_grades.csv").read_text(encoding="utf-8")
    assert "H3/card_3.png,Coral/Rock,Lumpy.,old-model" in saved and "Grading failed" not in saved, saved  # kept
    img = seen[0]["messages"][0]["content"][1]["image_url"]["url"]
    assert img.startswith("data:image/png;base64,") and seen[0]["model"] == "fake-vision-7b"
    assert "TOP row" in seen[0]["messages"][0]["content"][0]["text"]

    hits = d / "hits.csv"
    hits.write_text("survey,pass,rank,lat,lon,bump_height_m,depth_m,length_m,width_m,known_within_1km,boat_score,card\n"
                    "H1,0.5 m,1,27.1,-80.1,2,20,30,8,False,90,results\\H1\\card_1.png\n", encoding="utf-8")
    out, _ = make_index.build(hits, d / "index.html", d / "card_grades.csv")
    page = out.read_text(encoding="utf-8")
    assert "<dt>AI grade</dt><dd>Likely Hull: Straight sides and a sharp shadow.</dd>" in page, "grade on the card"
    assert '"Likely Hull: Straight sides and a sharp shadow."' in page, "grade in the table data"

    os.environ["LMSTUDIO_URL"] = "http://example.com:1234/v1"
    try:
        grade_cards.api_url()
        raise AssertionError("a non-local address must be refused")
    except ValueError as e:
        assert "localhost" in str(e)
server.shutdown()
print("SELF-TEST PASSED: graded two cards through a pretend local LM Studio, kept a clean tag and one-sentence "
      "reason, turned a rambling answer and a crash into 'Unclear', showed the grade on the page, refused a non-local server.")
