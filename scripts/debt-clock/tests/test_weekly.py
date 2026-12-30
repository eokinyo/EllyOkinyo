"""Step 3 (#144): weekly refresh, data pull request and failure alert, tested offline.

The pipeline runs on the recorded responses. git and gh are replaced by a fake
runner that records the commands, so no branch, pull request or issue is created.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from debt_clock import checks_config, weekly
from debt_clock.recordings import Replay

ROOT = Path(__file__).resolve().parent.parent
REC = ROOT / "tests" / "fixtures" / "recorded"
REPO = ROOT.parent.parent


class FakeRunner:
    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def __call__(self, args, cwd=None, check=True, input_text=None):
        self.calls.append(list(args))
        out = ""
        for prefix, value in self.answers.items():
            if " ".join(args).startswith(prefix):
                out = value
        return subprocess.CompletedProcess(args, 0, out, "")

    def commands(self):
        return [" ".join(c) for c in self.calls]


@pytest.fixture(autouse=True)
def in_actions(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "scripts" / "debt-clock").mkdir(parents=True)
    shutil.copytree(REPO / "debt-clock" / "data", r / "debt-clock" / "data")
    shutil.copytree(ROOT / "samples", r / "scripts" / "debt-clock" / "samples")
    return r


def replay_run(out, **kw):
    with Replay(REC):
        return weekly.pipeline.run(out, **kw)


def failing_run(out, **kw):
    with Replay(REC, {"GET https://api.imf.org/": __import__("requests").ConnectionError("down")}):
        return weekly.pipeline.run(out, **kw)


# ------------------------------------------------------------------ refresh
def test_refresh_with_changed_data_commits_and_opens_a_pull_request(repo):
    fake = FakeRunner({"gh pr list": ""})
    rc = weekly.refresh(repo, runner=fake, pipeline_run=replay_run)
    assert rc == 0
    cmds = fake.commands()
    assert any(c.startswith("git checkout -B debt-clock-weekly-data origin/main") for c in cmds)
    assert any(c.startswith("git push --force-with-lease origin HEAD:refs/heads/debt-clock-weekly-data") for c in cmds)
    assert any(c.startswith("git add -- debt-clock/data scripts/debt-clock/samples") for c in cmds)
    assert any(c.startswith("gh pr create --base main --head debt-clock-weekly-data") for c in cmds)
    assert not any(c.startswith("git push") and c.rstrip().endswith("main") for c in cmds)
    assert (repo / "debt-clock" / "data" / "fi.json").read_bytes() == \
        (repo / "scripts" / "debt-clock" / "samples" / "fi.json").read_bytes()
    assert not (ROOT / "weekly-stage").exists()


def test_refresh_updates_the_open_pull_request_instead_of_opening_another(repo):
    fake = FakeRunner({"gh pr list": "7\n"})
    assert weekly.refresh(repo, runner=fake, pipeline_run=replay_run) == 0
    cmds = fake.commands()
    assert any(c.startswith("gh pr edit 7") for c in cmds)
    assert not any(c.startswith("gh pr create") for c in cmds)


def test_refresh_with_only_timestamp_changes_opens_no_pull_request(repo):
    def same_data_new_timestamps(out, **kw):
        rc = replay_run(out, **kw)
        for target in (repo / "debt-clock" / "data", repo / "scripts" / "debt-clock" / "samples"):
            for f in weekly.DATA_FILES:
                doc = json.loads((Path(out) / f).read_text())
                (target / f).write_text(json.dumps(doc))
        return rc

    fake = FakeRunner()
    assert weekly.refresh(repo, runner=fake, pipeline_run=same_data_new_timestamps) == 0
    assert fake.calls == []


def test_deliberate_pipeline_failure_stages_nothing_and_writes_the_failure_report(repo):
    before = {p: p.read_bytes() for p in (repo / "debt-clock" / "data").rglob("*.json")}
    fake = FakeRunner()
    rc = weekly.refresh(repo, runner=fake, pipeline_run=failing_run)
    assert rc == 1
    assert fake.calls == []
    assert {p: p.read_bytes() for p in (repo / "debt-clock" / "data").rglob("*.json")} == before
    report = ROOT / "weekly-stage.failure.json"
    assert report.exists()
    assert any("ConnectionError" in e or "down" in e for e in json.loads(report.read_text())["errors"])
    report.unlink()


# ------------------------------------------------------------------ alert
ENV = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "eokinyo/EllyOkinyo", "GITHUB_RUN_ID": "123", "GITHUB_SERVER_URL": "https://github.com"}


def test_alert_opens_an_issue_with_the_failure_detail(tmp_path):
    report = tmp_path / "weekly-stage.failure.json"
    report.write_text(json.dumps({"errors": ["fetch or build failed: ConnectionError: down"]}))
    fake = FakeRunner({"gh label list": "bug\n", "gh issue list": ""})
    assert weekly.alert(report, runner=fake, env=ENV) == 0
    cmds = fake.commands()
    assert any(c.startswith("gh label create debt-clock-alert") for c in cmds)
    create = [c for c in fake.calls if c[:3] == ["gh", "issue", "create"]]
    assert len(create) == 1
    body = create[0][create[0].index("--body") + 1]
    assert "ConnectionError: down" in body
    assert "https://github.com/eokinyo/EllyOkinyo/actions/runs/123" in body
    assert "debt-clock-alert" in create[0]


def test_alert_comments_on_the_open_alert_issue_instead_of_opening_another(tmp_path):
    report = tmp_path / "weekly-stage.failure.json"
    report.write_text(json.dumps({"errors": ["jp/public_debt: stale"]}))
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": "9\n"})
    assert weekly.alert(report, runner=fake, env=ENV) == 0
    cmds = fake.commands()
    assert any(c.startswith("gh issue comment 9") for c in cmds)
    assert not any(c.startswith("gh issue create") for c in cmds)
    assert not any(c.startswith("gh label create") for c in cmds)


def test_alert_without_a_failure_report_still_opens_an_issue(tmp_path):
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": ""})
    assert weekly.alert(tmp_path / "missing.json", runner=fake, env=ENV) == 0
    create = [c for c in fake.calls if c[:3] == ["gh", "issue", "create"]][0]
    assert "No failure report was written" in create[create.index("--body") + 1]


def test_deliberate_failure_end_to_end_refresh_then_alert(repo):
    """What the workflow does: refresh fails, then the alert step reports the failure."""
    assert weekly.refresh(repo, runner=FakeRunner(), pipeline_run=failing_run) == 1
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": ""})
    assert weekly.alert(ROOT / "weekly-stage.failure.json", runner=fake, env=ENV) == 0
    create = [c for c in fake.calls if c[:3] == ["gh", "issue", "create"]]
    assert len(create) == 1 and "down" in create[0][create[0].index("--body") + 1]
    (ROOT / "weekly-stage.failure.json").unlink()


# ------------------------------------------------------------------ workflow file
def test_workflow_is_scheduled_weekly_pinned_and_least_privilege():
    text = (REPO / ".github" / "workflows" / "debt-clock-weekly.yml").read_text()
    assert 'cron: "17 4 * * 1"' in text
    assert "permissions:\n  contents: read" in text
    import re
    for use in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", use), use
    assert "secrets." not in text.replace("secrets.GITHUB_TOKEN", "")
    assert "debt_clock.weekly alert" in text and "if: failure()" in text


def test_refresh_and_alert_refuse_to_run_outside_github_actions(repo, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    fake = FakeRunner()
    assert weekly.refresh(repo, runner=fake, pipeline_run=replay_run) == 2
    assert weekly.alert(ROOT / "missing.json", runner=fake, env={}) == 2
    assert fake.calls == []


# ------------------------------------------------------------------ OverflowError fix
@pytest.mark.parametrize("huge", [10 ** 400, -(10 ** 400), int("1" + "0" * 400)])
def test_huge_integer_limit_raises_config_error(huge):
    with pytest.raises(checks_config.ConfigError, match="finite number greater than 0"):
        checks_config.positive_finite(huge, "limit")


def test_huge_integer_in_config_fails_the_run_with_a_report(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text('{"known_stale": [], "flow_max_jump_share_of_stock": 1' + "0" * 400 + "}")
    with pytest.raises(checks_config.ConfigError):
        checks_config.load(cfg)
    fetch_calls = []

    def no_fetch(*args, **kwargs):
        fetch_calls.append(True)
        raise AssertionError("fetch called before the checks config was validated")

    monkeypatch.setattr(weekly.pipeline, "build_stage", no_fetch)
    rc = weekly.pipeline.run(tmp_path / "samples", config=cfg)
    assert fetch_calls == []
    assert rc == 1
    report = json.loads((tmp_path / "samples.failure.json").read_text())
    assert any("config error" in e and "finite" in e for e in report["errors"])


# ------------------------------------------------------------------ Rauta's review of PR #44 (comment 7783057251)
def alert_body(fake):
    calls = [c for c in fake.calls if c[:3] in (["gh", "issue", "create"], ["gh", "issue", "comment"])]
    assert len(calls) == 1
    return calls[0][calls[0].index("--body") + 1]


def test_alert_names_the_failed_offline_test_step(tmp_path):
    env = dict(ENV, STEP_OUTCOMES="Check out main=success; Set up Python=success; Install dependencies=success; "
                                  "Run the offline tests=failure; Refresh the data=skipped")
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": ""})
    assert weekly.alert(tmp_path / "missing.json", runner=fake, env=env) == 0
    body = alert_body(fake)
    assert "Failed step: Run the offline tests" in body
    assert "The pipeline did not run" in body
    assert "No failure report was written" not in body


def test_alert_names_the_failed_refresh_step_and_keeps_the_report(tmp_path):
    report = tmp_path / "weekly-stage.failure.json"
    report.write_text(json.dumps({"errors": ["fi/public_debt: stale"]}))
    env = dict(ENV, STEP_OUTCOMES="Run the offline tests=success; Refresh the data=failure")
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": "9\n"})
    assert weekly.alert(report, runner=fake, env=env) == 0
    body = alert_body(fake)
    assert "Failed step: Refresh the data" in body and "fi/public_debt: stale" in body


def test_gh_list_calls_pass_a_limit(tmp_path):
    fake = FakeRunner({"gh label list": "debt-clock-alert\n", "gh issue list": ""})
    weekly.alert(tmp_path / "missing.json", runner=fake, env=ENV)
    for c in fake.calls:
        if c[:3] in (["gh", "label", "list"], ["gh", "issue", "list"]):
            assert "--limit" in c, c


def test_source_outage_skips_weekly_refresh_and_alerts(repo, tmp_path, monkeypatch, capsys):
    from debt_clock import http

    before = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()}
    summary = tmp_path / "summary.md"
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    output = tmp_path / "output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(http.time, "sleep", lambda _: None)
    bis_calls = []

    def down(out, **kw):
        with Replay(REC, {"GET https://stats.bis.org/": (503, b"")}) as rp:
            rc = weekly.pipeline.run(out, **kw)
        bis_calls.append(sum(str(c).startswith("GET https://stats.bis.org/") for c in rp.calls))
        return rc

    try:
        first = FakeRunner({"gh label list": "debt-clock-alert", "gh issue list": ""})
        assert weekly.refresh(repo, runner=first, pipeline_run=down) == 0
        body = alert_body(first)
        assert ["gh", "issue", "create"] in [c[:3] for c in first.calls]
        assert "BIS (stats.bis.org)" in body and "503" in body

        second = FakeRunner({"gh label list": "debt-clock-alert", "gh issue list": "9"})
        assert weekly.refresh(repo, runner=second, pipeline_run=down) == 0
        comments = [c for c in second.calls if c[:3] == ["gh", "issue", "comment"]]
        assert len(comments) == 1 and comments[0][3] == "9"
        assert "BIS (stats.bis.org)" in alert_body(second)
        assert not any(c[0] == "git" for c in first.calls + second.calls)
        assert not any(c[:3] == ["gh", "issue", "create"] for c in second.calls)

        assert bis_calls == [3, 3]
        printed = capsys.readouterr().out
        assert "::warning::" in printed and "BIS (stats.bis.org)" in printed and "503" in printed
        text = summary.read_text()
        assert "BIS (stats.bis.org)" in text and "503" in text
        assert "result=skipped-source-unavailable" in output.read_text()
        assert {p: p.read_bytes() for p in repo.rglob("*") if p.is_file()} == before
        assert not (ROOT / "weekly-stage").exists()
        assert not (ROOT / "weekly-stage.failure.json").exists()
    finally:
        (ROOT / "weekly-stage.failure.json").unlink(missing_ok=True)
