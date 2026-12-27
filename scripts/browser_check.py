"""Drive the running app in Edge: console errors, CSP violations and axe-core, two widths.

npm pack axe-core && tar -xzf axe-core-*.tgz          # anywhere outside the repo
uv run --with playwright python scripts/browser_check.py <path to>/package/axe.min.js [url]

Works against the app and against the static demo, where it also pastes its own email and checks
that reading it in Pyodide sends nothing: the second read happens with the network off.
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

AXE = Path(sys.argv[1]).read_text(encoding="utf-8")
URL = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8000"
problems = []


def audit(page, label):
    page.wait_for_timeout(3000)  # let the entrance animations finish before contrast checks
    page.evaluate(AXE)  # DevTools evaluation, so the page's own CSP stays in force
    result = page.evaluate("axe.run(document)")
    for v in result["violations"]:
        targets = [str(n["target"]) for n in v["nodes"][:4]]
        problems.append(f"{label}: {v['id']} ({v['impact']}, {len(v['nodes'])}) {targets}")
    for v in result["incomplete"]:
        print(f"{label}: needs a human look: {v['id']} x{len(v['nodes'])}")
    print(f"{label}: axe {result['testEngine']['version']}, {len(result['passes'])} rules passed")


def own_email(page, width):
    requests = []
    page.on("request", lambda r: requests.append(r.url + (r.post_data or "")))
    page.fill("#email", "PU Boise, ID 1/9\nDEL Elko, NV 1/10\nflatbed 30k, rate $900")
    page.click("#extract")
    page.wait_for_selector("#card .sign", timeout=60_000)
    origin = URL.rstrip("/")
    if foreign := [u for u in requests if not u.startswith(origin)]:
        problems.append(f"{width}px: requests left the site: {foreign}")
    if any("Boise" in u for u in requests):
        problems.append(f"{width}px: the email text was in a request")
    page.context.set_offline(True)
    page.fill("#email", "PU Ames, IA 1/9\nDEL Gary, IN 1/10\nreefer, rate $700")
    page.click("#extract")
    page.wait_for_selector("#card .sign strong:text('Ames, IA')")
    card = page.inner_text("#card")
    if "Live: extract.py" not in card or "$700 flat" not in card:
        problems.append(f"{width}px: live ticket is wrong: {card}")
    page.click("#save")
    page.wait_for_selector(".load >> text=Ames, IA")
    page.context.set_offline(False)
    print(f"{width}px: own email read live, {len(requests)} same-site requests, then offline")
    audit(page, f"{width}px own email")


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    for width, height in ((1280, 900), (375, 812)):
        page = browser.new_page(viewport={"width": width, "height": height})
        page.on("console", lambda m: problems.append(f"console {m.type}: {m.text}"))
        page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
        page.add_init_script(
            "addEventListener('securitypolicyviolation', e => "
            "console.error('CSP ' + e.violatedDirective + ' ' + e.blockedURI))"
        )
        page.goto(URL, wait_until="networkidle")
        page.wait_for_selector("#results table")
        audit(page, f"{width}px on load")
        demo = page.locator(".demo-banner").count() > 0
        if demo:
            own_email(page, width)
        page.click("#try")
        page.wait_for_selector("#rows td", timeout=60_000)
        with page.expect_download() as info:
            page.click("#download")
        data = Path(info.value.path()).read_bytes()
        if data.count(b"\r\n") != 4 or b"Memphis, TN" not in data:
            problems.append(f"{width}px: CSV is wrong: {data[:300]}")
        eml = b"Subject: load\nDate: Mon, 5 Jan 2026 09:00:00 +0000\n\nPU Ames, IA tomorrow\n"
        upload = {"name": "a.eml", "mimeType": "message/rfc822", "buffer": eml}
        page.set_input_files("#files", upload)
        page.fill("#pasted", "")
        page.click("#batch")
        page.wait_for_selector("#rows td:text('2026-01-06')")
        page.click("#save")
        page.wait_for_selector(".load")
        page.click(".load >> button:text('Approve')")
        page.wait_for_selector(".approved .load")
        if not demo:  # the demo's counts are read-only
            page.fill("#fields input[name=states]", "3")
        audit(page, f"{width}px after use")
        overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        if overflow > 0:
            problems.append(f"{width}px: page scrolls sideways by {overflow}px")
        page.screenshot(path=str(Path(sys.argv[1]).parent / f"page-{width}.png"), full_page=True)
        page.close()
    browser.close()

print("\n".join(problems) or "No console messages, CSP violations or axe violations.")
sys.exit(bool(problems))
