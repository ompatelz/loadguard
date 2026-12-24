"""Drive the running app in Edge: console errors, CSP violations and axe-core, two widths.

npm pack axe-core && tar -xzf axe-core-*.tgz          # anywhere outside the repo
uv run --with playwright python scripts/browser_check.py <path to>/package/axe.min.js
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
        page.click("#try")
        page.click("#save")
        page.wait_for_selector(".load")
        page.click("text=Approve")
        page.wait_for_selector(".approved .load")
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
