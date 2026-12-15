#!/usr/bin/env node
/* Fail when a file Firebase Hosting would upload contains owner-tool copy,
   or disallowed analytics/tracking code, or when /owner-ui.js would be part of
   that upload. Require the consent-gated GA4 setup (see GA4 note below) on every
   uploaded HTML page. No dependencies. Also run by hosting predeploy. */
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");

const CHROME = [
  "isn't the owner",
  "isn\u2019t the owner",
  "Today's Tasks",
  "Today\u2019s Tasks",
  "Signed in, but",
  "Lm1lDi6wjRfPVbd6SfxfFZfa6RC3",
  "wantsAdmin",
  "#admin",
  "?admin",
  'has("admin")',
  "has('admin')"
];

/* Markup that lives only in the owner tools. A public file must not carry it. */
const OWNER_MARKUP = [
  "Portfolio data (not shown publicly)",
  "owner-banner",
  "paste it into"
];

/* No email address in served files (removed 29 Oct 2026; visitors use the
   contact form instead). Written as patterns so this file does not hold the
   address itself: any "mailto:" followed by an address, and any gmail.com or
   googlemail.com address. share.js builds a "mailto:?subject=..." link with no
   address; that is allowed. */
const MAILTO_WITH_ADDRESS = /mailto:\s*[^?\s"'<>]*@/i;
const GMAIL_ADDRESS = /[A-Za-z0-9._%+-]+@(?:gmail|googlemail)\.com/i;
const OBFUSCATED_ADDRESS = /[A-Za-z0-9._-]+(?:&#0*64;|&#x0*40;|&commat;)[A-Za-z0-9.-]+\.[a-z]{2,}/i;

/* GA4 (G-B32YHK02EX) runs only after the visitor accepts (team-ops #145).
   Every uploaded HTML page must carry, in this order: the Consent Mode v2
   default-denied block, then the /consent.js tag that names the GA4 id and
   loads gtag.js only after Accept. No page may load gtag.js or configure GA
   itself. Every page also needs the banner markup, the footer "Cookie Settings"
   link and the banner's link to the Google privacy policy. consent.js must hold the
   gtag.js loader inside loadGA() and never grant the ad signals. The Firebase
   Analytics SDK and other GA/Firebase analytics APIs stay banned. */
const GA4_ID = "G-B32YHK02EX";
const GA4_LOADER = "https://www.googletagmanager.com/gtag/js?id=";
const CONSENT_DEFAULT = /gtag\('consent',\s*'default',\s*\{\s*'ad_storage':\s*'denied',\s*'analytics_storage':\s*'denied',\s*'ad_user_data':\s*'denied',\s*'ad_personalization':\s*'denied'\s*\}\s*\)/;
const CONSENT_TAG = '<script src="/consent.js" data-ga="' + GA4_ID + '" defer></script>';
const CONSENT_PAGE_NEEDLES = [
  'id="consent-banner"',
  'data-consent="accept"',
  'data-consent="reject"',
  "data-consent-open",
  "https://policies.google.com/privacy",
  "Cookie Settings"
];
const ANALYTICS = [
  "firebase-analytics",
  "getAnalytics("
];

const TEXT_EXT = {
  ".html": true,
  ".js": true,
  ".css": true,
  ".svg": true,
  ".txt": true,
  ".xml": true,
  ".json": true
};

function loadHosting() {
  const cfg = JSON.parse(fs.readFileSync(path.join(root, "firebase.json"), "utf8"));
  const hosting = cfg && cfg.hosting;
  if (!hosting || !Array.isArray(hosting.ignore)) {
    throw new Error("firebase.json hosting.ignore is required");
  }
  return hosting;
}

/* Gitignore-style match for the patterns in firebase.json hosting.ignore.
   Checked against the `ignore` package for every file in this repo. */
function globBody(pattern) {
  let out = "";
  let i = 0;
  while (i < pattern.length) {
    const c = pattern[i];
    if (c === "*" && pattern[i + 1] === "*") {
      if (pattern[i + 2] === "/") {
        out += "(?:.*/)?";
        i += 3;
        continue;
      }
      out += ".*";
      i += 2;
      continue;
    }
    if (c === "*") { out += "[^/]*"; i++; continue; }
    if (c === "?") { out += "[^/]"; i++; continue; }
    if ("\\^$+()|{}[].".includes(c)) out += "\\" + c;
    else out += c;
    i++;
  }
  return out;
}

function ignoreMatch(pattern, rel) {
  let p = pattern;
  if (p.endsWith("/")) p = p.slice(0, -1);
  const hasSlash = p.includes("/");
  if (p.startsWith("/")) p = p.slice(1);
  const body = globBody(p);
  if (!hasSlash) return new RegExp("(?:^|/)" + body + "$").test(rel);
  return new RegExp("^" + body + "$").test(rel);
}

function isIgnored(rel, patterns) {
  return patterns.some(function (p) { return ignoreMatch(p, rel); });
}

function walk(dir, base, patterns, found) {
  const names = fs.readdirSync(dir);
  for (let i = 0; i < names.length; i++) {
    const name = names[i];
    if (name === ".git" || name === "node_modules") continue;
    const rel = base ? base + "/" + name : name;
    const abs = path.join(dir, name);
    const st = fs.statSync(abs);
    if (st.isDirectory()) {
      if (!isIgnored(rel, patterns)) walk(abs, rel, patterns, found);
      continue;
    }
    if (!st.isFile()) continue;
    if (isIgnored(rel, patterns)) continue;
    found.push(rel);
  }
}

function findHit(text, needles) {
  for (let i = 0; i < needles.length; i++) {
    const n = needles[i];
    const at = text.indexOf(n);
    if (at !== -1) return n;
  }
  return "";
}

function main() {
  const problems = [];
  const hosting = loadHosting();
  const patterns = hosting.ignore;

  if (patterns.indexOf("owner-ui.js") === -1) {
    problems.push('hosting ignore list does not contain "owner-ui.js"');
  }
  if (patterns.indexOf("scripts/**") === -1) {
    problems.push('hosting ignore list does not contain "scripts/**"');
  }

  const samples = {
    "owner-ui.js": true,
    "scripts/owner-ui.js": true,
    "dev/fixtures.js": true,
    "theme-preview.html": true,
    "firestore.rules": true,
    "DEPLOY.md": true,
    ".firebaserc": true,
    ".git/config": true,
    "firebase.json": true,
    "index.html": false,
    "writing/kenya-remittances-2026.html": false,
    "robots.txt": false,
    "sitemap.xml": false,
    "favicon.svg": false,
    "config.js": false,
    "counter.js": false
  };
  Object.keys(samples).forEach(function (rel) {
    const got = isIgnored(rel, patterns);
    if (got !== samples[rel]) {
      problems.push("ignore matcher: " + rel + " expected " + (samples[rel] ? "ignored" : "uploaded") + " but was " + (got ? "ignored" : "uploaded"));
    }
  });

  /* team-ops #137: no rewrite may serve /index.html for missing paths (soft
     404s). Missing paths must return a real 404 with 404.html. /owner-ui.js
     stays out of the upload through hosting.ignore. */
  const rewrites = Array.isArray(hosting.rewrites) ? hosting.rewrites : [];
  rewrites.forEach(function (r) {
    if (r && r.destination === "/index.html") {
      problems.push("hosting rewrite " + JSON.stringify(r.source) + " serves /index.html for missing paths (soft 404); remove it");
    }
  });

  if (fs.existsSync(path.join(root, "owner-ui.js"))) {
    problems.push("owner-ui.js is still in the hosting root; move it under scripts/ so the upload cannot include it");
  }

  const ownerPath = path.join(root, "scripts", "owner-ui.js");
  if (!fs.existsSync(ownerPath)) {
    problems.push("scripts/owner-ui.js is missing");
  } else {
    const owner = fs.readFileSync(ownerPath, "utf8");
    const hit = findHit(owner, CHROME);
    if (hit) problems.push("scripts/owner-ui.js contains " + JSON.stringify(hit));
    if (owner.indexOf("window.OwnerUI") === -1) problems.push("scripts/owner-ui.js does not install window.OwnerUI");
  }

  const uploaded = [];
  walk(root, "", patterns, uploaded);
  uploaded.forEach(function (rel) {
    const ext = path.extname(rel).toLowerCase();
    if (!TEXT_EXT[ext]) return;
    const text = fs.readFileSync(path.join(root, rel), "utf8");
    const hit = findHit(text, CHROME.concat(OWNER_MARKUP));
    if (hit) problems.push(rel + " contains " + JSON.stringify(hit));
    if (MAILTO_WITH_ADDRESS.test(text)) problems.push(rel + " contains a mailto: link with an address (use the contact form)");
    if (GMAIL_ADDRESS.test(text)) problems.push(rel + " contains a gmail.com address");
    if (OBFUSCATED_ADDRESS.test(text)) problems.push(rel + " contains an obfuscated email address");
    const tracker = findHit(text, ANALYTICS);
    if (tracker) problems.push(rel + " contains analytics code " + JSON.stringify(tracker) + " (only the approved GA4 gtag.js snippet is allowed; remove it)");
    if (ext === ".html") {
      if (text.indexOf("googletagmanager.com") !== -1) problems.push(rel + " loads googletagmanager.com directly; gtag.js must load only through /consent.js after Accept");
      if (/google-analytics\.com/i.test(text)) problems.push(rel + " names google-analytics.com; GA must load only through /consent.js after Accept");
      if (/gtag\(\s*['"]config['"]/.test(text) || /gtag\(\s*['"]js['"]/.test(text)) problems.push(rel + " configures GA itself; only /consent.js may do that, after Accept");
      const def = CONSENT_DEFAULT.exec(text);
      const tagAt = text.indexOf(CONSENT_TAG);
      if (!def) problems.push(rel + " is missing the Consent Mode v2 default-denied block (all four signals denied)");
      if (tagAt === -1) problems.push(rel + " is missing " + CONSENT_TAG);
      if (def && tagAt !== -1 && def.index > tagAt) problems.push(rel + " sets the consent default after the consent.js tag; it must come first");
      CONSENT_PAGE_NEEDLES.forEach(function (n) {
        if (text.indexOf(n) === -1) problems.push(rel + " is missing consent markup: " + n);
      });
    }
    if (ext === ".js") {
      if (/google-analytics\.com/i.test(text)) problems.push(rel + " names google-analytics.com; GA must load only through /consent.js after Accept");
      if (rel !== "consent.js") {
        if (text.indexOf("googletagmanager.com") !== -1) problems.push(rel + " loads googletagmanager.com; only /consent.js may do that, after Accept");
        if (/gtag\(\s*['"]config['"]/.test(text) || /gtag\(\s*['"]js['"]/.test(text)) problems.push(rel + " configures GA; only /consent.js may do that, after Accept");
      }
    }
  });

  const consentPath = path.join(root, "consent.js");
  if (!fs.existsSync(consentPath)) {
    problems.push("consent.js is missing");
  } else {
    const c = fs.readFileSync(consentPath, "utf8");
    const fn = c.indexOf("function loadGA()");
    const uses = c.split("GTAG_SRC");
    /* the URL is held in GTAG_SRC (named once, defined once) and used once, inside loadGA() */
    if (fn === -1 || c.split(GA4_LOADER).length !== 2 || uses.length !== 3 || c.indexOf("GTAG_SRC +") < fn) problems.push("consent.js must load gtag.js only inside loadGA()");
    if (/(ad_storage|ad_user_data|ad_personalization)\s*:\s*["']granted["']/.test(c)) problems.push("consent.js grants an ad signal; only analytics_storage may be granted");
    if (!/analytics_storage:\s*"granted"/.test(c)) problems.push("consent.js never grants analytics_storage");
    if (/document\.cookie\s*=\s*[^;]*eo-consent/.test(c)) problems.push("consent.js must keep the choice in localStorage, not a cookie");
    const bv = /var BANNER_VERSION = "([^"]+)"/.exec(c);
    if (!bv) problems.push("consent.js must set BANNER_VERSION (the stored consent record names the banner text shown)");
    else uploaded.filter(function (rel) { return path.extname(rel).toLowerCase() === ".html"; }).forEach(function (rel) {
      const t = fs.readFileSync(path.join(root, rel), "utf8");
      if (t.indexOf('data-banner-version="' + bv[1] + '"') === -1) problems.push(rel + " banner version does not match consent.js BANNER_VERSION " + bv[1]);
    });
    if (!/MAX_AGE_MS = 365 \* 24 \* 60 \* 60 \* 1000/.test(c)) problems.push("consent.js must ask again after 12 months (MAX_AGE_MS)");
  }

  if (problems.length) {
    console.error("Public surface check failed.");
    problems.forEach(function (line) { console.error("  - " + line); });
    process.exit(1);
  }
  console.log("Public surface check passed. " + uploaded.length + " uploaded files scanned.");
}

main();
