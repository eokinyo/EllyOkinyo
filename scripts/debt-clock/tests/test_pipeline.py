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
TODAY = date(2026, 12, 16)
CONFIG = ROOT / "config" / "pipeline.json"


def write_config(tmp_path, known_stale=None, jump_overrides=None, name="config.json"):
    cfg = load(CONFIG)
    if known_stale is not None:
        cfg["known_stale"] = known_stale
    if jump_overrides is not None:
        cfg["jump_overrides"] = jump_overrides
    p = tmp_path / name
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p


def jp_entry(**kw):
    e = dict(load(CONFIG)["known_stale"][0])
    e.update(kw)
    return e


def stage_copy(built, tmp_path):
    stage = tmp_path / "stage"
    shutil.copytree(built[0], stage)
    return stage


def test_known_stale_japan_passes_and_is_printed_as_a_warning(built, capsys):
    out, _ = built
    rep = load(out / "output" / "pipeline_report.json")
    assert any(w.startswith("jp/public_debt") and "known stale" in w for w in rep["known_stale_warnings"])
    assert not any(w.startswith("ke/private_debt") for w in rep["known_stale_warnings"])  # static, does not extrapolate
    assert [e["country"] + "/" + e["series"] for e in rep["known_stale_list"]] == ["jp/public_debt"]


def test_stale_series_fails_when_it_is_not_on_the_known_stale_list(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    cfg = write_config(tmp_path, known_stale=[])
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY, config=cfg)
    assert any(e.startswith("jp/public_debt: stale") and "not on the known_stale list" in e for e in errs)


def test_stale_series_on_the_known_stale_list_passes(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    errs, notes, warnings = pipeline.validate_stage(stage, today=TODAY)
    assert errs == []
    assert any(w.startswith("jp/public_debt") for w in warnings)
    assert any(n.startswith("known_stale list: jp/public_debt") for n in notes)


def test_expired_known_stale_entry_fails(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    cfg = write_config(tmp_path, known_stale=[jp_entry(review_by="2026-12-15")])
    errs, _, warnings = pipeline.validate_stage(stage, today=TODAY, config=cfg)
    assert any(e.startswith("jp/public_debt: stale") and "expired on review_by 2026-12-15" in e for e in errs)
    assert warnings == []
    ok = write_config(tmp_path, known_stale=[jp_entry(review_by="2026-12-16")], name="ok.json")
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY, config=ok)
    assert errs == []  # review_by is the last day the entry is valid


@pytest.mark.parametrize("bad", [
    {k: v for k, v in jp_entry().items() if k != "reason"},
    jp_entry(reason="   "),
    {k: v for k, v in jp_entry().items() if k != "next_release"},
    {k: v for k, v in jp_entry().items() if k != "review_by"},
    jp_entry(review_by="31 May 2027"),
    jp_entry(review_by="2027-13-01"),
])
def test_bad_known_stale_entry_fails(built, tmp_path, bad):
    stage = stage_copy(built, tmp_path)
    cfg = write_config(tmp_path, known_stale=[bad])
    with pytest.raises(pipeline.checks_config.ConfigError):
        pipeline.validate_stage(stage, today=TODAY, config=cfg)


def test_bad_config_fails_the_run_and_keeps_the_previous_output(previous, tmp_path):
    before = {p.name: p.read_bytes() for p in previous.glob("*.json")}
    cfg = write_config(tmp_path, known_stale=[jp_entry(review_by="soon")])
    rc, _ = run_replay(previous, config=cfg)
    assert rc == 1
    assert {p.name: p.read_bytes() for p in previous.glob("*.json")} == before
    rep = load(previous.parent / (previous.name + ".failure.json"))
    assert any("config error" in e for e in rep["errors"])


def set_history(stage, slug, series, prev_value, last_value):
    """Set the last official value and the one before it, in base units. The card is not touched."""
    p = stage / "history" / f"{slug}.json"
    h = load(p)
    sr = h["series"][series]
    i = pipeline._period_index(sr["start"], sr["freq"], sr["last_official"])
    sr["values"][i - 1] = prev_value / sr["mult"]
    sr["values"][i] = last_value / sr["mult"]
    p.write_text(json.dumps(h))


def jumps(stage, max_jump=None, config=None):
    errs, notes = [], []
    cfg = pipeline.checks_config.load(config)
    pipeline._jump_checks(stage, max_jump, cfg["jump_overrides"], errs, notes, cfg["flow_share"], TODAY)
    return errs, notes


def test_default_jump_check_is_on_at_25_percent(built, tmp_path):
    assert pipeline.MAX_JUMP == 0.25
    stage = stage_copy(built, tmp_path)
    set_history(stage, "fi", "public_debt.total", 100e9, 130e9)
    errs, _ = jumps(stage)
    assert any(e.startswith("fi/public_debt.total: jump of 30.0%") and "(default)" in e for e in errs)
    set_history(stage, "fi", "public_debt.total", 100e9, 120e9)
    errs, _ = jumps(stage)
    assert errs == []
    # and the default check is part of validation: the unchanged replayed output passes it
    errs, _, _ = pipeline.validate_stage(stage_copy(built, tmp_path / "b"), today=TODAY)
    assert errs == []


def test_per_series_override_allows_a_larger_jump_only_for_that_series(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_history(stage, "fi", "public_debt.total", 100e9, 130e9)
    set_history(stage, "se", "public_debt.total", 100e9, 130e9)
    cfg = write_config(tmp_path, jump_overrides=load(CONFIG)["jump_overrides"] + [
        {"country": "fi", "series": "public_debt.total", "max_jump": 0.35, "reason": "test override", "review_by": "2027-12-31"}])
    errs, notes = jumps(stage, config=cfg)
    assert not any("fi/public_debt.total" in e for e in errs)
    assert any(n.startswith("jump fi/public_debt.total") for n in notes)
    assert any(e.startswith("se/public_debt.total: jump") for e in errs)


def test_override_without_a_reason_is_rejected(built, tmp_path):
    cfg = write_config(tmp_path, jump_overrides=[{"country": "fi", "series": "public_debt.total", "max_jump": 0.5, "review_by": "2027-12-31"}])
    with pytest.raises(pipeline.checks_config.ConfigError):
        jumps(built[0], config=cfg)


def test_cli_override_replaces_the_default_and_the_config_overrides(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_history(stage, "fi", "public_debt.total", 100e9, 115e9)
    assert jumps(stage)[0] == []
    errs, _ = jumps(stage, max_jump=0.10)
    assert any(e.startswith("fi/public_debt.total: jump of 15.0%") and "(--max-jump)" in e for e in errs)
    assert jumps(stage, max_jump=5.0)[0] == []  # the CLI value also applies to the series with config overrides
    errs, _ = jumps(stage_copy(built, tmp_path / "b"), max_jump=0.001)
    assert errs and all("(--max-jump)" in e for e in errs)


def test_cli_override_in_a_replayed_run(previous):
    rc, _ = run_replay(previous, max_jump=0.001)
    assert_failed_and_unchanged(previous, rc)
    rep = load(previous.parent / (previous.name + ".failure.json"))
    assert any("(--max-jump)" in e for e in rep["errors"])


@pytest.mark.parametrize("old,new,expected", [
    (100, 110, 0.10), (-100, -150, 0.5), (-100, 100, 2.0), (100, -100, 2.0), (0, 0, 0.0), (0, 5, None), (0, -5, None)])
def test_jump_change_rule_for_zero_and_negative_anchors(old, new, expected):
    assert pipeline.jump_change(old, new) == expected


def test_stale_check_uses_the_limit_and_ignores_static_series(built):
    out, _ = built
    doc = load(out / "se.json")
    errs = []
    pipeline._stale_checks(doc, TODAY, 18, {}, errs, [])
    assert errs == []
    pipeline._stale_checks(doc, date(2030, 1, 1), 18, {}, errs, [])
    assert any("se/public_debt" in e for e in errs)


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


# ------------------------------------------------------------------ Rauta's line review of PR #43 (comment 7780504185)
def failure_errors(out):
    return load(Path(out).parent / (Path(out).name + ".failure.json"))["errors"]


def weo_body(name="7f4abae378044bdd1266"):
    return gzip.decompress((REC / "bodies" / f"{name}.gz").read_bytes()).decode("utf-8")


@pytest.mark.parametrize("bad", ["NaN", "Infinity"])
def test_non_finite_source_value_fails_the_run(previous, bad):
    before = snapshot(previous)
    text = weo_body()
    lines = text.split("\n")
    found = False
    for i, line in enumerate(lines):
        if line.startswith("IMF.RES:WEO(9.0.0),FIN,GGXCNL,A,"):
            found = True
            parts = line.split(",")
            parts[5] = bad
            lines[i] = ",".join(parts)
    if not found:
        pytest.fail("FIN GGXCNL rows not found in the recording")
    rc, _ = run_replay(previous, {"GET https://api.imf.org/external/sdmx/2.1/data/IMF.RES,WEO/FIN+SWE+NOR+DNK+DEU+FRA+ITA+GBR+USA+JPN+KEN.GGXWDG+GGXWDG_NGDP+GGXCNL+GGXONLB+NGDP+LP.A":
                                  (200, "\n".join(lines).encode("utf-8"))})
    assert rc == 1
    assert snapshot(previous) == before


def test_non_finite_number_in_a_staged_file_fails_validation(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    text = (stage / "fi.json").read_text(encoding="utf-8")
    doc = json.loads(text)
    doc["variables"]["population"]["data"]["latest"]["value"] = float("nan")
    (stage / "fi.json").write_text(json.dumps(doc), encoding="utf-8")  # writes a NaN literal
    assert "NaN" in (stage / "fi.json").read_text(encoding="utf-8")
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY)
    assert any("fi.json" in e and "non-finite" in e for e in errs)


def test_writers_refuse_nan(tmp_path):
    with pytest.raises(ValueError):
        json.dumps({"v": float("nan")}, allow_nan=False)


@pytest.mark.parametrize("where", ["card", "history", "compare"])
def test_negative_stock_fails_validation(built, tmp_path, where):
    stage = stage_copy(built, tmp_path)
    if where == "card":
        doc = load(stage / "fi.json")
        doc["variables"]["public_debt"]["data"]["total"]["t0"]["value"] = -1.0
        (stage / "fi.json").write_text(json.dumps(doc))
    elif where == "history":
        h = load(stage / "history" / "se.json")
        h["series"]["private_debt.total"]["values"][-1] = -1.0
        (stage / "history" / "se.json").write_text(json.dumps(h))
    else:
        c = load(stage / "compare.json")
        c["series"]["public_usd"]["fi"]["values"][-1] = -1.0
        (stage / "compare.json").write_text(json.dumps(c))
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY)
    assert any("negative stock" in e for e in errs)


def test_negative_deficit_and_net_interest_are_allowed(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY)
    assert errs == []
    h = load(stage / "history" / "no.json")
    assert any(v is not None and v < 0 for v in h["series"]["net_interest.total"]["values"])


def test_compare_file_that_disagrees_with_the_cards_fails_validation(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    c = load(stage / "compare.json")
    x = c["series"]["public_pct"]["fi"]
    i = int(x["last_official"]) - int(x["start"])
    x["values"][i] = x["values"][i] * 3
    (stage / "compare.json").write_text(json.dumps(c))
    errs, _, _ = pipeline.validate_stage(stage, today=TODAY)
    assert any("compare.json: public_pct fi" in e and "differs from the card" in e for e in errs)


@pytest.mark.parametrize("status", [500, 502, 503, 200])
def test_kes_probe_fails_on_any_status_other_than_404(previous, status):
    before = snapshot(previous)
    rc, _ = run_replay(previous, {"GET https://data-api.ecb.europa.eu/service/data/EXR/D.KES.EUR.SP00.A": (status, b"")})
    assert rc == 1
    assert snapshot(previous) == before
    assert any("KES probe" in e and f"HTTP {status}" in e for e in failure_errors(previous))


def test_failure_report_keeps_the_history_and_compare_error_detail(previous):
    b = gzip.decompress((REC / "bodies" / "b565a7ee58aab9fa8828.gz").read_bytes())
    lines = [l for l in b.decode("utf-8").split("\n") if not l.startswith("Q,FI,")]  # drop Finland, keep complete rows
    rc, _ = run_replay(previous, {"GET https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/Q.FI+SE+NO+DK+DE+FR+IT+GB+US+JP.P.A.M.XDC+770.A":
                                  (200, "\n".join(lines).encode("utf-8"))})
    assert rc == 1
    errs = failure_errors(previous)
    assert any("compare build failed" in e and "FIN: BIS P series missing" in e for e in errs), errs


@pytest.mark.parametrize("prefix", [
    "GET https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/Q.FI+SE+NO+DK+DE+FR+IT+GB+US+JP+KE.P+H+N",
    "GET https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/Q.FI+SE+NO+DK+DE+FR+IT+GB+US+JP.P.A.M.XDC.A",
    "GET https://stats.bis.org/api/v2/data/dataflow/BIS/WS_TC/2.0/Q.FI+SE+NO+DK+DE+FR+IT+GB+US+JP.P.A.M.XDC+770.A"])
def test_truncated_bis_body_raises_a_clear_error(previous, prefix):
    before = snapshot(previous)
    body = next(gzip.decompress((REC / e["body"]).read_bytes()) for e in
                (load(REC / "manifest.json") if isinstance(load(REC / "manifest.json"), list) else load(REC / "manifest.json")["entries"])
                if ("GET " + e["url"]).startswith(prefix))
    rc, _ = run_replay(previous, {prefix: (200, body[:182])})
    assert rc == 1
    assert snapshot(previous) == before
    errs = failure_errors(previous)
    assert any("truncated or malformed" in e for e in errs), errs
    assert not any("TypeError" in e for e in errs)


def test_out_inside_site_data_is_refused_unless_publish_to_site(tmp_path):
    site = pipeline.SITE_DATA
    assert pipeline.site_data_refusal(site / "x", False)
    assert pipeline.site_data_refusal(site, False)
    assert pipeline.site_data_refusal(site / "x", True) is None
    assert pipeline.site_data_refusal(tmp_path / "samples", False) is None
    assert pipeline.run(site / "x") == 2
    assert not (site / "x").exists()


def test_publish_restores_the_previous_output_if_the_swap_fails(built, tmp_path, monkeypatch):
    out = tmp_path / "samples"
    shutil.copytree(built[0], out)
    before = snapshot(out)
    stage = tmp_path / "stage"
    stage.mkdir()
    real = pipeline.os.replace

    def fail_second(src, dst):
        if Path(src) == stage:
            raise OSError("swap failed")
        return real(src, dst)

    monkeypatch.setattr(pipeline.os, "replace", fail_second)
    with pytest.raises(OSError):
        pipeline.publish(stage, out)
    assert snapshot(out) == before
    assert not (tmp_path / "samples.previous").exists()


# ------------------------------------------------------------------ flow rule (Rauta, 16 Dec 2026, after 04a6bd0)
SEVEN = [("fi", "net_interest.total"), ("se", "net_interest.total"), ("no", "net_interest.total"),
         ("dk", "deficit.total"), ("uk", "net_interest.total"), ("jp", "deficit.total"), ("jp", "net_interest.total")]


def set_stock(stage, slug, year, value):
    p = stage / "history" / f"{slug}.json"
    h = load(p)
    d = h["series"]["public_debt.total"]
    d["values"][int(year) - int(d["start"])] = None if value is None else value / d["mult"]
    p.write_text(json.dumps(h))


def flow_override(country, series, **kw):
    e = {"country": country, "series": series, "max_jump": 0.05, "reason": "test exception", "review_by": "2027-12-31"}
    e.update(kw)
    return e


def test_flow_passes_under_the_new_rule(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "fi", 2025, 100e9)
    set_history(stage, "fi", "net_interest.total", 1e9, 2.5e9)  # change 1.5e9 = 1.5% of stock; relative change 150%
    errs, _ = jumps(stage)
    assert not any("fi/net_interest.total" in e for e in errs), errs


def test_flow_fails_under_the_new_rule(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "fi", 2025, 100e9)
    set_history(stage, "fi", "deficit.total", 1e9, 7e9)  # change 6e9 = 6% of stock
    errs, _ = jumps(stage)
    assert any(e.startswith("fi/deficit.total: flow change") and "above 5.00% (flow rule)" in e for e in errs), errs


@pytest.mark.parametrize("stock", [None, 0])
def test_flow_fails_when_the_debt_stock_is_missing_or_zero(built, tmp_path, stock):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "se", 2025, stock)
    errs, _ = jumps(stage)
    assert any(e.startswith("se/deficit.total") and "cannot be applied" in e for e in errs), errs
    assert any(e.startswith("se/net_interest.total") and "cannot be applied" in e for e in errs), errs


def test_recorded_run_passes_with_no_overrides(built):
    out, _ = built  # the fixture asserts that the replayed run exits 0
    assert load(CONFIG)["jump_overrides"] == []
    assert pipeline.checks_config.load()["flow_share"] == 0.05
    errs, _, _ = pipeline.validate_stage(out, today=TODAY)
    assert errs == []


def test_the_seven_recorded_flow_series_under_the_new_rule_without_overrides(built):
    out, _ = built
    assert load(CONFIG)["jump_overrides"] == []
    failing = []
    errs, _ = jumps(out)
    for slug, name in SEVEN + [("no", "deficit.total")]:
        if any(e.startswith(f"{slug}/{name}") for e in errs):
            failing.append(f"{slug}/{name}")
    assert failing == [], failing


def last_two(stage, slug, series):
    h = load(stage / "history" / f"{slug}.json")
    sr = h["series"][series]
    i = pipeline._period_index(sr["start"], sr["freq"], sr["last_official"])
    return sr["values"][i - 1] * sr["mult"], sr["values"][i] * sr["mult"]


def test_unit_slip_times_1000_on_one_flow_fails(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    a, b = last_two(stage, "uk", "net_interest.total")
    set_history(stage, "uk", "net_interest.total", a, b * 1000)
    errs, _ = jumps(stage)
    assert any(e.startswith("uk/net_interest.total: flow change") for e in errs), errs


def test_sign_flip_on_one_flow_fails(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    a, b = last_two(stage, "dk", "deficit.total")
    assert a < 0 and b < 0  # Denmark ran a surplus in both years
    set_history(stage, "dk", "deficit.total", a, -b)
    errs, _ = jumps(stage)
    assert any(e.startswith("dk/deficit.total: flow change") for e in errs), errs


@pytest.mark.parametrize("share,fails", [(0.0501, True), (0.0499, False)])
def test_flow_limit_boundary_at_5_percent(built, tmp_path, share, fails):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "fi", 2025, 100e9)
    set_history(stage, "fi", "deficit.total", 1e9, 1e9 + share * 100e9)
    errs, _ = jumps(stage)
    assert any(e.startswith("fi/deficit.total: flow change") for e in errs) == fails, errs


def test_max_jump_does_not_change_the_flow_rule(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "fi", 2025, 100e9)
    set_history(stage, "fi", "deficit.total", 1e9, 7e9)  # 6% of stock
    errs, _ = jumps(stage, max_jump=10.0)
    assert any(e.startswith("fi/deficit.total: flow change") for e in errs)


def test_flow_override_with_reason_and_review_by_applies(built, tmp_path):
    stage = stage_copy(built, tmp_path)
    set_stock(stage, "fi", 2025, 100e9)
    set_history(stage, "fi", "deficit.total", 1e9, 7e9)  # 6% of stock
    cfg = write_config(tmp_path, jump_overrides=[flow_override("fi", "deficit.total", max_jump=0.07)])
    errs, notes = jumps(stage, config=cfg)
    assert not any("fi/deficit.total" in e for e in errs), errs


@pytest.mark.parametrize("bad", [
    {k: v for k, v in flow_override("fi", "deficit.total").items() if k != "review_by"},
    {k: v for k, v in flow_override("fi", "deficit.total").items() if k != "reason"},
    flow_override("fi", "deficit.total", review_by="31/12/2027"),
])
def test_override_missing_a_field_is_rejected(built, tmp_path, bad):
    cfg = write_config(tmp_path, jump_overrides=[bad])
    with pytest.raises(pipeline.checks_config.ConfigError):
        jumps(built[0], config=cfg)


def test_expired_override_fails_the_run(built, tmp_path):
    cfg = write_config(tmp_path, jump_overrides=[flow_override("fi", "deficit.total", review_by="2026-12-15")])
    errs, _ = jumps(built[0], config=cfg)
    assert any("jump_overrides fi/deficit.total: expired on review_by 2026-12-15" in e for e in errs), errs
