"""Offline self-test for learn_from_labels.py: made-up hits where boats are long and tall, rocks round and low."""
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from hunter import learn_from_labels
rng = np.random.default_rng(7)
n = 30
boat = np.arange(n) % 2 == 0
hits = pd.DataFrame({"survey": "H99990", "pass": "0.5 m", "rank": range(1, n + 1),
                     "lat": 27.0, "lon": -82.0,
                     "length_m": np.where(boat, 40, 15) + rng.normal(0, 3, n),
                     "width_m": np.where(boat, 10, 14) + rng.normal(0, 2, n),
                     "bump_height_m": np.where(boat, 2.5, 0.8) + rng.normal(0, 0.3, n),
                     "depth_m": 20 + rng.normal(0, 3, n), "drop_sides": 4})
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    hits.to_csv(d / "hits.csv", index=False)
    labeled = hits.iloc[:20].assign(label=np.where(boat[:20], "Boat ", "not"))[learn_from_labels.KEY + ["label"]]
    pd.concat([labeled, pd.DataFrame([{"survey": "H00000", "pass": "0.5 m", "rank": 1, "label": "boat"}])]) \
        .to_csv(d / "labels.csv", index=False)  # one label for a hit that isn't in the list
    t, accuracy = learn_from_labels.run(d / "hits.csv", d / "labels.csv", d / "scores.csv")
    assert accuracy >= 0.9, accuracy
    unseen = t.iloc[20:]
    assert (unseen.ml_score[boat[20:]] > 70).all() and (unseen.ml_score[~boat[20:]] < 30).all(), unseen
    assert list(pd.read_csv(d / "scores.csv").columns) == ["survey", "pass", "rank", "lat", "lon", "ml_score"]

    # charted wrecks the hunt skipped: not hits, but they bring their own shape numbers, so they still count
    rocks = labeled[labeled.label == "not"].iloc[:5]
    charted = pd.DataFrame({"survey": "H99991", "pass": "chart", "rank": range(1, 6), "label": "boat",
                            "length_m": 40, "width_m": 10, "bump_height_m": 2.5, "depth_m": 20, "drop_sides": 4})
    pd.concat([rocks, charted]).to_csv(d / "charted.csv", index=False)
    t2, _ = learn_from_labels.run(d / "hits.csv", d / "charted.csv", d / "x.csv")
    assert t2.ml_score[boat].mean() > t2.ml_score[~boat].mean() + 30, "5 charted boats + 5 rocks must still teach it"

    labeled.iloc[:6].to_csv(d / "few.csv", index=False)
    try:
        learn_from_labels.run(d / "hits.csv", d / "few.csv", d / "x.csv")
        raise AssertionError("too few labels must stop with a message")
    except SystemExit as e:
        assert "at least 5" in str(e), e
    labeled.assign(label="bota").to_csv(d / "bad.csv", index=False)
    try:
        learn_from_labels.run(d / "hits.csv", d / "bad.csv", d / "x.csv")
        raise AssertionError("a label that isn't boat/not/maybe must stop with a message")
    except SystemExit as e:
        assert "row 2" in str(e) and "bota" in str(e), e
    pd.concat([labeled, labeled.iloc[:1].assign(survey="M1", label="maybe")]).to_csv(d / "maybe.csv", index=False)
    _, acc_maybe = learn_from_labels.run(d / "hits.csv", d / "maybe.csv", d / "x.csv")  # "maybe" is skipped, not fatal
    assert acc_maybe == accuracy, (acc_maybe, accuracy)
print("SELF-TEST PASSED: learned long-and-tall = boat from 20 labels, guessed hidden labels right, scored the "
      "unlabeled hits sensibly, and stopped kindly on too few or bad labels.")
