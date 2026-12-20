"""Read/write tests confined to synthetic throwaway SQLite, no provider/model."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pandas as pd

def load(path):
    helper=ModuleType("paper_fixture.residual_v12_shadow")
    helper.evaluate_shadow_results=lambda **kw: (_ for _ in ()).throw(AssertionError("No evaluation"))
    slots_spec = spec_from_file_location("paper_fixture.shadow_result_slots", path.with_name("shadow_result_slots.py"))
    slots = module_from_spec(slots_spec)
    slots_spec.loader.exec_module(slots)
    with patch.dict(sys.modules,{helper.__name__:helper, slots.__name__:slots}):
        spec=spec_from_file_location("paper_fixture.residual_shadow_ledger",path)
        m=module_from_spec(spec)
        spec.loader.exec_module(m)
        return m.ResidualShadowLedger

def predictions(*slots):
    return pd.DataFrame([dict(race_id=r,horse_id=h,post_position=p,race_date="2026-01-01",
        observed_at="2026-01-01T10:00:00+00:00",scheduled_post_time="2026-01-01T11:00:00+00:00",
        decimal_odds=2,market_probability=.4,residual_v12_probability=.4,overlay_ratio=0,fixed_gamma=4)
        for r,h,p in slots])

class Proof(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"fake.sqlite3"
        self.ledger=Ledger(self.path)
        self.addCleanup(self.ledger.close)

    def test_rank_and_unsettled_duplicate_hold_regardless_of_order(self):
        for unfinished in ("取消", "除外", None):
            for reverse in (False,True):
                with self.subTest(unfinished=unfinished,reverse=reverse):
                    with tempfile.TemporaryDirectory() as tmp:
                        ledger=Ledger(Path(tmp)/"synthetic.sqlite")
                        try:
                            ledger.record_predictions(predictions(("R","H1",1),("R","H2",2),("S","H3",1)))
                            pair=[dict(race_id="R",post_position=1,finish_position=v) for v in (1,unfinished)]
                            if reverse:pair.reverse()
                            other=[dict(race_id="R",post_position=2,finish_position=1),
                                   dict(race_id="S",post_position=1,finish_position=1)]
                            self.assertEqual(ledger.record_results(pd.DataFrame(pair+other)),2)
                            frame=ledger.cumulative_frame().set_index("horse_id")
                            self.assertTrue(pd.isna(frame.loc["H1","finish_position"]))
                            self.assertEqual(frame.loc["H2","finish_position"],1)
                            self.assertEqual(frame.loc["H3","finish_position"],1)
                            self.assertEqual(ledger.pending_race_ids(),["R"])
                        finally:ledger.close()

    def test_exact_and_rank_to_rank_duplicates_keep_existing_hold_policy(self):
        l=self.ledger
        l.record_predictions(predictions(("R","H1",1),("R","H2",2),("R","H3",3)))
        reads=pd.DataFrame([dict(race_id="R",post_position=p,finish_position=v)
                            for p,v in [(1,1),(1,"1.0"),(2,1),(2,2),(3,1)]])
        self.assertEqual(l.record_results(reads),1)
        frame=l.cumulative_frame().set_index("horse_id")
        self.assertTrue(pd.isna(frame.loc["H1","finish_position"]))
        self.assertTrue(pd.isna(frame.loc["H2","finish_position"]))
        self.assertEqual(frame.loc["H3","finish_position"],1)

    def test_mixed_duplicate_does_not_erase_settled_result(self):
        l=self.ledger
        l.record_predictions(predictions(("R","H1",1)))
        def result(*values):
            return pd.DataFrame([dict(race_id="R",post_position=1,finish_position=v) for v in values])
        self.assertEqual(l.record_results(result(2)),1)
        self.assertEqual(l.record_results(result(3,"取消")),0)
        self.assertEqual(l.cumulative_frame()["finish_position"].tolist(),[2])

    def test_duplicate_race_post_rollback(self):
        with self.assertRaisesRegex(ValueError,"ambiguous horse identity"):
            self.ledger.record_predictions(predictions(("R","H1",1),("R","H2",1)))
        self.assertTrue(self.ledger.cumulative_frame().empty)

    def test_legacy_collision_blocks_all_finishes(self):
        l=self.ledger
        l.record_predictions(predictions(("R","H1",1),("R","H2",2)))
        with l.conn:
            l.conn.execute("insert into shadow_rows select race_id,'H2-copy',post_position,race_date,observed_at,"
                "scheduled_post_time,decimal_odds,market_probability,residual_v12_probability,overlay_ratio,"
                "fixed_gamma,finish_position from shadow_rows where horse_id='H2'")
        frame=pd.DataFrame([dict(race_id="R",post_position=1,finish_position=2),
                            dict(race_id="R",post_position=2,finish_position=1)])
        with self.assertRaisesRegex(ValueError,"ambiguous horse identity"):
            l.record_results(frame)
        self.assertTrue(l.cumulative_frame()["finish_position"].isna().all())

    def test_same_post_different_races_and_replay_remain_valid(self):
        p=predictions(("R","H1",1),("S","H1",1))
        self.assertEqual(self.ledger.record_predictions(p),2)
        self.assertEqual(self.ledger.record_predictions(p),0)
        r=pd.DataFrame([dict(race_id="R",post_position=1,finish_position=2)])
        self.assertEqual(self.ledger.record_results(r),1)
        self.assertEqual(self.ledger.record_results(r),0)

    def test_concurrent_duplicate_leaves_one_horse_identity(self):
        barrier=Barrier(2,timeout=5)
        def try_save(h):
            ledger=Ledger(self.path)
            try:
                barrier.wait()
                return ledger.record_predictions(predictions(("R",h,1)))
            except ValueError as e:
                if str(e)!="ambiguous horse identity for shadow race/post":raise
                return "HOLD"
            finally:
                ledger.close()
        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(workers.map(try_save,("H1","H2")),[1,"HOLD"])
        self.assertEqual(len(self.ledger.cumulative_frame()),1)

    def test_invalid_or_naive_clock_is_not_persisted(self):
        for field in ("observed_at", "scheduled_post_time"):
            for value in (None, "NaT", "invalid", "2026-01-01T10:00:00",
                          "10:00Z", "01-01T10:00:00+00:00",
                          "2026-01-01T10:00:00+00:90",
                          "2026-01-01T10:00:00+0090",
                          "2026-01-01T10:00:00-00:00",
                          "2026-01-01T10:00:00-0000", 1700000000):
                with self.subTest(field=field, value=value):
                    frame = predictions(("R", "H", 1))
                    frame.loc[0, field] = value
                    with self.assertRaisesRegex(ValueError, "valid explicit offset"):
                        self.ledger.record_predictions(frame)
                    self.assertTrue(self.ledger.cumulative_frame().empty)

    def test_equal_or_late_joins_roll_back_every_candidate_in_batch(self):
        for observed in ("2026-01-01T11:00:00+00:00",
                         "2026-01-01T20:00:00+09:00",
                         "2026-01-01T11:01:00+00:00"):
            with self.subTest(observed=observed):
                frame = predictions(("R", "H1", 1), ("R", "H2", 2))
                frame.loc[1, "observed_at"] = observed
                with self.assertRaisesRegex(ValueError, "precede scheduled post"):
                    self.ledger.record_predictions(frame)
                self.assertTrue(self.ledger.cumulative_frame().empty)

    def test_valid_mixed_offset_and_existing_replay_stay_stable(self):
        frame = predictions(("R", "H1", 1))
        frame.loc[0, "observed_at"] = "2026-01-01T19:59:59+09:00"
        self.assertEqual(self.ledger.record_predictions(frame), 1)
        self.assertEqual(self.ledger.record_predictions(frame), 0)
        evidence = self.ledger.cumulative_frame().iloc[0]
        self.assertEqual(evidence["observed_at"], "2026-01-01T19:59:59+09:00")
        self.assertEqual(evidence["scheduled_post_time"], "2026-01-01T11:00:00+00:00")

    def test_typed_timestamp_with_offset_remains_supported(self):
        frame = predictions(("R", "H1", 1))
        frame["observed_at"] = pd.to_datetime(frame["observed_at"], utc=True)
        frame["scheduled_post_time"] = pd.to_datetime(frame["scheduled_post_time"], utc=True)
        self.assertEqual(self.ledger.record_predictions(frame), 1)

    def test_fractional_post_is_not_truncated(self):
        with self.assertRaisesRegex(ValueError,"invalid integral"):
            self.ledger.record_predictions(predictions(("R","H1",1.5)))
        self.assertTrue(self.ledger.cumulative_frame().empty)

    def test_zero_or_negative_post_rolls_back_the_batch(self):
        for bad in (0, -1, "-0", "-2.0"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "invalid integral"):
                    self.ledger.record_predictions(predictions(("R","H1",1),("R","H2",bad)))
                self.assertTrue(self.ledger.cumulative_frame().empty)

    def test_nonpositive_result_is_not_settled_or_partly_applied(self):
        l = self.ledger
        l.record_predictions(predictions(("R","H1",1),("R","H2",2)))
        for post, finish in ((2,0),(2,-1),(0,1),(-1,1)):
            with self.subTest(post=post,finish=finish):
                r = pd.DataFrame([dict(race_id="R",post_position=1,finish_position=1),
                                  dict(race_id="R",post_position=post,finish_position=finish)])
                with self.assertRaisesRegex(ValueError, "invalid integral"):
                    l.record_results(r)
                self.assertTrue(l.cumulative_frame()["finish_position"].isna().all())

    def test_dead_heat_and_unsettled_label_remain_distinct(self):
        l = self.ledger
        l.record_predictions(predictions(("R","H1",1),("R","H2",2),("R","H3",3)))
        r = pd.DataFrame([dict(race_id="R",post_position=1,finish_position=1),
                          dict(race_id="R",post_position=2,finish_position="1.0"),
                          dict(race_id="R",post_position=3,finish_position="取消")])
        self.assertEqual(l.record_results(r),2)
        self.assertEqual(l.pending_race_ids(),["R"])
        self.assertEqual(l.cumulative_frame()["finish_position"].dropna().tolist(),[1,1])

if __name__=="__main__":
    Ledger=load(Path(sys.argv.pop(1)))
    unittest.main()
