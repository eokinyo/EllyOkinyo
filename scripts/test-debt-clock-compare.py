"""Debt clock (#143) Stage C: /debt-clock/compare/ in a real browser.

At 360, 390, 412 and 1280 px: two charts (role="img" with a summary), three lines by default, no
sideways scroll. Then the % of GDP / USD per person toggle and the URL hash, the 6-country cap
and the 1-country floor, restoring a shared hash, the keyboard readout (every shown country,
"no data" where a source has not started), one table column per country, the Kenya
substitute-source warning, and a loud message when the data file fails.
Needs Python Playwright and Chrome (CHROME=/path/to/chrome to override).

    python3 scripts/test-debt-clock-compare.py [site-folder]
"""
import os, re, subprocess, sys, time
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), ".."))
PORT = int(os.environ.get("PORT", "4298"))
BASE = "http://127.0.0.1:%d" % PORT
URL = BASE + "/debt-clock/compare/"
WIDTHS = [360, 390, 412, 1280]
CONSENT = ("try{localStorage.setItem('eo-consent',JSON.stringify({choice:'reject',timestamp:new Date().toISOString(),"
           "bannerVersion:'2026-12-11-v2'}))}catch(e){}")
STATE = """(() => ({
  svgs: [...document.querySelectorAll('svg.cx')].map(v => ({role: v.getAttribute('role'), label: (v.getAttribute('aria-label') || '').length,
         lines: v.querySelectorAll('.cx-line').length, w: v.getBoundingClientRect().width, box: v.parentElement.clientWidth})),
  sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
  hash: location.hash, pressed: [...document.querySelectorAll('[data-m]')].map(b => b.getAttribute('data-m') + ':' + b.getAttribute('aria-pressed')),
  checked: [...document.querySelectorAll('#cx-countries input:checked')].map(b => b.value),
  disabled: [...document.querySelectorAll('#cx-countries input:disabled')].length,
  live: (document.getElementById('live') || {}).textContent || ''
}))()"""


def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "-d", ROOT],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1)
    res = {"n": 0, "failed": 0}

    def check(name, ok, extra=""):
        res["n"] += 1
        if ok:
            print("ok  " + name)
        else:
            res["failed"] += 1
            print("FAIL " + name + (" :: " + str(extra) if extra != "" else ""))

    try:
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])

            def page(w, hash_="", block_data=False):
                ctx = b.new_context(viewport={"width": w, "height": 900})
                ctx.add_init_script(CONSENT)
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(BASE) else r.abort())
                if block_data:
                    ctx.route("**/debt-clock/data/compare.json", lambda r: r.fulfill(status=404, body="gone"))
                pg = ctx.new_page()
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.goto(URL + hash_, wait_until="load")
                if not block_data:
                    pg.wait_for_selector("#cx-private svg.cx", timeout=8000)
                return ctx, pg, errs

            for w in WIDTHS:
                ctx, pg, errs = page(w)
                s = pg.evaluate(STATE)
                check("%dpx: two charts, role=img with a summary" % w, len(s["svgs"]) == 2 and all(v["role"] == "img" and v["label"] > 60 for v in s["svgs"]), s["svgs"])
                check("%dpx: three lines per chart by default (FI, UK, US)" % w, all(v["lines"] >= 3 for v in s["svgs"]) and s["checked"] == ["fi", "uk", "us"], s)
                check("%dpx: no sideways scroll; charts fit their boxes" % w, s["sw"] <= s["cw"] and all(v["w"] <= v["box"] + 1 for v in s["svgs"]), (s["sw"], s["cw"]))
                pg.evaluate("document.querySelectorAll('details.hist').forEach(d => d.open = true)")
                s2 = pg.evaluate(STATE)
                check("%dpx: still no sideways scroll with both tables open" % w, s2["sw"] <= s2["cw"], (s2["sw"], s2["cw"]))
                check("%dpx: no page errors" % w, not errs, errs)
                ctx.close()

            ctx, pg, errs = page(390)
            check("default hash is #m=pct&c=fi,uk,us", pg.evaluate("location.hash") == "#m=pct&c=fi,uk,us")
            pg.click("[data-m=usd]")
            s = pg.evaluate(STATE)
            check("USD toggle: hash and aria-pressed follow", s["hash"] == "#m=usd&c=fi,uk,us" and s["pressed"] == ["pct:false", "usd:true"], s)
            check("USD toggle: axis in thousands and the method note", "k" in pg.inner_text("#cx-public") and "Not adjusted for inflation" in pg.inner_text("#cx-public-notes"))
            for v in ["se", "no", "dk"]:
                pg.click("label.chip:has(input[value=%s])" % v)
            s = pg.evaluate(STATE)
            check("6 shown: the other 5 boxes are disabled; 6 lines drawn", len(s["checked"]) == 6 and s["disabled"] == 5 and all(v["lines"] >= 6 for v in s["svgs"]), s)
            for v in ["fi", "uk", "us", "se", "no"]:
                pg.click("label.chip:has(input[value=%s])" % v)
            pg.click("label.chip:has(input[value=dk])")
            s = pg.evaluate(STATE)
            check("1-country floor: the last box stays ticked and says so", s["checked"] == ["dk"] and "At least one" in s["live"], s)
            ctx.close()

            ctx, pg, errs = page(412, "#m=usd&c=ke,jp")
            s = pg.evaluate(STATE)
            check("shared hash restores USD with Kenya and Japan", s["checked"] == ["jp", "ke"] and s["pressed"][1] == "usd:true" and all(v["lines"] >= 2 for v in s["svgs"]), s)
            notes = pg.inner_text("#cx-private-notes")
            check("Kenya selected: substitute-source warning under the private chart", "Substitute source" in notes and "Kenya" in notes and pg.locator("#cx-private-notes .sp-warn").count() == 1)
            check("Kenya warning is also in the private chart summary", "substitute source" in (pg.get_attribute("#cx-private svg", "aria-label") or ""))
            ctx.close()

            ctx, pg, errs = page(1280)
            pg.focus("#cx-public svg")
            pg.keyboard.press("Home")
            first = pg.inner_text("#cx-public-read")
            check("Home: readout names all three countries for the first year", re.match(r"^1980: Finland .* · UK .* · US no data$", first) is not None, first)
            for _ in range(15):
                pg.keyboard.press("ArrowRight")
            r95 = pg.inner_text("#cx-public-read")
            check("arrow keys: 1995 readout, US 'no data' (WEO starts 2001)", re.match(r"^1995: Finland [0-9.]+% · UK [0-9.]+% · US no data$", r95) is not None, r95)
            pg.keyboard.press("End")
            end = pg.inner_text("#cx-public-read")
            check("End: last year, every country has a value", re.match(r"^20\d\d: Finland [0-9.]+% · UK [0-9.]+% · US [0-9.]+%$", end) is not None, end)
            check("cursor guide is visible after a key press", pg.get_attribute("#cx-public .cx-cur", "visibility") == "visible")
            pg.locator("#cx-private svg").scroll_into_view_if_needed()
            box = pg.locator("#cx-private svg").bounding_box()
            pg.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + 100)
            check("pointer readout on the private chart", re.match(r"^\d{4}: Finland ", pg.inner_text("#cx-private-read")) is not None, pg.inner_text("#cx-private-read"))
            heads = pg.evaluate("[...document.querySelectorAll('#cx-public-table thead th')].map(t => t.textContent)")
            check("data table: Year plus one column per shown country", heads == ["Year", "Finland", "UK", "US"], heads)
            rows = pg.evaluate("document.querySelectorAll('#cx-private-table tbody tr').length")
            check("private table has one row per year", rows > 50, rows)
            check("no page errors (keyboard and pointer)", not errs, errs)
            ctx.close()

            ctx, pg, errs = page(390, block_data=True)
            pg.wait_for_selector("#cx-public .na-reason", timeout=8000)
            check("data file fails: both charts say so", pg.locator(".na-reason").count() == 2 and "could not be loaded" in pg.inner_text("#cx-public"))
            check("data file fails: controls stay hidden", pg.locator("#cx-controls").is_hidden())
            ctx.close()

            ctx, pg, errs = page(390)
            pg.goto(BASE + "/debt-clock/", wait_until="load")
            check("hub links to the comparison page", pg.locator('a[href="/debt-clock/compare/"]').count() >= 1)
            ctx.close()
            b.close()
    finally:
        srv.terminate()
        srv.wait(timeout=5)
    print("%d checks, %d failed" % (res["n"], res["failed"]))
    sys.exit(1 if res["failed"] else 0)


if __name__ == "__main__":
    main()
