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
import os
import shutil
import sys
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
        if history.main([]) != 0:
            raise PipelineError("history build failed (see the message above)")
        if compare.main([]) != 0:
            raise PipelineError("compare build failed (see the message above)")
    finally:
        history.SAMPLES, history.OUT, compare.SAMPLES, compare.OUT = old
    return rows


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


def _jump_checks(stage, max_jump, overrides, errs, notes):
    """Compare the last official anchor of every history series with the official anchor before it.

    Tolerance order: --max-jump (CLI) for every series if given; otherwise a per-series config override;
    otherwise the default MAX_JUMP (25%).
    """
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
            if max_jump is not None:
                tol, src = max_jump, "--max-jump"
            elif key in overrides:
                tol, src = overrides[key]["max_jump"], "config override"
            else:
                tol, src = MAX_JUMP, "default"
            a, b = vals[j] * mult, vals[i] * mult
            la = _period_label(sr["start"], sr["freq"], j)
            lb = _period_label(sr["start"], sr["freq"], i)
            change = jump_change(a, b)
            if change is None:
                errs.append(f"{key}: previous official anchor {la} is 0 and {lb} is {b}; relative change undefined")
            elif change > tol:
                errs.append(f"{key}: jump of {change:.1%} from {a:.6g} ({la}) to {b:.6g} ({lb}) exceeds {tol:.1%} ({src})")
            elif src == "config override":
                notes.append(f"jump {key}: {change:.1%} within the config override {tol:.1%} ({overrides[key]['reason']})")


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
        listed = {c["file"] for c in index.get("countries", [])}
        if listed != {f"{s}.json" for s in SLUGS}:
            errs.append("index.json: does not list exactly the 11 country files")
    warnings = []
    for slug in SLUGS:
        doc = check_schema(country_v, stage / f"{slug}.json", f"{slug}.json")
        if doc is None:
            continue
        if doc.get("country", {}).get("slug") != slug:
            errs.append(f"{slug}.json: country slug does not match the file name")
        _stale_checks(doc, today, stale_months, known_stale, errs, warnings)
        h = check_schema(hist_v, stage / "history" / f"{slug}.json", f"history/{slug}.json")
        if h is not None:
            errs += [f"history/{slug}.json: {e}" for e in history.check(h, doc)]
    check_schema(comp_v, stage / "compare.json", "compare.json")
    _jump_checks(stage, max_jump, cfg["jump_overrides"], errs, notes)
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
    """Replace `out` with `stage`. The old directory is kept until the swap has succeeded."""
    out = Path(out)
    backup = None
    if out.exists():
        backup = out.parent / (out.name + ".previous")
        if backup.exists():
            shutil.rmtree(backup)
        os.replace(out, backup)
    try:
        os.replace(stage, out)
    except OSError:
        if backup is not None:
            os.replace(backup, out)
        raise
    if backup is not None:
        shutil.rmtree(backup)


def run(out=DEFAULT_OUT, record=None, previous=None, max_jump=None, stale_months=STALE_MONTHS, today=None, config=None):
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
    ap.add_argument("--max-jump", type=float, default=None, help=f"CLI override of the jump tolerance for every series (default {MAX_JUMP:.0%}, or a per-series config override)")
    ap.add_argument("--config", default=None, metavar="FILE", help="checks config (default config/pipeline.json)")
    ap.add_argument("--stale-months", type=int, default=STALE_MONTHS)
    a = ap.parse_args(argv)
    return run(a.out, a.record, a.previous, a.max_jump, a.stale_months, config=a.config)


if __name__ == "__main__":
    sys.exit(main())
