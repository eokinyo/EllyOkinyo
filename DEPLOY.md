# Deploy on Monday

Deploy from the site folder on your computer. That folder must already contain `config.js` and `elly.jpg`. Those two files are not in git. A fresh clone does not have them, and the deploy check will stop you rather than publish a broken site.

```bash
git checkout main
git pull
firebase login
firebase deploy --only hosting
```

`firebase login` is only needed if this machine is not already logged in. The deploy runs these steps before upload:

1. `node scripts/build-writing-index.js` — rebuilds `writing/index.json`, the Writing list, from the meta tags of every `writing/*.html` page. Stops and names the page if one lacks a tag or has a bad date or category (see "Writing list" below).
2. `node scripts/build-writing-index.js --check` — writes nothing. Stops if `writing/index.json` is missing, out of date, or lacks a `writing/*.html` page, or if a page is missing from `sitemap.xml`.
3. `node scripts/check-counters.js` — reads the public Firestore document `counters/site` over REST, with no credentials, and stops if a `writing/*.html` article has no read counter field. For a brand-new article, allow it by name: `ALLOW_MISSING_COUNTER=<slug> firebase deploy --only hosting` (PowerShell: `$env:ALLOW_MISSING_COUNTER="<slug>"; firebase deploy --only hosting`), or run the script by hand with `--allow-missing-counter <slug>`. If `counters/site` cannot be read (no network, timeout, HTTP error), it prints a WARNING and the deploy continues; run it again when online. See "Read counter fields" below.
4. `node scripts/check-deploy.js` — stops if `config.js` or `elly.jpg` is missing or empty, or if the hosting ignore list does not contain `.git/**`.
5. `node scripts/test-public-surface.js` — stops if the homepage or any other file that hosting would upload contains owner-tool copy, or if `/owner-ui.js` would be uploaded.
6. `node scripts/publish-owner-ui.js` — writes `scripts/owner-ui.js` into the Firestore document `private/ownerUi` using the `firebase login` account. Hosting does not upload that file. If this step cannot sign in, the deploy stops so the live site is not left without editing tools.

Firestore rules already allow only the owner to read `private/**`. This deploy does not change rules and does not use Cloud Functions. Rules are published separately (see "Contact form" below). A machine that is not logged in (`firebase login`) cannot publish that document; do not deploy hosting from there.

## Writing list (`writing/index.json`)

The pages in `writing/` are the source of truth for the Writing list. The Writing grid and "Latest writing" on the home page show the Firestore posts in `public/blog` merged with `/writing/index.json` by slug (team-ops #99):

- A page with no Firestore post is listed from its meta tags, with its description as the excerpt. Opening it goes to `/writing/<slug>.html`, and an old `#post/<slug>` link redirects there.
- A Firestore post with the same slug keeps its title and body, and gets the page's URL for its share link.
- If `/writing/index.json` cannot be loaded, the list falls back to the Firestore posts only.
- The owner tools still edit and save only `public/blog`; the merged list is never saved.

Each `writing/<slug>.html` must have these meta tags, as the existing pages do:

| Tag | Field | Rule |
|---|---|---|
| `<meta property="og:title">` | title | not empty |
| `<meta property="article:published_time">` | date | `YYYY-MM-DD` |
| `<meta property="article:section">` | category | `Economics` or `Notes` (stored lower case) |
| `<meta name="description">` | description | not empty |
| `<meta property="og:url">` | url | `https://ellyokinyo.com/writing/<slug>.html` |

**New article:**

1. Add `writing/<slug>.html` with those tags, its images in `writing/img/<slug>/` and its `sitemap.xml` entry, then run `node scripts/build-writing-index.js` and commit `writing/index.json` with the page.
2. Deploy with the new slug allowed once: `ALLOW_MISSING_COUNTER=<slug> firebase deploy --only hosting`. The deploy rebuilds the list and stops if anything disagrees.
3. Sign in once on https://ellyokinyo.com as the owner (Alt+Shift+E). The owner tools create the article's read counter field at 0 (see "Read counter fields" below). The next deploy needs no flag.

`node scripts/add-article.js` is optional: it puts a full Markdown copy of the post in Firestore `public/blog`, and `--counter-only --write` creates the counter field. Both need Admin credentials (gcloud application default login), which the owner sign-in in step 3 does not.

Tests: `node scripts/test-writing-index.js` (manifest fields, `--check` failures on temporary copies, the merge, and the `firebase.json` wiring).

`writing/index.json` is checked out with LF line endings (`.gitattributes`), the same as the predeploy rebuild writes, so `git status` stays clean after a deploy on a Windows checkout with `core.autocrlf=true`. A checkout made before that line was added may still hold a CRLF copy: run `git checkout -- writing/index.json` once after pulling.

## Read counter fields (`counters/site`)

Visitors can only add 1 to an article field that already exists in `counters/site` (`firestore.rules`), so every article needs its field before its reads count.

- **Owner sign-in creates them.** When the owner signs in on the live site, `scripts/owner-ui.js` reads `counters/site` and adds a field at 0 for every slug in `writing/index.json` and in Firestore `public/blog` that has none. It runs in a transaction and only writes missing fields, so an existing count is never reset. If `counters/site` does not exist it is created with `total` 0. The browser console logs what it did ("Read counters: added ... at 0" or "Nothing written"). It runs once per page load, and visitors never run it.
- **The deploy checks them.** `node scripts/check-counters.js` (predeploy step 3) lists articles with no field and stops the deploy, unless the slug is allowed with `ALLOW_MISSING_COUNTER` or `--allow-missing-counter`. It reads only the public document, with no sign-in and no key (the `config.js` API key is sent if present), and writes nothing. `--require-network` makes an unreadable document fail instead of warn.

Tests: `node scripts/test-counters.js` (owner step against a fake Firestore, including the case that must not reset a count; the check against a local server, including a missing field, the allow flag and an unreachable network).

## Contact form (`contact.js`, Firestore collection `contactMessages`)

The Contact page has a form instead of an email address. `contact.js` writes one document per message to `contactMessages` (fields: `name`, `email`, `message`, `createdAt`) with the same plain REST call as `counter.js`. The `contactMessages` block in `firestore.rules` lets visitors create such a document only, with size limits, and never read, update or delete one. You read the messages in the Firebase console (Firestore Database, `contactMessages`).

Decisions made on 9 Nov 2026 (https://github.com/eokinyo/team-ops/issues/87#issuecomment-6739718961):

- Notifications are manual Firebase console checks. No Blaze plan and no extension.
- Spam protection is none for now beyond the size caps, field checks and honeypot already in this change. No automatic deletion.
- Publishing order, on your PC: publish `firestore.rules` first, then `npm run build` if that script applies, then `firebase deploy --only hosting`.

Publish `firestore.rules` in the Firebase console (Firestore Database, Rules: paste the file and publish). `firebase.json` has no `firestore` entry, so `firebase deploy --only hosting` never touches rules. This repo has no `package.json`, so there is no `npm run build` step to run. Then, on your PC, run `firebase deploy --only hosting`. If hosting goes first, the form shows its "could not be sent" message and nothing is stored.

The privacy line says messages are kept only until they are no longer needed, and are reviewed once a year. `scripts/check-deploy.js` still stops the deploy if `index.html` contains a `[PLACEHOLDER` marker or a `data-placeholder` attribute. That check passes with the wording above in place. `scripts/test-public-surface.js` stops the deploy if any uploaded file contains a `mailto:` link with an address, a gmail.com address or an obfuscated address.

Rules tests (no sign-in, local emulator): `npm install --no-save firebase-tools@15 @firebase/rules-unit-testing@4 firebase@11`, then `npx firebase emulators:exec --config scripts/rules-test.firebase.json --only firestore --project demo-hub "node scripts/test-contact-rules.mjs"`.

## After deploy

Check https://ellyokinyo.com/ on a computer and on a phone.

- Visitors do not see “sign in” or “cloud sync on”.
- https://ellyokinyo.com/?admin and https://ellyokinyo.com/#admin do not show a sign-in control. To sign in on the live site, press Alt+Shift+E, then use the button that appears. Editing tools load only for the owner account.
- https://ellyokinyo.com/owner-ui.js is a 404 and its body has none of the owner-tool text.
- `curl -sL https://ellyokinyo.com/` has no match for `isn't the owner`, `Today's Tasks`, `Signed in, but`, or the owner user id.
- https://ellyokinyo.com/robots.txt is plain text, not the homepage.
- https://ellyokinyo.com/sitemap.xml is XML, not the homepage.
- Home, Writing, Research & Projects, Economics (opens /economics/), CV, and Contact all render.
- A link preview (message or social post) shows the title, description, and image.
- https://ellyokinyo.com/theme-preview.html returns 404 with the "Page not found" page, not the theme preview.
- https://ellyokinyo.com/.git/config returns 404 with the "Page not found" page, not the git config.
- Any unknown path, for example https://ellyokinyo.com/nonexistent-xyz, returns 404 with `404.html` (`noindex`, link to the home page). The catch-all rewrite to `/index.html` was removed (team-ops #137).
- https://ellyokinyo.com/index.html returns 301 to `/`.
- https://ellyokinyo.com/2025/08/02/a-church-that-doesnt-correct-my-sins-no-thanks/ (with or without the trailing slash) returns 301 to `/`.

```bash
curl -sL https://ellyokinyo.com/ | grep -E "isn't the owner|Today's Tasks|Signed in, but|Lm1lDi6wjRfPVbd6SfxfFZfa6RC3|#admin|wantsAdmin" && echo LEAK || echo clean
curl -sI https://ellyokinyo.com/owner-ui.js
curl -sL https://ellyokinyo.com/owner-ui.js | grep -E "isn't the owner|Today's Tasks|Signed in, but|Portfolio data" && echo LEAK || echo clean
curl -sI https://ellyokinyo.com/scripts/owner-ui.js
```

The first command should print `clean`. `/owner-ui.js` and `/scripts/owner-ui.js` should be `404`, and the body of `/owner-ui.js` should print `clean`. Local preview (`node scripts/preview-server.js`, then `http://127.0.0.1:4173/?owner`) still loads the editing tools. That server is not the live site.

## Tests

No packages, no network:

```bash
node scripts/test-writing-index.js
node scripts/test-counters.js
node scripts/test-public-surface.js
node scripts/test-share.js
node scripts/test-consent.js
node scripts/test-cv-sort.js
node scripts/build-posts.js --self-test
```

## Read counts and analytics

Google Analytics (GA4, Measurement ID `G-B32YHK02EX`, property `personal-hub-eokinyo`) runs only after the visitor presses Accept on the cookie banner (team-ops #145). Every HTML page carries, in `<head>`, the Consent Mode v2 block that sets `analytics_storage`, `ad_storage`, `ad_user_data` and `ad_personalization` to `denied`, followed by `<script src="/consent.js" data-ga="G-B32YHK02EX" defer>`. `consent.js` loads `gtag.js` and configures the property only after Accept, and grants `analytics_storage` only (never the ad signals). Reject, or no choice, loads nothing from Google and deletes any `_ga*` cookie. This is basic consent mode: no Google request of any kind (no cookieless pings) before Accept. Since 15 Dec 2026 the banner (shortened at Elly's request) says the site uses Google Analytics to count page visits, that the choice can be changed with Cookie Settings in the footer, that nothing is used for marketing, and links the Google privacy policy; the v2 text with provider, cookie names, lifetime and US transfer (Sisu's review, #145 comment 7632396850) is in git. The choice is kept in `localStorage` (`eo-consent`: `{"choice":…,"timestamp":…,"bannerVersion":…}`, no cookie). The visitor is asked again 12 months after the stored timestamp, or when `BANNER_VERSION` changes. Whenever the banner text changes, bump `BANNER_VERSION` in both `consent.js` and `scripts/consent-snippets.js`, then run `node scripts/apply-consent.js`; git keeps each version as the record of what was shown. Reject or withdrawal sends a consent update to denied, deletes the `_ga*` cookies host-only and on `domain=ellyokinyo.com` / `.ellyokinyo.com` (`path=/`), and reloads the page if GA had loaded so the running tag stops. Deletion covers `path=/` and the current path with its parent directories. Other open tabs listen for the `storage` event and reload when the stored choice is no longer Accept while GA runs in them. When a page loads and no valid choice is stored, old `_ga*` cookies are deleted. `scripts/test-public-surface.js` also bans `google-analytics.com` in uploaded files and unconditional `googletagmanager.com` or `gtag('config')` in uploaded `.js` files other than `consent.js`. A footer "Cookie Settings" button (`data-consent-open`) reopens the banner on every page.

- The markup (head block, banner, footer wording) has one source, `scripts/consent-snippets.js`. `node scripts/apply-consent.js` writes it into `index.html`, `404.html`, `economics/index.html`, `writing/*.html` and any HTML under `debt-clock/`; `--check` only reports. `scripts/build-posts.js` uses the same snippets. For a new page, copy an existing one and run `apply-consent.js`.
- `node scripts/test-public-surface.js` (a predeploy step) stops the deploy if an uploaded HTML page loads `googletagmanager.com` or configures GA itself, lacks the default-denied block before the `consent.js` tag, the banner, the settings link or the banner's Google privacy policy link, or if `consent.js` loads `gtag.js` outside `loadGA()` or grants an ad signal. It also bans `firebase-analytics` and `getAnalytics(`.
- `node scripts/test-consent.js` runs the decision logic against a fake browser (no Google request or `_ga` cookie before a choice or after Reject, one `gtag.js` load after Accept, Accept to Reject deletes the cookies on both domain variants and reloads, stored timestamp and banner version, 12-month re-ask with a mocked date, ad signals never granted, blocked storage) and checks that every page matches the snippets.
- Look: the banner is an 18px outline card in the site's palette; Reject and Accept share one CSS rule so they are identical. It is the first thing in `<body>` so keyboard users reach it first, and it never blocks reading.

`counter.js` counts article reads in the Firestore document `counters/site` (`total` plus one field per article slug). It counts after 15 seconds visible, skips reloads, back/forward visits and obvious bots, and stores nothing on the device. Counts show only from 20 reads per article and 100 for the site total. The `counters` block in `firestore.rules` lets visitors add only +1 to `total` and one existing article field, at most once every 6 seconds; concurrent reads inside that gap are retried once and otherwise dropped.

New article page: copy an existing page in `writing/` (and see "Writing list" above), run `node scripts/apply-consent.js` (adds the consent head block, banner and footer line; do not paste a `gtag.js` snippet), and set `<script src="/counter.js" data-slug="<slug>" defer></script>` to the new slug. Keep the `<script src="/share.js" defer></script>` line too: it adds the "Share this article" block (Share or Copy link, LinkedIn, X, email) at the end of the article, using the page's canonical URL and title. Writing posts on the home page get the same block automatically. `node scripts/add-article.js <post.json> --write` also creates the slug's counter field at 0 (never resets an existing count). `--counter-only` does just the counter field. Both need Admin credentials; without them, the owner sign-in creates the field (see "Read counter fields" above).

## Debt clock (team-ops #143)

`/debt-clock/` (hub) and `/debt-clock/<slug>/` for fi, se, no, dk, de, fr, it, uk, us, jp, ke. The pages hold no figures: `debt-clock/clock.js` reads `debt-clock/data/<slug>.json` (schema 1.1.0, `scripts/debt-clock/schema/`) and computes every number in the browser with `debt-clock/clock-core.js`; the country picker is `debt-clock/combobox.js` (ARIA combobox, with a plain list of links without JavaScript).

- `node scripts/build-debt-clock.js` copies the data files (default `scripts/debt-clock/samples`, or `--data <dir>` for the pipeline's output) byte for byte into `debt-clock/data/`, writes the pages with the shared consent markup, and adds the URLs to `sitemap.xml`.
- `node scripts/build-debt-clock.js --check` (predeploy) fails if pages, data or sitemap are stale.
- `node scripts/test-debt-clock.js` tests the maths (interpolation, clamping, the 18-month stale rule, yearly counters and the flipped label for negative figures), currency conversion, Estimate badge, as-of line and source on every figure, Not available gaps, no figures in markup, no storage, the consent component and the read counter slug `debt-clock` (one field for all debt clock pages; `check-counters.js` and `owner-ui.js` list it).
