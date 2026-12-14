"""Checks the committed output/source_check.csv for shape and internal consistency."""
import csv
from pathlib import Path

from debt_clock.countries import ISO3
from debt_clock.source_check import COLUMNS, SERIES

CSV = Path(__file__).resolve().parent.parent / "output" / "source_check.csv"
STATUSES = {"available", "unavailable", "skipped", "error", "not_applicable"}


def rows():
    with open(CSV, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_header_and_row_count():
    r = rows()
    assert list(r[0].keys()) == COLUMNS
    assert len(r) == len(ISO3) * len(SERIES)


def test_every_country_series_cell_present_once():
    seen = {(x["country_iso3"], x["series_id"]) for x in rows()}
    assert seen == {(c, s) for c in ISO3 for s, _ in SERIES}


def test_statuses_and_endpoints():
    for x in rows():
        assert x["status"] in STATUSES
        if x["status"] == "not_applicable":
            # single-country sources (ETK Finland, SSA US): no request exists, none is claimed
            assert x["endpoint"] == "" and x["retrieved_at"] == "" and x["latest_value"] == ""
            assert x["series_id"] in ("pension_contrib_etk", "pension_contrib_ssa") and x["caveat"]
            continue
        assert x["endpoint"].startswith("https://")
        assert x["retrieved_at"].endswith("Z")
        if x["status"] == "available" and not x["series_id"].startswith(("population_un_api", "oadr_un_api")):
            if x["series_id"].startswith("fx_") and x["latest_value"] == "1":
                assert x["latest_period"] == ""  # identity rate: same currency, no ECB observation date
            else:
                assert x["latest_period"] and x["latest_value"] != ""
        if x["status"] == "unavailable":
            assert x["caveat"]


def test_un_api_cells_are_skipped_as_deferred_not_guessed():
    for x in rows():
        if x["series_id"] in ("population_un_api", "oadr_un_api"):
            assert x["status"] == "skipped"
            assert "token not configured (deferred)" in x["caveat"]
            assert x["latest_value"] == ""


def test_bulk_rows_are_labelled_v1_source():
    for x in rows():
        if x["series_id"] in ("population_un_bulk_csv", "oadr_un_bulk_derived"):
            assert x["role"] == "v1 source"
            assert x["status"] == "available"


def test_no_secret_like_strings():
    text = CSV.read_text()
    assert "Bearer" not in text and "token=" not in text.lower()
