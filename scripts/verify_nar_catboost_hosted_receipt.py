"""Verify a real GitHub-hosted NAR blinded receipt, then match private freeze.

No racing provider access, source upload, betting, or source-rights claim.
The hosted fetch uses the repository's read-only Actions token via gh.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import re
import subprocess
import sys

_REPO = "tanaka456jp/HorseRacingPredictions"
_BRANCH = "feature/weekly-odds-free-note-20261021"
_WORKFLOW = ".github/workflows/nar-pc2-future-catboost-preoff-freeze-receipt.yml"
_JOB = "github-hosted-preoff-blinded-receipt"
_SCHEMA = "NAR.GitHubHostedCatBoostPartialPreoffReceipt.v1"
_STATUS = "BLINDED_3_OF_5_MODEL_COMMITMENT_RECEIVED_BEFORE_FIRST_OFF"
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _time(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("RECEIPT_TIME_NAIVE")
    return t.astimezone(timezone.utc)


def _validate_receipt(r):
    if (type(r) is not dict or r.get("schema") != _SCHEMA
            or r.get("status") != _STATUS
            or type(r.get("blinded_digest")) is not str
            or not _SHA.fullmatch(r["blinded_digest"])
            or type(r.get("frozen_races_declared")) is not int
            or not 1 <= r["frozen_races_declared"] <= 500
            or r.get("three_of_five_feature_ablation") is not True
            or type(r.get("actual_bets")) is not int or r["actual_bets"] != 0
            or any(r.get(k) is not False for k in (
                "private_forecast_contents_verified",
                "source_licence_and_roster_independently_verified",
                "prospective_hit_rate_measured", "prospective_roi_measured",
                "positive_ev_proven", "private_model_or_horse_data_uploaded"))):
        raise ValueError("RECEIPT_CONTRACT_INVALID")
    off, received = _time(r["earliest_off_utc"]), _time(r["github_hosted_observed_utc"])
    if (received >= off - timedelta(minutes=5)
            or off.astimezone(timezone(timedelta(hours=9))).date().isoformat()
            != r.get("race_day_jst")):
        raise ValueError("RECEIPT_TOO_LATE_OR_WRONG_DAY")
    return received, off


def validate_hosted_run_receipt(run, job, log, *, run_id,
                                workflow=_WORKFLOW, job_name=_JOB,
                                schema=_SCHEMA, validator=_validate_receipt):
    """Check live API metadata and one exact timestamped receipt log record."""
    if (type(run_id) is not int or run_id < 1 or run.get("id") != run_id
            or run.get("repository", {}).get("full_name") != _REPO
            or run.get("head_repository", {}).get("full_name") != _REPO
            or run.get("path") != workflow or run.get("head_branch") != _BRANCH
            or run.get("event") not in ("push", "workflow_dispatch")
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or run.get("run_attempt") != 1
            or job.get("run_id") != run_id or job.get("name") != job_name
            or job.get("status") != "completed" or job.get("conclusion") != "success"
            or job.get("runner_group_name") != "GitHub Actions"
            or "ubuntu-latest" not in job.get("labels", [])
            or "self-hosted" in job.get("labels", [])):
        raise ValueError("RECEIPT_HOSTED_RUN_NOT_VERIFIED")
    if len(log) > 2_000_000:
        raise ValueError("RECEIPT_LOG_TOO_LARGE")
    records = []
    for line in log.splitlines():
        # Raw Actions job log lines are prefixed by UTC log timestamps.
        match = re.fullmatch(r"(\S+)\s+(\{.*\})", line.strip())
        if not match:
            continue
        try:
            obj = json.loads(match[2])
        except ValueError:
            continue
        if type(obj) is dict and obj.get("schema") == schema:
            records.append((_time(match[1]), obj))
    if len(records) != 1:
        raise ValueError("RECEIPT_LOG_MISSING_OR_AMBIGUOUS")
    logged, r = records[0]
    received, off = validator(r)
    if not (_time(run["created_at"]) <= _time(job["started_at"])
            <= received <= logged <= _time(job["completed_at"])
            and logged < off - timedelta(minutes=5)
            and logged - received <= timedelta(minutes=1)):
        raise ValueError("RECEIPT_LOG_CHRONOLOGY_INVALID")
    return r


def match_private_receipt(frozen, doc, receipt):
    """Match an already API-verified receipt to the locally checked forecast."""
    received, off = _validate_receipt(receipt)
    earliest = min(_time(r.off_utc) for r in frozen.races)
    if (frozen.jurisdiction != "NAR"
            or receipt["blinded_digest"] != doc.get("blinded_digest")
            or receipt["race_day_jst"] != frozen.race_day_jst
            or receipt["frozen_races_declared"] != len(frozen.races)
            or off != earliest or _time(frozen.generated_utc) > received
            or _time(frozen.source_asof_utc) > _time(frozen.generated_utc)):
        raise ValueError("RECEIPT_PRIVATE_FORECAST_MISMATCH")
    return True


def _api(endpoint):
    prefix = f"repos/{_REPO}/actions/"
    if re.fullmatch(re.escape(prefix) + r"runs/[1-9][0-9]{0,19}", endpoint):
        phase = "RUN"
    elif re.fullmatch(re.escape(prefix) + r"runs/[1-9][0-9]{0,19}/jobs\?per_page=100", endpoint):
        phase = "JOBS"
    elif re.fullmatch(re.escape(prefix) + r"jobs/[1-9][0-9]{0,19}/logs", endpoint):
        phase = "LOG"
    else:
        raise ValueError("RECEIPT_API_ENDPOINT_INVALID")
    if phase == "LOG":
        # GitHub documents a 302 to a short-lived plain-text log URL.
        # curl follows HTTPS only, with no --location-trusted: the GitHub
        # Authorization header must not follow a cross-host redirect.
        token = os.environ.get("GH_TOKEN")
        if not token:
            raise ValueError("RECEIPT_API_TOKEN_MISSING")
        command = [
            "curl", "--fail", "--silent", "--location", "--max-redirs", "2",
            "--proto", "=https", "--proto-redir", "=https",
            "--max-time", "25", "--max-filesize", "2000000",
            "--header", "Accept: application/vnd.github+json",
            "--header", "Authorization: Bearer " + token,
            "--header", "X-GitHub-Api-Version: 2022-11-28",
            "https://api.github.com/" + endpoint,
        ]
    else:
        command = ["gh", "api", endpoint]
    try:
        return subprocess.check_output(command, text=True, encoding="utf-8",
                                       stderr=subprocess.PIPE, timeout=30)
    except subprocess.CalledProcessError:
        raise ValueError("RECEIPT_API_" + phase + "_FAILED") from None
    except subprocess.TimeoutExpired:
        raise ValueError("RECEIPT_API_" + phase + "_TIMEOUT") from None


_STATIC_RECEIPT_REASONS = frozenset({
    "RECEIPT_API_ENDPOINT_INVALID",
    "RECEIPT_API_TOKEN_MISSING",
    "RECEIPT_API_RUN_FAILED",
    "RECEIPT_API_RUN_TIMEOUT",
    "RECEIPT_API_JOBS_FAILED",
    "RECEIPT_API_JOBS_TIMEOUT",
    "RECEIPT_API_LOG_FAILED",
    "RECEIPT_API_LOG_TIMEOUT",
    "RECEIPT_TIME_NAIVE",
    "RECEIPT_CONTRACT_INVALID",
    "RECEIPT_TOO_LATE_OR_WRONG_DAY",
    "RECEIPT_HOSTED_RUN_NOT_VERIFIED",
    "RECEIPT_LOG_TOO_LARGE",
    "RECEIPT_LOG_MISSING_OR_AMBIGUOUS",
    "RECEIPT_LOG_CHRONOLOGY_INVALID",
    "RECEIPT_PRIVATE_FORECAST_MISMATCH",
    "RECEIPT_RUN_ID_INVALID",
    "RECEIPT_JOB_LIST_INCOMPLETE",
    "RECEIPT_JOB_AMBIGUOUS",
    "RECEIPT_JOB_ID_INVALID",
})


def _static_receipt_reason(exc):
    # Never expose raw provider responses, exception payloads or credentials.
    if isinstance(exc, ValueError) and str(exc) in _STATIC_RECEIPT_REASONS:
        return str(exc)
    if isinstance(exc, subprocess.TimeoutExpired):
        return "RECEIPT_API_TIMEOUT"
    if isinstance(exc, subprocess.CalledProcessError):
        return "RECEIPT_API_COMMAND_FAILED"
    if isinstance(exc, json.JSONDecodeError):
        return "RECEIPT_API_JSON_INVALID"
    if isinstance(exc, KeyError):
        return "RECEIPT_REQUIRED_FIELD_MISSING"
    return "RECEIPT_UNCLASSIFIED_HOLD"


def main(*, workflow=_WORKFLOW, job_name=_JOB, schema=_SCHEMA,
         validator=_validate_receipt):
    try:
        raw = os.environ["RECEIPT_RUN_ID"]
        if not re.fullmatch(r"[1-9][0-9]{0,19}", raw):
            raise ValueError("RECEIPT_RUN_ID_INVALID")
        run_id = int(raw)
        base = f"repos/{_REPO}/actions"
        run = json.loads(_api(f"{base}/runs/{run_id}"))
        jobs = json.loads(_api(f"{base}/runs/{run_id}/jobs?per_page=100"))
        if jobs["total_count"] != len(jobs["jobs"]):
            raise ValueError("RECEIPT_JOB_LIST_INCOMPLETE")
        matches = [j for j in jobs["jobs"] if j.get("name") == job_name]
        if len(matches) != 1:
            raise ValueError("RECEIPT_JOB_AMBIGUOUS")
        job = matches[0]
        if type(job.get("id")) is not int or job["id"] < 1:
            raise ValueError("RECEIPT_JOB_ID_INVALID")
        r = validate_hosted_run_receipt(run, job,
                    _api(f"{base}/jobs/{job['id']}/logs"), run_id=run_id, workflow=workflow, job_name=job_name,
                    schema=schema, validator=validator)
        print(json.dumps(r, sort_keys=True, separators=(",", ":")))
        return 0
    except Exception as exc:
        print("NAR_GITHUB_HOSTED_RECEIPT_HOLD")
        print("NAR_GITHUB_HOSTED_RECEIPT_STATIC_HOLD=" +
              _static_receipt_reason(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
