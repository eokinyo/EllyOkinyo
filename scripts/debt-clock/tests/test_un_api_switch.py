"""The UN Data Portal API path is off by default.

Only UN_DATA_PORTAL_TOKEN, set and non-empty, turns it on. Every HTTP call is
mocked: these tests make no network request, and never with a token.
"""


import pytest

from debt_clock import source_check, sources
from debt_clock.countries import ISO3, UN_LOCATION_IDS

FAKE = "fake-token-for-tests-only"


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}
        self.ok = status < 400

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture
def calls(monkeypatch):
    """Replace the HTTP helper with a recorder that answers like the UN portal."""
    log = []

    def fake_get(url, params=None, headers=None, **kw):
        log.append({"url": url, "headers": dict(headers or {})})
        if "/indicators/" in url and "/data/" not in url:
            return FakeResponse(200, {"data": [{"id": 49, "shortName": "TPopulation", "name": "Total population by sex"},
                                               {"id": 84, "shortName": "OldAgeDepRatio", "name": "Old-age dependency ratio"}]})
        if "/locations" in url:
            return FakeResponse(200, {"data": [{"iso3": k, "id": v} for k, v in UN_LOCATION_IDS.items()]})
        if "/data/" in url:
            auth = (headers or {}).get("Authorization", "")
            return FakeResponse(200 if auth == f"Bearer {FAKE}" else 401, {"data": []})
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr(sources, "get", fake_get)
    return log



@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_or_empty_variable_skips_api_without_any_request(monkeypatch, calls, value):
    if value is None:
        monkeypatch.delenv("UN_DATA_PORTAL_TOKEN", raising=False)
    else:
        monkeypatch.setenv("UN_DATA_PORTAL_TOKEN", value)
    un = source_check.check_un_api()
    assert un["skipped"] is True
    assert un["reason"] == "token not configured (deferred)"
    assert un["token_used"] is False
    assert calls == []  # no request at all to the UN Data Portal


def test_variable_set_goes_down_the_api_branch(monkeypatch, calls):
    monkeypatch.setenv("UN_DATA_PORTAL_TOKEN", FAKE)
    un = source_check.check_un_api()
    assert un["skipped"] is False
    assert un["token_used"] is True
    assert un["data_probe_status"] == 200
    data_calls = [c for c in calls if "/data/" in c["url"]]
    assert len(data_calls) == 1
    assert data_calls[0]["headers"]["Authorization"] == f"Bearer {FAKE}"
    assert len(calls) > 1  # metadata endpoints were read as well


def test_api_function_refuses_to_run_without_a_token(calls):
    with pytest.raises(ValueError):
        sources.fetch_un_portal_status("")
    with pytest.raises(ValueError):
        sources.fetch_un_portal_status(None)
    assert calls == []


def test_token_is_never_read_from_or_written_to_a_file():
    """No code opens a file to get the token; the only source is the environment."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for p in root.glob("debt_clock/*.py"):
        for line in p.read_text().splitlines():
            if "open(" in line and re.search(r"token", line, re.I):
                raise AssertionError(f"{p.name}: {line}")
    src = (root / "debt_clock" / "source_check.py").read_text()
    assert 'os.environ.get(UN_TOKEN_ENV)' in src


def _fake_data(un):
    """Minimal data dict for build_rows: only the UN parts matter here."""
    empty_weo = {}
    return {
        "weo": {"parsed": empty_weo, "url": "https://example.invalid/weo", "retrieved": "2026-12-11T00:00:00Z"},
        "datamapper": {"values": {}, "retrieved": "2026-12-11T00:00:00Z"},
        "datamapper_meta": {},
        "bis": {"parsed": {}, "url": "https://example.invalid/bis", "retrieved": "2026-12-11T00:00:00Z"},
        "wb": {"parsed": {}, "url": "https://example.invalid/wb", "lastupdated": "", "retrieved": "2026-12-11T00:00:00Z"},
        "oecd": {"parsed": {}, "url": "https://example.invalid/oecd", "retrieved": "2026-12-11T00:00:00Z"},
        "estat": {"parsed": {}, "url": "https://example.invalid/estat", "retrieved": "2026-12-11T00:00:00Z"},
        "gdd": {"parsed": {}, "url": "https://example.invalid/gdd", "retrieved": "2026-12-11T00:00:00Z"},
        "ecb": {"url": "https://example.invalid/ecb", "rates": {}, "retrieved": "2026-12-11T00:00:00Z",
                "kes_probe": {"url": "https://example.invalid/ecb-kes", "status": 404}},
        "estat_exp": {"parsed": {}, "url": "https://example.invalid/estat_exp", "retrieved": "2026-12-11T00:00:00Z"},
        "socx": {"parsed": {}, "url": "https://example.invalid/socx", "retrieved": "2026-12-11T00:00:00Z"},
        "etk": {"parsed": {}, "url": "https://example.invalid/etk", "retrieved": "2026-12-11T00:00:00Z"},
        "ssa": {"url": "https://example.invalid/ssa", "status": 403, "retrieved": "2026-12-11T00:00:00Z"},
        "un": un,
        "wpp": {"parsed": {}, "retrieved": "2026-12-11T00:00:00Z"},
    }


def test_skipped_api_rows_record_the_deferred_reason(monkeypatch, calls, tmp_path):
    monkeypatch.delenv("UN_DATA_PORTAL_TOKEN", raising=False)
    rows = source_check.build_rows(_fake_data(source_check.check_un_api()))
    api = [r for r in rows if r["series_id"] in ("population_un_api", "oadr_un_api")]
    assert len(api) == 2 * len(ISO3)
    for r in api:
        assert r["status"] == "skipped"
        assert "token not configured (deferred)" in r["caveat"]
        assert r["latest_value"] == ""
    source_check.write_outputs(rows, tmp_path)
    text = (tmp_path / "source_check.csv").read_text() + (tmp_path / "source_check.md").read_text()
    assert "token not configured" in text
    assert "pending_token" not in text and "pending token" not in text
    assert FAKE not in text


def test_api_branch_rows_when_token_set(monkeypatch, calls, tmp_path):
    monkeypatch.setenv("UN_DATA_PORTAL_TOKEN", FAKE)
    rows = source_check.build_rows(_fake_data(source_check.check_un_api()))
    api = [r for r in rows if r["series_id"] in ("population_un_api", "oadr_un_api")]
    assert len(api) == 2 * len(ISO3)
    assert {r["status"] for r in api} == {"available"}
    source_check.write_outputs(rows, tmp_path)
    assert FAKE not in (tmp_path / "source_check.csv").read_text()


def test_bulk_files_are_the_v1_source():
    roles = dict(source_check.SERIES)
    assert roles["population_un_bulk_csv"] == "v1 source"
    assert roles["oadr_un_bulk_derived"] == "v1 source"
    assert roles["population_un_api"].startswith("optional")
    assert roles["oadr_un_api"].startswith("optional")


def test_token_in_a_file_is_ignored_and_never_written(monkeypatch, calls, tmp_path):
    """A token sitting in a file (repo-like names included) is not read: only the environment counts."""
    monkeypatch.delenv("UN_DATA_PORTAL_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    for name in (".env", "token.txt", "un_token", ".un_token"):
        (tmp_path / name).write_text(FAKE)
    result = source_check.check_un_api()
    assert result["skipped"] is True and result["reason"] == "token not configured (deferred)"
    assert calls == []
    assert source_check.un_token_from_env() is None
    # the whole pipeline output carries no token-like content
    root = __import__("pathlib").Path(__file__).resolve().parent.parent
    for p in list((root / "output").glob("*")) + list((root / "samples").glob("*.json")) + list((root / "manual").glob("*")):
        assert FAKE not in p.read_text(encoding="utf-8")
    for name in (".env", "token.txt", "un_token", ".un_token"):
        assert (tmp_path / name).read_text() == FAKE  # untouched


def test_whitespace_token_is_treated_as_not_configured(monkeypatch, calls):
    monkeypatch.setenv("UN_DATA_PORTAL_TOKEN", "   ")
    assert source_check.un_token_from_env() is None
    assert source_check.check_un_api()["skipped"] is True
    assert calls == []
