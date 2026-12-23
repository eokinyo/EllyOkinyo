/* Debt clock Share / Cite Snapshot and ?country=XX deep-link support.
   Uses only DOM APIs (textContent / createElement) — zero innerHTML. */
(function () {
  "use strict";
  var SITE = "https://ellyokinyo.com";
  var bar = document.getElementById("share-cite-bar");
  if (!bar) return;

  var C = window.DebtClockCore || null;
  var isHub = bar.getAttribute("data-mode") === "hub";
  var fixedSlug = bar.getAttribute("data-country") || "";
  var asOfDate = bar.getAttribute("data-asof") || "";
  var selectEl = document.getElementById("snap-country");
  var copyLinkBtn = document.getElementById("btn-copy-link");
  var copyCiteBtn = document.getElementById("btn-copy-cite");
  var previewEl = document.getElementById("cite-preview");
  var statusEl = document.getElementById("share-cite-status");
  var snapPanel = document.getElementById("hub-snapshot");

  // Map 2-letter slugs and 3-letter ISO3 codes to canonical slug + display name
  var COUNTRIES = {};
  var ISO_TO_SLUG = {};
  if (selectEl) {
    [].forEach.call(selectEl.options, function (opt) {
      var slug = (opt.value || "").toLowerCase();
      var iso3 = (opt.getAttribute("data-iso3") || "").toLowerCase();
      if (slug) {
        COUNTRIES[slug] = opt.textContent.trim();
        if (iso3) ISO_TO_SLUG[iso3] = slug;
      }
    });
  } else if (fixedSlug) {
    COUNTRIES[fixedSlug] = bar.getAttribute("data-country-name") || fixedSlug.toUpperCase();
  }

  function resolveSlug(raw) {
    if (!raw) return "";
    var s = String(raw).trim().toLowerCase();
    if (COUNTRIES[s]) return s;
    if (ISO_TO_SLUG[s]) return ISO_TO_SLUG[s];
    return "";
  }

  function currentSlug() {
    if (selectEl && selectEl.value && COUNTRIES[selectEl.value]) return selectEl.value;
    return fixedSlug || "fi";
  }

  function shareUrl(slug) {
    return SITE + "/debt-clock/?country=" + encodeURIComponent(slug);
  }

  function citationText(slug) {
    var name = COUNTRIES[slug] || slug.toUpperCase();
    var datePart = asOfDate ? " Data as of " + asOfDate + "." : "";
    return 'Okinyo, Elly. "' + name + ' Sovereign Debt Clock." ellyokinyo.com.' + datePart + " " + shareUrl(slug);
  }

  function updatePreview(slug) {
    if (previewEl) previewEl.textContent = citationText(slug);
  }

  function setStatus(msg) {
    if (!statusEl) return;
    statusEl.textContent = msg;
  }

  function copyText(text, okMsg) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        setStatus(okMsg);
      }).catch(function () {
        fallbackCopy(text, okMsg);
      });
    } else {
      fallbackCopy(text, okMsg);
    }
  }

  function fallbackCopy(text, okMsg) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      setStatus(okMsg);
    } catch (e) {
      setStatus("Copy failed — select the citation text above.");
    }
    document.body.removeChild(ta);
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function addMetric(grid, label, val, sub) {
    var box = document.createElement("div");
    box.className = "hub-metric";
    var l = document.createElement("span");
    l.className = "hub-metric-label";
    l.textContent = label;
    var v = document.createElement("span");
    v.className = "hub-metric-val";
    v.textContent = val;
    var s = document.createElement("span");
    s.className = "hub-metric-sub";
    s.textContent = sub;
    box.appendChild(l);
    box.appendChild(v);
    box.appendChild(s);
    grid.appendChild(box);
  }

  function loadHubSnapshot(slug) {
    if (!isHub || !snapPanel || !COUNTRIES[slug]) return;
    fetch("/debt-clock/data/" + encodeURIComponent(slug) + ".json", { credentials: "omit" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (data) {
        clearNode(snapPanel);
        var top = document.createElement("div");
        top.className = "hub-snapshot-top";
        var h2 = document.createElement("h2");
        h2.textContent = data.country.name + " snapshot";
        var openLink = document.createElement("a");
        openLink.href = "/debt-clock/" + encodeURIComponent(slug) + "/";
        openLink.textContent = "Open full " + data.country.name + " debt clock →";
        top.appendChild(h2);
        top.appendChild(openLink);
        snapPanel.appendChild(top);

        var grid = document.createElement("div");
        grid.className = "hub-snapshot-grid";
        var curCode = (data.fx && data.fx.national_currency) ? data.fx.national_currency : "";
        var now = Date.now();

        var vars = data.variables || {};
        var pubData = vars.public_debt && vars.public_debt.data;
        if (pubData && pubData.total && C) {
          var pubVal = C.valueOf({ kind: "series", s: pubData.total }, now).value;
          addMetric(
            grid,
            "Public debt (estimate)",
            C.fmt(pubVal, 0) + (curCode ? " " + curCode : ""),
            "Official anchor: " + pubData.total.t0.period
          );
        }
        if (pubData && pubData.per_person && C) {
          var ppVal = C.valueOf({ kind: "series", s: pubData.per_person }, now).value;
          addMetric(
            grid,
            "Public debt per person",
            C.fmt(ppVal, 0) + (curCode ? " " + curCode : ""),
            "Estimate between official figures"
          );
        }
        var pctData = vars.public_debt_pct_gdp && vars.public_debt_pct_gdp.data;
        if (pctData && pctData.series && pctData.series.t0 && C) {
          var pctVal = C.valueOf({ kind: "series", s: pctData.series }, now).value;
          addMetric(
            grid,
            "Public debt (% of GDP)",
            C.fmt(pctVal, 1) + "%",
            "Official anchor: " + pctData.series.t0.period
          );
        }
        var privData = vars.private_debt && vars.private_debt.data;
        if (privData && privData.total && privData.total.t0 && C) {
          var privVal = C.valueOf({ kind: "series", s: privData.total }, now).value;
          addMetric(
            grid,
            "Private debt (estimate)",
            C.fmt(privVal, 0) + (curCode ? " " + curCode : ""),
            "Official anchor: " + privData.total.t0.period
          );
        }
        snapPanel.appendChild(grid);

        var note = document.createElement("p");
        note.className = "related-meta";
        var stamp = C ? C.day(data.generated_at) : (data.generated_at || "").slice(0, 10);
        note.textContent = "Data as of " + stamp + ". Deep link: " + shareUrl(slug);
        snapPanel.appendChild(note);
        snapPanel.hidden = false;

        // Keep combobox input synced when present on hub
        var cbx = document.getElementById("cbx-input");
        if (cbx) cbx.value = data.country.name;
      })
      .catch(function () {
        snapPanel.hidden = true;
      });
  }

  function selectCountry(slug, pushUrl) {
    if (!COUNTRIES[slug]) return;
    if (selectEl) selectEl.value = slug;
    updatePreview(slug);
    if (isHub) {
      loadHubSnapshot(slug);
      if (pushUrl && window.history && window.history.replaceState) {
        window.history.replaceState(null, "", "?country=" + encodeURIComponent(slug));
      }
    }
  }

  if (selectEl) {
    selectEl.addEventListener("change", function () {
      var slug = resolveSlug(selectEl.value);
      if (slug) {
        selectCountry(slug, true);
        setStatus("Selected " + COUNTRIES[slug] + " (?country=" + slug + ").");
      }
    });
  }

  if (copyLinkBtn) {
    copyLinkBtn.addEventListener("click", function () {
      var slug = currentSlug();
      copyText(shareUrl(slug), "Copied share link for " + (COUNTRIES[slug] || slug.toUpperCase()) + ".");
    });
  }

  if (copyCiteBtn) {
    copyCiteBtn.addEventListener("click", function () {
      var slug = currentSlug();
      copyText(citationText(slug), "Copied citation for " + (COUNTRIES[slug] || slug.toUpperCase()) + ".");
    });
  }

  // Restore ?country=XX on load
  var params = new URLSearchParams(window.location.search || "");
  var qCountry = resolveSlug(params.get("country"));
  if (isHub) {
    if (qCountry) {
      selectCountry(qCountry, false);
    } else {
      updatePreview(currentSlug());
    }
  } else {
    updatePreview(currentSlug());
  }
})();
