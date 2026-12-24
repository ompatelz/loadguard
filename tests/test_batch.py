import csv
import io
from datetime import date

import pytest
from fastapi.testclient import TestClient

from loadguard import api
from loadguard.extract import CSV_COLUMNS, build_batch

TODAY = date(2026, 1, 1)
EML = """From: a@example.com
Date: Mon, 5 Jan 2026 09:00:00 -0500
Subject: Load Dallas, TX to Reno, NV
Content-Type: text/html; charset=utf-8
Content-Transfer-Encoding: quoted-printable

<style>p{}</style><p>pickup tomorrow</p><p>reefer 40,000=C2=A0lbs, rate $2,000</p>
"""


def rows_of(result):
    return list(csv.DictReader(io.StringIO(result["csv"])))


def test_pasted_and_uploaded_emails_become_one_row_each():
    pasted = "PU Boise, ID 1/9\nrate $900\n---\nPU Ames, IA 1/9\n---\n  \n"
    result = build_batch(pasted, [{"name": "load.eml", "text": EML}], TODAY)
    rows = rows_of(result)
    assert list(rows[0]) == list(CSV_COLUMNS)
    assert [r["origin"] for r in rows] == ["Boise, ID", "Ames, IA", "Dallas, TX"]
    eml = rows[2]
    assert eml["pickup_date"] == "2026-01-06"  # "tomorrow" counts from the sent date
    assert eml["delivery_date"] == ""  # the Date header is not a delivery date
    assert (eml["weight_lbs"], eml["rate"], eml["rate_type"]) == ("40000", "2000.0", "flat")
    assert "No rate found." in rows[1]["to_check"]


def test_unreadable_emails_still_get_a_row():
    files = [
        {"name": "empty.eml", "text": "Subject: x\n\n"},
        {"name": "long.txt", "text": "a" * 10_001},
    ]
    assert all(r["to_check"].startswith("NOT READ") for r in build_batch("", files)["rows"])


def test_a_file_name_cannot_become_a_spreadsheet_formula():
    result = build_batch("", [{"name": "=HYPERLINK(1).txt", "text": "hello"}])
    assert rows_of(result)[0]["source"] == "'=HYPERLINK(1).txt"


@pytest.mark.parametrize("pasted", ["", "a\n---\n" * 51])
def test_nothing_or_too_much_is_refused(pasted):
    with pytest.raises(ValueError):
        build_batch(pasted, [])


def test_batch_endpoint():
    api._hits.clear()
    client = TestClient(api.app)
    body = client.post("/api/batch", json={"pasted": "PU Boise, ID 1/9"}).json()
    assert body["rows"][0]["origin"] == "Boise, ID"
    refused = client.post("/api/batch", json={})
    assert refused.status_code == 422 and "Paste" in refused.json()["detail"]
