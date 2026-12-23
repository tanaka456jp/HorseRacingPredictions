import argparse,ast,contextlib,io,json,os,pathlib,sys,types
from unittest.mock import patch
p=pathlib.Path('horse-cli-safe-20261223-1136/scripts/report_residual_v12_paper_evidence.py')
pkg=types.ModuleType("horse_racing_predictions")
m=types.ModuleType("horse_racing_predictions.residual_paper_evidence")
m.build_residual_v12_paper_evidence_report=lambda x:{'status':'insufficient_evidence','live_execution_enabled':False,'synthetic':True}
sys.modules[pkg.__name__]=pkg;sys.modules[m.__name__]=m
d={'__name__':'isolated_cli_review'};exec(compile(p.read_bytes(),'<candidate>', 'exec'),d)
main=d['main']; exclusive=d['_exclusive_report']; success=d['build_residual_v12_paper_evidence_report']; reports=[]
def capture(argv):
 with patch.object(sys,'argv',['cli']+argv), contextlib.redirect_stdout(io.StringIO()) as out:
  main();return out.getvalue()
with patch.dict(d,{'_exclusive_report':lambda *a:reports.append(a)}):
 text=capture(['--ledger','synthetic-ledger']); assert reports==[] and json.loads(text)['synthetic']
 text=capture(['--ledger','synthetic-ledger','--output','synthetic-report']);assert len(reports)==1 and (reports[0][0],reports[0][1])==('synthetic-report','synthetic-ledger') and json.loads(text)==json.loads(reports[0][2])
 assert not json.loads(text)['live_execution_enabled']
with patch.dict(d,{'build_residual_v12_paper_evidence_report':lambda _: {'measure':float('nan')},'_exclusive_report':lambda *a:(_ for _ in ()).throw(AssertionError)}):
 try:capture(['--ledger','synthetic-ledger','--output','synthetic-report']);raise AssertionError
 except ValueError:pass
with patch.dict(d,{'_exclusive_report':lambda *a:(_ for _ in ()).throw(OSError('write-not-confirmed'))}):
 with patch.object(sys,'argv',['cli','--output','synthetic-report']),contextlib.redirect_stdout(io.StringIO()) as o:
  try:main();raise AssertionError
  except OSError:assert o.getvalue()==''
with patch.object(os,'name','nt'):
 try:exclusive('synthetic-report','synthetic-ledger','data');raise AssertionError
 except ValueError as x:assert 'Anchored output unavailable' in str(x)
class F(io.StringIO):
 def write(self,*_): raise BrokenPipeError
with patch.dict(d,{'_exclusive_report':lambda *a:reports.append(a)}), patch.object(sys,'argv',['cli','--output','synthetic-report']),contextlib.redirect_stdout(F()):
 before=len(reports)
 try:main();raise AssertionError
 except BrokenPipeError:assert len(reports)==before+1
print("6 isolated synthetic control-flow properties: default no file, explicit echo equality, nonfinite rejection, write-error no stdout, unsupported-platform HOLD, stdout exception may follow completed file operation.")
