import json
import runpy
from pathlib import Path

from loadguard import api

ROOT = Path(__file__).parent.parent


def test_static_demo_is_built_from_the_real_app(tmp_path):
    out = tmp_path / "site"
    runpy.run_path(str(ROOT / "scripts" / "build_demo.py"))["build"](out)
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "/static/" not in page and "connect-src 'none'" in page and "Static demo" in page
    assert page.index("demo.js") < page.index("app.js")
    script = (out / "demo.js").read_text(encoding="utf-8")
    data = json.loads(script.splitlines()[0].removeprefix("const RECORDED = ").removesuffix(";"))
    notes = [s["note"] for s in data["samples"]]
    assert "7 of 7" in notes[1] and "should be" in notes[2]  # a weak result is kept
    assert len(data["risk"]) == len(api.DEMO_CARRIERS)
    assert (out / "fonts" / "OFL.txt").exists()
