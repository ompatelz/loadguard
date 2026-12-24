# LoadGuard

**Turns a messy freight broker email into a checked load card, then estimates a carrier's crash risk
from public FMCSA data.**

![Demo: email to load card, carrier risk and review queue](docs/demo.gif)

[Watch the MP4](docs/demo.mp4) (63 s, synthetic emails and invented carriers)

[![CI](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml/badge.svg)](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

## Key results

- **Carrier risk:** ROC AUC 0.771 on 9,716 held-out carriers, against 0.766 for a two-feature logistic
  regression. The model is barely better than that baseline.
- **Email extraction:** 102/105 fields on 15 synthetic emails, after fixing bugs those emails exposed
  (97/105 on the first run).

## What it does

Freight brokers get loads as messy emails, then have to decide which carrier to hand them to.

1. **Email to load card.** Origin, destination, dates, equipment, weight and rate, with missing or
   conflicting values flagged, a reply drafted, and a review queue.
2. **Carrier check.** An estimate of the chance a carrier has at least one reported crash in the
   next 12 months, trained on public US FMCSA data.

![Screenshot with synthetic demo data](docs/screenshot.png)

## Architecture

```mermaid
flowchart LR
  UI[Static HTML/JS] --> API[FastAPI]
  API --> EX[Rules extractor]
  EX -. only if GROQ_API_KEY is set .-> LLM[Groq LLM fills gaps]
  API --> RISK[LightGBM model in process]
  API --> Q[(SQLite review queue)]
  FMCSA[data.transportation.gov] --> FETCH[fetch_data.py] --> TRAIN[train.py] --> RISK
```

## Quickstart

Needs [uv](https://docs.astral.sh/uv/). The trained model is committed, so no data download is needed
to run the app.

```bash
uv sync
uv run uvicorn loadguard.api:app --reload    # http://localhost:8000
uv run pytest
```

With Docker: `docker build -t loadguard . && docker run -p 8000:8000 loadguard`.
`render.yaml` describes a Render free-plan service. It has not been deployed.

### Retraining

```bash
python scripts/fetch_data.py                      # sampled aggregates into data/ (git-ignored)
uv run --group train python -m loadguard.train    # writes the model and metrics.json
```

Anonymous calls to the data portal are rate limited (the script backs off and retries). The
inspection file only holds about three years, so a later retrain needs newer date windows in
`fetch_data.py` and `train.py`. A fresh pull can also differ slightly as FMCSA adds late reports.

### API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/extract` | `{"text": ...}` to load card, flags and reply |
| POST | `/api/risk` | carrier counts to probability, band and top factors |
| POST / GET | `/api/queue` | add an email to the review queue / list it |
| POST | `/api/queue/{id}` | approve or reject |
| GET | `/api/model` | the measured metrics |

Interactive docs are at `/docs`.

## Carrier risk model: measured results

**Question:** given what was on record before 1 July 2025, does a carrier have at least one reported
crash between 1 July 2025 and 30 June 2026?

- **Cohort:** a roughly 1-in-10 sample (by DOT number) of carriers with at least one roadside
  inspection between 23 December 2023 and 30 June 2025: 48,577 carriers.
- **Features:** counts and rates from those inspections, plus crashes, injuries and fatalities
  reported from July 2022 to June 2025. Nothing from the label window.
- **Split:** 29,145 train, 9,716 validation, 9,716 test (by carrier, stratified). 11.1% of test
  carriers had a crash.

| Held-out test set | ROC AUC | PR AUC | Brier (lower is better) | Precision in top 10% |
| --- | --- | --- | --- | --- |
| Always predict the average | 0.500 | 0.111 | 0.0986 | 11.0% |
| Logistic: inspection count only | 0.749 | 0.375 | 0.0835 | 42.8% |
| Logistic: inspections + prior crashes | 0.766 | 0.428 | 0.0800 | 45.4% |
| **LightGBM, 9 features (shipped)** | **0.771** | **0.438** | **0.0794** | **46.2%** |

**The honest reading:** the model is barely better than the two-feature logistic regression. The
ROC AUC gain is about 0.005 (bootstrap 95% interval 0.0003 to 0.0096). Most of the usable signal is
how often a truck is seen on the road and whether it has crashed before. Predicted probabilities do
track observed rates across deciles (see `calibration_by_decile` in
[`metrics.json`](src/loadguard/model/metrics.json)).

## Email extraction: what was measured

On 15 **synthetic** emails (105 fields) in [`tests/eval_emails.json`](tests/eval_emails.json),
written by the same author as the rules:

- First run, rules not yet adjusted to these emails: **97/105 fields correct (92%)**. Recorded during
  development; the pre-fix rules are not in the git history, so this cannot be reproduced.
- After fixing bugs that run exposed: 102/105 (97%), reproduced by the test suite
  (`uv run pytest -s`). This is no longer a held-out number.

Treat both as optimistic. Real broker email is messier than anything here.

## Data source and terms

FMCSA datasets on [data.transportation.gov](https://data.transportation.gov):
[Vehicle Inspection File](https://data.transportation.gov/d/fx4q-ay7w) and
[Crash File](https://data.transportation.gov/d/aayw-vxb3).

The dataset metadata marks them `Rights: public` but names **no explicit licence**, so reuse terms
are not confirmed here. No raw data is committed: the repo holds the fetch script, the trained model
and aggregate metrics. The script requests only DOT numbers and counts, never names or contacts.

## Ethics

- No real carrier names, DOT/MC numbers, addresses or contacts appear in the repo or the demo. The
  demo carriers are invented.
- A score is a statistical estimate, not a judgement of a business. It does not know who was at
  fault in a crash, and it should not be the only reason to refuse a carrier.

## Limitations

- **Mostly exposure.** Fleets that are inspected more are on the road more and crash more. The model
  does not measure how safely a carrier drives per mile.
- **No fleet size or company age.** The
  [Company Census File](https://data.transportation.gov/d/az4n-8mr2) is not used: the portal
  throttled the pull during this build. Its fleet size is also a current snapshot, which would leak
  information from after the cut-off.
- Only carriers with at least one inspection in the feature window are covered.
- One time split: the test set is different carriers in the same label period, not a later period.
- Crash reports can arrive late, so the most recent months may be undercounted.
- The risk form takes counts typed by hand; there is no lookup by DOT number, on purpose.
- Extraction handles one load per email, US/Canadian `City, ST` places, English, and US date order.
  The year of a date without one is guessed. Unlabelled places are assigned by order.
- The LLM path is tested only with a stubbed response, never against the real Groq API. Turning it
  on sends the email text to Groq.
- The review queue has no login. A browser cookie keeps visitors from seeing or changing each other's
  entries, which is not authentication. The newest 200 entries are kept across all visitors, and the
  queue is lost on a free host restart. There is no rate limiting.

## License

MIT for the code. See [LICENSE](LICENSE).
