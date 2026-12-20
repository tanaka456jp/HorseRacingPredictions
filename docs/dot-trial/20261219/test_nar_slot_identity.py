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
    with patch.dict(sys.modules,{helper.__name__:helper}):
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

    def test_fractional_post_is_not_truncated(self):
        with self.assertRaisesRegex(ValueError,"invalid integral"):
            self.ledger.record_predictions(predictions(("R","H1",1.5)))
        self.assertTrue(self.ledger.cumulative_frame().empty)

if __name__=="__main__":
    Ledger=load(Path(sys.argv.pop(1)))
    unittest.main()
