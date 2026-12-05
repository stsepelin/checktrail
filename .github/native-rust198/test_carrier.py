"""Synthetic controls for the budget-aligned Rust carrier: no upstream source or SDK runs."""
from pathlib import Path
import ast,copy,hashlib,json,os,plistlib,re,signal,subprocess,sys,tempfile,time,types,unittest
from unittest import mock
HERE=Path(__file__).resolve().parent;sys.path.insert(0,str(HERE))
import carrier as C

def profile():return json.loads((HERE/'profile.json').read_bytes())

PRIMARY=C.RUST_KEY_FINGERPRINT
def status(*rows):return '\n'.join('[GNUPG:] '+r for r in rows)+'\n'
GOOD=('NEWSIG','KEY_CONSIDERED '+PRIMARY+' 0','SIG_ID x 2026-07-16 1784203735','GOODSIG 85AB96E6FA1BE5FE Rust Language (Tag and Release Signing Key) <rust-key@rust-lang.org>','VALIDSIG '+PRIMARY+' 2026-07-16 1784203735 0 4 0 1 10 00 '+PRIMARY,'TRUST_UNDEFINED 0 pgp')

def manifest(rows,extra=''):
 out=['manifest-version = "2"','date = "2026-07-16"']
 for name,target,url,digest in rows:out+=['','[pkg.'+name+'.target.'+target+']','available = true','url = "'+url.replace('.tar.xz','.tar.gz')+'"','hash = "'+'0'*64+'"','xz_url = "'+url+'"','xz_hash = "'+digest+'"']
 return '\n'.join(out)+extra+'\n'
def stage0_rows(p,target=C.TARGET):return [(C.STAGE0_PACKAGES[i['id']],target,i['url'],i['sha256']) for i in p['inputs'] if i['id'] in C.STAGE0_PACKAGES]

class Signatures(unittest.TestCase):
 def test_one_good_signature_by_the_pinned_primary_key(self):
  v=C.parse_gpg_status(status(*GOOD));self.assertEqual(v['primaryKeyFingerprint'],PRIMARY);self.assertEqual(v['signatureTimestamp'],'1784203735')
 def test_a_good_signature_by_another_primary_key_is_refused(self):
  other='C13466B7E169A085188632165CB4A9347B3B09DC'
  rows=[r.replace(PRIMARY,other) if r.startswith('VALIDSIG') else r for r in GOOD]
  with self.assertRaisesRegex(ValueError,'pinned Rust release key'):C.parse_gpg_status(status(*rows))
 def test_a_subkey_signature_whose_primary_is_pinned_is_accepted(self):
  sub='C13466B7E169A085188632165CB4A9347B3B09DC';rows=['GOODSIG 5CB4A9347B3B09DC Rust','VALIDSIG '+sub+' 2026-07-16 1784203735 0 4 0 1 10 00 '+PRIMARY]
  self.assertEqual(C.parse_gpg_status(status(*rows))['signingKeyFingerprint'],sub)
 def test_bad_expired_and_missing_signatures_are_refused(self):
  for row in ['BADSIG 85AB96E6FA1BE5FE Rust','EXPKEYSIG 85AB96E6FA1BE5FE Rust','ERRSIG 85AB96E6FA1BE5FE 1 10 00 1784203735 9 -','NO_PUBKEY 85AB96E6FA1BE5FE']:
   with self.subTest(row=row),self.assertRaisesRegex(ValueError,'Publisher signature refused'):C.parse_gpg_status(status(*GOOD,row))
  with self.assertRaisesRegex(ValueError,'Exactly one good'):C.parse_gpg_status(status('NEWSIG'))
  with self.assertRaisesRegex(ValueError,'Exactly one good'):C.parse_gpg_status(status(*GOOD,*GOOD[3:5]))
 def test_good_status_rows_from_a_failed_gnupg_run_are_refused(self):
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],2,status(*GOOD).encode(),b'')),self.assertRaisesRegex(ValueError,'exited 2'):C.gpg_verify('/synthetic/gpg',Path('/synthetic/home'),Path('/synthetic/f'),Path('/synthetic/f.asc'))
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],0,status(*GOOD).encode(),b'')):self.assertEqual(C.gpg_verify('/synthetic/gpg',Path('/h'),Path('/f'),Path('/f.asc'))['primaryKeyFingerprint'],PRIMARY)
 def test_status_text_on_other_lines_cannot_forge_a_signature(self):
  with self.assertRaisesRegex(ValueError,'Exactly one good'):C.parse_gpg_status('gpg: [GNUPG:] VALIDSIG '+PRIMARY+' x x x x x x x x x '+PRIMARY+'\n')

class Manifest(unittest.TestCase):
 def setUp(self):self.p=profile()
 def test_signed_manifest_names_each_pinned_stage0_archive(self):
  rows=C.check_stage0_manifest(manifest(stage0_rows(self.p)),self.p['inputs']);self.assertEqual(len(rows),3);self.assertEqual({r['xzHash'] for r in rows},{i['sha256'] for i in self.p['inputs'][1:]})
 def test_a_hash_present_only_under_another_target_is_refused(self):
  rows=stage0_rows(self.p);text=manifest(rows[:2]+[(rows[2][0],'x86_64-apple-darwin',rows[2][2],rows[2][3])])
  with self.assertRaisesRegex(ValueError,'target table'):C.check_stage0_manifest(text,self.p['inputs'])
 def test_a_different_manifest_hash_is_refused(self):
  rows=stage0_rows(self.p);rows[1]=rows[1][:3]+('7'*64,)
  with self.assertRaisesRegex(ValueError,'names the pinned stage0'):C.check_stage0_manifest(manifest(rows),self.p['inputs'])
 def test_an_unavailable_or_duplicated_row_is_refused(self):
  text=manifest(stage0_rows(self.p)).replace('available = true','available = false',1)
  with self.assertRaisesRegex(ValueError,'Complete available'):C.check_stage0_manifest(text,self.p['inputs'])
  rows=stage0_rows(self.p);text=manifest(rows)+'xz_hash = "'+'1'*64+'"\n'
  with self.assertRaisesRegex(ValueError,'Duplicate manifest key'):C.check_stage0_manifest(text,self.p['inputs'])

 def test_the_source_stage0_file_names_the_same_archives(self):
  lines=['# comment=ignored','dist_server=https://static.rust-lang.org','compiler_date=2026-07-16','compiler_version=1.97.1']+[i['url'].split('https://static.rust-lang.org/')[1]+'='+i['sha256'] for i in self.p['inputs'][1:]]
  self.assertTrue(C.check_source_stage0('\n'.join(lines),self.p['inputs']))
  with self.assertRaisesRegex(ValueError,'Source stage0 hash'):C.check_source_stage0('\n'.join(lines[:-1]+[lines[-1][:-1]+'0']),self.p['inputs'])
  with self.assertRaisesRegex(ValueError,'compiler selection'):C.check_source_stage0('\n'.join(l.replace('1.97.1','1.97.0') for l in lines),self.p['inputs'])

def observed(runtime=True,host=0,build=0,stdout='sccache 0.10.0\n',stderr=''):
 return {'runtimePresent':runtime,'hostTranslation':{'exitCode':host,'stdout':'','stderr':'' if host==0 else 'arch: posix_spawnp: /usr/bin/true: Bad CPU type in executable\n'},'buildAccountSccache':{'exitCode':build,'stdout':stdout,'stderr':stderr,'stdoutMatchesExpected':stdout.strip()=='sccache 0.10.0'}}

class Rosetta(unittest.TestCase):
 def test_translation_and_the_build_accounts_sccache_admit(self):
  self.assertEqual(C.require_rosetta(observed()),{'stockRosettaRuntimeObserved':True,'version':'sccache 0.10.0'})
 def test_a_missing_runtime_or_failed_host_translation_names_rosetta(self):
  for case in [observed(runtime=False),observed(host=1),observed(runtime=False,host=1,build=1)]:
   with self.subTest(case=case),self.assertRaisesRegex(ValueError,'Rosetta is not available on this host'):C.require_rosetta(case)
 def test_a_build_account_failure_is_named_separately_from_rosetta(self):
  with self.assertRaisesRegex(ValueError,'does not start as the build account'):C.require_rosetta(observed(build=126,stdout='',stderr='sh: Permission denied'))
  with self.assertRaisesRegex(ValueError,'different version'):C.require_rosetta(observed(stdout='sccache 0.10.1\n'))
 def test_the_observation_keeps_exit_codes_and_bounded_output_of_both_probes(self):
  calls=[]
  def quick(argv,timeout=60,user=None,env=None):
   calls.append((argv,user));return subprocess.CompletedProcess(argv,1 if user else 0,b'',b'E'*5000 if user else b'')
  with mock.patch.object(C,'quick',side_effect=quick):value=C.rosetta(Path('/synthetic/tools/sccache'))
  self.assertEqual(calls,[(['/usr/bin/arch','-x86_64','/usr/bin/true'],None),(['/usr/bin/arch','-x86_64','/synthetic/tools/sccache','--version'],'nobody')])
  self.assertEqual(value['buildAccountSccache']['exitCode'],1);self.assertEqual(len(value['buildAccountSccache']['stderr']),C.OUTPUT_EXCERPT_BYTES);self.assertEqual(value['hostTranslation']['exitCode'],0)
  with self.assertRaisesRegex(ValueError,'does not start as the build account'):C.require_rosetta({**value,'runtimePresent':True})
 def test_a_probe_that_times_out_or_cannot_start_keeps_the_earlier_probe(self):
  for failure in [subprocess.TimeoutExpired(['arch'],120,output=b'partial',stderr=b'slow'),PermissionError(13,'Permission denied')]:
   def quick(argv,timeout=60,user=None,env=None):
    if user:raise failure
    return subprocess.CompletedProcess(argv,0,b'',b'')
   with self.subTest(failure=type(failure).__name__),mock.patch.object(C,'quick',side_effect=quick):value=C.rosetta(Path('/synthetic/sccache'))
   self.assertEqual(value['hostTranslation']['exitCode'],0);self.assertIsNone(value['buildAccountSccache']['exitCode'])
   self.assertTrue(value['buildAccountSccache'].get('timedOut') or value['buildAccountSccache']['launchError']['errno']==13)
   with self.assertRaisesRegex(ValueError,'does not start as the build account'):C.require_rosetta({**value,'runtimePresent':True})
 def test_the_version_is_matched_on_the_whole_output_not_the_excerpt(self):
  padded=b'sccache 0.10.0'+b' '*(C.OUTPUT_EXCERPT_BYTES+10)+b'unexpected trailer'
  def quick(argv,timeout=60,user=None,env=None):return subprocess.CompletedProcess(argv,0,padded if user else b'',b'')
  with mock.patch.object(C,'quick',side_effect=quick):value=C.rosetta(Path('/synthetic/sccache'))
  self.assertFalse(value['buildAccountSccache']['stdoutMatchesExpected'])
  with self.assertRaisesRegex(ValueError,'different version'):C.require_rosetta({**value,'runtimePresent':True})
 def test_host_queries_start_in_a_directory_every_account_can_enter(self):
  with tempfile.TemporaryDirectory() as folder:
   previous=os.getcwd();os.chdir(folder)
   try:self.assertEqual(C.quick(['/bin/pwd']).stdout.decode().strip(),'/')
   finally:os.chdir(previous)

class Sccache(unittest.TestCase):
 def test_only_a_thin_x86_64_macho_is_the_original_sccache(self):
  self.assertEqual(C.macho_x86_64(C.MACHO_X86_64),'x86_64')
  for head in [b'\xcf\xfa\xed\xfe\x0c\x00\x00\x01',b'\xca\xfe\xba\xbe\x00\x00\x00\x02',b'\x7fELF\x02\x01\x01\x00']:
   with self.subTest(head=head),self.assertRaisesRegex(ValueError,'thin x86_64'):C.macho_x86_64(head)
 def test_profile_pins_the_mirror_bytes(self):
  s=profile()['originalSccache'];self.assertEqual((s['bytes'],s['sha256']),(15340648,'0925fe78012c21e39790653b5e6b20b7498441718cb8bb3a043866896f378568'))
  p=profile();p['originalSccache']['sha256']=None
  with self.assertRaisesRegex(ValueError,'Pinned original sccache'):C.validate_profile(p)

class Budget(unittest.TestCase):
 def setUp(self):self.p=profile()
 def test_committed_profile_is_budget_aligned(self):
  b=C.validate_profile(self.p)['budget'];self.assertEqual(b['jobSeconds'],18000)
  self.assertEqual(self.p['bounds']['nativeSeconds']+b['stopMarginSeconds']+b['finalizationReserveSeconds']+b['setupAllowanceSeconds'],b['jobSeconds'])
 def test_the_earlier_over_budget_limits_are_refused(self):
  for key,value in [('nativeSeconds',18000),('wholeSeconds',21000)]:
   p=copy.deepcopy(self.p);p['bounds'][key]=value
   with self.subTest(key=key),self.assertRaisesRegex(ValueError,'budget-aligned window'):C.validate_profile(p)
  p=copy.deepcopy(self.p);p['budget']['jobSeconds']=21000
  with self.assertRaisesRegex(ValueError,'five-hour'):C.validate_budget(p)
 def test_reserve_must_equal_the_post_build_step_limits(self):
  p=copy.deepcopy(self.p);p['budget']['finalizationStepMinutes']['Upload the receipts']=6
  with self.assertRaisesRegex(ValueError,'Reserve equals'):C.validate_budget(p)
  p=copy.deepcopy(self.p);steps=p['budget']['finalizationStepMinutes'];p['budget']['finalizationStepMinutes']=dict(reversed(list(steps.items())))
  with self.assertRaisesRegex(ValueError,'Exact ordered'):C.validate_budget(p)
 def test_window_closes_at_the_job_budget_less_reserve_and_margins(self):
  b=self.p['budget'];start=1_787_000_137.75;now=start+911.5;w=C.window(b,start,now)
  self.assertAlmostEqual(w['windowEndEpoch'],start+18000-120-1800-180);self.assertAlmostEqual(w['windowSeconds'],18000-120-1800-180-911.5);self.assertAlmostEqual(w['preparationSecondsSinceFirstStep'],911.5)
  self.assertAlmostEqual(w['latestJobEndEpoch'],start-120+18000)
 def test_overrun_preparation_is_a_defect_not_a_short_window(self):
  b=self.p['budget']
  with self.assertRaisesRegex(ValueError,'controller defect'):C.window(b,1_787_000_000,1_787_000_000+b['preparationLimitSeconds']+1)
  with self.assertRaisesRegex(ValueError,'not after now'):C.window(b,1_787_000_100,1_787_000_000)

def sequence_result(phases,failure=None,complete=False,stops=None):
 stops=stops or {}
 rows=[{'phase':n,'exitCode':c,**({'stoppedBy':stops[n][0],'stop':{'ownedQuiescent':stops[n][1]}} if n in stops else {})} for n,c in phases]
 return {'sequence':{'phases':[{'phase':n,'exitCode':c} for n,c in phases],'failure':failure,'originalCommandsComplete':complete},'phases':rows,'distComplete':complete,'quiescence':{'quiescent':True},'finishedBeforeWindowEnd':True}
WINDOW={'type':'BudgetWindowExhausted','reason':'x'}

class Classification(unittest.TestCase):
 def test_complete_quiescent_dist_inside_the_window_is_source_built(self):
  self.assertEqual(C.classify(sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0),('sccache-stop',0)],complete=True)),'source-built')
 def test_a_late_or_unquiescent_complete_run_is_not_source_built(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0)],complete=True);r['finishedBeforeWindowEnd']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0)],complete=True);r['quiescence']['quiescent']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_dist_stopped_at_the_window_with_nothing_left_running_is_budget_exhaustion(self):
  r=sequence_result([('configure',0),('prepare-attempt-2',0),('original-dist',-15)],WINDOW,stops={'original-dist':('window',True)})
  self.assertEqual(C.classify(r),'budget-exhausted')
 def test_exhaustion_needs_the_dist_stop_itself_and_quiescence(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',-15)],WINDOW,stops={'original-dist':('window',False)})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',-15)],WINDOW,stops={'original-dist':('window',True)});r['quiescence']['quiescent']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0),('sccache-stop',None)],WINDOW,stops={'sccache-stop':('window',True)})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',None)],WINDOW,stops={'prepare-attempt-1':('window',True)})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_exhaustion_needs_the_dist_stop_judged_on_the_runs_own_processes(self):
  # The dist stop leaves processes outside the run's sessions alone, so only its owned verdict counts there.
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',-15)],WINDOW);r['phases'][2].update(stoppedBy='window',stop={'quiescent':True})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',-15)],WINDOW,stops={'original-dist':('window',True)});r['quiescence'].update(quiescent=False,ownedQuiescent=True,unattributed=[{'pid':41077}])
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_exhaustion_needs_the_stopped_dist_exit_recorded(self):
  # dist outlived both waits after the window stop (exit code null), then ended before the final check.
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',None)],WINDOW,stops={'original-dist':('window',True)})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_a_stopped_dist_with_a_recorded_signalled_exit_is_exhaustion(self):
  # A recorded signalled exit with the same quiescence is the measured exhaustion.
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',-9)],WINDOW,stops={'original-dist':('window',True)})
  self.assertEqual(C.classify(r),'budget-exhausted')
 def test_the_terminal_command_failure_decides_command_failed(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',1)],{'type':'ValueError','reason':'Original full default dist failed'})
  self.assertEqual(C.classify(r),'original-command-failed')
 def test_a_recovered_prepare_exit_does_not_explain_a_missing_archive(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',2),('prepare-attempt-2',0),('original-dist',0),('sccache-stop',0)],complete=True);r['distComplete']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')

class Account(types.SimpleNamespace):pass

class Runner(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.p=profile();self.account=Account(pw_uid=os.getuid(),pw_gid=os.getgid());self.stops=[];self.held=[]
 def tearDown(self):
  for process in self.held:
   try:os.killpg(process.pid,signal.SIGKILL)
   except (ProcessLookupError,PermissionError):pass
   process.wait()
  self.tmp.cleanup()
 def state(self):return {'profile':self.p,'phases':[],'phase':None,'timeline':[],'volume':str(self.root),'nextSample':time.time()+3600,'nextHeartbeat':time.time()+3600,'sampleErrors':0,'ownership':C.new_ownership(()),'reserveRoots':[str(self.root)]}
 def stopper(self,process):
  def stop(uid,ownership):
   self.stops.append(uid)
   try:os.killpg(process[-1].pid,signal.SIGKILL)
   except ProcessLookupError:pass
   return {'quiescent':True,'ownedQuiescent':True,'survivors':[],'unattributed':[],'signalsSent':1,'seconds':0}
  return stop
 def runner(self,window_end,state):
  logs=C.Logs(self.root);held=self.held;real=subprocess.Popen
  def spawn(*a,**k):
   # Popen is patched module-wide: host queries (ps) pass through it too, but only original commands lead a session.
   process=real(*a,**k)
   if k.get('start_new_session'):held.append(process)
   return process
  run=C.make_runner({'PATH':'/usr/bin:/bin'},self.account,logs,self.root,window_end,state,self.stopper(held));return run,logs,spawn
 def test_dist_still_running_at_the_window_end_is_stopped_as_exhaustion(self):
  # The sequence offers dist less than the window; the runner holds dist to the window end itself.
  end=time.time()+3.5;state=self.state();run,logs,spawn=self.runner(end,state);self.p['dist']=['/bin/sh','-c','echo "Building stage1 compiler artifacts (stage0 -> stage1)"; exec sleep 60']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   started=time.monotonic()
   with self.assertRaisesRegex(C.BudgetWindowExhausted,'original-dist'):run(self.p['dist'],self.root,0.5)
  self.assertLess(time.monotonic()-started,30);row=state['phases'][0];self.assertEqual((row['phase'],row['stoppedBy'],row['deadlineEpoch']),('original-dist','window',end));self.assertGreaterEqual(row['stopEpoch'],end);self.assertEqual(self.stops,[os.getuid()])
  self.assertEqual([s['line'] for s in logs.steps],['Building stage1 compiler artifacts (stage0 -> stage1)'])
 def test_configure_reaching_its_own_limit_is_a_phase_timeout_not_exhaustion(self):
  state=self.state();run,_,spawn=self.runner(time.time()+600,state);self.p['configure']=['/bin/sh','-c','exec sleep 60']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn),self.assertRaisesRegex(C.PhaseTimeout,'configure'):run(self.p['configure'],self.root,1.5)
  self.assertEqual(state['phases'][0]['stoppedBy'],'phase-limit')
 def test_a_daemon_holding_the_pipe_does_not_extend_a_finished_command(self):
  state=self.state();run,logs,spawn=self.runner(time.time()+600,state);self.p['configure']=['/bin/sh','-c','(sleep 40 &) ; echo configured; exit 0']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   started=time.monotonic();self.assertEqual(run(self.p['configure'],self.root,600),0)
  self.assertLess(time.monotonic()-started,25);self.assertEqual(self.stops,[]);self.assertEqual(state['phases'][0]['exitCode'],0)
 def test_a_dist_that_exited_while_a_daemon_held_the_pipe_is_not_exhaustion(self):
  state=self.state();run,_,spawn=self.runner(time.time()+2.0,state);self.p['dist']=['/bin/sh','-c','(sleep 30 &) ; exit 0']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):self.assertEqual(run(self.p['dist'],self.root,600),0)
  row=state['phases'][0];self.assertEqual(row['exitCode'],0);self.assertNotIn('stoppedBy',row);self.assertLess(row['exitEpoch'],row['deadlineEpoch']);self.assertEqual(self.stops,[])
 def test_exit_codes_and_prepare_attempts_are_recorded_per_phase(self):
  state=self.state();run,_,spawn=self.runner(time.time()+600,state);self.p['prepare']=['/bin/sh','-c','exit 3']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   self.assertEqual(run(self.p['prepare'],self.root,600),3);self.assertEqual(run(self.p['prepare'],self.root,600),3)
  self.assertEqual([(r['phase'],r['exitCode']) for r in state['phases']],[('prepare-attempt-1',3),('prepare-attempt-2',3)])
 def test_falling_below_the_disk_reserve_stops_as_infrastructure_not_exhaustion(self):
  state=self.state();state['nextSample']=0;run,_,spawn=self.runner(time.time()+600,state);self.p['dist']=['/bin/sh','-c','exec sleep 60']
  with mock.patch.object(C,'sample',return_value={}),mock.patch.object(C,'DISK_RESERVE_BYTES',1<<62),mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   with self.assertRaises(C.DiskReserveReached):run(self.p['dist'],self.root,600)
  self.assertEqual(state['phases'][0]['stoppedBy'],'disk-reserve')
  state=self.state();state['nextSample']=0;run,_,spawn=self.runner(time.time()+600,state);self.p['configure']=['/bin/sh','-c','sleep 1.5; exit 0']
  with mock.patch.object(C,'sample',return_value={}),mock.patch.object(C,'DISK_RESERVE_BYTES',1),mock.patch.object(C.subprocess,'Popen',side_effect=spawn):self.assertEqual(run(self.p['configure'],self.root,600),0)
 def test_the_stopped_dist_child_is_reaped_before_quiescence_is_judged(self):
  seen=[]
  def stop(uid,ownership):
   seen.append(held[-1].returncode);return {'quiescent':True,'ownedQuiescent':True,'survivors':[],'unattributed':[],'signalsSent':0,'seconds':0}
  held=self.held;real=subprocess.Popen
  def spawn(*a,**k):
   # Popen is patched module-wide: host queries (ps) pass through it too, but only original commands lead a session.
   process=real(*a,**k)
   if k.get('start_new_session'):held.append(process)
   return process
  run=C.make_runner({'PATH':'/usr/bin:/bin'},self.account,C.Logs(self.root),self.root,time.time()+1.5,self.state(),stop);self.p['dist']=['/bin/sh','-c','exec sleep 60']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn),self.assertRaises(C.BudgetWindowExhausted):run(self.p['dist'],self.root,600)
  self.assertEqual(seen,[-signal.SIGTERM])
 def test_an_original_command_due_after_the_window_end_is_never_launched(self):
  for phase,name in (('dist','original-dist'),('prepare','prepare-attempt-1'),('configure','configure')):
   state=self.state();run,_,_=self.runner(time.time()-0.25,state)
   with self.subTest(phase=phase),mock.patch.object(C.subprocess,'Popen',side_effect=AssertionError('launched')):
    with self.assertRaisesRegex(C.WindowClosedBeforeStart,'before '+name+' started'):run(self.p[phase],self.root,600)
    row=state['phases'][0];self.assertTrue(row['notStarted']);self.assertNotIn('stoppedBy',row);self.assertNotIn('exitCode',row)
  self.assertEqual(self.stops,[])
 def test_the_cache_shutdown_after_the_window_end_still_runs_on_its_own_limit(self):
  state=self.state();run,_,spawn=self.runner(time.time()-0.25,state);cache=self.root/'sccache';cache.write_text('#!/bin/sh\nexit 0\n');cache.chmod(0o755)
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):self.assertEqual(run([str(cache),'--stop-server'],self.root,20),0)
  self.assertNotIn('notStarted',state['phases'][0])
 def test_dist_started_just_inside_the_window_is_launched_and_stopped_there(self):
  end=time.time()+1.5;state=self.state();run,_,spawn=self.runner(end,state);self.p['dist']=['/bin/sh','-c','exec sleep 60']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn),self.assertRaises(C.BudgetWindowExhausted):run(self.p['dist'],self.root,600)
  row=state['phases'][0];self.assertLess(row['startEpoch'],end);self.assertNotIn('notStarted',row);self.assertEqual(row['stoppedBy'],'window')
 def test_an_unknown_command_is_refused(self):
  run,_,_=self.runner(time.time()+600,self.state())
  with self.assertRaisesRegex(ValueError,'Unknown original command'):run(['/bin/true'],self.root,5)

class Orchestration(unittest.TestCase):
 """The real build() wiring around synthetic original commands run as the caller."""
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.source=self.root/'case-work/payload/source';self.source.mkdir(parents=True);(self.root/'case-work/state').mkdir()
  (self.root/'tools').mkdir();cache=self.root/'tools/sccache';cache.write_text('#!/bin/sh\nexit 0\n');cache.chmod(0o755);(self.root/'receipts').mkdir()
  self.c={'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'a'*40}
 def tearDown(self):self.tmp.cleanup()
 def run_build(self,dist,window_seconds,prepare=('/bin/sh','-c','exit 0')):
  p=profile();p['configure']=['/bin/sh','-c','echo "configure: synthetic" ; echo "[build]" > bootstrap.toml'];p['prepare']=list(prepare);p['dist']=dist
  p['budget']={**p['budget'],'preparationLimitSeconds':10**6};b=p['budget'];now=time.time()
  job=now-(b['jobSeconds']-b['setupAllowanceSeconds']-b['finalizationReserveSeconds']-b['stopMarginSeconds'])+window_seconds
  C.write_json(self.root/'receipts/PREPARE.json',{'complete':True,'context':self.c,'jobStartEpoch':job,'materialization':{'source':str(self.source)},'volume':{'mount':str(self.root/'case-work')},'host':{'developerDir':'/synthetic/dev','sdkPath':'/synthetic/sdk'},'buildAccount':{'name':'synthetic'}})
  account=Account(pw_uid=os.getuid(),pw_gid=os.getgid());stopped=[];held=[];real=subprocess.Popen
  def spawn(*a,**k):
   # Only the original commands lead their own session; host queries share this one.
   process=real(*a,**k)
   if k.get('start_new_session'):held.append(process)
   return process
  def stop(uid,ownership,settle=False):
   # Stands in for stopping the build account: only the sessions this test started.
   stopped.append((uid,sorted(ownership['sessions']),settle))
   for process in held:
    try:os.killpg(process.pid,signal.SIGKILL)
    except (ProcessLookupError,PermissionError):pass
   return {'quiescent':True,'ownedQuiescent':True,'survivors':[],'unattributed':[],'signalsSent':len(held),'seconds':0}
  with mock.patch.object(C,'context',return_value=self.c),mock.patch.object(C,'root_for',return_value=self.root),mock.patch.object(C,'validate_profile',return_value=p),mock.patch.object(C,'read_job_clock',return_value=job),mock.patch.object(C,'build_account',return_value=account),mock.patch.object(C,'stop_build_account',side_effect=stop),mock.patch.object(C,'build_rows',return_value=[]),mock.patch.object(C.subprocess,'Popen',side_effect=spawn),mock.patch.object(C,'MINIMUM_WINDOW_SECONDS',1),mock.patch.object(C,'HEARTBEAT_SECONDS',3600),mock.patch('sys.stdout',new_callable=__import__('io').StringIO):
   code=C.build(types.SimpleNamespace(job_clock='/synthetic/clock'))
  for process in held:process.wait(timeout=10)
  self.held=held
  return code,json.loads((self.root/'receipts/BUILD.json').read_bytes()),stopped
 def test_a_dist_still_running_at_the_window_end_is_recorded_as_measured_exhaustion(self):
  code,r,stopped=self.run_build(['/bin/sh','-c','echo "Building LLVM for aarch64-apple-darwin"; exec sleep 45'],4.5)
  self.assertEqual((code,r['classification']),(2,'budget-exhausted'));self.assertEqual([x['phase'] for x in r['phases']][:3],['configure','prepare-attempt-1','original-dist'])
  dist=r['phases'][2];self.assertEqual(dist['stoppedBy'],'window');self.assertGreaterEqual(dist['stopEpoch'],r['window']['windowEndEpoch']);self.assertLess(dist['stopEpoch'],r['window']['windowEndEpoch']+5)
  self.assertEqual(r['sequence']['failure']['type'],'BudgetWindowExhausted');self.assertIn('Building LLVM for aarch64-apple-darwin',[x['line'] for x in r['stepLines']])
  self.assertEqual(r['generatedConfiguration']['bytes'],8);self.assertFalse(r['distComplete']);self.assertTrue(stopped)
 def test_a_dist_the_window_closed_on_before_it_started_is_not_a_measurement(self):
  # prepare exits inside the window, but a daemon holding its pipe keeps the drain going past the window end.
  code,r,_=self.run_build(['/bin/sh','-c','exec sleep 45'],2.5,prepare=('/bin/sh','-c','(sleep 40 &) ; sleep 1; exit 0'))
  self.assertEqual((code,r['classification']),(1,'controller-or-infrastructure-defect'))
  self.assertEqual(r['sequence']['failure']['type'],'WindowClosedBeforeStart')
  prepare,dist=r['phases'][1],r['phases'][2];self.assertEqual((prepare['phase'],prepare['exitCode']),('prepare-attempt-1',0));self.assertLess(prepare['exitEpoch'],r['window']['windowEndEpoch'])
  self.assertEqual(dist['phase'],'original-dist');self.assertTrue(dist['notStarted']);self.assertGreaterEqual(dist['startEpoch'],r['window']['windowEndEpoch'])
 def test_every_original_command_session_is_recorded_before_cleanup_can_need_it(self):
  code,r,stopped=self.run_build(['/bin/sh','-c','exec sleep 45'],4.5)
  value=json.loads((self.root/'receipts/PROCESS-OWNERSHIP.json').read_bytes());leaders=[p.pid for p in self.held]
  self.assertEqual([sid for sid,_ in value['sessions']],sorted(leaders));self.assertTrue(all(start for _,start in value['sessions']))
  self.assertEqual(C.read_ownership(value)['sessions'],{sid:start for sid,start in value['sessions']})
  self.assertEqual([row.get('sessionStart') for row in r['phases']],[dict(value['sessions'])[p] for p in leaders])
  # The in-run stop judges the run's own sessions; the final check waits out everything new.
  self.assertEqual([settle for *_,settle in stopped],[False,True])
 def test_a_complete_dist_inside_the_window_is_source_built_with_its_catalog(self):
  names=profile()['minimumSDKArtifactNames'];make='mkdir -p build/dist && '+' && '.join('printf %s '+n+' > build/dist/'+n for n in names)
  code,r,_=self.run_build(['/bin/sh','-c',make],600)
  self.assertEqual((code,r['classification']),(0,'source-built'));self.assertTrue(r['finishedBeforeWindowEnd'])
  self.assertEqual({x['file']:x['bytes'] for x in r['distInventory']},{n:len(n) for n in names})
  self.assertEqual([(x['phase'],x['exitCode']) for x in r['phases']],[('configure',0),('prepare-attempt-1',0),('original-dist',0),('sccache-stop',0)])
 def test_empty_selected_archives_are_not_source_built(self):
  names=profile()['minimumSDKArtifactNames'];make='mkdir -p build/dist && '+' && '.join(': > build/dist/'+n for n in names)
  code,r,_=self.run_build(['/bin/sh','-c',make],600)
  self.assertEqual((code,r['classification'],r['distComplete']),(1,'controller-or-infrastructure-defect',False))
 def test_a_linked_dist_is_refused_before_any_ownership_change(self):
  code,r,_=self.run_build(['/bin/sh','-c','mkdir -p build && ln -s /usr/bin build/dist'],600)
  self.assertEqual((code,r['classification']),(1,'controller-or-infrastructure-defect'));self.assertIn('real directory',r['distRefusal']['reason']);self.assertIsNone(r['distInventory'])
 def test_a_dist_missing_a_selected_archive_is_not_source_built(self):
  names=profile()['minimumSDKArtifactNames'];make='mkdir -p build/dist && printf x > build/dist/'+names[0]
  code,r,_=self.run_build(['/bin/sh','-c',make],600)
  self.assertEqual((code,r['classification'],r['distComplete']),(1,'controller-or-infrastructure-defect',False))

class Stop(unittest.TestCase):
 def stop(self,listings,settle=False,seconds=15.2):
  sent=[];clock=[1000.0];ownership={'baseline':frozenset({(7,'Thu Dec 3 09:00:00 2026')}),'sessions':{41001:'Fri Dec 4 10:00:00 2026'},'members':{}}
  def listing(uid,value):
   self.assertEqual((uid,value),(4294967294,ownership));return [dict(r) for r in listings[min(len(sent),len(listings)-1)]]
  def sleep(seconds):clock[0]+=seconds
  with mock.patch.object(C,'build_rows',side_effect=listing),mock.patch.object(C.os,'kill',side_effect=lambda pid,sig:sent.append((pid,int(sig)))),mock.patch.object(C.time,'sleep',side_effect=sleep),mock.patch.object(C.time,'monotonic',side_effect=lambda:clock[0]):
   return C.stop_build_account(4294967294,ownership,seconds=seconds,settle=settle),sent,clock[0]-1000.0
 def test_every_owned_build_account_process_is_signalled_and_survivors_reported(self):
  leader,child={'pid':41001,'pgid':41001,'sid':41001,'rssKiB':1,'owned':True},{'pid':41002,'pgid':41090,'sid':41001,'rssKiB':1,'owned':True}
  result,sent,_=self.stop([[leader,child],[child],[child]])
  # A child a build tool moved into its own process group is still in the session, so it is signalled too.
  self.assertEqual(sent[:2],[(41001,int(signal.SIGTERM)),(41002,int(signal.SIGTERM))]);self.assertIn((41002,int(signal.SIGKILL)),sent)
  self.assertFalse(result['quiescent']);self.assertFalse(result['ownedQuiescent']);self.assertEqual([r['pid'] for r in result['survivors']],[41002])
 def test_a_new_process_outside_the_runs_sessions_is_never_signalled(self):
  stranger={'pid':41077,'pgid':41077,'sid':41077,'rssKiB':1,'owned':False};leader={'pid':41001,'pgid':41001,'sid':41001,'rssKiB':1,'owned':True}
  result,sent,_=self.stop([[leader,stranger],[stranger]])
  self.assertEqual(sent,[(41001,int(signal.SIGTERM))]);self.assertTrue(result['ownedQuiescent']);self.assertFalse(result['quiescent'])
  self.assertEqual([r['pid'] for r in result['unattributed']],[41077]);self.assertEqual(result['survivors'],[])
 def test_settling_waits_for_unattributed_processes_without_signalling_them(self):
  daemon={'pid':41080,'pgid':41080,'sid':41080,'rssKiB':1,'owned':False}
  calls=[]
  def listing(uid,value):calls.append(1);return [dict(daemon)] if len(calls)<4 else []
  clock=[1000.0]
  def sleep(seconds):clock[0]+=seconds
  with mock.patch.object(C,'build_rows',side_effect=listing),mock.patch.object(C.os,'kill',side_effect=AssertionError('signalled')),mock.patch.object(C.time,'sleep',side_effect=sleep),mock.patch.object(C.time,'monotonic',side_effect=lambda:clock[0]):
   result=C.stop_build_account(4294967294,C.new_ownership(()),settle=True)
  self.assertTrue(result['quiescent']);self.assertEqual(result['signalsSent'],0)
  result,sent,elapsed=self.stop([[daemon]],settle=True,seconds=60)
  self.assertEqual(sent,[]);self.assertFalse(result['quiescent']);self.assertTrue(result['ownedQuiescent']);self.assertGreaterEqual(elapsed,60)
  result,sent,elapsed=self.stop([[daemon]],settle=False,seconds=60)
  self.assertEqual(sent,[]);self.assertLess(elapsed,1);self.assertFalse(result['quiescent'])
 def test_an_unavailable_process_inventory_never_reads_as_quiescent(self):
  for rc,out in [(1,b''),(0,b''),(1,b'  41001 41001 -2 12 S Fri Dec  4 10:00:00 2026 sleep\n'),(0,b'garbage line\n'),(0,b'  41001 41001 -2 12 S sleep 9\n'),(0,b'  41001 41001 -2 12 S Fri Dec  4 10:00 2026 x y\n')]:
   with self.subTest(rc=rc,out=out),mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],rc,out,b'')),self.assertRaises(ValueError):C.build_rows(4294967294)
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],0,b'  41001 41001 -2 12 S Fri Dec  4 10:00:00 2026 sleep 9\n  41002 41002 501 9 S Fri Dec 14 10:00:01 2026 zsh\n',b'')),mock.patch.object(C.os,'getsid',return_value=41001):
   self.assertEqual(C.build_rows(4294967294),[{'pid':41001,'pgid':41001,'sid':41001,'start':'Fri Dec 4 10:00:00 2026','rssKiB':12}])
  with mock.patch.object(C,'build_rows',side_effect=ValueError('Process inventory unavailable')):
   self.assertEqual((lambda r:(r['quiescent'],r['ownedQuiescent']))(C.guarded_stop(C.stop_build_account,4294967294,C.new_ownership(()))),(False,False))
 def test_a_zombie_is_not_a_running_build_process(self):
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],0,b'  41001 41001 -2 0 Z Fri Dec  4 10:00:00 2026 <defunct>\n  41003 41003 -2 12 S Fri Dec  4 10:00:00 2026 sleep 9\n',b'')),mock.patch.object(C.os,'getsid',return_value=41003):
   self.assertEqual([r['pid'] for r in C.build_rows(4294967294)],[41003])
  child=subprocess.Popen(['/bin/sh','-c','exit 7']);deadline=time.time()+10
  try:
   while time.time()<deadline and not any(int(l.split()[0])==child.pid and l.split()[1].startswith('Z') for l in subprocess.run(['/bin/ps','-axo','pid=,stat='],capture_output=True,text=True).stdout.splitlines() if l.strip()):time.sleep(0.05)
   self.assertNotIn(child.pid,[r['pid'] for r in C.build_rows(os.getuid())])
  finally:child.wait()
 def test_a_build_process_reusing_a_baseline_pid_is_new(self):
  listing=b'  41001 41001 -2 12 S Thu Dec  3 09:00:00 2026 launchd-helper\n  41002 41002 -2 12 S Fri Dec  4 10:00:00 2026 rustc\n'
  ownership={'baseline':frozenset({(41001,'Thu Dec 3 09:00:00 2026'),(41002,'Thu Dec 3 09:00:05 2026')}),'sessions':{41002:'Fri Dec 4 10:00:00 2026'},'members':{}}
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],0,listing,b'')),mock.patch.object(C.os,'getsid',side_effect=lambda pid:pid):
   self.assertEqual([(r['pid'],r['owned']) for r in C.build_rows(4294967294,ownership)],[(41002,True)])
 def attributed(self,ownership,starts,members):
  rows=[{'pid':pid,'sid':sid,'start':start} for pid,sid,start in members];C.attribute(rows,starts,ownership)
  return {row['pid']:row['owned'] for row in rows}
 def test_a_session_whose_id_a_later_process_reused_is_not_owned(self):
  leader,later='Fri Dec 4 10:00:00 2026','Fri Dec 4 11:30:00 2026'
  ownership={'baseline':frozenset(),'sessions':{41001:leader},'members':{}}
  # A live process holding the session id with another start time leads a later session.
  self.assertEqual(self.attributed(ownership,{41001:later,41005:later},[(41005,41001,later)]),{41005:False})
  # A member of a session the run never started.
  self.assertEqual(self.attributed(ownership,{41006:leader},[(41006,41006,leader)]),{41006:False})
 def test_a_leaderless_session_with_no_confirmed_member_is_ambiguous(self):
  # The run's session emptied and its id was reused by a session whose leader has also exited:
  # nothing ties the remaining member to the run, so it is not signalled.
  ownership={'baseline':frozenset(),'sessions':{41001:'Fri Dec 4 10:00:00 2026'},'members':{41001:frozenset({(41002,'Fri Dec 4 10:00:01 2026')})}}
  self.assertEqual(self.attributed(ownership,{41009:'Fri Dec 4 12:00:05 2026'},[(41009,41001,'Fri Dec 4 12:00:05 2026')]),{41009:False})
  self.assertEqual(ownership['members'][41001],frozenset())
  # Once continuity is lost it is not regained by a later listing.
  self.assertEqual(self.attributed(ownership,{41002:'Fri Dec 4 10:00:01 2026'},[(41002,41001,'Fri Dec 4 10:00:01 2026')]),{41002:False})
 def test_a_session_stays_the_runs_while_its_leader_or_a_confirmed_member_lives(self):
  leader,child,late='Fri Dec 4 10:00:00 2026','Fri Dec 4 10:00:01 2026','Fri Dec 4 10:04:09 2026'
  ownership={'baseline':frozenset(),'sessions':{41001:leader},'members':{}}
  self.assertEqual(self.attributed(ownership,{41001:leader,41002:child},[(41001,41001,leader),(41002,41001,child)]),{41001:True,41002:True})
  # The leader has exited; the confirmed child still lives, so a process it started since is the run's too.
  self.assertEqual(self.attributed(ownership,{41002:child,41077:late},[(41002,41001,child),(41077,41001,late)]),{41002:True,41077:True})
  self.assertEqual(ownership['members'][41001],frozenset({(41002,child),(41077,late)}))
  # A recorded leader whose start time could not be read is never confirmed by its pid alone.
  unknown={'baseline':frozenset(),'sessions':{41001:None},'members':{}}
  self.assertEqual(self.attributed(unknown,{41001:leader},[(41001,41001,leader)]),{41001:False})
 def test_the_ownership_record_round_trips_its_confirmed_members(self):
  ownership={'baseline':frozenset({(7,'Thu Dec 3 09:00:00 2026')}),'sessions':{41001:'Fri Dec 4 10:00:00 2026',41100:None},
             'members':{41001:frozenset({(41002,'Fri Dec 4 10:00:01 2026'),(41003,'Fri Dec 4 10:00:02 2026')}),41100:frozenset()}}
  value=json.loads(json.dumps(C.ownership_record(4294967294,ownership)))
  restored=C.read_ownership(value);self.assertEqual({**restored,'members':{k:v for k,v in restored['members'].items() if v}},{**ownership,'members':{41001:ownership['members'][41001]}})
 def test_real_session_members_are_owned_and_a_process_that_left_the_session_is_not(self):
  # The leader starts a child in its own process group (as ninja does) and one that calls setsid (as a daemon does).
  code=('import os,subprocess,sys,time\nsleep=[sys.executable,"-I","-S","-c","import time;time.sleep(30)"]\n'
        'moved=subprocess.Popen(sleep,preexec_fn=os.setpgrp);left=subprocess.Popen(sleep,start_new_session=True)\n'
        'print(moved.pid,left.pid,flush=True);time.sleep(30)\n')
  leader=subprocess.Popen([sys.executable,'-I','-S','-c',code],start_new_session=True,stdout=subprocess.PIPE);outsider=subprocess.Popen([sys.executable,'-I','-S','-c','import time;time.sleep(30)'])
  moved=left=None
  try:
   moved,left=(int(v) for v in leader.stdout.readline().split())
   ownership=C.new_ownership(());ownership['sessions'][leader.pid]=C.process_start(leader.pid);unconfirmed=copy.deepcopy(ownership)
   rows={r['pid']:r for r in C.build_rows(os.getuid(),ownership) if r['pid'] in (leader.pid,moved,left,outsider.pid)}
   self.assertEqual({pid:rows[pid]['owned'] for pid in rows},{leader.pid:True,moved:True,left:False,outsider.pid:False})
   self.assertEqual((rows[moved]['pgid'],rows[moved]['sid']),(moved,leader.pid))
   # The leader exits: the child confirmed while it lived stays the run's; never confirmed, it is ambiguous.
   os.kill(leader.pid,signal.SIGKILL);leader.wait()
   self.assertEqual([r['owned'] for r in C.build_rows(os.getuid(),ownership) if r['pid']==moved],[True])
   self.assertEqual([r['owned'] for r in C.build_rows(os.getuid(),unconfirmed) if r['pid']==moved],[False])
  finally:
   for pid in (leader.pid,moved,left,outsider.pid):
    if pid is None:continue
    try:os.kill(pid,signal.SIGKILL)
    except ProcessLookupError:pass
   leader.wait();outsider.wait();leader.stdout.close()
 def test_the_controller_account_is_never_signalled(self):
  with mock.patch.object(C,'build_rows',side_effect=AssertionError('listed')),mock.patch.object(C.os,'kill',side_effect=AssertionError('signalled')):
   with self.assertRaisesRegex(ValueError,'controller account'):C.stop_build_account(os.getuid(),frozenset())
   with self.assertRaisesRegex(ValueError,'controller account'):C.stop_build_account(os.getuid()|0x100000000,frozenset())

class Outputs(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.source=Path(self.tmp.name).resolve();(self.source/'build/dist').mkdir(parents=True);self.limits={'captureBytes':1024,'captureFiles':10}
 def tearDown(self):self.tmp.cleanup()
 def test_real_single_link_files_are_listed(self):
  (self.source/'build/dist/rustc.tar.xz').write_bytes(b'r'*37);self.assertEqual(C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60),[{'file':'rustc.tar.xz','bytes':37}])
 def test_a_linked_output_root_member_or_directory_is_refused(self):
  outside=self.source/'outside';outside.mkdir();(outside/'x').write_bytes(b'x')
  (self.source/'build/dist/link').symlink_to(outside/'x')
  with self.assertRaisesRegex(ValueError,'Unsupported output member'):C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60)
  (self.source/'build/dist/link').unlink();(self.source/'build/dist/dir').symlink_to(outside)
  with self.assertRaisesRegex(ValueError,'Linked output directory'):C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60)
  (self.source/'build/dist/dir').unlink();os.link(outside/'x',self.source/'build/dist/hard')
  with self.assertRaisesRegex(ValueError,'Unsupported output member'):C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60)
  os.unlink(self.source/'build/dist/hard');(self.source/'build/dist').rmdir();(self.source/'build/dist').symlink_to(outside)
  with self.assertRaisesRegex(ValueError,'real directory'):C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60)
 def test_capture_limits_bound_the_inventory(self):
  (self.source/'build/dist/a').write_bytes(b'a'*1025)
  with self.assertRaisesRegex(ValueError,'capture limits'):C.physical_tree(self.source,self.source/'build/dist',self.limits,time.time()+60)
 def test_a_linked_receipt_directory_is_refused(self):
  outside=self.source/'outside';outside.mkdir();(outside/'metrics.json').write_bytes(b'{"x":1}')
  (self.source/'linked').symlink_to(outside)
  with self.assertRaisesRegex(ValueError,'real directory: linked'):C.physical_components(self.source,'linked/metrics.json')
  self.assertEqual(C.physical_components(self.source,'build/dist'),self.source/'build/dist')
 def test_receipt_copies_are_bounded_before_reading(self):
  big=self.source/'metrics.json';big.write_bytes(b'{}'+b' '*100)
  self.assertIn('refused',C.copy_bounded(big,self.source/'copy.json',64));self.assertFalse((self.source/'copy.json').exists())
  self.assertEqual(C.copy_bounded(big,self.source/'copy.json',4096)['bytes'],102);self.assertIsNone(C.copy_bounded(self.source/'absent.json',self.source/'x',64))

class Tools(unittest.TestCase):
 def test_selected_tools_are_bound_by_the_bytes_the_build_path_resolves(self):
  with tempfile.TemporaryDirectory() as folder:
   first=Path(folder)/'first';second=Path(folder)/'second';first.mkdir();second.mkdir()
   for where,body in [(first,b'#!/bin/sh\necho first-make 4127\n'),(second,b'#!/bin/sh\necho second-make\n')]:(where/'make').write_bytes(body);(where/'make').chmod(0o755)
   rows=C.tool_identities(str(first)+':'+str(second))
  self.assertEqual(set(rows),set(C.TOOLS));self.assertEqual(rows['make']['sha256'],hashlib.sha256(b'#!/bin/sh\necho first-make 4127\n').hexdigest());self.assertIsNone(rows['xar'])

class Volumes(unittest.TestCase):
 def test_a_volume_that_ignores_ownership_is_refused(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder).resolve();mount=str(root/'case-work')
   def quick(argv,**k):
    if argv[1:3]==['apfs','addVolume']:return subprocess.CompletedProcess(argv,0,b'',b'')
    if argv[1:3]==['info','-plist']:return subprocess.CompletedProcess(argv,0,plistlib.dumps({'MountPoint':mount,'VolumeName':'rust198-4413-1','DeviceIdentifier':'disk3s9','GlobalPermissionsEnabled':False}),b'')
    return subprocess.CompletedProcess(argv,0,b'',b'')
   with mock.patch.object(C,'container_of',return_value=('disk3','APFS')),mock.patch.object(C,'quick',side_effect=quick),mock.patch.object(C,'case_probe',side_effect=AssertionError('probed')):
    with self.assertRaisesRegex(ValueError,'enforces ownership'):C.create_volume(root,{'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':'1'})
 def test_a_failed_volume_creation_that_left_a_volume_is_not_replaced_by_an_image(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder).resolve();calls=[]
   def quick(argv,**k):calls.append(argv[:3]);return subprocess.CompletedProcess(argv,1,b'',b'mount failed')
   with mock.patch.object(C,'container_of',return_value=('disk3','APFS')),mock.patch.object(C,'quick',side_effect=quick),mock.patch.object(C,'apfs_volumes',return_value=['disk3s9']):
    with self.assertRaisesRegex(ValueError,'after creating a volume'):C.create_volume(root,{'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':'1'})
   self.assertNotIn(['/usr/bin/hdiutil','create','-type'],calls);self.assertEqual(json.loads((root/'VOLUME.json').read_bytes())['kind'],'apfs-volume')

 def test_this_runs_volume_is_found_by_name_and_ambiguity_is_refused(self):
  calls=[]
  def quick(argv,**k):calls.append(argv);return subprocess.CompletedProcess(argv,0,b'',b'')
  volume={'kind':'apfs-volume','mount':'/synthetic/case-work'}
  with mock.patch.object(C,'apfs_volumes',side_effect=[['disk3s9'],[]]),mock.patch.object(C,'quick',side_effect=quick):self.assertEqual(C.remove_volume(volume,'rust198-1-1')['deleted'],['disk3s9'])
  self.assertEqual(calls,[['/usr/sbin/diskutil','apfs','deleteVolume','disk3s9']])
  with mock.patch.object(C,'apfs_volumes',return_value=['disk3s9','disk3s10']),mock.patch.object(C,'quick',side_effect=AssertionError('no deletion')),self.assertRaisesRegex(ValueError,'Ambiguous'):C.remove_volume(volume,'rust198-1-1')
  with mock.patch.object(C,'apfs_volumes',side_effect=[['disk3s9'],['disk3s9']]),mock.patch.object(C,'quick',side_effect=quick),self.assertRaisesRegex(ValueError,'still present'):C.remove_volume(volume,'rust198-1-1')
  with mock.patch.object(C,'quick',return_value=subprocess.CompletedProcess([],1,b'',b'')),self.assertRaisesRegex(ValueError,'inventory unavailable'):C.apfs_volumes('rust198-1-1')

class Cleanup(unittest.TestCase):
 """Cleanup keeps the volume and the namespace while any process the run owns survives."""
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()/'checktrail-rust198-4413-1';(self.root/'receipts').mkdir(parents=True)
  self.c={'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'d'*40};self.account=Account(pw_uid=4242,pw_gid=4242);self.removed=[]
  C.write_json(self.root/'VOLUME.json',{'kind':'apfs-volume','name':'rust198-4413-1','mount':str(self.root/'case-work')})
 def tearDown(self):self.tmp.cleanup()
 def owned(self):C.write_json(self.root/'receipts/PROCESS-OWNERSHIP.json',{'uid':4242,'baseline':[],'sessions':[[9101,'Mon Dec  1 10:00:00 2026']],'members':[]})
 def cleanup(self,stop):
  def remove(volume,name):self.removed.append(name);return {'kind':'apfs-volume','deleted':['disk3s9']}
  with mock.patch.object(C,'context',return_value=self.c),mock.patch.object(C,'root_for',return_value=self.root),mock.patch.object(C,'NAMESPACE_UID',os.getuid()),mock.patch.object(C,'build_account',return_value=self.account),mock.patch.object(C,'stop_build_account',side_effect=stop),mock.patch.object(C,'build_rows',return_value=[]),mock.patch.object(C,'remove_volume',side_effect=remove),mock.patch('sys.stdout',new_callable=__import__('io').StringIO) as out:
   code=C.cleanup(None)
  return code,json.loads(out.getvalue())
 def survivor(self):return {'pid':9102,'pgid':9102,'sid':9101,'start':'Mon Dec  1 10:00:01 2026','rssKiB':512,'owned':True}
 def test_an_owned_survivor_keeps_the_volume_and_the_namespace_and_withholds_credit(self):
  self.owned()
  code,r=self.cleanup(lambda uid,ownership,**k:{'signalsSent':2,'survivors':[self.survivor()],'unattributed':[],'ownedQuiescent':False,'quiescent':False,'seconds':60})
  self.assertEqual(code,1);self.assertEqual(self.removed,[]);self.assertTrue(self.root.is_dir())
  self.assertEqual(r['volumeRemoval'],{'refused':'owned build processes survive; the volume is kept','survivors':1})
  self.assertEqual((r['namespaceRemoved'],r['creditWithheld']),(False,'owned build processes survive cleanup'))
 def test_a_stop_that_cannot_tell_keeps_the_volume(self):
  self.owned()
  def unavailable(uid,ownership,**k):raise ValueError('Process inventory unavailable')
  for stop in (unavailable,lambda uid,ownership,**k:{'signalsSent':0,'survivors':[],'unattributed':[]}):
   with self.subTest(stop=stop):
    code,r=self.cleanup(stop)
    self.assertEqual((code,self.removed,r['namespaceRemoved']),(1,[],False));self.assertIn('refused',r['volumeRemoval']);self.assertIn('creditWithheld',r)
 def test_an_unattributed_process_alone_does_not_keep_the_volume(self):
  self.owned()
  code,r=self.cleanup(lambda uid,ownership,**k:{'signalsSent':0,'survivors':[],'unattributed':[dict(self.survivor(),owned=False)],'ownedQuiescent':True,'quiescent':False,'seconds':60})
  self.assertEqual((code,self.removed,r['namespaceRemoved']),(0,['rust198-4413-1'],True));self.assertNotIn('creditWithheld',r);self.assertFalse(self.root.exists())
 def test_a_run_that_started_no_command_signals_nothing_and_removes_its_volume(self):
  code,r=self.cleanup(lambda *a,**k:self.fail('no build started, so nothing is stopped'))
  self.assertEqual((code,self.removed,r['namespaceRemoved']),(0,['rust198-4413-1'],True));self.assertNotIn('creditWithheld',r)

class Staging(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve();self.dist=self.root/'source/build/dist';self.dist.mkdir(parents=True);(self.root/'receipts').mkdir()
  self.c={'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':'1','GITHUB_SHA':'b'*40}
 def tearDown(self):self.tmp.cleanup()
 def finalize(self,names):
  rows=[]
  for n in names:
   body=('member '+n).encode();rows.append({'file':n,'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()})
   if not (self.dist/n).exists():(self.dist/n).write_bytes(body)
  C.write_json(self.root/'receipts/BUILD.json',{'classification':'source-built','distInventory':rows});C.write_json(self.root/'receipts/PREPARE.json',{'materialization':{'source':str(self.root/'source')}})
  with mock.patch.object(C,'context',return_value=self.c),mock.patch.object(C,'root_for',return_value=self.root),mock.patch('sys.stdout',new_callable=__import__('io').StringIO):return C.finalize(None)
 def test_a_verified_dist_is_published_whole(self):
  self.assertEqual(self.finalize(['rustc-1.98.0-aarch64-apple-darwin.tar.xz','cargo-1.98.0-aarch64-apple-darwin.tar.xz']),0)
  self.assertEqual(sorted(p.name for p in (self.root/'dist-upload').iterdir()),['cargo-1.98.0-aarch64-apple-darwin.tar.xz','rustc-1.98.0-aarch64-apple-darwin.tar.xz'])
 def test_a_dist_that_does_not_fit_beside_the_receipts_is_not_staged(self):
  with mock.patch.object(C.shutil,'disk_usage',return_value=types.SimpleNamespace(free=C.DISK_RESERVE_BYTES+10)),self.assertRaisesRegex(ValueError,'Free space for the verified dist copy'):self.finalize(['rustc-1.98.0-aarch64-apple-darwin.tar.xz'])
  self.assertFalse((self.root/'dist-staging').exists());self.assertFalse((self.root/'dist-upload').exists())
 def test_case_only_name_pairs_are_refused_before_publication(self):
  with self.assertRaisesRegex(ValueError,'differ only in case'):self.finalize(['Rust.tar.xz','rust.tar.xz'])
  self.assertFalse((self.root/'dist-upload').exists())

class Context(unittest.TestCase):
 def env(self,attempt):return {'GITHUB_RUN_ID':'4413','GITHUB_RUN_ATTEMPT':attempt,'GITHUB_SHA':'c'*40,'GITHUB_REF':'refs/heads/main','GITHUB_EVENT_NAME':'workflow_dispatch','GITHUB_REPOSITORY':C.REPOSITORY,'GITHUB_WORKFLOW_REF':C.REPOSITORY+'/'+C.WORKFLOW+'@refs/heads/main','GITHUB_ACTIONS':'true','RUNNER_ENVIRONMENT':'github-hosted','RUNNER_ARCH':'ARM64'}
 def test_only_the_first_attempt_of_a_main_dispatch_runs(self):
  with mock.patch.dict(os.environ,self.env('1'),clear=True):self.assertEqual(C.context()['GITHUB_RUN_ATTEMPT'],'1')
  with mock.patch.dict(os.environ,self.env('2'),clear=True),self.assertRaisesRegex(ValueError,'First attempt'):C.context()
  e=self.env('1');e['GITHUB_REF']='refs/heads/agent/x'
  with mock.patch.dict(os.environ,e,clear=True),self.assertRaisesRegex(ValueError,'on main'):C.context()

class Logs(unittest.TestCase):
 def test_the_tail_keeps_the_latest_bytes_without_copying_per_read(self):
  with tempfile.TemporaryFile() as stream,mock.patch.object(C,'TAIL_BYTES',1000):
   logs=C.Logs(Path('.'));body=b''.join(b'line %05d\n'%i for i in range(5000))
   for i in range(0,len(body),37):logs.feed(stream,body[i:i+37])
   self.assertEqual(logs.tail,body[-1000:]);self.assertLess(logs.held,1000+37);self.assertEqual(logs.last_line(),'line 04999')
 def test_step_lines_split_across_reads_are_kept_and_bytes_capped(self):
  with tempfile.TemporaryFile() as stream,mock.patch.object(C,'LOG_BYTES',40):
   logs=C.Logs(Path('.'));logs.feed(stream,b'noise\nBuil');logs.feed(stream,b'ding LLVM for aarch64-apple-darwin\n  finished in 1234.567 seconds\nx')
   stream.seek(0);self.assertEqual(len(stream.read()),40)
  self.assertEqual([s['line'] for s in logs.steps],['Building LLVM for aarch64-apple-darwin','  finished in 1234.567 seconds']);self.assertEqual(logs.last_line(),'x')

class Record(unittest.TestCase):
 """The public A06 attempt record agrees with the pins this carrier enforces."""
 def setUp(self):self.r=json.loads((HERE.parent.parent/'docs/measurements/rust198-original-producer-2026-12-05.json').read_bytes());self.p=profile()
 def test_verified_inputs_are_the_profile_pins_under_the_pinned_key(self):
  v=self.r['verifiedOnHostedRunner'];self.assertEqual({i['id']:(i['url'],i['bytes'],i['sha256']) for i in v['inputs']},{i['id']:(i['url'],i['bytes'],i['sha256']) for i in self.p['inputs']})
  self.assertTrue(all(i['signature']['primaryKeyFingerprint']==C.RUST_KEY_FINGERPRINT for i in v['inputs']))
  self.assertEqual((v['releaseKey']['sha256'],v['releaseKey']['primaryFingerprint']),(C.RUST_KEY_SHA256,C.RUST_KEY_FINGERPRINT))
  self.assertEqual({k:v['stage0ChannelManifest'][k] for k in ['url','bytes','sha256']},C.CHANNEL);self.assertEqual(v['stage0ChannelManifest']['crossCheckedStage0Archives'],3)
  self.assertEqual((v['sccache']['bytes'],v['sccache']['sha256']),(self.p['originalSccache']['bytes'],self.p['originalSccache']['sha256']))
 def test_a_setup_failure_claims_neither_a_build_nor_a_measurement(self):
  o=self.r['outcome'];self.assertEqual(o['classification'],'setup-failure')
  self.assertEqual((o['originalCommandsStarted'],o['section2aMeasurement'],o['sourceBuildFacetEstablished']),(False,False,False))
  build=[s for j in self.r['jobs'] if j['name']=='producer' for s in j['steps'] if s['name'].startswith('Run the original configure')]
  self.assertEqual([s['conclusion'] for s in build],['skipped'])
 def test_notice_members_are_the_selected_three_and_bodies_stay_private(self):
  # Read as data: importing the custody module would load its own `common` into this interpreter.
  tree=ast.parse((HERE.parent/'native-rust198-notices/notice_custody.py').read_text())
  files=next(ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign) and [t.id for t in node.targets if isinstance(t,ast.Name)]==['FILES'])
  n=self.r['xcodeNotices'];self.assertEqual([(m['name'],m['bytes']) for m in n['members']],[tuple(f) for f in files])
  self.assertEqual(n['recipientPublicSHA256'],hashlib.sha256((HERE.parent/'native-rust198-notices/recipient-public.json').read_bytes()).hexdigest())
  self.assertEqual((n['bodiesPublic'],n['recoveredAuthenticated'],n['xcodeBuild']),(False,True,'17C52'))
 def test_the_record_names_no_private_location(self):
  text=json.dumps(self.r);self.assertNotIn('/Users/',text);self.assertNotIn('checktrail-evidence',text)
  self.assertTrue(all(re.fullmatch(r'[A-Za-z0-9_./-]+',row['file']) and not row['file'].startswith('/') for row in self.r['privateReceipts']+self.r['diagnostic']['privateReceipts']))

class Cohort(unittest.TestCase):
 def test_cohort_lists_every_carrier_file_and_the_workflow_pins_it(self):
  raw=(HERE/'PUBLIC-COHORT.json').read_bytes();self.assertEqual(raw,C.cohort_body(C.cohort_rows()))
  workflow=(HERE.parent/'workflows/native-rust198-producer.yml').read_text()
  self.assertIn("hexdigest()=='"+hashlib.sha256(raw).hexdigest()+"'",workflow)
  notices=(HERE.parent/'native-rust198-notices/PUBLIC-COHORT.json').read_bytes();self.assertIn("hexdigest()=='"+hashlib.sha256(notices).hexdigest()+"'",workflow)
 def test_the_pinned_release_key_is_committed(self):
  body=(HERE/C.RUST_KEY_FILE).read_bytes();self.assertEqual((len(body),hashlib.sha256(body).hexdigest()),(C.RUST_KEY_BYTES,C.RUST_KEY_SHA256))

if __name__=='__main__':unittest.main()
