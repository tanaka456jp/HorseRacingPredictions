"""Offline PC2 paired research settlement. No provider access or real wagers.

The receipt is checked for consistency with the frozen digest and clock,
not independently authenticated here. Only aggregate metrics leave PC2.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from freeze_nar_paired_three_series_private import _read, _folder
from settle_future_nar_catboost_from_official_zip_private import _model_final_outcomes
from capture_nar_official_daily_preoff_once import validate_official_daily_race_zip
from horse_racing_predictions.nar_paired_future_comparison import verify_paired_commitment
from horse_racing_predictions.prospective_dual_model_shadow import FrozenShadowRace

_SCHEMA = "NAR.PC2.PairedThreeSeriesSettlement.v1"
_SERIES = ("fixed_career_baseline", "catboost_3_of_5", "catboost_reviewed_5_feature")


def _time(raw):
    value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if value.utcoffset() is None:
        raise ValueError("PAIRED_SETTLEMENT_NAIVE_TIME")
    return value.astimezone(timezone.utc)


def _snapshot(row):
    return FrozenShadowRace(
        race_id=row["race_id"], off_utc=row["off_utc"],
        roster=tuple(row["roster"]), top3=tuple(row["top3"]),
        outsider=row["outsider"], top1_probability=row["top1_probability"])


def settle(root: Path, final_name: str, *, receipt: dict, now: datetime) -> dict:
    if (os.environ.get("COMPUTERNAME") != "DESKTOP-MVV1FD4"
            or not root.is_absolute() or now.utcoffset() is None):
        raise ValueError("PAIRED_SETTLEMENT_CONTEXT")
    match = re.fullmatch(r"([0-9]{8})_([1-9][0-9]{8,12})_race\.zip", final_name)
    if not match:
        raise ValueError("PAIRED_SETTLEMENT_FINAL_NAME")
    prefix = match[1]
    day = datetime.strptime(prefix, "%Y%m%d").date()
    released = datetime.fromtimestamp(int(match[2]), timezone.utc)
    _folder(root)
    folder = root / "nar-prospective-captures"
    inbox = folder / "postevent-inbox"
    _folder(folder)
    _folder(inbox)
    record = json.loads(_read(folder / f"{prefix}_NAR_paired_three_series_PRIVATE.json", 25_000_000))
    if (receipt.get("schema") != "NAR.GitHubHostedPairedThreeSeriesReceipt.v1"
            or not verify_paired_commitment(record, receipt.get("blinded_digest"))):
        raise ValueError("PAIRED_SETTLEMENT_COMMITMENT_OR_RECEIPT")
    payload = record["payload_PRIVATE"]
    partial = payload["catboost_3_of_5_PRIVATE"]
    full = payload["catboost_reviewed_5_feature_PRIVATE"]
    if any(partial[key] != full[key] for key in (
            "race_day_jst", "jurisdiction", "generated_utc", "source_asof_utc",
            "model_sha256_declared", "model_trained_through")):
        raise ValueError("PAIRED_SETTLEMENT_COHORT")
    races = tuple(_snapshot(row) for row in partial["races"])
    full_races = tuple(_snapshot(row) for row in full["races"])
    baseline = payload["fixed_career_baseline_PRIVATE"]
    if (partial["race_day_jst"] != day.isoformat() or partial["jurisdiction"] != "NAR"
            or not races or len(races) != len(full_races) or len(races) != len(baseline)):
        raise ValueError("PAIRED_SETTLEMENT_COHORT")
    earliest = min(_time(r.off_utc) for r in races)
    last = max(_time(r.off_utc) for r in races)
    witness = _time(receipt["github_hosted_observed_utc"])
    if (receipt["race_day_jst"] != day.isoformat()
            or type(receipt["frozen_races_declared"]) is not int
            or receipt["frozen_races_declared"] != len(races)
            or _time(receipt["earliest_off_utc"]) != earliest
            or not _time(partial["source_asof_utc"]) <= _time(partial["generated_utc"]) <= witness
            or witness >= earliest - timedelta(minutes=5)
            or released < last + timedelta(minutes=20) or released > now
            or now - released > timedelta(minutes=40)):
        raise ValueError("PAIRED_SETTLEMENT_CHRONOLOGY")
    originals = list(folder.glob(f"{prefix}_????????T??????Z_race.zip"))
    if len(originals) != 1:
        raise ValueError("PAIRED_SETTLEMENT_SOURCE_MISSING")
    preoff = _read(originals[0], 18_000_000)
    if sha256(preoff).hexdigest() != payload["source_sha256_PRIVATE"]["official_preoff_zip"]:
        raise ValueError("PAIRED_SETTLEMENT_SOURCE_HASH")
    validate_official_daily_race_zip(preoff, race_day=day,
        host_captured_utc=_time(partial["source_asof_utc"]))
    outcomes = _model_final_outcomes(preoff, _read(inbox / final_name, 32*1024*1024),
        day=day, races=races, all_winner_payouts=True)
    totals = {name: dict(win_hits=0, podium_hits=0, outsider_hits=0,
                         paper_return_yen=0) for name in _SERIES}
    for a, b, c in zip(races, full_races, baseline):
        if (a.race_id != b.race_id or a.race_id != c["race_id"]
                or a.roster != b.roster or a.off_utc != b.off_utc):
            raise ValueError("PAIRED_SETTLEMENT_ROSTER")
        outcome = outcomes[a.race_id]
        ranks = outcome["finish_by_horse"]
        pays = outcome["official_win_payouts_per_100_yen"]
        for name, top, outsider in zip(_SERIES,
                (c["top3"], a.top3, b.top3), (c["outsider"], a.outsider, b.outsider)):
            if (len(top) != 3 or len(set(top)) != 3 or not set(top).issubset(ranks)
                    or outsider not in ranks or outsider in top):
                raise ValueError("PAIRED_SETTLEMENT_SELECTION")
            t = totals[name]
            t["win_hits"] += int(ranks[top[0]] == 1)
            t["podium_hits"] += sum(ranks[h] is not None and ranks[h] <= 3 for h in top)
            t["outsider_hits"] += int(ranks[outsider] is not None and ranks[outsider] <= 3)
            t["paper_return_yen"] += pays.get(top[0], 0)
    n = len(races)
    for t in totals.values():
        t.update(win_hit_rate=t["win_hits"]/n, podium_precision=t["podium_hits"]/(3*n),
                 outsider_hit_rate=t["outsider_hits"]/n, paper_stake_yen=100*n,
                 gross_paper_return_ratio=t["paper_return_yen"]/(100*n),
                 net_paper_roi=(t["paper_return_yen"]-100*n)/(100*n))
    return {"schema": _SCHEMA, "status": "COMPLETE_DESCRIPTIVE_RECEIPT_MATCH_ONLY",
            "race_day_jst": day.isoformat(), "frozen_races": n, "settled_races": n,
            "series": totals, "supplied_receipt_matches": True,
            "independent_receipt_origin_verified": False,
            "independent_source_authentication": False, "actual_bets": 0,
            "positive_ev_proven": False, "raw_source_uploaded": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private-root", type=Path, required=True)
    p.add_argument("--final-filename", required=True)
    args = p.parse_args()
    try:
        result = settle(args.private_root, args.final_filename,
                        receipt=json.loads(os.environ["NAR_PAIRED_RECEIPT_JSON"]),
                        now=datetime.now(timezone.utc))
    except Exception:
        print(json.dumps({"schema": _SCHEMA, "status": "HOLD_UNRESOLVED_PAIRED_SETTLEMENT",
                          "series": None, "actual_bets": 0, "positive_ev_proven": False}))
        return 2
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
