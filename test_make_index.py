"""Self-test for make_index.py: builds the page from a tiny fake hit list (offline, quick)."""
import tempfile
from pathlib import Path

import make_index
from make_index import build

make_index.CANDIDATES = [dict(name="Pinned spot", lat=27.538056, lon=-82.869908, depth="12 m", size="40 x 40 m",
                              note="charted wreck", cards=[])]

with tempfile.TemporaryDirectory() as d:
    hits = Path(d) / "hits.csv"
    hits.write_text(
        "survey,pass,rank,lat,lon,bump_height_m,depth_m,length_m,width_m,known_within_1km,boat_score,awois_hint,card\n"
        "H1,0.5 m,1,28.1,-80.2,1.5,20,30,8,False,61,</script><b>x</b>,\n"
        "H2,0.5 m,2,27.5,-82.8,2.0,20,30,8,True,99,,\n"           # high score but next to a known pin: no card
        "H3,0.5 m,3,27.0,-82.0,2.0,20,30,8,False,88,,results\\H3\\card_3.png\n"
        "P1,0.5 m,1,27.538056,-82.869908,2.0,12,14,6,False,95,,\n", encoding="utf-8")  # already pinned
    other = Path(d) / "hits_500m.csv"  # checked with --radius 500: a 300 m pin must still count as known
    other.write_text("survey,pass,rank,lat,lon,bump_height_m,depth_m,length_m,width_m,nearest_known_m,"
                     "known_within_0.5km,boat_score,card\nH4,0.5 m,1,26.0,-81.0,2,20,30,8,300,True,99,\n", encoding="utf-8")
    assert "H4 #1" not in build(other, Path(d) / "other.html")[0].read_text(encoding="utf-8").split('id="hits"')[0]
    out, n = build(hits, Path(d) / "index.html")
    page = out.read_text(encoding="utf-8")
    assert n == 4
    assert '<link rel="icon" type="image/svg+xml" href="../docs/brand/favicon.svg">' in page, "tab icon"
    auto = page[page.index('id="auto"'):page.index('id="hits"')]
    assert "H3 #3" in auto and "H1 #1" in auto and "H2 #2" not in auto and "P1 #1 (" not in auto, auto
    assert auto.index("H3 #3") < auto.index("H1 #1"), "highest boat score first"
    assert "Missing card: H3/card_3.png" in auto, "card path made relative to results\\"
    assert page.count("</script>") == 2, "a CSV value must not be able to close the data script"
    assert "\\u003c/script>" in page
    assert "27° 32.283&#x27; N, 082° 52.194&#x27; W" in page  # pinned spot's boat GPS, HTML-escaped
print("SELF-TEST PASSED: built the page, kept a sneaky CSV value harmless, showed boat GPS, "
      "auto-picked the top boat scores.")
