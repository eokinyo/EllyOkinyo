"""Offline tests for the sparkline history files (team-ops #143, Stage B): schema,
consistency with the country files, the derived series and the fail-loud gate."""
import copy
import gzip
import json
from pathlib import Path

import jsonschema
import pytest

from debt_clock import history as Hm

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "debt_clock_history.schema.json").read_text())
V = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
SLUGS = ["fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"]


def hist(slug):
    return json.loads((ROOT / "samples" / "history" / f"{slug}.json").read_text())


def country(slug):
    return json.loads((ROOT / "samples" / f"{slug}.json").read_text())


def test_schema_is_valid():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)


@pytest.mark.parametrize("slug", SLUGS)
def test_history_file_validates_and_matches_the_cards(slug):
    h = hist(slug)
    assert not list(V.iter_errors(h))
    assert Hm.check(h, country(slug)) == []
    for k, s in h["series"].items():
        assert s["values"][-1] is not None, k
        for sid in s["sources"]:
            assert sid in h["sources"], (k, sid)


@pytest.mark.parametrize("slug", SLUGS)
def test_history_file_size_budget(slug):
    raw = (ROOT / "samples" / "history" / f"{slug}.json").read_bytes()
    assert len(gzip.compress(raw, 9)) <= 8 * 1024


def test_one_source_per_series_us_public_debt_starts_2001():
    h = hist("us")
    assert h["series"]["public_debt.total"]["start"] == "2001"
    assert h["series"]["public_debt.total"]["sources"] == ["weo"]


def test_kenya_private_debt_is_the_gdd_substitute_with_a_warning():
    s = hist("ke")["series"]["private_debt.total"]
    assert s["sources"] == ["gdd"] and s["freq"] == "A" and "Substitute source" in s["warning"]
    assert "bis" not in hist("ke")["sources"]


def test_no_chart_where_history_does_not_exist():
    assert "pension_contributions.total" not in hist("us")["series"]
    assert "pension_spending" not in hist("ke")["series"]
    assert "pension_contributions.total" in hist("fi")["series"]


def test_annual_keeps_gaps_null_and_never_fills():
    start, seq = Hm.annual({2000: 1.0, 2002: 3.0}, 2002)
    assert start == "2000" and seq == [1.0, None, 3.0]
    with pytest.raises(Hm.HistoryError):
        Hm.annual({}, 2002)


def test_quarter_helpers_round_trip():
    for p in ("1945-Q4", "2026-Q2", "2000-Q1"):
        assert Hm.qperiod(Hm.qindex(p)) == p


def test_check_fails_when_the_last_point_differs_from_the_card():
    h, c = copy.deepcopy(hist("uk")), country("uk")
    h["series"]["public_debt.total"]["values"][-1] *= 1.01
    errs = Hm.check(h, c)
    assert errs and "public_debt.total" in errs[0]
    h2 = copy.deepcopy(hist("uk"))
    h2["series"]["private_debt.total"]["last_official"] = "2026-Q1"
    assert any("private_debt.total" in e for e in Hm.check(h2, c))


def test_per_person_is_total_over_1_july_population():
    h = hist("fi")
    tot, pp = h["series"]["public_debt.total"], h["series"]["public_debt.per_person"]
    c = country("fi")["variables"]["public_debt"]["data"]
    pop = next(i for i in c["inputs"] if i["id"] == "population_2025")["value"]
    assert abs(tot["values"][-1] * tot["mult"] / pop - pp["values"][-1]) < 0.01
