"""Real bounded synthetic child pipes/process family; Docker/source never executes."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

ROOT=Path(__file__).resolve().parent.parent
spec=importlib.util.spec_from_file_location('observer',ROOT/'scripts/producer-qualification/gcc-main05-observer.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
_carrier_spec=importlib.util.spec_from_file_location('carrier_cases',ROOT/'test/gcc-hosted-carrier-cases.py')
CARRIER_CASES=importlib.util.module_from_spec(_carrier_spec);_carrier_spec.loader.exec_module(CARRIER_CASES)
NAME='checktrail-gcc-native05-'+'a'*32
IDENTIFIER='b'*64
FOREIGN='f'*64
REAL_POPEN=subprocess.Popen
CHILD=r'''
import json,os,signal,subprocess,sys,time
from pathlib import Path
root=Path(sys.argv[1]);command=json.loads(sys.argv[2]);mode=sys.argv[3];token=sys.argv[5]
# Every hold below outlasts the observer's longest cutoff (a 3.7 s budget, a 1 s
# TERM grace, then KILL) by several seconds and still ends on its own.
HOLD=12
# The descendant marks a natural end, so a cutoff that missed it cannot pass as one that stopped it.
DESCENDANT='import sys,time;from pathlib import Path;time.sleep(%d);Path(sys.argv[1]).write_text("slept")'%HOLD
def descendant():
 return subprocess.Popen([sys.executable,'-I','-B','-c',DESCENDANT,str(root/'synthetic-descendant-slept-through'),token])
# Stands in for interpreter startup on a loaded runner.
time.sleep(float(sys.argv[4]))
import atexit;atexit.register(lambda:(root/'synthetic-leader-exited').write_text('exited'))
if mode=='prestart':sys.stdout.write('Synthetic launcher refusal\n');sys.exit(128)
records=root/'observations/original-commands.jsonl'
request={'schemaVersion':1,'label':'original-main05','command':command,'cwd':'/build/source','state':'requested','elapsedSeconds':0,'exitCode':None}
records.write_text(json.dumps(request)+'\n')
if mode=='early-eof':
 (root/'synthetic-eof-marker').write_text('closed-pipe')
 os.close(1);os.close(2);(root/'synthetic-ready').write_text('ready')
 time.sleep(HOLD);(root/'synthetic-slept-through').write_text('slept');sys.exit(0)
if mode=='orphan-zero':
 child=descendant()
 (root/'synthetic-descendant.pid').write_text(str(child.pid))
 sys.stdout.write('Synthetic orphan ready\n');sys.stdout.flush();(root/'synthetic-ready').write_text('ready');sys.exit(0)
if mode=='timeout':
 child=descendant()
 (root/'synthetic-descendant.pid').write_text(str(child.pid))
 def stop(sig,frame):
  child.wait(timeout=3);(root/'synthetic-descendant-reaped').write_text('reaped');raise SystemExit(0)
 signal.signal(signal.SIGTERM,stop)
 sys.stdout.write('Synthetic family ready\n');sys.stdout.flush();(root/'synthetic-ready').write_text('ready');time.sleep(HOLD)
else:
 terminal={**request,'state':'terminal','elapsedSeconds':0.01,'exitCode':3 if mode=='nonzero' else 0,'signal':None,'terminalObserved':True}
 with records.open('a') as f:f.write(json.dumps(terminal)+'\n')
 sys.stdout.write('x'*128 if mode=='log-limit' else 'Synthetic main05 stdout\n');sys.stdout.flush();sys.exit(1 if mode=='nonzero' else 0)
'''


def running(process,root):
 """Report a live leader without reaping it; poll() would release its PID.

 The observer may signal the attach group only while its own Popen child is
 unreaped, so a harness that reaps here would hide whether that group is closed.
 The synthetic leader marks its own exit, so no process-table access is needed.
 """
 return process.returncode is None and not (root/'synthetic-leader-exited').exists()


# These modes are judged against a 0.2-0.3 s native budget that starts when the
# observer requests the start. Interpreter startup alone can exceed that on a
# loaded runner, so the family reaches its steady state first and the start
# request hands over that already running leader.
PRESTARTED={'timeout','orphan-zero','early-eof'}
SPAWN_OPTIONS={'env':m.h.HOST_ENV,'stdout':subprocess.PIPE,'stderr':subprocess.STDOUT,'start_new_session':True}
READY_SECONDS=60


def owner():
 return {'Id':IDENTIFIER,'Config':{'Labels':{'io.checktrail.gcc-staged-owner':NAME},'Entrypoint':['/usr/bin/env'],
  'Cmd':['-i',*[k+'='+v for k,v in m.body.stage.FIXED_ENVIRONMENT.items()],*m.BODY]},
  'State':{'Status':'created','Running':False,'Pid':0},'HostConfig':{'NetworkMode':'none','Privileged':False,'Init':True,
  'NanoCpus':4000000000,'Memory':6*m.h.GIB,'PidsLimit':1024}}


def foreign():
 value=owner();value['Id']=FOREIGN;value['Config']['Labels']={'io.checktrail.synthetic-foreign-owner':'unrelated-137'}
 value['State']={'Status':'created','Running':False,'Pid':0};return value


class Observations(unittest.TestCase):
 """Each synthetic family carries a per-test token, and cleanup kills the process
 group of any process still carrying it, including after a test error and for a
 descendant whose leader was already reaped."""
 def setUp(self):
  self.token='main05-observer-fixture-'+uuid.uuid4().hex

 def fixture_argv(self,code):return [sys.executable,'-I','-B','-c',code,self.fixture_token()]
 def fixture_token(self):
  # Registered at the first launch, so a case that starts no process never scans the host.
  if not getattr(self,'fixtures_armed',False):self.fixtures_armed=True;self.addCleanup(self.kill_fixtures)
  return self.token
 def fixture_groups(self):
  scan=subprocess.run(['/bin/ps','-axww','-o','pid=,pgid=,command='],capture_output=True,text=True,timeout=10)
  if scan.returncode!=0:raise RuntimeError('Fixture process scan failed: '+scan.stderr.strip()[:200])
  return {(int(f[0]),int(f[1])) for f in (line.split(None,2) for line in scan.stdout.splitlines()) if len(f)==3 and self.token in f[2]}
 def kill_fixtures(self):
  own=os.getpgid(0);denied=[]
  for pid,group in self.fixture_groups():
   try:
    if group==own:os.kill(pid,signal.SIGKILL)
    else:os.killpg(group,signal.SIGKILL)
   except ProcessLookupError:pass
   except PermissionError as error:denied.append([pid,group,error.errno])
  # A killed process leaves the scan once it exits; one still listed survived cleanup.
  deadline=time.monotonic()+5;left=self.fixture_groups()
  while left and time.monotonic()<deadline:time.sleep(0.05);left=self.fixture_groups()
  if left:raise RuntimeError('Fixture processes survived cleanup: '+repr(sorted(left))+' denied '+repr(denied))
 def assert_gone(self,pid):
  deadline=time.monotonic()+5
  while time.monotonic()<deadline:
   # ps answers 1 with no output for a PID it cannot find; any other failure is not proof of absence.
   query=subprocess.run(['/bin/ps','-o','stat=','-p',str(pid)],capture_output=True,text=True,timeout=5);state=query.stdout.strip()
   if query.returncode==1 and not state and not query.stderr.strip():return
   if query.returncode!=0:raise RuntimeError('Process query failed: '+query.stderr.strip()[:200])
   if state.startswith('Z'):return
   time.sleep(0.05)
  self.fail('Group member %d survived fixture cleanup'%pid)
 def test_fixture_cleanup_kills_a_surviving_group(self):
  # The holder's own child carries no token, so only a kill of the whole group reaches it.
  holder=subprocess.Popen(self.fixture_argv("import subprocess,time\nchild=subprocess.Popen(['/bin/sleep','8'])\nprint(child.pid,flush=True)\ntime.sleep(8)\n"),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,start_new_session=True)
  try:
   member=int(holder.stdout.readline())
   self.assertIn((holder.pid,holder.pid),self.fixture_groups());self.kill_fixtures();self.assertEqual(-signal.SIGKILL,holder.wait(timeout=5));self.assert_gone(member)
  finally:
   # Signal the group while the unreaped holder still reserves its ID; its child carries no token.
   if holder.returncode is None:
    try:os.killpg(holder.pid,signal.SIGKILL)
    except (ProcessLookupError,PermissionError):pass
    holder.wait(timeout=5)
   holder.stdout.close()

 def execute(self,mode,*,maximum=10,log_bound=None,rebind=None,transient=False,startup_delay=0,clock_jump=0):
  """Docker resolves a reference by name or by ID, as the daemon does.

  `rebind` moves the owned name to FOREIGN just before the start request
  ('before-start') or right after the TERM request ('between-signals').
  self.effects records the container each start/kill actually reached;
  self.timeline records the leader's wait() bounds and the kill requests in order.
  `clock_jump` advances the observer's monotonic clock by that many seconds at
  the start request, standing in for a slow start before EOF.
  """
  bound={NAME:IDENTIFIER};self.effects=effects=[];self.timeline=timeline=[]
  def resolve(reference):
   target=bound.get(reference,reference);self.assertIn(target,(IDENTIFIER,FOREIGN));return target
  with tempfile.TemporaryDirectory() as name:
   root=Path(name).resolve();(root/'state').mkdir();(root/'state/synthetic-object').write_bytes(b'object');(root/'observations').mkdir()
   if transient:(root/'state/cc1-transient.s').write_bytes(b't'*9137)
   # The running build unlinks its temporary after the sampler listed it.
   racing=CARRIER_CASES.listed_then_unlinked(root/'state',['cc1-transient.s'] if transient else [])
   processes=[];calls=[];spawned=[];jump=[0]
   observer_time=SimpleNamespace(monotonic=lambda:time.monotonic()+jump[0],sleep=time.sleep)
   class Leader(REAL_POPEN):
    def wait(self,timeout=None):
     timeline.append(('wait',timeout,time.monotonic()));return super().wait(timeout)
   def spawn():
    p=Leader([sys.executable,'-I','-B','-c',CHILD,str(root),json.dumps(m.body.COMMAND),mode,str(startup_delay),self.fixture_token()],**SPAWN_OPTIONS)
    spawned.append(p);return p
   prestarted=None
   def popen(args,**kw):
    if rebind=='before-start':bound[NAME]=FOREIGN
    self.assertEqual(args[:3],['/usr/bin/docker','start','--attach']);self.assertEqual(len(args),4);self.assertEqual(kw,SPAWN_OPTIONS)
    effects.append(('start',resolve(args[3])));calls.append(['start','--attach',args[3]]);jump[0]=clock_jump
    p=prestarted or spawn();processes.append(p);return p
   def docker(args,**kw):
    calls.append(args)
    if args[0]=='inspect':
     self.assertEqual(len(args),2)
     if resolve(args[1])==FOREIGN:return json.dumps([foreign()]).encode()
     value=owner()
     if processes:
      code=processes[0].poll();self.assertIsNotNone(code)
      value['State']=({'Status':'created','Running':False,'Pid':0,'ExitCode':128,'OOMKilled':False,'Error':'Synthetic prestart refusal'} if mode=='prestart' else
                      {'Status':'exited','Running':False,'Pid':0,'ExitCode':code if code>=0 else 128-code,'OOMKilled':False,'Error':''})
     return json.dumps([value]).encode()
    self.assertEqual(args[:2],['kill','--signal']);self.assertEqual(len(args),4);target=resolve(args[3]);effects.append((args[2],target))
    timeline.append(('kill',args[2],time.monotonic()))
    if target==IDENTIFIER and processes and running(processes[0],root):os.killpg(processes[0].pid,getattr(signal,'SIG'+args[2]))
    if rebind=='between-signals' and args[2]=='TERM':bound[NAME]=FOREIGN
    return b''
   try:
    if mode in PRESTARTED:
     prestarted=spawn();deadline=time.monotonic()+READY_SECONDS
     # Polling the leader here would reap it; the marker is its own report.
     while not (root/'synthetic-ready').exists() and time.monotonic()<deadline:time.sleep(0.01)
     self.assertTrue((root/'synthetic-ready').exists(),'Synthetic family was not ready within %d s'%READY_SECONDS)
     if mode=='orphan-zero':
      # Wait until the leader is an unreaped zombie: exited, PID still reserved.
      while time.monotonic()<deadline:
       state=subprocess.run(['ps','-o','stat=','-p',str(prestarted.pid)],capture_output=True,text=True).stdout.strip()
       if state.startswith('Z'):break
       time.sleep(0.01)
      self.assertTrue(state.startswith('Z'),'Synthetic leader did not exit within %d s'%READY_SECONDS)
    with mock.patch.object(m.h,'docker',side_effect=docker),mock.patch.object(m.subprocess,'Popen',side_effect=popen),\
         mock.patch.object(m.shutil,'disk_usage',return_value=SimpleNamespace(free=200*m.h.GIB)),\
         mock.patch.object(m.h,'LOG_CEILING',log_bound if log_bound is not None else m.h.LOG_CEILING),\
         mock.patch.object(m.h.os,'scandir',racing),mock.patch.object(m,'time',observer_time):
     self.observe_called=time.monotonic()
     result=m.observe(root,NAME,IDENTIFIER,maximum,{'capturedMonotonic':time.monotonic(),'remainingSeconds':20000},sdk_seconds=50)
    self.assertEqual(json.loads((root/'MAIN05-ATTEMPT.json').read_bytes()),result)
    self.samples=json.loads((root/'resource-samples.json').read_bytes())['samples']
    self.assertEqual(result['combinedSdkAndMainObservedSeconds'],50+result['observerElapsedSeconds'])
    self.assertFalse(result['checkpointCompleted']);self.assertFalse(result['phaseCompletionAssessed']);self.assertFalse(result['gateAComplete'])
    if mode=='timeout':self.assertEqual((root/'synthetic-descendant-reaped').read_text(),'reaped')
    if mode=='early-eof':
     self.assertEqual((root/'synthetic-eof-marker').read_text(),'closed-pipe');self.assertFalse((root/'synthetic-slept-through').exists())
    if mode=='orphan-zero':
     pid=int((root/'synthetic-descendant.pid').read_text());deadline=time.monotonic()+2
     while time.monotonic()<deadline:
      observed=subprocess.run(['ps','-o','stat=','-p',str(pid)],capture_output=True,text=True)
      if not observed.stdout.strip() or observed.stdout.strip().startswith('Z'):break
      time.sleep(0.02)
     self.assertTrue(not observed.stdout.strip() or observed.stdout.strip().startswith('Z'),'Owned synthetic orphan remains running')
     self.assertFalse((root/'synthetic-descendant-slept-through').exists(),'Owned synthetic orphan ended on its own')
    return result,calls
   finally:
    for process in spawned:
     if process.returncode is None:
      try:os.killpg(process.pid,signal.SIGKILL)
      except (ProcessLookupError,PermissionError):pass
     process.wait(timeout=5)

 def test_real_original_zero_and_nonzero_are_separate_from_wrapper_exit(self):
  for mode,original,wrapper in [('zero',0,0),('nonzero',3,1)]:
   with self.subTest(mode=mode):
    result,calls=self.execute(mode)
    self.assertEqual(result['originalCommandExitCode'],original);self.assertEqual(result['attachExitCode'],wrapper)
    self.assertTrue(result['originalCommandTerminalObserved']);self.assertTrue(result['quiescenceObserved'])
    self.assertIsNone(result['cutoffOrRetentionError'])
    self.assertEqual(calls,[['inspect',NAME],['start','--attach',IDENTIFIER],['inspect',IDENTIFIER]])
    self.assertEqual(result['originalCommandElapsedSeconds'],0.01);self.assertFalse(result['originalCommandWindowPromised'])
    self.assertTrue(result['bodyWindowIncludesAttachStartupPrechecksOriginalCommandPostchecksAndReap'])

 def test_live_sample_tolerates_a_build_temporary_unlinked_mid_walk(self):
  result,calls=self.execute('zero',transient=True)
  self.assertIsNone(result['cutoffOrRetentionError']);self.assertEqual(calls,[['inspect',NAME],['start','--attach',IDENTIFIER],['inspect',IDENTIFIER]])
  self.assertEqual(result['originalCommandExitCode'],0);self.assertTrue(result['originalCommandTerminalObserved'])
  self.assertEqual(self.samples[0]['vanishedEntries'],1);self.assertEqual(self.samples[0]['logicalBytes'],len(b'object'))

 def test_launcher_created128_is_never_an_original_command_terminal(self):
  result,_=self.execute('prestart')
  self.assertEqual(result['attachExitCode'],128);self.assertFalse(result['quiescenceObserved'])
  self.assertFalse(result['originalCommandTerminalObserved']);self.assertIsNone(result['originalCommandExitCode'])
  self.assertEqual(result['containerState']['Status'],'created')

 def test_timeout_stops_real_owned_synthetic_family_and_cannot_accept_wrapper_zero(self):
  result,calls=self.execute('timeout',maximum=0.2)
  self.assertIn('cutoff',result['cutoffOrRetentionError']);self.assertTrue(result['quiescenceObserved'])
  self.assertIsNone(result['originalCommandExitCode']);self.assertFalse(result['originalCommandTerminalObserved'])
  self.assertEqual(result['containerState']['ExitCode'],0)
  self.assertEqual(result['attachExitCode'],0)
  self.assertIn(['kill','--signal','TERM',IDENTIFIER],calls);self.assertIn(['kill','--signal','KILL',IDENTIFIER],calls)

 def rebound(self,mode,rebind,**kw):
  try:outcome=self.execute(mode,rebind=rebind,**kw)
  except ValueError as error:outcome=error
  self.assertEqual([effect for effect in self.effects if effect[1]==FOREIGN],[],'An unrelated container was started or signalled')
  self.assertNotIsInstance(outcome,ValueError,str(outcome));return outcome

 def test_name_rebound_before_start_never_starts_the_foreign_container(self):
  result,calls=self.rebound('zero','before-start')
  self.assertEqual(self.effects,[('start',IDENTIFIER)]);self.assertEqual(result['containerId'],IDENTIFIER)
  self.assertEqual(result['originalCommandExitCode'],0);self.assertTrue(result['quiescenceObserved'])
  self.assertEqual(calls[-1],['inspect',IDENTIFIER])

 def test_name_rebound_between_term_and_kill_never_signals_the_foreign_container(self):
  result,calls=self.rebound('timeout','between-signals',maximum=0.2)
  self.assertEqual(self.effects,[('start',IDENTIFIER),('TERM',IDENTIFIER),('KILL',IDENTIFIER)])
  self.assertIn('cutoff',result['cutoffOrRetentionError']);self.assertTrue(result['quiescenceObserved'])
  self.assertEqual(calls[-1],['inspect',IDENTIFIER])

 def test_unchanged_name_runs_the_normal_cutoff_flow_through_the_admitted_id(self):
  result,calls=self.rebound('timeout',None,maximum=0.2)
  self.assertEqual(self.effects,[('start',IDENTIFIER),('TERM',IDENTIFIER),('KILL',IDENTIFIER)])
  self.assertEqual(calls,[['inspect',NAME],['start','--attach',IDENTIFIER],['kill','--signal','TERM',IDENTIFIER],
                          ['kill','--signal','KILL',IDENTIFIER],['inspect',IDENTIFIER]])
  self.assertEqual(result['containerState']['Status'],'exited');self.assertEqual(result['containerId'],IDENTIFIER)

 def test_pipe_eof_uses_the_same_native_budget_instead_of_an_extra_wait(self):
  # The family closed its pipes before the start request, so EOF arrives long
  # before this budget runs out and the observer must then wait on the leader.
  maximum,jump=3.7,1.37
  result,_=self.execute('early-eof',maximum=maximum,clock_jump=jump)
  self.assertIn('cutoff',result['cutoffOrRetentionError'])
  self.assertFalse(result['originalCommandTerminalObserved']);self.assertIsNone(result['originalCommandExitCode'])
  # After EOF the leader is waited on once, only for what is left of the budget
  # measured from the start request, and is then stopped by a signal instead of
  # being allowed to finish its sleep.
  kinds=[event[0] for event in self.timeline];term=kinds.index('kill')
  waits=[event for event in self.timeline[:term] if event[0]=='wait']
  self.assertEqual(len(waits),1,self.timeline)
  # The observer's clock jumped 1.37 s at the start request; the wait gets the
  # rest of the budget less the real time spent since observe() was called.
  _,timeout,at=waits[0]
  self.assertLessEqual(timeout,maximum-jump,self.timeline)
  self.assertGreaterEqual(timeout,maximum-jump-(at-self.observe_called),self.timeline)
  self.assertEqual(self.timeline[term][1],'TERM')
  self.assertIn(result['attachExitCode'],(-signal.SIGTERM,-signal.SIGKILL))

 def test_already_zero_wrapper_cannot_leave_an_owned_host_descendant_running(self):
  result,_=self.execute('orphan-zero',maximum=0.3)
  self.assertIn('cutoff',result['cutoffOrRetentionError']);self.assertEqual(result['attachExitCode'],0)
  self.assertFalse(result['originalCommandTerminalObserved']);self.assertIsNone(result['originalCommandExitCode'])

 def test_budget_cases_judge_a_ready_family_even_after_a_slow_interpreter_start(self):
  # 1.37 s is longer than each budget below plus the observer's one-second
  # select tick, so a family started by the start request would still be booting.
  result,calls=self.execute('timeout',maximum=0.2,startup_delay=1.37)
  self.assertEqual(result['containerState']['ExitCode'],0);self.assertIn(['kill','--signal','TERM',IDENTIFIER],calls)
  result,_=self.execute('orphan-zero',maximum=0.3,startup_delay=1.37)
  self.assertIn('cutoff',result['cutoffOrRetentionError']);self.assertEqual(result['attachExitCode'],0)
  result,_=self.execute('early-eof',maximum=0.3,startup_delay=1.37)
  self.assertIn('cutoff',result['cutoffOrRetentionError']);self.assertIn(result['attachExitCode'],(-signal.SIGTERM,-signal.SIGKILL))

 def test_retention_error_preserves_genuine_original_zero_without_checkpoint(self):
  result,_=self.execute('log-limit',log_bound=32)
  self.assertIn('stdout bound',result['cutoffOrRetentionError']);self.assertTrue(result['originalCommandTerminalObserved'])
  self.assertEqual(result['originalCommandExitCode'],0);self.assertFalse(result['checkpointCompleted'])

 def test_prestart_inspection_cannot_silently_shorten_the_declared_whole_body_window(self):
  with tempfile.TemporaryDirectory() as name:
   root=Path(name).resolve();maximum=10
   clock={'capturedMonotonic':1000,'remainingSeconds':m.policy.FINALIZE_SECONDS+m.policy.CLEANUP_RESERVE_SECONDS+maximum+2}
   with mock.patch.object(m.h,'docker',return_value=json.dumps([owner()]).encode()),mock.patch.object(m.time,'monotonic',side_effect=[1000,1003]),mock.patch.object(m.subprocess,'Popen') as start:
    with self.assertRaisesRegex(ValueError,'consumed promised whole-body'):m.observe(root,NAME,IDENTIFIER,maximum,clock,sdk_seconds=50)
    start.assert_not_called()

 def test_wrong_scope_resource_controls_and_stale_clock_refuse_before_start(self):
  with tempfile.TemporaryDirectory() as name:
   root=Path(name).resolve();clock={'capturedMonotonic':time.monotonic(),'remainingSeconds':20000}
   for section,key,value in [('Config','Cmd',['wrong']),('HostConfig','NetworkMode','host'),('HostConfig','Memory',0),('State','Running',True)]:
    actual=owner();actual[section][key]=value
    with self.subTest(key=key),mock.patch.object(m.h,'docker',return_value=json.dumps([actual]).encode()),mock.patch.object(m.subprocess,'Popen') as start:
     with self.assertRaises(ValueError):m.observe(root,NAME,IDENTIFIER,10,clock,sdk_seconds=50)
     start.assert_not_called()
   with mock.patch.object(m.h,'docker') as docker,mock.patch.object(m.subprocess,'Popen') as start:
    with self.assertRaisesRegex(ValueError,'Fresh actual'):m.observe(root,NAME,IDENTIFIER,10,{'capturedMonotonic':time.monotonic()-31,'remainingSeconds':20000},sdk_seconds=50)
    docker.assert_not_called();start.assert_not_called()


 def fake_child_cleanup(self,*,reaped):
  """A late refusal after wait() reaped the client, or a cutoff while it is unreaped."""
  with tempfile.TemporaryDirectory() as name:
   root=Path(name).resolve();(root/'state').mkdir();(root/'observations').mkdir()
   reader,writer=os.pipe();os.close(writer);stream=os.fdopen(reader,'rb',buffering=0)
   child=SimpleNamespace(pid=424242,returncode=None,stdout=stream);clock=[5000.0];calls=[]
   def wait(timeout):
    if timeout!=5 and not reaped:raise subprocess.TimeoutExpired('docker',timeout)
    if child.returncode is None:
     child.returncode=0 if reaped else -signal.SIGKILL
     clock[0]+=137 # The wrapper terminal arrives after the native window.
    return child.returncode
   child.wait=mock.Mock(side_effect=wait)
   def docker(args,**kw):
    calls.append(args)
    if args[0]=='inspect':
     self.assertEqual(args,['inspect',NAME] if len(calls)==1 else ['inspect',IDENTIFIER])
     value=owner()
     if child.returncode is not None:value['State']={'Status':'exited','Running':False,'Pid':0,'ExitCode':0,'OOMKilled':False,'Error':''}
     return json.dumps([value]).encode()
    return b''
   with mock.patch.object(m.h,'docker',side_effect=docker),mock.patch.object(m.subprocess,'Popen',return_value=child),\
        mock.patch.object(m.shutil,'disk_usage',return_value=SimpleNamespace(free=200*m.h.GIB)),mock.patch.object(m.os,'killpg') as kill,\
        mock.patch.object(m.time,'monotonic',side_effect=lambda:clock[0]),mock.patch.object(m.time,'sleep'):
    try:result=m.observe(root,NAME,IDENTIFIER,10,{'capturedMonotonic':5000.0,'remainingSeconds':20000},sdk_seconds=50)
    finally:stream.close()
   return result,calls,kill,child

 def test_late_deadline_after_reaping_the_attach_client_never_signals_its_reusable_group(self):
  result,calls,kill,child=self.fake_child_cleanup(reaped=True)
  kill.assert_not_called();self.assertIn('Late main05 wrapper terminal',result['cutoffOrRetentionError'])
  self.assertEqual(result['attachExitCode'],0);self.assertEqual(child.wait.call_count,2)
  # Owned container cleanup is by the admitted ID, independent of the group decision.
  self.assertIn(['kill','--signal','TERM',IDENTIFIER],calls);self.assertIn(['kill','--signal','KILL',IDENTIFIER],calls)

 def test_cutoff_with_the_attach_client_still_unreaped_signals_its_reserved_group(self):
  result,calls,kill,child=self.fake_child_cleanup(reaped=False)
  kill.assert_called_once_with(424242,signal.SIGKILL);self.assertIn('native/source-service cutoff',result['cutoffOrRetentionError'])
  self.assertEqual(result['attachExitCode'],-signal.SIGKILL)
  self.assertIn(['kill','--signal','TERM',IDENTIFIER],calls);self.assertIn(['kill','--signal','KILL',IDENTIFIER],calls)


if __name__=='__main__':unittest.main(verbosity=2)
