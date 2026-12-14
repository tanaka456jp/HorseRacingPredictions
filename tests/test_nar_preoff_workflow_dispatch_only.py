from pathlib import Path

WORKFLOW = Path(".github/workflows/nar-pc2-future-catboost-preoff-freeze-receipt.yml")


def test_preoff_pc2_workflow_is_explicit_dispatch_only():
    source = WORKFLOW.read_text(encoding="utf-8")
    triggers = source.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "\n  push:" not in "\n" + triggers
    assert "\n  schedule:" not in "\n" + triggers
    assert triggers.startswith("  workflow_dispatch:\n")
    assert "default: false" in triggers


def test_preoff_pc2_preserves_provider_and_concurrency_guards():
    source = WORKFLOW.read_text(encoding="utf-8")
    assert "github.event_name == 'workflow_dispatch' && inputs.single_official_roster_download_authorized" in source
    assert "cancel-in-progress: false" in source
    assert "NAR_DAILY_PHASE_ALREADY_ATTEMPTED" in source
    assert "PREOFF_RECEIPT_TOO_LATE_HOLD" in source
