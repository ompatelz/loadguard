import json
import time
from datetime import date
from pathlib import Path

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
