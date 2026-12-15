/* Debt clock sparklines (team-ops #143, Stage B). Hand-drawn inline SVG, no
   library. One chart per figure, national currency only, from the history file
   data/history/<slug>.json. Solid line = official points; dashed = the line the
   clock walks from the last official point to its target (or, for the UN
   dependency figures, the UN projection years); the dot is "now" for a moving
   figure and "latest" otherwise. The pure helpers are exported for node tests. */
(function (root) {
  "use strict";
  var H = 56, P = 5, SCHEMA = "1.2.0";
  var TITLE = {
    "public_debt.total": "public debt", "public_debt.per_person": "public debt per person",
    "private_debt.total": "private debt", "private_debt.per_person": "private debt per person",
    "public_debt_pct_gdp": "public debt, share of GDP", "deficit.total": "government deficit, full year",
    "net_interest.total": "net interest paid on public debt, full year", "pension_contributions.total": "pension contributions, full year",
    "pension_spending": "public pension spending, share of GDP", "old_age_dependency": "working-age people per person aged 65+"
  };
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return "&#" + c.charCodeAt(0) + ";"; }); }
  function fy(ms) { var d = new Date(ms), y = d.getUTCFullYear(), a = Date.UTC(y, 0, 1); return y + (ms - a) / (Date.UTC(y + 1, 0, 1) - a); }
  function q0(s) { return +s.start.slice(0, 4) * 4 + (+s.start.slice(-1)) - 1; }
  function period(s, i) { if (s.freq !== "Q") return String(+s.start + i); var q = q0(s) + i; return Math.floor(q / 4) + "-Q" + (q % 4 + 1); }
  /* x = the moment the period ends (first day after it), as a fractional year, the same clock as the cards' anchors */
  function xOf(s, i) { if (s.freq !== "Q") return +s.start + i + 1; var q = q0(s) + i + 1; return fy(Date.UTC(Math.floor(q / 4), (q % 4) * 3, 1)); }
  function isDep(k) { return k === "old_age_dependency"; }
  function val(k, s, v) { return v === null ? null : isDep(k) ? 100 / v : v * s.mult; }
  function num(v, d) { return v.toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d }); }
  function amount(k, v, cur) {
    if (/pct|spending/.test(k)) return num(v, 1) + "%";
    if (isDep(k)) return num(v, 1) + " to 1";
    var a = Math.abs(v), t = a >= 1e12 ? num(a / 1e12, 2) + " tn" : a >= 1e9 ? num(a / 1e9, a >= 1e11 ? 0 : 1) + " bn" : a >= 1e6 ? num(a / 1e6, a >= 1e8 ? 0 : 2) + " mn" : num(a, 0);
    return (v < 0 ? (k.charAt(0) === "d" ? "surplus " : "received ") : "") + cur + " " + t;
  }
  function gap(x) { return !x || x.value === null || x.value === undefined; }
  function cardPoint(country, k) {
    var parts = k.split("."), v = country.variables[parts[0]], d = v && v.data;
    if (gap(d) && !(d && d.series) && !(d && d.total) && !(d && d.latest)) return null;
    if (parts[1] && /^(public|private)_debt$/.test(parts[0])) return { s: d[parts[1]], kind: "stock" };
    if (parts[1]) return { s: d.total, kind: "counter" };
    if (isDep(k)) return { s: { t0: d.latest }, kind: "dep" };
    return { s: d.series, kind: "ratio" };
  }
  function validate(h, slug) {
    var e = [];
    if (!h || h.schema_version !== SCHEMA) return ["schema_version is not " + SCHEMA];
    if (h.country.slug !== slug) e.push("country.slug is " + h.country.slug);
    Object.keys(h.series || {}).forEach(function (k) {
      var s = h.series[k];
      if (!TITLE[k]) e.push(k + ": unknown series");
      else if (!/^(A|Q)$/.test(s.freq) || !(s.values || []).length || s.values[s.values.length - 1] === null || !(s.mult > 0)) e.push(k + ": empty or malformed");
      else if (period(s, s.values.length - 1) !== (s.last_period || s.last_official)) e.push(k + ": values do not end at " + (s.last_period || s.last_official));
      (s.sources || []).forEach(function (id) { if (!h.sources[id] || !h.sources[id].retrieved_at || !/^https:/.test(h.sources[id].url)) e.push(k + ": source " + id + " missing, undated or without a URL"); });
      if (!(s.sources || []).length) e.push(k + ": no source");
    });
    if (!h.series || !h.series["public_debt.total"]) e.push("no public debt series");
    return e;
  }
  /* The solid line must end exactly at the card's official figure. */
  function ends(h, country) {
    var e = [];
    Object.keys(h.series).forEach(function (k) {
      var s = h.series[k], c = cardPoint(country, k), t0 = c && c.s && c.s.t0;
      if (!c || c.kind === "counter") return;
      if (gap(t0)) { e.push(k + ": the card has no figure"); return; }
      var last = s.values[s.values.length - 1] * s.mult, p = s.last_period || s.last_official;
      if (p !== t0.period || Math.abs(last - t0.value) > Math.max(Math.abs(t0.value) * 1e-5, 0.01)) e.push(k + ": ends " + p + " " + last + ", card shows " + t0.period + " " + t0.value);
    });
    return e;
  }
  function plan(h, country, k) {
    var s = h.series[k], c = cardPoint(country, k);
    if (!s || !c) return null;
    var pts = s.values.map(function (v, i) { return { x: xOf(s, i), v: val(k, s, v), p: period(s, i), proj: !!s.projection_from && period(s, i) >= s.projection_from }; });
    var t = c.s.t1, it = { k: k, s: s, pts: pts, cur: h.country.currency, kind: c.kind, moving: false, target: null };
    if ((c.kind === "stock" && !gap(t) && !gap(c.s.rate_per_second)) || (c.kind === "counter" && !gap(t))) {
      it.target = { x: fy(Date.parse(t.anchor)), v: t.value, p: t.period };
      it.moving = c.kind === "stock";
    }
    it.warn = s.warning || "";
    it.src = (s.sources || []).map(function (id) { return h.sources[id].name; }).join(" · ");
    return it;
  }
  function summary(it, name) {
    var ok = it.pts.filter(function (p) { return p.v !== null && !p.proj; }), hi = ok[0], a = ok[0], b = ok[ok.length - 1], k = it.k, cur = it.cur;
    ok.forEach(function (p) { if (p.v > hi.v) hi = p; });
    var unit = /pct|spending/.test(k) ? "percent of GDP" : isDep(k) ? "people aged 15 to 64 per person aged 65+" : cur;
    var t = name + " " + TITLE[k] + ", " + unit + ", " + a.p + " to " + b.p + ": from " + amount(k, a.v, cur) + " to " + amount(k, b.v, cur) +
      ", highest " + amount(k, hi.v, cur) + " in " + hi.p + ".";
    var pr = it.pts.filter(function (p) { return p.proj; });
    if (pr.length) t += " UN projection " + pr[0].p + " to " + pr[pr.length - 1].p + ": " + amount(k, pr[pr.length - 1].v, cur) + ".";
    if (it.target) t += " Estimate for " + it.target.p + ": " + amount(k, it.target.v, cur) + ".";
    return t + (it.warn ? " " + it.warn : "");
  }
  function path(pts, sx, sy) {
    var d = "", pen = false;
    pts.forEach(function (p) {
      if (p.v === null) { pen = false; return; }
      d += (pen ? "L" : "M") + sx(p.x).toFixed(1) + " " + sy(p.v).toFixed(1);
      pen = true;
    });
    return d;
  }
  function scales(it, w) {
    var vs = it.pts.map(function (p) { return p.v; }).filter(function (v) { return v !== null; });
    if (it.target) vs.push(it.target.v);
    var lo = Math.min.apply(null, vs), hi = Math.max.apply(null, vs), x0 = it.pts[0].x, x1 = it.target ? it.target.x : it.pts[it.pts.length - 1].x;
    if (hi === lo) { hi += 1; lo -= 1; }
    if (x1 === x0) x1 += 1;
    return { sx: function (x) { return P + (x - x0) / (x1 - x0) * (w - 2 * P); }, sy: function (v) { return P + (hi - v) / (hi - lo) * (H - 2 * P); }, lo: lo, hi: hi };
  }
  function svg(it, w, name) {
    var sc = scales(it, w), sx = sc.sx, sy = sc.sy, last = null, o = "";
    it.pts.forEach(function (p) { if (p.v !== null && !p.proj) last = p; });
    if (sc.lo < 0 && sc.hi > 0) o += '<line class="sp-zero" x1="' + P + '" x2="' + (w - P) + '" y1="' + sy(0).toFixed(1) + '" y2="' + sy(0).toFixed(1) + '"/>';
    o += '<path class="sp-line" d="' + path(it.pts.filter(function (p) { return !p.proj; }), sx, sy) + '"/>';
    var pr = it.pts.filter(function (p) { return p.proj; });
    if (pr.length) o += '<path class="sp-dash" d="' + path([last].concat(pr), sx, sy) + '"/>';
    var end = pr.length ? pr[pr.length - 1] : last;
    if (it.target) o += '<path class="sp-dash sp-walk" d="M' + sx(last.x).toFixed(1) + " " + sy(last.v).toFixed(1) + "L" + sx(it.target.x).toFixed(1) + " " + sy(it.target.v).toFixed(1) + '"/>';
    if (it.target && !it.moving) end = it.target;
    o += '<circle class="sp-dot" r="3.5" cx="' + sx(end.x).toFixed(1) + '" cy="' + sy(end.v).toFixed(1) + '"/><circle class="sp-cur" r="3" cx="0" cy="0" visibility="hidden"/>' +
      '<text class="sp-cap" x="' + (w - P) + '" y="11" text-anchor="end">' + esc(it.cur) + "</text>";
    it.sc = sc;
    return '<svg class="sp" role="img" tabindex="0" width="' + w + '" height="' + H + '" viewBox="0 0 ' + w + " " + H + '" aria-label="' + esc(summary(it, name)) + '">' + o + "</svg>";
  }
  function picks(it) { return it.pts.filter(function (p) { return p.v !== null; }).concat(it.target ? [{ x: it.target.x, v: it.target.v, p: it.target.p, est: 1 }] : []); }
  function readout(it, p) {
    return p.p + (p.est ? " (estimate)" : p.proj ? " (UN projection)" : "") + ": " + amount(it.k, p.v, it.cur);
  }
  function idle(it) { return "History to " + it.s.last_official + ": " + it.src.split(" · ")[0]; }

  /* ---------------- DOM ---------------- */
  var items = {}, NAME = "";
  function draw(el) {
    var it = el._it, w = Math.max(Math.floor(el.clientWidth), 120);
    var ps = picks(it), end = it.target ? it.target.p : it.pts[it.pts.length - 1].p;
    el.innerHTML = svg(it, w, NAME) + '<div class="sp-foot"><span>' + esc(it.pts[0].p.slice(0, 4)) + '</span><span class="sp-read" aria-live="polite">' +
      esc(idle(it)) + "</span><span>" + esc(end.slice(0, 4)) + "</span></div>" + (it.warn && !/per_person$/.test(it.k) ? '<p class="sp-warn"><strong>Warning:</strong> ' + esc(it.warn) + "</p>" : "");
    it.el = el; it.ps = ps; it.i = -1;
    if (it.nowP) move(it);
  }
  function show(it, i) {
    var r = it.el.querySelector(".sp-read"), c = it.el.querySelector(".sp-cur");
    c.setAttribute("visibility", i < 0 ? "hidden" : "visible");
    if (i < 0) { r.textContent = idle(it); it.i = -1; return; }
    i = Math.max(0, Math.min(it.ps.length - 1, i));
    var p = it.ps[i];
    it.i = i;
    r.textContent = readout(it, p);
    c.setAttribute("cx", it.sc.sx(p.x).toFixed(1)); c.setAttribute("cy", it.sc.sy(p.v).toFixed(1));
  }
  function nearest(it, x) {
    var best = 0, bd = Infinity;
    it.ps.forEach(function (p, i) { var d = Math.abs(it.sc.sx(p.x) - x); if (d < bd) { bd = d; best = i; } });
    return best;
  }
  function wire(el) {
    function at(e) { var r = el.querySelector("svg").getBoundingClientRect(); show(el._it, nearest(el._it, e.clientX - r.left)); }
    el.addEventListener("pointermove", at);
    el.addEventListener("pointerdown", at);
    el.addEventListener("pointerleave", function () { show(el._it, -1); });
    el.addEventListener("focusout", function () { show(el._it, -1); });
    el.addEventListener("keydown", function (e) {
      var it = el._it, n = it.ps.length, k = e.key, i = it.i < 0 ? n - 1 : it.i;
      var to = k === "ArrowLeft" ? i - 1 : k === "ArrowRight" ? i + 1 : k === "Home" ? 0 : k === "End" ? n - 1 : k === "Escape" ? -1 : null;
      if (to === null) return;
      e.preventDefault();
      show(it, to);
    });
  }
  function move(it) {
    var d = it.el && it.el.querySelector(".sp-dot"), w = it.el && it.el.querySelector(".sp-walk"), n = it.nowP;
    if (!d) return;
    var x = Math.max(it.pts[it.pts.length - 1].x, Math.min(it.target.x, n.x));
    d.setAttribute("cx", it.sc.sx(x).toFixed(1));
    d.setAttribute("cy", it.sc.sy(n.v).toFixed(1));
    if (w) w.style.display = n.state === "ended" || n.state === "stale" ? "none" : "";
  }
  function mount(h, country, name) {
    items = {}; NAME = name;
    [].forEach.call(document.querySelectorAll("[data-spark]"), function (el) {
      var it = plan(h, country, el.getAttribute("data-spark"));
      if (!it) return;
      items[it.k] = it;
      el._it = it;
      el.classList.add("on");
      draw(el);
      wire(el);
    });
  }
  /* Called by clock.js on every paint with the national-currency value of a ticking figure. */
  function now(k, v, state, ms) {
    var it = items[k];
    if (!it || !it.moving || v === null) return;
    it.nowP = { x: fy(ms), v: v, state: state };
    move(it);
  }
  function redraw() { Object.keys(items).forEach(function (k) { if (items[k].el) draw(items[k].el); }); }
  function foreign(on) { [].forEach.call(document.querySelectorAll("[data-spark]"), function (el) { el.classList.toggle("foreign", on); }); }
  function tables(h, country) {
    return Object.keys(h.series).map(function (k) {
      var it = plan(h, country, k);
      if (!it) return "";
      var s = it.s, dep = isDep(k), unit = /pct|spending/.test(k) ? "% of GDP" : dep ? "people 15 to 64 per person 65+" : s.mult === 1e9 ? it.cur + " bn" : s.mult === 1e6 ? it.cur + " mn" : it.cur + " per person";
      var div = dep ? 1 : s.mult === 1 || /pct|spending/.test(k) ? 1 : s.mult;
      var rows = it.pts.map(function (p) {
        return "<tr><th scope=\"row\">" + p.p + "</th><td>" + (p.v === null ? "no data" : num(p.v / div, dep ? 2 : /per_person/.test(k) ? 0 : 1)) + "</td><td>" + (p.proj ? "UN projection" : "official") + "</td></tr>";
      }).join("");
      return '<table class="hist-table"><caption>' + esc(TITLE[k].charAt(0).toUpperCase() + TITLE[k].slice(1)) + " (" + esc(unit) + "). Source: " + esc(it.src) + (it.warn ? ". " + esc(it.warn) : "") +
        '</caption><thead><tr><th scope="col">Period</th><th scope="col">Value</th><th scope="col">Status</th></tr></thead><tbody>' + rows + "</tbody></table>";
    }).join("");
  }

  /* ---------------- comparison chart (Stage C, /debt-clock/compare/) ---------------- */
  /* Okabe-Ito colours, each at least 3:1 against the page background #1d2021 (tested). */
  var PAL = ["#E69F00", "#56B4E9", "#009E73", "#F0E442", "#CC79A7", "#D55E00"];
  function ticks(lo, hi, n) {
    var raw = (hi - lo || 1) / n, mag = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), f = raw / mag, out = [];
    var step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag;
    for (var t = Math.ceil(lo / step) * step; t <= hi + step * 1e-9; t += step) out.push(+t.toFixed(9));
    return out;
  }
  /* End labels closer than `gap` px are pushed apart, keeping their order. */
  function nudge(ys, gap) {
    var o = ys.map(function (y, i) { return { y: y, i: i }; }).sort(function (a, b) { return a.y - b.y; }), r = [];
    for (var k = 1; k < o.length; k++) if (o[k].y - o[k - 1].y < gap) o[k].y = o[k - 1].y + gap;
    o.forEach(function (e) { r[e.i] = e.y; });
    return r;
  }
  /* lines: [{label, color, dotted, pts: [{x: year, v, proj}]}] -> {html, x0, x1, px(year), year(px)} */
  function multi(lines, w, h, fy) {
    var L = 46, R = 70, T = 8, B = 22, vs = [], x0 = Infinity, x1 = -Infinity, o = "";
    lines.forEach(function (ln) { ln.pts.forEach(function (p) { if (p.v !== null) { vs.push(p.v); x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); } }); });
    if (!vs.length) return { html: "", x0: 0, x1: 0 };
    var top = Math.max.apply(null, vs), yt = ticks(Math.min(0, Math.min.apply(null, vs)), top, 4);
    if (yt[yt.length - 1] < top && yt.length > 1) yt.push(+(2 * yt[yt.length - 1] - yt[yt.length - 2]).toFixed(9));
    var lo = yt[0], hi = yt[yt.length - 1];
    if (x1 === x0) x1 += 1;
    var sx = function (x) { return L + (x - x0) / (x1 - x0) * (w - L - R); }, sy = function (v) { return T + (hi - v) / (hi - lo || 1) * (h - T - B); };
    yt.forEach(function (t) {
      o += '<line class="cx-grid" x1="' + L + '" x2="' + (w - R) + '" y1="' + sy(t).toFixed(1) + '" y2="' + sy(t).toFixed(1) + '"/><text class="cx-ax" x="' + (L - 6) + '" y="' + (sy(t) + 4).toFixed(1) + '" text-anchor="end">' + esc(fy(t)) + "</text>";
    });
    ticks(x0, x1, w < 500 ? 4 : 8).filter(function (t) { return t % 1 === 0; }).forEach(function (t) {
      o += '<text class="cx-ax" x="' + sx(t).toFixed(1) + '" y="' + (h - 6) + '" text-anchor="middle">' + t + "</text>";
    });
    var ends = [];
    lines.forEach(function (ln) {
      var solid = ln.pts.filter(function (p) { return !p.proj; }), pr = ln.pts.filter(function (p) { return p.proj; }), last = null;
      solid.forEach(function (p) { if (p.v !== null) last = p; });
      var st = ' style="stroke:' + ln.color + '"';
      o += '<path class="cx-line' + (ln.dotted ? " cx-dot" : "") + '"' + st + ' d="' + path(solid, sx, sy) + '"/>';
      if (pr.length && last) o += '<path class="cx-line cx-proj"' + st + ' d="' + path([last].concat(pr), sx, sy) + '"/>';
      var e = pr.length ? pr[pr.length - 1] : last;
      if (e) ends.push({ ln: ln, p: e });
    });
    var ny = nudge(ends.map(function (e) { return sy(e.p.v); }), 12);
    ends.forEach(function (e, i) {
      o += '<circle r="3" cx="' + sx(e.p.x).toFixed(1) + '" cy="' + sy(e.p.v).toFixed(1) + '" style="fill:' + e.ln.color + '"/>' +
        '<text class="cx-lab" x="' + (sx(e.p.x) + 6).toFixed(1) + '" y="' + (ny[i] + 4).toFixed(1) + '" style="fill:' + e.ln.color + '">' + esc(e.ln.label) + "</text>";
    });
    o += '<line class="cx-cur" x1="0" x2="0" y1="' + T + '" y2="' + (h - B) + '" visibility="hidden"/>';
    return { html: o, x0: x0, x1: x1, px: sx,
      year: function (px) { return Math.max(x0, Math.min(x1, Math.round(x0 + (px - L) / (w - L - R) * (x1 - x0)))); } };
  }
  var api = { SCHEMA: SCHEMA, fy: fy, period: period, xOf: xOf, amount: amount, validate: validate, ends: ends, plan: plan, summary: summary, path: path, scales: scales, svg: svg, picks: picks, readout: readout, idle: idle, tables: tables, mount: mount, now: now, redraw: redraw, foreign: foreign, PAL: PAL, ticks: ticks, nudge: nudge, multi: multi };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.DebtClockSpark = api;
})(this);
