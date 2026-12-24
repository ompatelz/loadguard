"""Fetch a ~1-in-10 carrier sample from data.transportation.gov as server-side aggregates.

Only DOT numbers and counts are saved (no names, addresses or contacts), into the
git-ignored data/ directory. Standard library only.

Windows: features 2023-12-23..2025-06-30, label 2025-07-01..2026-06-30.
The inspection dataset is a rolling ~3-year file, so a later run needs newer windows.
"""

import csv
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://data.transportation.gov/resource/"
INSPECTIONS, CRASHES = "fx4q-ay7w", "aayw-vxb3"
SAMPLE = "% 10 = 7"
FEATURES = ("20231223", "20250630")
LABEL = ("20250701", "20260630")
PRIOR_CRASH = ("20220701", "20250630")
PAGE = 50000
OUT = Path(__file__).resolve().parents[1] / "data"


def get_json(url, tries=10):
    """Anonymous Socrata calls are throttled, so back off on 429/5xx."""
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=300) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if attempt == tries - 1 or (exc.code != 429 and exc.code < 500):
                raise
            time.sleep(min(30 * (attempt + 1), 180))


def query(dataset, **params):
    encoded = urllib.parse.urlencode({f"${k}": v for k, v in params.items()})
    return get_json(f"{BASE}{dataset}.json?{encoded}")


def save(name, rows):
    keys = sorted({k for r in rows for k in r})
    with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, keys)
        writer.writeheader()
        writer.writerows(rows)


def fetch(dataset, name, **params):
    rows = []
    while True:
        page = query(dataset, **params, limit=PAGE, offset=len(rows))
        rows += page
        print(f"{name}: {len(rows)} rows", flush=True)
        if len(page) < PAGE:
            save(name, rows)
            return rows


def between(col, window):
    return f"{col} between '{window[0]}' and '{window[1]}'"


def main():
    OUT.mkdir(exist_ok=True)
    fetch(
        INSPECTIONS,
        "inspections",
        select="dot_number,count(*) as n_insp,sum(viol_total::number) as viol,"
        "sum(oos_total::number) as oos,sum(driver_oos_total::number) as driver_oos,"
        "sum(vehicle_oos_total::number) as vehicle_oos,count(distinct report_state) as states",
        where=f"{between('insp_date', FEATURES)} AND dot_number {SAMPLE}",
        group="dot_number",
        order="dot_number",
    )
    crash_sample = f"dot_number::number {SAMPLE}"
    fetch(
        CRASHES,
        "crashes_prior",
        select="dot_number,count(*) as crashes,sum(fatalities::number) as fatalities,"
        "sum(injuries::number) as injuries",
        where=f"{between('report_date', PRIOR_CRASH)} AND {crash_sample}",
        group="dot_number",
        order="dot_number",
    )
    fetch(
        CRASHES,
        "crashes_label",
        select="dot_number,count(*) as crashes",
        where=f"{between('report_date', LABEL)} AND {crash_sample}",
        group="dot_number",
        order="dot_number",
    )


if __name__ == "__main__":
    main()
