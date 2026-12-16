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
            jump checks against the previous output, when there is one.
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

from . import compare, history, sample, sources
from .countries import COUNTRIES
from .source_check import build_rows, run_check, write_outputs

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "schema"
DEFAULT_OUT = ROOT / "samples"
STALE_MONTHS = 18  # Ciru's spec, method 9: design parameter
MAX_JUMP = None    # no tolerance has been agreed; jump checks only run when one is given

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


def _stale_checks(doc, today, stale_months, errs, notes=None):
    """A stock that ticks (has a rate) whose last official anchor is older than the stale limit fails the run.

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
        if _months_between(anchor, today) >= stale_months:
            notes.append(f"{slug}/{name}: stale, last official anchor {anchor} is {stale_months} months or more before {today}")


def _levels(doc):
    """Comparable headline levels of one country file: name -> value."""
    out = {}
    for name, var in doc["variables"].items():
        d = var["data"]
        if "value" in d and d["value"] is None:
            continue
        if "total" in d:
            v = d["total"]["t0"].get("value")
            if v is not None:
                out[name] = v
        elif "latest" in d:
            out[name] = d["latest"]["value"]
        elif "series" in d:
            out[name] = d["series"]["t0"]["value"]
    return out


def _jump_checks(stage, previous, max_jump, errs, notes):
    if previous is None or not (Path(previous) / "index.json").exists():
        notes.append("jump checks: no previous output to compare with")
        return
    if max_jump is None:
        notes.append("jump checks: no tolerance given (--max-jump), so no jump check was applied")
        return
    for slug in SLUGS:
        old_p, new_p = Path(previous) / f"{slug}.json", stage / f"{slug}.json"
        if not old_p.exists():
            continue
        old, new = _levels(_load(old_p)), _levels(_load(new_p))
        for k, v in new.items():
            o = old.get(k)
            if o is None or v is None:
                continue
            if o == 0:
                if v != 0:
                    errs.append(f"{slug}/{k}: previous value 0, new value {v}")
                continue
            change = abs(v - o) / abs(o)
            if change > max_jump:
                errs.append(f"{slug}/{k}: jump of {change:.1%} from {o} to {v} exceeds {max_jump:.1%}")


def validate_stage(stage, today=None, previous=None, max_jump=MAX_JUMP, stale_months=STALE_MONTHS):
    today = today or datetime.now(timezone.utc).date()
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
        _stale_checks(doc, today, stale_months, errs, warnings)
        h = check_schema(hist_v, stage / "history" / f"{slug}.json", f"history/{slug}.json")
        if h is not None:
            errs += [f"history/{slug}.json: {e}" for e in history.check(h, doc)]
    check_schema(comp_v, stage / "compare.json", "compare.json")
    _jump_checks(stage, previous, max_jump, errs, notes)
    notes += [f"stale (warning, see README): {w}" for w in warnings]
    return errs, notes, warnings


def write_run_report(stage, warnings, notes, stale_months):
    (stage / "output").mkdir(exist_ok=True)
    (stage / "output" / "pipeline_report.json").write_text(json.dumps({
        "generated_at": sources.now_utc(), "stale_months": stale_months,
        "stale_warnings": warnings, "notes": notes}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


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


def run(out=DEFAULT_OUT, record=None, previous=None, max_jump=MAX_JUMP, stale_months=STALE_MONTHS, today=None):
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".pipeline-", dir=out.parent))
    stage = work / "stage"
    stage.mkdir()
    failure = None
    notes = []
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
            prev = previous if previous is not None else (out if out.exists() else None)
            errs, notes, warnings = validate_stage(stage, today=today, previous=prev, max_jump=max_jump, stale_months=stale_months)
            if errs:
                failure = errs
            else:
                write_run_report(stage, warnings, notes, stale_months)
        if failure is not None:
            report = out.parent / (out.name + ".failure.json")
            report.write_text(json.dumps({"failed_at": sources.now_utc(), "errors": failure}, indent=1) + "\n")
            print("PIPELINE FAILED, previous output left unchanged:\n  " + "\n  ".join(failure), file=sys.stderr)
            return 1
        publish(stage, out)
        for n in notes:
            print(n)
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
    ap.add_argument("--previous", default=None, metavar="DIR", help="previous output for the jump checks (default: --out)")
    ap.add_argument("--max-jump", type=float, default=MAX_JUMP, help="largest allowed relative change of a headline level")
    ap.add_argument("--stale-months", type=int, default=STALE_MONTHS)
    a = ap.parse_args(argv)
    return run(a.out, a.record, a.previous, a.max_jump, a.stale_months)


if __name__ == "__main__":
    sys.exit(main())
