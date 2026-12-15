"""Search old Florida newspapers for shipwreck stories near a place, to fill in data/reference/history_clues.csv.

It asks the Library of Congress's free Chronicling America newspaper collection (the loc.gov JSON API, no key needed)
for pages that mention the place together with a wreck word, one word at a time, Florida papers only. For each page
it saves the date, the newspaper, the page link and a short bit of the old OCR text around the match.
The OCR (computer-read text) of 100-year-old papers is messy: always open the page link and read the real story.

loc.gov allows only 20 searches a minute (going faster gets you blocked for an hour), so it waits a few seconds
between searches. Each snippet is one more tiny request to loc.gov's text service, with a short pause.

Usage:  python -m hunter.find_history --place "Cedar Key" [--words wreck,sunk,schooner,foundered] [--from 1850 --to 1930]
                               [--max 50] [--out data\\reference\\newspaper_hits.csv]
"""
import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://www.loc.gov/collections/chronicling-america/"
HEADERS = {"User-Agent": "desk-shipwreck-hunt (educational)"}  # polite, and no personal details
PAGE_PAUSE_S = 3.5  # seconds between searches: stays under loc.gov's 20 a minute
SNIPPET_PAUSE_S = 0.5  # seconds between snippet requests: the text service allows 150 a minute
COLUMNS = ["date", "newspaper", "word", "page_url", "snippet"]
SNIPPET_CHARS = 300


def search_url(place, word, first, last, page, per_page):
    """One page of results for '"place" word' in Florida papers between two years, trimmed to what we use."""
    q = urllib.parse.urlencode({"q": f'"{place}" {word}', "fa": "location_state:florida", "dates": f"{first}/{last}",
                                "fo": "json", "at": "results,pagination", "c": per_page, "sp": page})
    return f"{API}?{q}"


def get_json(url):
    """Ask loc.gov and read its JSON answer. A busy loc.gov can send a web page (a CAPTCHA) instead: say so."""
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
    try:
        return json.loads(body)
    except ValueError:
        raise RuntimeError("loc.gov sent a web page instead of data (it may be busy or asking for a CAPTCHA). "
                           "Wait an hour and try again.") from None


def clean(text):
    """Tidy OCR text: drop loc.gov's [[tag]] highlight marks, squash spaces, keep it short."""
    text = re.sub(r"\s+", " ", re.sub(r"\[\[/?tag\]\]", "", text)).strip()
    return text if len(text) <= SNIPPET_CHARS else text[:SNIPPET_CHARS].rsplit(" ", 1)[0] + " ..."


def snippet(result):
    """The OCR text around the matched words, from loc.gov's text service (about 1.5 KB per page).
    Pages without a text-service link fall back to the start of the page's OCR text that came with the search."""
    url = result.get("word_coordinates_url")
    if not url:
        return clean(" ".join(result.get("description", [])))
    reply = get_json(url)
    return clean(next(iter(reply.values()), {}).get("relevant_snippet", ""))


def to_row(result, word):
    title = (result.get("partof_title") or [result.get("title", "?")])[0]
    return {"date": result.get("date", ""), "newspaper": title.title(), "word": word,
            "page_url": result.get("url") or result["id"], "snippet": ""}


def search(place, words, first, last, max_hits):
    """Pages mentioning the place plus each word in turn (best matches first), no page twice, up to max_hits."""
    rows, seen = [], set()
    for word in words:
        page = 1
        while len(rows) < max_hits:
            time.sleep(PAGE_PAUSE_S)
            data = get_json(search_url(place, word, first, last, page, min(max_hits, 100)))
            if "results" not in data:
                raise RuntimeError(f"loc.gov's answer had no results list (keys: {', '.join(data)[:200]})")
            for r in data["results"]:
                if len(rows) < max_hits and r["id"] not in seen:
                    seen.add(r["id"])
                    rows.append((to_row(r, word), r))
            print(f"  '{word}': page {page}, {len(rows)} pages kept so far")
            if not (data.get("pagination") or {}).get("next"):
                break
            page += 1
    for i, (row, r) in enumerate(rows):  # snippets only for the pages we keep
        time.sleep(SNIPPET_PAUSE_S)
        try:
            row["snippet"] = snippet(r)
        except (OSError, RuntimeError) as e:  # keep the pages found; a snippet is only a preview
            print(f"  snippets stopped after {i} of {len(rows)} ({e}); the page links are still saved")
            break
    return [row for row, _ in rows]


def save(rows, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


HOW_TO = """
Next steps (by hand):
  1. Open a page_url and read the story. Old OCR text is messy, so trust the page picture, not the snippet.
  2. If it says where a ship was lost, add one line to data\\reference\\history_clues.csv
     (copy examples/history_clues_example.csv first to get the header):
       name,year,lat,lon,accuracy_m,source,note
       Schooner Example,1898,LAT,LON,8000,newspaper: <paper> <date>,story says 5 miles off <place>
  3. lat/lon: your best guess at the spot (a map app shows lat/lon when you click a point).
     accuracy_m: how rough that guess is. "5 miles off" a town is about 8000 m (1 mile = 1609 m,
     1 nautical mile = 1852 m); "on the bar at the harbor mouth" might be 1000 m.
  4. Run python -m hunter.check_hits: hits inside a clue's circle get a history_hint (a hint only, never "known")."""


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--place", required=True, help='a town, key or landmark, e.g. "Cedar Key"')
    p.add_argument("--words", default="wreck,sunk,schooner,foundered", help="wreck words, comma-separated")
    p.add_argument("--from", dest="first", type=int, default=1850, help="first year (default 1850)")
    p.add_argument("--to", dest="last", type=int, default=1930, help="last year (default 1930)")
    p.add_argument("--max", type=int, default=50, help="most pages to save (default 50)")
    p.add_argument("--out", default=r"data\reference\newspaper_hits.csv", help="where to save the list")
    a = p.parse_args(argv)
    place = a.place.replace('"', "").strip()
    words = [w.strip() for w in a.words.split(",") if w.strip()]
    if not place:
        sys.exit("--place can't be empty: try a town name like \"Cedar Key\".")
    if not words:
        sys.exit("--words needs at least one word, like wreck,sunk")
    if not 1690 <= a.first <= a.last <= 2030:
        sys.exit("--from must be a year before (or equal to) --to; Chronicling America papers run from 1690 to 1963.")
    if not 1 <= a.max <= 500:
        sys.exit("--max should be between 1 and 500.")

    print(f"Searching Florida newspapers {a.first}-{a.last} for \"{place}\" + {', '.join(words)} ...")
    try:
        rows = search(place, words, a.first, a.last, a.max)
    except urllib.error.HTTPError as e:
        if e.code == 429:
            sys.exit("loc.gov says we asked too fast (429). Wait an hour, then try again. Nothing saved.")
        sys.exit(f"loc.gov answered with an error ({e.code} {e.reason}). Try again later. Nothing saved.")
    except urllib.error.URLError as e:
        sys.exit(f"Can't reach loc.gov ({e.reason}). Check the internet connection and try again. Nothing saved.")
    except (OSError, RuntimeError) as e:  # timeouts, CAPTCHA pages, odd answers
        sys.exit(f"The newspaper search didn't finish, nothing saved: {e}")

    out = Path(a.out)
    save(rows, out)
    print(f"\nFound {len(rows)} newspaper pages. Saved {out}")
    for r in rows[:5]:
        print(f"  {r['date']}  {r['newspaper']}\n      {r['snippet'][:150]}\n      {r['page_url']}")
    print(HOW_TO)
    return out


if __name__ == "__main__":
    main()
