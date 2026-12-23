#!/usr/bin/env node
/**
 * Stage 2A site hygiene, link, speed, OG image, Debt Clock freshness, and content-policy check.
 * Zero external dependencies. Runs in CI and locally via `npm test`.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

let passed = 0;
let failed = 0;

function check(label, cond, detail = "") {
  if (cond) {
    passed++;
    console.log("ok  " + label);
  } else {
    failed++;
    console.error("FAIL " + label + (detail ? " — " + detail : ""));
  }
}

function readPngDims(filePath) {
  const buf = fs.readFileSync(filePath);
  if (buf.length < 24 || buf.toString("ascii", 1, 4) !== "PNG") return null;
  return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20), bytes: buf.length };
}

function walkFiles(dir, relBase = "", out = []) {
  for (const name of fs.readdirSync(dir)) {
    if (name === ".git" || name === "node_modules" || name === "scripts" || name === "dev" || name === ".github") continue;
    const rel = relBase ? relBase + "/" + name : name;
    const abs = path.join(dir, name);
    const st = fs.statSync(abs);
    if (st.isDirectory()) walkFiles(abs, rel, out);
    else if (st.isFile()) out.push(rel);
  }
  return out;
}

const publicFiles = walkFiles(ROOT);
const htmlFiles = publicFiles.filter((f) => f.endsWith(".html") && f !== "theme-preview.html");

// 1. ZERO mention of Tampere or PhD anywhere in public site files (HTML, JSON, JS, CSS, XML, TXT)
const forbiddenTextFiles = publicFiles.filter((f) =>
  /\.(html|json|js|css|xml|txt)$/i.test(f) && !/^LICENSE/i.test(f) && f !== "theme-preview.html"
);
const forbiddenHits = [];
for (const rel of forbiddenTextFiles) {
  const text = fs.readFileSync(path.join(ROOT, rel), "utf8");
  if (/tampere/i.test(text)) forbiddenHits.push(rel + " (contains Tampere)");
  if (/\bph\.?d\.?\b/i.test(text)) forbiddenHits.push(rel + " (contains PhD)");
  if (/elly@eokinyo\.com/i.test(text)) forbiddenHits.push(rel + " (contains elly@eokinyo.com)");
}
check("zero Tampere, PhD, or elly@eokinyo.com mentions across all public files (" + forbiddenTextFiles.length + " files)", forbiddenHits.length === 0, forbiddenHits.join("; "));

// 2. Debt Clock data freshness, schema, and exact primary sources check
const dcIndexPath = path.join(ROOT, "debt-clock/data/index.json");
const dcIndex = JSON.parse(fs.readFileSync(dcIndexPath, "utf8"));
const maxAgeDays = Number(process.env.DEBT_CLOCK_MAX_AGE_DAYS || "60");
const nowMs = Date.now();
const idxMs = Date.parse(dcIndex.generated_at);
const ageDays = (nowMs - idxMs) / (1000 * 60 * 60 * 24);
check(
  "Debt Clock index.json generated_at is valid and fresh (" + dcIndex.generated_at + ", age " + ageDays.toFixed(1) + "d <= " + maxAgeDays + "d)",
  Number.isFinite(idxMs) && ageDays >= -1 && ageDays <= maxAgeDays
);

let dcSourceIssues = [];
for (const entry of dcIndex.countries) {
  const p = path.join(ROOT, "debt-clock/data", entry.file);
  if (!fs.existsSync(p)) { dcSourceIssues.push(entry.file + " missing"); continue; }
  const data = JSON.parse(fs.readFileSync(p, "utf8"));
  const ts = Date.parse(data.generated_at);
  if (!Number.isFinite(ts)) dcSourceIssues.push(entry.file + " invalid generated_at");
  const attrs = [];
  for (const v of Object.values(data.variables || {})) {
    for (const a of v.attribution || []) attrs.push(a);
  }
  if (attrs.length === 0) dcSourceIssues.push(entry.file + " has zero primary source attributions");
  const badUrl = attrs.find((a) => a.url && !/^https:\/\//.test(a.url));
  if (badUrl) dcSourceIssues.push(entry.file + " non-HTTPS source URL: " + badUrl.url);
}
check("all 11 Debt Clock country data files have valid generated_at and HTTPS primary sources", dcSourceIssues.length === 0, dcSourceIssues.join("; "));

// 3. Debt Clock UI checks: Data as of stamp, Share/Cite Snapshot, Related analysis, ?country=XX
const dcHubHtml = fs.readFileSync(path.join(ROOT, "debt-clock/index.html"), "utf8");
check("Debt Clock hub displays visible 'Data as of' stamp and primary sources", dcHubHtml.includes("Data as of ") && dcHubHtml.includes("Primary sources:"));
check("Debt Clock hub includes 1-click Share/Cite Snapshot controls", dcHubHtml.includes('id="share-cite-bar"') && dcHubHtml.includes('id="btn-copy-link"') && dcHubHtml.includes('id="btn-copy-cite"'));
check("Debt Clock hub includes Related analysis links to verified articles", dcHubHtml.includes('id="related-analysis"') && dcHubHtml.includes("/writing/global-public-debt-2026.html"));

const snapJsText = fs.readFileSync(path.join(ROOT, "debt-clock/snapshot-share.js"), "utf8");
check("debt-clock/snapshot-share.js has zero innerHTML usage (XSS hygiene)", !/\.innerHTML\b/.test(snapJsText));
check("debt-clock/snapshot-share.js supports ?country= deep-link and history.replaceState", snapJsText.includes('params.get("country")') && snapJsText.includes("history.replaceState"));

// 4. Homepage above-the-fold Research, Tools & Inquiries hub
const homeHtml = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
check("Homepage includes above-the-fold Research, Tools & Inquiries hub", homeHtml.includes('id="research-tools-inquiries"') && homeHtml.includes("Research, Tools &amp; Inquiries"));
check("Homepage hub links to latest article, Debt Clock, verified repos, and Contact form", homeHtml.includes("/writing/household-incomes-2026.html") && homeHtml.includes("/debt-clock/") && homeHtml.includes("https://github.com/eokinyo/Thesis_Work") && homeHtml.includes("switchTab(4)"));

// 5. Per-article and Debt Clock 1200x630 PNG og:image + twitter:card verification
const writingIndex = JSON.parse(fs.readFileSync(path.join(ROOT, "writing/index.json"), "utf8"));
const ogTargets = [
  ...writingIndex.map((a) => ({ page: "writing/" + a.slug + ".html", expectedImg: "/og/writing/" + a.slug + ".png" })),
  { page: "debt-clock/index.html", expectedImg: "/og/debt-clock.png" },
  { page: "debt-clock/compare/index.html", expectedImg: "/og/debt-clock.png" },
  ...dcIndex.countries.map((c) => ({ page: "debt-clock/" + c.slug + "/index.html", expectedImg: "/og/debt-clock.png" })),
];

const ogIssues = [];
const checkedPngs = new Set();
for (const t of ogTargets) {
  const h = fs.readFileSync(path.join(ROOT, t.page), "utf8");
  const wantUrl = "https://ellyokinyo.com" + t.expectedImg;
  if (!h.includes('property="og:image" content="' + wantUrl + '"')) ogIssues.push(t.page + " missing og:image=" + wantUrl);
  if (!h.includes('name="twitter:card" content="summary_large_image"')) ogIssues.push(t.page + " missing twitter:card");
  if (!h.includes('name="twitter:image" content="' + wantUrl + '"')) ogIssues.push(t.page + " missing twitter:image");
  const absPng = path.join(ROOT, t.expectedImg.slice(1));
  if (!checkedPngs.has(absPng)) {
    checkedPngs.add(absPng);
    if (!fs.existsSync(absPng)) {
      ogIssues.push("missing PNG " + t.expectedImg);
    } else {
      const dims = readPngDims(absPng);
      if (!dims || dims.width !== 1200 || dims.height !== 630) {
        ogIssues.push(t.expectedImg + " bad dimensions: " + JSON.stringify(dims));
      } else if (dims.bytes > 350 * 1024) {
        ogIssues.push(t.expectedImg + " too heavy: " + dims.bytes + " bytes");
      }
    }
  }
}
check("all " + ogTargets.length + " article & Debt Clock pages have verified 1200x630 PNG og:image and twitter:card (" + checkedPngs.size + " unique PNGs)", ogIssues.length === 0, ogIssues.join("; "));

// 6. Internal link and local asset resolution across all public HTML pages
const DEPLOY_FETCHED = new Set(["/config.js", "/elly.jpg"]);
const brokenLinks = [];
const attrRe = /(?:href|src)="(\/[^"#?]*)"/g;
for (const rel of htmlFiles) {
  const h = fs.readFileSync(path.join(ROOT, rel), "utf8");
  let m;
  while ((m = attrRe.exec(h)) !== null) {
    const target = m[1];
    if (target === "/" || DEPLOY_FETCHED.has(target)) continue;
    const clean = target.replace(/^\//, "");
    const candidateFile = path.join(ROOT, clean);
    const candidateIndex = path.join(ROOT, clean, "index.html");
    if (!fs.existsSync(candidateFile) && !fs.existsSync(candidateIndex)) {
      brokenLinks.push(rel + " -> " + target);
    }
  }
}
check("zero broken internal links or local assets across " + htmlFiles.length + " HTML pages", brokenLinks.length === 0, brokenLinks.join("; "));

// 7. hyphens: none & speed/weight hygiene
const hyphenTargets = ["index.html", "debt-clock/debt-clock.css", ...writingIndex.map((a) => "writing/" + a.slug + ".html")];
const missingHyphens = hyphenTargets.filter((f) => !/hyphens:\s*none/i.test(fs.readFileSync(path.join(ROOT, f), "utf8")));
check("hyphens: none set on homepage, Debt Clock CSS, and all 8 articles", missingHyphens.length === 0, missingHyphens.join(", "));

const heavyPages = htmlFiles.filter((f) => fs.statSync(path.join(ROOT, f)).size > 120 * 1024);
check("all public HTML pages are under 120 KB (speed hygiene)", heavyPages.length === 0, heavyPages.join(", "));

// 8. CI deploy target hygiene (deploys ellyokinyo.com ONLY — never sana-paivassa)
const deployYml = fs.readFileSync(path.join(ROOT, ".github/workflows/deploy-firebase.yml"), "utf8");
check(
  "CI deploy workflow targets personal-hub-eokinyo --only hosting and never references sana-paivassa",
  deployYml.includes("--project personal-hub-eokinyo --only hosting") && !/sana-paivassa/i.test(deployYml)
);

console.log("\nSite hygiene summary: " + passed + " passed, " + failed + " failed.");
if (failed > 0) process.exit(1);
