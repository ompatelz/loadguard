"""Carrier crash-risk estimate: feature building and inference."""

import json
from functools import lru_cache
from pathlib import Path

import lightgbm as lgb
import numpy as np

MODEL_DIR = Path(__file__).parent / "model"
FEATURES = {
    "inspections": "roadside inspections",
    "states": "states inspected in",
    "violations_per_inspection": "violations per inspection",
    "oos_per_inspection": "out-of-service orders per inspection",
    "driver_oos_per_inspection": "driver out-of-service rate",
    "vehicle_oos_per_inspection": "vehicle out-of-service rate",
    "prior_crashes": "prior reported crashes",
    "prior_fatalities": "prior crash fatalities",
    "prior_injuries": "prior crash injuries",
}


def feature_row(raw: dict) -> list[float]:
    """Turn raw counts into the model's feature vector (same code for training and serving)."""
    n = raw["inspections"]
    per = lambda key: raw[key] / n if n else 0.0  # noqa: E731
    return [
        n,
        raw["states"],
        per("violations"),
        per("oos"),
        per("driver_oos"),
        per("vehicle_oos"),
        raw["prior_crashes"],
        raw["prior_fatalities"],
        raw["prior_injuries"],
    ]


@lru_cache
def _load() -> tuple[lgb.Booster, dict]:
    booster = lgb.Booster(model_file=str(MODEL_DIR / "model.txt"))
    return booster, json.loads((MODEL_DIR / "metrics.json").read_text())


def metrics() -> dict:
    return _load()[1]


# The highest in the 48,577-carrier sample was 43 violations per inspection.
MAX_VIOLATIONS_PER_INSPECTION = 100


def impossible(raw: dict) -> str | None:
    """Why these counts cannot describe one carrier, or None. The data never breaks these."""
    n = raw["inspections"]
    if raw["states"] > n:
        return "Each state needs at least one inspection: states cannot exceed inspections."
    if raw["violations"] > n * MAX_VIOLATIONS_PER_INSPECTION:
        return (
            f"Over {MAX_VIOLATIONS_PER_INSPECTION} violations per inspection is far outside "
            "the data. Check the counts."
        )
    if raw["oos"] > raw["violations"]:
        return "Out-of-service orders are violations, so they cannot exceed violations."
    if raw["driver_oos"] + raw["vehicle_oos"] > raw["oos"]:
        return "Driver plus vehicle out-of-service orders cannot exceed all out-of-service orders."
    if not raw["prior_crashes"] and (raw["prior_fatalities"] or raw["prior_injuries"]):
        return "Crash fatalities or injuries need at least one prior crash."
    return None


def score(raw: dict) -> dict:
    if not raw["inspections"]:
        # Every carrier in training had at least one inspection.
        return {
            "probability": None,
            "message": "No estimate: the model has never seen a carrier with no inspections.",
        }
    booster, meta = _load()
    row = np.array([feature_row(raw)], dtype=float)
    probability = float(booster.predict(row)[0])
    base = meta["test_positive_rate"]
    # LightGBM's built-in SHAP values, in log-odds; the last column is the intercept.
    contrib = booster.predict(row, pred_contrib=True)[0][:-1]
    drivers = sorted(zip(FEATURES.values(), contrib, strict=True), key=lambda p: -abs(p[1]))[:3]
    return {
        "probability": round(probability, 4),
        "sample_average": base,
        "drivers": [
            {"factor": name, "effect": "raises" if value > 0 else "lowers"}
            for name, value in drivers
        ],
        "disclaimer": "Not a safety rating and not a judgement of any business. A low number "
        "does not show a carrier is safe, and a high one does not show it is unsafe: the number "
        "mostly reflects how much the trucks are on the road. Do not approve or reject a carrier "
        "on it.",
    }
