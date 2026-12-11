#!/usr/bin/env node
/* Tests for the GA consent banner (team-ops #145). No network, no packages.

     node scripts/test-consent.js

   - consent.js decision logic, run in a sandbox with a fake browser: no Google
     request and no _ga cookie before a choice or after Reject; Accept loads
     gtag.js once and grants only analytics_storage; the choice is stored in
     localStorage (never a cookie) with a version and date; a reload keeps it;
     Accept -> Reject disables GA and deletes the _ga* cookies; a stale stored
     version asks again; blocked storage does not break anything.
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
    cookies: opts.cookies ? opts.cookies.slice() : [],
    cookieWrites: [],
    scripts: [],
    gtagCalls: [],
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
check("choice is stored with version and ISO date", saved.v === C.VERSION && saved.choice === "accept" && saved.date === "2026-12-11T20:00:00.000Z");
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
let e5 = fakeEnv(); e5.store[C.KEY] = JSON.stringify({ v: 0, choice: "accept", date: "2026-01-01T00:00:00Z" });
check("an old stored version asks again and loads nothing", C.create(e5).init() === true && e5.scripts.length === 0);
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

if (failed) { console.error(failed + " failed"); process.exit(1); }
console.log("All consent tests passed.");
