"""Supervised, advisory incident routing with held-out scenario evaluation."""
import argparse
import json
import logging
import os
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.pipeline import FeatureUnion, make_pipeline
from sklearn.model_selection import StratifiedGroupKFold

ROOT = Path(__file__).resolve().parent
CLASSES = ["api", "database", "normal", "queue"]
SCENARIOS = {
    "database": ["connection pool exhausted while acquiring session", "transaction deadlock detected",
                 "sql timeout waiting for response", "replica query latency exceeded budget",
                 "database session acquisition failed", "postgres lock wait exceeded limit"],
    "api": ["http 503 upstream unavailable", "http 500 internal response",
            "gateway timeout while proxying request", "request failed with upstream 502",
            "endpoint latency exceeded request deadline", "reverse proxy returned service unavailable"],
    "queue": ["queue lag rising with old messages", "backlog exceeds processing capacity",
              "worker timeout consuming message", "consumer offset delayed behind producer",
              "pending jobs accumulating without acknowledgments", "message delivery stalled in broker"],
    "normal": ["health probe successful", "request completed with http 200", "transaction committed",
               "worker acknowledged job successfully", "scheduled maintenance completed",
               "metrics scrape finished normally"],
}


def demo_data():
    rows = []
    extra = {
        "database": ["sql query blocked on row lock", "postgres connection pool saturated",
                     "database query retries increasing", "replica database connection lost"],
        "api": ["http response deadline exceeded at gateway", "upstream api returns server error",
                "api endpoint failed health probe", "http request stalled at proxy"],
        "queue": ["broker queue consumers stopped", "worker backlog grows after publish",
                  "message queue age increasing", "consumer worker acknowledgement delayed"],
        "normal": ["http request successful", "database health probe successful",
                   "queue worker completed normally", "api response completed successfully"],
    }
    for label, texts in SCENARIOS.items():
        texts = texts + extra[label]
        for i, message in enumerate(texts):
            for j in range(12):
                rows.append({"group": f"{label}-{i}", "label": label,
                             "text": f"service-{j % 4} {message} request={1000+j}"})
    return pd.DataFrame(rows)


def pipeline():
    return make_pipeline(FeatureUnion([
        ("word", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)),
    ]), LogisticRegression(class_weight="balanced", max_iter=1000, random_state=42))


def rule_label(line):
    from agent import GUIDES
    matches = [topic for topic, (signals, _) in GUIDES.items()
               if any(s in line.lower() for s in signals)]
    return matches[0] if len(matches) == 1 else "normal"


def train(out, data=None):
    df = demo_data() if data is None else pd.read_csv(data)
    if df[["group", "label", "text"]].isna().any().any() or set(df.label) != set(CLASSES):
        raise ValueError("Need nonmissing group,label,text and all four labels")
    y = df.label.to_numpy()
    groups = df.group.to_numpy()
    predicted = np.empty(len(df), dtype=object)
    confidence = np.empty(len(df))
    folds = []
    for tr, te in StratifiedGroupKFold(3, shuffle=True, random_state=42).split(df, y, groups):
        if set(y[tr]) != set(CLASSES):
            raise ValueError("Each training fold must contain all classes")
        model = pipeline().fit(df.text.iloc[tr], y[tr])
        prob = model.predict_proba(df.text.iloc[te])
        predicted[te] = model.classes_[prob.argmax(axis=1)]
        confidence[te] = prob.max(axis=1)
        assert not set(groups[tr]) & set(groups[te])
        folds.append({"train_groups": sorted(set(groups[tr])), "test_groups": sorted(set(groups[te]))})
    threshold = .65  # deliberately fixed, not tuned on held-out predictions
    chosen = confidence >= threshold
    report = {"source": "synthetic scenario templates" if data is None else "operator supplied CSV",
              "rows": len(df), "groups": df.group.nunique(), "folds": folds,
              "labels": CLASSES,
              "rules_macro_f1": float(f1_score(y, df.text.map(rule_label), labels=CLASSES, average="macro")),
              "ml_macro_f1": float(f1_score(y, predicted, labels=CLASSES, average="macro")),
              "classifier_metrics": classification_report(y, predicted, labels=CLASSES, output_dict=True, zero_division=0),
              "confusion_matrix": confusion_matrix(y, predicted, labels=CLASSES).tolist(),
              "abstention_threshold": threshold, "coverage": float(chosen.mean()),
              "accepted_accuracy": float((predicted[chosen] == y[chosen]).mean()) if chosen.any() else None}
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": pipeline().fit(df.text, y), "threshold": threshold}, out/"router.joblib")
    df.assign(prediction=predicted, confidence=confidence, accepted=chosen).drop(columns="text").to_csv(out/"oof.csv", index=False)
    (out/"metrics.json").write_text(json.dumps(report, indent=2))
    return report


@lru_cache(maxsize=1)
def load(path):
    # Never load an untrusted joblib artifact. Restart the worker after replacing it.
    return joblib.load(path)


def suggest(body, path):
    bundle = load(str(path))
    lines = [(i, line) for i, line in enumerate(body.splitlines(), 1) if line.strip()][:200]
    if not lines:
        return []
    prob = bundle["model"].predict_proba([x[1][:1000] for x in lines])
    classes = bundle["model"].classes_
    return [{"row": row, "topic": str(classes[p.argmax()]), "score": float(p.max()),
             "status": "suggested" if p.max() >= bundle["threshold"] else "abstain"}
            for (row, _), p in zip(lines, prob)]


def optional_routes(body):
    path = os.getenv("ML_ROUTER_ARTIFACT")
    if not path:
        return None
    try:
        return {"status": "advisory", "rows": suggest(body, path)}
    except Exception as exc:
        logging.warning("ML router unavailable: %s", type(exc).__name__)
        return {"status": "unavailable", "rows": []}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifacts", type=Path, default=ROOT/"ml_artifacts")
    p.add_argument("--csv", type=Path)
    p.add_argument("--predict", type=Path, help="Sanitized log file")
    args = p.parse_args()
    print(json.dumps(suggest(args.predict.read_text(), args.artifacts/"router.joblib")
                     if args.predict else train(args.artifacts, args.csv), indent=2))
