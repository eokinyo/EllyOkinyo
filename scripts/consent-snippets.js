/* The consent markup that every HTML page carries (team-ops #145). One source:
   scripts/apply-consent.js writes these into the pages, scripts/build-posts.js
   uses them for generated pages, and scripts/test-consent.js and
   scripts/test-public-surface.js check that the pages match. Not deployed. */
const GA_ID = "G-B32YHK02EX";
/* Banner text version. Bump it (here and BANNER_VERSION in consent.js) whenever the
   banner text changes; git keeps every version as the record of what was shown.
   2026-12-11-v1: first banner. 2026-12-11-v2: adds the disclosure facts (provider,
   purpose, cookie names, lifetime, US transfer) after Sisu's legal review. */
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
  '<p id="consent-text">This site can use Google Analytics to count visits. It sets cookies only if you accept. You can change your choice at any time with Cookie settings in the footer.</p>',
  /* Disclosure facts (Sisu, team-ops #145 comment 7632396850, settings-layer text, with this site's measurement id). */
  '<p id="consent-facts" class="consent-facts">Analytics (Google Analytics 4). Measures which pages are opened and how the site is used. Cookies _ga and _ga_' + GA_ID.replace(/^G-/, "") + ', valid for 2 years. Provider: Google Ireland Limited; data may be transferred to the United States (Google LLC). Advertising: not used. <a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Google privacy policy</a></p>',
  '<div class="consent-actions"><button type="button" data-consent="reject">Reject</button><button type="button" data-consent="accept">Accept</button></div>',
  "</div>",
  "<!-- consent-banner:end -->"
].join("\n");

const FOOT_TEXT = "Google Analytics runs only if you accept analytics cookies. It measures which pages are visited and how visitors reach the site. " +
  "The provider is Google Ireland Limited, with possible transfer of data to Google LLC in the United States. " +
  '<a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Google privacy policy</a>.';
const SETTINGS_LINK = '<button type="button" class="consent-link" data-consent-open>Cookie settings</button>';

/* Footer line for article pages, the 404 page and generated pages. */
const FOOT_P = '<p class="privacy" data-consent-footer>' + FOOT_TEXT + " " + SETTINGS_LINK + "</p>";
/* Home page footer: the same wording plus the contact form sentence it already had. */
const FOOT_HOME = '<div class="privacy-note" data-consent-footer>' + FOOT_TEXT +
  " The contact form stores what you type in it (see the Contact page). " + SETTINGS_LINK + "</div>";

module.exports = { GA_ID: GA_ID, BANNER_VERSION: BANNER_VERSION, HEAD: HEAD, BANNER: BANNER, FOOT_TEXT: FOOT_TEXT, SETTINGS_LINK: SETTINGS_LINK, FOOT_P: FOOT_P, FOOT_HOME: FOOT_HOME };
