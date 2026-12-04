"""Tree-copy first-party common.process family: synthetic children only."""
from pathlib import Path
import contextlib,importlib.util,json,os,signal,subprocess,sys,tempfile,threading,time,unittest
from unittest import mock
HERE=Path(__file__).resolve().parent;spec=importlib.util.spec_from_file_location('common_candidate',HERE/'reused-sdk-crypto/common.py');C=importlib.util.module_from_spec(spec);spec.loader.exec_module(C)
spec=importlib.util.spec_from_file_location('common_guard_controller',HERE/'native-controller.py');NC=importlib.util.module_from_spec(spec);spec.loader.exec_module(NC)
OBSERVATIONS=[]
FAMILY="import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'])\ntime.sleep(30)\n"
def command(code):return [sys.executable,'-I','-B','-c',code]
class CommonLifecycle(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory(prefix='checktrail-common-fixed-');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.out=self.root/'one'
 def receipt(self):
  row=json.loads(self.out.with_suffix('.receipt.json').read_bytes());OBSERVATIONS.append(row);return row
 def test_fast_zero_no_group_signal_after_reap_and_exact_cap_near_miss(self):
  with mock.patch.object(C.os,'killpg',side_effect=AssertionError('no signals after reap')):row,path=C.process(command('import os;os.write(1,b"x"*64)'),self.out,time.monotonic()+5,cap=64)
  self.assertEqual(0,row['exitCode']);self.assertIsNone(row['reason']);self.assertEqual(b'x'*64,path.read_bytes());self.assertTrue(row['ownedProcessCleanup']['complete']);self.assertEqual([],row['ownedProcessCleanup']['signals']);self.assertFalse(self.out.with_suffix('.stderr').exists());self.receipt()
 def test_nonzero_exit_is_retained_and_not_relabelled_success(self):
  row,_=C.process(command('import sys;sys.exit(7)'),self.out,time.monotonic()+5);self.assertEqual(7,row['exitCode']);self.assertEqual(7,row['originalExitCodeBeforeCleanup']);self.assertIsNone(row['reason']);self.assertTrue(row['ownedProcessCleanup']['complete']);self.receipt()
 def test_deadline_denied_group_signal_preserves_primary_and_cleanup_errors(self):
  with mock.patch.object(C.os,'killpg',side_effect=PermissionError(1,'synthetic denied group')):row,_=C.process(command('import time;time.sleep(2)'),self.out,time.monotonic()+.05)
  self.assertIsNotNone(row['reason']);self.assertEqual('owned command deadline',row['primaryFailure']['reason']);self.assertIsNone(row['originalExitCodeBeforeCleanup']);cleanup=row['ownedProcessCleanup'];self.assertTrue(cleanup['leaderReaped']);self.assertTrue(cleanup['groupAbsent']);self.assertTrue(cleanup['complete']);self.assertTrue(any(e['type']=='PermissionError' for e in cleanup['errors']));self.receipt()
 def test_output_bound_denied_group_signal_preserves_refusal_and_accounting(self):
  with mock.patch.object(C.os,'killpg',side_effect=PermissionError(1,'synthetic denied group')):
   with self.assertRaisesRegex(C.Refusal,'owned command incomplete'):C.process(command('import os,time;os.write(1,b"x"*1000);time.sleep(2)'),self.out,time.monotonic()+5,cap=64)
  row=self.receipt();self.assertEqual('terminal command output bound',row['reason']);self.assertEqual('owned command output bound',row['primaryFailure']['reason']);self.assertTrue(row['ownedProcessCleanup']['complete']);self.assertGreater(row['stdoutBytes'],64)
 def test_unknown_group_query_never_grants_signal_but_reaps_child(self):
  with mock.patch.object(C,'owned_group_frame',side_effect=OSError(5,'synthetic unavailable')),mock.patch.object(C.os,'killpg',side_effect=AssertionError('no unknown-group signal')):
   with self.assertRaisesRegex(C.Refusal,'cleanup incomplete'):C.process(command('import time;time.sleep(2)'),self.out,time.monotonic()+.05)
  row=self.receipt();cleanup=row['ownedProcessCleanup'];self.assertTrue(cleanup['leaderReaped']);self.assertFalse(cleanup['complete']);self.assertTrue(cleanup['ownershipUnknown']);self.assertEqual('owned command deadline',row['primaryFailure']['reason'])
 def test_reused_group_after_reap_is_never_signalled(self):
  count=0
  def observe(pid,timeout):
   nonlocal count
   count+=1
   return {'pgid':pid,'members':[{'pid':pid+10000,'ppid':1,'pgid':pid,'sid':pid,'sidStatus':'observed','uid':os.getuid(),'state':'S'}] if count==1 else []}
  with mock.patch.object(C,'owned_group_frame',side_effect=observe),mock.patch.object(C.os,'killpg',side_effect=AssertionError('no reused-group signal')):
   with self.assertRaisesRegex(C.Refusal,'cleanup incomplete'):C.process(command('pass'),self.out,time.monotonic()+5)
  row=self.receipt();self.assertEqual(0,row['originalExitCodeBeforeCleanup']);self.assertEqual(0,row['exitCode']);self.assertFalse(row['ownedProcessCleanup']['complete']);self.assertTrue(row['ownedProcessCleanup']['ownershipUnknown']);self.assertEqual([],row['ownedProcessCleanup']['signals']);self.assertEqual('owned command cleanup incomplete',row['reason'])
 def test_two_live_same_session_members_are_observed_and_reaped(self):
  code="import os,signal,subprocess,sys,time\nchild=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(5)'])\ndef stop(*args):\n try:os.kill(child.pid,signal.SIGTERM)\n except ProcessLookupError:pass\n try:os.waitpid(child.pid,0)\n except ChildProcessError:pass\n os._exit(0)\nsignal.signal(signal.SIGTERM,stop)\nos.write(1,b'x'*1000)\nos.waitpid(child.pid,0)\n"
  with self.assertRaisesRegex(C.Refusal,'owned command incomplete'):C.process(command(code),self.out,time.monotonic()+5,cap=64)
  row=self.receipt();cleanup=row['ownedProcessCleanup'];self.assertTrue(cleanup['leaderReaped']);self.assertTrue(cleanup['groupAbsent']);self.assertTrue(cleanup['complete']);self.assertTrue(any(len([m for m in frame['members'] if not m['state'].startswith('Z')])>=2 for frame in cleanup['observations']));self.assertTrue(any(s['kind']=='group' and s.get('sent') for s in cleanup['signals']));self.assertGreaterEqual(len([m for m in cleanup['observations'][0]['members'] if not m['state'].startswith('Z')]),2);self.assertTrue(all(m['uid']==os.getuid() and m['pgid']==cleanup['pid'] and m['sidStatus']=='observed' and m['sid']==cleanup['pid'] for m in cleanup['observations'][0]['members']))
 def test_foreign_uid_and_unknown_sid_do_not_grant_group_authority(self):
  for field,bad in [('uid',os.getuid()+1),('sidStatus','unavailable')]:
   with self.subTest(field=field):
    process=subprocess.Popen(command('import time;time.sleep(2)'),start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);original=C.owned_group_frame;first=True
    def observe(pid,timeout):
     nonlocal first
     frame=original(pid,timeout)
     if first:
      first=False
      for member in frame['members']:member[field]=bad
     return frame
    try:
     with mock.patch.object(C.os,'killpg',side_effect=AssertionError('foreign identity cannot signal')):cleanup=C.cleanup_owned(process,{os.getuid()},seconds=2,observer=observe)
     self.assertTrue(cleanup['leaderReaped']);self.assertFalse(cleanup['complete']);self.assertTrue(cleanup['ownershipUnknown'])
    finally:
     if process.poll() is None:process.kill();process.wait(timeout=2)
 def test_start_error_keeps_receipt_and_no_child_claim(self):
  with mock.patch.object(C.subprocess,'Popen',side_effect=OSError(2,'synthetic absent')):
   with self.assertRaisesRegex(C.Refusal,'incomplete'):C.process(command('pass'),self.out,time.monotonic()+5)
  row=self.receipt();self.assertEqual('FileNotFoundError',row['startOrSupervisionErrorType']);self.assertFalse(row['ownedChildStarted']);self.assertIsNone(row['ownedProcessCleanup']);self.assertEqual('FileNotFoundError',row['primaryFailure']['type'])
 def test_expired_admission_spawns_no_child(self):
  with mock.patch.object(C.subprocess,'Popen',side_effect=AssertionError('no child before admission')):
   with self.assertRaisesRegex(C.Refusal,'expired before start'):C.process(command('pass'),self.out,time.monotonic()-1)
  row=self.receipt();self.assertFalse(row['ownedChildStarted']);self.assertIsNone(row['exitCode'])
class CommonTermination(unittest.TestCase):
 """Real first-party families and a real runner SIGTERM to this process, guarded on common's own teardown marker."""
 def setUp(self):self.tmp=tempfile.TemporaryDirectory(prefix='checktrail-common-stop-');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.out=self.root/'node';self.spawned=[];self.original=C.subprocess.Popen
 def spawn(self,*a,**k):
  p=self.original(*a,**k)
  if k.get('start_new_session'):self.spawned.append(p)
  return p
 def guarded(self,deadline,patches=(),code=FAMILY):
  error=None;guard=None;previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with contextlib.ExitStack() as stack:
    stack.enter_context(mock.patch.object(C.subprocess,'Popen',side_effect=self.spawn))
    for target,name,value in patches:stack.enter_context(mock.patch.object(target,name,value))
    try:
     with NC.termination_unwinds(C.TEARDOWN) as guard:C.process(command(code),self.out,time.monotonic()+deadline)
    except BaseException as caught:error=caught
   gone=None
   if self.spawned:
    try:os.killpg(self.spawned[0].pid,0);gone=False
    except ProcessLookupError:gone=True
  finally:
   signal.signal(signal.SIGTERM,previous)
   for p in self.spawned:
    # An unreaped child still reserves its group ID; a reaped one proves nothing about that number.
    if p.returncode is None:
     with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(p.pid,signal.SIGKILL)
     p.wait(timeout=5)
  self.assertEqual(1,len(self.spawned));self.assertEqual([signal.SIGTERM],guard.received)
  return error,gone,json.loads(self.out.with_suffix('.receipt.json').read_bytes())
 def assert_settled(self,row,gone):
  cleanup=row['ownedProcessCleanup'];self.assertTrue(gone,'the utility session must be gone when the stop surfaces');self.assertTrue(cleanup['complete']);self.assertTrue(cleanup['groupAbsent']);self.assertFalse(cleanup['ownershipUnknown']);self.assertEqual(-signal.SIGTERM,self.spawned[0].returncode)
 def test_stop_during_the_spawn_handoff_still_owns_and_reaps_the_utility(self):
  def spawn(*a,**k):
   p=self.spawn(*a,**k)
   if k.get('start_new_session'):os.kill(os.getpid(),signal.SIGTERM)
   return p
  error=None;guard=None;previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
    try:
     with NC.termination_unwinds(C.TEARDOWN) as guard:C.process(command(FAMILY),self.out,time.monotonic()+20)
    except BaseException as caught:error=caught
   try:os.killpg(self.spawned[0].pid,0);gone=False
   except ProcessLookupError:gone=True
  finally:
   signal.signal(signal.SIGTERM,previous)
   for p in self.spawned:
    # An unreaped child still reserves its group ID; a reaped one proves nothing about that number.
    if p.returncode is None:
     with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(p.pid,signal.SIGKILL)
     p.wait(timeout=5)
  self.assertEqual(1,len(self.spawned));self.assertEqual([signal.SIGTERM],guard.received);self.assertIsInstance(error,C.Refusal)
  row=json.loads(self.out.with_suffix('.receipt.json').read_bytes());self.assert_settled(row,gone)
  self.assertEqual('RunnerTermination',row['spawnDeferredTermination']['type']);self.assertEqual('RunnerTermination',row['startOrSupervisionErrorType']);self.assertTrue(row['ownedChildStarted']);self.assertEqual(self.spawned[0].pid,row['ownedPID'])
 def test_first_stop_during_owned_cleanup_is_raised_after_the_receipt(self):
  real=C.owned_group_frame;seen=[]
  def frame(pid,timeout=1):
   seen.append(pid)
   if len(seen)==1:os.kill(os.getpid(),signal.SIGTERM)
   return real(pid,timeout=timeout)
  error,gone,row=self.guarded(.5,[(C,'owned_group_frame',frame)])
  self.assertIsInstance(error,NC.RunnerTermination);self.assert_settled(row,gone);self.assertGreaterEqual(len(seen),2)
  self.assertEqual('owned command deadline',row['primaryFailure']['reason']);self.assertEqual('RunnerTermination',row['deferredTermination']['type']);self.assertEqual('owned command deadline',row['reason'])
 def test_first_stop_during_the_receipt_write_revokes_completion_credit(self):
  real=C.deadline_receipt;writes=[]
  def receipt(*a,**k):
   writes.append(1)
   if len(writes)==1:os.kill(os.getpid(),signal.SIGTERM)
   return real(*a,**k)
  error=None;guard=None;previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with mock.patch.object(C,'deadline_receipt',receipt):
    try:
     with NC.termination_unwinds(C.TEARDOWN) as guard:C.process(command('print(137)'),self.out,time.monotonic()+20)
    except BaseException as caught:error=caught
  finally:signal.signal(signal.SIGTERM,previous)
  self.assertIsInstance(error,NC.RunnerTermination);self.assertEqual([signal.SIGTERM],guard.received)
  row=json.loads(self.out.with_suffix('.receipt.json').read_bytes());self.assertEqual(0,row['exitCode']);self.assertEqual('owned command stopped by runner termination',row['reason']);self.assertEqual('RunnerTermination',row['deferredTermination']['type']);self.assertTrue(row['ownedProcessCleanup']['complete'])
 def test_stop_while_the_utility_runs_unwinds_through_cleanup(self):
  threading.Timer(.5,os.kill,(os.getpid(),signal.SIGTERM)).start();started=time.monotonic()
  error,gone,row=self.guarded(20)
  self.assertIsInstance(error,C.Refusal);self.assertLess(time.monotonic()-started,8);self.assert_settled(row,gone);self.assertEqual('RunnerTermination',row['startOrSupervisionErrorType']);self.assertNotIn('deferredTermination',row)
if __name__=='__main__':unittest.main()
