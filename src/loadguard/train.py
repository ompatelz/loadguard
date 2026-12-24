"""Train the carrier risk model from data/*.csv (see scripts/fetch_data.py).

uv run --group train python -m loadguard.train
"""

import csv
import json
from datetime import date
from pathlib import Path

import lightgbm as lgb
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from loadguard.risk import FEATURES, MODEL_DIR, feature_row

DATA = Path("data")
CUTOFF = date(2025, 7, 1)  # first day of the label window
SEED = 7
PARAMS = dict(
    objective="binary",
    metric="binary_logloss",
    learning_rate=0.02,
    num_leaves=15,
    min_data_in_leaf=200,
    lambda_l2=1.0,
    seed=SEED,
    verbosity=-1,
    deterministic=True,
)


def read(name: str) -> dict[str, dict]:
    with open(DATA / f"{name}.csv", newline="", encoding="utf-8") as fh:
        return {r["dot_number"]: r for r in csv.DictReader(fh)}


def years_registered(add_date: str | None) -> float | None:
    """Census dates look like 19740601 (optionally followed by a time)."""
    try:
        added = date(int(add_date[:4]), int(add_date[4:6]), int(add_date[6:8]))
    except (TypeError, ValueError):
        return None
    return round((CUTOFF - added).days / 365.25, 2) if added < CUTOFF else None


def build_dataset():
    inspections, prior, label = read("inspections"), read("crashes_prior"), read("crashes_label")
    census = read("census") if (DATA / "census.csv").exists() else {}
    rows, y, power_units = [], [], []
    num = lambda r, k: float(r.get(k) or 0)  # noqa: E731
    for dot, insp in sorted(inspections.items()):
        company = census.get(dot, {})
        years = years_registered(company.get("add_date"))
        if company.get("add_date", "") >= CUTOFF.strftime("%Y%m%d"):
            continue  # registered after the cutoff: could not have been scored then
        crash = prior.get(dot, {})
        rows.append(
            feature_row(
                {
                    "inspections": num(insp, "n_insp"),
                    "states": num(insp, "states"),
                    "violations": num(insp, "viol"),
                    "oos": num(insp, "oos"),
                    "driver_oos": num(insp, "driver_oos"),
                    "vehicle_oos": num(insp, "vehicle_oos"),
                    "prior_crashes": num(crash, "crashes"),
                    "prior_fatalities": num(crash, "fatalities"),
                    "prior_injuries": num(crash, "injuries"),
                    "years_registered": years,
                }
            )
        )
        y.append(1 if dot in label else 0)
        power_units.append(num(company, "power_units"))
    return np.array(rows), np.array(y), np.array(power_units)


def evaluate(y, p) -> dict:
    top = np.argsort(-p, kind="stable")[: len(y) // 10]
    return {
        "roc_auc": round(float(roc_auc_score(y, p)), 4),
        "pr_auc": round(float(average_precision_score(y, p)), 4),
        "brier": round(float(brier_score_loss(y, p)), 5),
        "top_decile_precision": round(float(y[top].mean()), 4),
        "top_decile_recall": round(float(y[top].sum() / y.sum()), 4),
    }


def boost(x, y, tr, va):
    train = lgb.Dataset(x[tr], y[tr])
    valid = lgb.Dataset(x[va], y[va], reference=train)
    return lgb.train(
        PARAMS,
        train,
        2000,
        valid_sets=[valid],
        callbacks=[lgb.early_stopping(50, verbose=False)],
    )


def logistic(x, y, tr, te):
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
    model.fit(np.log1p(np.nan_to_num(x[tr])), y[tr])
    return model.predict_proba(np.log1p(np.nan_to_num(x[te])))[:, 1]


def auc_gain_interval(y, p_model, p_base, n=500):
    rng = np.random.default_rng(SEED)
    gains = []
    for _ in range(n):
        i = rng.integers(0, len(y), len(y))
        gains.append(roc_auc_score(y[i], p_model[i]) - roc_auc_score(y[i], p_base[i]))
    return [round(float(q), 4) for q in np.quantile(gains, [0.025, 0.975])]


def main():
    x, y, power_units = build_dataset()
    index = np.arange(len(y))
    rest, te = train_test_split(index, test_size=0.2, random_state=SEED, stratify=y)
    tr, va = train_test_split(rest, test_size=0.25, random_state=SEED, stratify=y[rest])

    model = boost(x, y, tr, va)
    predicted = model.predict(x[te])
    names = list(FEATURES)
    size_cols = [names.index("inspections")]
    history_cols = [names.index("inspections"), names.index("prior_crashes")]
    baselines = {
        "base_rate": np.full(len(te), y[tr].mean()),
        "logistic_inspections_only": logistic(x[:, size_cols], y, tr, te),
        "logistic_inspections_and_prior_crashes": logistic(x[:, history_cols], y, tr, te),
    }
    strongest = baselines["logistic_inspections_and_prior_crashes"]
    with_units = np.column_stack([x, power_units])

    result = {
        "carriers": int(len(y)),
        "train": int(len(tr)),
        "validation": int(len(va)),
        "test": int(len(te)),
        "test_positive_rate": round(float(y[te].mean()), 4),
        "feature_window": "2023-12-23 to 2025-06-30 (prior crashes from 2022-07-01)",
        "label_window": "2025-07-01 to 2026-06-30",
        "trees": model.best_iteration,
        "lightgbm": evaluate(y[te], predicted),
        "baselines": {k: evaluate(y[te], v) for k, v in baselines.items()},
        "auc_gain_over_best_baseline_95ci": auc_gain_interval(y[te], predicted, strongest),
        "ablation_with_current_power_units_not_shipped": evaluate(
            y[te], boost(with_units, y, tr, va).predict(with_units[te])
        ),
    }
    deciles = np.array_split(np.argsort(predicted, kind="stable"), 10)
    result["calibration_by_decile"] = [
        {
            "predicted": round(float(predicted[d].mean()), 4),
            "observed": round(float(y[te][d].mean()), 4),
        }
        for d in deciles
    ]
    MODEL_DIR.mkdir(exist_ok=True)
    model.save_model(str(MODEL_DIR / "model.txt"), num_iteration=model.best_iteration)
    (MODEL_DIR / "metrics.json").write_text(json.dumps(result, indent=2) + "\n", newline="\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
