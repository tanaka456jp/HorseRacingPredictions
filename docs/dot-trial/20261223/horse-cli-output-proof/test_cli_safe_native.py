import os,json,sys,sqlite3,subprocess,tempfile,unittest
from pathlib import Path
from horse_racing_predictions.ledger import Ledger
class CLI(unittest.TestCase):
 def setUp(self):self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.root=Path(self.t.name);self.ledger=self.root/'ledger.sqlite3';Ledger(self.ledger).close();self.original=self.ledger.read_bytes()
 def run_cli(self,*args):
  return subprocess.run([sys.executable,'scripts/report_residual_v12_paper_evidence.py','--ledger',str(self.ledger),*map(str,args)],cwd=Path(__file__).parent,env=dict(os.environ,PYTHONPATH='src',PYTHONDONTWRITEBYTECODE='1'),capture_output=True)
 def assert_ledger(self):self.assertEqual(self.ledger.read_bytes(),self.original)
 def test_stdout(self):
  before=set(self.root.iterdir());r=self.run_cli();self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout)['status'],'insufficient_evidence');self.assertEqual(set(self.root.iterdir()),before);self.assert_ledger()
 def test_unique_new_file_and_duplicate(self):
  p=self.root/'架空 #%25.json';r=self.run_cli('--output',p);self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout),json.loads(p.read_bytes()));before=p.read_bytes();r2=self.run_cli('--output',p);self.assertNotEqual(r2.returncode,0);self.assertEqual(p.read_bytes(),before);self.assert_ledger()
 def test_ledger_and_aliases(self):
  hard=self.root/'hardlink.json';os.link(self.ledger,hard);symlink=self.root/'symlink.json';symlink.symlink_to(self.ledger)
  for target in (self.ledger,hard,symlink):
   with self.subTest(target=target.name):self.assertNotEqual(self.run_cli('--output',target).returncode,0);self.assert_ledger()
 def test_future_sidecars(self):
  for suffix in ('-wal','-shm','-journal'):
   with self.subTest(suffix=suffix):
    p=Path(str(self.ledger)+suffix);self.assertFalse(p.exists());self.assertNotEqual(self.run_cli('--output',p).returncode,0);self.assertFalse(p.exists());self.assert_ledger()
 def test_existing_unrelated_and_nonexistent_parent(self):
  p=self.root/'existing.json';p.write_text('KEEP');self.assertNotEqual(self.run_cli('--output',p).returncode,0);self.assertEqual(p.read_text(),'KEEP');q=self.root/'absent'/'new.json';self.assertNotEqual(self.run_cli('--output',q).returncode,0);self.assertFalse(q.parent.exists());self.assert_ledger()
 def test_parent_symlink_and_lexical_escape(self):
  real=self.root/'real';real.mkdir();link=self.root/'link';link.symlink_to(real,target_is_directory=True)
  for p in (link/'output.json',real/'..'/'output.json'):
   with self.subTest(p=str(p)):self.assertNotEqual(self.run_cli('--output',p).returncode,0);self.assertFalse(p.exists());self.assert_ledger()
if __name__=='__main__':unittest.main()
