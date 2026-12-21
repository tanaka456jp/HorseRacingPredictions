"""Synthetic storage-order controls; no real races, predictions, or network."""
import unittest

import pandas as pd

from horse_racing_predictions.residual_shadow_ledger import ResidualShadowLedger


def predictions(race, *positions):
    return pd.DataFrame([
        dict(race_id=race, horse_id=f"{race}-synthetic-{p}", post_position=p,
             race_date="2000-01-02", observed_at="2000-01-02T00:00:00Z",
             scheduled_post_time="2000-01-02T01:00:00Z", decimal_odds=2.0,
             market_probability=0.5, residual_v12_probability=0.5,
             overlay_ratio=0.0, fixed_gamma=4.0)
        for p in positions
    ])


def results(race, *positions_and_placements):
    return pd.DataFrame([(race, p, rank) for p, rank in positions_and_placements],
                        columns=["race_id", "post_position", "finish_position"],
                        dtype=object)


class PaperPredictionRosterCutoffTests(unittest.TestCase):
    def setUp(self):
        self.ledger = ResidualShadowLedger(":memory:")
        self.addCleanup(self.ledger.close)
        self.original = predictions("SYN-A", 2, 4)
        self.assertEqual(self.ledger.record_predictions(self.original), 2)

    def test_partial_result_already_freezes_roster_for_this_ledger(self):
        self.assertEqual(self.ledger.record_results(results("SYN-A", (2, 1))), 1)
        original_state = self.ledger.cumulative_frame()
        with self.assertRaisesRegex(ValueError, "cannot extend shadow race roster after recorded results"):
            self.ledger.record_predictions(predictions("SYN-A", 6))
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), original_state)
        self.assertEqual(self.ledger.pending_race_ids(), ["SYN-A"])
        self.assertEqual(self.ledger.record_results(results("SYN-A", (4, 2))), 1)
        self.assertEqual(self.ledger.pending_race_ids(), [])
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_rows"], 2)

    def test_completed_roster_does_not_reopen_on_late_new_slot(self):
        self.assertEqual(self.ledger.record_results(results("SYN-A", (2, 1), (4, 2))), 2)
        before = self.ledger.cumulative_summary()
        with self.assertRaisesRegex(ValueError, "cannot extend shadow race roster after recorded results"):
            self.ledger.record_predictions(predictions("SYN-A", 6))
        self.assertEqual(self.ledger.pending_race_ids(), [])
        self.assertEqual(self.ledger.cumulative_summary(), before)

    def test_exact_replay_remains_idempotent_and_changes_stay_conflicts(self):
        self.assertEqual(self.ledger.record_results(results("SYN-A", (2, 1))), 1)
        before = self.ledger.cumulative_frame()
        self.assertEqual(self.ledger.record_predictions(self.original.iloc[::-1]), 0)
        edited = self.original.copy()
        edited.loc[0, "decimal_odds"] = 1.9
        with self.assertRaisesRegex(ValueError, "immutable shadow prediction conflict"):
            self.ledger.record_predictions(edited)
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)

    def test_first_valid_rank_is_local_to_the_affected_race(self):
        self.assertEqual(self.ledger.record_predictions(predictions("SYN-B", 1)), 1)
        self.assertEqual(self.ledger.record_results(results("SYN-A", (2, 1))), 1)
        self.assertEqual(self.ledger.record_predictions(predictions("SYN-B", 3, 7)), 2)
        self.assertEqual(self.ledger.record_predictions(predictions("SYN-C", 9)), 1)
        self.assertEqual(self.ledger.pending_race_ids(), ["SYN-A", "SYN-B", "SYN-C"])

    def test_unsettled_marker_or_rejected_roster_result_does_not_freeze(self):
        self.assertEqual(self.ledger.record_results(results("SYN-A", (2, "SCRATCHED"))), 0)
        self.assertEqual(self.ledger.record_results(results("SYN-A", (6, 1))), 0)
        self.assertEqual(self.ledger.record_predictions(predictions("SYN-A", 6)), 1)
        self.assertTrue(self.ledger.cumulative_frame()["finish_position"].isna().all())

    def test_mixed_prediction_batch_rolls_back_earlier_inserts(self):
        self.assertEqual(self.ledger.record_results(results("SYN-A", (4, 2))), 1)
        before = self.ledger.cumulative_frame()
        incoming = pd.concat([predictions("SYN-C", 3, 7), self.original,
                              predictions("SYN-A", 6)], ignore_index=True)
        with self.assertRaisesRegex(ValueError, "cannot extend shadow race roster after recorded results"):
            self.ledger.record_predictions(incoming)
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)
        self.assertEqual(self.ledger.record_predictions(predictions("SYN-C", 3, 7)), 2)


if __name__ == "__main__":
    unittest.main()
