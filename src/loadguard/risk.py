"""Carrier crash-risk estimate: feature building and inference."""

import json
import math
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
    "years_registered": "years registered",
}


def feature_row(raw: dict) -> list[float]:
    """Turn raw counts into the model's feature vector (same code for training and serving)."""
    n = raw["inspections"]
    per = lambda key: raw[key] / n if n else 0.0  # noqa: E731
    years = raw.get("years_registered")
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
        math.nan if years is None else years,
    ]


@lru_cache
def _load() -> tuple[lgb.Booster, dict]:
    booster = lgb.Booster(model_file=str(MODEL_DIR / "model.txt"))
    return booster, json.loads((MODEL_DIR / "metrics.json").read_text())


def metrics() -> dict:
    return _load()[1]


def score(raw: dict) -> dict:
    booster, meta = _load()
    row = np.array([feature_row(raw)], dtype=float)
    probability = float(booster.predict(row)[0])
    base = meta["test_positive_rate"]
    # LightGBM's built-in SHAP values, in log-odds; the last column is the intercept.
    contrib = booster.predict(row, pred_contrib=True)[0][:-1]
    drivers = sorted(zip(FEATURES.values(), contrib, strict=True), key=lambda p: -abs(p[1]))[:3]
    band = "higher" if probability >= 2 * base else "lower" if probability < base else "moderate"
    return {
        "probability": round(probability, 4),
        "sample_average": base,
        "band": band,
        "drivers": [
            {"factor": name, "effect": "raises" if value > 0 else "lowers"}
            for name, value in drivers
        ],
        "disclaimer": "Statistical estimate from public FMCSA counts, not a judgement of any "
        "business. Larger, busier fleets have more crashes simply through exposure.",
    }
