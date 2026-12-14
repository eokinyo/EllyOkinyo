"""Tests for the fixes from Rauta's review of schema 1.1.0 (11 Dec 2026). Offline, no network."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest

from debt_clock import manual_figures, sources
from debt_clock.sample import Builder
from debt_clock.source_check import SourceFailure, fx_rate_with_reason, require_core_sources

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "debt_clock.schema.json").read_text())
V = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
GEN = datetime(2026, 12, 11, 10, tzinfo=timezone.utc)


def load(slug):
    return json.loads((ROOT / "samples" / f"{slug}.json").read_text())


def blank():
    return {"weo": {"parsed": {}, "retrieved": "x"}, "wpp": {"parsed": {}, "retrieved": "x"}, "datamapper_meta": {},
            "bis": {"parsed": {}, "retrieved": "x", "url": "u"}, "gdd": {"parsed": {}, "retrieved": "x", "url": "u"},
            "estat_exp": {"parsed": {}, "retrieved": "x", "url": "u"}, "socx": {"parsed": {}, "retrieved": "x", "url": "u"},
            "etk": {"parsed": {}, "retrieved": "x", "url": "u"}, "ssa": {"url": "u", "status": 403, "retrieved": "x"}}


# ------------------------------------------------------ must-fix 1: fail loudly, no silent fallback
class Resp:
    def __init__(self, status):
        self.status_code = status
        self.text = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return {}


@pytest.mark.parametrize("fetcher,status", [
    ("fetch_bis", 404), ("fetch_oecd_pension", 404), ("fetch_eurostat", 400), ("fetch_eurostat", 404),
    ("fetch_eurostat_pension_spending", 400), ("fetch_eurostat_pension_spending", 404), ("fetch_oecd_socx", 404)])
def test_http_errors_raise_instead_of_returning_empty_data(monkeypatch, fetcher, status):
    monkeypatch.setattr(sources, "get", lambda *a, **k: Resp(status))
    with pytest.raises(RuntimeError):
        getattr(sources, fetcher)()


def test_empty_core_source_fails_the_build():
    ok = {k: {"parsed": {"x": 1}} for k in ("weo", "bis", "gdd", "estat_exp", "socx", "etk", "wpp")}
    ok["ecb"] = {"rates": {"USD": {}}}
    require_core_sources(copy.deepcopy(ok))
    for key in ("weo", "bis", "gdd", "estat_exp", "socx", "etk", "wpp"):
        bad = copy.deepcopy(ok)
        bad[key]["parsed"] = {}
        with pytest.raises(SourceFailure):
            require_core_sources(bad)
    bad = copy.deepcopy(ok)
    bad["ecb"]["rates"] = {}
    with pytest.raises(SourceFailure):
        require_core_sources(bad)


def test_missing_bis_falls_back_to_gdd_for_kenya_only():
    d = blank()
    d["gdd"]["parsed"] = {("FIN", "F3T4_PS_POGDP_PT"): {2023: 100.0}, ("FIN", "B1GQ_V_XDC"): {2023: 1e11},
                          ("KEN", "F3T4_PS_POGDP_PT"): {2023: 30.0}, ("KEN", "B1GQ_V_XDC"): {2023: 1e13}}
    b = Builder(d, GEN)
    fin = b.private_debt("FIN")["data"]
    assert fin["value"] is None and fin["null_reason"]["code"] == "not_published_by_source"
    assert "Kenya only" in fin["null_reason"]["detail"]
    # Kenya with a GDD series but no population is a population gap, not a "missing BIS" gap: it did take the GDD path
    ken = b.private_debt("KEN")["data"]
    assert ken["value"] is None and "Kenya only" not in ken["null_reason"]["detail"]
    assert "Population" in ken["null_reason"]["detail"]
    assert load("ke")["variables"]["private_debt"]["frequency"] == "annual"


def test_missing_eurostat_spending_falls_back_to_socx_for_uk_us_japan_only():
    d = blank()
    d["socx"]["parsed"] = {c: {"period": "2022", "value": 7.0, "obs_status": "A"}
                           for c in ("FIN", "SWE", "GBR", "USA", "JPN", "KEN")}
    b = Builder(d, GEN)
    for iso3 in ("FIN", "SWE", "NOR", "DNK", "DEU", "FRA", "ITA"):
        g = b.pension_spending(iso3)["data"]
        assert g["value"] is None and g["null_reason"]["code"] == "not_published_by_source", iso3
    for iso3 in ("GBR", "USA", "JPN"):
        assert b.pension_spending(iso3)["data"]["inputs"][0]["source_name"] == "OECD Social Expenditure database"
    ken = b.pension_spending("KEN")["data"]
    assert ken["value"] is None and ken["null_reason"]["code"] == "country_not_covered"


# ------------------------------------------------------ must-fix 2: schema enforces Kenya national-only
def test_schema_rejects_a_kenya_file_that_offers_eur_or_usd():
    ke = load("ke")
    assert V.is_valid(ke)
    bad = copy.deepcopy(ke)
    bad["fx"]["options"] = ["national", "eur", "usd"]
    assert list(V.iter_errors(bad))
    bad = copy.deepcopy(ke)
    bad["fx"]["to_eur"] = copy.deepcopy(load("se")["fx"]["to_eur"])
    assert list(V.iter_errors(bad))
    bad = copy.deepcopy(ke)
    bad["fx"]["to_usd"] = copy.deepcopy(load("se")["fx"]["to_usd"])
    assert list(V.iter_errors(bad))
    # other countries are unaffected
    assert V.is_valid(load("se"))


# ------------------------------------------------------ must-fix 3: clamp and display rule
def test_counter_description_clamps_progress_and_states_the_negative_display_rule():
    desc = SCHEMA["$defs"]["CounterSeries"]["description"]
    assert "[t0.anchor, t1.anchor]" in desc and "either sign" in desc
    assert "minus sign" in desc and "absolute value" in desc and "flips the label" in desc
    assert "[0, t1.value]" not in desc


def test_negative_counters_exist_and_the_time_clamp_works_for_both_signs():
    def shown(t0_anchor, t1_anchor, rate, now):
        t = min(max(now, t0_anchor), t1_anchor)  # clamp now to [t0.anchor, t1.anchor]
        return rate * (t - t0_anchor)
    no = load("no")["variables"]["deficit"]["data"]["total"]
    se = load("se")["variables"]["deficit"]["data"]["total"]
    assert no["t1"]["value"] < 0 < se["t1"]["value"]
    for s in (no, se):
        r, end = s["rate_per_second"]["value"], s["t1"]["value"]
        span = 365 * 86400
        assert shown(0, span, r, -5) == 0
        assert shown(0, span, r, span + 99) == pytest.approx(end)
        assert shown(0, span, r, span / 2) == pytest.approx(end / 2)


# ------------------------------------------------------ must-fix 4: US manual figure
def test_manual_us_figure_file_is_complete_and_matches_the_sample():
    m = manual_figures.load_us_pension_contributions()
    assert m and m["year"] == 2025 and m["value_million"] == 1322618
    assert m["source_url"].startswith("https://www.ssa.gov/") and m["vintage"] and m["entered_at"]
    assert load("us")["variables"]["pension_contributions"]["data"]["inputs"][0]["value"] == m["value_million"] * 1e6


def test_missing_or_incomplete_manual_file_leaves_an_explicit_gap(tmp_path, monkeypatch):
    assert manual_figures.load_us_pension_contributions(tmp_path / "none.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"country": "USA", "year": 2025}))
    assert manual_figures.load_us_pension_contributions(bad) is None
    monkeypatch.setattr(manual_figures, "load_us_pension_contributions", lambda path=None: None)
    g = Builder(blank(), GEN).pension_contributions("USA")["data"]
    assert g["value"] is None and g["null_reason"]["code"] == "source_blocked" and "403" in g["null_reason"]["detail"]


# ------------------------------------------------------ nits
def test_fx_date_mismatch_has_its_own_gap_code():
    rates = {"USD": {"value": 1.25, "date": "2026-12-11", "series_code": "u"},
             "JPY": {"value": 160.0, "date": "2026-12-10", "series_code": "j"}}
    assert fx_rate_with_reason(rates, "JPY", "USD") == (None, "date_mismatch")
    assert fx_rate_with_reason(rates, "GBP", "USD") == (None, "missing_quote")
    d = blank()
    d["ecb"] = {"url": "u", "retrieved": "x", "kes_probe": {"url": "u", "status": 404}, "rates": rates}
    g = Builder(d, GEN).fx_block("JPN")["to_usd"]
    assert g["value"] is None and g["null_reason"]["code"] == "fx_date_mismatch"
    assert "fx_date_mismatch" in SCHEMA["$defs"]["NullReason"]["properties"]["code"]["enum"]


def test_etk_vintage_is_sourced_or_says_it_is_unknown():
    v = load("fi")["variables"]["pension_contributions"]["data"]["inputs"][0]["vintage"]
    assert v.startswith("ETK statistical database")


def test_source_check_uses_the_current_year_not_a_hardcoded_one():
    src = (ROOT / "debt_clock" / "source_check.py").read_text()
    assert "ref = 2026" not in src and "ref = today.year" in src


def test_wpp_cache_revalidates_with_etags(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "CACHE_DIR", tmp_path)
    calls = []

    class R:
        def __init__(self, status, body=b"", headers=None):
            self.status_code, self._body, self.headers = status, body, headers or {}

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield self._body

    state = {"status": 200, "body": b"first"}

    def fake_get(url, headers=None, stream=False, timeout=None):
        calls.append(headers or {})
        if state["status"] == 304:
            return R(304)
        return R(200, state["body"], {"ETag": '"v1"', "Last-Modified": "Fri, 13 Dec 2024 19:11:17 GMT"})

    monkeypatch.setattr(sources, "get", fake_get)
    p = sources._cached("https://example.invalid/f", "f.gz")
    assert p.read_bytes() == b"first" and calls[-1] == {}
    state["status"] = 304  # unchanged: keep the copy, and the request carried the ETag
    p = sources._cached("https://example.invalid/f", "f.gz")
    assert p.read_bytes() == b"first" and calls[-1] == {"If-None-Match": '"v1"'}
    state.update(status=200, body=b"second")  # changed: replace
    p = sources._cached("https://example.invalid/f", "f.gz")
    assert p.read_bytes() == b"second"


def test_counter_in_a_leap_year_divides_by_366_days():
    from debt_clock.sample import period_bounds
    _, end = period_bounds("2028")
    start = datetime(2028, 1, 1, tzinfo=timezone.utc)
    assert (end - start).total_seconds() == 366 * 86400
    _, end = period_bounds("2026")
    assert (end - datetime(2026, 1, 1, tzinfo=timezone.utc)).total_seconds() == 365 * 86400
    us = load("us")["variables"]["deficit"]["data"]["total"]  # 2026 is not a leap year: rate * seconds = full year
    assert us["rate_per_second"]["value"] * 365 * 86400 == pytest.approx(us["t1"]["value"], rel=1e-12)
