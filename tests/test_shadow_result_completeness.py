"""Synthetic post-event completeness checks only: no model or official feed."""
import unittest

import pandas as pd

from horse_racing_predictions.residual_v12_shadow import evaluate_shadow_results


def predictions(*races):
    return pd.DataFrame(
        [dict(race_id=r, post_position=p, market_probability=.5,
              residual_v12_probability=.5) for r in races for p in (1, 2)]
    )


def results(*rows):
    return pd.DataFrame(
        rows, columns=["race_id", "post_position", "finish_position"],
        dtype=object,
    )


class DirectShadowResultCompleteness(unittest.TestCase):
    def test_nonintegral_or_boolean_slot_is_never_joined(self):
        for slot in (1.75, "1.75", True, 0, -1):
            with self.subTest(slot=slot):
                with self.assertRaisesRegex(ValueError, "post_position"):
                    evaluate_shadow_results(
                        predictions("A"), results(("A", slot, 1), ("A", 2, 2))
                    )

    def test_invalid_rank_cannot_count_as_a_settled_loser(self):
        for rank in (0, -2, 1.5, "2.3", True):
            with self.subTest(rank=rank):
                with self.assertRaisesRegex(ValueError, "finish_position"):
                    evaluate_shadow_results(
                        predictions("A"), results(("A", 1, 1), ("A", 2, rank))
                    )

    def test_missing_or_cancelled_rank_keeps_race_unsettled(self):
        for rank in (None, pd.NA, "", "取消", "除外"):
            with self.subTest(rank=rank):
                report = evaluate_shadow_results(
                    predictions("A"), results(("A", 1, 1), ("A", 2, rank))
                )
                self.assertEqual(report["status"], "pending_complete_results")
                self.assertEqual(report["evaluated_races"], 0)
                self.assertNotIn("market_quality", report)

    def test_conflicting_duplicate_and_reverse_order_are_unsettled(self):
        rows = (("A", 1, 1), ("A", 2, 2), ("A", 2, "取消"))
        for ordered in (rows, tuple(reversed(rows))):
            with self.subTest(ordered=ordered):
                report = evaluate_shadow_results(predictions("A"), results(*ordered))
                self.assertEqual(report["evaluated_rows"], 0)
                self.assertNotIn("market_quality", report)

    def test_complete_sibling_is_evaluated_and_input_is_not_rewritten(self):
        table = results(("A", 1, 1), ("A", 2, None), ("B", "1", "1.0"), ("B", "2", "2"))
        original = table.copy(deep=True)
        report = evaluate_shadow_results(predictions("A", "B"), table)
        self.assertEqual((report["status"], report["evaluated_races"], report["evaluated_rows"]),
                         ("evaluated", 1, 2))
        self.assertEqual(report["market_quality"]["brier"], .25)
        pd.testing.assert_frame_equal(table, original)

    def test_dead_heat_remains_outside_the_single_winner_metric(self):
        report = evaluate_shadow_results(predictions("A"), results(("A", 1, 1), ("A", 2, 1)))
        self.assertEqual(report["status"], "pending_complete_results")
        self.assertEqual(report["evaluated_rows"], 0)


if __name__ == "__main__":
    unittest.main()
