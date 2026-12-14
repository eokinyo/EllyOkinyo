/* Searchable country picker for the debt clock (team-ops #143).
   ARIA combobox with a listbox popup and list autocomplete (WAI-ARIA APG
   pattern): typing filters, Down/Up move, Enter opens the country page,
   Escape closes (or clears), Alt+Down opens, Tab leaves. Choosing a country
   navigates to its own URL (/debt-clock/<slug>/). Without JavaScript the page
   shows the plain list of links (nav.country-links) instead. No storage. */
(function () {
  "use strict";
  function init(box) {
    var input = box.querySelector('[role="combobox"]');
    var list = box.querySelector('[role="listbox"]');
    var toggle = box.querySelector(".cbx-toggle");
    var status = box.querySelector(".cbx-status");
    var opts = [].slice.call(list.querySelectorAll('[role="option"]'));
    var current = input.getAttribute("data-current") || "";
    var active = -1, shown = opts.slice();

    function norm(s) { return String(s).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, ""); }
    function isOpen() { return input.getAttribute("aria-expanded") === "true"; }
    function setActive(i) {
      active = i;
      opts.forEach(function (o) { o.classList.remove("is-active"); });
      if (i >= 0 && shown[i]) {
        shown[i].classList.add("is-active");
        input.setAttribute("aria-activedescendant", shown[i].id);
        if (shown[i].scrollIntoView) shown[i].scrollIntoView({ block: "nearest" });
      } else input.removeAttribute("aria-activedescendant");
    }
    function announce() {
      status.textContent = shown.length ? shown.length + (shown.length === 1 ? " country" : " countries") + " available." : "No country matches.";
    }
    function filter() {
      var q = norm(input.value.trim());
      /* the current country's own name in the box means "show all" */
      var all = !q || input.value === current;
      shown = opts.filter(function (o) {
        var hit = all || norm(o.getAttribute("data-name")).indexOf(q) !== -1 || o.getAttribute("data-slug") === q;
        o.hidden = !hit;
        return hit;
      });
      box.querySelector(".cbx-empty").hidden = shown.length > 0;
      setActive(-1);
      announce();
    }
    function open() {
      if (isOpen()) return;
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-expanded", "true");
      filter();
    }
    function close() {
      list.hidden = true;
      input.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-expanded", "false");
      setActive(-1);
    }
    function go(o) {
      if (!o) return;
      input.value = o.getAttribute("data-name");
      close();
      if (o.getAttribute("aria-selected") === "true") return;
      window.location.href = o.getAttribute("data-href");
    }

    input.addEventListener("input", function () { open(); filter(); });
    input.addEventListener("focus", function () { if (input.value === current) input.select(); });
    input.addEventListener("click", function () { if (isOpen()) close(); else open(); });
    input.addEventListener("keydown", function (e) {
      var k = e.key;
      if (k === "ArrowDown") {
        e.preventDefault();
        if (!isOpen()) { open(); if (e.altKey) return; }
        setActive(Math.min(active + 1, shown.length - 1));
      } else if (k === "ArrowUp") {
        e.preventDefault();
        if (!isOpen()) { open(); setActive(shown.length - 1); return; }
        setActive(active <= 0 ? shown.length - 1 : active - 1);
      } else if (k === "Enter") {
        if (isOpen() && active >= 0) { e.preventDefault(); go(shown[active]); }
        else if (isOpen() && shown.length === 1) { e.preventDefault(); go(shown[0]); }
      } else if (k === "Escape") {
        if (isOpen()) { e.preventDefault(); close(); }
        else if (input.value) { e.preventDefault(); input.value = ""; }
      } else if (k === "Tab") {
        close();
      }
    });
    input.addEventListener("blur", function () {
      setTimeout(function () {
        if (!box.contains(document.activeElement)) { close(); if (!input.value.trim()) input.value = current; }
      }, 120);
    });
    toggle.addEventListener("click", function () { if (isOpen()) close(); else { open(); } input.focus(); });
    list.addEventListener("mousedown", function (e) { e.preventDefault(); });   /* keep focus in the input */
    list.addEventListener("click", function (e) {
      var o = e.target.closest ? e.target.closest('[role="option"]') : null;
      if (o) go(o);
    });
    document.addEventListener("click", function (e) { if (!box.contains(e.target)) close(); });

    box.hidden = false;
    var nav = document.querySelector("nav.country-links[data-nojs]");
    if (nav) nav.hidden = true;
  }
  function boot() { [].forEach.call(document.querySelectorAll(".cbx"), init); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
