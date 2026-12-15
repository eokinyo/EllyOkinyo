"""Debt clock (#143): every big number stays on one line, with its currency code, on narrow screens.

Stage A regression check. Opens all 11 country pages at 360, 390 and 412 px and fails if any
.big number is taller than one line, if its currency code drops below it, or if the page
scrolls sideways. Needs Python Playwright and Chrome (CHROME=/path/to/chrome to override).

    python3 scripts/test-debt-clock-lines.py [site-folder]
"""
import os, subprocess, sys, time
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
PORT = int(os.environ.get("PORT", "4296"))
BASE = "http://127.0.0.1:%d" % PORT
SLUGS = ["fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"]
WIDTHS = [360, 390, 412]

MEASURE = """[...document.querySelectorAll('.big')].filter(b => b.querySelector('[data-fig]')).map(b => {
  const n = b.querySelector('[data-fig]'), u = b.querySelector('.unit');
  const lh = parseFloat(getComputedStyle(b).lineHeight) || parseFloat(getComputedStyle(b).fontSize) * 1.1;
  const nr = n.getBoundingClientRect();
  return {fig: n.getAttribute('data-fig'), text: n.textContent, size: getComputedStyle(b).fontSize,
          lines: nr.height > lh * 1.5 ? 2 : 1,
          unitBelow: !!u && u.getBoundingClientRect().top >= nr.bottom - 2};
})"""

def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "-d", ROOT],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    checks = failed = 0
    try:
        with sync_playwright() as p:
            kw = {"args": ["--no-sandbox"]}
            if os.environ.get("CHROME"):
                kw["executable_path"] = os.environ["CHROME"]
            elif os.path.exists("/usr/bin/google-chrome"):
                kw["executable_path"] = "/usr/bin/google-chrome"
            browser = p.chromium.launch(**kw)
            for w in WIDTHS:
                for s in SLUGS:
                    ctx = browser.new_context(viewport={"width": w, "height": 900})
                    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE) else r.abort())
                    pg = ctx.new_page()
                    pg.goto("%s/debt-clock/%s/" % (BASE, s), wait_until="load")
                    pg.wait_for_selector("#clocks .card", timeout=10000)
                    pg.evaluate("document.fonts ? document.fonts.ready : null")
                    pg.wait_for_timeout(1200)
                    figs = pg.evaluate(MEASURE)
                    bad = [f for f in figs if f["lines"] > 1 or f["unitBelow"]]
                    sw = pg.evaluate("document.documentElement.scrollWidth")
                    checks += 1
                    ok = bool(figs) and not bad and sw <= w
                    if not ok:
                        failed += 1
                    print("%s %dpx %s: %d big numbers, %d wrapped or split from the unit, scrollWidth %d%s" % (
                        "ok  " if ok else "FAIL", w, s, len(figs), len(bad), sw,
                        "" if not bad else " :: " + "; ".join("%s %s at %s" % (f["fig"], f["text"], f["size"]) for f in bad)))
                    ctx.close()
            browser.close()
    finally:
        srv.terminate()
    print("%d checks, %d failed" % (checks, failed))
    return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
