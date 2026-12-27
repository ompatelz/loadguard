# LoadGuard

**Turn a stack of broker load emails into one CSV, with missing or conflicting details marked for a
person to check. Plus a single-email load ticket and a carrier crash-risk estimate.**

### [Open the live demo](https://ompatelz.github.io/loadguard/)

**Emails to CSV:** upload saved `.eml` or `.txt` files, or paste several emails with a `---` line
between them, then download one row per email. The columns are generic (`source`, the seven fields,
`rate_type`, `to_check`); matching them to a particular TMS import is not done here. Outlook `.msg`
files and attachments are not read.

**Paste your own broker email:** the project's `extract.py` reads it in your browser (Python via
Pyodide) and the text is not sent anywhere. The sample tickets, the three-email sample CSV and the
risk scores are recorded from the real app; carriers are invented. Scoring your own carrier needs the
app running
([Quickstart](#quickstart)).

![LoadGuard reading a synthetic broker email into a load ticket](docs/screenshot.png)

## Key results

- **Carrier risk:** ROC AUC 0.771 on 9,716 held-out carriers, against 0.766 for a two-feature logistic
  regression. The model is barely better than that baseline.
- **Email extraction:** 121/140 fields on 20 held-out **synthetic** emails, but only 10 of the 20 come out
  fully right. A person still has to check every ticket.

[72-second video walkthrough](docs/demo.mp4)

[![CI](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml/badge.svg)](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

## What it does

Freight brokers get loads as messy emails, then have to decide which carrier to hand them to.

1. **Email to load card.** Origin, destination, dates, equipment, weight and rate, with missing or
   conflicting values flagged, a reply drafted, and a review queue.
2. **Carrier check.** An estimate of the chance a carrier has at least one reported crash in the
   next 12 months, trained on public US FMCSA data.

## Architecture

![LoadGuard architecture: the static web page calls FastAPI, which uses a rules extractor, a LightGBM risk model and a SQLite review queue. A Groq language model fills gaps only if GROQ_API_KEY is set. Offline, fetch_data.py pulls FMCSA data and train.py builds the model.](docs/architecture.svg)

## Quickstart

Needs [uv](https://docs.astral.sh/uv/). The trained model is committed, so no data download is needed
to run the app.

```bash
uv sync
uv run uvicorn loadguard.api:app --reload    # http://localhost:8000
uv run pytest
```

`uv sync` downloads Python 3.12 or newer if you do not have it. On macOS, LightGBM also needs
`brew install libomp`.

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
| POST | `/api/batch` | `{"pasted": ..., "files": [{"name", "text"}]}` to rows and CSV |
| POST | `/api/risk` | carrier counts to probability, band and top factors |
| POST / GET | `/api/queue` | add an email to the review queue / list it |
| POST | `/api/queue/{id}` | approve or reject |
| GET | `/api/model` | the measured metrics |

The OpenAPI schema is at `/openapi.json`. The interactive docs pages are turned off because they load
scripts from a CDN.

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

Two sets of **synthetic** emails, seven fields each. A field counts as right only if it matches
exactly, including "absent" when the email does not say.

| Set | Fields right | Wrong value | Not found | Emails fully right |
| --- | --- | --- | --- | --- |
| Development | 169/175 | 1 | 5 | 22/25 |
| Held-out | 121/140 | 4 | 15 | 10/20 |

- [Development set](tests/eval_emails.json): the rules were fixed against these, so this score says
  little about new email.
- [Held-out set](tests/heldout_emails.json): committed, and scored at **109/140** (5/20 emails fully
  right), before the rules were changed. Its per-email results were never printed or used. The total
  was printed on each scoring run.
- One later rule change first lowered that total. The rule (which "Date:" lines belong to a delivery)
  was rethought and narrowed because of it, so the total has had that much influence on the rules.
- **The held-out score is still optimistic.** The same author wrote the rules and both sets, and had
  read the rules before writing the held-out emails and knew those emails while adding development
  emails in similar styles. It measures new wording more than new styles.
- Wrong values went from 3 to 4 on the held-out set while missed fields went from 28 to 14. A wrong
  value is worse than a missing one, because only missing and conflicting fields are flagged.

Reproduce with `uv run python scripts/eval_extraction.py`. It also writes the numbers the web page
shows, and the tests fail if the page, the README and a fresh run disagree. Real broker email is
messier than anything here.

## Security

The public demo is static files on GitHub Pages: pasted email stays in the browser, and the only
protection GitHub lets the page add is a Content Security Policy `<meta>` tag naming no third party.
The rest of this section is about the app server.

- Every response carries a Content Security Policy that allows only the app's own files, plus
  `nosniff`, frame, referrer, permissions, cross-origin and HSTS headers. No third-party requests.
- Email text is only ever written to the page as text, never as HTML. SQL is parameterised.
- POSTs are limited to 60 a minute per client address, and request bodies to 128 KiB (10,000
  characters of email).
- The review queue keeps 20 entries per visitor and 1,000 in total. A visitor can only list or change
  their own.

**What this does not do.** There is no login: the cookie is not authentication. The rate limit lives
in one process's memory. Behind a reverse proxy all visitors can share one address, and so one limit,
unless uvicorn is told to trust the proxy (`FORWARDED_ALLOW_IPS`). Someone using many addresses and
cookies can still fill the 1,000 slots and push out other visitors' entries.

## Browser check

`scripts/browser_check.py` drives the running app in Microsoft Edge at 1280 and 375 pixels and fails on
console messages, CSP violations, sideways scrolling or [axe-core](https://github.com/dequelabs/axe-core)
violations. With axe-core 4.14.1 it reports none. axe leaves some text over drawings for a person to
judge, and it is no substitute for testing with a screen reader, which has not been done. CI does not
run this check. The top of the script says how to run it.

## Page weight

Measured on one Windows laptop against the local server in Edge, with the link throttled to
1.6 Mbps and 150 ms latency:

| | Before | After |
| --- | --- | --- |
| Transferred on first load (11 requests) | 110 KB | 78 KB |
| Load event, two runs | 1.09 to 1.13 s | 0.95 to 0.98 s |

The change is gzip responses and smaller font subsets. Server start time did not improve: loading
LightGBM lazily only moved the wait to the first risk score, so it was not kept.

## Static demo

The [live demo](https://ompatelz.github.io/loadguard/) is rebuilt on every push by
`scripts/build_demo.py`. There is no server behind it:

- **Recorded:** the sample tickets and the carrier risk scores, produced by calling the real app at
  build time.
- **Live:** the CSV batch, and any email you type, paste or edit, are read by `src/loadguard/extract.py`, copied unchanged
  into the site and run in [Pyodide](https://pyodide.org) 314.0.8. Python is downloaded only when
  you first ask for this. Dates such as "Thursday" are read relative to your own date. The optional
  LLM gap-filler is never used.
- **Privacy:** the Pyodide files are downloaded at build time, checked against pinned SHA-256 hashes
  and served from the demo's own site. The page's Content Security Policy names no third party
  (`'wasm-unsafe-eval'` and `connect-src 'self'` are what Pyodide needs), and the demo code sends no
  request containing your text.
- The review board runs in the browser tab and is cleared on reload.

To build it yourself: `uv run python scripts/build_demo.py` writes `_site/` (needs network access for
Pyodide). Serve that folder over HTTP. `scripts/browser_check.py` also works against it: it reads its
own email, checks that no request leaves the site, then reads another with the network off.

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
- The review queue has no login (see [Security](#security)) and is lost on a free
  host restart.

## License

MIT for the code. See [LICENSE](LICENSE). The bundled Barlow fonts are under the SIL Open Font
License: [OFL.txt](src/loadguard/static/fonts/OFL.txt).
