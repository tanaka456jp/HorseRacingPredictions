"""Read-only GitHub Actions verification of the distinct paired receipt."""
from datetime import timedelta, timezone
import re

from verify_nar_catboost_hosted_receipt import (
    _time, main as shared_main, validate_hosted_run_receipt as shared_validate,
)

WORKFLOW = ".github/workflows/nar-pc2-paired-three-series-freeze.yml"
JOB = "github-hosted-paired-receipt"
SCHEMA = "NAR.GitHubHostedPairedThreeSeriesReceipt.v1"


def validate_paired_receipt(receipt):
    if (type(receipt) is not dict or receipt.get("schema") != SCHEMA
            or type(receipt.get("blinded_digest")) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", receipt["blinded_digest"])
            or type(receipt.get("frozen_races_declared")) is not int
            or not 1 <= receipt["frozen_races_declared"] <= 300
            or type(receipt.get("actual_bets")) is not int
            or receipt["actual_bets"] != 0
            or any(receipt.get(key) is not False for key in (
                "private_content_independently_verified",
                "prospective_outcome_measured", "positive_ev_proven"))):
        raise ValueError("PAIRED_RECEIPT_CONTRACT_INVALID")
    received = _time(receipt["github_hosted_observed_utc"])
    off = _time(receipt["earliest_off_utc"])
    if (received >= off - timedelta(minutes=5)
            or off.astimezone(timezone(timedelta(hours=9))).date().isoformat()
            != receipt.get("race_day_jst")):
        raise ValueError("PAIRED_RECEIPT_TOO_LATE_OR_WRONG_DAY")
    return received, off


def validate_hosted_paired_run(run, job, log, *, run_id):
    return shared_validate(run, job, log, run_id=run_id,
        workflow=WORKFLOW, job_name=JOB, schema=SCHEMA,
        validator=validate_paired_receipt)


if __name__ == "__main__":
    raise SystemExit(shared_main(workflow=WORKFLOW, job_name=JOB,
        schema=SCHEMA, validator=validate_paired_receipt))
