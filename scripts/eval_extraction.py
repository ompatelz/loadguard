"""Score the rules extractor on the synthetic email sets and write the numbers the app serves.

Only totals are printed and stored for the held-out set, so it cannot quietly become a tuning set.
Pass --failures to list misses on the development set.
"""

import json
import sys
from datetime import date
from pathlib import Path

from loadguard.extract import FIELDS, choose, extract_rules

ROOT = Path(__file__).parent.parent
OUT = ROOT / "src/loadguard/model/extraction_metrics.json"
TODAY = date(2026, 12, 24)  # the date the gold labels assume
SETS = {"development": "eval_emails.json", "held_out": "heldout_emails.json"}


def evaluate(name: str, failures: bool = False) -> dict:
    cases = json.loads((ROOT / "tests" / SETS[name]).read_text(encoding="utf-8"))
    correct = whole = wrong = missed = 0
    for i, case in enumerate(cases):
        found = extract_rules(case["text"], TODAY)
        chosen = choose(found, case["text"]) or {}  # exactly what the app would show
        fields = [chosen.get(f) for f in FIELDS]
        fields[-1] = fields[-1] and fields[-1]["amount"]
        misses = [
            (f, got, gold)
            for f, got, gold in zip(FIELDS, fields, case["gold"], strict=True)
            if got != gold
        ]
        correct += len(FIELDS) - len(misses)
        whole += not misses
        wrong += sum(got is not None for _, got, _ in misses)
        missed += sum(got is None for _, got, _ in misses)
        if failures and name == "development" and misses:
            print(i, misses)
    return {
        "emails": len(cases),
        "fields": len(cases) * len(FIELDS),
        "correct": correct,
        "wrong_value": wrong,
        "not_found": missed,
        "emails_fully_correct": whole,
    }


if __name__ == "__main__":
    results = {name: evaluate(name, "--failures" in sys.argv) for name in SETS}
    OUT.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(results, indent=2))
