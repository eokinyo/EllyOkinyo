"""Small HTTP helper: one place for timeouts, retries and the User-Agent."""
import time
from urllib.parse import urlsplit

import requests

USER_AGENT = "debt-clock-data/0.1 (+https://github.com/eokinyo/team-ops/issues/144)"
TIMEOUT = 90

SOURCE_NAMES = {
    "api.imf.org": "IMF", "www.imf.org": "IMF", "stats.bis.org": "BIS",
    "api.worldbank.org": "World Bank", "sdmx.oecd.org": "OECD",
    "ec.europa.eu": "Eurostat", "data-api.ecb.europa.eu": "ECB",
    "population.un.org": "UN", "tilastot.etk.fi": "ETK", "www.ssa.gov": "SSA",
}


def describe_outage(url, error):
    host = urlsplit(url or "").hostname or ""
    name = SOURCE_NAMES.get(host)
    return {"source": f"{name} ({host})" if name else (host or "unknown source"), "error": error}


def response_outage(response, url, error):
    if 500 <= response.status_code < 600:
        return describe_outage(url, error)
    return None


def source_outage(exc):
    # HTTP 5xx or timeout only; other errors remain hard failures.
    saved = getattr(exc, "debt_outage", None)
    if saved:
        return saved
    error = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return response_outage(exc.response, exc.response.url, error)
    if isinstance(exc, requests.Timeout):
        return describe_outage(getattr(exc.request, "url", None), error)
    return None


def raise_exhausted(exc, url):
    if isinstance(exc, requests.Timeout):
        exc.debt_outage = describe_outage(url, f"{type(exc).__name__}: {exc}")
    raise exc


def post_json(url, body, retries=3, timeout=TIMEOUT):
    """POST a JSON body with the same retry policy as get() (network errors, 5xx, 429)."""
    last_exc = None
    resp = None
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=body, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(2 * (attempt + 1))
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        return resp
    if resp is not None:
        return resp
    raise_exhausted(last_exc, url)


def get(url, params=None, headers=None, retries=3, timeout=TIMEOUT, stream=False):
    """GET with retries on connection errors and 5xx/429. Returns the Response.

    4xx other than 429 are returned to the caller, because a 404 is a valid
    "no such series" answer for the source check.
    """
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    last_exc = None
    resp = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, params=params, headers=hdrs, timeout=timeout, stream=stream)
        except requests.RequestException as exc:  # network error, timeout
            last_exc = exc
            time.sleep(2 * (attempt + 1))
            continue
        if resp.status_code in (429,) or resp.status_code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        return resp
    if resp is not None:
        return resp
    raise_exhausted(last_exc, url)
