"""Step 2 of team-ops #144: fetch, validate and write, in one run that fails loudly.

    python -m debt_clock.pipeline [--out DIR] [--record DIR] [--previous DIR]
                                  [--max-jump FRACTION] [--stale-months N]

Stages
  fetch     every official source the country files, the history files and the
            comparison file need (source_check.run_check and the history and
            compare fetchers). Any source error raises.
  build     the 11 country files and index.json (schema 1.1.0), the 11 history
            files and compare.json (schema 1.2.0), all in a staging directory.
  validate  JSON Schema (draft 2020-12) for every file; every gap carries a
            reason; the history and compare consistency gates; stale series;
            jump checks between consecutive official anchors.
  write     only if every check passed, the staged files replace the output
            directory in one step. If anything fails, nothing in the output
            directory changes, a failure report is written beside it, and the
            exit code is 1.

Nothing is imputed or filled: a missing value stays an explicit gap.
The UN Data Portal token, if configured, is read from the environment only.
"""
import argparse
import json
import math
import os
import shutil
import sys
import contextlib
import io
import tempfile
import traceback
from datetime import date, datetime, timezone
from pathlib import Path

import jsonschema

from . import checks_config, compare, history, sample, sources
from .countries import COUNTRIES
from .source_check import build_rows, run_check, write_outputs

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "schema"
DEFAULT_OUT = ROOT / "samples"
STALE_MONTHS = 18  # Ciru's spec, method 9: design parameter
MAX_JUMP = 0.25    # Rauta, team-ops #144 (16 Dec 2026): on by default, 25% between consecutive official anchors

SLUGS = [c[3] for c in COUNTRIES]


class PipelineError(RuntimeError):
    pass


def _schema(name):
    return jsonschema.Draft202012Validator(json.loads((SCHEMA_DIR / name).read_text()),
                                           format_checker=jsonschema.FormatChecker())


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ build
def build_stage(stage):
    """Fetch everything and write all output files into `stage`. Raises on any source error."""
    data = run_check()
    rows = build_rows(data)
    (stage / "output").mkdir(parents=True, exist_ok=True)
    write_outputs(rows, stage / "output")
    docs, index = sample.build_all(data)
    sample.write_samples(docs, index, stage)

    old = (history.SAMPLES, history.OUT, compare.SAMPLES, compare.OUT)
    history.SAMPLES, history.OUT = stage, stage / "history"
    compare.SAMPLES, compare.OUT = stage, stage / "compare.json"
    try:
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = history.main([])
        if rc != 0:
            raise PipelineError("history build failed: " + _detail(buf.getvalue()))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = compare.main([])
        if rc != 0:
            raise PipelineError("compare build failed: " + _detail(buf.getvalue()))
    finally:
        history.SAMPLES, history.OUT, compare.SAMPLES, compare.OUT = old
    reject_nonfinite_literals(stage)
    return rows


def _detail(text):
    return " | ".join(line.strip() for line in text.splitlines() if line.strip()) or "no detail"


def _nonfinite_constant(name):
    raise ValueError(f"non-finite number {name}")


def reject_nonfinite_literals(stage):
    """Fail if any staged JSON file holds a NaN, Infinity or -Infinity literal."""
    for p in sorted(Path(stage).rglob("*.json")):
        try:
            json.loads(p.read_text(encoding="utf-8"), parse_constant=_nonfinite_constant)
        except ValueError as exc:
            if "non-finite" in str(exc):
                raise PipelineError(f"{p.relative_to(stage)}: {exc}")



NONNEGATIVE_HISTORY = ("public_debt", "private_debt", "population")


def _finite_checks(node, where, errs):
    if isinstance(node, float) and not math.isfinite(node):
        errs.append(f"{where}: non-finite number {node}")
    elif isinstance(node, dict):
        for k, v in node.items():
            _finite_checks(v, f"{where}/{k}", errs)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _finite_checks(v, f"{where}[{i}]", errs)


def _neg(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0


def _negative_stock_checks(stage, errs):
    """Public debt, private debt, population and the debt percentages must be >= 0.
    Deficit and net interest are flows and may be negative."""
    def walk(node, where):
        if isinstance(node, dict):
            if _neg(node.get("value")):
                errs.append(f"{where}: negative stock or population value {node['value']}")
            for k, v in node.items():
                if k != "rate_per_second":  # a rate of change may be negative when the stock falls
                    walk(v, f"{where}/{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{where}[{i}]")

    for slug in SLUGS:
        p = stage / f"{slug}.json"
        if p.exists():
            try:
                doc = _load(p)
            except ValueError:
                doc = None
            if isinstance(doc, dict):
                for name in ("public_debt", "private_debt", "public_debt_pct_gdp", "private_debt_pct_gdp", "population"):
                    if name in doc.get("variables", {}):
                        walk(doc["variables"][name], f"{slug}.json/{name}")
        p = stage / "history" / f"{slug}.json"
        if p.exists():
            try:
                h = _load(p)
            except ValueError:
                h = None
            if isinstance(h, dict):
                for name, sr in h.get("series", {}).items():
                    if name.startswith(NONNEGATIVE_HISTORY) or "pct_gdp" in name and "debt" in name:
                        for i, v in enumerate(sr.get("values", [])):
                            if _neg(v):
                                errs.append(f"history/{slug}.json/{name}[{i}]: negative stock value {v}")
    p = stage / "compare.json"
    if p.exists():
        try:
            c = _load(p)
        except ValueError:
            c = None
        if isinstance(c, dict):
            for name, ser in c.get("series", {}).items():
                if name.startswith(("public", "private")):
                    for slug, x in ser.items():
                        for i, v in enumerate((x or {}).get("values", [])):
                            if _neg(v):
                                errs.append(f"compare.json/{name}/{slug}[{i}]: negative stock value {v}")


def _compare_gate(stage, errs):
    """Mirror of Compare.validate in debt-clock/compare.js: the compare file must list every card's
    country, every series must be present and end on a value, sources must be dated https URLs, and
    the public % of GDP line must pass through each card's official figure."""
    p = stage / "compare.json"
    if not p.exists():
        return
    try:
        d = _load(p)
    except ValueError:
        return
    if not isinstance(d, dict):
        return
    cards = {}
    for slug in SLUGS:
        cp = stage / f"{slug}.json"
        if cp.exists():
            try:
                cards[slug] = _load(cp)
            except ValueError:
                pass
    slugs = [c.get("slug") for c in d.get("countries", []) if isinstance(c, dict)]
    for sname in cards:
        if sname not in slugs:
            errs.append(f"compare.json: {sname}: missing from countries")
    for k in ("public", "private"):
        for m in ("pct", "usd"):
            ser = d.get("series", {}).get(f"{k}_{m}") or {}
            for sname in slugs:
                x = ser.get(sname)
                vals = (x or {}).get("values") or []
                if not x or not vals or vals[-1] is None:
                    errs.append(f"compare.json: {k}_{m} {sname}: missing or empty")
                    continue
                srcs = x.get("sources") or []
                if not srcs:
                    errs.append(f"compare.json: {k}_{m} {sname}: no source")
                for sid in srcs:
                    so = (d.get("sources") or {}).get(sid)
                    if not so or not str(so.get("url", "")).startswith("https:") or not so.get("retrieved_at"):
                        errs.append(f"compare.json: {k}_{m} {sname}: source {sid} missing, undated or without a URL")
    for sname, card in cards.items():
        x = (d.get("series") or {}).get("public_pct", {}).get(sname)
        if not x:
            continue
        try:
            t0 = card["variables"]["public_debt_pct_gdp"]["data"]["series"]["t0"]
            i = int(x["last_official"]) - int(x["start"])
            v = x["values"][i] if 0 <= i < len(x["values"]) else None
        except (KeyError, TypeError, ValueError):
            errs.append(f"compare.json: public_pct {sname}: cannot compare with the card")
            continue
        if str(x["last_official"]) != str(t0["period"]) or v is None or t0.get("value") is None or abs(v - t0["value"]) > 0.0006:
            errs.append(f"compare.json: public_pct {sname}: {x['last_official']} {v} differs from the card {t0['period']} {t0.get('value')}")


# ------------------------------------------------------------------ validate
def _gaps_have_reasons(node, where, errs):
    if isinstance(node, dict):
        if "value" in node and node["value"] is None and not (node.get("null_reason") or {}).get("detail"):
            errs.append(f"{where}: null without a reason")
        for k, v in node.items():
            _gaps_have_reasons(v, f"{where}/{k}", errs)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _gaps_have_reasons(v, f"{where}[{i}]", errs)


def _months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)


def _stale_checks(doc, today, stale_months, known_stale, errs, warnings):
    """A stock that ticks (has a rate) whose last official anchor is older than the stale limit fails the run,
    unless the series is on the known_stale list with a review_by date that has not passed.

    A static figure (no rate: Kenya private debt, Norway public debt) does not extrapolate, so it is not stale.
    """
    slug = doc["country"]["slug"]
    for name in ("public_debt", "private_debt"):
        d = doc["variables"][name]["data"]
        if "total" not in d:
            continue
        t0 = d["total"]["t0"]
        if t0.get("status") != "actual":
            continue
        if d["total"]["rate_per_second"].get("value") is None:
            continue  # a static figure is shown as of its date and does not extrapolate
        anchor = date.fromisoformat(t0["anchor"][:10])
        if _months_between(anchor, today) < stale_months:
            continue
        msg = f"{slug}/{name}: stale, last official anchor {anchor} is {stale_months} months or more before {today}"
        entry = known_stale.get((slug, name))
        if entry is None:
            errs.append(msg + "; not on the known_stale list")
        elif date.fromisoformat(entry["review_by"]) < today:
            errs.append(msg + f"; known_stale entry expired on review_by {entry['review_by']}")
        else:
            warnings.append(msg + f"; known stale, review by {entry['review_by']}; next release: {entry['next_release']}")


def _period_label(start, freq, i):
    if freq == "A":
        return str(int(start) + i)
    y0, q0 = start.split("-Q")
    n = int(y0) * 4 + int(q0) - 1 + i
    return f"{n // 4}-Q{n % 4 + 1}"


def _period_index(start, freq, p):
    if freq == "A":
        return int(p) - int(start)
    y, q = p.split("-Q")
    y0, q0 = start.split("-Q")
    return (int(y) * 4 + int(q)) - (int(y0) * 4 + int(q0))


def jump_change(old, new):
    """Relative change between two consecutive official anchors, or None when old is 0 and new is not.

    Rule for zero and negative anchors: the relative change is |new - old| / |old|, so the sign of the
    anchors does not matter and a change is judged by its size relative to the previous anchor's size.
    If the previous anchor is 0, the relative change is undefined: equal anchors (0 to 0) pass, and any
    other new value fails.
    """
    if old == 0:
        return 0.0 if new == 0 else None
    return abs(new - old) / abs(old)


FLOW_SERIES = ("deficit.total", "net_interest.total")


def _override_for(key, overrides, today, errs):
    """The override for key, or None. An override whose review_by has passed fails the run."""
    e = overrides.get(key)
    if e is None:
        return None
    if date.fromisoformat(e["review_by"]) < today:
        errs.append(f"jump_overrides {key}: expired on review_by {e['review_by']}")
        return None
    return e


def _stock_at(h, year):
    d = h["series"].get("public_debt.total")
    if d is None or d.get("freq") != "A":
        return None
    i = int(year) - int(d["start"])
    if i < 0 or i >= len(d["values"]) or d["values"][i] is None:
        return None
    return d["values"][i] * d["mult"]


def _jump_checks(stage, max_jump, overrides, errs, notes, flow_share=None, today=None):
    """Compare the last official anchor of every history series with the official anchor before it.

    Stocks keep the relative rule: |new - old| / |old| must not exceed 25%.
    Flows (deficit.total, net_interest.total) use the flow rule: |new - old| must not exceed
    flow_max_jump_share_of_stock (default 0.05) times the same country's public debt stock in the
    latest anchor year of the flow. A missing or zero debt stock fails the run.

    --max-jump replaces the 25% relative tolerance of the stock series only. It does not change the
    flow rule, whose limit is a share of the debt stock, not a relative change.
    A per-series override replaces the limit of that series (relative for a stock, share of stock
    for a flow) and must have a review_by date that has not passed.
    """
    flow_share = checks_config.FLOW_SHARE if flow_share is None else flow_share
    today = today or datetime.now(timezone.utc).date()
    for key in overrides:
        _override_for(key, overrides, today, errs)
    for slug in SLUGS:
        path = stage / "history" / f"{slug}.json"
        if not path.exists():
            continue
        h = _load(path)
        for name, sr in h["series"].items():
            vals, mult = sr["values"], sr["mult"]
            i = _period_index(sr["start"], sr["freq"], sr["last_official"])
            if i >= len(vals) or i < 1 or vals[i] is None:
                continue
            j = i - 1
            while j >= 0 and vals[j] is None:
                j -= 1
            if j < 0:
                continue
            key = f"{slug}/{name}"
            a, b = vals[j] * mult, vals[i] * mult
            la = _period_label(sr["start"], sr["freq"], j)
            lb = _period_label(sr["start"], sr["freq"], i)
            ov = overrides.get(key)
            ov_ok = ov is not None and date.fromisoformat(ov["review_by"]) >= today
            if name in FLOW_SERIES:
                year = lb[:4]
                stock = _stock_at(h, year)
                if stock is None or stock == 0:
                    errs.append(f"{key}: public debt stock for {year} is {'missing' if stock is None else '0'}; "
                                "the flow jump check cannot be applied")
                    continue
                share = abs(b - a) / stock
                if ov_ok:
                    tol, src = ov["max_jump"], "config override"
                else:
                    tol, src = flow_share, "flow rule"
                if share > tol:
                    errs.append(f"{key}: flow change of {abs(b - a):.6g} from {a:.6g} ({la}) to {b:.6g} ({lb}) is "
                                f"{share:.2%} of the public debt stock {stock:.6g} ({year}), above {tol:.2%} ({src})")
                elif src == "config override":
                    notes.append(f"jump {key}: {share:.2%} of stock within the config override {tol:.2%} ({ov['reason']})")
                continue
            if max_jump is not None:
                tol, src = max_jump, "--max-jump"
            elif ov_ok:
                tol, src = ov["max_jump"], "config override"
            else:
                tol, src = MAX_JUMP, "default"
            change = jump_change(a, b)
            if change is None:
                errs.append(f"{key}: previous official anchor {la} is 0 and {lb} is {b}; relative change undefined")
            elif change > tol:
                errs.append(f"{key}: jump of {change:.1%} from {a:.6g} ({la}) to {b:.6g} ({lb}) exceeds {tol:.1%} ({src})")
            elif src == "config override":
                notes.append(f"jump {key}: {change:.1%} within the config override {tol:.1%} ({ov['reason']})")


def validate_stage(stage, today=None, previous=None, max_jump=None, stale_months=STALE_MONTHS, config=None):
    """`max_jump` is the CLI override (None: use the config overrides and the default). `previous` is unused
    and kept so older callers still work. Returns (errors, notes, known_stale_warnings)."""
    today = today or datetime.now(timezone.utc).date()
    cfg = checks_config.load(config)
    known_stale = {(e["country"], e["series"]): e for e in cfg["known_stale"]}
    errs, notes = [], []
    country_v, index_v = _schema("debt_clock.schema.json"), _schema("debt_clock_index.schema.json")
    hist_v, comp_v = _schema("debt_clock_history.schema.json"), _schema("debt_clock_compare.schema.json")

    def check_schema(v, path, label):
        if not path.exists():
            errs.append(f"{label}: file missing")
            return None
        try:
            doc = _load(path)
        except ValueError as exc:
            errs.append(f"{label}: not valid JSON ({exc})")
            return None
        for e in sorted(v.iter_errors(doc), key=lambda e: list(e.path)):
            errs.append(f"{label}: schema: {'/'.join(map(str, e.path))}: {e.message[:200]}")
        _gaps_have_reasons(doc, label, errs)
        return doc

    index = check_schema(index_v, stage / "index.json", "index.json")
    if index is not None:
        _finite_checks(index, "index.json", errs)
    if index is not None:
        listed = {c["file"] for c in index.get("countries", [])}
        if listed != {f"{s}.json" for s in SLUGS}:
            errs.append("index.json: does not list exactly the 11 country files")
    warnings = []
    for slug in SLUGS:
        doc = check_schema(country_v, stage / f"{slug}.json", f"{slug}.json")
        if doc is None:
            continue
        _finite_checks(doc, f"{slug}.json", errs)
        if doc.get("country", {}).get("slug") != slug:
            errs.append(f"{slug}.json: country slug does not match the file name")
        _stale_checks(doc, today, stale_months, known_stale, errs, warnings)
        h = check_schema(hist_v, stage / "history" / f"{slug}.json", f"history/{slug}.json")
        if h is not None:
            _finite_checks(h, f"history/{slug}.json", errs)
            errs += [f"history/{slug}.json: {e}" for e in history.check(h, doc)]
    comp = check_schema(comp_v, stage / "compare.json", "compare.json")
    if comp is not None:
        _finite_checks(comp, "compare.json", errs)
    _negative_stock_checks(stage, errs)
    _compare_gate(stage, errs)
    _jump_checks(stage, max_jump, cfg["jump_overrides"], errs, notes, cfg["flow_share"], today)
    listed = [f"{e['country']}/{e['series']}: review by {e['review_by']}; next release: {e['next_release']}; reason: {e['reason']}"
              for e in cfg["known_stale"]]
    notes += ["known_stale list: " + (x if listed else "empty") for x in (listed or [""])]
    return errs, notes, warnings


def write_run_report(stage, warnings, notes, stale_months, known_stale=()):
    (stage / "output").mkdir(exist_ok=True)
    (stage / "output" / "pipeline_report.json").write_text(json.dumps({
        "generated_at": sources.now_utc(), "stale_months": stale_months,
        "known_stale_warnings": warnings, "known_stale_list": list(known_stale), "notes": notes}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ write
def publish(stage, out):
    """Replace `out` with `stage`. The old directory is kept as `<out>.previous` until the swap has
    succeeded. If the swap fails, `<out>.previous` is moved back to `out`; if that restore fails too,
    the backup is left in place and the error says where it is."""
    out = Path(out)
    backup = None
    if out.exists():
        backup = out.parent / (out.name + ".previous")
        if backup.exists():
            shutil.rmtree(backup)
        os.replace(out, backup)
    try:
        os.replace(stage, out)
    except OSError as exc:
        if backup is not None:
            try:
                os.replace(backup, out)
            except OSError as exc2:
                raise PipelineError(f"publishing failed ({exc}) and restoring the previous output failed ({exc2}); "
                                    f"the previous output is kept at {backup}") from exc2
        raise
    if backup is not None:
        shutil.rmtree(backup)


SITE_DATA = ROOT.parent.parent / "debt-clock" / "data"


def site_data_refusal(out, publish_to_site):
    """Refuse to write inside the site's data folder unless --publish-to-site is given."""
    out = Path(out).resolve()
    site = SITE_DATA.resolve()
    if not publish_to_site and (out == site or site in out.parents):
        return f"--out {out} is inside the site data folder {site}; pass --publish-to-site to write there"
    return None


def run(out=DEFAULT_OUT, record=None, previous=None, max_jump=None, stale_months=STALE_MONTHS, today=None, config=None,
        publish_to_site=False):
    refusal = site_data_refusal(out, publish_to_site)
    if refusal:
        print("PIPELINE REFUSED: " + refusal, file=sys.stderr)
        return 2
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pipeline-", dir=out.parent))
    stage = work / "stage"
    stage.mkdir()
    failure = None
    notes, warnings, cfg_list = [], [], []
    try:
        try:
            if record:
                from .recordings import Recorder
                with Recorder(record):
                    build_stage(stage)
            else:
                build_stage(stage)
        except Exception as exc:  # any source or build error fails the run; the old output stays
            failure = [f"fetch or build failed: {type(exc).__name__}: {exc}"]
            traceback.print_exc()
        if failure is None:
            try:
                cfg_list = checks_config.load(config)["known_stale"]
                errs, notes, warnings = validate_stage(stage, today=today, previous=previous, max_jump=max_jump,
                                                       stale_months=stale_months, config=config)
            except checks_config.ConfigError as exc:
                failure = [f"config error: {exc}"]
            else:
                if errs:
                    failure = errs
                else:
                    write_run_report(stage, warnings, notes, stale_months, cfg_list)
        if failure is not None:
            report = out.parent / (out.name + ".failure.json")
            report.write_text(json.dumps({"failed_at": sources.now_utc(), "errors": failure}, indent=1) + "\n")
            print("PIPELINE FAILED, previous output left unchanged:\n  " + "\n  ".join(failure), file=sys.stderr)
            return 1
        publish(stage, out)
        for n in notes:
            print(n)
        for w in warnings:
            print("WARNING known stale: " + w)
        if not cfg_list:
            print("known_stale list: empty")
        print(f"Pipeline OK: wrote {out}")
        old_report = out.parent / (out.name + ".failure.json")
        if old_report.exists():
            old_report.unlink()
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--record", default=None, metavar="DIR", help="also record every live response into DIR")
    ap.add_argument("--previous", default=None, metavar="DIR", help="kept for compatibility; the jump check uses consecutive official anchors")
    ap.add_argument("--max-jump", type=float, default=None, help=f"CLI override of the stock jump tolerance (default {MAX_JUMP:.0%}, or a per-series config override)")
    ap.add_argument("--publish-to-site", action="store_true", help="allow --out inside debt-clock/data")
    ap.add_argument("--config", default=None, metavar="FILE", help="checks config (default config/pipeline.json)")
    ap.add_argument("--stale-months", type=int, default=STALE_MONTHS)
    a = ap.parse_args(argv)
    return run(a.out, a.record, a.previous, a.max_jump, a.stale_months, config=a.config, publish_to_site=a.publish_to_site)


if __name__ == "__main__":
    sys.exit(main())
