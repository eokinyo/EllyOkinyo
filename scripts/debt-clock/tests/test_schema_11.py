"""Schema 1.1 tests: deficit, net interest and pension indicators, the dated FX block and
Kenya's exception. Offline: committed samples and recorded fragments only."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest

from debt_clock import sources
from debt_clock.countries import COUNTRIES
from debt_clock.sample import Builder, make_series, point, quarter_back
from debt_clock.source_check import fx_rate

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "debt_clock.schema.json").read_text())
INDEX_SCHEMA = json.loads((ROOT / "schema" / "debt_clock_index.schema.json").read_text())
V = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
SLUGS = [c[3] for c in COUNTRIES]
NEW_VARS = ["public_debt_pct_gdp", "deficit", "net_interest", "pension_contributions", "pension_spending"]


def load(slug):
    return json.loads((ROOT / "samples" / f"{slug}.json").read_text())


def z(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def is_gap(node):
    return "value" in node and node["value"] is None


# ------------------------------------------------------------------ version and shape
def test_schema_and_index_are_version_1_1_0():
    assert SCHEMA["properties"]["schema_version"] == {"const": "1.1.0"}
    assert INDEX_SCHEMA["properties"]["schema_version"] == {"const": "1.1.0"}
    for s in SLUGS:
        assert load(s)["schema_version"] == "1.1.0"
    assert json.loads((ROOT / "samples" / "index.json").read_text())["schema_version"] == "1.1.0"


def test_old_version_and_missing_fx_are_rejected():
    doc = load("fi")
    old = copy.deepcopy(doc)
    old["schema_version"] = "1.0.0"
    assert list(V.iter_errors(old))
    nofx = copy.deepcopy(doc)
    del nofx["fx"]
    assert list(V.iter_errors(nofx))


def test_all_nine_variables_present_in_every_file():
    for s in SLUGS:
        assert list(load(s)["variables"]) == [
            "public_debt", "public_debt_pct_gdp", "private_debt", "deficit", "net_interest",
            "pension_contributions", "pension_spending", "population", "old_age_dependency"]


def test_index_availability_and_currencies_match_files():
    idx = json.loads((ROOT / "samples" / "index.json").read_text())
    for c in idx["countries"]:
        doc = load(c["slug"])
        for k, v in doc["variables"].items():
            assert c["available"][k] == (not is_gap(v["data"]))
        assert c["currencies"] == doc["fx"]["options"]


# ------------------------------------------------------- national currency is canonical
@pytest.mark.parametrize("slug", SLUGS)
def test_every_money_value_is_in_national_currency(slug):
    doc = load(slug)
    cur = doc["country"]["national_currency"]
    v = doc["variables"]
    for k in ("public_debt", "private_debt"):
        d = v[k]["data"]
        assert d["currency"] == cur
        assert d["total"]["unit"] == cur and d["per_person"]["unit"] == f"{cur} per person"
    for k in ("deficit", "net_interest", "pension_contributions"):
        d = v[k]["data"]
        if is_gap(d):
            continue
        assert d["currency"] == cur and d["total"]["unit"] == cur
        assert d["total"]["rate_per_second"]["unit"] == f"{cur} per second"
    if cur != "USD":
        assert "US dollars" not in json.dumps(v)  # the 1.0 USD conversion is gone from the variables


# ------------------------------------------------ deficit, net interest, yearly counters
@pytest.mark.parametrize("slug", SLUGS)
def test_counters_start_at_zero_on_1_january_utc_and_reach_the_full_year_figure(slug):
    doc = load(slug)
    year = z(doc["generated_at"]).year
    for k in ("deficit", "net_interest", "pension_contributions"):
        d = doc["variables"][k]["data"]
        if is_gap(d):
            continue
        t = d["total"]
        assert d["counter_year"] == year
        assert t["t0"]["value"] == 0 and t["t0"]["status"] == "counter_start"
        assert t["t0"]["anchor"] == f"{year}-01-01T00:00:00Z"
        assert t["t1"]["anchor"] == f"{year + 1}-01-01T00:00:00Z"
        secs = (z(t["t1"]["anchor"]) - z(t["t0"]["anchor"])).total_seconds()
        assert t["rate_per_second"]["value"] * secs == pytest.approx(t["t1"]["value"], rel=1e-12)


@pytest.mark.parametrize("slug", SLUGS)
def test_deficit_and_net_interest_come_from_the_weo_inputs_with_the_documented_signs(slug):
    v = load(slug)["variables"]
    d, n = v["deficit"]["data"], v["net_interest"]["data"]
    assert not is_gap(d) and not is_gap(n)  # WEO covers all 11 for the current year
    ncl = {i["id"]: i for i in d["inputs"]}[d["total"]["t1"]["input_ids"][0]]
    assert ncl["series_code"] == "GGXCNL"
    assert d["total"]["t1"]["value"] == pytest.approx(-ncl["value"])  # deficit = minus net lending
    ids = {i["id"]: i for i in n["inputs"]}
    prim = next(i for i in ids.values() if i["series_code"] == "GGXONLB")
    nl = next(i for i in ids.values() if i["series_code"] == "GGXCNL")
    assert n["total"]["t1"]["value"] == pytest.approx(prim["value"] - nl["value"])  # net interest paid
    for inp in (ncl, prim, nl):
        assert inp["source_url"].startswith("https://api.imf.org/") and inp["vintage"] and inp["retrieved_at"]
        assert inp["unit"] == load(slug)["country"]["national_currency"]
    assert any(w["code"] == "net_interest_net_of_receipts" for w in v["net_interest"]["warnings"])
    assert any(w["code"] == "surplus_is_negative" for w in v["deficit"]["warnings"])


def test_a_surplus_stays_negative_and_is_not_clipped():
    no = load("no")["variables"]
    assert no["deficit"]["data"]["total"]["t1"]["value"] < 0
    assert no["net_interest"]["data"]["total"]["t1"]["value"] < 0


# ------------------------------------------------------------------ pension indicators
def test_pension_contributions_finland_etk_us_manual_trustees_report_others_explicit_gaps():
    fi = load("fi")["variables"]["pension_contributions"]
    d = fi["data"]
    assert d["total"]["t1"]["basis"] == "carried_forward" and d["total"]["t1"]["status"] == "projection"
    assert d["inputs"][0]["source_url"].startswith("https://tilastot.etk.fi/") and d["inputs"][0]["unit"] == "EUR"
    assert any(w["code"] == "carried_forward" for w in fi["warnings"])
    us = load("us")["variables"]["pension_contributions"]
    d = us["data"]
    assert d["currency"] == "USD" and d["total"]["t1"]["basis"] == "carried_forward"
    inp = d["inputs"][0]
    assert inp["source_url"] == "https://www.ssa.gov/oact/TR/2026/tr2026.pdf" and inp["period"] == "2025"
    assert "Board of Trustees" in inp["vintage"] and inp["retrieved_at"]
    assert d["total"]["t1"]["value"] == inp["value"]
    assert any(w["code"] == "manual_entry" for w in us["warnings"])
    for s_ in SLUGS:
        if s_ in ("fi", "us"):
            continue
        g = load(s_)["variables"]["pension_contributions"]["data"]
        assert g["value"] is None and g["null_reason"]["code"] == "not_published_by_source"


def test_pension_spending_sources_by_country_and_static_by_design():
    for s in ("fi", "se", "no", "dk", "de", "fr", "it"):
        d = load(s)["variables"]["pension_spending"]["data"]
        assert d["inputs"][0]["source_name"] == "Eurostat" and d["inputs"][0]["series_code"].startswith("gov_10a_exp")
    for s in ("uk", "us", "jp"):
        d = load(s)["variables"]["pension_spending"]["data"]
        assert d["inputs"][0]["source_name"] == "OECD Social Expenditure database"
    ke = load("ke")["variables"]["pension_spending"]["data"]
    assert ke["value"] is None and ke["null_reason"]["code"] == "country_not_covered"
    for s in SLUGS:
        d = load(s)["variables"]["pension_spending"]["data"]
        if is_gap(d):
            continue
        assert d["series"]["rate_per_second"]["null_reason"]["code"] == "static_by_design"
        assert d["series"]["t1"]["null_reason"]["code"] == "no_official_projection"


def test_public_debt_pct_gdp_has_projection_beside_actual_and_does_not_tick():
    d = load("fi")["variables"]["public_debt_pct_gdp"]["data"]["series"]
    assert d["t0"]["status"] == "actual" and d["t1"]["status"] == "projection"
    assert d["rate_per_second"]["null_reason"]["code"] == "static_by_design"


# ---------------------------------------------------- private debt: four quarter pace
def test_quarter_back():
    assert quarter_back("2026-Q2", 4) == "2025-Q2"
    assert quarter_back("2026-Q1", 1) == "2025-Q4"


def test_bis_history_is_kept_and_rate_uses_a_year_of_seconds():
    d = load("fi")["variables"]["private_debt"]["data"]["total"]
    secs = (z(d["t1"]["anchor"]) - z(d["t0"]["anchor"])).total_seconds()
    assert secs == pytest.approx(365 * 86400, abs=86400)
    assert d["rate_per_second"]["value"] == pytest.approx((d["t1"]["value"] - d["t0"]["value"]) / secs, rel=1e-12)


# ----------------------------------------------------------------------- FX block
@pytest.mark.parametrize("slug", [s for s in SLUGS if s != "ke"])
def test_fx_rates_are_dated_sourced_and_consistent_with_their_ecb_quotes(slug):
    doc = load(slug)
    fx, cur = doc["fx"], doc["country"]["national_currency"]
    gen = z(doc["generated_at"])
    assert fx["national_currency"] == cur and fx["options"] == ["national", "eur", "usd"]
    for key, to in (("to_eur", "EUR"), ("to_usd", "USD")):
        r = fx[key]
        assert r["from"] == cur and r["to"] == to
        if cur == to:
            assert r["kind"] == "identity" and r["value"] == 1 and "date" not in r
            continue
        # dating: the ECB observation date is stated, is not in the future, and is at most 7 days old
        d = datetime.fromisoformat(r["date"]).replace(tzinfo=timezone.utc)
        assert d.date() <= gen.date() and (gen - d).days <= 7
        assert r["source_url"].startswith("https://data-api.ecb.europa.eu/") and r["vintage"] and r["retrieved_at"]
        assert all(q["date"] == r["date"] for q in r["quotes"])
        per = {q["currency"]: q["per_eur"] for q in r["quotes"]}
        if r["kind"] == "ecb_direct":
            assert r["value"] == per["USD"] and cur == "EUR"
        elif r["kind"] == "ecb_inverse":
            assert r["value"] == pytest.approx(1 / per[cur], rel=1e-12)
        else:
            assert r["kind"] == "ecb_cross" and r["value"] == pytest.approx(per["USD"] / per[cur], rel=1e-12)


def test_euro_countries_use_identity_to_eur_and_the_published_usd_quote():
    for s in ("fi", "de", "fr", "it"):
        fx = load(s)["fx"]
        assert fx["to_eur"]["kind"] == "identity" and fx["to_usd"]["kind"] == "ecb_direct"
    assert load("us")["fx"]["to_usd"]["kind"] == "identity" and load("us")["fx"]["to_eur"]["kind"] == "ecb_inverse"
    assert load("se")["fx"]["to_usd"]["kind"] == "ecb_cross"


def test_fx_rate_function_cases():
    rates = {"USD": {"value": 1.25, "date": "2026-12-11", "series_code": "u"},
             "SEK": {"value": 10.0, "date": "2026-12-11", "series_code": "s"},
             "JPY": {"value": 160.0, "date": "2026-12-10", "series_code": "j"}}
    assert fx_rate(rates, "SEK", "USD")["value"] == pytest.approx(0.125)
    assert fx_rate(rates, "SEK", "EUR")["value"] == pytest.approx(0.1)
    assert fx_rate(rates, "EUR", "USD")["value"] == 1.25
    assert fx_rate(rates, "EUR", "EUR")["kind"] == "identity"
    assert fx_rate(rates, "USD", "USD")["kind"] == "identity"
    # a cross rate never mixes two observation dates
    assert fx_rate(rates, "JPY", "USD") is None
    # a missing quote is a missing rate, never a guess
    assert fx_rate(rates, "GBP", "EUR") is None


def test_schema_rejects_an_undated_or_unsourced_rate_and_a_wrong_identity():
    doc = load("se")
    bad = copy.deepcopy(doc)
    del bad["fx"]["to_eur"]["date"]
    assert list(V.iter_errors(bad))
    bad = copy.deepcopy(doc)
    del bad["fx"]["to_usd"]["source_url"]
    assert list(V.iter_errors(bad))
    bad = copy.deepcopy(load("fi"))
    bad["fx"]["to_eur"]["value"] = 0.9
    assert list(V.iter_errors(bad))
    bad = copy.deepcopy(doc)
    bad["fx"]["to_eur"]["value"] = 0
    assert list(V.iter_errors(bad))


# ------------------------------------------------------------- Kenya's exception
def test_kenya_has_national_currency_only_and_both_rates_are_explicit_gaps():
    fx = load("ke")["fx"]
    assert fx["national_currency"] == "KES" and fx["options"] == ["national"]
    for k in ("to_eur", "to_usd"):
        assert fx[k]["value"] is None and fx[k]["null_reason"]["code"] == "no_reference_rate"
        assert "404" in fx[k]["null_reason"]["detail"] and "ecb.europa.eu" in fx[k]["null_reason"]["detail"]
    assert "no EUR or USD conversion" in " ".join(load("ke")["country"]["notes"])


def test_kenya_stays_gapped_even_if_the_ecb_response_contained_a_kes_quote():
    """Ciru's rule is a rule, not a side effect of the data: no toggle for Kenya in v1."""
    b = Builder({"weo": {"parsed": {}}, "wpp": {"parsed": {}}, "datamapper_meta": {},
                 "ecb": {"url": "u", "retrieved": "2026-12-11T10:00:00Z",
                         "kes_probe": {"url": "https://data-api.ecb.europa.eu/service/data/EXR/D.KES.EUR.SP00.A", "status": 404},
                         "rates": {"KES": {"value": 150.0, "date": "2026-12-11", "series_code": "x"},
                                   "USD": {"value": 1.1, "date": "2026-12-11", "series_code": "u"}}}},
                datetime(2026, 12, 11, 10, tzinfo=timezone.utc))
    fx = b.fx_block("KEN")
    assert fx["options"] == ["national"] and fx["to_eur"]["value"] is None and fx["to_usd"]["value"] is None
    assert fx["to_eur"]["null_reason"]["code"] == "no_reference_rate"


def test_kenya_other_indicators_follow_the_spec():
    ke = load("ke")["variables"]
    assert ke["private_debt"]["frequency"] == "annual"
    assert ke["private_debt"]["data"]["total"]["t1"]["value"] is None  # static, no projection
    assert {i["series_code"] for i in ke["private_debt"]["data"]["inputs"]} >= {"F3T4_PS_POGDP_PT", "B1GQ_V_XDC"}
    assert any(w["code"] == "central_government_only" for w in ke["deficit"]["warnings"])
    assert not is_gap(ke["deficit"]["data"]) and not is_gap(ke["net_interest"]["data"])


# ----------------------------------------------------------------- gaps always carry a reason
def test_new_gap_codes_are_in_the_schema():
    codes = SCHEMA["$defs"]["NullReason"]["properties"]["code"]["enum"]
    for c in ("no_reference_rate", "static_by_design", "source_blocked"):
        assert c in codes


def test_gap_without_reason_in_new_variables_is_rejected():
    doc = load("us")
    doc["variables"]["pension_contributions"]["data"] = {"value": None}
    assert list(V.iter_errors(doc))
    doc = load("ke")
    doc["fx"]["to_usd"] = {"value": None}
    assert list(V.iter_errors(doc))


# ------------------------------------------------------------------- parsers
ECB_CSV = ("KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
           "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-11,1.082\n"
           "EXR.D.SEK.EUR.SP00.A,D,SEK,EUR,SP00,A,2026-12-11,11.2785\n")
GDD_CSV = ("DATAFLOW,COUNTRY,INDICATOR,FREQUENCY,TIME_PERIOD,OBS_VALUE\n"
           "IMF.FAD:GDD(1.0),KEN,F3T4_PS_POGDP_PT,A,2023,30.79\n"
           "IMF.FAD:GDD(1.0),KEN,F3T4_PS_POGDP_PT,A,2024,\n")
SOCX_CSV = ("DATAFLOW,REF_AREA,TIME_PERIOD,OBS_VALUE,OBS_STATUS\n"
            "x,GBR,2021,7.1,A\nx,GBR,2022,7.406,A\n")
BIS5_CSV = ("FREQ,BORROWERS_CTY,TC_BORROWERS,TC_LENDERS,VALUATION,UNIT_TYPE,TC_ADJUST,COLLECTION,DECIMALS,UNIT_MULT,"
            "UNIT_MEASURE,TITLE_TS,TIME_PERIOD,OBS_VALUE,OBS_STATUS,OBS_PRE_BREAK,OBS_CONF\n"
            "Q,FI,P,A,M,XDC,A,E,3,9,EUR,t,2025-Q2,500.461,A,,F\n"
            "Q,FI,P,A,M,XDC,A,E,3,9,EUR,t,2026-Q2,504.161,A,,F\n")


def test_ecb_parser_keeps_value_date_and_series_code():
    r = sources.parse_ecb_csv(ECB_CSV)
    assert r["USD"] == {"value": 1.082, "date": "2026-12-11", "series_code": "EXR.D.USD.EUR.SP00.A"}


def test_gdd_parser_drops_empty_observations():
    assert sources.parse_gdd_csv(GDD_CSV) == {("KEN", "F3T4_PS_POGDP_PT"): {2023: 30.79}}


def test_socx_parser_takes_latest_non_empty_year():
    assert sources.parse_oecd_socx_csv(SOCX_CSV)["GBR"]["period"] == "2022"


def test_bis_parser_keeps_history_for_the_four_quarter_pace():
    rec = sources.parse_bis_csv(BIS5_CSV)[("FI", "P", "XDC")]
    assert rec["unit_measure"] == "EUR" and rec["history"]["2025-Q2"] == 500.461 and rec["period"] == "2026-Q2"


def test_currency_unit_mismatch_is_refused_not_converted():
    from debt_clock.sample import Builder as B
    bis = sources.parse_bis_csv(BIS5_CSV.replace(",EUR,t,", ",SEK,t,"))
    b = B({"weo": {"parsed": {}, "retrieved": "x"}, "wpp": {"parsed": {}, "retrieved": "x"}, "datamapper_meta": {},
           "bis": {"parsed": bis, "retrieved": "x"}}, datetime(2026, 12, 11, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        b.private_debt("FIN")


def test_make_series_gap_codes_can_differ_for_t1_and_rate():
    t0 = point(1.0, "2025", "actual", ["a"])
    s = make_series("percent of GDP", t0, None, "x", "none", rate_gap_code="static_by_design")
    assert s["t1"]["null_reason"]["code"] == "no_official_projection"
    assert s["rate_per_second"]["null_reason"]["code"] == "static_by_design"


def test_norway_public_debt_is_static_not_running_backwards():
    d = load("no")["variables"]["public_debt"]["data"]
    for k in ("total", "per_person"):
        assert d[k]["t1"]["value"] is None and d[k]["t1"]["null_reason"]["code"] == "static_by_design"
        assert d[k]["rate_per_second"]["value"] is None
