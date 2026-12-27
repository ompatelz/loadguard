# LoadGuard

**Turn a stack of broker load emails into one CSV, with missing or conflicting details marked for a
person to check.** It also drafts a reply per load and shows a carrier crash-risk estimate.

### [Open the live demo](https://ompatelz.github.io/loadguard/)

![LoadGuard reading a synthetic broker email into a load ticket](docs/screenshot.png)

[48-second video](docs/demo.mp4)

[![CI](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml/badge.svg)](https://github.com/ompatelz/loadguard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Upload saved `.eml` or `.txt` files, or paste several emails with a `---` line between them. Each
becomes a row: origin, destination, dates, equipment, weight and rate, plus what to check. In the
demo your own email is read in your browser and is not sent anywhere; the samples are recorded from
the real app. Outlook `.msg` files and attachments are not read.

## Results

| What was measured | Result |
| --- | --- |
| Email fields right, 20 held-out synthetic emails | 121/140 (10/20 emails fully right) |
| Email fields right, 25 synthetic emails the rules were tuned on | 169/175 |
| Carrier crash risk, ROC AUC on 9,716 held-out carriers | 0.771 (two-feature logistic regression: 0.766) |

How these were measured: [docs/METHODS.md](docs/METHODS.md).

## Three limits

1. **Not tested on real broker email.** All emails are synthetic and one author wrote both the rules
   and the test sets, so the score is optimistic. Check every row: a wrong value may not be flagged.
2. **The carrier number is not a safety rating.** It mostly reflects how often a carrier's trucks are
   on the road, and is barely better than the simple baseline. Do not approve or reject on it.
3. **Not production software.** No login, one load per email, English, US dates, `City, ST` places.

## Run it

Needs [uv](https://docs.astral.sh/uv/). The trained model is committed, so no data download is needed.

```bash
uv sync
uv run uvicorn loadguard.api:app --reload    # http://localhost:8000
uv run pytest
```

`uv sync` downloads Python 3.12 or newer if needed. On macOS, LightGBM also needs
`brew install libomp`. With Docker: `docker build -t loadguard . && docker run -p 8000:8000 loadguard`.

## How this was built

This project was built with heavy AI assistance (Claude Code), as the `Co-Authored-By` trailers in the
commit history show.

## Data and licence

Crash and inspection counts come from FMCSA datasets on
[data.transportation.gov](https://data.transportation.gov):
[Vehicle Inspection File](https://data.transportation.gov/d/fx4q-ay7w) and
[Crash File](https://data.transportation.gov/d/aayw-vxb3). Their metadata says `Rights: public` but
names no explicit licence, so reuse terms are not confirmed. No raw data, carrier names or contacts
are in the repo. Code: MIT, see [LICENSE](LICENSE). Barlow fonts: SIL Open Font License,
[OFL.txt](src/loadguard/static/fonts/OFL.txt).
