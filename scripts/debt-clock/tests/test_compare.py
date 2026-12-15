"""Offline tests for the comparison file (team-ops #143, Stage C): schema, all 11
countries, one source per series, the implied-rate arithmetic against the cards,
the Kenya substitute and the fail-loud gate."""
import copy
import gzip
import json
from pathlib import Path

import jsonschema
import pytest

from debt_clock import compare as Cm
from debt_clock.history import HistoryError

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "debt_clock_compare.schema.json").read_text())
DOC = json.loads((ROOT / "samples" / "compare.json").read_text())
SLUGS = ["fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"]


def card(slug):
    return json.loads((ROOT / "samples" / f"{slug}.json").read_text())


def at(line, year):
    return line["values"][year - line["start"]]


def test_schema_valid_and_file_validates():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    v = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())
    assert not list(v.iter_errors(DOC))


def test_all_11_countries_in_every_series():
    assert [c["slug"] for c in DOC["countries"]] == SLUGS
    for k, s in DOC["series"].items():
        assert sorted(s) == sorted(SLUGS), k


def test_size_budget():
    raw = (ROOT / "samples" / "compare.json").read_bytes()
    assert len(gzip.compress(raw, 9)) <= 20 * 1024


@pytest.mark.parametrize("slug", SLUGS)
def test_public_usd_per_person_is_card_per_person_over_implied_rate(slug):
    c = card(slug)["variables"]["public_debt"]["data"]["per_person"]["t0"]
    y = int(c["period"])
    fx = DOC["fx"][slug]
    rate = fx["values"][y - fx["start"]]
    assert abs(at(DOC["series"]["public_usd"][slug], y) - c["value"] / rate) <= 1.0


@pytest.mark.parametrize("slug", SLUGS)
def test_public_pct_matches_the_card(slug):
    t0 = card(slug)["variables"]["public_debt_pct_gdp"]["data"]["series"]["t0"]
    line = DOC["series"]["public_pct"][slug]
    assert line["last_official"] == t0["period"]
    assert abs(at(line, int(t0["period"])) - t0["value"]) < 0.0006


def test_one_source_per_series_and_us_public_from_2001():
    assert DOC["series"]["public_pct"]["us"]["start"] == 2001 and DOC["series"]["public_pct"]["us"]["sources"] == ["weo"]
    for slug in SLUGS:
        if slug != "ke":
            assert DOC["series"]["private_pct"][slug]["sources"] == ["bis"]


def test_kenya_private_is_the_gdd_substitute_with_a_warning():
    for k in ("private_pct", "private_usd"):
        line = DOC["series"][k]["ke"]
        assert "gdd" in line["sources"] and "bis" not in line["sources"] and "Substitute source" in line["warning"]


def test_usd_series_start_no_earlier_than_the_implied_rate():
    for k in ("public_usd", "private_usd"):
        for slug, line in DOC["series"][k].items():
            assert line["start"] >= Cm.FIRST, (k, slug)


def test_q4_keeps_only_fourth_quarters():
    assert Cm.q4({"2024-Q3": 1.0, "2024-Q4": 2.0, "2025-Q2": 3.0}) == {2024: 2.0}


def test_span_never_fills_a_gap():
    assert Cm.span({2000: 1.0, 2002: 3.0}, 2002, 1) == (2000, [1.0, None, 3.0])
    with pytest.raises(HistoryError):
        Cm.span({}, 2002, 1)


def test_entry_refuses_a_series_without_a_last_value():
    with pytest.raises(HistoryError):
        Cm.entry(2000, [1.0, None], "2001", ["weo"])
