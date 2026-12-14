/* Cookie consent for Google Analytics on ellyokinyo.com (team-ops #145).

   What it does
   - Each page sets Consent Mode v2 to "denied" for analytics_storage,
     ad_storage, ad_user_data and ad_personalization in an inline block before
     this script (see scripts/consent-snippets.js). No Google code is requested
     until the visitor presses Accept.
   - Accept: stores the choice, sets analytics_storage to granted (the ad
     signals stay denied), loads gtag.js and configures the GA4 property named
     in data-ga on this script's tag. Reject (or no choice): nothing from Google
     is loaded, and any _ga* cookie is deleted.
   - Basic consent mode: before a choice, and after Reject, no Google code is
     requested at all (no cookieless pings).
   - The choice is kept in localStorage under "eo-consent" as
     {"choice":"accept"|"reject","timestamp":"<ISO time>","bannerVersion":"..."}.
     No cookie holds the choice. The visitor is asked again when the banner
     version changes or 12 months after the stored timestamp. Every banner text
     version stays in git (scripts/consent-snippets.js, data-banner-version).
     If storage is blocked, the choice lasts for the current page only.
   - Reject or withdrawal: consent update to denied, the _ga* cookies are
     deleted host-only and on the registrable domain (domain=ellyokinyo.com and
     .ellyokinyo.com), on path=/ and on the current path and its parents, and if
     GA had already loaded on this page the page reloads so the loaded tag stops.
     Other open tabs hear the localStorage change and reload too when the stored
     choice is no longer "accept" while GA runs in that tab. On page load, when no
     valid choice is stored, old _ga* cookies are deleted.
   - Any element with data-consent-open (the footer "Cookie settings" link)
     reopens the banner.
   - The read counter (counter.js) is separate and untouched: it sets no cookie.
   No dependencies. Plain ES5. */
(function () {
  "use strict";
  var KEY = "eo-consent";
  /* Must equal data-banner-version on the banner markup (scripts/consent-snippets.js). */
  var BANNER_VERSION = "2026-12-11-v2";
  var MAX_AGE_MS = 365 * 24 * 60 * 60 * 1000;   /* ask again after 12 months */
  var GTAG_SRC = "https://www.googletagmanager.com/gtag/js?id=";

  var CSS =
    ".consent-banner{position:fixed;left:12px;right:12px;bottom:12px;z-index:2147483000;max-width:640px;margin:0 auto;" +
    "background:#1d2021;border:1px solid rgba(204,36,29,.55);border-radius:18px;padding:20px;color:#a89984;" +
    "font-family:inherit;font-size:14px;line-height:1.6;hyphens:none;-webkit-hyphens:none;box-shadow:0 6px 24px rgba(0,0,0,.5)}" +
    ".consent-banner[hidden]{display:none}" +
    ".consent-banner .consent-title{margin:0 0 6px;color:#fbf1c7;font-weight:700;font-size:17px}" +
    ".consent-banner .consent-title:focus:not(:focus-visible){outline:none}" +
    ".consent-banner .consent-title:focus-visible{outline:2px solid #fabd2f;outline-offset:2px}" +
    ".consent-banner p{margin:0 0 14px}" +
    ".consent-banner .consent-facts{font-size:12.5px;color:#948676}" +
    ".consent-banner .consent-facts a{color:#b8bb26;text-decoration:underline;text-underline-offset:2px}" +
    ".consent-actions{display:flex;gap:10px}" +
    ".consent-actions button{flex:1;min-width:0;border:1px solid rgba(204,36,29,.55);background:transparent;color:#fbf1c7;" +
    "border-radius:12px;padding:10px 16px;font-family:inherit;font-size:14px;font-weight:600;cursor:pointer;line-height:1.2}" +
    ".consent-actions button:hover{border-color:#fe8019;color:#fff}" +
    ".consent-actions button:focus-visible,.consent-link:focus-visible{outline:2px solid #fabd2f;outline-offset:2px}" +
    ".consent-link{background:none;border:0;padding:0;font:inherit;color:#b8bb26;text-decoration:underline;text-underline-offset:2px;cursor:pointer}" +
    ".consent-link:hover{color:#fabd2f}" +
    "@media (prefers-reduced-motion:no-preference){.consent-banner{animation:consent-in 160ms ease-out}}" +
    "@keyframes consent-in{from{opacity:0}to{opacity:1}}";

  /* ---- decision logic; env holds everything that touches the browser, so tests can fake it ---- */
  function create(env) {
    var gaLoaded = false;
    var state = { choice: null };

    function read() {
      var raw;
      try { raw = env.storage.getItem(KEY); } catch (e) { return null; }
      if (!raw) return null;
      try {
        var o = JSON.parse(raw);
        var t = o && Date.parse(o.timestamp);
        if (o && o.bannerVersion === BANNER_VERSION && (o.choice === "accept" || o.choice === "reject") &&
            isFinite(t) && t <= env.now() + 60000 && env.now() - t < MAX_AGE_MS) return o.choice;
      } catch (e2) {}
      return null;
    }
    function write(choice) {
      try { env.storage.setItem(KEY, JSON.stringify({ choice: choice, timestamp: new Date(env.now()).toISOString(), bannerVersion: BANNER_VERSION })); } catch (e) {}
    }

    /* "/", the current path, and every parent directory of it (with and without
       a trailing slash), so a cookie set with a narrower path is deleted too. */
    function paths() {
      var p = env.pathname ? String(env.pathname() || "/") : "/", out = ["/"];
      if (p.charAt(0) !== "/") p = "/" + p;
      var segs = p.split("/").filter(function (x) { return x !== ""; });
      for (var i = 1; i <= segs.length; i++) {
        var dir = "/" + segs.slice(0, i).join("/");
        if (out.indexOf(dir) === -1) out.push(dir);
        if ((i < segs.length || /\/$/.test(p)) && out.indexOf(dir + "/") === -1) out.push(dir + "/");
      }
      return out;
    }
    function purge() {
      var host = env.hostname();
      var names = env.cookieNames().filter(function (n) { return n.indexOf("_ga") === 0; });
      var parts = host.split("."), domains = [""];
      if (!/^\d+(\.\d+){3}$/.test(host) && parts.length > 1) {
        for (var i = 0; i <= parts.length - 2; i++) domains.push("." + parts.slice(i).join("."), parts.slice(i).join("."));
      }
      var ps = paths();
      names.forEach(function (n) {
        ps.forEach(function (pth) {
          domains.forEach(function (d) {
            env.setCookie(n + "=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=" + pth + (d ? "; domain=" + d : ""));
          });
        });
      });
    }

    function loadGA() {
      var id = env.gaId;
      if (!id) return;
      env.win["ga-disable-" + id] = false;
      env.gtag("consent", "update", { analytics_storage: "granted" });
      if (gaLoaded) { env.gtag("config", id); return; }
      gaLoaded = true;
      env.loadScript(GTAG_SRC + encodeURIComponent(id));
      env.gtag("js", new Date(env.now()));
      env.gtag("config", id);
    }
    function stopGA() {
      if (env.gaId) env.win["ga-disable-" + env.gaId] = true;
      if (gaLoaded) env.gtag("consent", "update", { analytics_storage: "denied" });
      purge();
      if (gaLoaded) env.reload();                 /* withdrawal: stop the tag that already runs */
    }

    /* Another tab changed localStorage. If GA runs in this tab and the stored
       choice is no longer "accept" (Reject, cleared storage, expired or older
       banner version), stop GA and reload so the loaded tag stops. */
    function storageChanged(key) {
      if (key !== null && key !== KEY) return false;
      var now = read();
      if (now === state.choice) return false;
      state.choice = now;
      if (gaLoaded && now !== "accept") { stopGA(); return true; }
      if (now !== "accept") purge();
      return false;
    }

    return {
      state: state,
      storageChanged: storageChanged,
      read: read,
      init: function () {
        state.choice = read();
        if (state.choice === "accept") { loadGA(); return false; }
        purge();                                   /* cookies from before the banner, or after a Reject */
        return state.choice === null;              /* true: ask */
      },
      accept: function () { state.choice = "accept"; write("accept"); loadGA(); },
      reject: function () { state.choice = "reject"; write("reject"); stopGA(); }
    };
  }

  /* ---- browser glue ---- */
  function boot() {
    var me = document.currentScript;
    var gaId = me ? (me.getAttribute("data-ga") || "") : "";
    window.dataLayer = window.dataLayer || [];
    if (typeof window.gtag !== "function") window.gtag = function () { window.dataLayer.push(arguments); };

    var storage = { getItem: function () { return null }, setItem: function () {} };
    try { if (window.localStorage) storage = window.localStorage; } catch (e) {}

    var core = create({
      gaId: gaId, win: window, storage: storage,
      now: function () { return Date.now(); },
      hostname: function () { return location.hostname; },
      pathname: function () { return location.pathname; },
      cookieNames: function () { return document.cookie ? document.cookie.split(";").map(function (c) { return c.split("=")[0].trim(); }) : []; },
      setCookie: function (s) { document.cookie = s; },
      gtag: function () { window.gtag.apply(window, arguments); },
      reload: function () { location.reload(); },
      loadScript: function (src) {
        var s = document.createElement("script"); s.async = true; s.src = src; document.head.appendChild(s);
      }
    });

    var banner = null, opener = null;
    function style() {
      if (document.getElementById("consent-style")) return;
      var st = document.createElement("style"); st.id = "consent-style"; st.textContent = CSS; document.head.appendChild(st);
    }
    function pad() { document.body.style.paddingBottom = banner && !banner.hidden ? (banner.offsetHeight + 24) + "px" : ""; }
    function show(fromUser) {
      if (!banner) return;
      if (fromUser) opener = document.activeElement;
      banner.hidden = false; pad();
      if (fromUser) { var t = banner.querySelector(".consent-title"); if (t) t.focus(); }
    }
    function hide() {
      if (!banner) return;
      banner.hidden = true; pad();
      if (opener && opener.focus && document.contains(opener)) opener.focus();
      opener = null;
    }

    function ready() {
      style();
      banner = document.getElementById("consent-banner");
      if (core.init()) show(false);
      document.addEventListener("click", function (ev) {
        var el = ev.target && ev.target.closest ? ev.target.closest("[data-consent],[data-consent-open]") : null;
        if (!el) return;
        if (el.hasAttribute("data-consent-open")) { ev.preventDefault(); show(true); return; }
        var v = el.getAttribute("data-consent");
        if (v === "accept") core.accept(); else if (v === "reject") core.reject(); else return;
        hide();
      });
      window.addEventListener("resize", pad);
      window.addEventListener("storage", function (ev) {
        if (!ev || (ev.key !== null && ev.key !== KEY)) return;
        if (core.storageChanged(ev.key)) return;     /* reloading */
        var c = core.read();
        if (c === null) show(false); else if (banner) { banner.hidden = true; pad(); }
      });
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", ready); else ready();
  }

  if (typeof window !== "undefined" && typeof document !== "undefined") boot();
  else if (typeof module === "object" && module.exports) module.exports = { create: create, KEY: KEY, BANNER_VERSION: BANNER_VERSION, MAX_AGE_MS: MAX_AGE_MS };
})();
