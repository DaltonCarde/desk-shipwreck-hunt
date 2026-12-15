"""Offline self-check for find_history.py. Run:  python test_find_history.py

A pretend loc.gov answers with replies shaped like the real ones (trimmed copies of a live Cedar Key search):
two search pages for "wreck" (the same newspaper page shows up twice and must be kept once), one page for "sunk",
and a text-service snippet with [[tag]] marks. Then the internet is "unplugged": it must stop with a friendly
message and save nothing.
"""
import contextlib
import csv
import io
import json
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path

from hunter import find_history
find_history.PAGE_PAUSE_S = find_history.SNIPPET_PAUSE_S = 0  # no waiting in a test


def result(n, date, paper):
    seg = f"%2Fservice%2Fndnp%2Ffu%2Fbatch_fu_test%2Fdata%2Fsn0000000{n}%2F0{n}.xml"
    return {"id": f"http://www.loc.gov/resource/sn0000000{n}/{date}/ed-1/?sp={n}", "date": date,
            "title": f"Image {n} of {paper}", "partof_title": [paper.lower()],
            "url": f"https://www.loc.gov/resource/sn0000000{n}/{date}/ed-1/?sp={n}&q=%22cedar+key%22+wreck",
            "description": ["THE OCALA EVENING STAR front page text"],
            "word_coordinates_url": ("https://tile.loc.gov/text-services/word-coordinates-service?format=alto_xml"
                                     f"&segment={seg}&q=%22cedar+key%22+wreck&relevant_snippet=1")}


A = result(1, "1898-03-02", "The Ocala evening star (Ocala, Fla.) 1895-1943")
B = result(2, "1905-07-30", "Gainesville daily sun (Gainesville, Fla.) 190?-1938")
C = result(3, "1886-11-20", "The Pensacola journal (Pensacola, Fla.) 1898-1985")
NEXT = "https://www.loc.gov/collections/chronicling-america/?sp=2"
PAGES = {("wreck", "1"): {"results": [A, B], "pagination": {"current": 1, "of": 3, "next": NEXT}},
         ("wreck", "2"): {"results": [B], "pagination": {"current": 2, "of": 3, "next": None}},
         ("sunk", "1"): {"results": [C, A], "pagination": {"current": 1, "of": 2, "next": None}}}
asked = []


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(req, timeout):
    url = req.full_url
    asked.append(req)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    if "text-services" in url:
        seg = query["segment"][0]
        return Reply(json.dumps({seg: {"relevant_snippet": "... the schooner went ashore near [[tag]]Cedar[[/tag]] "
                                       "[[tag]]Key[[/tag]]   in the gale ...", "searchTerms": {}}}).encode())
    assert query["fa"] == ["location_state:florida"] and query["dates"] == ["1850/1930"], url
    word = query["q"][0].split('" ')[1]
    assert query["q"][0] == f'"Cedar Key" {word}', query["q"]
    return Reply(json.dumps(PAGES[(word, query["sp"][0])]).encode())


find_history.urllib.request.urlopen = fake_urlopen
with tempfile.TemporaryDirectory() as tmp:
    out = Path(tmp) / "sub" / "newspaper_hits.csv"
    with contextlib.redirect_stdout(io.StringIO()) as said:
        find_history.main(["--place", '"Cedar Key"', "--words", "wreck, sunk", "--out", str(out)])
    with open(out, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == ["date", "newspaper", "word", "page_url", "snippet"], list(rows[0])
    assert [(r["date"], r["word"]) for r in rows] == [("1898-03-02", "wreck"), ("1905-07-30", "wreck"),
                                                      ("1886-11-20", "sunk")], rows  # B and A only once each
    assert rows[0]["newspaper"] == "The Ocala Evening Star (Ocala, Fla.) 1895-1943", rows[0]["newspaper"]
    assert rows[0]["page_url"] == A["url"], rows[0]["page_url"]
    assert rows[0]["snippet"] == "... the schooner went ashore near Cedar Key in the gale ...", rows[0]["snippet"]
    assert "history_clues.csv" in said.getvalue() and "accuracy_m" in said.getvalue(), "prints how to make a clue"
    agent = asked[0].get_header("User-agent")
    assert agent == "desk-shipwreck-hunt (educational)" and "@" not in agent, agent

    # --max stops early, and asks for no more snippets than it keeps
    asked.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        find_history.main(["--place", "Cedar Key", "--max", "1", "--out", str(out)])
    assert sum("text-services" in r.full_url for r in asked) == 1 and len(asked) == 2, [r.full_url for r in asked]

    assert find_history.clean("x " * 400).endswith(" ..."), "long snippets get cut"

    def no_snippets(req, timeout):  # the search works but the snippet service is down
        if "text-services" in req.full_url:
            raise urllib.error.URLError("snippet service down")
        return fake_urlopen(req, timeout)

    find_history.urllib.request.urlopen = no_snippets
    out.unlink()
    with contextlib.redirect_stdout(io.StringIO()):
        find_history.main(["--place", "Cedar Key", "--words", "wreck, sunk", "--out", str(out)])
    with open(out, newline="", encoding="utf-8") as f:
        kept = list(csv.DictReader(f))
    assert kept and all(r["page_url"] for r in kept), "the pages found must still be saved without snippets"

    def unplugged(req, timeout):
        raise urllib.error.URLError("no internet")

    find_history.urllib.request.urlopen = unplugged
    out.unlink()
    for argv, why in ((["--place", "Cedar Key", "--out", str(out)], "Can't reach loc.gov"),
                      (["--place", "Cedar Key", "--from", "1930", "--to", "1850"], "--from must be"),
                      (["--place", '""'], "--place can't be empty")):
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                find_history.main(argv)
            raise AssertionError(f"must stop: {argv}")
        except SystemExit as e:
            assert why in str(e), str(e)
    assert not out.exists(), "nothing saved when offline"

print("SELF-TEST PASSED: searched a pretend loc.gov word by word (Florida, 1850-1930), kept each page once, cleaned "
      "the OCR snippet, saved the CSV columns, sent a polite User-Agent, and stopped kindly when offline.")
