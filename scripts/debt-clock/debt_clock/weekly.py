"""Step 3 of team-ops #144: the weekly refresh and the failure alert.

    python -m debt_clock.weekly refresh   # run the pipeline, stage changed data, open or update the data PR
    python -m debt_clock.weekly alert     # after a failed run: open or update the alert issue

refresh
  Runs `debt_clock.pipeline` into a staging directory. The pipeline's jump check
  compares consecutive official anchors inside each history file; it does not
  compare with the published site data. If the pipeline fails,
  nothing is staged and the exit code is 1. If it passes, the staged files are
  compared with debt-clock/data and scripts/debt-clock/samples, ignoring the
  run timestamps (generated_at, retrieved_at). When something other than
  timestamps changed, the files are copied into both places, committed on the
  branch `debt-clock-weekly-data`, pushed, and a pull request into main is
  opened (or the open one is updated). Nothing is ever pushed to main.

alert
  Opens an issue titled "Debt clock weekly refresh failed" in this repository,
  labelled `debt-clock-alert`, with the failure report. If that issue is
  already open, a comment is added instead. It uses only GITHUB_TOKEN through
  the `gh` CLI. No email, chat or outside service is used.

Environment: GH_TOKEN (the workflow's GITHUB_TOKEN), GITHUB_REPOSITORY,
GITHUB_RUN_ID, GITHUB_SERVER_URL. The optional UN token, if set, is read by
the pipeline from the environment only and is never written anywhere.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import pipeline

ROOT = Path(__file__).resolve().parent.parent          # scripts/debt-clock
REPO = ROOT.parent.parent                               # repository root
SITE_DATA = REPO / "debt-clock" / "data"
SAMPLES = ROOT / "samples"
DATA_BRANCH = "debt-clock-weekly-data"
ALERT_TITLE = "Debt clock weekly refresh failed"
ALERT_LABEL = "debt-clock-alert"
TIMESTAMP_KEYS = {"generated_at", "retrieved_at"}


class WeeklyError(RuntimeError):
    pass


def run_cmd(args, cwd=None, check=True, input_text=None):
    r = subprocess.run(args, cwd=cwd, text=True, capture_output=True, input=input_text)
    if check and r.returncode != 0:
        raise WeeklyError(f"{' '.join(args[:3])} failed ({r.returncode}): {(r.stderr or r.stdout).strip()[:2000]}")
    return r


def strip_timestamps(node):
    if isinstance(node, dict):
        return {k: strip_timestamps(v) for k, v in node.items() if k not in TIMESTAMP_KEYS}
    if isinstance(node, list):
        return [strip_timestamps(v) for v in node]
    return node


def _same(a, b):
    if not a.exists() or not b.exists():
        return False
    if a.suffix == ".json" and b.suffix == ".json":
        try:
            return strip_timestamps(json.loads(a.read_text(encoding="utf-8"))) == \
                strip_timestamps(json.loads(b.read_text(encoding="utf-8")))
        except ValueError:
            return False
    return a.read_bytes() == b.read_bytes()


DATA_FILES = [f"{s}.json" for s in pipeline.SLUGS] + ["index.json", "compare.json"] + \
    [f"history/{s}.json" for s in pipeline.SLUGS]


def changed_files(stage, target):
    """Data files whose content, apart from run timestamps, differs between stage and target."""
    return [f for f in DATA_FILES if not _same(stage / f, target / f)]


def set_output(name, value):
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def refresh(repo=REPO, runner=run_cmd, pipeline_run=None):
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("weekly refresh runs only inside GitHub Actions (GITHUB_ACTIONS=true); nothing done", file=sys.stderr)
        return 2
    repo = Path(repo)
    site, samples = repo / "debt-clock" / "data", repo / "scripts" / "debt-clock" / "samples"
    stage = ROOT / "weekly-stage"  # a failure report is written beside it as weekly-stage.failure.json
    shutil.rmtree(stage, ignore_errors=True)
    report = ROOT / "weekly-stage.failure.json"
    if report.exists():
        report.unlink()
    try:
        prun = pipeline_run or pipeline.run
        rc = prun(stage)
        if rc == 1 and report.exists():
            outage = json.loads(report.read_text(encoding="utf-8")).get("source_outage")
            if outage:
                message = (f"Debt clock refresh skipped: {outage['source']} is unavailable. "
                           f"{outage['error']}. Published data was not changed.")
                encoded = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
                print(f"::warning::{encoded}", flush=True)
                summary = os.environ.get("GITHUB_STEP_SUMMARY")
                if summary:
                    with open(summary, "a", encoding="utf-8") as fh:
                        fh.write("### Debt clock refresh skipped\n\n"
                                 f"- Source: {outage['source']}\n"
                                 f"- Error: {outage['error']}\n\n"
                                 "Published data was not changed.\n")
                alert_rc = alert(report, runner=runner, skipped=outage)
                if alert_rc != 0:
                    set_output("result", "pipeline-failed")
                    return 1
                report.unlink()
                set_output("result", "skipped-source-unavailable")
                return 0
        if rc != 0:
            print(f"weekly refresh: the pipeline failed (exit {rc}); nothing staged", file=sys.stderr)
            set_output("result", "pipeline-failed")
            return 1
        changed = sorted(set(changed_files(stage, site)) | set(changed_files(stage, samples)))
        if not changed:
            print("weekly refresh: no data change apart from timestamps; no pull request")
            set_output("result", "no-change")
            return 0
        runner(["git", "fetch", "origin", "main"], cwd=repo)
        runner(["git", "checkout", "-B", DATA_BRANCH, "origin/main"], cwd=repo)
        for f in DATA_FILES:
            for target in (site, samples):
                (target / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(stage / f, target / f)
        runner(["git", "add", "--", "debt-clock/data", "scripts/debt-clock/samples"], cwd=repo)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        runner(["git", "-c", "user.name=github-actions[bot]", "-c",
                "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit", "-m", f"Debt clock weekly data refresh ({day})"], cwd=repo)
        # The data branch belongs to this workflow alone and is rebuilt from main on every run,
        # so it is replaced with a lease. main is never pushed.
        runner(["git", "push", "--force-with-lease", "origin", f"HEAD:refs/heads/{DATA_BRANCH}"], cwd=repo)
        body = ("Automated weekly refresh of the debt clock data (team-ops #144, step 3).\n\n"
                "Changed files, apart from run timestamps:\n" + "\n".join(f"- `{f}`" for f in changed) +
                "\n\nThe pipeline validated every file before writing it. For review; do not merge without review.")
        existing = runner(["gh", "pr", "list", "--head", DATA_BRANCH, "--base", "main", "--state", "open",
                           "--limit", "100", "--json", "number", "--jq", ".[].number"], cwd=repo).stdout.split()
        if existing:
            runner(["gh", "pr", "edit", existing[0], "--body", body], cwd=repo)
            print(f"weekly refresh: updated pull request #{existing[0]} ({len(changed)} changed files)")
            set_output("result", f"pr-updated-{existing[0]}")
        else:
            r = runner(["gh", "pr", "create", "--base", "main", "--head", DATA_BRANCH,
                        "--title", "Debt clock weekly data refresh", "--body", body], cwd=repo)
            print(f"weekly refresh: opened pull request {r.stdout.strip()} ({len(changed)} changed files)")
            set_output("result", "pr-opened")
        return 0
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def failure_detail(samples_failure):
    p = Path(samples_failure)
    if not p.exists():
        return "No failure report was written (the run may have failed before the pipeline started)."
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        errs = d.get("errors") or []
    except ValueError:
        return f"The failure report {p.name} is not valid JSON."
    return "\n".join(f"- {e}" for e in errs) or "The failure report lists no errors."


def failed_steps(outcomes):
    """STEP_OUTCOMES is "name=outcome; name=outcome". Return the names whose outcome is failure."""
    out = []
    for part in (outcomes or "").split(";"):
        if "=" in part:
            name, outcome = part.rsplit("=", 1)
            if outcome.strip() == "failure":
                out.append(name.strip())
    return out


def alert(failure_report, runner=run_cmd, env=None, skipped=None):
    env = os.environ if env is None else env
    if env.get("GITHUB_ACTIONS") != "true":
        print("weekly alert runs only inside GitHub Actions (GITHUB_ACTIONS=true); nothing done", file=sys.stderr)
        return 2
    repo = env.get("GITHUB_REPOSITORY", "")
    run_url = ""
    if repo and env.get("GITHUB_RUN_ID"):
        run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{env['GITHUB_RUN_ID']}"
    failed = failed_steps(env.get("STEP_OUTCOMES"))
    step_line = ("Failed step: " + ", ".join(failed) + "\n\n") if failed else "Failed step: not reported\n\n"
    detail = failure_detail(failure_report)
    if failed and "Refresh the data" not in failed and not Path(failure_report).exists():
        detail = "The pipeline did not run, because an earlier step failed. See the workflow run log."
    text = (f"The weekly debt clock refresh failed at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC. "
            "The published data was not changed.\n\n"
            + step_line
            + (f"Workflow run: {run_url}\n\n" if run_url else "")
            + "Errors:\n" + detail + "\n")
    if skipped:
        detail = "- Source: " + skipped["source"] + "\n" + detail
        text = (f"The weekly debt clock refresh was skipped at {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC "
                "because an upstream source is unavailable. The published data was not changed.\n\n"
                + (f"Workflow run: {run_url}\n\n" if run_url else "")
                + "Errors:\n" + detail + "\n")
    labels = runner(["gh", "label", "list", "--limit", "1000", "--json", "name", "--jq", ".[].name"], check=False).stdout.split("\n")
    if ALERT_LABEL not in labels:
        runner(["gh", "label", "create", ALERT_LABEL, "--color", "B60205",
                "--description", "Debt clock weekly refresh failure (team-ops #144)"], check=False)
    open_issues = runner(["gh", "issue", "list", "--limit", "1000", "--state", "open", "--label", ALERT_LABEL, "--json", "number,title",
                          "--jq", f'.[] | select(.title == "{ALERT_TITLE}") | .number']).stdout.split()
    if open_issues:
        runner(["gh", "issue", "comment", open_issues[0], "--body", text], input_text=None)
        print(f"alert: commented on issue #{open_issues[0]}")
    else:
        r = runner(["gh", "issue", "create", "--title", ALERT_TITLE, "--label", ALERT_LABEL, "--body", text])
        print(f"alert: opened issue {r.stdout.strip()}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refresh")
    a_alert = sub.add_parser("alert")
    a_alert.add_argument("--failure-report", default=str(ROOT / "weekly-stage.failure.json"))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "refresh":
            return refresh()
        return alert(a.failure_report)
    except WeeklyError as exc:
        print(f"weekly {a.cmd} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
