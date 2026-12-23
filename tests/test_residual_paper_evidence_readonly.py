"""Synthetic-only file and transaction contracts for the evidence report.

No odds, race results, network requests, runner jobs or betting operations.
"""
import os
import sqlite3

import pytest

from horse_racing_predictions.ledger import Ledger
from horse_racing_predictions.residual_paper_evidence import (
    _ReadOnlyEvidenceSnapshot,
    build_residual_v12_paper_evidence_report,
)


def test_missing_ledger_does_not_initialize_an_empty_dataset(tmp_path):
    missing = tmp_path / "absent" / "not-created.sqlite3"
    with pytest.raises(FileNotFoundError):
        build_residual_v12_paper_evidence_report(missing)
    assert not missing.parent.exists()


@pytest.mark.parametrize("empty_file", [True, False])
def test_report_never_repairs_unknown_or_empty_database(tmp_path, empty_file):
    path = tmp_path / "synthetic.sqlite3"
    if empty_file:
        path.write_bytes(b"")
    else:
        conn = sqlite3.connect(path)
        try:
            conn.execute("CREATE TABLE synthetic_marker(id INTEGER)")
            conn.execute("INSERT INTO synthetic_marker VALUES (17)")
            conn.commit()
        finally:
            conn.close()
    before = path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError):
        build_residual_v12_paper_evidence_report(path)
    assert path.read_bytes() == before


def test_unusable_path_is_not_a_new_database(tmp_path):
    with pytest.raises(ValueError, match="existing regular file"):
        build_residual_v12_paper_evidence_report(tmp_path)


@pytest.mark.parametrize("name", ["sample #%25.sqlite3", "架空台帳.sqlite3"] +
                         ([] if os.name == "nt" else ["sample?mode=rw.sqlite3"]))
def test_existing_empty_valid_ledger_stays_valid_and_unchanged(tmp_path, name):
    path = tmp_path / name
    Ledger(path).close()  # Isolated setup only; reporting must not perform this step.
    before = path.read_bytes()
    report = build_residual_v12_paper_evidence_report(path)
    assert report["status"] == "insufficient_evidence"
    assert report["prospective_evaluated_races"] == 0
    assert report["automatic_live_promotion"] is False
    assert path.read_bytes() == before


def test_readonly_handle_rejects_writes(tmp_path):
    path = tmp_path / "read-only.sqlite3"
    Ledger(path).close()
    snap = _ReadOnlyEvidenceSnapshot(path)
    try:
        assert snap.conn.execute("PRAGMA query_only").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError):
            snap.conn.execute("CREATE TABLE must_not_exist(x INTEGER)")
    finally:
        snap.close()


def test_wal_snapshot_does_not_mix_two_committed_generations(tmp_path):
    path = tmp_path / "synthetic-wal.sqlite3"
    writer = sqlite3.connect(path)
    try:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() == "wal"
        writer.execute("CREATE TABLE generation(id INTEGER NOT NULL)")
        writer.execute("INSERT INTO generation VALUES (1)")
        writer.commit()
        first = _ReadOnlyEvidenceSnapshot(path)
        try:
            assert first.conn.execute("SELECT id FROM generation").fetchall() == [(1,)]
            writer.execute("INSERT INTO generation VALUES (2)")
            writer.commit()
            assert first.conn.execute("SELECT id FROM generation").fetchall() == [(1,)]
        finally:
            first.close()
        second = _ReadOnlyEvidenceSnapshot(path)
        try:
            assert second.conn.execute("SELECT id FROM generation ORDER BY id").fetchall() == [(1,), (2,)]
        finally:
            second.close()
    finally:
        writer.close()


def test_bootstrap_runs_after_reader_snapshot_is_closed(tmp_path, monkeypatch):
    from horse_racing_predictions import residual_paper_evidence as report_module

    path = tmp_path / "synthetic-rollback.sqlite3"
    Ledger(path).close()
    writer = sqlite3.connect(path, timeout=0)
    try:
        assert writer.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() == "delete"
        original = report_module._bootstrap_from_snapshot_rows
        reached = []

        def checked(rows):
            # A live reader would block this exclusive transaction in rollback mode.
            writer.execute("BEGIN EXCLUSIVE")
            writer.rollback()
            reached.append(True)
            return original(rows)

        monkeypatch.setattr(report_module, "_bootstrap_from_snapshot_rows", checked)
        report = build_residual_v12_paper_evidence_report(path)
        assert reached == [True]
        assert report["status"] == "insufficient_evidence"
    finally:
        writer.close()
