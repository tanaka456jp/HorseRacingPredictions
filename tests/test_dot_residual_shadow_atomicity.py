"""Offline synthetic SQLite transactions; no race-feed or trading services."""
import sqlite3
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from horse_racing_predictions.residual_shadow_ledger import ResidualShadowLedger


def _predictions():
    return pd.DataFrame([
        {
            "race_id": "R1",
            "horse_id": "R1-1",
            "post_position": 1,
            "race_date": "2026-09-28",
            "observed_at": "2026-09-28T00:00:00+00:00",
            "scheduled_post_time": "2026-09-28T01:00:00+00:00",
            "decimal_odds": 2.0,
            "market_probability": 0.6,
            "residual_v12_probability": 0.65,
            "overlay_ratio": 0.0833333333333333,
            "fixed_gamma": 4.0,
        },
        {
            "race_id": "R1",
            "horse_id": "R1-2",
            "post_position": 2,
            "race_date": "2026-09-28",
            "observed_at": "2026-09-28T00:00:00+00:00",
            "scheduled_post_time": "2026-09-28T01:00:00+00:00",
            "decimal_odds": 4.0,
            "market_probability": 0.4,
            "residual_v12_probability": 0.35,
            "overlay_ratio": -0.125,
            "fixed_gamma": 4.0,
        },
    ])


def _results():
    return pd.DataFrame([
        {
            "race_id": "R1",
            "post_position": 1,
            "finish_position": 1,
        },
        {
            "race_id": "R1",
            "post_position": 2,
            "finish_position": 2,
        },
    ])


class AtomicShadowLedgerTests(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name)/"shadow.sqlite3"
        self.ledger=ResidualShadowLedger(self.path)
        self.addCleanup(self.ledger.close)

    def test_successful_batch_is_idempotent(self):
        self.assertEqual(self.ledger.record_predictions(_predictions()),2)
        self.assertEqual(self.ledger.record_predictions(_predictions()),0)
        self.assertEqual(self.ledger.record_results(_results()),2)
        self.assertEqual(self.ledger.record_results(_results()),0)
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_races"],1)

    def test_prediction_batch_conflict_rolls_back_earlier_insert(self):
        ledger=self.ledger
        self.assertEqual(ledger.record_predictions(_predictions()),2)
        first=_predictions().iloc[[0]].copy()
        first["race_id"]="R2"
        first["horse_id"]="R2-1"
        conflict=_predictions().iloc[[1]].copy()
        conflict["decimal_odds"]=4.2
        with self.assertRaisesRegex(ValueError,"immutable shadow prediction conflict"):
            ledger.record_predictions(pd.concat([first,conflict],ignore_index=True))
        self.assertEqual(set(ledger.cumulative_frame()["race_id"]),{"R1"})
        self.assertEqual(ledger.record_predictions(_predictions()),0)
        with sqlite3.connect(self.path) as other:
            self.assertEqual(other.execute("SELECT COUNT(*) FROM shadow_rows").fetchone()[0],2)

    def test_result_batch_conflict_rolls_back_earlier_update(self):
        ledger=self.ledger
        self.assertEqual(ledger.record_predictions(_predictions()),2)
        self.assertEqual(ledger.record_results(_results().iloc[[1]]),1)
        update=_results()
        update.loc[1,"finish_position"]=1  # A different rank still within the frozen field.
        with self.assertRaisesRegex(ValueError,"immutable shadow result conflict"):
            ledger.record_results(update)
        frame=ledger.cumulative_frame().set_index("post_position")
        self.assertTrue(pd.isna(frame.loc[1,"finish_position"]))
        self.assertEqual(frame.loc[2,"finish_position"],2)
        self.assertEqual(ledger.record_results(_results().iloc[[1]]),0)
        with sqlite3.connect(self.path) as other:
            self.assertEqual(other.execute("SELECT COUNT(*) FROM shadow_rows WHERE finish_position IS NOT NULL").fetchone()[0],1)

    def test_uncertain_numeric_result_does_not_update_earlier_rows(self):
        self.ledger.record_predictions(_predictions())
        for field, value in (("finish_position", "2.9"), ("post_position", "2.1"),
                             ("finish_position", "2.0000000000000001"),
                             ("finish_position", True), ("post_position", False),
                             ("finish_position", "Infinity"), ("finish_position", "9223372036854775808")):
            with self.subTest(field=field, value=value):
                update = _results().astype({field: object})
                update.loc[1, field] = value
                with self.assertRaisesRegex(ValueError, "invalid integral shadow result field: " + field):
                    self.ledger.record_results(update)
                self.assertTrue(self.ledger.cumulative_frame()["finish_position"].isna().all())

    def test_integer_strings_and_nonfinish_labels(self):
        self.ledger.record_predictions(_predictions())
        update = pd.DataFrame([
            {"race_id": "R1", "post_position": "1.0", "finish_position": "1.000"},
            {"race_id": "R1", "post_position": "2", "finish_position": "SCRATCHED"},
        ])
        self.assertEqual(self.ledger.record_results(update), 1)
        self.assertEqual(self.ledger.record_results(update), 0)
        self.assertEqual(self.ledger.pending_race_ids(), ["R1"])
        self.assertEqual(self.ledger.cumulative_frame().loc[0, "finish_position"], 1)


if __name__=="__main__":
    unittest.main()
