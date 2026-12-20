"""Synthetic post-event completeness checks only: no model or official feed."""
import unittest

import pandas as pd

from horse_racing_predictions.residual_shadow_ledger import ResidualShadowLedger
from horse_racing_predictions.shadow_reconciliation import reconcile_pending_shadow_results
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

    def test_extra_ranked_slot_keeps_only_the_affected_race_pending(self):
        for extras in ([("A", 3, 3)], [("A", 3, 3), ("A", 3, "除外")]):
            with self.subTest(extras=extras):
                rows = [("A", 1, 1), ("A", 2, 2), *extras, ("B", 1, 1), ("B", 2, 2)]
                for ordered in (rows, list(reversed(rows))):
                    report = evaluate_shadow_results(predictions("A", "B"), results(*ordered))
                    self.assertEqual((report["evaluated_races"], report["evaluated_rows"]), (1, 2))

    def test_rank_outside_frozen_field_holds_only_affected_race(self):
        for rank in ("3", 99, "9223372036854775807"):
            with self.subTest(rank=rank):
                table = results(("A", 1, 1), ("A", 2, rank),
                                ("B", 1, 1), ("B", 2, 2))
                report = evaluate_shadow_results(predictions("A", "B"), table)
                self.assertEqual((report["evaluated_races"], report["evaluated_rows"]), (1, 2))

    def test_ranking_limit_counts_slots_instead_of_maximum_slot_number(self):
        sparse = predictions("A").assign(post_position=[3, 7])
        valid = evaluate_shadow_results(sparse, results(("A", 3, 2), ("A", 7, 1)))
        invalid = evaluate_shadow_results(sparse, results(("A", 3, 3), ("A", 7, 1)))
        self.assertEqual(valid["evaluated_rows"], 2)
        self.assertEqual(invalid["evaluated_rows"], 0)

    def test_cancelled_extra_slot_and_unknown_race_do_not_block_known_race(self):
        table = results(("A", 1, 1), ("A", 2, 2), ("A", 3, "取消"), ("X", 1, 1))
        report = evaluate_shadow_results(predictions("A"), table)
        self.assertEqual((report["evaluated_races"], report["evaluated_rows"]), (1, 2))


def ledger_predictions(*races):
    expected = predictions(*races)
    return expected.assign(
        horse_id=expected["race_id"] + expected["post_position"].astype(str),
        race_date="2026-09-28",
        observed_at="2026-09-28T10:00:00+09:00",
        scheduled_post_time="2026-09-28T11:00:00+09:00",
        decimal_odds=2., overlay_ratio=0., fixed_gamma=4.,
    )


class ScopedLedgerResultCompleteness(unittest.TestCase):
    def setUp(self):
        self.ledger = ResidualShadowLedger(":memory:")
        self.addCleanup(self.ledger.close)

    def test_result_fetch_cannot_settle_a_subset_and_does_not_block_a_sibling(self):
        self.ledger.record_predictions(ledger_predictions("A", "B"))
        table = results(("A", 1, 1), ("A", 2, 2), ("A", 3, 3), ("B", 1, 1), ("B", 2, 2))
        original = table.copy(deep=True)
        report = reconcile_pending_shadow_results(
            self.ledger, result_fetcher=lambda _: (table, 0)
        )
        self.assertEqual((report["status"], report["new_result_rows"], report["reconciled_races"]),
                         ("partially_reconciled", 2, 1))
        self.assertEqual(self.ledger.pending_race_ids(), ["A"])
        self.assertEqual(report["cumulative"]["evaluated_races"], 1)
        pd.testing.assert_frame_equal(table, original)
        report = reconcile_pending_shadow_results(
            self.ledger,
            result_fetcher=lambda _: (results(("A", 1, 1), ("A", 2, 2), ("A", 3, "取消")), 0),
        )
        self.assertEqual((report["status"], report["new_result_rows"]), ("reconciled_all", 2))

    def test_impossible_rank_is_not_written_and_corrected_response_can_reconcile(self):
        self.ledger.record_predictions(ledger_predictions("A", "B"))
        self.assertEqual(self.ledger.record_results(results(("A", 1, 1))), 1)
        before = self.ledger.cumulative_frame()
        table = results(("A", 2, 3), ("A", 2, None), ("B", 1, 1), ("B", 2, 2))
        report = reconcile_pending_shadow_results(self.ledger, result_fetcher=lambda _: (table, 0))
        self.assertEqual((report["status"], report["new_result_rows"]), ("partially_reconciled", 2))
        current = self.ledger.cumulative_frame()
        pd.testing.assert_frame_equal(current.loc[current["race_id"].eq("A")],
                                      before.loc[before["race_id"].eq("A")])
        self.assertEqual(self.ledger.record_results(results(("A", 2, 3))), 0)
        self.assertEqual(self.ledger.pending_race_ids(), ["A"])
        self.assertEqual(self.ledger.record_results(results(("A", 2, 2))), 1)
        self.assertEqual(self.ledger.pending_race_ids(), [])

    def test_duplicate_impossible_rank_holds_other_unwritten_results_in_its_race(self):
        self.ledger.record_predictions(ledger_predictions("A"))
        table = results(("A", 1, 1), ("A", 2, 3), ("A", 2, None))
        for order in (table, table.iloc[::-1]):
            with self.subTest(index=order.index.tolist()):
                self.assertEqual(self.ledger.record_results(order), 0)
                self.assertTrue(self.ledger.cumulative_frame()["finish_position"].isna().all())

    def test_scope_rejection_does_not_erase_previous_partial_evidence(self):
        self.ledger.record_predictions(ledger_predictions("A"))
        self.assertEqual(self.ledger.record_results(results(("A", 1, 1))), 1)
        before = self.ledger.cumulative_frame()
        table = results(("A", 2, 2), ("A", 3, 3), ("A", 3, None), ("X", 1, 1))
        self.assertEqual(self.ledger.record_results(table), 0)
        self.assertEqual(self.ledger.pending_race_ids(), ["A"])
        pd.testing.assert_frame_equal(self.ledger.cumulative_frame(), before)


if __name__ == "__main__":
    unittest.main()
