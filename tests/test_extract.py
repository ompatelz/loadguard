import json
import time
from datetime import date
from pathlib import Path

import pytest

from loadguard import extract

TODAY = date(2026, 12, 24)
EVAL = json.loads((Path(__file__).parent / "eval_emails.json").read_text())


def score_eval() -> tuple[int, int]:
    correct = total = 0
    for case in EVAL:
        fields = extract.build_card(case["text"], TODAY)["fields"]
        if fields["rate"]:
            fields["rate"] = fields["rate"]["amount"]
        for name, gold in zip(extract.FIELDS, case["gold"], strict=True):
            correct += fields[name] == gold
            total += 1
    return correct, total


def card(text):
    return extract.build_card(text, TODAY)


def kinds(result):
    return {(f["field"], f["kind"]) for f in result["flags"]}


def test_clean_email():
    result = card(EVAL[0]["text"])
    assert result["fields"]["origin"] == "Dallas, TX"
    assert result["fields"]["destination"] == "Atlanta, GA"
    assert result["fields"]["rate"] == {"amount": 2450.0, "type": "flat"}
    assert result["flags"] == []
    assert "rate confirmation" in result["reply"]


def test_missing_and_conflicting_are_flagged_and_asked_about():
    result = card("Dallas, TX to Reno, NV. 42,000 lbs. Sheet says 44,000 lbs.")
    assert ("weight_lbs", "conflict") in kinds(result)
    assert ("rate", "missing") in kinds(result)
    assert "No rate found." in result["reply"]


def test_delivery_before_pickup():
    result = card("Pickup: Dallas, TX 1/9\nDelivery: Reno, NV 1/7")
    assert ("delivery_date", "conflict") in kinds(result)


def test_junk_input_does_not_crash():
    for text in ["", "99/99 $ lbs ,,, to from", "A" * 10_000, "Feb 30 pickup"]:
        assert card(text)["fields"]["origin"] is None


def test_llm_only_fills_gaps_and_never_sets_rate(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-value")
    monkeypatch.setattr(
        extract,
        "llm_extract",
        lambda _: {"origin": "Waco, TX", "destination": "Elko, NV", "rate": 9999},
    )
    result = card("Pickup: Dallas, TX")
    assert result["fields"]["origin"] == "Dallas, TX"
    assert result["fields"]["destination"] == "Elko, NV"
    assert result["fields"]["rate"] is None
    assert ("destination", "check") in kinds(result)


def test_llm_failure_falls_back_to_rules(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-value")

    def boom(_):
        raise OSError("offline")

    monkeypatch.setattr(extract, "llm_extract", boom)
    assert card(EVAL[0]["text"])["fields"]["origin"] == "Dallas, TX"


def test_styles_learned_from_the_development_set():
    lane = card("dayton oh to erie pa tue p/u thu del 25k")["fields"]
    assert (lane["origin"], lane["destination"]) == ("Dayton, OH", "Erie, PA")
    assert (lane["pickup_date"], lane["delivery_date"]) == ("2026-12-29", "2026-12-31")
    assert lane["weight_lbs"] == 25000
    spelled = card("Akron, Ohio to Buffalo, New York on 30 Dec. CAD 1,500, 1,000 kg")
    assert spelled["fields"]["origin"] == "Akron, OH"
    assert spelled["fields"]["weight_lbs"] == 2205
    assert ("rate", "check") in kinds(spelled)


def test_ordinary_words_are_not_places_dates_or_weights():
    fields = card("let me know if ok to send me the rate. 2 step decks, $2k")["fields"]
    assert fields["origin"] is None and fields["pickup_date"] is None
    assert fields["weight_lbs"] is None


def test_sheet_numbers_and_mileage_are_not_dates_or_weights():
    fields = card("Dallas, TX to Reno, NV. The 2nd sheet is wrong. 12k miles on the truck")[
        "fields"
    ]
    assert fields["pickup_date"] is None and fields["weight_lbs"] is None
    assert card("ship on the 30th")["fields"]["pickup_date"] == "2026-12-30"


def test_long_conflict_lists_are_truncated():
    flags = card(" ".join(f"${n}" for n in range(100, 1000)))["flags"]
    assert max(len(f["message"]) for f in flags) < 200


def test_eval_set_accuracy_does_not_regress(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    correct, total = score_eval()
    print(f"eval: {correct}/{total}")
    assert correct / total >= 0.8


def test_pathological_text_is_fast():
    start = time.perf_counter()
    card("A." * 5000)
    assert time.perf_counter() - start < 1.5


def test_shorthand_cues_are_not_part_of_the_city():
    fields = card("PU Dallas, TX 1/6\nDEL Del Rio, TX 1/8")["fields"]
    assert (fields["origin"], fields["destination"]) == ("Dallas, TX", "Del Rio, TX")


def test_hourly_charges_are_not_the_rate():
    result = card("Rate $900. Detention $15/hr after 2 hrs, layover $250 per day")
    assert result["fields"]["rate"] == {"amount": 900.0, "type": "flat"}
    assert ("rate", "conflict") not in kinds(result)


def test_a_sentence_end_is_not_part_of_the_city():
    fields = card("Pickup Monday, deliver Wednesday.\nSt. Louis, MO to Ft. Worth, TX")["fields"]
    assert (fields["origin"], fields["destination"]) == ("St. Louis, MO", "Ft. Worth, TX")
    assert (fields["pickup_date"], fields["delivery_date"]) == ("2026-12-28", "2026-12-30")
    assert card("Thanks Bob. Reno, NV to Elko, NV")["fields"]["origin"] == "Reno, NV"


def test_a_pickup_day_after_the_lane_is_not_the_delivery_day():
    fields = card("pu chicago il to dallas tx thursday, deliver saturday")["fields"]
    assert (fields["pickup_date"], fields["delivery_date"]) == ("2026-12-31", "2027-01-02")


def test_lookalike_letters_do_not_crash():
    result = card("Akron, ohıo to Reno, NV ſunday")
    assert result["fields"]["pickup_date"] is None


def test_reference_numbers_and_sizes_are_not_dates():
    assert card("Load #12/26, tarps 4/8 ft")["fields"]["pickup_date"] is None


def dates(text):
    fields = card(text)["fields"]
    return fields["pickup_date"], fields["delivery_date"]


def test_a_dashed_pair_after_a_lane_is_pickup_then_delivery():
    both = ("2026-12-28", "2026-12-29")
    assert dates("Dallas, TX to Reno, NV 12/28 - 12/29") == both
    assert dates("Dallas, TX - Reno, NV\n12/28-12/29") == both
    # A labelled pair is a window for that one stop, not two stops.
    assert dates("Dallas, TX to Reno, NV, pickup 12/28 - 12/29") == ("2026-12-28", None)
    assert dates("PU Dallas, TX\nDEL Reno, NV 12/28 - 12/29") == (None, "2026-12-28")
    assert dates("12/28 - 12/29")[1] is None  # no lane: too little to go on


def test_a_date_line_belongs_to_the_stop_above_it():
    text = "PU: Dallas, TX\nDate: 12/26\nDEL: Reno, NV\nDate: 12/28"
    assert dates(text) == ("2026-12-26", "2026-12-28")
    assert dates("Date: 12/22\nPU Dallas, TX 12/26") == ("2026-12-26", None)
    assert dates("PU: Dallas, TX\nDEL: Reno, NV\nDate: 12/26") == ("2026-12-26", None)
    assert dates("Dallas, TX to Reno, NV\nDate: 12/26")[0] == "2026-12-26"


def test_an_absurd_metric_weight_is_dropped_not_a_crash():
    assert card("9" * 400 + " kg")["fields"]["weight_lbs"] is None


def test_accented_city_names():
    for city in ("Montréal", "Montre\u0301al"):
        text = f"PU: {city}, QC\nDEL: Trois-Rivières, Québec"
        fields = extract.build_card(text)["fields"]
        assert (fields["origin"], fields["destination"]) == ("Montréal, QC", "Trois-Rivières, QC")


@pytest.mark.parametrize(
    "text",
    [
        "Hi, our invoice #4521 for $2,300 is overdue. Please pay.\nSara, Austin, TX",
        "Invoice dated 12/1 for $2,300 is overdue.\nSara, Austin, TX",
        "Lunch tomorrow?",
    ],
)
def test_an_ordinary_email_is_not_a_load(text):
    result = card(text)
    assert result["is_load"] is False and result["reply"] == ""
    assert set(result["fields"].values()) == {None}
    assert kinds(result) == {("email", "not_load")}


@pytest.mark.parametrize(
    "text",
    [
        "Got a load out of Dallas, TX, what is your rate?",
        "PU Boise, ID 1/9",
        "need a reefer monday",
        "Dallas, TX to Reno, NV?",
        "42,000 lbs, can you take it?",
    ],
)
def test_an_incomplete_load_email_is_still_a_load(text):
    assert card(text)["is_load"] is True


def test_conflicting_rates_are_shown_and_neither_is_picked():
    result = card("Can't do $3000. We can do $2,650 for Dallas, TX to Reno, NV")
    assert result["fields"]["rate"] is None
    message = next(f["message"] for f in result["flags"] if f["field"] == "rate")
    assert "$3,000.00" in message and "$2,650.00" in message
    assert ("rate", "conflict") in kinds(result) and "- Rate: TBD" in result["reply"]


@pytest.mark.parametrize(
    "text",
    [
        "| Origin | Destination | Pickup | Equipment | Weight | Rate ($) |\n"
        "|---|---|---|---|---|---|\n| Dallas, TX | Reno, NV | 1/6 | V | 40000 | 2400 |",
        "From | To | PU Date | Trailer | Wt | Pay\n"
        "Dallas, TX | Reno, NV | 1/6 | Van | 40,000 | $2,400",
    ],
)
def test_a_pipe_table_keeps_equipment_weight_and_rate(text):
    fields = card(text)["fields"]
    assert (fields["origin"], fields["destination"]) == ("Dallas, TX", "Reno, NV")
    assert (fields["pickup_date"], fields["equipment"]) == ("2027-01-06", "Dry van")
    assert (fields["weight_lbs"], fields["rate"]["amount"]) == (40000, 2400.0)


def test_a_headerless_pipe_row_reads_the_truck_code():
    fields = card("| Dallas, TX | Reno, NV | 1/6 | R | $2,400 |")["fields"]
    assert (fields["equipment"], fields["rate"]["amount"]) == ("Reefer", 2400.0)
