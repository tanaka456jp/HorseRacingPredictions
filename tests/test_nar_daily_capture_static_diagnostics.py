"""Offline-only diagnostics regression; no NAR request, no private data."""
import json
from pathlib import Path
import sys
import urllib.error

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import capture_nar_official_daily_preoff_once as M


@pytest.mark.parametrize("exc,expected", [
    (M.NarPreoffDailyHold("NAR_PREOFF_NOT_EARLY_ENOUGH"), "NAR_PREOFF_NOT_EARLY_ENOUGH"),
    (M.NarPreoffDailyHold("NAR_PREOFF_HORSE_RESULTS_OR_ROSTER_INVALID"),
     "NAR_PREOFF_HORSE_RESULTS_OR_ROSTER_INVALID"),
    (M.NarPreoffDailyHold("NAR_DAILY_PHASE_ALREADY_ATTEMPTED"), "NAR_DAILY_PHASE_ALREADY_ATTEMPTED"),
    (M.NarPreoffDailyHold("NAR_PRIVATE_SECRET_123"), "NAR_DAILY_UNCLASSIFIED_HOLD"),
    (urllib.error.HTTPError("https://example.invalid/private", 302, "secret", {}, None),
     "NAR_DAILY_HTTP_REDIRECT_HOLD"),
    (urllib.error.HTTPError("https://example.invalid/private", 403, "secret", {}, None),
     "NAR_DAILY_HTTP_ACCESS_HOLD"),
    (urllib.error.HTTPError("https://example.invalid/private", 429, "secret", {}, None),
     "NAR_DAILY_HTTP_RATE_LIMIT_HOLD"),
    (urllib.error.URLError("private secret"), "NAR_DAILY_NETWORK_HOLD"),
    (OSError("private secret"), "NAR_DAILY_PRIVATE_IO_HOLD"),
    (ValueError("private secret"), "NAR_DAILY_UNCLASSIFIED_HOLD"),
])
def test_capture_cli_reports_fixed_hold_without_private_payload(
    tmp_path, monkeypatch, capsys, exc, expected,
):
    def fail(**kwargs):
        raise exc
    monkeypatch.setattr(M, "capture_once", fail)
    monkeypatch.setattr(sys, "argv", ["capture", "--private-output-dir", str(tmp_path)])
    assert M.main() == 2
    raw = capsys.readouterr().out
    row = json.loads(raw)
    assert row["result"] == "HOLD"
    assert row["staticReason"] == expected
    assert row["source_bytes_uploaded"] is False
    assert row["positive_ev_proven"] is False
    assert "secret" not in raw.lower()
    assert "example.invalid" not in raw
