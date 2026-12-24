"""Build the static GitHub Pages demo into _site/ (or the folder given as the first argument).

Every result in it comes from calling the real app here, at build time. Nothing is typed by hand.
"""

import json
import os
import re
import runpy
import shutil
import sys
from datetime import date
from functools import partial
from pathlib import Path

from fastapi.testclient import TestClient

from loadguard import api
from loadguard.extract import FIELDS

ROOT = Path(__file__).parent.parent
REPO = "https://github.com/ompatelz/loadguard"
# The pages' own files only. connect-src 'none': the demo never sends anything anywhere.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'none'; base-uri 'none'; form-action 'none'"
)


def replace(text: str, old: str, new: str) -> str:
    if old not in text:
        raise SystemExit(f"build_demo: {old!r} is no longer in the page")
    return text.replace(old, new)


def record() -> dict:
    evaluation = runpy.run_path(str(ROOT / "scripts" / "eval_extraction.py"))
    today = evaluation["TODAY"]
    original, groq = api.build_card, os.environ.pop("GROQ_API_KEY", None)
    api.build_card = partial(original, today=today)  # same dates on every build
    try:
        client = TestClient(api.app)

        def post(path, body):
            api._hits.clear()  # the build is not a visitor to rate limit
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()

        def sample(label, text, gold=None):
            card = post("/api/extract", {"text": text})
            note, wrong = "Written for this demo; it is not in the scored sets.", False
            if gold:
                got = [card["fields"][f] for f in FIELDS]
                got[-1] = got[-1] and got[-1]["amount"]
                misses = [(f, h, w) for f, h, w in zip(FIELDS, got, gold, strict=True) if h != w]
                wrong = any(have is not None for _, have, _ in misses)
                listed = "; ".join(
                    f"{f.replace('_lbs', '').replace('_', ' ')} should be "
                    f"{'empty' if want is None else want}"
                    for f, _, want in misses
                )
                note = f"Checked against the answer key: {7 - len(misses)} of 7 fields right"
                note += f" ({listed})." if misses else "."
            return {"label": label, "text": text, "note": note, "wrong": wrong, "card": card}

        js = (api.STATIC / "app.js").read_text(encoding="utf-8")
        samples = [sample("Messy forward: conflicting weight, no rate",
                          re.search(r"const SAMPLE = `([^`]*)`", js)[1])]  # fmt: skip
        # Development emails only: the held-out set's per-email results stay unpublished.
        cases = json.loads((ROOT / "tests" / "eval_emails.json").read_text(encoding="utf-8"))
        wanted = {
            "A clean one": lambda s: "7 of 7" in s["note"],
            "One the rules get wrong": lambda s: s["wrong"],
        }
        for label, matches in wanted.items():
            tried = (sample(label, c["text"], c["gold"]) for c in cases)
            samples.append(next(s for s in tried if matches(s)))

        carriers = client.get("/api/carriers").json()
        return {
            "samples": samples,
            "carriers": carriers,
            "risk": [{"input": c, "result": post("/api/risk", c)} for c in carriers.values()],
            "model": client.get("/api/model").json(),
            "read_as": today.isoformat(),
            "built": date.today().isoformat(),
        }
    finally:
        api.build_card = original
        if groq is not None:
            os.environ["GROQ_API_KEY"] = groq


def build(out: Path) -> None:
    data = record()
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(api.STATIC, out)

    def write(name, text):
        (out / name).write_text(text, encoding="utf-8", newline="\n")

    page = (api.STATIC / "index.html").read_text(encoding="utf-8")
    page = replace(page, '"/static/', '"')
    page = replace(
        page,
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{CSP}">',
    )
    page = replace(
        page,
        "<body>",
        f'<body>\n<p class="demo-banner"><strong>Static demo.</strong> Results were recorded from '
        f"the real app on {data['built']}, reading emails as if today were {data['read_as']}. "
        f'<a href="{REPO}">Code and how to run it</a></p>',
    )
    page = replace(
        page,
        '<script src="app.js" defer></script>',
        '<script src="demo.js" defer></script>\n<script src="app.js" defer></script>',
    )
    write("index.html", page)
    demo_css = (ROOT / "demo" / "demo.css").read_text(encoding="utf-8")
    write("app.css", (api.STATIC / "app.css").read_text(encoding="utf-8") + demo_css)
    script = (ROOT / "demo" / "demo.js").read_text(encoding="utf-8")
    write("demo.js", f"const RECORDED = {json.dumps(data, separators=(',', ':'))};\n{script}")


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"
    build(out)
    print(f"Built {out}")
