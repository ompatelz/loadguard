# Methods and details

LoadGuard in detail. The short version is the [README](../README.md).

## Architecture

![LoadGuard architecture: the static web page calls FastAPI, which uses a rules extractor, a LightGBM risk model and a SQLite review queue. A Groq language model fills gaps only if GROQ_API_KEY is set. Offline, fetch_data.py pulls FMCSA data and train.py builds the model.](architecture.svg)

## API

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/extract` | `{"text": ...}` to `is_load`, load card, flags and reply (no fields and no reply if it is not a load) |
| POST | `/api/batch` | `{"pasted": ..., "files": [{"name", "text"}]}` to rows and CSV |
| POST | `/api/risk` | carrier counts to probability and top factors; 422 for impossible counts; no estimate for zero inspections |
| POST / GET | `/api/queue` | add an email to the review queue (422 if not a load) / list it |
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
[`metrics.json`](../src/loadguard/model/metrics.json)).

**What the number is not.** It is not a safety rating. A low number does not show a carrier is safe:
in the form, violations and out-of-service orders can move it very little, or down. It should not be
used to approve or reject a carrier. The form refuses counts that cannot describe one carrier (more
states than inspections, more out-of-service orders than violations, over 100 violations per
inspection, crash injuries with no crash) and gives no estimate for zero inspections, which the model
never saw.

## Retraining

```bash
python scripts/fetch_data.py                      # sampled aggregates into data/ (git-ignored)
uv run --group train python -m loadguard.train    # writes the model and metrics.json
```

Anonymous calls to the data portal are rate limited (the script backs off and retries). The
inspection file only holds about three years, so a later retrain needs newer date windows in
`fetch_data.py` and `train.py`. A fresh pull can also differ slightly as FMCSA adds late reports.

## Email extraction: what was measured

Two sets of **synthetic** emails, seven fields each. A field counts as right only if it matches
exactly, including "absent" when the email does not say.

| Set | Fields right | Wrong value | Not found | Emails fully right |
| --- | --- | --- | --- | --- |
| Development | 169/175 | 1 | 5 | 22/25 |
| Held-out | 121/140 | 4 | 15 | 10/20 |

- [Development set](../tests/eval_emails.json): the rules were fixed against these, so this score says
  little about new email.
- [Held-out set](../tests/heldout_emails.json): committed, and scored at **109/140** (5/20 emails fully
  right), before the rules were changed. Its per-email results were never printed or used. The total
  was printed on each scoring run.
- One later rule change first lowered that total. The rule (which "Date:" lines belong to a delivery)
  was rethought and narrowed because of it, so the total has had that much influence on the rules.
- **The held-out score is still optimistic.** The same author wrote the rules and both sets, and had
  read the rules before writing the held-out emails and knew those emails while adding development
  emails in similar styles. It measures new wording more than new styles.
- When two different rates appear, neither is picked and both are shown. Two held-out emails do this
  where the first amount was the right one, so the rule costs two fields on this set; the total is
  121 with it and 123 without. It is kept because a missing rate is flagged and a wrong one may not
  be read twice.
- A wrong value is worse than a missing one, because only missing and conflicting fields are flagged.

Reproduce with `uv run python scripts/eval_extraction.py`. It also writes the numbers the web page
shows, and the tests fail if the page, the README and a fresh run disagree. Real broker email is
messier than anything here.

## What counts as a load

An email gets fields and a drafted reply only if it has two places, a truck type, a weight, a per-mile
rate, detention/layover/lumper, or a freight word (load, pickup, deliver and so on) with a place or a
date. This is a keyword test: an invoice that says "load" and names a city still passes, and a very
short load email with none of these is refused.

Pipe tables are read when a header row names the columns. In a row with no header, a lone V, R or F
is read as the truck type, but a bare number is not taken as a rate or weight.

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
Pyodide). Serve that folder over HTTP.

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
