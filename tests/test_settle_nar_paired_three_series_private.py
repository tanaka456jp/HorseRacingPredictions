"""Synthetic matched official settlement; no real racing data."""
from datetime import timedelta
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import settle_nar_paired_three_series_private as M
import freeze_nar_paired_three_series_private as F
from test_freeze_nar_paired_three_series_private import stage
from test_settle_future_nar_catboost_from_official_zip_private import (
    completed_zip, RELEASE, RECEIVED,
)
from test_freeze_nar_partial_catboost_daily_private import GEN


def prepared(tmp_path, monkeypatch):
    target = stage(tmp_path, monkeypatch)
    summary = F.freeze(tmp_path, clock=lambda: GEN)
    inbox = target.parent / "postevent-inbox"
    inbox.mkdir()
    path = inbox / f"20261110_{int(RELEASE.timestamp())}_race.zip"
    path.write_bytes(completed_zip())
    receipt = {
        "schema": "NAR.GitHubHostedPairedThreeSeriesReceipt.v1",
        "blinded_digest": summary["blinded_digest"],
        "race_day_jst": summary["race_day_jst"],
        "earliest_off_utc": summary["earliest_off_utc"],
        "frozen_races_declared": summary["races"],
        "github_hosted_observed_utc": (GEN + timedelta(minutes=1)).isoformat(),
    }
    return path, receipt, target


def test_same_two_races_for_all_three_series(tmp_path, monkeypatch):
    path, receipt, _ = prepared(tmp_path, monkeypatch)
    result = M.settle(tmp_path, path.name, receipt=receipt, now=RECEIVED)
    assert result["settled_races"] == result["frozen_races"] == 2
    assert len(result["series"]) == 3
    for value in result["series"].values():
        assert value["win_hits"] == 2
        assert value["paper_stake_yen"] == 200
        assert value["paper_return_yen"] == 700
        assert value["gross_paper_return_ratio"] == 3.5
        assert value["net_paper_roi"] == 2.5
    assert not result["independent_receipt_origin_verified"]
    assert not result["positive_ev_proven"]


@pytest.mark.parametrize("kind", ["dnf", "dead_heat"])
def test_resolved_exceptions_preserve_all_series_denominators(tmp_path, monkeypatch, kind):
    path, receipt, _ = prepared(tmp_path, monkeypatch)
    path.write_bytes(completed_zip(**{kind: True}))
    result = M.settle(tmp_path, path.name, receipt=receipt, now=RECEIVED)
    assert result["settled_races"] == 2
    assert all(row["paper_stake_yen"] == 200 for row in result["series"].values())


@pytest.mark.parametrize("kind", ["scratch", "payout_mismatch", "invalid_tie"])
def test_invalid_official_result_holds_all_three_series(tmp_path, monkeypatch, kind):
    path, receipt, _ = prepared(tmp_path, monkeypatch)
    path.write_bytes(completed_zip(**{kind: True}))
    with pytest.raises(ValueError):
        M.settle(tmp_path, path.name, receipt=receipt, now=RECEIVED)


def test_tampered_frozen_file_and_late_receipt_hold(tmp_path, monkeypatch):
    path, receipt, target = prepared(tmp_path, monkeypatch)
    late = dict(receipt, github_hosted_observed_utc=receipt["earliest_off_utc"])
    with pytest.raises(ValueError, match="CHRONOLOGY"):
        M.settle(tmp_path, path.name, receipt=late, now=RECEIVED)
    record = json.loads(target.read_text(encoding="utf-8"))
    record["payload_PRIVATE"]["fixed_career_baseline_PRIVATE"][0]["outsider"] = "99"
    target.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="COMMITMENT"):
        M.settle(tmp_path, path.name, receipt=receipt, now=RECEIVED)
