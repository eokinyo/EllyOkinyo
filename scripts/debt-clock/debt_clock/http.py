"""Small HTTP helper: one place for timeouts, retries and the User-Agent."""
import time

import requests

USER_AGENT = "debt-clock-data/0.1 (+https://github.com/eokinyo/team-ops/issues/144)"
TIMEOUT = 90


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
    raise last_exc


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
    raise last_exc
