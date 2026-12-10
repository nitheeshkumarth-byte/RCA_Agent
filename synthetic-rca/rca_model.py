"""Train and run a small Bernoulli Naive Bayes root-cause model."""

import json
import math
from collections import Counter
from functools import lru_cache
from pathlib import Path

from telemetry import SIGNALS, SYNDROMES, episode, features

ARTIFACT = Path(__file__).with_name("rca-model.json")
LABELS = tuple(SYNDROMES)
THRESHOLD = 0.65
TIMESTAMP = "2026-01-01T00:00:00+00:00"


def training_rows(start_seed, per_class):
    for index, label in enumerate(LABELS):
        for seed in range(start_seed + index * 1000, start_seed + index * 1000 + per_class):
            yield label, features(episode(label, seed, TIMESTAMP, noisy=True))


def fit(rows):
    counts = Counter()
    totals = {label: Counter() for label in LABELS}
    for label, row in rows:
        counts[label] += 1
        totals[label].update(key for key, active in row.items() if active)
    return {"algorithm": "Bernoulli Naive Bayes", "version": 1,
            "priors": {label: (count + 1) / (sum(counts.values()) + len(LABELS)) for label, count in counts.items()},
            "probabilities": {label: {key: (tallies[key] + 1) / (counts[label] + 2) for key in SIGNALS}
                              for label, tallies in totals.items()}}


def predict(observed, model):
    if sum(observed.values()) < 2:
        return {"label": None, "score": None, "signals": [], "reason": "Too few active signals to classify the incident."}
    contributions = {
        label: {key: math.log(probability if active else 1 - probability)
                for key, active in observed.items() if (probability := probabilities.get(key)) is not None}
        for label, probabilities in model["probabilities"].items()
    }
    scores = {label: math.log(model["priors"][label]) + sum(values.values())
              for label, values in contributions.items()}
    top, runner_up, *_ = sorted(scores, key=scores.get, reverse=True)
    score = 1 / sum(math.exp(other - scores[top]) for other in scores.values())
    drivers = [key for key, active in observed.items() if active and key in contributions[top]
               and contributions[top][key] > contributions[runner_up][key]]
    drivers.sort(key=lambda key: contributions[top][key] - contributions[runner_up][key], reverse=True)
    accepted = score >= THRESHOLD and bool(drivers)
    return {"label": top if accepted else None, "score": round(score, 4),
            "signals": [{"name": key, "evidence_id": SIGNALS[key][0]} for key in drivers[:4]],
            "reason": None if accepted else "The observed signals did not support a strong root-cause match."}


def evaluate(model, rows):
    expected = {label: Counter() for label in LABELS}
    for label, row in rows:
        decision = predict(row, model)
        expected[label][decision["label"] or "abstained"] += 1
    cases = sum(sum(label.values()) for label in expected.values())
    correct = sum(expected[label][label] for label in LABELS)
    abstained = sum(label["abstained"] for label in expected.values())
    return {"cases": cases, "correct": correct, "abstained": abstained,
            "accuracy": round(correct / cases, 4), "confusion": expected}


def train():
    model = fit(training_rows(100, 200))
    model["training_cases"] = len(LABELS) * 200
    model["threshold"] = THRESHOLD
    model["validation"] = evaluate(model, training_rows(10_000, 60))
    ARTIFACT.write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
    return model


@lru_cache(maxsize=1)
def load_model():
    return json.loads(ARTIFACT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    print(json.dumps(train()["validation"], indent=2))
