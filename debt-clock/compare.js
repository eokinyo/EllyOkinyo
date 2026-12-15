/* Debt clock: compare countries (team-ops #143, Stage C). Two charts, public and
   private debt, for up to 6 of the 11 countries, as % of GDP (default) or USD per
   person at each year's IMF implied rate. Draws with DebtClockSpark.multi (inline
   SVG, no library). Choices live in the URL hash only: no cookies, no storage.
   The pure helpers are exported for node tests. */
(function (root) {
  "use strict";
  var SCHEMA = "1.2.0", MAX = 6, KINDS = ["public", "private"], MEAS = ["pct", "usd"];
  var SHORT = { uk: "UK", us: "US" };
  var DEF = { m: "pct", c: ["fi", "uk", "us"] };
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); }
  function parseHash(h, slugs) {
    var o = { m: DEF.m, c: DEF.c.slice() };
    String(h || "").replace(/^#/, "").split("&").forEach(function (kv) {
      var p = kv.split("="), v = decodeURIComponent(p[1] || "");
      if (p[0] === "m" && MEAS.indexOf(v) !== -1) o.m = v;
      if (p[0] === "c") {
        var c = v.split(",").filter(function (s, i, a) { return slugs.indexOf(s) !== -1 && a.indexOf(s) === i; }).slice(0, MAX);
        if (c.length) o.c = c;
      }
    });
    return o;
  }
  function makeHash(st) { return "#m=" + st.m + "&c=" + st.c.join(","); }
  function validate(d, cards) {
    var e = [];
    if (!d || d.schema_version !== SCHEMA || d.kind !== "debt_clock_compare") return ["not a schema " + SCHEMA + " compare file"];
    var slugs = (d.countries || []).map(function (c) { return c.slug; });
    Object.keys(cards || {}).forEach(function (s) { if (slugs.indexOf(s) === -1) e.push(s + ": missing from countries"); });
    KINDS.forEach(function (k) {
      MEAS.forEach(function (m) {
        var ser = (d.series || {})[k + "_" + m] || {};
        slugs.forEach(function (s) {
          var x = ser[s];
          if (!x || !(x.values || []).length || x.values[x.values.length - 1] === null) { e.push(k + "_" + m + " " + s + ": missing or empty"); return; }
          (x.sources || []).forEach(function (id) { var so = d.sources[id]; if (!so || !/^https:/.test(so.url) || !so.retrieved_at) e.push(k + "_" + m + " " + s + ": source " + id + " missing, undated or without a URL"); });
          if (!(x.sources || []).length) e.push(k + "_" + m + " " + s + ": no source");
        });
      });
    });
    /* the public % of GDP line passes through each card's official figure */
    Object.keys(cards || {}).forEach(function (s) {
      var x = d.series && d.series.public_pct && d.series.public_pct[s];
      if (!x) return;
      var t0 = cards[s].variables.public_debt_pct_gdp.data.series.t0, i = +x.last_official - x.start;
      if (x.last_official !== t0.period || Math.abs(x.values[i] - t0.value) > 0.0006) e.push("public_pct " + s + ": " + x.last_official + " " + x.values[i] + " differs from the card " + t0.period + " " + t0.value);
    });
    return e;
  }
  function name(d, s) { var c = d.countries.filter(function (x) { return x.slug === s; })[0]; return SHORT[s] || (c ? c.name : s); }
  function fmt(m, v) { return v === null || v === undefined ? "no data" : m === "pct" ? v.toFixed(1) + "%" : "USD " + Math.round(v).toLocaleString("en-GB"); }
  function axis(m) { return function (t) { return m === "pct" ? t + "%" : t >= 1000 ? t / 1000 + "k" : String(t); }; }
  function lines(d, k, st) {
    var ser = d.series[k + "_" + st.m];
    return st.c.map(function (s, i) {
      var x = ser[s];
      return { slug: s, label: name(d, s), color: root.DebtClockSpark ? root.DebtClockSpark.PAL[i] : "", dotted: !!x.warning, warn: x.warning || "",
        pts: x.values.map(function (v, j) { var y = x.start + j; return { x: y, v: v, proj: !!x.projection_from && y >= +x.projection_from }; }) };
    });
  }
  function at(ln, y) { var p = ln.pts.filter(function (q) { return q.x === y; })[0]; return p ? p.v : null; }
  function readout(lns, y, m) { return y + ": " + lns.map(function (l) { return l.label + " " + fmt(m, at(l, y)); }).join(" · "); }
  function summary(lns, k, m) {
    return (k === "public" ? "Public debt" : "Private debt") + (m === "pct" ? ", percent of GDP" : ", US dollars per person") + ". " + lns.map(function (l) {
      var ok = l.pts.filter(function (p) { return p.v !== null && !p.proj; }), a = ok[0], b = ok[ok.length - 1], pr = l.pts.filter(function (p) { return p.proj; });
      return l.label + ": " + a.x + " " + fmt(m, a.v) + " to " + b.x + " " + fmt(m, b.v) + (pr.length ? ", IMF projection " + pr[pr.length - 1].x + " " + fmt(m, pr[pr.length - 1].v) : "") + (l.warn ? " (substitute source, not comparable)" : "") + ".";
    }).join(" ");
  }
  function table(lns, k, m) {
    var ys = [];
    lns.forEach(function (l) { l.pts.forEach(function (p) { if (ys.indexOf(p.x) === -1) ys.push(p.x); }); });
    ys.sort(function (a, b) { return b - a; });
    return '<table class="hist-table cmp-table"><caption>' + (k === "public" ? "Public debt" : "Private debt") + ", " + (m === "pct" ? "% of GDP" : "USD per person") +
      ". A dash means no data for that year; (p) marks an IMF projection.</caption><thead><tr><th scope=\"col\">Year</th>" +
      lns.map(function (l) { return '<th scope="col">' + esc(l.label) + "</th>"; }).join("") + "</tr></thead><tbody>" +
      ys.map(function (y) {
        return '<tr><th scope="row">' + y + "</th>" + lns.map(function (l) {
          var p = l.pts.filter(function (q) { return q.x === y; })[0];
          return "<td>" + (!p || p.v === null ? "–" : esc(fmt(m, p.v).replace("USD ", "")) + (p.proj ? " (p)" : "")) + "</td>";
        }).join("") + "</tr>";
      }).join("") + "</tbody></table>";
  }
  function notes(d, k, st, lns) {
    var n = [], firsts = lns.map(function (l) { return l.pts[0].x; }), proj = [];
    lns.forEach(function (l) { var p = l.pts.filter(function (q) { return q.proj; }); if (p.length) proj.push(l.label + " from " + p[0].x); });
    if (proj.length) n.push("Dashed: IMF projection" + (proj.every(function (t) { return t.slice(-4) === proj[0].slice(-4); }) ? " for " + proj[0].slice(-4) : " (" + proj.join(", ") + ")") + ".");
    if (k === "public") {
      n.push("Coverage: " + st.c.map(function (s) { var c = d.countries.filter(function (x) { return x.slug === s; })[0]; return name(d, s) + ": " + c.public_coverage.toLowerCase() + ", " + c.public_valuation.toLowerCase(); }).join("; ") + ". Source: IMF World Economic Outlook.");
    } else {
      n.push("Private debt: households and non-financial companies, market value, financial companies excluded, at the end of each year. Source: BIS total credit" + (st.c.indexOf("ke") !== -1 ? " (Kenya: IMF Global Debt Database, see the warning)" : "") + ".");
    }
    if (Math.min.apply(null, firsts) !== Math.max.apply(null, firsts)) n.push("Each line starts where its source starts: " + lns.map(function (l) { return l.label + " " + l.pts[0].x; }).join(", ") + ". Nothing earlier is filled in.");
    if (st.m === "usd") n.push("USD per person: debt in national currency at each year's IMF implied exchange rate (GDP in national currency divided by GDP in US dollars), divided by the UN population on 1 July. Not adjusted for inflation. Euro-area values before 1999 use the IMF's euro conversion of the old currencies.");
    return n;
  }
  var api = { SCHEMA: SCHEMA, MAX: MAX, parseHash: parseHash, makeHash: makeHash, validate: validate, lines: lines, readout: readout, summary: summary, table: table, notes: notes, fmt: fmt };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  root.DebtClockCompare = api;

  /* ---------------- page ---------------- */
  var SP = root.DebtClockSpark, main = document.querySelector("main[data-compare]");
  if (!main || !SP) return;
  var $ = function (id) { return document.getElementById(id); };
  var doc = null, st = null, slugs = [], charts = {};
  function draw(k) {
    var box = $("cx-" + k), lns = lines(doc, k, st), w = Math.max(Math.floor(box.clientWidth), 240), h = 220;
    var ch = SP.multi(lns, w, h, axis(st.m));
    box.innerHTML = '<svg class="cx" role="img" tabindex="0" width="' + w + '" height="' + h + '" viewBox="0 0 ' + w + " " + h + '" aria-label="' + esc(summary(lns, k, st.m)) + '">' + ch.html + "</svg>";
    charts[k] = { ch: ch, lns: lns, y: null };
    $("cx-" + k + "-read").textContent = "Tap, drag or use the arrow keys to read a year.";
    $("cx-" + k + "-notes").innerHTML = notes(doc, k, st, lns).map(function (t) { return "<p>" + esc(t) + "</p>"; }).join("") +
      lns.filter(function (l) { return l.warn; }).map(function (l) { return '<p class="sp-warn"><strong>Warning (' + esc(l.label) + ", dotted line):</strong> " + esc(l.warn) + "</p>"; }).join("");
    $("cx-" + k + "-table").innerHTML = table(lns, k, st.m);
  }
  function show(k, y) {
    var c = charts[k], cur = $("cx-" + k).querySelector(".cx-cur");
    c.y = y;
    cur.setAttribute("visibility", "visible");
    cur.setAttribute("x1", c.ch.px(y).toFixed(1)); cur.setAttribute("x2", c.ch.px(y).toFixed(1));
    $("cx-" + k + "-read").textContent = readout(c.lns, y, st.m);
  }
  function render(announce) {
    KINDS.forEach(draw);
    [].forEach.call(document.querySelectorAll("#cx-countries input"), function (b) {
      b.checked = st.c.indexOf(b.value) !== -1;
      b.disabled = !b.checked && st.c.length >= MAX;
    });
    [].forEach.call(document.querySelectorAll("[data-m]"), function (b) { var on = b.getAttribute("data-m") === st.m; b.setAttribute("aria-pressed", String(on)); b.classList.toggle("active", on); });
    $("cx-count").textContent = "(" + st.c.length + " of " + MAX + " max)";
    if (window.history && history.replaceState) history.replaceState(null, "", makeHash(st));
    if (announce) $("live").textContent = st.c.length + (st.c.length === 1 ? " country" : " countries") + " shown, " + (st.m === "pct" ? "% of GDP." : "USD per person.");
  }
  function wire(k) {
    var box = $("cx-" + k);
    function px(e) { var r = box.querySelector("svg").getBoundingClientRect(); show(k, charts[k].ch.year(e.clientX - r.left)); }
    box.addEventListener("pointermove", px);
    box.addEventListener("pointerdown", px);
    box.addEventListener("keydown", function (e) {
      var c = charts[k], y = c.y === null ? c.ch.x1 : c.y, key = e.key;
      var to = key === "ArrowLeft" ? y - 1 : key === "ArrowRight" ? y + 1 : key === "Home" ? c.ch.x0 : key === "End" ? c.ch.x1 : null;
      if (to === null) return;
      e.preventDefault();
      show(k, Math.max(c.ch.x0, Math.min(c.ch.x1, to)));
    });
  }
  function start(d, cards) {
    doc = d;
    slugs = d.countries.map(function (c) { return c.slug; });
    st = parseHash(location.hash, slugs);
    $("cx-countries").addEventListener("change", function (e) {
      var v = e.target.value, i = st.c.indexOf(v);
      if (e.target.checked && i === -1 && st.c.length < MAX) st.c.push(v);
      if (!e.target.checked && i !== -1) { if (st.c.length === 1) { e.target.checked = true; $("live").textContent = "At least one country stays shown."; return; } st.c.splice(i, 1); }
      render(true);
    });
    $("cx-measure").addEventListener("click", function (e) {
      var b = e.target.closest ? e.target.closest("[data-m]") : null;
      if (b) { st.m = b.getAttribute("data-m"); render(true); }
    });
    window.addEventListener("hashchange", function () { st = parseHash(location.hash, slugs); render(true); });
    var t = null;
    window.addEventListener("resize", function () { clearTimeout(t); t = setTimeout(function () { KINDS.forEach(draw); }, 150); });
    KINDS.forEach(wire);
    $("cx-controls").hidden = false;
    render(false);
  }
  fetch("/debt-clock/data/compare.json", { credentials: "omit" })
    .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
    .then(function (d) { var e = validate(d, null); if (e.length) throw new Error(e[0]); start(d); })
    .catch(function (e) {
      KINDS.forEach(function (k) { $("cx-" + k).innerHTML = '<p class="na-reason">The comparison data could not be loaded (' + esc(e.message) + ").</p>"; });
    });
})(this);
