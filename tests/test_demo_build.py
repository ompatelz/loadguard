import json
import runpy
from pathlib import Path

import pytest

from loadguard import api

ROOT = Path(__file__).parent.parent
BUILD = runpy.run_path(str(ROOT / "scripts" / "build_demo.py"))


def test_static_demo_is_built_from_the_real_app(tmp_path):
    out = tmp_path / "site"
    BUILD["build"](out, runtime=False)  # no download in tests
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "/static/" not in page and "connect-src 'self'" in page and "Static demo" in page
    assert "http" not in BUILD["CSP"]  # no third party may be contacted
    source = ROOT / "src" / "loadguard" / "extract.py"
    assert (out / "extract.py").read_bytes() == source.read_bytes()  # the real code, not a copy
    assert "browser cookie" not in (out / "app.js").read_text(encoding="utf-8")
    assert page.index("demo.js") < page.index("app.js")
    assert "card.is_load === false" in (out / "demo.js").read_text(encoding="utf-8")
    script = (out / "demo.js").read_text(encoding="utf-8")
    data = json.loads(script.splitlines()[0].removeprefix("const RECORDED = ").removesuffix(";"))
    notes = [s["note"] for s in data["samples"]]
    assert "7 of 7" in notes[1] and "should be" in notes[2]  # a weak result is kept
    assert len(data["risk"]) == len(api.DEMO_CARRIERS)
    assert len(data["batch"]["result"]["rows"]) == 3 and "${" not in data["batch"]["pasted"]
    assert (out / "fonts" / "OFL.txt").exists()


def test_a_tampered_pyodide_file_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="pinned hash"):
        BUILD["add_pyodide"](tmp_path, fetch=lambda url: b"not pyodide")
    assert not list(tmp_path.iterdir())
