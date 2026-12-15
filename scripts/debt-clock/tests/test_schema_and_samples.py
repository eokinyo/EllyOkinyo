"""Offline tests: the schema is valid, every committed sample validates, and the
sample arithmetic matches its own inputs. No network is used."""
import copy
import json
from datetime import datetime
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((ROOT / "schema" / "debt_clock.schema.json").read_text())
INDEX_SCHEMA = json.loads((ROOT / "schema" / "debt_clock_index.schema.json").read_text())
SAMPLES = sorted(p for p in (ROOT / "samples").glob("*.json") if p.name not in ("index.json", "compare.json"))
V = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())


def load(name):
    return json.loads((ROOT / "samples" / name).read_text())


def errors(doc):
    return list(V.iter_errors(doc))


def test_schemas_are_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    jsonschema.Draft202012Validator.check_schema(INDEX_SCHEMA)
    assert SCHEMA["$schema"].endswith("2020-12/schema")


def test_eleven_country_samples_exist():
    assert len(SAMPLES) == 11
    assert {p.stem for p in SAMPLES} == {"fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"}


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_sample_validates(path):
    assert errors(json.loads(path.read_text())) == []


def test_index_validates_and_matches_files():
    idx = load("index.json")
    jsonschema.Draft202012Validator(INDEX_SCHEMA, format_checker=jsonschema.FormatChecker()).validate(idx)
    assert {c["file"] for c in idx["countries"]} == {p.name for p in SAMPLES}


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_every_gap_has_a_reason_and_inputs_resolve(path):
    doc = json.loads(path.read_text())

    def walk(node):
        if isinstance(node, dict):
            if "value" in node and node["value"] is None:
                assert node["null_reason"]["detail"]
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(doc)
    for var in doc["variables"].values():
        data = var["data"]
        if "value" in data:  # a gap
            continue
        ids = {i["id"] for i in data["inputs"]}
        assert len(ids) == len(data["inputs"])
        used = []

        def collect(node):
            if isinstance(node, dict):
                used.extend(node.get("input_ids", []))
                for v in node.values():
                    collect(v)
            elif isinstance(node, list):
                for v in node:
                    collect(v)
        collect(data)
        assert set(used) <= ids
        for i in data["inputs"]:
            assert i["source_url"].startswith("https://")
            assert i["series_code"] and i["vintage"] and i["retrieved_at"]


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_rate_equals_level_change_over_seconds(path):
    doc = json.loads(path.read_text())
    for key in ("public_debt", "private_debt"):
        data = doc["variables"][key]["data"]
        if "per_person" not in data:
            continue
        for s in (data["per_person"], data["total"]):
            if s["t1"]["value"] is None:
                assert s["rate_per_second"]["value"] is None
                continue
            a0 = datetime.fromisoformat(s["t0"]["anchor"].replace("Z", "+00:00"))
            a1 = datetime.fromisoformat(s["t1"]["anchor"].replace("Z", "+00:00"))
            expect = (s["t1"]["value"] - s["t0"]["value"]) / (a1 - a0).total_seconds()
            assert s["rate_per_second"]["value"] == pytest.approx(expect, rel=1e-12)


def test_spec_rule_last_actual_then_next_projection():
    fi = load("fi.json")["variables"]["public_debt"]["data"]["total"]
    assert fi["t0"]["status"] == "actual" and fi["t1"]["status"] == "projection"
    assert int(fi["t1"]["period"]) == int(fi["t0"]["period"]) + 1


def test_kenya_uses_gdd_fallback_and_has_pension_gap():
    ke = load("ke.json")
    assert ke["variables"]["private_debt"]["frequency"] == "annual"
    assert any(w["code"] == "annual_series" for w in ke["variables"]["private_debt"]["warnings"])
    assert ke["variables"]["pension_contributions"]["data"]["value"] is None
    assert ke["variables"]["pension_contributions"]["data"]["null_reason"]["code"] == "not_published_by_source"
    assert any(w["code"] == "central_government_only" for w in ke["variables"]["public_debt"]["warnings"])


def test_japan_stale_t1_is_flagged():
    jp = load("jp.json")["variables"]["public_debt"]
    assert any(w["code"] == "t1_before_generation" for w in jp["warnings"])


def test_private_debt_projection_is_the_documented_four_quarter_pace_only():
    """BIS countries continue at the past four quarters (Ciru's rule 3); Kenya stays static. Nothing else."""
    for p in SAMPLES:
        d = json.loads(p.read_text())["variables"]["private_debt"]["data"]
        t1 = d["total"]["t1"]
        if p.stem == "ke":
            assert t1["value"] is None and t1["null_reason"]["code"] == "no_official_projection"
            continue
        assert t1["basis"] == "trend_continuation" and t1["status"] == "projection"
        inputs = {i["id"]: i for i in d["inputs"]}
        now, before = (inputs[i] for i in t1["input_ids"])
        assert now["period"] > before["period"]
        assert t1["value"] == pytest.approx(now["value"] + (now["value"] - before["value"]), rel=1e-12)
        assert d["total"]["rate_per_second"]["basis"] == "trend_last_four_quarters"


# ---- the schema rejects what it must reject
def test_null_without_reason_is_rejected():
    doc = load("ke.json")
    doc["variables"]["pension_contributions"]["data"] = {"value": None}
    assert errors(doc)


def test_missing_provenance_field_is_rejected():
    doc = load("fi.json")
    del doc["variables"]["public_debt"]["data"]["inputs"][0]["source_url"]
    assert errors(doc)


def test_missing_retrieval_date_is_rejected():
    doc = load("fi.json")
    del doc["variables"]["public_debt"]["data"]["inputs"][0]["retrieved_at"]
    assert errors(doc)


def test_unknown_null_reason_code_is_rejected():
    doc = load("ke.json")
    doc["variables"]["pension_contributions"]["data"]["null_reason"]["code"] = "whatever"
    assert errors(doc)


def test_zero_instead_of_null_is_rejected():
    doc = load("ke.json")
    doc["variables"]["pension_contributions"]["data"] = {"value": 0}
    assert errors(doc)


def test_extra_property_is_rejected():
    doc = copy.deepcopy(load("fi.json"))
    doc["variables"]["public_debt"]["note"] = "x"
    assert errors(doc)


# compare.json is not a country file, so it is left out of SAMPLES above. It is never skipped:
# it must validate against its own schema, and the copy the site serves must be the same file.
COMPARE_SCHEMA = json.loads((ROOT / "schema" / "debt_clock_compare.schema.json").read_text())
COMPARE_V = jsonschema.Draft202012Validator(COMPARE_SCHEMA, format_checker=jsonschema.FormatChecker())


def test_compare_sample_validates_against_its_own_schema():
    jsonschema.Draft202012Validator.check_schema(COMPARE_SCHEMA)
    assert list(COMPARE_V.iter_errors(load("compare.json"))) == []


def test_compare_schema_rejects_a_broken_file():
    doc = load("compare.json")
    del doc["series"]["public_pct"]["fi"]["sources"]
    assert list(COMPARE_V.iter_errors(doc)) != []
    doc = load("compare.json")
    del doc["series"]["private_usd"]
    assert list(COMPARE_V.iter_errors(doc)) != []


def test_compare_file_served_by_the_site_is_the_sample():
    served = ROOT.parent.parent / "debt-clock" / "data" / "compare.json"
    assert served.read_bytes() == (ROOT / "samples" / "compare.json").read_bytes()
