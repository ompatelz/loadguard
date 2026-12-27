"""Build the static GitHub Pages demo into _site/ (or the folder given as the first argument).

Recorded results come from calling the real app here, at build time. Nothing is typed by hand.
A visitor's own email is read in their browser by the same extract.py, run in Pyodide, whose files
are downloaded here (checked against pinned hashes) and served from the demo's own site.
"""

import base64
import hashlib
import json
import os
import re
import runpy
import shutil
import sys
import urllib.request
from datetime import date
from functools import partial
from pathlib import Path

from fastapi.testclient import TestClient

from loadguard import api
from loadguard.extract import FIELDS

ROOT = Path(__file__).parent.parent
REPO = "https://github.com/ompatelz/loadguard"
# Own site only. 'wasm-unsafe-eval' and connect-src 'self' are there for Pyodide.
CSP = (
    "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'"
)
PYODIDE = "314.0.8"
PYODIDE_FILES = {  # base64 SHA-256, as listed by data.jsdelivr.com for this version
    "pyodide.mjs": "G7jMFPlAWqp81OAMEu3QqFOd6cwCZhjW7lqWY/Nn3HA=",
    "pyodide.asm.mjs": "IlFLi+aYDiigLIsdY4fOjf5mb8Tt+NVHz/Xc4p/02XI=",
    "pyodide.asm.wasm": "4U1JzsqbSg4nTqkY86iY3i04gLblVzps/hoiZ+zHAyk=",
    "python_stdlib.zip": "K9M5ShRb+75bvJ2darkTaru5hsb+9sFCs6KWIieqXCg=",
    "pyodide-lock.json": "XcL8EZEIvBSMdFfchudnW1yH4cr9QgucNMHq73s2wBA=",
}


def replace(text: str, old: str, new: str) -> str:
    if old not in text:
        raise SystemExit(f"build_demo: {old!r} is no longer in the page")
    return text.replace(old, new)


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def add_pyodide(out: Path, fetch=download) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, expected in PYODIDE_FILES.items():
        data = fetch(f"https://cdn.jsdelivr.net/npm/pyodide@{PYODIDE}/{name}")
        if base64.b64encode(hashlib.sha256(data).digest()).decode() != expected:
            raise SystemExit(f"build_demo: {name} does not match its pinned hash")
        (out / name).write_bytes(data)
    (out / "NOTICE.txt").write_text(
        f"Pyodide {PYODIDE}, unmodified, MPL-2.0: https://github.com/pyodide/pyodide\n",
        encoding="utf-8",
    )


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

        pasted = re.search(r"const BATCH_SAMPLE = `([^`]*)`", js)[1]
        pasted = pasted.replace("${SAMPLE}", samples[0]["text"])
        batch = {"pasted": pasted, "result": post("/api/batch", {"pasted": pasted, "files": []})}

        carriers = client.get("/api/carriers").json()
        return {
            "samples": samples,
            "batch": batch,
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


def build(out: Path, runtime: bool = True) -> None:
    data = record()
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(api.STATIC, out)

    def write(name, text):
        (out / name).write_text(text, encoding="utf-8", newline="\n")

    if runtime:
        add_pyodide(out / "pyodide")
    shutil.copyfile(ROOT / "src" / "loadguard" / "extract.py", out / "extract.py")
    page = (api.STATIC / "index.html").read_text(encoding="utf-8")
    page = replace(page, '"/static/', '"')
    page = replace(
        page,
        '<meta charset="utf-8">',
        f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{CSP}">',
    )
    skip = '<a class="skip" href="#s-batch">Skip to the dispatch desk</a>'
    page = replace(
        page,
        skip,
        f'{skip}\n<aside class="demo-banner" aria-label="About this demo">'
        "<strong>Static demo.</strong> Invented samples; your own text stays in your browser. "
        f'<a href="{REPO}">Code</a></aside>',
    )
    page = replace(
        page,
        "This demo has no login.",
        f"This demo has no login. Sample tickets and risk scores were recorded on {data['built']} "
        f"(samples read as if today were {data['read_as']}).",
    )
    page = replace(
        page,
        '<script src="app.js" defer></script>',
        '<script src="demo.js" defer></script>\n<script src="app.js" defer></script>',
    )
    page = replace(
        page, "synthetic emails and invented carriers", "synthetic samples, invented carriers"
    )
    write("index.html", page)
    app = (api.STATIC / "app.js").read_text(encoding="utf-8")
    limit = "The review board has no login; "
    app = replace(
        app,
        limit + "a browser cookie only keeps visitors apart.",
        "In this demo the review board lives in this tab; the app version has no login.",
    )
    write("app.js", app)
    demo_css = (ROOT / "demo" / "demo.css").read_text(encoding="utf-8")
    write("app.css", (api.STATIC / "app.css").read_text(encoding="utf-8") + demo_css)
    script = (ROOT / "demo" / "demo.js").read_text(encoding="utf-8")
    write("demo.js", f"const RECORDED = {json.dumps(data, separators=(',', ':'))};\n{script}")


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"
    build(out)
    print(f"Built {out}")
