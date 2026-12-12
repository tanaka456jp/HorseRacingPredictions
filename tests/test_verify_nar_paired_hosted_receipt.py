"""Fictional-only receipt verification tests."""
from datetime import timedelta
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_nar_paired_hosted_receipt as M
from test_verify_nar_catboost_hosted_receipt import fixture


def data():
    run, job, old, _ = fixture()
    run["path"] = M.WORKFLOW
    job["name"] = M.JOB
    r = {key: old[key] for key in ("blinded_digest", "github_hosted_observed_utc",
         "earliest_off_utc", "race_day_jst", "frozen_races_declared", "actual_bets",
         "positive_ev_proven")}
    r.update(schema=M.SCHEMA, private_content_independently_verified=False,
             prospective_outcome_measured=False)
    return run, job, r


def log(r):
    return "2026-11-10T00:05:31Z " + json.dumps(r)


def test_real_metadata_contract_shape():
    run, job, r = data()
    assert M.validate_hosted_paired_run(run, job, log(r), run_id=42) == r


@pytest.mark.parametrize("issue", ["wrong_workflow", "wrong_job", "rerun",
    "self_hosted", "skipped", "late", "duplicate", "wrong_schema", "claims_ev"])
def test_wrong_or_ambiguous_receipt_holds(issue):
    run, job, r = data()
    if issue == "wrong_workflow":
        run["path"] = ".github/workflows/other.yml"
    elif issue == "wrong_job":
        job["name"] = "other"
    elif issue == "rerun":
        run["run_attempt"] = 2
    elif issue == "self_hosted":
        job["labels"].append("self-hosted")
    elif issue == "skipped":
        job["conclusion"] = "skipped"
    elif issue == "late":
        r["github_hosted_observed_utc"] = r["earliest_off_utc"]
    elif issue == "wrong_schema":
        r["schema"] = "NAR.GitHubHostedCatBoostPartialPreoffReceipt.v1"
    elif issue == "claims_ev":
        r["positive_ev_proven"] = True
    lines = log(r) if issue != "duplicate" else log(r) + "\n" + log(r)
    with pytest.raises(ValueError):
        M.validate_hosted_paired_run(run, job, lines, run_id=42)
