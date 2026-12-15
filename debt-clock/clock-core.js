/* Debt clock core (team-ops #143): pure functions, no DOM, no storage.
   Reads one country file in the pipeline's schema 1.1.0
   (scripts/debt-clock/schema/debt_clock.schema.json) and turns it into values
   and HTML strings. Every figure comes from that file; nothing is hard-coded.
   Used by clock.js in the browser and by scripts/test-debt-clock.js in Node. */
(function (root) {
  "use strict";
  var SCHEMA = "1.1.0";
  /* Ciru's stale rule (spec item 9): stop moving about 18 months after the
     last official figure; the number freezes and says so. */
  var STALE_MS = 548 * 24 * 3600 * 1000;
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

  function isGap(x) { return !x || x.value === null; }
  function ms(iso) { return Date.parse(iso); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function safeUrl(u) { return /^https:\/\//.test(String(u || "")) ? String(u) : ""; }
  function day(iso) {
    var d = new Date(iso);
    if (isNaN(d)) return esc(iso);
    return d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  /* The last day covered by a period: "2025" -> 31 December 2025. */
  function periodEndText(p) { return p && p.period_end ? day(p.period_end + "T00:00:00Z") : esc(p && p.period); }
  var SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  /* Card date, short form as in the Stage A wireframe: "31 Dec 2025". */
  function shortDay(iso) {
    var d = new Date(iso);
    return isNaN(d) ? esc(iso) : d.getUTCDate() + " " + SHORT[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  function shortEnd(p) { return p && p.period_end ? shortDay(p.period_end + "T00:00:00Z") : esc(p && p.period); }

  /* Ticking stock: t0 + rate * (now - t0.anchor), clamped to [t0, t1]; static t0 if t1 or the rate is a gap.
     Returns {value, state: "ticking"|"static"|"ended"|"stale", at}. */
  function seriesAt(s, now) {
    var t0 = s.t0, a0 = ms(t0.anchor);
    if (isGap(s.t1) || isGap(s.rate_per_second)) return { value: t0.value, state: "static" };
    var a1 = ms(s.t1.anchor), end = Math.min(a1, a0 + STALE_MS);
    var t = Math.max(a0, Math.min(now, end));
    var v = t0.value + s.rate_per_second.value * (t - a0) / 1000;
    var state = now >= a0 + STALE_MS && a0 + STALE_MS <= a1 ? "stale" : (now >= a1 ? "ended" : "ticking");
    return { value: v, state: state };
  }
  /* Yearly counter: rate * (now - t0.anchor), now clamped to [t0.anchor, t1.anchor]. */
  function counterAt(s, now) {
    var a0 = ms(s.t0.anchor), a1 = ms(s.t1.anchor);
    var t = Math.max(a0, Math.min(now, a1));
    return { value: s.rate_per_second.value * (t - a0) / 1000, state: now >= a1 ? "ended" : (now < a0 ? "static" : "ticking") };
  }

  /* Currency: national is canonical; EUR/USD multiply by the dated ECB rate in fx. */
  function currencies(fx) {
    return (fx.options || ["national"]).filter(function (o) {
      return o === "national" || (o === "eur" && !isGap(fx.to_eur)) || (o === "usd" && !isGap(fx.to_usd));
    });
  }
  function rateFor(fx, cur) {
    if (cur === "eur") return isGap(fx.to_eur) ? null : fx.to_eur;
    if (cur === "usd") return isGap(fx.to_usd) ? null : fx.to_usd;
    return null;
  }
  function code(fx, cur) { return cur === "eur" ? "EUR" : cur === "usd" ? "USD" : fx.national_currency; }
  function convert(v, fx, cur) {
    if (cur === "national") return v;
    var r = rateFor(fx, cur);
    return r ? v * r.value : null;
  }

  function fmt(v, dec) {
    return Number(v).toLocaleString("en-GB", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }
  /* Short words for screen readers, so a long number is read as "249.1 billion". */
  function words(v) {
    var a = Math.abs(v), u = [[1e12, "trillion"], [1e9, "billion"], [1e6, "million"]];
    for (var i = 0; i < u.length; i++) if (a >= u[i][0]) return fmt(v / u[i][0], 1) + " " + u[i][1];
    return fmt(v, 0);
  }

  function inputsById(data) {
    var m = {};
    (data.inputs || []).forEach(function (i) { m[i.id] = i; });
    return m;
  }
  function firstInput(data, point) {
    var m = inputsById(data), ids = (point && point.input_ids) || [];
    for (var i = 0; i < ids.length; i++) if (m[ids[i]]) return m[ids[i]];
    return (data.inputs || [])[0] || null;
  }
  var BASIS = {
    official_projection: "the official projection",
    trend_continuation: "the pace of the past year continuing (no official forecast exists)",
    carried_forward: "the last published year, carried forward unchanged"
  };

  /* The source line under every number: attribution links from the file. */
  function sourceLine(v) {
    var parts = (v.attribution || []).map(function (a) {
      var u = safeUrl(a.url);
      return u ? '<a href="' + esc(u) + '" target="_blank" rel="noopener">' + esc(a.source_name) + "</a>" : esc(a.source_name);
    });
    return '<p class="fig-src">Source: ' + (parts.join(" · ") || "not stated") + "</p>";
  }
  /* One entry of "Each figure in detail" (Stage A): the definition, the vintage
     strings, the scope warnings, the method line and every input. */
  function details(label, v, method, vintages) {
    var h = '<details class="fig-more" data-detail="' + esc(v.id || "") + '"><summary>' + esc(label) + "</summary><p>" + esc(v.definition) + "</p>";
    (vintages || []).forEach(function (t) { h += '<p class="fig-note">Vintage: ' + esc(t) + "</p>"; });
    if (method) h += '<p class="fig-note">' + method + "</p>";
    (v.warnings || []).forEach(function (w) { h += '<p class="fig-note">' + esc(w.detail) + "</p>"; });
    var ins = (v.data && v.data.inputs) || [];
    if (ins.length) {
      h += '<ul class="fig-inputs">';
      ins.forEach(function (i) {
        var u = safeUrl(i.source_url);
        h += "<li>" + esc(i.label) + ": " + esc(fmt(i.value, Math.abs(i.value) < 1000 ? 2 : 0)) + " " + esc(i.unit) +
          " (" + esc(i.status) + "). " + esc(i.vintage) + ". " + (u ? '<a href="' + esc(u) + '" target="_blank" rel="noopener">Data request</a>, ' : "") +
          "retrieved " + day(i.retrieved_at) + ".</li>";
      });
      h += "</ul>";
    }
    return h + "</details>";
  }
  /* Card footer: Estimate tag and one as-of date, then one source line. */
  function meta(v, asOfHtml, chip) {
    return '<p class="fig-meta"><span class="badge-status">Estimate</span><span>' + asOfHtml + "</span>" +
      (chip ? '<span class="chip-static">Static figure</span>' : "") + "</p>" + sourceLine(v);
  }
  function asOfStock(s) { return "Official as of <time>" + shortEnd(s.t0) + "</time>"; }
  function vintagesOf(data, points) {
    var out = [];
    points.forEach(function (p) {
      var i = p && firstInput(data, p);
      if (i && i.vintage && out.indexOf(i.vintage) === -1) out.push(i.vintage);
    });
    return out;
  }
  function isStatic(s) { return isGap(s.t1) || isGap(s.rate_per_second); }
  function staticWhy(s) {
    var why = !isGap(s.t1) ? s.rate_per_second.null_reason : s.t1.null_reason;
    return why && why.detail;
  }
  function methodStock(s, kind) {
    if (isStatic(s)) return "Shown static: " + esc(staticWhy(s));
    return "Interpolated from the official figure for " + esc(s.t0.period) + " toward " + esc(s.t1.period) +
      ", based on " + (BASIS[s.t1.basis] || esc(s.t1.basis)) + "." + (kind === "pp" ? " Divided by the UN population." : "");
  }

  function naCard(label, gap) {
    return '<article class="card" data-na="1"><div class="card-title">' + esc(label) + '</div><span class="state-na">Not available</span>' +
      '<p class="na-reason">' + esc(gap && gap.null_reason ? gap.null_reason.detail : "") + "</p></article>";
  }
  function tickSpan(id, cls) {
    return '<span class="' + cls + '"><span aria-hidden="true" data-fig="' + id + '"></span><span class="unit" aria-hidden="true" data-unit="' + id + '"></span></span>' +
      '<span class="sr-only" data-sr="' + id + '"></span><span class="fig-state" data-state="' + id + '"></span>';
  }

  /* Money stock card (public or private debt): total, then per person. */
  /* Chart slot, filled by spark.js once the history file has loaded; stays empty if it does not. */
  function spark(id) { return '<div class="spark" data-spark="' + id + '"></div>'; }
  function stockCard(key, v) {
    var d = v.data;
    if (isGap(d)) return naCard(v.label || key, d);
    /* As-of date and source once per card; the per-person number keeps its own small Estimate tag. */
    return '<article class="card clock" data-var="' + key + '"><div class="card-title"><span>' + esc(v.label) + "</span></div>" +
      tickSpan(key + ".total", "big") + meta(v, asOfStock(d.total), isStatic(d.total)) + spark(key + ".total") +
      '<div class="sub-block"><span class="sub-label">' + esc(v.label) + " per person</span>" +
      '<span class="pp-line">' + tickSpan(key + ".per_person", "mid") + '<span class="badge-status badge-small">Estimate</span></span>' + spark(key + ".per_person") + "</div></article>";
  }
  /* Yearly counter; a negative full-year figure flips the label and counts up the absolute value (Rauta, 11 Dec). */
  var FLIP = { deficit: "Budget surplus this year", net_interest: "Net interest received this year" };
  function counterLabel(key, v) {
    return v.data.total.t1.value < 0 && FLIP[key] ? FLIP[key] : v.label;
  }
  function counterCard(key, v) {
    var d = v.data;
    if (isGap(d)) return naCard(v.label || key, d);
    var t1 = d.total.t1, inp = firstInput(d, t1);
    var method = "Yearly counter: starts at zero on 1 January " + esc(d.counter_year) + " (UTC) and grows evenly to the full-year figure, " +
      (BASIS[t1.basis] || esc(t1.basis)) + ".";
    return '<article class="card" data-var="' + key + '"><div class="card-title">' + esc(counterLabel(key, v)) + "</div>" +
      tickSpan(key + ".total", "big ind") + meta(v, "Full-year figure for " + esc(t1.period), false) + spark(key + ".total") + "</article>";
  }
  /* Static ratio with its projection beside it. */
  function ratioCard(key, v, title, transform, unit) {
    var d = v.data;
    if (isGap(d)) return naCard(title || v.label, d);
    var s = d.series, f = transform || function (x) { return x; };
    var main = fmt(f(s.t0.value), 1);
    var proj = isGap(s.t1) ? "No projection: " + esc(s.t1.null_reason && s.t1.null_reason.detail)
      : "Projection for " + esc(s.t1.period) + ": " + fmt(f(s.t1.value), 1) + esc(unit.text);
    return '<article class="card" data-var="' + key + '"><div class="card-title">' + esc(title || v.label) + "</div>" +
      '<span class="big ind">' + main + '<span class="unit' + (unit.pct ? " pct" : "") + '">' + esc(unit.text) + "</span></span>" +
      '<p class="proj">' + proj + "</p>" +
      meta(v, asOfStock(s), true) + spark(key) + "</article>";
  }
  function staticCard(key, v, title, transform, unit, method) {
    var d = v.data;
    if (isGap(d)) return naCard(title || v.label, d);
    var p = d.latest, f = transform || function (x) { return x; };
    return '<article class="card" data-var="' + key + '"><div class="card-title">' + esc(title) + "</div>" +
      '<span class="big ind">' + fmt(f(p.value), 1) + '<span class="unit">' + esc(unit) + "</span></span>" +
      meta(v, "Figure for " + esc(p.period) + " (" + esc(p.status) + ")", true) + spark(key) + "</article>";
  }

  /* "Each figure in detail": one collapsed disclosure per figure, with the
     content that used to sit on the cards. Returns {detail, statics}. */
  function explain(c) {
    var V = c.variables, detail = "", statics = [];
    function add(label, v, method, vintages) {
      if (isGap(v.data)) return;
      detail += details(label, v, method, vintages);
    }
    ["public_debt", "private_debt"].forEach(function (k) {
      var v = V[k], d = v.data;
      if (isGap(d)) return;
      add(v.label, v, methodStock(d.total), vintagesOf(d, [d.total.t0]));
      add(v.label + " per person", v, methodStock(d.per_person, "pp"), vintagesOf(d, [d.per_person.t0]));
      if (isStatic(d.total)) statics.push([v.label + " (and per person)", staticWhy(d.total)]);
    });
    ["public_debt_pct_gdp", "pension_spending"].forEach(function (k) {
      var v = V[k], d = v.data;
      if (isGap(d)) return;
      var s = d.series, noProj = isGap(s.t1) && s.t1.null_reason ? " " + esc(s.t1.null_reason.detail) : "";
      add(v.label, v, "Annual figure; it does not tick." + noProj, vintagesOf(d, [s.t0]));
      statics.push([v.label, "Annual figure; it does not tick."]);
    });
    ["deficit", "net_interest", "pension_contributions"].forEach(function (k) {
      var v = V[k], d = v.data;
      if (isGap(d)) return;
      var t1 = d.total.t1;
      add(counterLabel(k, v), v, "Yearly counter: starts at zero on 1 January " + esc(d.counter_year) + " (UTC) and grows evenly to the full-year figure, " +
        (BASIS[t1.basis] || esc(t1.basis)) + ".", vintagesOf(d, [t1]));
    });
    var dep = V.old_age_dependency;
    if (!isGap(dep.data)) {
      add("Working-age people per person aged 65+", dep, "100 divided by the old-age dependency ratio (" + esc(fmt(dep.data.latest.value, 1)) +
        " people aged 65+ per 100 aged 15 to 64). Annual figure; it does not tick.", vintagesOf(dep.data, [dep.data.latest]));
      statics.push(["Working-age people per person aged 65+", "Annual figure; it does not tick."]);
    }
    return {
      detail: detail,
      statics: statics.length ? '<ul class="fig-static-list">' + statics.map(function (x) { return "<li><strong>" + esc(x[0]) + ":</strong> " + esc(x[1]) + "</li>"; }).join("") + "</ul>"
        : "<p>Every figure on this page moves.</p>"
    };
  }

  function validate(c) {
    var errs = [];
    if (!c || c.schema_version !== SCHEMA) errs.push("schema_version is not " + SCHEMA);
    var need = ["public_debt", "public_debt_pct_gdp", "private_debt", "deficit", "net_interest", "pension_contributions", "pension_spending", "population", "old_age_dependency"];
    need.forEach(function (k) { if (!c || !c.variables || !c.variables[k]) errs.push("missing variable " + k); });
    if (c && c.country && !/^[a-z]{2}$/.test(c.country.slug)) errs.push("bad slug");
    if (c && !c.fx) errs.push("missing fx");
    return errs;
  }

  function render(c) {
    var V = c.variables;
    var dep = V.old_age_dependency;
    return {
      clocks: stockCard("public_debt", V.public_debt) + stockCard("private_debt", V.private_debt),
      indicators:
        ratioCard("public_debt_pct_gdp", V.public_debt_pct_gdp, null, null, { text: "%", pct: true }) +
        counterCard("deficit", V.deficit) +
        counterCard("net_interest", V.net_interest) +
        counterCard("pension_contributions", V.pension_contributions) +
        ratioCard("pension_spending", V.pension_spending, null, null, { text: "%", pct: true }) +
        staticCard("old_age_dependency", dep, "Working-age people per person aged 65+", function (x) { return 100 / x; }, "to 1",
          "100 divided by the old-age dependency ratio (" + (isGap(dep.data) ? "" : esc(fmt(dep.data.latest.value, 1)) + " ") + "people aged 65+ per 100 aged 15 to 64). Annual figure; it does not tick.")
    };
  }

  /* Every moving figure on the page: id -> {kind, series, money}. */
  function figures(c) {
    var V = c.variables, out = {};
    ["public_debt", "private_debt"].forEach(function (k) {
      if (isGap(V[k].data)) return;
      out[k + ".total"] = { kind: "series", s: V[k].data.total, dec: 0 };
      out[k + ".per_person"] = { kind: "series", s: V[k].data.per_person, dec: 2 };
    });
    ["deficit", "net_interest", "pension_contributions"].forEach(function (k) {
      if (isGap(V[k].data)) return;
      out[k + ".total"] = { kind: "counter", s: V[k].data.total, dec: 0 };
    });
    return out;
  }
  function valueOf(f, now) {
    var r = f.kind === "counter" ? counterAt(f.s, now) : seriesAt(f.s, now);
    if (f.kind === "counter") r.value = Math.abs(r.value);
    return r;
  }

  var api = {
    SCHEMA: SCHEMA, STALE_MS: STALE_MS, isGap: isGap, esc: esc, day: day, seriesAt: seriesAt, counterAt: counterAt,
    currencies: currencies, rateFor: rateFor, code: code, convert: convert, fmt: fmt, words: words,
    validate: validate, render: render, explain: explain, figures: figures, valueOf: valueOf, counterLabel: counterLabel, periodEndText: periodEndText
  };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DebtClockCore = api;
})(this);
