"""Step 2 (#144): fetch, validate and write, tested on recorded sample responses. No network.

The recordings in tests/fixtures/recorded are live official responses saved on 16 Dec 2026.
Replay serves them; any request that was not recorded raises, so a test cannot reach the network.
"""
import gzip
import json
import shutil
from datetime import date
from pathlib import Path

import pytest
import requests

from debt_clock import pipeline
from debt_clock.recordings import RecordingError, Replay

ROOT = Path(__file__).resolve().parent.parent
REC = ROOT / "tests" / "fixtures" / "recorded"
SLUGS = ["fi", "se", "no", "dk", "de", "fr", "it", "uk", "us", "jp", "ke"]


def run_replay(out, overrides=None, **kw):
    with Replay(REC, overrides) as rp:
        rc = pipeline.run(out, **kw)
    return rc, rp


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("built") / "samples"
    rc, rp = run_replay(out)
    assert rc == 0
    return out, rp


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def strip(n):
    if isinstance(n, dict):
        return {k: strip(v) for k, v in n.items() if k not in ("generated_at", "retrieved_at")}
    if isinstance(n, list):
        return [strip(v) for v in n]
    return n


def drop_vintage(n):
    if isinstance(n, dict):
        return {k: drop_vintage(v) for k, v in n.items() if k != "vintage"}
    if isinstance(n, list):
        return [drop_vintage(v) for v in n]
    return n


# ------------------------------------------------------------------ the good run
def test_recorded_responses_exist_and_cover_every_source():
    man = load(REC / "manifest.json")
    urls = " ".join(e["url"] for e in man["entries"])
    for host in ("api.imf.org", "stats.bis.org", "ec.europa.eu/eurostat", "sdmx.oecd.org", "data-api.ecb.europa.eu",
                 "population.un.org/wpp", "tilastot.etk.fi", "api.worldbank.org"):
        assert host in urls, host
    assert any(e["status"] == 404 and "KES" in e["url"] for e in man["entries"])  # Kenya has no ECB rate
    assert all((REC / e["body"]).exists() for e in man["entries"])


def test_pipeline_writes_every_file_from_the_recordings(built):
    out, rp = built
    for s in SLUGS:
        assert (out / f"{s}.json").exists()
        assert (out / "history" / f"{s}.json").exists()
    assert (out / "index.json").exists() and (out / "compare.json").exists()
    assert (out / "output" / "source_check.csv").exists()
    assert (out / "output" / "pipeline_report.json").exists()
    assert len(rp.calls) > 20


def test_output_passes_its_own_validation(built):
    out, _ = built
    errs, _, _ = pipeline.validate_stage(out, today=date(2026, 12, 16))
    assert errs == []


def test_replayed_output_matches_the_committed_samples_apart_from_dates_and_fx(built):
    """Same recorded sources give the same figures as the committed samples, except the ECB rates,
    which carry the recording date."""
    out, _ = built
    for s in SLUGS:
        a, b = strip(load(ROOT / "samples" / f"{s}.json")), strip(load(out / f"{s}.json"))
        a.pop("fx"), b.pop("fx")  # the ECB rates and the Kenya 404 note carry the retrieval date
        a, b = drop_vintage(a), drop_vintage(b)  # the GDD vintage text carries the retrieval date
        assert a == b, s
    assert strip(load(ROOT / "samples" / "compare.json")) == strip(load(out / "compare.json"))


def test_replay_is_deterministic(built, tmp_path):
    out, _ = built
    rc, _ = run_replay(tmp_path / "again")
    assert rc == 0
    for s in SLUGS:
        assert strip(load(out / f"{s}.json")) == strip(load(tmp_path / "again" / f"{s}.json"))


def test_unrecorded_request_cannot_reach_the_network():
    with Replay(REC):
        with pytest.raises(RecordingError):
            requests.get("https://example.invalid/not-recorded")


def test_replayed_conditional_get_answers_304_when_the_validator_matches(built):
    man = load(REC / "manifest.json")
    e = next(x for x in man["entries"] if "WPP2024_Demographic" in x["url"])
    assert e["etag"]
    with Replay(REC):
        r = requests.get(e["url"], headers={"If-None-Match": e["etag"]})
        assert r.status_code == 304
        assert requests.get(e["url"]).status_code == 200


def test_kenya_is_national_currency_only_in_the_replayed_output(built):
    out, _ = built
    fx = load(out / "ke.json")["fx"]
    assert fx["options"] == ["national"]
    assert fx["to_eur"]["null_reason"]["code"] == "no_reference_rate"


# ------------------------------------------------------------------ failures leave the old output
def snapshot(d):
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(Path(d).rglob("*")) if p.is_file()}


@pytest.fixture
def previous(built, tmp_path):
    out = tmp_path / "samples"
    shutil.copytree(built[0], out)
    return out


def assert_failed_and_unchanged(previous, rc):
    assert rc == 1
    report = previous.parent / "samples.failure.json"
    assert report.exists() and load(report)["errors"]


def test_network_error_fails_the_run_and_keeps_the_previous_output(previous):
    before = snapshot(previous)
    rc, _ = run_replay(previous, {"GET https://api.imf.org/": requests.ConnectionError("down")})
    assert_failed_and_unchanged(previous, rc)
    assert snapshot(previous) == before


@pytest.mark.parametrize("status", [404, 500, 503])
def test_http_error_fails_the_run_and_keeps_the_previous_output(previous, status):
    before = snapshot(previous)
    rc, _ = run_replay(previous, {"GET https://stats.bis.org/": (status, b"")})
    assert_failed_and_unchanged(previous, rc)
    assert snapshot(previous) == before


def test_empty_core_source_fails_the_run(previous):
    before = snapshot(previous)
    rc, _ = run_replay(previous, {"GET https://sdmx.oecd.org/public/rest/data/OECD.ELS.SPD": (200, b"")})
    assert rc == 1
    assert snapshot(previous) == before


def test_unrecorded_source_fails_the_run_instead_of_going_live(previous):
    before = snapshot(previous)
    with Replay(REC) as rp:
        rp.map = {k: v for k, v in rp.map.items() if "eurostat" not in k}
        rc = pipeline.run(previous)
    assert rc == 1
    assert snapshot(previous) == before


def test_schema_break_fails_validation_and_nothing_is_written(built, tmp_path):
    stage = tmp_path / "stage"
    shutil.copytree(built[0], stage)
    doc = load(stage / "fi.json")
    del doc["fx"]
    (stage / "fi.json").write_text(json.dumps(doc))
    errs, _, _ = pipeline.validate_stage(stage, today=date(2026, 12, 16))
    assert any("fi.json: schema" in e for e in errs)


def test_missing_file_and_broken_json_are_reported(built, tmp_path):
    stage = tmp_path / "stage"
    shutil.copytree(built[0], stage)
    (stage / "de.json").unlink()
    (stage / "se.json").write_text("{not json")
    errs, _, _ = pipeline.validate_stage(stage, today=date(2026, 12, 16))
    assert any("de.json: file missing" in e for e in errs)
    assert any("se.json: not valid JSON" in e for e in errs)


def test_history_gate_catches_a_last_point_that_differs_from_the_card(built, tmp_path):
    stage = tmp_path / "stage"
    shutil.copytree(built[0], stage)
    h = load(stage / "history" / "fi.json")
    key = next(iter(h["series"]))
    vals = h["series"][key]["values"]
    idx = max(i for i, v in enumerate(vals) if v is not None)
    vals[idx] = vals[idx] * 1.5 + 1
    (stage / "history" / "fi.json").write_text(json.dumps(h))
    errs, _, _ = pipeline.validate_stage(stage, today=date(2026, 12, 16))
    assert any("history/fi.json" in e for e in errs)


# ------------------------------------------------------------------ stale and jump checks
def test_stale_japan_is_a_warning_not_a_failure(built):
    out, _ = built
    rep = load(out / "output" / "pipeline_report.json")
    assert any(w.startswith("jp/public_debt") for w in rep["stale_warnings"])
    assert not any(w.startswith("ke/private_debt") for w in rep["stale_warnings"])  # static, does not extrapolate


def test_stale_check_uses_the_limit_and_ignores_static_series(built):
    out, _ = built
    doc = load(out / "se.json")
    notes = []
    pipeline._stale_checks(doc, date(2026, 12, 16), 18, [], notes)
    assert notes == []
    pipeline._stale_checks(doc, date(2030, 1, 1), 18, [], notes)
    assert any("se/public_debt" in n for n in notes)


def test_jump_check_runs_only_with_a_tolerance_and_catches_a_large_change(built, tmp_path):
    out, _ = built
    prev = tmp_path / "prev"
    shutil.copytree(out, prev)
    doc = load(prev / "fi.json")
    doc["variables"]["public_debt"]["data"]["total"]["t0"]["value"] *= 2
    (prev / "fi.json").write_text(json.dumps(doc))
    errs, notes = [], []
    pipeline._jump_checks(out, prev, None, errs, notes)
    assert errs == [] and any("no tolerance" in n for n in notes)
    pipeline._jump_checks(out, prev, 0.10, errs, notes)
    assert any("fi/public_debt: jump" in e for e in errs)
    errs2 = []
    pipeline._jump_checks(out, out, 0.10, errs2, [])
    assert errs2 == []


# ------------------------------------------------------------------ fixtures carry no secrets
def test_fixtures_hold_no_secrets_or_request_headers():
    man_text = (REC / "manifest.json").read_text()
    assert "Authorization" not in man_text and "Bearer" not in man_text and "request_headers" not in man_text
    for p in (REC / "bodies").glob("*.gz"):
        body = gzip.decompress(p.read_bytes())
        assert b"Bearer " not in body
    tok = __import__("os").environ.get("UN_DATA_PORTAL_TOKEN")
    if tok:
        assert tok not in man_text
        for p in (REC / "bodies").glob("*.gz"):
            assert tok.encode() not in gzip.decompress(p.read_bytes())


def test_recording_never_stores_request_headers(tmp_path):
    from debt_clock.recordings import Recorder
    r = Recorder(tmp_path / "rec")
    resp = requests.Response()
    resp.status_code = 200
    resp._content = b"hello"
    r.dir = tmp_path / "rec"
    (r.dir / "bodies").mkdir(parents=True)
    r._save("GET", "https://example.invalid/x", None, resp)
    assert all("headers" not in e and "Authorization" not in json.dumps(e) for e in r.entries)
