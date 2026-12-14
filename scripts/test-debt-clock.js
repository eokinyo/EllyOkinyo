#!/usr/bin/env node
/* Tests for the debt clock (team-ops #143): the core maths and rules against
   the schema 1.1.0 data files, the generated pages and the guard rails
   (no figures in markup, no storage, consent component, counter slug). */
const fs = require("fs");
const path = require("path");
const C = require("../debt-clock/clock-core.js");
const B = require("./build-debt-clock.js");

const root = path.resolve(__dirname, "..");
const dataDir = path.join(root, "debt-clock", "data");
let failed = 0;
function check(name, ok, extra) {
  if (ok) console.log("ok  " + name);
  else { failed++; console.log("FAIL " + name + (extra !== undefined ? " :: " + extra : "")); }
}
function load(slug) { return JSON.parse(fs.readFileSync(path.join(dataDir, slug + ".json"), "utf8")); }
const index = JSON.parse(fs.readFileSync(path.join(dataDir, "index.json"), "utf8"));
const slugs = index.countries.map(function (c) { return c.slug; });

/* 1. data and pages */
check("11 countries, UK at /debt-clock/uk/", slugs.length === 11 && slugs.indexOf("uk") !== -1 && slugs.indexOf("gb") === -1, slugs.join(","));
slugs.forEach(function (s) { check(s + ".json validates against the page contract (schema " + C.SCHEMA + ")", C.validate(load(s)).length === 0); });
check("build --check passes (pages, data and sitemap up to date)", B.main(["--check"]) === 0);
["fi", "ke"].forEach(function (s) {
  const a = fs.readFileSync(path.join(root, "scripts", "debt-clock", "samples", s + ".json"), "utf8");
  check(s + ": data copied byte for byte from the pipeline samples", a === fs.readFileSync(path.join(dataDir, s + ".json"), "utf8"));
});

/* 2. ticking maths */
const fi = load("fi"), pd = fi.variables.public_debt.data.total;
const a0 = Date.parse(pd.t0.anchor), a1 = Date.parse(pd.t1.anchor);
check("stock at t0.anchor equals the official t0 value", C.seriesAt(pd, a0).value === pd.t0.value);
check("stock before t0 is clamped to t0", C.seriesAt(pd, a0 - 86400000).value === pd.t0.value);
const mid = C.seriesAt(pd, (a0 + a1) / 2).value;
check("stock halfway is halfway between t0 and t1 (rate from the file)", Math.abs(mid - (pd.t0.value + pd.t1.value) / 2) / pd.t1.value < 1e-6, mid);
check("stock is clamped at t1 after t1.anchor and marked ended", Math.abs(C.seriesAt(pd, a1 + 864e5 * 30).value - pd.t1.value) / pd.t1.value < 1e-6 && C.seriesAt(pd, a1 + 1).state === "ended");
const longS = { t0: { value: 100, anchor: "2026-01-01T00:00:00Z", period_end: "2025-12-31", period: "2025" }, t1: { value: 300, anchor: "2029-01-01T00:00:00Z" }, rate_per_second: { value: 200 / ((Date.parse("2029-01-01T00:00:00Z") - Date.parse("2026-01-01T00:00:00Z")) / 1000) } };
const st = C.seriesAt(longS, Date.parse("2028-06-01T00:00:00Z"));
check("stale rule: about 18 months after t0 the number freezes and says so", st.state === "stale" && Math.abs(st.value - C.seriesAt(longS, Date.parse("2026-01-01T00:00:00Z") + C.STALE_MS).value) < 1e-6);
const no = load("no");
check("a gap t1 (Norway public debt) shows t0, static", C.seriesAt(no.variables.public_debt.data.total, Date.now()).state === "static" && C.seriesAt(no.variables.public_debt.data.total, Date.now()).value === no.variables.public_debt.data.total.t0.value);
const jp = load("jp");
check("Japan (t1 before generation) does not extrapolate past t1", C.seriesAt(jp.variables.public_debt.data.total, Date.now()).value === jp.variables.public_debt.data.total.t1.value);

/* 3. counters */
const def = fi.variables.deficit.data.total, c0 = Date.parse(def.t0.anchor), c1 = Date.parse(def.t1.anchor);
check("counter is 0 on 1 January (UTC)", C.counterAt(def, c0).value === 0);
check("counter reaches the full-year figure at year end", Math.abs(C.counterAt(def, c1).value - def.t1.value) / def.t1.value < 1e-6);
check("counter is clamped after the year", Math.abs(C.counterAt(def, c1 + 864e5 * 40).value - def.t1.value) / def.t1.value < 1e-6);
const nd = no.variables.deficit, ni = no.variables.net_interest;
check("negative counter flips the label (Norway: Budget surplus this year)", nd.data.total.t1.value < 0 && C.counterLabel("deficit", nd) === "Budget surplus this year");
check("negative net interest flips to Net interest received this year", ni.data.total.t1.value < 0 && C.counterLabel("net_interest", ni) === "Net interest received this year");
const nf = C.figures(no)["deficit.total"];
check("negative counter counts up the absolute value (no minus sign)", C.valueOf(nf, Date.parse("2026-07-01T00:00:00Z")).value > 0);
check("a positive counter keeps the file's label", C.counterLabel("deficit", fi.variables.deficit) === fi.variables.deficit.label);

/* 4. currency */
check("Finland offers national, EUR and USD", C.currencies(fi.fx).join() === "national,eur,usd");
check("USD conversion multiplies by the dated ECB rate in the file", C.convert(1000, fi.fx, "usd") === 1000 * fi.fx.to_usd.value && !!fi.fx.to_usd.date);
const ke = load("ke");
check("Kenya is national currency only", C.currencies(ke.fx).join() === "national" && C.convert(1, ke.fx, "eur") === null);
const se = load("se");
check("Sweden EUR uses the file's to_eur rate", C.convert(10, se.fx, "eur") === 10 * se.fx.to_eur.value && C.code(se.fx, "eur") === "EUR" && C.code(se.fx, "national") === "SEK");

/* 5. rendered cards: badge, as-of date, source on every number; gaps say not available */
slugs.forEach(function (s) {
  const d = load(s), r = C.render(d), html = r.clocks + r.indicators;
  const figures = (html.match(/class="big|class="mid/g) || []).length;
  const badges = (html.match(/badge-status">Estimate</g) || []).length;
  const srcs = (html.match(/class="fig-src">Source: <a href="https:/g) || []).length;
  const asof = (html.match(/class="fig-meta"><span class="badge-status">Estimate<\/span><span>(Official as of|Full-year figure for|Figure for) /g) || []).length;
  const gaps = Object.keys(d.variables).filter(function (k) { return k !== "population" && d.variables[k].data.value === null; }).length;
  const na = (html.match(/state-na">Not available</g) || []).length;
  check(s + ": every figure has an Estimate badge, an as-of line and a linked source (" + figures + ")", figures > 0 && badges === figures && srcs === figures && asof === figures, [figures, badges, srcs, asof].join("/"));
  check(s + ": each gap shows Not available with its reason (" + gaps + ")", na === gaps && (gaps === 0 || /na-reason">[^<]+</.test(html)));
});
check("Kenya: pension spending gap reason comes from the file", C.render(ke).indicators.indexOf(C.esc(ke.variables.pension_spending.data.null_reason.detail)) !== -1);
check("workers per pensioner = 100 / old-age dependency ratio", C.render(fi).indicators.indexOf(C.fmt(100 / fi.variables.old_age_dependency.data.latest.value, 1) + '<span class="unit">to 1') !== -1);

/* 6. guard rails */
const pages = ["debt-clock/index.html"].concat(slugs.map(function (s) { return "debt-clock/" + s + "/index.html"; }));
const noFig = pages.every(function (p) {
  const h = fs.readFileSync(path.join(root, p), "utf8");
  return slugs.every(function (s) {
    const d = load(s);
    return [d.variables.public_debt.data.total.t0.value, d.variables.public_debt_pct_gdp.data.series.t0.value].every(function (v) {
      return h.indexOf(String(v)) === -1 && h.indexOf(C.fmt(v, 0)) === -1 && h.indexOf(C.fmt(v, 1)) === -1;
    });
  });
});
check("no figure from the data files is hard-coded in any page", noFig);
["clock.js", "clock-core.js", "combobox.js"].forEach(function (f) {
  const src = fs.readFileSync(path.join(root, "debt-clock", f), "utf8");
  check(f + " uses no cookies or storage", !/document\.cookie|localStorage|sessionStorage|indexedDB/.test(src));
  /* only unit constants (1000 ms per second, 3600 s per hour) may have four or more digits */
  check(f + " has no number literal that looks like a figure", !/\b\d{4,}\.?\d*\b/.test(src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\b(1000|3600)\b/g, "")));
});
pages.forEach(function (p) {
  const h = fs.readFileSync(path.join(root, p), "utf8");
  check(p + ": consent component, footer settings link and counter slug", h.indexOf('<script src="/consent.js" data-ga="G-B32YHK02EX" defer>') !== -1 && h.indexOf("data-consent-open") !== -1 && h.indexOf('data-slug="debt-clock"') !== -1);
});
const cp = fs.readFileSync(path.join(root, "debt-clock", "fi", "index.html"), "utf8");
check("country page: combobox ARIA wiring", /role="combobox"[^>]*aria-autocomplete="list"[^>]*aria-expanded="false"[^>]*aria-controls="cbx-list"/.test(cp) && /role="listbox"/.test(cp) && (cp.match(/role="option"/g) || []).length === 11);
check("country page: no-JS list of links to every country page", (cp.match(/<li><a href="\/debt-clock\/[a-z]{2}\/"/g) || []).length === 11 && /aria-current="page">Finland/.test(cp));
check("Kenya's thinner-data flag shows in the list", /id="cbx-opt-ke"[^>]*>Kenya<span class="thin-tag">thinner data/.test(cp));
check("FI hyphenation off", /hyphens:none/.test(fs.readFileSync(path.join(root, "debt-clock", "debt-clock.css"), "utf8")));
const CC = require("./check-counters.js");
const owner = fs.readFileSync(path.join(root, "scripts", "owner-ui.js"), "utf8");
check("read counter: check-counters and owner-ui list the same page slug", JSON.stringify(CC.pageSlugs(root)) === '["debt-clock"]' && owner.indexOf('COUNTER_PAGE_SLUGS=["debt-clock"]') !== -1);

if (failed) { console.error(failed + " failed"); process.exit(1); }
console.log("All debt clock tests passed.");
