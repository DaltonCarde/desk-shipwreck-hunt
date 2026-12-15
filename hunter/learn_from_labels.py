"""Learn from your own yes/no calls: which bump shapes look like boats to YOU?

You look at report cards and write your call in results\\labels.csv (private):

  survey,pass,rank,label
  H13177,0.5 m,1,boat
  H13284,0.5 m,4,not

A row that is not one of your hits (a charted wreck the hunt skipped, say) can still teach it, if it carries its
own length_m, width_m, bump_height_m, depth_m and drop_sides (use a pass name no hit has, like "chart").
("boat" = looks like a hull or wreck, "not" = rock, reef, sand wave, noise; "maybe" rows are skipped). This fits a tiny model (logistic
regression: it learns how much each measurement pushes a bump toward "boat") on the shape numbers check_hits.py
already has (length, width, length/width, height, depth, how many sides drop off, steepness = height/width,
and hull shape = how close length/width is to a 3x-long hull), then gives EVERY hit an
ml_score from 0 to 100. It prints how often it would have guessed your own labels right if it hadn't seen them
(leave-one-out), so you can tell whether it has learned anything yet.

  python -m hunter.learn_from_labels                 # needs at least 5 "boat" and 5 "not" labels

shortcut: shape numbers only, not the pictures. A picture model (a small neural network on the cards, on the
RTX 3060) needs PyTorch (~2.5 GB) and a few hundred labels; worth it once labels.csv has 200+ rows.
Saves results\\label_scores.csv for make_index.py to show. A second opinion only, like the AI grade.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

KEY = ["survey", "pass", "rank"]
FEATURES = ["length_m", "width_m", "aspect", "bump_height_m", "depth_m", "drop_sides", "steepness", "hull_shape"]
RAW = ["length_m", "width_m", "bump_height_m", "depth_m", "drop_sides"]  # what a label row that isn't a hit must bring
MIN_EACH = 5


def features(hits):
    """The shape numbers as a table, with length/width, steepness and hull shape (0 = exactly 3x as long as wide,
    more negative = further from it) added; gaps filled with the middle value."""
    w = hits.width_m.where(hits.width_m > 0)
    f = hits.assign(aspect=hits.length_m / w, steepness=hits.bump_height_m / w,
                    hull_shape=-np.abs(np.log(hits.length_m / w / 3)))
    f = f[[c for c in FEATURES if c in f]].astype(float)
    return f.fillna(f.median()).fillna(0)


def fit(x, y, steps=3000, rate=0.1, l2=0.1):
    """Logistic regression by plain gradient descent on standardized numbers (l2 keeps it from over-trusting
    a few labels). Returns (weights, bias, mean, spread) to score new rows."""
    mean, spread = x.mean(0), x.std(0)
    spread[spread == 0] = 1
    z = (x - mean) / spread
    w, b = np.zeros(z.shape[1]), 0.0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-(z @ w + b)))
        w -= rate * (z.T @ (p - y) / len(y) + l2 * w)
        b -= rate * float(np.mean(p - y))
    return w, b, mean, spread


def score(model, x):
    w, b, mean, spread = model
    return 1 / (1 + np.exp(-(((x - mean) / spread) @ w + b)))


def load_labels(path):
    labels = pd.read_csv(path)
    missing = set(KEY + ["label"]) - set(labels.columns)
    if missing:
        sys.exit(f"{path} needs the columns survey, pass, rank, label (missing: {', '.join(sorted(missing))}).")
    labels["label"] = labels.label.astype(str).str.strip().str.lower()
    bad = labels[~labels.label.isin(["boat", "not", "maybe"])]
    if len(bad):
        sys.exit(f"{path} row {bad.index[0] + 2}: label must be 'boat', 'not' or 'maybe', not '{bad.label.iloc[0]}'.")
    labels = labels.drop_duplicates(KEY, keep="last")
    return labels[labels.label != "maybe"]  # "maybe" is saved for you to come back to; it can't teach yet


def run(hits_csv="results/master_hits_checked.csv", labels_csv="results/labels.csv", out="results/label_scores.csv"):
    for f in (hits_csv, labels_csv):
        if not Path(f).exists():
            sys.exit(f"Can't find {f}." + (" Make it with: survey,pass,rank,label (boat or not)."
                                           if f == labels_csv else ""))
    hits, labels = pd.read_csv(hits_csv), load_labels(labels_csv)
    known = hits.merge(labels, on=KEY, how="inner", suffixes=("", "_label"))
    if {"lat_label", "lon_label"} <= set(known.columns):  # labels saved with their spot: drop ones a re-hunt moved
        moved = (known.lat - known.lat_label).abs().gt(1e-4) | (known.lon - known.lon_label).abs().gt(1e-4)
        if moved.any():
            print(f"NOTE: {int(moved.sum())} label(s) now point at a different spot (the survey was hunted again "
                  "and ranks changed) and were left out.")
        known = known[~moved]
    if set(RAW) <= set(labels.columns):  # rows with their own shape numbers don't need to be hits
        is_hit = labels.set_index(KEY).index.isin(hits.set_index(KEY).index)
        known = pd.concat([known, labels[~is_hit].dropna(subset=RAW)], ignore_index=True)
    if len(known) < len(labels):
        print(f"NOTE: {len(labels) - len(known)} label(s) match no hit in {hits_csv} and were left out.")
    y = (known.label == "boat").to_numpy(float)
    if y.sum() < MIN_EACH or (1 - y).sum() < MIN_EACH:
        sys.exit(f"Need at least {MIN_EACH} 'boat' and {MIN_EACH} 'not' labels; you have {int(y.sum())} and "
                 f"{int((1 - y).sum())}. Look at more report cards and add them to {labels_csv}.")
    x_all = features(hits).to_numpy()
    x = features(known).to_numpy()
    right = sum((score(fit(np.delete(x, i, 0), np.delete(y, i)), x[i:i + 1])[0] >= 0.5) == y[i]
                for i in range(len(y)))  # leave one out: guess each label without having seen it
    model = fit(x, y)
    print(f"Learned from {len(y)} labels ({int(y.sum())} boat, {int((1 - y).sum())} not). "
          f"Guessed {right} of {len(y)} right when each was hidden ({right / len(y):.0%}; "
          f"always saying the bigger group would get {max(y.mean(), 1 - y.mean()):.0%}).")
    for name, wt in sorted(zip(features(known).columns, model[0]), key=lambda p: -abs(p[1])):
        effect = "no real effect" if abs(wt) < 0.05 else f"{'more' if wt > 0 else 'less'} boat-like as it grows"
        print(f"  {name:>14}: {effect} ({wt:+.2f})")
    t = hits[KEY + ["lat", "lon"]].assign(ml_score=np.round(100 * score(model, x_all)).astype(int))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    t.to_csv(out, index=False)
    print(f"Saved {out}. Run python -m hunter.make_index to show it on the page.")
    return t, right / len(y)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hits", default="results/master_hits_checked.csv")
    p.add_argument("--labels", default="results/labels.csv")
    p.add_argument("--out", default="results/label_scores.csv")
    a = p.parse_args()
    run(a.hits, a.labels, a.out)
