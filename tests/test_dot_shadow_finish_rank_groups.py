"""Paper-only finish rank group regression; no official data or fetches."""
import unittest

import pandas as pd

from horse_racing_predictions.residual_shadow_ledger import ResidualShadowLedger
from horse_racing_predictions.residual_v12_shadow import evaluate_shadow_results
from horse_racing_predictions.shadow_reconciliation import reconcile_pending_shadow_results


def predictions(*races):
    return pd.DataFrame([
        dict(race_id=r, horse_id=f"{r}-{p}", post_position=p,
             race_date="2026-01-01", observed_at="2026-01-01T00:00:00Z",
             scheduled_post_time="2026-01-01T00:10:00Z", decimal_odds=4.,
             market_probability=.25, residual_v12_probability=.25,
             overlay_ratio=0., fixed_gamma=4.)
        for r in races for p in (2, 4, 6, 8)
    ])


def ranks(race, *placements):
    return [(race, slot, rank) for slot, rank in zip((2, 4, 6, 8), placements)]


def results(*rows):
    return pd.DataFrame(rows, columns=["race_id", "post_position", "finish_position"],
                        dtype=object)


class ShadowRankGroupsTests(unittest.TestCase):
    def setUp(self):
        self.ledger = ResidualShadowLedger(":memory:")
        self.addCleanup(self.ledger.close)

    def test_direct_impossible_last_tie_and_overlap_never_become_evaluated(self):
        for bad in ((1, 2, 2, 3), (1, 2, 4, 4)):
            for reverse in (False, True):
                with self.subTest(bad=bad, reverse=reverse):
                    rows = [*ranks("BAD", *bad), *ranks("OK", 1, 2, 2, 4)]
                    report = evaluate_shadow_results(
                        predictions("BAD", "OK"), results(*(rows[::-1] if reverse else rows))
                    )
                    self.assertEqual((report["evaluated_races"], report["evaluated_rows"]), (1, 4))

    def test_inconsistent_fetch_preserves_sibling_and_correction_can_finish(self):
        self.ledger.record_predictions(predictions("BAD", "OK"))
        mixed = results(*ranks("BAD", 1, 2, 2, 3), *ranks("OK", 1, 2, 2, 4))
        before = mixed.copy(deep=True)
        report = reconcile_pending_shadow_results(self.ledger, result_fetcher=lambda _: (mixed, 0))
        self.assertEqual((report["status"], report["new_result_rows"]), ("partially_reconciled", 4))
        self.assertEqual(self.ledger.pending_race_ids(), ["BAD"])
        self.assertEqual(report["cumulative"]["evaluated_races"], 1)
        pd.testing.assert_frame_equal(mixed, before)
        corrected = results(*ranks("BAD", 1, 2, 2, 4))
        report = reconcile_pending_shadow_results(self.ledger, result_fetcher=lambda _: (corrected, 0))
        self.assertEqual((report["status"], report["new_result_rows"]), ("reconciled_all", 4))
        self.assertEqual(report["cumulative"]["evaluated_races"], 2)
        self.assertEqual(self.ledger.record_results(corrected), 0)

    def test_partial_batches_are_combined_without_double_counting_repeats(self):
        self.ledger.record_predictions(predictions("A"))
        first = results(("A", 8, 4), ("A", 4, 2))
        self.assertEqual(self.ledger.record_results(first), 2)
        before = self.ledger.cumulative_frame()
        self.assertEqual(self.ledger.record_results(results(("A", 2, 1), ("A", 6, 4))), 0)
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)
        self.assertEqual(self.ledger.record_results(results(("A", 2, 1), ("A", 4, 2), ("A", 6, 2))), 2)
        self.assertEqual(self.ledger.pending_race_ids(), [])
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_races"], 1)

    def test_gaps_can_still_fill_and_nonfinish_stays_pending(self):
        self.ledger.record_predictions(predictions("A"))
        self.assertEqual(self.ledger.record_results(results(*ranks("A", 1, None, 3, "取消"))), 2)
        self.assertEqual(self.ledger.pending_race_ids(), ["A"])
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_races"], 0)
        self.assertEqual(self.ledger.record_results(results(("A", 4, 2))), 1)
        self.assertEqual(self.ledger.pending_race_ids(), ["A"])

    def test_realistic_first_place_tie_is_stored_but_not_single_winner_scored(self):
        self.ledger.record_predictions(predictions("A"))
        table = results(*ranks("A", 1, 1, 3, 4))
        self.assertEqual(self.ledger.record_results(table), 4)
        self.assertEqual(self.ledger.pending_race_ids(), [])
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_races"], 0)
        self.assertEqual(evaluate_shadow_results(predictions("A"), table)["evaluated_races"], 0)

    def test_later_immutable_conflict_still_rolls_back_an_earlier_sibling(self):
        self.ledger.record_predictions(predictions("A", "B"))
        self.assertEqual(self.ledger.record_results(results(("B", 6, 3))), 1)
        before = self.ledger.cumulative_frame()
        table = results(*ranks("A", 1, 2, 2, 4), ("B", 6, 4))
        with self.assertRaisesRegex(ValueError, "immutable shadow result conflict"):
            self.ledger.record_results(table)
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)

    def test_old_impossible_ledger_data_is_not_rewritten_or_requeued(self):
        self.ledger.record_predictions(predictions("A"))
        for slot, rank in zip((2, 4, 6, 8), (1, 2, 2, 3)):
            self.ledger.conn.execute("UPDATE shadow_rows SET finish_position=? WHERE post_position=?",
                                     (rank, slot))
        self.ledger.conn.commit()
        before = self.ledger.cumulative_frame()
        self.assertEqual(self.ledger.pending_race_ids(), [])
        self.assertEqual(self.ledger.cumulative_summary()["evaluated_races"], 0)
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)


if __name__ == "__main__":
    unittest.main()
