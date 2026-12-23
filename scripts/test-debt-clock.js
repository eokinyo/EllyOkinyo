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
  const badges = (html.match(/badge-status(?: badge-small)?">Estimate</g) || []).length;
  /* Stage A: the as-of date and the linked source sit once per card; per-person figures share their card's */
  const cardsHtml = html.split('<article class="card').slice(1).filter(function (c) { return c.indexOf('data-na="1"') === -1; });
  const cards = cardsHtml.length;
  const srcs = (html.match(/class="fig-src">Source: <a href="https:/g) || []).length;
  const asof = (html.match(/class="fig-meta"><span class="badge-status">Estimate<\/span><span>(Official as of|Full-year figure for|Figure for) /g) || []).length;
  const perCard = cardsHtml.every(function (c) { return c.indexOf('class="fig-src">Source: <a href="https:') !== -1 && /Official as of|Full-year figure for|Figure for/.test(c); });
  const gaps = Object.keys(d.variables).filter(function (k) { return k !== "population" && d.variables[k].data.value === null; }).length;
  const na = (html.match(/state-na">Not available</g) || []).length;
  check(s + ": every figure has an Estimate badge; every card has one as-of line and one linked source (" + figures + " figures, " + cards + " cards)",
    figures > 0 && badges === figures && srcs === cards && asof === cards && perCard, [figures, badges, cards, srcs, asof].join("/"));
  check(s + ": Stage A: no method line, no disclosure, no vintage, no 'author’s calculations' on the cards",
    !/fig-method|<details|author’s calculations|IMF\.RES|published 20/.test(html));
  const ex = C.explain(d);
  const shown = Object.keys(d.variables).filter(function (k) { return k !== "population" && d.variables[k].data.value !== null; });
  const pp = ["public_debt", "private_debt"].filter(function (k) { return d.variables[k].data.value !== null; }).length;
  check(s + ": 'Each figure in detail' has one disclosure per figure with its inputs", (ex.detail.match(/<details class="fig-more"/g) || []).length === shown.length + pp && ex.detail.indexOf("Data request") !== -1);

  check(s + ": each gap shows Not available with its reason (" + gaps + ")", na === gaps && (gaps === 0 || /na-reason">[^<]+</.test(html)));
});
check("Kenya: pension spending gap reason comes from the file", C.render(ke).indicators.indexOf(C.esc(ke.variables.pension_spending.data.null_reason.detail)) !== -1);
check("workers per pensioner = 100 / old-age dependency ratio", C.render(fi).indicators.indexOf(C.fmt(100 / fi.variables.old_age_dependency.data.latest.value, 1) + '<span class="unit">to 1') !== -1);

/* 6. guard rails */
const pages = ["debt-clock/index.html"].concat(slugs.map(function (s) { return "debt-clock/" + s + "/index.html"; }));
function hasNum(text, tok) {
  const esc = String(tok).replace(/[.*+?^$()|[\]\\]/g, "\\$&");
  return new RegExp("(?<!\\d)" + esc + "(?!\\d)").test(text);
}
const noFig = pages.every(function (p) {
  const full = fs.readFileSync(path.join(root, p), "utf8");
  const h = full.slice(full.indexOf("<body"));
  return slugs.every(function (s) {
    const d = load(s);
    return [d.variables.public_debt.data.total.t0.value, d.variables.public_debt_pct_gdp.data.series.t0.value].every(function (v) {
      return !hasNum(h, String(v)) && !hasNum(h, C.fmt(v, 0)) && !hasNum(h, C.fmt(v, 1));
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
/* accessible name = text content, with whitespace collapsed (accname for text) */
function accName(html) { return html.replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim(); }
const keOpt = /<li role="option" id="cbx-opt-ke"[^>]*>([\s\S]*?)<\/li>/.exec(cp);
const keLink = /<a href="\/debt-clock\/ke\/"[^>]*>([\s\S]*?)<\/a>/.exec(cp);
check("Kenya's combobox option has the accessible name 'Kenya (thinner data)'", keOpt && accName(keOpt[1]) === "Kenya (thinner data)", keOpt && accName(keOpt[1]));
check("Kenya's no-JS link has the accessible name 'Kenya (thinner data)'", keLink && accName(keLink[1]) === "Kenya (thinner data)", keLink && accName(keLink[1]));
const dcCss = fs.readFileSync(path.join(root, "debt-clock", "debt-clock.css"), "utf8");
check("debt-clock.css has no dead .inp fragment or .draft-note rule", !/border-radius:10px;padding:10px 12px;font-family:inherit;font-size:14px\}/.test(dcCss) && !/\.draft-note\s*\{/.test(dcCss));
check(".gitattributes checks debt-clock/** out with LF", /^debt-clock\/\*\* text eol=lf$/m.test(fs.readFileSync(path.join(root, ".gitattributes"), "utf8")));

/* CRLF checkouts (core.autocrlf=true on Elly's Windows PC), in a temporary copy */
{
  const { execFileSync } = require("child_process");
  const os = require("os");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ndugu-dc-crlf-"));
  try {
    [".gitattributes", "sitemap.xml", "index.html", "404.html"].forEach(function (f) { fs.copyFileSync(path.join(root, f), path.join(tmp, f)); });
    ["scripts", "debt-clock", "writing"].forEach(function (d) { fs.cpSync(path.join(root, d), path.join(tmp, d), { recursive: true }); });
    const gen = ["debt-clock/index.html"].concat(slugs.map(function (x) { return "debt-clock/" + x + "/index.html"; })).concat(["sitemap.xml"]);
    gen.forEach(function (rel) {
      const p = path.join(tmp, rel);
      fs.writeFileSync(p, fs.readFileSync(p, "utf8").replace(/\r?\n/g, "\r\n"));
    });
    let out = "", code = 0;
    try { out = execFileSync(process.execPath, [path.join(tmp, "scripts", "build-debt-clock.js"), "--check"], { encoding: "utf8", stdio: "pipe" }); }
    catch (e) { code = e.status; out = String(e.stdout || "") + String(e.stderr || ""); }
    check("CRLF checkout: all 12 pages and sitemap.xml in CRLF, --check passes", code === 0 && /check passed/.test(out), out.trim());
    const kp = path.join(tmp, "debt-clock", "ke", "index.html");
    fs.writeFileSync(kp, fs.readFileSync(kp, "utf8").replace("Kenya debt clock</h1>", "Kenya debt clock (changed)</h1>"));
    code = 0;
    try { execFileSync(process.execPath, [path.join(tmp, "scripts", "build-debt-clock.js"), "--check"], { encoding: "utf8", stdio: "pipe" }); }
    catch (e) { code = e.status; }
    check("CRLF checkout: a real content change is still reported as stale", code === 1);
    execFileSync(process.execPath, [path.join(tmp, "scripts", "build-debt-clock.js")], { encoding: "utf8", stdio: "pipe" });
    check("CRLF checkout: a rewrite keeps the file's CRLF line endings", fs.readFileSync(kp, "utf8").indexOf("\r\n") !== -1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });   /* only the folder made above */
  }
}

/* publish-owner-ui.js skips preview channel deploys */
{
  const { execFileSync } = require("child_process");
  const os = require("os");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ndugu-owner-ui-"));
  try {
    fs.cpSync(path.join(root, "scripts"), path.join(tmp, "scripts"), { recursive: true });
    fs.copyFileSync(path.join(root, ".firebaserc"), path.join(tmp, ".firebaserc"));
    const bin = path.join(tmp, "node_modules", "firebase-tools", "lib", "bin");
    fs.mkdirSync(bin, { recursive: true });
    fs.mkdirSync(path.join(tmp, "node_modules", "firebase-tools", "lib"), { recursive: true });
    /* a stand-in for the CLI: runs the predeploy step the way firebase-tools does (shell child) */
    fs.writeFileSync(path.join(tmp, "node_modules", "firebase-tools", "lib", "bin.js"),
      'require("child_process").spawnSync(process.execPath, ["scripts/publish-owner-ui.js", "--dry-run"], { stdio: "inherit" });\n');
    function runCli(args, env) {
      try { return execFileSync(process.execPath, [path.join(tmp, "node_modules", "firebase-tools", "lib", "bin.js")].concat(args), { cwd: tmp, encoding: "utf8", env: Object.assign({}, process.env, env || {}) }); }
      catch (e) { return String(e.stdout || "") + String(e.stderr || ""); }
    }
    check("publish-owner-ui: a preview channel deploy (hosting:channel:deploy) is skipped", /not published: this is a preview channel deploy/.test(runCli(["hosting:channel:deploy", "debt-clock-v1"])));
    check("publish-owner-ui: a live deploy (firebase deploy) still publishes", /Dry run\. Would write private\/ownerUi/.test(runCli(["deploy", "--only", "hosting"])));
    check("publish-owner-ui: PUBLISH_OWNER_UI_SKIP=1 skips", /not published: PUBLISH_OWNER_UI_SKIP=1/.test(runCli(["deploy"], { PUBLISH_OWNER_UI_SKIP: "1" })));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });   /* only the folder made above */
  }
}
check("FI hyphenation off", /hyphens:none/.test(fs.readFileSync(path.join(root, "debt-clock", "debt-clock.css"), "utf8")));
const CC = require("./check-counters.js");
const owner = fs.readFileSync(path.join(root, "scripts", "owner-ui.js"), "utf8");
check("read counter: check-counters and owner-ui list the same page slug", JSON.stringify(CC.pageSlugs(root)) === '["debt-clock"]' && owner.indexOf('COUNTER_PAGE_SLUGS=["debt-clock"]') !== -1);

/* Stage A: method text moved into "How the clock works", once per page */
slugs.forEach(function (sl) {
  const h = fs.readFileSync(path.join(root, "debt-clock", sl, "index.html"), "utf8");
  check(sl + ": 'straight line' once on the page, detail and static lists present, old sentence gone",
    (h.match(/straight line/g) || []).length === 1 && h.indexOf('id="each-figure"') !== -1 && h.indexOf('id="static-list"') !== -1 && h.indexOf("About this figure") === -1 && h.indexOf("author’s calculations") !== -1);
});
check("debt-clock.css has no fig-method rule", fs.readFileSync(path.join(root, "debt-clock", "debt-clock.css"), "utf8").indexOf(".fig-method") === -1);

/* Stage B: sparklines (spark.js + data/history/<slug>.json) */
const SP = require("../debt-clock/spark.js");
const zlib = require("zlib");
const sparkSrc = fs.readFileSync(path.join(root, "debt-clock", "spark.js"));
const sparkGz = zlib.gzipSync(sparkSrc, { level: 9 }).length;
check("spark.js is at most 8 KB gzipped (Elly's switch rule; uPlot otherwise) [" + sparkGz + " bytes]", sparkGz <= 8192, sparkGz);
check("spark.js uses no storage, cookies, eval or network of its own", !/localStorage|sessionStorage|document\.cookie|eval\(|new Function|fetch\(|XMLHttpRequest/.test(String(sparkSrc)));
function hist(sl) { return JSON.parse(fs.readFileSync(path.join(dataDir, "history", sl + ".json"), "utf8")); }
slugs.forEach(function (sl) {
  const hp = path.join(dataDir, "history", sl + ".json"), raw = fs.readFileSync(hp);
  const h = JSON.parse(raw), d = load(sl);
  check(sl + ": history file validates and every series ends at the card's official figure", SP.validate(h, sl).length === 0 && SP.ends(h, d).length === 0, SP.validate(h, sl).concat(SP.ends(h, d)).join("; "));
  check(sl + ": history copied byte for byte from the pipeline samples", raw.equals(fs.readFileSync(path.join(root, "scripts", "debt-clock", "samples", "history", sl + ".json"))));
  check(sl + ": history file at most 8 KB gzipped", zlib.gzipSync(raw, { level: 9 }).length <= 8192);
  ["public_debt.total", "private_debt.total"].forEach(function (k) {
    const it = SP.plan(h, d, k), s = h.series[k], last = it.pts[it.pts.length - 1];
    const t0 = d.variables[k.split(".")[0]].data.total.t0;
    check(sl + " " + k + ": solid line ends at x = t0 anchor and y = t0 value", Math.abs(last.x - SP.fy(Date.parse(t0.anchor))) < 1e-9 && Math.abs(last.v - t0.value) <= Math.abs(t0.value) * 1e-5, last.x + " vs " + SP.fy(Date.parse(t0.anchor)));
    const svg = SP.svg(it, 296, d.country.name);
    check(sl + " " + k + ": chart is role=img with a text label naming the country and years", /role="img"/.test(svg) && svg.indexOf('aria-label="' + d.country.name) !== -1 && svg.indexOf(s.start.slice(0, 4)) !== -1);
    check(sl + " " + k + ": dashed walk only when the figure moves", (svg.indexOf("sp-walk") !== -1) === it.moving);
  });
  const hasPc = !!h.series["pension_contributions.total"];
  check(sl + ": pension contributions chart only where ETK history exists (Finland)", hasPc === (sl === "fi"));
  const pages = fs.readFileSync(path.join(root, "debt-clock", sl, "index.html"), "utf8");
  check(sl + ": page loads spark.js before clock.js and has one History data (tables) section",
    pages.indexOf("/debt-clock/spark.js") !== -1 && pages.indexOf("/debt-clock/spark.js") < pages.indexOf("/debt-clock/clock.js") && (pages.match(/History data \(tables\)/g) || []).length === 1);
});
check("hub page has no charts or history section", fs.readFileSync(path.join(root, "debt-clock", "index.html"), "utf8").indexOf("spark") === -1);
check("US public debt history starts in 2001 (one source, no back-fill)", hist("us").series["public_debt.total"].start === "2001");
const keP = SP.plan(hist("ke"), load("ke"), "private_debt.total");
check("Kenya private debt: GDD substitute, static, warning shown on the chart", hist("ke").series["private_debt.total"].sources.join() === "gdd" && !keP.moving && /Substitute source/.test(keP.warn) && /Substitute source/.test(SP.summary(keP, "Kenya")));
const noP = SP.plan(hist("no"), load("no"), "public_debt.total");
check("Norway public debt (static figure): no dashed walk, dot at the latest official point", !noP.moving && !noP.target && SP.svg(noP, 296, "Norway").indexOf("sp-walk") === -1);
const ukH = hist("uk"), ukD = load("uk");
const dep = SP.plan(ukH, ukD, "old_age_dependency");
check("dependency chart: UN projection years drawn dashed, ends at the card's 2026 figure", dep.pts.filter(function (x) { return x.proj; }).length === 3 && Math.abs(dep.pts[dep.pts.length - 1].v - 100 / ukD.variables.old_age_dependency.data.latest.value) < 1e-3);
const cnt = SP.plan(ukH, ukD, "deficit.total");
check("counter chart: dashed to this year's full-year figure, dot fixed (not ticking)", !cnt.moving && cnt.target && cnt.target.v === ukD.variables.deficit.data.total.t1.value);
check("readout reads like '2008: GBP 600 bn'", /^2008: GBP [0-9,.]+ (bn|tn)$/.test(SP.readout(SP.plan(ukH, ukD, "public_debt.total"), SP.plan(ukH, ukD, "public_debt.total").pts.filter(function (x) { return x.p === "2008"; })[0])));
check("negative full-year figures read as surplus, never with a minus sign", SP.amount("deficit.total", -5e11, "NOK") === "surplus NOK 500 bn" && SP.amount("net_interest.total", -2e9, "NOK") === "received NOK 2.0 bn");
check("path breaks at a gap (null is never bridged)", (SP.path([{ x: 0, v: 1 }, { x: 1, v: null }, { x: 2, v: 2 }], function (x) { return x; }, function (v) { return v; }).match(/M/g) || []).length === 2);
check("quarterly x: 2026-Q2 ends at 1 July 2026, the private debt anchor", Math.abs(SP.xOf({ freq: "Q", start: "2026-Q2" }, 0) - SP.fy(Date.UTC(2026, 6, 1))) < 1e-12 && SP.period({ freq: "Q", start: "1945-Q4" }, 1) === "1946-Q1");
/* fail loudly: a missing or inconsistent history file stops the build */
(function () {
  const os = require("os");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dc-hist-"));
  try {
    const src = path.join(root, "scripts", "debt-clock", "samples");
    fs.readdirSync(src).filter(function (f) { return /\.json$/.test(f); }).forEach(function (f) { fs.copyFileSync(path.join(src, f), path.join(tmp, f)); });
    fs.mkdirSync(path.join(tmp, "history"));
    slugs.filter(function (sl) { return sl !== "fi"; }).forEach(function (sl) { fs.copyFileSync(path.join(src, "history", sl + ".json"), path.join(tmp, "history", sl + ".json")); });
    let msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails when a history file is missing", /history\/fi\.json is missing/.test(msg), msg);
    const bad = JSON.parse(fs.readFileSync(path.join(src, "history", "fi.json"), "utf8"));
    bad.series["public_debt.total"].values[bad.series["public_debt.total"].values.length - 1] *= 1.02;
    fs.writeFileSync(path.join(tmp, "history", "fi.json"), JSON.stringify(bad));
    msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails when a chart's last point differs from the card", /public_debt\.total: ends 2025/.test(msg), msg);
    bad.series["public_debt.total"].values = [];
    fs.writeFileSync(path.join(tmp, "history", "fi.json"), JSON.stringify(bad));
    msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails on an empty series", /public_debt\.total: empty or malformed/.test(msg), msg);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });   /* only the folder made above */
  }
})();

/* Stage C: compare countries (compare.js + data/compare.json + /debt-clock/compare/) */
(function () {
  const CM = require("../debt-clock/compare.js");
  const SPc = require("../debt-clock/spark.js");
  const z = require("zlib");
  const cmpSrc = fs.readFileSync(path.join(root, "debt-clock", "compare.js"));
  const spSrc = fs.readFileSync(path.join(root, "debt-clock", "spark.js"));
  const gzC = z.gzipSync(cmpSrc, { level: 9 }).length, gzS = z.gzipSync(spSrc, { level: 9 }).length;
  check("compare.js is at most 8 KB gzipped (" + gzC + " bytes)", gzC <= 8192, gzC);
  check("spark.js with multi() is still at most 8 KB gzipped (" + gzS + " bytes)", gzS <= 8192, gzS);
  const doc = JSON.parse(fs.readFileSync(path.join(dataDir, "compare.json"), "utf8"));
  const cards = {}; slugs.forEach(function (sl) { cards[sl] = load(sl); });
  check("compare.json passes compare.validate against all 11 cards", CM.validate(doc, cards).length === 0, CM.validate(doc, cards).join("; "));
  check("compare.json copied byte for byte from the pipeline sample",
    fs.readFileSync(path.join(root, "scripts", "debt-clock", "samples", "compare.json"), "utf8") === fs.readFileSync(path.join(dataDir, "compare.json"), "utf8"));
  ["public_pct", "public_usd", "private_pct", "private_usd"].forEach(function (k) {
    check(k + ": all 11 countries present", slugs.every(function (sl) { return doc.series[k][sl] && doc.series[k][sl].values.length > 1; }));
  });
  /* palette contrast against the page background */
  function lum(hex) { return [1, 3, 5].map(function (i) { const c = parseInt(hex.substr(i, 2), 16) / 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }).reduce(function (a, c, i) { return a + c * [0.2126, 0.7152, 0.0722][i]; }, 0); }
  const bg = lum("#1d2021");
  check("6 line colours, each at least 3:1 against #1d2021", SPc.PAL.length === 6 && SPc.PAL.every(function (c) { return (lum(c) + 0.05) / (bg + 0.05) >= 3; }), SPc.PAL.join(","));
  /* hash */
  const h = CM.parseHash("#m=usd&c=ke,jp,zz,ke", slugs);
  check("parseHash keeps known slugs once and the measure", h.m === "usd" && h.c.join(",") === "ke,jp");
  check("parseHash falls back to % of GDP and FI, UK, US", JSON.stringify(CM.parseHash("#m=bad", slugs)) === JSON.stringify({ m: "pct", c: ["fi", "uk", "us"] }));
  check("parseHash caps at 6 countries", CM.parseHash("#c=" + slugs.join(","), slugs).c.length === 6);
  check("makeHash round trips", CM.makeHash(h) === "#m=usd&c=ke,jp" && JSON.stringify(CM.parseHash(CM.makeHash(h), slugs)) === JSON.stringify(h));
  /* axis helpers */
  const tk = SPc.ticks(0, 118000, 4);
  check("ticks: round steps from 0", tk[0] === 0 && tk.every(function (t, i) { return i === 0 || t > tk[i - 1]; }) && tk.length >= 3, tk.join(","));
  const nd = SPc.nudge([100, 104, 106, 200], 12);
  check("nudge keeps end labels at least 12 px apart", nd.slice().sort(function (a, b) { return a - b; }).every(function (v, i, a) { return i === 0 || v - a[i - 1] >= 11.999; }), nd.join(","));
  /* readout, summary, table, notes */
  const lnsP = CM.lines(doc, "public", { m: "pct", c: ["fi", "uk", "us"] });
  check("readout names every shown country, 'no data' before the US series starts", /^1995: Finland [0-9.]+% · UK [0-9.]+% · US no data$/.test(CM.readout(lnsP, 1995, "pct")), CM.readout(lnsP, 1995, "pct"));
  check("summary names each country with its first and last official year", /Finland: 1980 .* to 2025 .*UK: .*US: 2001 /.test(CM.summary(lnsP, "public", "pct")));
  const tb = CM.table(lnsP, "public", "pct");
  check("table has one column per shown country plus the year", (tb.match(/<th scope="col">/g) || []).length === 4);
  const lnsK = CM.lines(doc, "private", { m: "pct", c: ["fi", "ke"] });
  check("Kenya private line is dotted with the substitute warning", lnsK[1].dotted && /Substitute source/.test(lnsK[1].warn) && /Kenya: IMF Global Debt Database/.test(CM.notes(doc, "private", { m: "pct", c: ["fi", "ke"] }, lnsK).join(" ")));
  check("USD notes say no inflation adjustment", /Not adjusted for inflation/.test(CM.notes(doc, "public", { m: "usd", c: ["fi"] }, CM.lines(doc, "public", { m: "usd", c: ["fi"] })).join(" ")));
  check("compare.js uses no storage or cookies", !/localStorage|sessionStorage|document\.cookie|indexedDB/.test(String(cmpSrc)));
  /* page */
  const cp = fs.readFileSync(path.join(root, "debt-clock", "compare", "index.html"), "utf8");
  check("compare page: two chart boxes, public and private", cp.indexOf('id="cx-public"') !== -1 && cp.indexOf('id="cx-private"') !== -1);
  check("compare page loads spark.js then compare.js", cp.indexOf("/debt-clock/spark.js") !== -1 && cp.indexOf("/debt-clock/spark.js") < cp.indexOf("/debt-clock/compare.js"));
  check("compare page has the read counter slug", /data-slug="debt-clock"/.test(cp) && CC.pageSlugs(root).indexOf("debt-clock") !== -1);
  check("compare page has a data table control per chart", (cp.match(/Show data table/g) || []).length === 2);
  check("compare page lists 11 country checkboxes", (cp.match(/type="checkbox"/g) || []).length === 11);
  check("compare page has no figures in the markup before JS (no digits in chart boxes)", !/id="cx-public"[^>]*>[^<]*\d/.test(cp));
  check("sitemap lists /debt-clock/compare/", fs.readFileSync(path.join(root, "sitemap.xml"), "utf8").indexOf("/debt-clock/compare/") !== -1);
  check("hub links to /debt-clock/compare/", fs.readFileSync(path.join(root, "debt-clock", "index.html"), "utf8").indexOf('href="/debt-clock/compare/"') !== -1);
  check("Economics hub links to /debt-clock/compare/", fs.readFileSync(path.join(root, "economics", "index.html"), "utf8").indexOf('href="/debt-clock/compare/"') !== -1);
  check("each country page links to /debt-clock/compare/", slugs.every(function (sl) { return fs.readFileSync(path.join(root, "debt-clock", sl, "index.html"), "utf8").indexOf('href="/debt-clock/compare/"') !== -1; }));
  /* fail loudly */
  const os = require("os");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "dc-cmp-"));
  try {
    const src = path.join(root, "scripts", "debt-clock", "samples");
    fs.readdirSync(src).filter(function (f) { return /\.json$/.test(f) && f !== "compare.json"; }).forEach(function (f) { fs.copyFileSync(path.join(src, f), path.join(tmp, f)); });
    fs.mkdirSync(path.join(tmp, "history"));
    fs.readdirSync(path.join(src, "history")).forEach(function (f) { fs.copyFileSync(path.join(src, "history", f), path.join(tmp, "history", f)); });
    let msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails when compare.json is missing", /compare\.json is missing/.test(msg), msg);
    const bad = JSON.parse(JSON.stringify(doc));
    delete bad.series.private_pct.se;
    fs.writeFileSync(path.join(tmp, "compare.json"), JSON.stringify(bad));
    msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails when a country is missing from a series", /private_pct se: missing/.test(msg), msg);
    const bad2 = JSON.parse(JSON.stringify(doc));
    const fiP = bad2.series.public_pct.fi; fiP.values[+fiP.last_official - fiP.start] += 1;
    fs.writeFileSync(path.join(tmp, "compare.json"), JSON.stringify(bad2));
    msg = "";
    try { B.load(tmp); } catch (e) { msg = e.message; }
    check("build fails when public % of GDP differs from the card", /public_pct fi: .* differs from the card/.test(msg), msg);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });   /* only the folder made above */
  }
})();

if (failed) { console.error(failed + " failed"); process.exit(1); }
console.log("All debt clock tests passed.");
