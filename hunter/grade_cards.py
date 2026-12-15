"""Optional: let a vision AI running on THIS computer (LM Studio, using the RTX 3060) look at each report card
and tag it: Likely Hull, Man-Made Object, Coral/Rock or Sand/Noise, with a one-sentence reason.

Setup (once): open LM Studio, download a vision model (one with a "vision" or eye badge, e.g. a Qwen2.5-VL 7B or
Gemma 3 4B), load it, then Developer tab -> Start Server. It answers at http://localhost:1234/v1.
Only local addresses are allowed, so the cards never leave this PC. Change the address with the LMSTUDIO_URL
environment variable and the model with --model (default: the first one LM Studio lists).

Grades are saved to results\\card_grades.csv; make_index.py then shows them on the page. An AI grade is a
second opinion, not proof: always look at the card yourself.

Usage:  python -m hunter.grade_cards [card.png ...] [--model NAME]
        (no files: every card on results\\index.html, from master_hits_checked.csv and the pinned favorites)
"""
import argparse
import base64
import csv
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from PIL import Image

from hunter.make_index import CANDIDATES, RESULTS, rel

TAGS = ["Likely Hull", "Man-Made Object", "Coral/Rock", "Sand/Noise"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PROMPT = (
    "This is a report card from a shipwreck hunt on NOAA seafloor maps. Each row is one spot seen from above, "
    "north up: a depth map (yellow = shallower, white contour lines every 0.5 m, a scale bar) and sometimes a "
    "sonar picture (bright = hard echo, dark = shadow). Judge ONLY the TOP row. Any lower row is a known shipwreck "
    "shown for comparison. A hull is usually straight-sided, 2-6 times longer than wide, with sharp edges and a "
    "shadow; rock and coral are lumpy, patchy or in ridges or fields; sand and noise are faint, round or striped. "
    "Describe only what you can see: if the top row has no sonar picture, don't mention a shadow or an echo. "
    f"Answer with JSON only: {{\"tag\": one of {json.dumps(TAGS)}, \"reason\": one short sentence}}.")


def api_url():
    url = os.environ.get("LMSTUDIO_URL", "http://localhost:1234/v1").rstrip("/")
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or u.hostname not in LOCAL_HOSTS:
        raise ValueError(f"LMSTUDIO_URL must point at this computer (localhost), not {url}: the cards stay local.")
    return url


def call(url, body=None, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json"})
    with NO_PROXY.open(req, timeout=timeout) as r:  # straight to this PC, never through a proxy
        return json.load(r)


def pick_model(base, model=None):
    if model:
        return model
    ids = [m["id"] for m in call(f"{base}/models").get("data", [])]
    if not ids:
        raise ValueError("LM Studio has no models. Download and load a vision model first.")
    return ids[0]


def as_png_b64(path, max_px=1024):
    """The card shrunk to at most max_px on its long side (plenty for the AI, and quicker)."""
    img = Image.open(path).convert("RGB")
    img.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def parse(answer):
    """(tag, reason) from the model's reply. Anything off-script becomes 'Unclear'."""
    m = re.search(r"\{.*\}", answer or "", re.S)
    try:
        got = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        got = {}
    tag = next((t for t in TAGS if str(got.get("tag", "")).strip().lower() == t.lower()), "Unclear")
    reason = re.split(r"(?<=[.!?])\s", str(got.get("reason", "")).strip())[0][:200]
    return tag, reason or "The AI gave no usable answer."


def grade(path, base, model):
    body = {"model": model, "temperature": 0, "max_tokens": 200, "messages": [{"role": "user", "content": [
        {"type": "text", "text": PROMPT},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{as_png_b64(path)}"}}]}]}
    reply = call(f"{base}/chat/completions", body)
    try:
        return parse(reply["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        return parse("")


def page_cards(hits_csv=RESULTS / "master_hits_checked.csv"):
    cards = [c for cand in CANDIDATES for c in cand["cards"]]
    if Path(hits_csv).exists():
        with open(hits_csv, newline="", encoding="utf-8") as f:
            cards += [rel(r["card"]) for r in csv.DictReader(f) if r.get("card")]
    return list(dict.fromkeys(c for c in cards if (RESULTS / c).exists()))


def run(cards, out=RESULTS / "card_grades.csv", model=None):
    cards = [rel(c) for c in cards]  # same keys as the page uses, however the path was typed
    base = api_url()
    model = pick_model(base, model)
    print(f"Grading {len(cards)} cards with {model} at {base}")
    rows, failed = [], set()
    for c in cards:
        try:
            tag, reason = grade(RESULTS / c, base, model)
        except (OSError, ValueError) as e:  # one bad card or timeout doesn't lose the others
            tag, reason = "Unclear", f"Grading failed: {str(e)[:150]}"
            failed.add(c)
        print(f"  {c}: {tag} - {reason}")
        rows.append(dict(card=c, tag=tag, reason=reason, model=model, graded_on=date.today().isoformat()))
    graded = [r for r in rows if r["card"] not in failed]  # a failed try never replaces an earlier good grade
    old = []
    if Path(out).exists():  # keep earlier grades for cards not regraded this time
        with open(out, newline="", encoding="utf-8") as f:
            old = [r for r in csv.DictReader(f) if r["card"] not in {g["card"] for g in graded}]
    part = Path(f"{out}.part")
    with open(part, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["card", "tag", "reason", "model", "graded_on"])
        w.writeheader()
        w.writerows(old + graded)
    part.replace(out)
    if failed:
        print(f"{len(failed)} card(s) failed and kept their earlier grade. Is LM Studio running with a vision "
              "model (one that can see pictures) loaded?")
    print(f"Saved {out}. Run python -m hunter.make_index to show the grades on the page.")
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cards", nargs="*", help="card PNGs (default: every card on the results page)")
    p.add_argument("--model", default=os.environ.get("LMSTUDIO_MODEL"), help="LM Studio model id")
    a = p.parse_args()
    cards = [rel(c) for c in a.cards] or page_cards()  # checked here so a typo stops before any grading
    missing = [c for c in cards if not (RESULTS / c).exists()]
    if missing:
        sys.exit(f"Card not found under results\\: {', '.join(missing)}")
    try:
        run(cards, model=a.model)
    except urllib.error.HTTPError as e:
        sys.exit(f"LM Studio answered with an error ({e.code}): {e.read()[:300].decode(errors='replace')}\n"
                 "Is the loaded model a vision model (one that can see pictures)?")
    except urllib.error.URLError as e:
        sys.exit(f"Can't reach LM Studio ({e.reason}). Open LM Studio, load a vision model, and press "
                 "Developer -> Start Server, then try again.")
    except ValueError as e:
        sys.exit(str(e))
