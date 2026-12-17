"""
Export the trained model for the browser.

Writes:
  web/public/model/rep_quality_model.json  - the trees (float64 thresholds), used by web/src/ai/model.js
  web/test/fixtures/parity.json            - feature + prediction samples, checked by `npm test`

The JSON trees give exactly the same result as scikit-learn (checked below on
thousands of random vectors) because the browser evaluates them in float64.

Usage (from the project folder):
    python training/export_model.py
"""
import json
import os
import sys

import joblib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "backend"))
from rep_features import FEATURE_NAMES, FS, compute_features  # noqa: E402

MODEL_PATH = os.path.join(ROOT, "model", "rep_quality_model.joblib")
INFO_PATH = os.path.join(ROOT, "model", "model_info.json")
OUT_MODEL = os.path.join(ROOT, "web", "public", "model", "rep_quality_model.json")
OUT_FIXTURES = os.path.join(ROOT, "web", "test", "fixtures", "parity.json")


def export_tree(predictor):
    n = predictor.nodes
    tree = []
    for node in n:
        if node["is_leaf"]:
            tree.append([float(node["value"])])
        else:
            tree.append([int(node["feature_idx"]), float(node["num_threshold"]),
                         int(node["left"]), int(node["right"]), int(node["missing_go_to_left"])])
    return tree


def predict_json(model_json, x):
    """Reference evaluator (same algorithm as web/src/ai/model.js)."""
    raw = list(model_json["baseline"])
    for iteration in model_json["trees"]:
        for k, tree in enumerate(iteration):
            i = 0
            while len(tree[i]) != 1:
                f, thr, left, right, miss_left = tree[i]
                v = x[f]
                i = (left if miss_left else right) if np.isnan(v) else (left if v <= thr else right)
            raw[k] += tree[i][0]
    m = max(raw)
    e = [np.exp(r - m) for r in raw]
    s = sum(e)
    return [v / s for v in e]


def random_reps(rng, count):
    reps = []
    for _ in range(count):
        n = int(rng.integers(15, 600))
        t = np.linspace(0, 1, n)
        peak = rng.uniform(5, 100)
        x = peak * np.sin(np.pi * t) ** rng.uniform(0.4, 3)
        x += rng.normal(0, rng.uniform(0, 4), n)
        x += rng.uniform(0, 8) * np.sin(2 * np.pi * rng.uniform(3, 11) * np.arange(n) / FS)
        reps.append(np.round(np.clip(x, 0, 100)).astype(int))
    return reps


def main():
    model = joblib.load(MODEL_PATH)
    with open(INFO_PATH) as fh:
        info = json.load(fh)
    assert not any(p.nodes["is_categorical"].any() for it in model._predictors for p in it)
    model_json = {
        "format": "hgb-trees-v1",
        "classes": [str(c) for c in model.classes_],
        "features": FEATURE_NAMES,
        "baseline": [float(v) for v in np.ravel(model._baseline_prediction)],
        "trees": [[export_tree(p) for p in iteration] for iteration in model._predictors],
        "info": info,
    }

    rng = np.random.default_rng(7)
    reps = random_reps(rng, 3000)
    X = np.array([compute_features(r) for r in reps])
    proba = model.predict_proba(X)
    ours = np.array([predict_json(model_json, x) for x in X])
    labels = model.predict(X)
    ours_labels = np.array(model_json["classes"])[ours.argmax(axis=1)]
    diff = float(np.abs(proba - ours).max())
    agree = float((labels == ours_labels).mean())
    print("JSON trees vs scikit-learn: label agreement {:.4%}, max probability difference {:.2e}".format(agree, diff))
    assert agree == 1.0 and diff < 1e-9

    os.makedirs(os.path.dirname(OUT_MODEL), exist_ok=True)
    with open(OUT_MODEL, "w") as fh:
        json.dump(model_json, fh, separators=(",", ":"))
    print("wrote", os.path.relpath(OUT_MODEL, ROOT), os.path.getsize(OUT_MODEL), "bytes")

    # Fixtures for the JS tests: raw rep -> features -> probabilities (from scikit-learn).
    pick = list(range(0, len(reps), 15))
    fixtures = [{"bend": reps[i].tolist(), "features": X[i].tolist(),
                 "proba": proba[i].tolist(), "label": str(labels[i])} for i in pick]
    os.makedirs(os.path.dirname(OUT_FIXTURES), exist_ok=True)
    with open(OUT_FIXTURES, "w") as fh:
        json.dump({"classes": model_json["classes"], "samples": fixtures}, fh, separators=(",", ":"))
    print("wrote", os.path.relpath(OUT_FIXTURES, ROOT), len(fixtures), "samples")


if __name__ == "__main__":
    main()
