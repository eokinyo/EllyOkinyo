#!/usr/bin/env node
/* Tests for the GA consent banner (team-ops #145). No network, no packages.

     node scripts/test-consent.js

   - consent.js decision logic, run in a sandbox with a fake browser: no Google
     request and no _ga cookie before a choice or after Reject; Accept loads
     gtag.js once and grants only analytics_storage; the choice is stored in
     localStorage (never a cookie) with a timestamp and banner version; a reload
     keeps it; Accept -> Reject deletes the _ga* cookies on both domain variants
     and reloads; an older banner version or a choice over 12 months old asks
     again; the ad signals are never granted; blocked storage is safe.
   - Every HTML page carries exactly the markup in scripts/consent-snippets.js
     (scripts/apply-consent.js --check), and build-posts.js pages use it.
   The real-browser check (headless Chrome, cookies and network log) is in the
   PR receipt on team-ops #145. Not deployed (scripts/ is in hosting.ignore). */
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const root = path.resolve(__dirname, "..");
let failed = 0;
function check(name, cond) { if (cond) console.log("ok  " + name); else { failed++; console.error("FAIL " + name); } }

const C = require(path.join(root, "consent.js"));

function fakeEnv(opts) {
  opts = opts || {};
  const store = {};
  const e = {
    gaId: "G-TEST",
    win: {},
    now: function () { return Date.UTC(2026, 11, 11, 20, 0, 0); },
    hostname: function () { return opts.host || "www.ellyokinyo.com"; },
    pathname: function () { return opts.path || "/"; },
    cookies: opts.cookies ? opts.cookies.slice() : [],
    cookieWrites: [],
    scripts: [],
    gtagCalls: [],
    reloads: 0,
    storage: opts.noStorage
      ? { getItem: function () { throw new Error("blocked"); }, setItem: function () { throw new Error("blocked"); } }
      : { getItem: function (k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; }, setItem: function (k, v) { store[k] = String(v); } },
    store: store
  };
  e.cookieNames = function () { return e.cookies.map(function (c) { return c.split("=")[0]; }); };
  e.setCookie = function (s) {
    e.cookieWrites.push(s);
    if (/expires=Thu, 01 Jan 1970/.test(s)) { const n = s.split("=")[0]; e.cookies = e.cookies.filter(function (c) { return c.split("=")[0] !== n; }); }
  };
  e.gtag = function () { e.gtagCalls.push(Array.prototype.slice.call(arguments)); };
  e.loadScript = function (src) { e.scripts.push(src); };
  e.reload = function () { e.reloads++; };
  return e;
}
function calls(e, kind) { return e.gtagCalls.filter(function (c) { return c[0] === kind; }); }

/* 1. first visit: ask, load nothing */
let e = fakeEnv();
let c = C.create(e);
check("first visit asks for a choice", c.init() === true);
check("no Google script before a choice", e.scripts.length === 0);
check("no gtag js/config before a choice", calls(e, "js").length === 0 && calls(e, "config").length === 0);
check("nothing is stored before a choice", Object.keys(e.store).length === 0);

/* 2. Accept */
c.accept();
check("Accept loads gtag.js once, for the configured id", e.scripts.length === 1 && e.scripts[0] === "https://www.googletagmanager.com/gtag/js?id=G-TEST");
check("Accept grants analytics_storage only", JSON.stringify(calls(e, "consent")) === '[["consent","update",{"analytics_storage":"granted"}]]');
check("Accept configures GA once", calls(e, "config").length === 1 && calls(e, "js").length === 1);
const saved = JSON.parse(e.store[C.KEY]);
check("choice is stored with timestamp and banner version", saved.choice === "accept" && saved.timestamp === "2026-12-11T20:00:00.000Z" && saved.bannerVersion === C.BANNER_VERSION && Object.keys(saved).length === 3);
check("the choice is not written to a cookie", !e.cookieWrites.some(function (w) { return w.indexOf(C.KEY) !== -1; }));

/* 3. reload after Accept keeps the choice and loads GA without asking */
let e2 = fakeEnv(); e2.store[C.KEY] = e.store[C.KEY]; e2.storage = e.storage;
let c2 = C.create(e2);
check("reload after Accept does not ask", c2.init() === false);
check("reload after Accept loads gtag.js", e2.scripts.length === 1 && calls(e2, "config").length === 1);

/* 4. Accept -> Reject deletes _ga* cookies and disables GA */
e.cookies = ["_ga=GA1.1.1", "_ga_ABC123=GS1.1.2", "theme=dark"];
c.reject();
check("Reject deletes _ga and _ga_<id> but keeps other cookies", e.cookies.length === 1 && e.cookies[0] === "theme=dark");
check("Reject deletes on the host and its parent domains", e.cookieWrites.some(function (w) { return /domain=\.ellyokinyo\.com/.test(w); }) && e.cookieWrites.some(function (w) { return /^_ga=; .*path=\/$/.test(w); }));
check("withdrawal reloads the page once GA had loaded", e.reloads === 1);
check("Reject sets the ga-disable flag", e.win["ga-disable-G-TEST"] === true);
check("Reject sends analytics_storage denied", JSON.stringify(calls(e, "consent")[1]) === '["consent","update",{"analytics_storage":"denied"}]');
check("Reject is stored", JSON.parse(e.store[C.KEY]).choice === "reject");

/* 5. Reject first: nothing loads, stale cookies from before the banner are removed */
let e3 = fakeEnv({ cookies: ["_ga=old", "_ga_X=old"] });
let c3 = C.create(e3);
c3.init();
check("stale _ga cookies are deleted when there is no consent", e3.cookies.length === 0);
c3.reject();
check("Reject loads nothing", e3.scripts.length === 0 && calls(e3, "config").length === 0 && calls(e3, "js").length === 0);
let e4 = fakeEnv(); e4.storage = e3.storage; e4.store = e3.store;
let c4 = C.create(e4);
check("reload after Reject does not ask and loads nothing", c4.init() === false && e4.scripts.length === 0);

/* 6. old version asks again; garbage is ignored; blocked storage is safe */
let e5 = fakeEnv(); e5.store[C.KEY] = JSON.stringify({ choice: "accept", timestamp: "2026-12-01T00:00:00Z", bannerVersion: "2026-12-11-v1" });
check("an older banner version asks again and loads nothing", C.create(e5).init() === true && e5.scripts.length === 0);
let e5b = fakeEnv(); e5b.store[C.KEY] = JSON.stringify({ v: 1, choice: "accept", date: "2026-12-11T19:00:00Z" });
check("the first-release record format asks again", C.create(e5b).init() === true && e5b.scripts.length === 0);
let e6 = fakeEnv(); e6.store[C.KEY] = "not json";
check("a corrupt stored value asks again", C.create(e6).init() === true && e6.scripts.length === 0);
let e7 = fakeEnv({ noStorage: true }); let c7 = C.create(e7);
check("blocked storage asks and does not throw", c7.init() === true);
c7.accept();
check("blocked storage: Accept still works for this page", e7.scripts.length === 1);

/* 7. Accept twice does not load the script twice; re-Accept after Reject re-enables */
c.accept();
check("Accept after Reject in the same page reuses the loaded tag", e.scripts.length === 1 && e.win["ga-disable-G-TEST"] === false);

/* 8. IP hosts and bare hosts do not make bad cookie domains */
let e8 = fakeEnv({ host: "127.0.0.1", cookies: ["_ga=1"] }); C.create(e8).init();
check("an IP host only gets a host-only delete", e8.cookieWrites.length === 1 && e8.cookieWrites[0].indexOf("domain=") === -1);

/* 9. pages and generated pages carry the shared markup */
let out = "";
try { out = execFileSync(process.execPath, [path.join(__dirname, "apply-consent.js"), "--check"], { encoding: "utf8" }); } catch (err) { out = String(err.stdout || "") + String(err.stderr || ""); }
check("every page carries the shared consent markup (apply-consent --check)", /up to date/.test(out));
const S = require("./consent-snippets.js");
const bp = fs.readFileSync(path.join(__dirname, "build-posts.js"), "utf8");
check("build-posts.js pages use the shared head, banner and footer", /\$\{CONSENT\.HEAD\}/.test(bp) && /\$\{CONSENT\.BANNER\}/.test(bp) && /\$\{CONSENT\.FOOT_P\}/.test(bp));
check("banner buttons are identical in markup apart from the action", /data-consent="reject">Reject<\/button><button type="button" data-consent="accept">Accept<\/button>/.test(S.BANNER));
const src = fs.readFileSync(path.join(root, "consent.js"), "utf8");
check("consent.js has no cookie write for the choice and no third-party host other than gtag.js", src.split("https://").length === 2);
check("consent.js: Reject and Accept buttons share one CSS rule", (src.match(/\.consent-actions button\{/g) || []).length === 1);


/* 10. Sisu's review (team-ops #145): 12-month re-ask, ad signals never granted, basic mode, withdrawal on both domain variants */
function stored(choice, iso) { return JSON.stringify({ choice: choice, timestamp: iso, bannerVersion: C.BANNER_VERSION }); }
let m1 = fakeEnv(); m1.store[C.KEY] = stored("accept", "2025-12-12T20:00:00Z");   /* 364 days before the mocked now */
check("a consent 364 days old is still valid", C.create(m1).init() === false && m1.scripts.length === 1);
let m2 = fakeEnv(); m2.store[C.KEY] = stored("accept", "2025-12-11T19:59:00Z");   /* just over 12 months */
check("a consent over 12 months old asks again and loads nothing", C.create(m2).init() === true && m2.scripts.length === 0);
let m3 = fakeEnv(); m3.store[C.KEY] = stored("reject", "2025-11-01T00:00:00Z");
check("a Reject over 12 months old asks again too", C.create(m3).init() === true);
let m4 = fakeEnv(); m4.store[C.KEY] = stored("accept", "2027-06-01T00:00:00Z");
check("a timestamp in the future is not trusted", C.create(m4).init() === true && m4.scripts.length === 0);
let m5 = fakeEnv(); let c5 = C.create(m5); c5.init(); c5.accept(); c5.reject(); c5.accept();
const grants = m5.gtagCalls.filter(function (x) { return x[0] === "consent"; }).map(function (x) { return x[2]; });
check("ad_storage, ad_user_data and ad_personalization are never granted",
  grants.every(function (g) { return !("ad_storage" in g) && !("ad_user_data" in g) && !("ad_personalization" in g); }) && grants.length >= 2);
let m6 = fakeEnv(); let c6 = C.create(m6); c6.init(); c6.reject();
check("basic mode: Reject sends no gtag call at all (no pings)", m6.gtagCalls.length === 0 && m6.scripts.length === 0 && m6.reloads === 0);
let m7 = fakeEnv({ host: "ellyokinyo.com", cookies: ["_ga=GA1.1.1", "_ga_B32YHK02EX=GS1.1.1"] });
m7.store[C.KEY] = stored("accept", "2026-12-10T00:00:00Z");
let c7b = C.create(m7); c7b.init(); c7b.reject();
const dels = function (name) { return m7.cookieWrites.filter(function (w) { return w.indexOf(name + "=;") === 0; }); };
["_ga", "_ga_B32YHK02EX"].forEach(function (n) {
  const w = dels(n);
  check("withdrawal deletes " + n + " host-only, on domain=ellyokinyo.com and on .ellyokinyo.com, path=/",
    w.some(function (x) { return / path=\/$/.test(x); }) && w.some(function (x) { return /domain=ellyokinyo\.com$/.test(x); }) && w.some(function (x) { return /domain=\.ellyokinyo\.com$/.test(x); }) &&
    w.every(function (x) { return /expires=Thu, 01 Jan 1970 00:00:00 GMT; path=\//.test(x); }));
});
check("withdrawal leaves no _ga cookie and reloads", m7.cookies.length === 0 && m7.reloads === 1);
check("banner markup and consent.js carry the same banner version", S.BANNER.indexOf('data-banner-version="' + C.BANNER_VERSION + '"') !== -1 && S.BANNER_VERSION === C.BANNER_VERSION);
check("banner states the tool, purpose, no marketing use, the Cookie Settings route and links the Google privacy policy",
  ["This site uses Google Analytics to count page visits", "Cookie Settings in the footer", "Analytics measures which pages are opened", "No information is used for marketing", "https://policies.google.com/privacy"].every(function (t) { return S.BANNER.indexOf(t) !== -1; }));


/* 11. Rauta's follow-up review (#145, 11 Dec 21:55): parent paths, storage event across tabs, focus outline, no choice on load */
function acceptedTab(opts) {
  const en = fakeEnv(opts);
  en.store[C.KEY] = stored("accept", "2026-12-10T00:00:00Z");
  const cc = C.create(en); cc.init();
  return [en, cc];
}
let p1 = fakeEnv({ path: "/writing/household-incomes-2026.html", cookies: ["_ga=1", "_ga_B32YHK02EX=1"] });
C.create(p1).reject();
const wp = p1.cookieWrites.filter(function (w) { return w.indexOf("_ga=;") === 0 && / path=\/writing$/.test(w) || /^_ga=; .*path=\/writing(;|$)/.test(w); });
check("Reject on an article deletes _ga on the parent path /writing, host-only and on both domain variants",
  wp.some(function (w) { return w.indexOf("domain=") === -1; }) && wp.some(function (w) { return /domain=www\.ellyokinyo\.com$/.test(w); }) && wp.some(function (w) { return /domain=\.ellyokinyo\.com$/.test(w); }), wp.join(" | "));
check("Reject on an article still deletes on path=/", p1.cookieWrites.some(function (w) { return /^_ga=; .*path=\/(;|$)/.test(w); }));
let p2 = fakeEnv({ path: "/a/b/c/", cookies: ["_ga=1"] }); C.create(p2).reject();
const got = p2.cookieWrites.filter(function (w) { return w.indexOf("domain=") === -1; }).map(function (w) { return /path=([^;]*)/.exec(w)[1]; });
check("deeper paths delete on every parent directory", ["/", "/a", "/a/", "/a/b", "/a/b/", "/a/b/c", "/a/b/c/"].every(function (x) { return got.indexOf(x) !== -1; }), got.join(" "));

let [t1, tc1] = acceptedTab({ cookies: ["_ga=1", "_ga_B32YHK02EX=1"] });
t1.store[C.KEY] = stored("reject", "2026-12-11T20:00:00Z");
check("storage event: another tab rejects -> this tab stops GA and reloads", tc1.storageChanged(C.KEY) === true && t1.reloads === 1 && t1.cookies.length === 0 && t1.win["ga-disable-G-TEST"] === true);

let [t2, tc2] = acceptedTab();
check("storage event for another key is ignored", tc2.storageChanged("other") === false && t2.reloads === 0);
let [t3, tc3] = acceptedTab();
t3.store[C.KEY] = stored("accept", "2026-12-11T20:00:00Z");
check("storage event that keeps accept does not reload", tc3.storageChanged(C.KEY) === false && t3.reloads === 0);
let [t4, tc4] = acceptedTab({ cookies: ["_ga=1"] });
delete t4.store[C.KEY];
check("storage event: cleared storage while GA runs -> stop and reload", tc4.storageChanged(null) === true && t4.reloads === 1 && t4.cookies.length === 0);
let t5 = fakeEnv({ cookies: ["_ga=1"] }); let tc5 = C.create(t5); tc5.init();   /* no choice, banner shown, no GA */
t5.store[C.KEY] = stored("reject", "2026-12-11T20:00:00Z");
check("storage event in a tab without GA does not reload", tc5.storageChanged(C.KEY) === false && t5.reloads === 0);
t5.store[C.KEY] = stored("accept", "2026-12-11T20:00:00Z");
tc5.storageChanged(C.KEY);
check("storage event: another tab accepts -> this tab loads nothing by itself and does not reload", t5.scripts.length === 0 && t5.reloads === 0 && tc5.state.choice === "accept");

const consentSrc = fs.readFileSync(path.join(__dirname, "..", "consent.js"), "utf8");
check("the browser listens for the storage event", /window\.addEventListener\("storage"/.test(consentSrc));
check("banner title has a visible :focus-visible outline in the site palette", /\.consent-title:focus-visible\{outline:2px solid #fabd2f;outline-offset:2px\}/.test(consentSrc) && !/\.consent-title:focus\{outline:none\}/.test(consentSrc));

let n1 = fakeEnv({ cookies: ["_ga=old", "_ga_B32YHK02EX=old"] });
check("page load with no stored choice deletes old _ga* cookies and asks", C.create(n1).init() === true && n1.cookies.length === 0 && n1.cookieWrites.some(function (w) { return /domain=\.ellyokinyo\.com/.test(w); }));
let n2 = fakeEnv({ cookies: ["_ga=old"] }); n2.store[C.KEY] = stored("accept", "2025-12-01T00:00:00Z");
check("page load with an expired stored choice deletes old _ga* cookies", C.create(n2).init() === true && n2.cookies.length === 0);

if (failed) { console.error(failed + " failed"); process.exit(1); }
console.log("All consent tests passed.");
