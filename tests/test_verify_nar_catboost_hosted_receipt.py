"""Fictional Actions metadata/logs: no real race or provider request."""
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import verify_nar_catboost_hosted_receipt as M


def fixture():
    run = dict(id=42, repository={"full_name": M._REPO},
               head_repository={"full_name": M._REPO}, path=M._WORKFLOW,
               head_branch=M._BRANCH, event="push", status="completed",
               conclusion="success", run_attempt=1, created_at="2026-11-10T00:00:00Z")
    job = dict(run_id=42, name=M._JOB, status="completed", conclusion="success",
               runner_group_name="GitHub Actions", labels=["ubuntu-latest"],
               started_at="2026-11-10T00:05:00Z", completed_at="2026-11-10T00:06:00Z")
    r = dict(schema=M._SCHEMA, status=M._STATUS, blinded_digest="a"*64,
             github_hosted_observed_utc="2026-11-10T00:05:30Z",
             earliest_off_utc="2026-11-10T02:35:00Z", race_day_jst="2026-11-10",
             frozen_races_declared=1, three_of_five_feature_ablation=True,
             actual_bets=0, private_forecast_contents_verified=False,
             source_licence_and_roster_independently_verified=False,
             prospective_hit_rate_measured=False, prospective_roi_measured=False,
             positive_ev_proven=False, private_model_or_horse_data_uploaded=False)
    frozen=SimpleNamespace(jurisdiction="NAR", race_day_jst="2026-11-10",
        generated_utc="2026-11-10T00:04:00Z", source_asof_utc="2026-11-10T00:00:00Z",
        races=[SimpleNamespace(off_utc="2026-11-10T02:35:00Z")])
    return run, job, r, frozen


def log(r):
    return "2026-11-10T00:05:31Z "+json.dumps(r)


def test_receipt_live_metadata_contract_and_private_match():
    run, job, r, frozen=fixture()
    receipt=M.validate_hosted_run_receipt(run,job,log(r),run_id=42)
    assert M.match_private_receipt(frozen,{"blinded_digest":"a"*64},receipt)
    with pytest.raises(ValueError,match="MISMATCH"):
        M.match_private_receipt(frozen,{"blinded_digest":"b"*64},receipt)


@pytest.mark.parametrize("issue",["skipped","rerun","self_hosted","duplicate","late","wrong_count"])
def test_fail_closed(issue):
    run,job,r,frozen=fixture()
    if issue=="skipped":
        job["conclusion"]="skipped"
    elif issue=="rerun":
        run["run_attempt"]=2
    elif issue=="self_hosted":
        job["labels"].append("self-hosted")
    elif issue=="late":
        r["github_hosted_observed_utc"]="2026-11-10T02:34:00Z"
    elif issue=="wrong_count":
        r["frozen_races_declared"]=2
    with pytest.raises(ValueError):
        result=M.validate_hosted_run_receipt(run,job,log(r)*1 if issue!="duplicate" else log(r)+"\n"+log(r),run_id=42)
        M.match_private_receipt(frozen,{"blinded_digest":"a"*64},result)


def test_cli_reports_only_allowlisted_diagnostic(monkeypatch, capsys):
    monkeypatch.setenv("RECEIPT_RUN_ID", "42")
    def bad_api(endpoint):
        raise ValueError("RECEIPT_HOSTED_RUN_NOT_VERIFIED")
    monkeypatch.setattr(M, "_api", bad_api)
    assert M.main() == 2
    captured = capsys.readouterr()
    assert captured.out.strip() == "NAR_GITHUB_HOSTED_RECEIPT_HOLD"
    assert captured.err.strip() == (
        "NAR_GITHUB_HOSTED_RECEIPT_STATIC_HOLD=RECEIPT_HOSTED_RUN_NOT_VERIFIED"
    )


def test_cli_never_reports_untrusted_error_payload(monkeypatch, capsys):
    monkeypatch.setenv("RECEIPT_RUN_ID", "42")
    def bad_api(endpoint):
        raise ValueError("private raw response should not be logged")
    monkeypatch.setattr(M, "_api", bad_api)
    assert M.main() == 2
    captured = capsys.readouterr()
    assert "private raw response" not in captured.out + captured.err
    assert "RECEIPT_UNCLASSIFIED_HOLD" in captured.err



@pytest.mark.parametrize("phase,suffix", [
    ("RUN", "runs/42"), ("JOBS", "runs/42/jobs?per_page=100"),
    ("LOG", "jobs/43/logs"),
])
def test_api_reports_stage_without_command_or_token_leak(phase, suffix, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "fictional-token")
    def fail(command, **kwargs):
        raise M.subprocess.CalledProcessError(1, command, stderr="private error")
    monkeypatch.setattr(M.subprocess, "check_output", fail)
    with pytest.raises(ValueError, match=f"^RECEIPT_API_{phase}_FAILED$"):
        M._api(f"repos/{M._REPO}/actions/{suffix}")


def test_log_api_follows_only_https_without_forwarding_credentials(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "fictional-token")
    calls = []
    def capture(command, **kwargs):
        calls.append((command, kwargs))
        return "fictional log"
    monkeypatch.setattr(M.subprocess, "check_output", capture)
    assert M._api(f"repos/{M._REPO}/actions/jobs/43/logs") == "fictional log"
    command, kwargs = calls[0]
    assert command[0] == "curl"
    assert "--location" in command and "--location-trusted" not in command
    assert command[command.index("--proto-redir") + 1] == "=https"
    assert command[command.index("--max-filesize") + 1] == "2000000"
    assert kwargs["stderr"] == M.subprocess.PIPE
    with pytest.raises(ValueError, match="ENDPOINT_INVALID"):
        M._api("https://example.invalid/")
