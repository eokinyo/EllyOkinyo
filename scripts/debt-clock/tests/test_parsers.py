"""Parser tests on tiny recorded fragments of the real responses. No network."""
from debt_clock import sources
from debt_clock.sample import period_bounds, make_series, point

WEO_CSV = (
    "DATAFLOW,COUNTRY,INDICATOR,FREQUENCY,TIME_PERIOD,OBS_VALUE,SCALE,UNIT,LATEST_ACTUAL_ANNUAL_DATA,"
    "START_END_MONTHS_OF_REPORTING_YEAR,COUNTRY_UPDATE_DATE,PUBLICATION_DATE\n"
    "IMF.RES:WEO(9.0.0),FIN,GGXWDG_NGDP,A,2025,88.4,0,PT,2025,January/December,9/28/2026,2026-10-13T02:00:00Z\n"
    "IMF.RES:WEO(9.0.0),FIN,GGXWDG_NGDP,A,2026,90.6,0,PT,2025,January/December,9/28/2026,2026-10-13T02:00:00Z\n"
)
BIS_CSV = (
    "FREQ,BORROWERS_CTY,TC_BORROWERS,TC_LENDERS,VALUATION,UNIT_TYPE,TC_ADJUST,COLLECTION,DECIMALS,UNIT_MULT,"
    "UNIT_MEASURE,TITLE_TS,TIME_PERIOD,OBS_VALUE,OBS_STATUS,OBS_PRE_BREAK,OBS_CONF\n"
    "Q,FI,H,A,M,USD,A,E,3,9,USD,t,2026-Q1,198.1,A,,F\n"
    "Q,FI,H,A,M,USD,A,E,3,9,USD,t,2026-Q2,199.837,A,,F\n"
)


def test_parse_weo_picks_latest_actual_and_values():
    rec = sources.parse_weo_csv(WEO_CSV)[("FIN", "GGXWDG_NGDP")]
    assert rec["latest_actual"] == 2025
    assert rec["values"] == {2025: 88.4, 2026: 90.6}
    assert rec["reporting_months"] == "January/December"


def test_parse_bis_keeps_latest_quarter():
    rec = sources.parse_bis_csv(BIS_CSV)[("FI", "H", "USD")]
    assert rec["period"] == "2026-Q2" and rec["value"] == 199.837 and rec["unit_mult"] == 9


def test_parse_eurostat_jsonstat_latest_non_null():
    body = {"id": ["freq", "geo", "time"], "size": [1, 2, 2],
            "value": {"0": 1.0, "1": 2.0, "2": 3.0},
            "status": {"1": "p"},
            "dimension": {"geo": {"category": {"index": {"FI": 0, "SE": 1}}},
                          "time": {"category": {"index": {"2023": 0, "2024": 1}}}}}
    out = sources.parse_eurostat_json(body)
    assert out["FI"] == {"period": "2024", "value": 2.0, "flag": "p"}
    assert out["SE"]["value"] == 3.0 or out["SE"]["period"] == "2023"


def test_period_bounds_year_and_quarter():
    end, anchor = period_bounds("2025")
    assert end.isoformat() == "2025-12-31" and anchor.isoformat() == "2026-01-01T00:00:00+00:00"
    end, anchor = period_bounds("2026-Q2")
    assert end.isoformat() == "2026-06-30" and anchor.isoformat() == "2026-07-01T00:00:00+00:00"
    end, anchor = period_bounds("2025-Q4")
    assert end.isoformat() == "2025-12-31" and anchor.isoformat() == "2026-01-01T00:00:00+00:00"


def test_series_rate_and_gap():
    t0 = point(100.0, "2025", "actual", ["a"])
    t1 = point(100.0 + 365 * 86400, "2026", "projection", ["b"])
    s = make_series("USD", t0, t1, "USD per second", "x")
    assert s["rate_per_second"]["value"] == 1.0
    g = make_series("USD", t0, None, "USD per second", "no projection")
    assert g["t1"]["value"] is None and g["rate_per_second"]["null_reason"]["code"] == "no_official_projection"
