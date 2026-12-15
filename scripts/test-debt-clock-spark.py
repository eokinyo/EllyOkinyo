"""Debt clock (#143) Stage B: sparklines in a real browser.

Opens all 11 country pages at 360, 390, 412 and 1280 px and checks that every figure with
history has one chart (role="img" with a text label), that no chart or page scrolls sideways,
and that figures without history get no chart and no empty box. On the UK page it also checks
the keyboard and pointer readout, the History data tables, the currency caption, the moving
"now" dot (fake clock), pause, reduced motion and the ended state; on Kenya the substitute-source
warning; and that the cards still work when the history file fails to load.
Needs Python Playwright and Chrome (CHROME=/path/to/chrome to override).

    python3 scripts/test-debt-clock-spark.py [site-folder]
"""
import json, os, re, subprocess, sys, time
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
PORT = int(os.environ.get("PORT", "4297"))
BASE = "http://127.0.0.1:%d" % PORT
SLUGS = ["fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"]
WIDTHS = [360, 390, 412, 1280]
CONSENT = ("try{localStorage.setItem('eo-consent',JSON.stringify({choice:'reject',timestamp:new Date().toISOString(),"
           "bannerVersion:'2026-12-11-v2'}))}catch(e){}")
STATE = """(() => {
  const slots = [...document.querySelectorAll('[data-spark]')];
  return {slots: slots.map(s => s.getAttribute('data-spark')),
          on: slots.filter(s => s.classList.contains('on')).map(s => s.getAttribute('data-spark')),
          emptyOff: slots.filter(s => !s.classList.contains('on')).every(s => s.childElementCount === 0 && s.getBoundingClientRect().height === 0),
          labels: [...document.querySelectorAll('.spark.on svg')].map(v => v.getAttribute('role') === 'img' ? (v.getAttribute('aria-label') || '').length : 0),
          wide: [...document.querySelectorAll('.spark.on')].filter(s => s.querySelector('svg').getBoundingClientRect().width > s.clientWidth + 1).length,
          sw: document.documentElement.scrollWidth};
})()"""
DOT = "(() => { const d = document.querySelector('[data-spark=\"public_debt.total\"] .sp-dot'); return d ? parseFloat(d.getAttribute('cx')) : null; })()"


def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "-d", ROOT],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    res = {"n": 0, "failed": 0}

    def check(name, ok, extra=""):
        res["n"] += 1
        if not ok:
            res["failed"] += 1
        print(("ok   " if ok else "FAIL ") + name + ("" if ok or not extra else " :: " + str(extra)))

    try:
        with sync_playwright() as p:
            kw = {"args": ["--no-sandbox"]}
            if os.environ.get("CHROME"):
                kw["executable_path"] = os.environ["CHROME"]
            elif os.path.exists("/usr/bin/google-chrome"):
                kw["executable_path"] = "/usr/bin/google-chrome"
            browser = p.chromium.launch(**kw)

            def page(w, slug, block_history=False, motion="no-preference", clock_at=None):
                ctx = browser.new_context(viewport={"width": w, "height": 900}, reduced_motion=motion)
                ctx.add_init_script(CONSENT)
                ctx.route("**/*", lambda r: r.abort() if (not r.request.url.startswith(BASE) or (block_history and "/data/history/" in r.request.url)) else r.continue_())
                pg = ctx.new_page()
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                if clock_at:
                    pg.clock.install(time=clock_at)
                pg.goto("%s/debt-clock/%s/" % (BASE, slug), wait_until="load")
                pg.wait_for_selector("#clocks .card", timeout=10000)
                if not block_history:
                    pg.wait_for_selector(".spark.on svg", timeout=10000)
                pg.wait_for_timeout(600)
                return ctx, pg, errs

            for w in WIDTHS:
                for s in SLUGS:
                    series = set(json.load(open(os.path.join(ROOT, "debt-clock", "data", "history", s + ".json")))["series"])
                    ctx, pg, errs = page(w, s)
                    st = pg.evaluate(STATE)
                    want = sorted(set(st["slots"]) & series)
                    check("%dpx %s: %d charts, one per figure with history; no empty box elsewhere; labelled; no sideways scroll" % (w, s, len(st["on"])),
                          sorted(st["on"]) == want and st["emptyOff"] and all(n > 40 for n in st["labels"]) and st["wide"] == 0 and st["sw"] <= w and not errs,
                          {"on": st["on"], "want": want, "sw": st["sw"], "wide": st["wide"], "errs": errs})
                    ctx.close()

            # UK: readout by keyboard and pointer, tables, currency caption
            ctx, pg, errs = page(360, "uk")
            svg = pg.locator('[data-spark="public_debt.total"] svg')
            read = pg.locator('[data-spark="public_debt.total"] .sp-read')
            idle = read.text_content()
            svg.focus(); pg.keyboard.press("End")
            end_txt = read.text_content()
            pg.keyboard.press("ArrowLeft")
            left_txt = read.text_content()
            check("keyboard: End reads the estimate, ArrowLeft the last official year", end_txt.startswith("2026 (estimate): GBP") and left_txt.startswith("2025: GBP"), [end_txt, left_txt])
            pg.keyboard.press("Home")
            check("keyboard: Home reads the first year (1980)", read.text_content().startswith("1980: GBP"), read.text_content())
            pg.keyboard.press("Escape")
            check("Escape returns to the History line", read.text_content() == idle and idle.startswith("History to 2025: IMF"), [idle, read.text_content()])
            box = svg.bounding_box()
            h_before = pg.locator('[data-spark="public_debt.total"]').bounding_box()["height"]
            pg.mouse.move(box["x"] + 6, box["y"] + box["height"] / 2)
            check("pointer: hovering the left edge reads the first year", read.text_content().startswith("1980"), read.text_content())
            check("readout space is reserved: the chart does not change height", abs(pg.locator('[data-spark="public_debt.total"]').bounding_box()["height"] - h_before) < 0.5)
            pg.click("#history-tables summary")
            pg.wait_for_timeout(200)
            nt = pg.locator("#history-body table").count()
            rows = pg.locator("#history-body table").first.locator("tbody tr").count()
            check("History data (tables): one table per chart, with rows", nt == pg.locator(".spark.on svg").count() and rows >= 40, [nt, rows])
            cap = pg.locator('[data-spark="public_debt.total"] .sp-cap')
            before = cap.is_visible()
            pg.click('[data-curopt="eur"]')
            pg.wait_for_timeout(200)
            check("currency caption: hidden in GBP, shown as 'GBP' when the toggle is EUR", (not before) and cap.is_visible() and cap.text_content() == "GBP")
            check("UK page: no page errors", not errs, errs)
            ctx.close()

            # moving dot with a fake clock: moves while ticking, stops when paused, hides the dashed walk once ended
            ctx, pg, errs = page(360, "uk", clock_at="2026-03-01T00:00:00Z")
            a = pg.evaluate(DOT)
            pg.clock.set_system_time("2026-09-17T00:00:00Z")  # +200 days
            pg.clock.run_for(500)
            b = pg.evaluate(DOT)
            check("now dot moves with the number (fake clock, +200 days)", a is not None and b is not None and b - a > 1, [a, b])
            pg.click("#pause")
            pg.clock.set_system_time("2026-11-16T00:00:00Z")
            pg.clock.run_for(500)
            c = pg.evaluate(DOT)
            check("now dot stops when ticking is paused", c == b, [b, c])
            ctx.close()
            ctx, pg, errs = page(360, "uk", motion="reduce", clock_at="2026-03-01T00:00:00Z")
            a = pg.evaluate(DOT)
            pg.clock.set_system_time("2026-09-17T00:00:00Z")
            pg.clock.run_for(500)
            check("reduced motion: the dot does not move", pg.evaluate(DOT) == a)
            ctx.close()
            ctx, pg, errs = page(360, "uk", clock_at="2027-02-01T00:00:00Z")
            walk = pg.evaluate("getComputedStyle(document.querySelector('[data-spark=\"public_debt.total\"] .sp-walk')).display")
            check("ended (after the target date): dashed walk removed, dot kept", walk == "none" and pg.evaluate(DOT) is not None, walk)
            ctx.close()

            # Kenya warning; history file failing to load
            ctx, pg, errs = page(360, "ke")
            warn = pg.locator('[data-spark="private_debt.total"] .sp-warn')
            check("Kenya private debt: substitute-source warning shown on the chart", warn.is_visible() and "Substitute source" in warn.text_content())
            ctx.close()
            ctx, pg, errs = page(360, "uk", block_history=True)
            pg.wait_for_timeout(800)
            check("history file fails to load: cards still work, no chart, no error shown",
                  pg.locator(".spark.on").count() == 0 and pg.locator('[data-fig="public_debt.total"]').text_content().strip() != "" and not errs)
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
    print("%d checks, %d failed" % (res["n"], res["failed"]))
    return 1 if res["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
