/* The consent markup that every HTML page carries (team-ops #145). One source:
   scripts/apply-consent.js writes these into the pages, scripts/build-posts.js
   uses them for generated pages, and scripts/test-consent.js and
   scripts/test-public-surface.js check that the pages match. Not deployed. */
const GA_ID = "G-B32YHK02EX";
/* Banner text version. Bump it (here and BANNER_VERSION in consent.js) whenever the
   banner text changes; git keeps every version as the record of what was shown.
   2026-12-11-v1: first banner. 2026-12-11-v2: adds the disclosure facts (provider,
   purpose, cookie names, lifetime, US transfer) after Sisu's legal review.
   15 Dec 2026: text shortened at Elly's request (Google Analytics counts page visits, choice via
   Cookie Settings, no marketing use, link to the Google privacy policy); the consent behaviour is
   unchanged, so the version stays 2026-12-11-v2. */
const BANNER_VERSION = "2026-12-11-v2";

const HEAD = [
  "<!-- consent-head:start (scripts/consent-snippets.js) -->",
  "<script>",
  "  window.dataLayer = window.dataLayer || [];",
  "  function gtag(){dataLayer.push(arguments);}",
  "  gtag('consent', 'default', {'ad_storage': 'denied', 'analytics_storage': 'denied', 'ad_user_data': 'denied', 'ad_personalization': 'denied'});",
  "</script>",
  "<!-- Google tag (gtag.js) for " + GA_ID + ": /consent.js loads it only after Accept -->",
  '<script src="/consent.js" data-ga="' + GA_ID + '" defer></script>',
  "<!-- consent-head:end -->"
].join("\n");

const BANNER = [
  "<!-- consent-banner:start (scripts/consent-snippets.js) -->",
  '<div id="consent-banner" class="consent-banner" role="dialog" aria-labelledby="consent-title" aria-describedby="consent-text consent-facts" data-banner-version="' + BANNER_VERSION + '" hidden>',
  '<p id="consent-title" class="consent-title" tabindex="-1">Analytics cookies</p>',
  '<p id="consent-text">This site uses Google Analytics to count page visits. You can change your choice at any time with Cookie Settings in the footer.</p>',
  '<p id="consent-facts" class="consent-facts">Analytics measures which pages are opened and how the site is used. No information is used for marketing. <a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Google privacy policy</a></p>',
  '<div class="consent-actions"><button type="button" data-consent="reject">Reject</button><button type="button" data-consent="accept">Accept</button></div>',
  "</div>",
  "<!-- consent-banner:end -->"
].join("\n");

const FOOT_TEXT = "Would you like to change your cookie choice?";
const SETTINGS_LINK = '<button type="button" class="consent-link" data-consent-open>Cookie Settings</button>';

/* Footer line for article pages, the 404 page and generated pages. */
const FOOT_P = '<p class="privacy" data-consent-footer>' + FOOT_TEXT + " " + SETTINGS_LINK + "</p>";
/* Home page footer: the same line (an earlier contact form sentence was removed, Elly 15 Dec 2026). */
const FOOT_HOME = '<div class="privacy-note" data-consent-footer>' + FOOT_TEXT + " " + SETTINGS_LINK + "</div>";

module.exports = { GA_ID: GA_ID, BANNER_VERSION: BANNER_VERSION, HEAD: HEAD, BANNER: BANNER, FOOT_TEXT: FOOT_TEXT, SETTINGS_LINK: SETTINGS_LINK, FOOT_P: FOOT_P, FOOT_HOME: FOOT_HOME };
