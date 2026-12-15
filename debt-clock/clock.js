/* Debt clock page script (team-ops #143). Loads the country's data file,
   renders the cards with DebtClockCore, ticks the moving figures and handles
   the currency toggle and the pause button. Sets no cookies and uses no
   storage: the currency choice lasts for this page view only. */
(function () {
  "use strict";
  var C = window.DebtClockCore, SP = window.DebtClockSpark;
  var main = document.querySelector("main[data-country]");
  if (!main || !C) return;
  var slug = main.getAttribute("data-country");
  var motion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var state = { cur: "national", paused: !!(motion && motion.matches), data: null, figs: {} };
  var timer = null;
  var $ = function (id) { return document.getElementById(id); };

  function fail(msg) {
    $("clocks").innerHTML = '<article class="card"><span class="state-na">Not available</span><p class="na-reason">' + C.esc(msg) + "</p></article>";
  }

  var STATE_TEXT = {
    stale: "Stale: last official figure dated ",
    ended: "No longer moving: the projection period has ended."
  };
  function paint(now, withSr) {
    var fx = state.data.fx;
    Object.keys(state.figs).forEach(function (id) {
      var f = state.figs[id], r = C.valueOf(f, now);
      if (state.hist && f.kind === "series") SP.now(id, r.value, r.state, now);
      var v = C.convert(r.value, fx, state.cur);
      var el = document.querySelector('[data-fig="' + id + '"]');
      if (!el) return;
      el.textContent = v === null ? "–" : C.fmt(v, f.dec);
      var u = document.querySelector('[data-unit="' + id + '"]');
      if (u) u.textContent = C.code(fx, state.cur);
      var st = document.querySelector('[data-state="' + id + '"]');
      if (st) st.textContent = r.state === "stale" ? STATE_TEXT.stale + C.periodEndText(f.s.t0) + "." : (r.state === "ended" ? STATE_TEXT.ended : "");
      if (withSr) {
        var sr = document.querySelector('[data-sr="' + id + '"]');
        if (sr) sr.textContent = v === null ? "Not available in this currency." :
          "Estimate: about " + C.words(v) + " " + C.code(fx, state.cur) + (/per_person$/.test(id) ? " per person." : ".");
      }
    });
  }
  /* Keep a long number and its currency code on one line: shrink the big
     figure only as far as needed (Inconsolata digits are 0.5em wide). */
  function fit() {
    [].forEach.call(document.querySelectorAll(".big"), function (big) {
      var num = big.querySelector("[data-fig]");
      if (!num) return;
      big.style.fontSize = "";
      var max = parseFloat(getComputedStyle(big).fontSize);
      var w = big.parentNode.clientWidth - parseFloat(getComputedStyle(big.parentNode).paddingLeft) - parseFloat(getComputedStyle(big.parentNode).paddingRight);
      /* Measure the unwrapped text width at the normal size: a Range gives one
         rect per line, and their widths add up to the full text width even
         when the number has already wrapped. */
      var unit = big.querySelector(".unit");
      var range = document.createRange();
      range.selectNodeContents(num);
      var rects = range.getClientRects(), textW = 0;
      for (var j = 0; j < rects.length; j++) textW += rects[j].width;
      var need = textW + (unit ? unit.getBoundingClientRect().width + (parseFloat(getComputedStyle(unit).marginLeft) || 0) : 0);
      if (need > w && need > 0) {
        var px = Math.max(Math.floor(max * w / need), 16);
        big.style.fontSize = px + "px";
        /* the unit's margin is in em, so check again and step down while the
           number or the unit still wraps (the number wraps when it is taller
           than one line; the unit wraps when it starts below the number) */
        var lh = function () { return parseFloat(getComputedStyle(big).lineHeight) || px * 1.1; };
        var wraps = function () {
          return num.getBoundingClientRect().height > lh() * 1.5 ||
            (unit && unit.getBoundingClientRect().top >= num.getBoundingClientRect().bottom - 2);
        };
        for (var k = 0; k < 6 && px > 16 && wraps(); k++) {
          px -= 1; big.style.fontSize = px + "px";
        }
      }
    });
  }
  function rateNote() {
    var fx = state.data.fx, note = $("rate-note");
    if (state.cur === "national") {
      var others = C.currencies(fx).length > 1;
      note.innerHTML = "National currency: " + C.esc(fx.national_currency) + "." +
        (others ? " EUR and USD use the ECB reference rate, shown here with its date when chosen." :
          " " + C.esc((fx.to_eur && fx.to_eur.null_reason && fx.to_eur.null_reason.detail) || "No EUR or USD conversion."));
      return;
    }
    var r = C.rateFor(fx, state.cur);
    if (!r) { note.textContent = "Not available."; return; }
    if (r.kind === "identity") { note.textContent = "Same currency as the national currency: no conversion."; return; }
    var u = /^https:\/\//.test(r.source_url || "") ? r.source_url : "";
    note.innerHTML = "Converted at 1 " + C.esc(r.from) + " = " + C.esc(C.fmt(r.value, r.value < 10 ? 4 : 2)) + " " + C.esc(r.to) +
      ", " + (u ? '<a href="' + C.esc(u) + '" target="_blank" rel="noopener">' + C.esc(r.source_name) + "</a>" : C.esc(r.source_name)) +
      ", observation date " + C.day(r.date + "T00:00:00Z") + ". Not a live rate.";
  }
  function currencyButtons() {
    var ul = $("cur-pills"), opts = C.currencies(state.data.fx);
    var label = { national: "National currency (" + state.data.fx.national_currency + ")", eur: "EUR", usd: "USD" };
    ul.innerHTML = opts.map(function (o) {
      return '<li><button type="button" class="nav-item' + (o === state.cur ? " active" : "") + '" data-curopt="' + o + '" aria-pressed="' + (o === state.cur) + '">' + C.esc(label[o]) + "</button></li>";
    }).join("");
  }
  function setCurrency(c) {
    state.cur = c;
    currencyButtons();
    rateNote();
    paint(Date.now(), true);
    fit();
    if (state.hist) SP.foreign(c !== "national");
    $("live").textContent = "Figures now in " + C.code(state.data.fx, c) + ".";
  }
  function sync() {
    var b = $("pause");
    b.textContent = state.paused ? "Start ticking" : "Pause ticking";
    b.setAttribute("aria-pressed", String(state.paused));
    if (timer) { clearInterval(timer); timer = null; }
    if (!state.paused && !document.hidden) timer = setInterval(function () { paint(Date.now(), false); }, 100);
  }

  function start(data) {
    var errs = C.validate(data);
    if (errs.length || data.country.slug !== slug) { fail("The data file for this country could not be read (" + (errs[0] || "wrong country") + ")."); return; }
    state.data = data;
    var out = C.render(data);
    $("clocks").innerHTML = out.clocks;
    $("indicators").innerHTML = out.indicators;
    var notes = data.country.notes || [];
    if (notes.length) { $("thin-text").textContent = notes.join(" "); $("thin").hidden = false; }
    $("generated").textContent = "Data file built " + C.day(data.generated_at) + ".";
    var ex = C.explain(data);
    if ($("each-figure")) $("each-figure").innerHTML = ex.detail;
    if ($("static-list")) $("static-list").innerHTML = ex.statics;
    state.figs = C.figures(data);
    currencyButtons();
    rateNote();
    paint(Date.now(), true);
    $("controls").hidden = false;
    fit();
    sync();
    history(data);
  }
  /* Sparklines: the history file loads after the country file, so the numbers never wait for it.
     If it is missing or invalid, the chart slots stay empty and nothing else changes. */
  function history(data) {
    if (!SP || !$("history-body")) return;
    fetch("/debt-clock/data/history/" + encodeURIComponent(slug) + ".json", { credentials: "omit" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (h) {
        if (SP.validate(h, slug).length || SP.ends(h, data).length) throw new Error("history file does not match");
        state.hist = h;
        SP.mount(h, data, data.country.name);
        if (state.cur !== "national") SP.foreign(true);
        paint(Date.now(), false);
        var box = $("history-tables");
        box.hidden = false;
        box.addEventListener("toggle", function () {
          if (box.open && !box.getAttribute("data-done")) { $("history-body").innerHTML = SP.tables(h, data); box.setAttribute("data-done", "1"); }
        });
      })
      .catch(function () {});
  }

  $("cur-pills").addEventListener("click", function (e) {
    var b = e.target.closest ? e.target.closest("[data-curopt]") : null;
    if (b) setCurrency(b.getAttribute("data-curopt"));
  });
  $("pause").addEventListener("click", function () { state.paused = !state.paused; sync(); });
  window.addEventListener("resize", function () { if (state.data) fit(); if (state.hist) SP.redraw(); });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { if (state.data) fit(); });
  document.addEventListener("visibilitychange", function () { if (state.data) sync(); });
  if (motion && motion.addEventListener) motion.addEventListener("change", function () { state.paused = motion.matches; if (state.data) sync(); });

  fetch("/debt-clock/data/" + encodeURIComponent(slug) + ".json", { credentials: "omit" })
    .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
    .then(start)
    .catch(function (e) { fail("The data file for this country could not be loaded (" + e.message + ")."); });
})();
