#!/usr/bin/env node
/* Build the debt clock pages (team-ops #143) from the pipeline's data files.

     node scripts/build-debt-clock.js                  copy data + write pages
     node scripts/build-debt-clock.js --data <dir>     take the data from <dir>
     node scripts/build-debt-clock.js --check          write nothing; exit 1 if
                                                       pages, data or sitemap are stale

   Data: index.json plus one <slug>.json per country, schema 1.1.0, and one
   history/<slug>.json per country for the sparklines, schema 1.2.0 (additive).
   (scripts/debt-clock/schema/). Default source: scripts/debt-clock/samples
   (Luku's files, PR #36) until the weekly pipeline (#144) writes its own.
   The files are copied byte for byte to debt-clock/data/, which the browser reads.
   Pages: debt-clock/index.html (hub) and debt-clock/<slug>/index.html. They hold
   no figures: names, links and source names only; clock.js reads the numbers.
   Consent markup comes from scripts/consent-snippets.js, the same component as
   every other page. Not deployed (scripts/ is in hosting.ignore). */
const fs = require("fs");
const path = require("path");
const S = require("./consent-snippets.js");
const Core = require("../debt-clock/clock-core.js");
const Spark = require("../debt-clock/spark.js");
const Compare = require("../debt-clock/compare.js");

const root = path.resolve(__dirname, "..");
const SITE = "https://ellyokinyo.com";
const OUT = path.join(root, "debt-clock");
const esc = Core.esc;

function args(argv) {
  const o = { check: false, data: path.join(root, "scripts", "debt-clock", "samples") };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--check") o.check = true;
    else if (argv[i] === "--data") o.data = path.resolve(argv[++i] || "");
    else throw new Error("unknown argument " + argv[i]);
  }
  return o;
}

function load(dir) {
  const idx = JSON.parse(fs.readFileSync(path.join(dir, "index.json"), "utf8"));
  if (idx.schema_version !== Core.SCHEMA) throw new Error("index.json schema_version is not " + Core.SCHEMA);
  const countries = idx.countries.map(function (e) {
    if (!/^[a-z]{2}$/.test(e.slug) || e.file !== e.slug + ".json") throw new Error("index.json: bad slug or file for " + e.name);
    const raw = fs.readFileSync(path.join(dir, e.file), "utf8");
    const data = JSON.parse(raw);
    const errs = Core.validate(data);
    if (errs.length) throw new Error(e.file + ": " + errs.join("; "));
    if (data.country.slug !== e.slug) throw new Error(e.file + ": country.slug is " + data.country.slug);
    /* History file for the sparklines (schema 1.2.0, additive). Missing or inconsistent = build fails. */
    const hp = path.join(dir, "history", e.file);
    if (!fs.existsSync(hp)) throw new Error("history/" + e.file + " is missing (run python3 -m debt_clock.history in scripts/debt-clock)");
    const histRaw = fs.readFileSync(hp, "utf8");
    const hist = JSON.parse(histRaw);
    const herrs = Spark.validate(hist, e.slug).concat(Spark.ends(hist, data));
    if (herrs.length) throw new Error("history/" + e.file + ": " + herrs.join("; "));
    return { entry: e, data: data, raw: raw, histRaw: histRaw, thin: (data.country.notes || []).length > 0 };
  });
  /* Comparison file for /debt-clock/compare/ (schema 1.2.0). Missing or inconsistent = build fails. */
  const cp = path.join(dir, "compare.json");
  if (!fs.existsSync(cp)) throw new Error("compare.json is missing (run python3 -m debt_clock.compare in scripts/debt-clock)");
  const compareRaw = fs.readFileSync(cp, "utf8");
  const cards = {};
  countries.forEach(function (c) { cards[c.entry.slug] = c.data; });
  const cerrs = Compare.validate(JSON.parse(compareRaw), cards);
  if (cerrs.length) throw new Error("compare.json: " + cerrs.join("; "));
  return { indexRaw: fs.readFileSync(path.join(dir, "index.json"), "utf8"), indexGeneratedAt: idx.generated_at, countries: countries, compareRaw: compareRaw };
}

function sources(countries) {
  const seen = {}, out = [];
  countries.forEach(function (c) {
    Object.keys(c.data.variables).forEach(function (k) {
      (c.data.variables[k].attribution || []).forEach(function (a) {
        if (seen[a.text]) return;
        seen[a.text] = 1;
        out.push(a);
      });
    });
    ["to_eur", "to_usd"].forEach(function (k) {
      const r = c.data.fx[k];
      if (r && r.value !== null && r.source_name && !seen[r.source_name]) { seen[r.source_name] = 1; out.push({ text: "Source: " + r.source_name + ".", url: r.source_url }); }
    });
  });
  return out;
}

function links(countries, current, nojs) {
  return '<nav class="country-links"' + (nojs ? " data-nojs" : "") + ' aria-label="All countries"><ul>' +
    countries.map(function (c) {
      const n = c.data.country.name;
      return '<li><a href="/debt-clock/' + c.entry.slug + '/"' + (c.entry.slug === current ? ' aria-current="page"' : "") + ">" + esc(n) +
        (c.thin ? ' <span class="thin-tag">(thinner data)</span>' : "") + "</a></li>";
    }).join("") + "</ul></nav>";
}

function combobox(countries, current) {
  const cur = countries.filter(function (c) { return c.entry.slug === current; })[0];
  const name = cur ? cur.data.country.name : "";
  return '<div class="cbx" hidden>' +
    '<label class="ctl-label" for="cbx-input">Country</label>' +
    '<div class="cbx-field"><input id="cbx-input" class="cbx-input" type="text" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="cbx-list" autocomplete="off" spellcheck="false" placeholder="Type or choose a country" aria-describedby="cbx-help" value="' + esc(name) + '" data-current="' + esc(name) + '">' +
    '<button type="button" class="cbx-toggle" tabindex="-1" aria-label="Show all countries" aria-controls="cbx-list" aria-expanded="false">▾</button></div>' +
    '<span class="sr-only" id="cbx-help">Type to filter, use the arrow keys to move and Enter to open the country page.</span>' +
    '<ul class="cbx-list" id="cbx-list" role="listbox" aria-label="Countries" hidden>' +
    countries.map(function (c) {
      const n = c.data.country.name, s = c.entry.slug;
      return '<li role="option" id="cbx-opt-' + s + '" data-slug="' + s + '" data-name="' + esc(n) + '" data-href="/debt-clock/' + s + '/" aria-selected="' + (s === current) + '">' +
        esc(n) + (c.thin ? ' <span class="thin-tag">(thinner data)</span>' : "") + "</li>";
    }).join("") +
    '</ul><p class="cbx-empty" hidden>No country matches.</p><p class="sr-only cbx-status" role="status" aria-live="polite"></p></div>';
}

const METHOD =
  '<section class="prose" id="method" aria-labelledby="h-method">\n' +
  '<h2 id="h-method">How the clock works</h2>\n' +
  "<p>The clock moves between published figures. Each ticking number starts at the latest official figure and moves in a straight line toward the next official projection. The calculation runs in your browser, from a data file on this site. It is an estimate, not a live reading.</p>\n" +
  "<p><strong>Per-person figures</strong> divide the total by the UN population. <strong>Yearly counters</strong> (deficit, interest, pension contributions) start at zero on 1 January and add up the projected annual total across the year so far. A negative yearly figure is shown as a surplus or as interest received, never with a minus sign. <strong>Not available</strong> means no reliable figure exists for that country in the sources used; the page never fills the gap with a guess. A figure that has gone about 18 months without a new official number stops moving and says so.</p>\n" +
  "<p><strong>Currency.</strong> The default is each country’s national currency. EUR and USD use the European Central Bank reference rate, shown under the toggle with its date.</p>\n" +
  "<p><strong>Motion.</strong> If your device asks for reduced motion, the clocks do not tick; use the button above to start or stop them at any time. Screen readers get a plain-text value for each clock.</p>\n" +
  "<p>Figures marked Estimate are the author’s calculations from the sources listed.</p>\n" +
  '<div id="detail-country">\n' +
  "<p><strong>Charts.</strong> Under each figure a small chart shows its official history in the national currency, from the source named under it. The solid line joins the official figures. The dashed end is the path the clock follows to its next target, and the dot marks now; it stops when ticking is paused. A figure that does not move shows a dot at its latest official value. Tap or drag on a chart, or use the arrow keys, to read one period. Nothing is filled in: each chart starts where its source starts.</p>\n" +
  '<h3 class="h-sub2">Figures that do not move</h3>\n<div id="static-list"><noscript>Needs JavaScript.</noscript></div>\n' +
  '<h3 class="h-sub2">Each figure in detail</h3>\n<div id="each-figure"><noscript>Needs JavaScript. The data file is <a href="/debt-clock/data/SLUG.json">/debt-clock/data/SLUG.json</a>.</noscript></div>\n</div>\n' +
  "</section>";
const METHOD_HUB = METHOD.replace(/\n<div id="detail-country">[\s\S]*?<\/div>\n<\/section>/, "\n</section>");

function sourcesSection(list) {
  return '<section class="prose" id="sources" aria-labelledby="h-src">\n<h2 id="h-src">Sources</h2>\n<ul>' +
    list.map(function (a) {
      const u = /^https:\/\//.test(a.url || "") ? a.url : "";
      return "<li>" + esc(a.text) + (u ? ' <a href="' + esc(u) + '" target="_blank" rel="noopener">' + esc(u) + "</a>" : "") + "</li>";
    }).join("") + "</ul>\n<p>Code and data method: <a href=\"https://github.com/eokinyo/EllyOkinyo/tree/main/scripts/debt-clock\" target=\"_blank\" rel=\"noopener\">scripts/debt-clock in the site repository</a>.</p>\n</section>";
}

function page(o) {
  return [
    "<!DOCTYPE html>",
    '<html lang="en">',
    "<head>",
    '<meta charset="UTF-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
    S.HEAD,
    "<title>" + esc(o.title) + " — Elly Okinyo</title>",
    '<meta name="description" content="' + esc(o.desc) + '">',
    '<link rel="canonical" href="' + SITE + o.url + '">',
    '<meta property="og:site_name" content="Elly Okinyo">',
    '<meta property="og:title" content="' + esc(o.title) + '">',
    '<meta property="og:description" content="' + esc(o.desc) + '">',
    '<meta property="og:type" content="website">',
    '<meta property="og:url" content="' + SITE + o.url + '">',
    '<meta property="og:image" content="' + SITE + '/og/debt-clock.png">',
    '<meta property="og:image:type" content="image/png">',
    '<meta property="og:image:width" content="1200">',
    '<meta property="og:image:height" content="630">',
    '<meta property="og:image:alt" content="' + esc(o.title) + ' — Elly Okinyo">',
    '<meta name="twitter:card" content="summary_large_image">',
    '<meta name="twitter:image" content="' + SITE + '/og/debt-clock.png">',
    '<link rel="icon" href="/elly.jpg" type="image/jpeg">',
    '<link rel="preconnect" href="https://fonts.googleapis.com">',
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
    '<link href="https://fonts.googleapis.com/css2?family=Inconsolata:wght@400;500;600;700;800&amp;display=swap" rel="stylesheet">',
    '<link rel="stylesheet" href="/debt-clock/debt-clock.css">',
    "</head>",
    "<body>",
    S.BANNER,
    '<header class="top">',
    '  <a class="site-name" href="/">Elly Okinyo</a>',
    '  <a class="back" href="/">← Home</a>',
    "</header>",
    o.body,
    '<footer class="foot">',
    '  <a href="' + o.footLink[0] + '">' + o.footLink[1] + "</a>",
    '  <span>© 2026 Elly Okinyo · <a href="/">ellyokinyo.com</a></span>',
    "  " + S.FOOT_P,
    "</footer>",
    o.scripts,
    '<script src="/counter.js" data-slug="debt-clock" defer></script>',
    "</body>",
    "</html>",
    ""
  ].join("\n");
}


function formatAsOf(iso) {
  return Core.day(iso);
}

function primarySourcesInline(list) {
  const names = [];
  const seen = {};
  list.forEach(function (a) {
    const t = String(a.text || "").replace(/^Source:\s*/i, "").replace(/\.$/, "").trim();
    const short = t.split(/[,;\(]/)[0].trim();
    if (!short || seen[short]) return;
    seen[short] = 1;
    names.push({ label: short, url: /^https:\/\//.test(a.url || "") ? a.url : "" });
  });
  return names.slice(0, 6).map(function (s) {
    return s.url ? '<a href="' + esc(s.url) + '" target="_blank" rel="noopener">' + esc(s.label) + "</a>" : esc(s.label);
  }).join(" · ");
}

function freshnessBar(asOf, srcList) {
  const srcs = primarySourcesInline(srcList);
  return '<div class="freshness-bar" role="region" aria-label="Data freshness and primary sources">' +
    '<span class="freshness-stamp">Data as of ' + esc(asOf) + "</span>" +
    (srcs ? '<span class="freshness-sources">Primary sources: ' + srcs + ' · <a href="#sources">Full list</a></span>' : "") +
    "</div>";
}

function shareCiteBar(mode, countries, current, asOf) {
  const curObj = countries.filter(function (c) { return c.entry.slug === current; })[0] || countries[0];
  const curSlug = curObj ? curObj.entry.slug : "fi";
  const curName = curObj ? curObj.data.country.name : "Finland";
  const defaultCite = 'Okinyo, Elly. "' + curName + ' Sovereign Debt Clock." ellyokinyo.com. Data as of ' + asOf + ". " + SITE + "/debt-clock/?country=" + curSlug;
  const selectHtml = mode === "hub"
    ? '<label class="sr-only" for="snap-country">Choose country snapshot</label><select id="snap-country" class="share-cite-select">' +
      countries.map(function (c) {
        return '<option value="' + c.entry.slug + '" data-iso3="' + esc(c.entry.iso3) + '"' + (c.entry.slug === curSlug ? " selected" : "") + ">" + esc(c.data.country.name) + "</option>";
      }).join("") + "</select>"
    : "";
  return '<section class="share-cite" id="share-cite-bar" data-mode="' + esc(mode) + '" data-country="' + esc(curSlug) + '" data-country-name="' + esc(curName) + '" data-asof="' + esc(asOf) + '" aria-labelledby="h-share-cite">' +
    '<div class="share-cite-head">' +
    '<h2 class="share-cite-title" id="h-share-cite">Share or cite snapshot</h2>' +
    '<div class="share-cite-actions">' + selectHtml +
    '<button type="button" class="btn" id="btn-copy-link">Copy share link</button>' +
    '<button type="button" class="btn" id="btn-copy-cite">Copy citation</button>' +
    "</div></div>" +
    '<p class="share-cite-preview" id="cite-preview">' + esc(defaultCite) + "</p>" +
    '<p class="share-cite-status" id="share-cite-status" role="status" aria-live="polite"></p>' +
    "</section>";
}

const RELATED_ANALYSIS =
  '<section class="prose" id="related-analysis" aria-labelledby="h-related">\n' +
  '<h2 id="h-related">Related analysis</h2>\n' +
  '<ul class="related-list">' +
  '<li class="related-item"><a href="/writing/global-public-debt-2026.html">Global public debt heads past 100% of GDP, and the interest bill now drives it</a><p class="related-meta">Economics · 23 Oct 2026</p></li>' +
  '<li class="related-item"><a href="/writing/ai-long-bonds-2026.html">AI firms are now borrowing at the long end of the bond market</a><p class="related-meta">Economics · 18 Nov 2026</p></li>' +
  '<li class="related-item"><a href="/writing/finland-inflation-cushion-2026.html">Finland’s inflation cushion: 2.7% against the euro area’s 3.8%</a><p class="related-meta">Economics · 29 Oct 2026</p></li>' +
  '<li class="related-item"><a href="/writing/household-incomes-2026.html">Household incomes fell as the economy kept growing</a><p class="related-meta">Economics · 30 Nov 2026</p></li>' +
  "</ul>\n</section>";

const COMPARE_LINK = '<p class="cmp-link"><a href="/debt-clock/compare/">Compare countries: public and private debt over time →</a></p>';
const LEDE = "Public and private debt, country by country. The clocks move between published figures, so every number is an estimate and says where it comes from.";

function hub(countries, src, indexGeneratedAt) {
  const asOf = formatAsOf(indexGeneratedAt);
  return page({
    title: "Debt clock", url: "/debt-clock/",
    desc: "Public and private debt for " + countries.length + " countries, moving between official figures. Every number is an estimate with its date and source.",
    footLink: ["#top", "← Back to top"],
    body: '<main class="wrap" id="top">\n<p class="kicker">Debt clock</p>\n<h1>Debt clock</h1>\n<p class="lede">' + LEDE + "</p>\n" +
      freshnessBar(asOf, src) + "\n" +
      '<div class="controls">' + combobox(countries, "") + "</div>\n" +
      '<section class="hub-snapshot" id="hub-snapshot" aria-live="polite" hidden></section>\n' +
      shareCiteBar("hub", countries, "fi", asOf) + "\n" +
      '<h2 class="h-sub">All countries</h2>\n' + links(countries, "", false) + "\n" + COMPARE_LINK + "\n" + RELATED_ANALYSIS + "\n" + METHOD_HUB + "\n" + sourcesSection(src) + "\n</main>",
    scripts: '<script src="/debt-clock/combobox.js" defer></script>\n<script src="/debt-clock/clock-core.js" defer></script>\n<script src="/debt-clock/snapshot-share.js" defer></script>'
  });
}

function countryPage(c, countries) {
  const n = c.data.country.name, s = c.entry.slug, cSrc = sources([c]), asOf = formatAsOf(c.data.generated_at);
  return page({
    title: n + " debt clock", url: "/debt-clock/" + s + "/",
    desc: "Public and private debt for " + n + ", moving between official figures, with the deficit, interest and pension indicators. Every number is an estimate with its date and source.",
    footLink: ["/debt-clock/", "← All countries"],
    body: '<main class="wrap" id="top" data-country="' + s + '">\n' +
      '<p class="kicker"><a href="/debt-clock/">Debt clock</a> · ' + esc(n) + "</p>\n<h1>" + esc(n) + " debt clock</h1>\n" +
      '<p class="lede">' + LEDE + "</p>\n" +
      freshnessBar(asOf, cSrc) + "\n" +
      '<div class="controls">\n' + combobox(countries, s) + "\n" + links(countries, s, true) + "\n" +
      '<div id="controls" hidden><div class="ctl-row"><div><span class="ctl-label" id="lbl-cur">Currency</span>' +
      '<ul class="pills" id="cur-pills" role="group" aria-labelledby="lbl-cur"></ul></div>' +
      '<button type="button" class="btn" id="pause" aria-pressed="false">Pause ticking</button></div>' +
      '<p class="rate-note" id="rate-note"></p></div>\n</div>\n' +
      '<p class="sr-only" id="live" role="status" aria-live="polite"></p>\n' +
      '<div class="thin-note" id="thin" hidden><span class="badge-status" style="margin-right:8px">Thinner data</span><span id="thin-text"></span></div>\n' +
      '<noscript><p class="thin-note">The clocks need JavaScript: they are computed in your browser from the data file <a href="/debt-clock/data/' + s + '.json">/debt-clock/data/' + s + ".json</a>.</p></noscript>\n" +
      '<section aria-labelledby="h-clocks"><h2 class="sr-only" id="h-clocks">Debt clocks</h2><div class="grid2 clocks" id="clocks"></div></section>\n' +
      '<h2 class="h-sub" id="h-ind">Indicators</h2>\n<div class="grid2" id="indicators"></div>\n' +
      '<p class="data-note" id="generated"></p>\n' + shareCiteBar("country", countries, s, asOf) + "\n" + COMPARE_LINK + "\n" + RELATED_ANALYSIS + "\n" + METHOD.replace(/SLUG/g, s) + "\n" +
      '<details class="hist" id="history-tables"><summary>History data (tables)</summary><div id="history-body"><p>One table per chart, built from the history data file <a href="/debt-clock/data/history/' + s + '.json">/debt-clock/data/history/' + s + ".json</a>.</p></div></details>\n" +
      sourcesSection(cSrc) + "\n</main>",
    scripts: '<script src="/debt-clock/combobox.js" defer></script>\n<script src="/debt-clock/clock-core.js" defer></script>\n<script src="/debt-clock/spark.js" defer></script>\n<script src="/debt-clock/clock.js" defer></script>\n<script src="/debt-clock/snapshot-share.js" defer></script>'
  });
}

function comparePage(countries) {
  const chips = countries.map(function (c) {
    return '<label class="chip"><input type="checkbox" name="c" value="' + c.entry.slug + '"><span>' + esc(c.data.country.name) + "</span></label>";
  }).join("");
  function chart(k, title) {
    return '<section class="cx-sec" aria-labelledby="h-' + k + '"><h2 class="h-sub" id="h-' + k + '">' + title + "</h2>\n" +
      '<figure class="cx-fig"><div class="cx-box" id="cx-' + k + '"><noscript><p class="na-reason">The chart needs JavaScript. The data file is <a href="/debt-clock/data/compare.json">/debt-clock/data/compare.json</a>.</p></noscript></div>' +
      '<figcaption><p class="cx-read" id="cx-' + k + '-read" aria-live="polite"></p><div class="cx-notes" id="cx-' + k + '-notes"></div></figcaption></figure>\n' +
      '<details class="hist"><summary>Show data table</summary><div class="cx-tbl" id="cx-' + k + '-table" tabindex="0" role="region" aria-label="' + title + ', data table"></div></details></section>';
  }
  return page({
    title: "Compare countries: debt clock", url: "/debt-clock/compare/",
    desc: "Public and private debt over time for up to six of " + countries.length + " countries, as a share of GDP or in US dollars per person, from official sources.",
    footLink: ["/debt-clock/", "← All countries"],
    body: '<main class="wrap" id="top" data-compare>\n<p class="kicker"><a href="/debt-clock/">Debt clock</a> · Compare</p>\n<h1>Compare countries</h1>\n' +
      '<p class="lede">Public and private debt over time, side by side. Official figures only: each line starts where its source starts and nothing is filled in.</p>\n' +
      '<div class="controls" id="cx-controls" hidden>' +
      '<div><span class="ctl-label" id="lbl-m">Measure</span><ul class="pills" id="cx-measure" role="group" aria-labelledby="lbl-m">' +
      '<li><button type="button" class="nav-item" data-m="pct" aria-pressed="true">% of GDP</button></li><li><button type="button" class="nav-item" data-m="usd" aria-pressed="false">USD per person</button></li></ul></div>' +
      '<fieldset class="chips" id="cx-countries"><legend class="ctl-label">Countries <span id="cx-count"></span></legend>' + chips + "</fieldset></div>\n" +
      '<p class="sr-only" id="live" role="status" aria-live="polite"></p>\n' +
      chart("public", "Public debt") + "\n" + chart("private", "Private debt") + "\n" +
      '<section class="prose" id="sources" aria-labelledby="h-src"><h2 id="h-src">Sources</h2><ul>' +
      "<li>Public debt and exchange rates: International Monetary Fund, World Economic Outlook, October 2026 (general government gross debt; GDP in national currency and in US dollars).</li>" +
      "<li>Private debt: Bank for International Settlements, total credit to the private non-financial sector (households and non-financial companies). Kenya: IMF Global Debt Database.</li>" +
      "<li>Population: United Nations, World Population Prospects 2024, 1 July population.</li>" +
      '</ul><p>Data file: <a href="/debt-clock/data/compare.json">/debt-clock/data/compare.json</a>, with each source\u2019s request address and retrieval date.</p></section>\n</main>',
    scripts: '<script src="/debt-clock/spark.js" defer></script>\n<script src="/debt-clock/compare.js" defer></script>'
  });
}

function sitemapWith(xml, urls) {
  let out = xml;
  const eol = xml.indexOf("\r\n") !== -1 ? "\r\n" : "\n";
  urls.forEach(function (u) {
    if (out.indexOf("<loc>" + SITE + u + "</loc>") === -1) out = out.replace("</urlset>", ["  <url>", "    <loc>" + SITE + u + "</loc>", "  </url>", "</urlset>"].join(eol));
  });
  return out;
}

function plan(o) {
  const d = load(o.data);
  const files = {};
  files["debt-clock/data/index.json"] = d.indexRaw;
  d.countries.forEach(function (c) { files["debt-clock/data/" + c.entry.file] = c.raw; files["debt-clock/data/history/" + c.entry.file] = c.histRaw; });
  files["debt-clock/index.html"] = hub(d.countries, sources(d.countries), d.indexGeneratedAt);
  d.countries.forEach(function (c) { files["debt-clock/" + c.entry.slug + "/index.html"] = countryPage(c, d.countries); });
  files["debt-clock/data/compare.json"] = d.compareRaw;
  files["debt-clock/compare/index.html"] = comparePage(d.countries);
  const sm = path.join(root, "sitemap.xml");
  files["sitemap.xml"] = sitemapWith(fs.readFileSync(sm, "utf8"), ["/debt-clock/", "/debt-clock/compare/"].concat(d.countries.map(function (c) { return "/debt-clock/" + c.entry.slug + "/"; })));
  return files;
}

function main(argv) {
  let o;
  try { o = args(argv); } catch (e) { console.error("build-debt-clock: " + e.message); return 2; }
  let files;
  try { files = plan(o); } catch (e) { console.error("build-debt-clock: " + e.message); return 1; }
  /* Line endings do not count: with core.autocrlf=true (Elly's Windows PC) git
     may check the generated files out with CRLF. --check compares with CRLF
     read as LF; a real write keeps the file's own line endings. */
  function lf(t) { return t.replace(/\r\n/g, "\n"); }
  function same(rel, want) {
    const p = path.join(root, rel);
    if (!fs.existsSync(p)) return false;
    const have = fs.readFileSync(p, "utf8");
    return o.check ? lf(have) === lf(want) : have === want;
  }
  const stale = Object.keys(files).filter(function (rel) { return !same(rel, files[rel]); });
  if (o.check) {
    if (stale.length) { console.error("Debt clock check failed. Stale or missing: " + stale.join(", ") + "\nRun node scripts/build-debt-clock.js"); return 1; }
    console.log("Debt clock check passed. " + Object.keys(files).length + " files up to date.");
    return 0;
  }
  stale.forEach(function (rel) {
    const p = path.join(root, rel);
    fs.mkdirSync(path.dirname(p), { recursive: true });
    const before = fs.existsSync(p) ? fs.readFileSync(p, "utf8") : "";
    const keepCrlf = before.indexOf("\r\n") !== -1 && files[rel].indexOf("\r\n") === -1;
    fs.writeFileSync(p, keepCrlf ? files[rel].replace(/\n/g, "\r\n") : files[rel]);
  });
  console.log("Debt clock built. " + stale.length + " of " + Object.keys(files).length + " files written.");
  return 0;
}

if (require.main === module) process.exitCode = main(process.argv.slice(2));
module.exports = { plan: plan, load: load, main: main };
