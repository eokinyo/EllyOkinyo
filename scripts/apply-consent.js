#!/usr/bin/env node
/* Put the consent markup (scripts/consent-snippets.js) into every HTML page.

     node scripts/apply-consent.js            rewrite pages that differ
     node scripts/apply-consent.js --check    write nothing; exit 1 if a page differs

   Pages: index.html, 404.html, economics/index.html, writing/*.html and any HTML under debt-clock/. Safe to run again: marked
   blocks are replaced, never duplicated. For a new article page, copy an
   existing page and run this. Not deployed (scripts/ is in hosting.ignore). */
const fs = require("fs");
const path = require("path");
const S = require("./consent-snippets.js");

const root = path.resolve(__dirname, "..");

function pages() {
  const out = ["index.html", "404.html"];
  fs.readdirSync(path.join(root, "writing")).filter(function (f) { return /\.html$/.test(f); }).sort()
    .forEach(function (f) { out.push("writing/" + f); });
  out.push("economics/index.html");
  /* Any page under debt-clock/ (team-ops #143) gets the same component. */
  (function walk(dir) {
    const abs = path.join(root, dir);
    if (!fs.existsSync(abs)) return;
    fs.readdirSync(abs).sort().forEach(function (n) {
      const rel = dir + "/" + n;
      if (fs.statSync(path.join(root, rel)).isDirectory()) walk(rel);
      else if (/\.html$/.test(n)) out.push(rel);
    });
  })("debt-clock");
  return out;
}

function between(html, start, end, replacement) {
  const a = html.indexOf(start), b = html.indexOf(end);
  if (a === -1 || b === -1 || b < a) return null;
  return html.slice(0, a) + replacement + html.slice(b + end.length);
}

function transform(rel, html) {
  const home = rel === "index.html";
  /* 1. head block: replace the marked block, or the original unconditional GA tag */
  let out = between(html, "<!-- consent-head:start", "<!-- consent-head:end -->", S.HEAD);
  if (out === null) {
    const old = /<!-- Google tag \(gtag\.js\) -->\s*<script async src="https:\/\/www\.googletagmanager\.com\/gtag\/js\?id=[A-Z0-9-]+"><\/script>\s*<script>[\s\S]*?<\/script>/;
    if (!old.test(html)) throw new Error(rel + ": no GA tag and no consent block found in <head>");
    out = html.replace(old, function () { return S.HEAD; });
  }
  /* 2. banner right after <body>, so keyboard users reach it first */
  const b = between(out, "<!-- consent-banner:start", "<!-- consent-banner:end -->", S.BANNER);
  if (b !== null) out = b;
  else {
    if (!/<body[^>]*>/.test(out)) throw new Error(rel + ": no <body>");
    out = out.replace(/<body([^>]*)>/, function (m) { return m + "\n" + S.BANNER; });
  }
  /* 3. footer wording and settings link */
  if (home) {
    const re = /<div class="privacy-note"[^>]*>[\s\S]*?<\/div>/;
    if (!re.test(out)) throw new Error(rel + ": no privacy-note");
    out = out.replace(re, function () { return S.FOOT_HOME; });
  } else {
    const re = /<p class="privacy"[^>]*>[\s\S]*?<\/p>/;
    if (re.test(out)) out = out.replace(re, function () { return S.FOOT_P; });
    else {
      if (out.indexOf("</footer>") === -1) throw new Error(rel + ": no <footer>");
      out = out.replace("</footer>", function () { return "  " + S.FOOT_P + "\n</footer>"; });
    }
  }
  return out;
}

function main(argv) {
  const check = argv.indexOf("--check") !== -1;
  const stale = [];
  pages().forEach(function (rel) {
    const p = path.join(root, rel);
    const before = fs.readFileSync(p, "utf8");
    const crlf = before.indexOf("\r\n") !== -1;
    const lf = before.replace(/\r\n/g, "\n");
    let after = transform(rel, lf);
    if (crlf) after = after.replace(/\n/g, "\r\n");
    if (after !== before) {
      stale.push(rel);
      if (!check) fs.writeFileSync(p, after);
    }
  });
  if (check) {
    if (stale.length) { console.error("Consent markup differs in: " + stale.join(", ") + " (run node scripts/apply-consent.js)"); return 1; }
    console.log("Consent markup is up to date in " + pages().length + " pages.");
    return 0;
  }
  console.log(stale.length ? "Updated " + stale.length + " pages: " + stale.join(", ") : "No page needed changes.");
  return 0;
}

if (require.main === module) process.exitCode = main(process.argv.slice(2));
module.exports = { pages: pages, transform: transform };
