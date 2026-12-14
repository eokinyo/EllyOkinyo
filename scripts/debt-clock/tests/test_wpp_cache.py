"""The WPP bulk-file cache must fail loudly: only HTTP 304 serves the cached copy. All HTTP is mocked."""
import json

import pytest
import requests

from debt_clock import sources

URL = "https://example.invalid/wpp.csv.gz"


class R:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, n):
        yield self._body


def seed(tmp_path, body=b"cached", validators=True):
    (tmp_path / "f.gz").write_bytes(body)
    if validators:
        (tmp_path / "f.gz.meta.json").write_text(json.dumps({"etag": '"v1"', "last_modified": None}))


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "CACHE_DIR", tmp_path)
    return tmp_path


def test_304_serves_the_cache(cache, monkeypatch):
    seed(cache)
    seen = []

    def fake_get(url, headers=None, stream=False, timeout=None):
        seen.append(headers)
        return R(304)
    monkeypatch.setattr(sources, "get", fake_get)
    assert sources._cached(URL, "f.gz").read_bytes() == b"cached"
    assert seen == [{"If-None-Match": '"v1"'}]


def test_200_replaces_the_cache(cache, monkeypatch):
    seed(cache)
    monkeypatch.setattr(sources, "get", lambda *a, **k: R(200, b"fresh", {"ETag": '"v2"'}))
    assert sources._cached(URL, "f.gz").read_bytes() == b"fresh"


def test_network_error_raises_even_when_a_cache_exists(cache, monkeypatch):
    seed(cache)

    def fake_get(*a, **k):
        raise requests.ConnectionError("unreachable")
    monkeypatch.setattr(sources, "get", fake_get)
    with pytest.raises(requests.ConnectionError):
        sources._cached(URL, "f.gz")
    assert (cache / "f.gz").read_bytes() == b"cached"


@pytest.mark.parametrize("status", [400, 403, 404, 429, 500, 503])
def test_4xx_and_5xx_raise_even_when_a_cache_exists(cache, monkeypatch, status):
    seed(cache)
    monkeypatch.setattr(sources, "get", lambda *a, **k: R(status))
    with pytest.raises(requests.HTTPError):
        sources._cached(URL, "f.gz")


def test_failed_head_raises(cache, monkeypatch):
    seed(cache, validators=False)

    def bad_head(*a, **k):
        raise requests.ConnectionError("head failed")
    monkeypatch.setattr(requests, "head", bad_head)
    monkeypatch.setattr(sources, "get", lambda *a, **k: pytest.fail("GET must not run after a failed HEAD"))
    with pytest.raises(requests.ConnectionError):
        sources._cached(URL, "f.gz")


@pytest.mark.parametrize("status", [404, 500])
def test_head_with_error_status_raises(cache, monkeypatch, status):
    seed(cache, validators=False)
    monkeypatch.setattr(requests, "head", lambda *a, **k: R(status))
    with pytest.raises(sources.CacheCheckError):
        sources._cached(URL, "f.gz")


def test_head_without_any_validator_raises(cache, monkeypatch):
    seed(cache, validators=False)
    monkeypatch.setattr(requests, "head", lambda *a, **k: R(200, headers={}))
    with pytest.raises(sources.CacheCheckError):
        sources._cached(URL, "f.gz")


def test_head_learns_validator_then_304_serves_the_cache(cache, monkeypatch):
    seed(cache, validators=False)
    monkeypatch.setattr(requests, "head", lambda *a, **k: R(200, headers={"ETag": '"v1"'}))
    seen = []

    def fake_get(url, headers=None, stream=False, timeout=None):
        seen.append(headers)
        return R(304)
    monkeypatch.setattr(sources, "get", fake_get)
    assert sources._cached(URL, "f.gz").read_bytes() == b"cached"
    assert seen == [{"If-None-Match": '"v1"'}]


def test_no_cache_downloads_and_network_error_raises(cache, monkeypatch):
    monkeypatch.setattr(sources, "get", lambda *a, **k: R(200, b"first", {"ETag": '"v1"'}))
    assert sources._cached(URL, "f.gz").read_bytes() == b"first"

    def down(*a, **k):
        raise requests.Timeout("timeout")
    (cache / "f.gz").unlink()
    monkeypatch.setattr(sources, "get", down)
    with pytest.raises(requests.Timeout):
        sources._cached(URL, "f.gz")
