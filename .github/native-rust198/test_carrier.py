"""Synthetic controls for the budget-aligned Rust carrier: no upstream source or SDK runs."""
from pathlib import Path
import copy,hashlib,json,os,signal,subprocess,sys,tempfile,time,types,unittest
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

def sequence_result(phases,failure=None,complete=False):
 return {'sequence':{'phases':[{'phase':n,'exitCode':c} for n,c in phases],'failure':failure,'originalCommandsComplete':complete},'distComplete':complete,'quiescence':{'quiescent':True},'finishedBeforeWindowEnd':True}

class Classification(unittest.TestCase):
 def test_complete_quiescent_dist_inside_the_window_is_source_built(self):
  self.assertEqual(C.classify(sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0),('sccache-stop',0)],complete=True)),'source-built')
 def test_a_late_or_unquiescent_complete_run_is_not_source_built(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0)],complete=True);r['finishedBeforeWindowEnd']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',0)],complete=True);r['quiescence']['quiescent']=False
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_window_stop_during_dist_is_budget_exhaustion(self):
  r=sequence_result([('configure',0),('prepare-attempt-2',0),('original-dist',None)],{'type':'BudgetWindowExhausted','reason':'x'})
  self.assertEqual(C.classify(r),'budget-exhausted')
 def test_window_stop_before_prepare_passed_is_not_exhaustion(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',None)],{'type':'BudgetWindowExhausted','reason':'x'})
  self.assertEqual(C.classify(r),'controller-or-infrastructure-defect')
 def test_a_nonzero_exit_is_a_command_failure(self):
  r=sequence_result([('configure',0),('prepare-attempt-1',0),('original-dist',1)],{'type':'ValueError','reason':'Original full default dist failed'})
  self.assertEqual(C.classify(r),'original-command-failed')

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
 def state(self):return {'profile':self.p,'phases':[],'phase':None,'timeline':[],'volume':str(self.root),'nextSample':time.time()+3600,'nextHeartbeat':time.time()+3600,'sampleErrors':0,'baseline':frozenset()}
 def stopper(self,process):
  def stop(uid,baseline):
   self.stops.append(uid)
   try:os.killpg(process[-1].pid,signal.SIGKILL)
   except ProcessLookupError:pass
   return {'quiescent':True,'survivors':[],'signalsSent':1,'seconds':0}
  return stop
 def runner(self,window_end,state):
  logs=C.Logs(self.root);held=self.held;real=subprocess.Popen
  def spawn(*a,**k):held.append(real(*a,**k));return held[-1]
  run=C.make_runner({'PATH':'/usr/bin:/bin'},self.account,logs,self.root,window_end,state,self.stopper(held));return run,logs,spawn
 def test_dist_still_running_at_the_window_end_is_stopped_as_exhaustion(self):
  # sequence.py hands dist the rest of the window less its 30 second report reserve,
  # so the dist limit arrives just before the window end itself.
  state=self.state();run,logs,spawn=self.runner(time.time()+32.5,state);self.p['dist']=['/bin/sh','-c','echo "Building stage1 compiler artifacts (stage0 -> stage1)"; exec sleep 60']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   started=time.monotonic()
   with self.assertRaisesRegex(C.BudgetWindowExhausted,'original-dist'):run(self.p['dist'],self.root,2.5)
  self.assertLess(time.monotonic()-started,30);row=state['phases'][0];self.assertEqual((row['phase'],row['stoppedBy']),('original-dist','window'));self.assertEqual(self.stops,[os.getuid()])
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
 def test_exit_codes_and_prepare_attempts_are_recorded_per_phase(self):
  state=self.state();run,_,spawn=self.runner(time.time()+600,state);self.p['prepare']=['/bin/sh','-c','exit 3']
  with mock.patch.object(C.subprocess,'Popen',side_effect=spawn):
   self.assertEqual(run(self.p['prepare'],self.root,600),3);self.assertEqual(run(self.p['prepare'],self.root,600),3)
  self.assertEqual([(r['phase'],r['exitCode']) for r in state['phases']],[('prepare-attempt-1',3),('prepare-attempt-2',3)])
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
 def run_build(self,dist,window_seconds):
  p=profile();p['configure']=['/bin/sh','-c','echo "configure: synthetic" ; echo "[build]" > bootstrap.toml'];p['prepare']=['/bin/sh','-c','exit 0'];p['dist']=dist
  p['budget']={**p['budget'],'preparationLimitSeconds':10**6};b=p['budget'];now=time.time()
  job=now-(b['jobSeconds']-b['setupAllowanceSeconds']-b['finalizationReserveSeconds']-b['stopMarginSeconds'])+window_seconds
  C.write_json(self.root/'receipts/PREPARE.json',{'complete':True,'context':self.c,'jobStartEpoch':job,'materialization':{'source':str(self.source)},'volume':{'mount':str(self.root/'case-work')},'host':{'developerDir':'/synthetic/dev','sdkPath':'/synthetic/sdk'},'buildAccount':{'name':'synthetic'}})
  account=Account(pw_uid=os.getuid(),pw_gid=os.getgid());stopped=[];held=[];real=subprocess.Popen
  def spawn(*a,**k):
   # Only the original commands lead their own session; host queries share this one.
   process=real(*a,**k)
   if k.get('start_new_session'):held.append(process)
   return process
  def stop(uid,baseline):
   # Stands in for stopping the build account: only the groups this test started.
   stopped.append(uid)
   for process in held:
    try:os.killpg(process.pid,signal.SIGKILL)
    except (ProcessLookupError,PermissionError):pass
   return {'quiescent':True,'survivors':[],'signalsSent':len(held),'seconds':0}
  with mock.patch.object(C,'context',return_value=self.c),mock.patch.object(C,'root_for',return_value=self.root),mock.patch.object(C,'validate_profile',return_value=p),mock.patch.object(C,'read_job_clock',return_value=job),mock.patch.object(C,'build_account',return_value=account),mock.patch.object(C,'stop_build_account',side_effect=stop),mock.patch.object(C.subprocess,'Popen',side_effect=spawn),mock.patch.object(C,'MINIMUM_WINDOW_SECONDS',1),mock.patch.object(C,'HEARTBEAT_SECONDS',3600),mock.patch('sys.stdout',new_callable=__import__('io').StringIO):
   code=C.build(types.SimpleNamespace(job_clock='/synthetic/clock'))
  for process in held:process.wait(timeout=10)
  return code,json.loads((self.root/'receipts/BUILD.json').read_bytes()),stopped
 def test_a_dist_still_running_at_the_window_end_is_recorded_as_measured_exhaustion(self):
  code,r,stopped=self.run_build(['/bin/sh','-c','echo "Building LLVM for aarch64-apple-darwin"; exec sleep 45'],36.5)
  self.assertEqual((code,r['classification']),(2,'budget-exhausted'));self.assertEqual([x['phase'] for x in r['phases']][:3],['configure','prepare-attempt-1','original-dist'])
  dist=r['phases'][2];self.assertEqual(dist['stoppedBy'],'window');self.assertLess(dist['stopEpoch'],r['window']['windowEndEpoch']);self.assertGreater(dist['stopEpoch'],r['window']['windowEndEpoch']-40)
  self.assertEqual(r['sequence']['failure']['type'],'BudgetWindowExhausted');self.assertIn('Building LLVM for aarch64-apple-darwin',[x['line'] for x in r['stepLines']])
  self.assertEqual(r['generatedConfiguration']['bytes'],8);self.assertFalse(r['distComplete']);self.assertTrue(stopped)
 def test_a_complete_dist_inside_the_window_is_source_built_with_its_catalog(self):
  names=profile()['minimumSDKArtifactNames'];make='mkdir -p build/dist && '+' && '.join('printf %s '+n+' > build/dist/'+n for n in names)
  code,r,_=self.run_build(['/bin/sh','-c',make],600)
  self.assertEqual((code,r['classification']),(0,'source-built'));self.assertTrue(r['finishedBeforeWindowEnd'])
  self.assertEqual({x['file']:x['bytes'] for x in r['distInventory']},{n:len(n) for n in names})
  self.assertEqual([(x['phase'],x['exitCode']) for x in r['phases']],[('configure',0),('prepare-attempt-1',0),('original-dist',0),('sccache-stop',0)])
 def test_a_dist_missing_a_selected_archive_is_not_source_built(self):
  names=profile()['minimumSDKArtifactNames'];make='mkdir -p build/dist && printf x > build/dist/'+names[0]
  code,r,_=self.run_build(['/bin/sh','-c',make],600)
  self.assertEqual((code,r['classification'],r['distComplete']),(1,'controller-or-infrastructure-defect',False))

class Stop(unittest.TestCase):
 def test_every_new_build_account_process_is_signalled_and_survivors_reported(self):
  rows=[[{'pid':41001,'pgid':41001,'rssKiB':1},{'pid':41002,'pgid':41001,'rssKiB':1}],[{'pid':41002,'pgid':41001,'rssKiB':1}],[{'pid':41002,'pgid':41001,'rssKiB':1}]]
  sent=[]
  def listing(uid,baseline):
   self.assertEqual((uid,baseline),(4294967294,frozenset({7})));return rows[min(len(sent),2)] if sent else rows[0]
  clock=[1000.0]
  def sleep(seconds):clock[0]+=seconds
  with mock.patch.object(C,'build_rows',side_effect=listing),mock.patch.object(C.os,'kill',side_effect=lambda pid,sig:sent.append((pid,int(sig)))),mock.patch.object(C.time,'sleep',side_effect=sleep),mock.patch.object(C.time,'monotonic',side_effect=lambda:clock[0]):
   result=C.stop_build_account(4294967294,frozenset({7}),seconds=15.2)
  self.assertEqual(sent[:2],[(41001,int(signal.SIGTERM)),(41002,int(signal.SIGTERM))]);self.assertIn((41002,int(signal.SIGKILL)),sent)
  self.assertFalse(result['quiescent']);self.assertEqual([r['pid'] for r in result['survivors']],[41002])
 def test_the_controller_account_is_never_signalled(self):
  with mock.patch.object(C,'build_rows',side_effect=AssertionError('listed')),mock.patch.object(C.os,'kill',side_effect=AssertionError('signalled')):
   with self.assertRaisesRegex(ValueError,'controller account'):C.stop_build_account(os.getuid(),frozenset())
   with self.assertRaisesRegex(ValueError,'controller account'):C.stop_build_account(os.getuid()|0x100000000,frozenset())

class Logs(unittest.TestCase):
 def test_step_lines_split_across_reads_are_kept_and_bytes_capped(self):
  with tempfile.TemporaryFile() as stream,mock.patch.object(C,'LOG_BYTES',40):
   logs=C.Logs(Path('.'));logs.feed(stream,b'noise\nBuil');logs.feed(stream,b'ding LLVM for aarch64-apple-darwin\n  finished in 1234.567 seconds\nx')
   stream.seek(0);self.assertEqual(len(stream.read()),40)
  self.assertEqual([s['line'] for s in logs.steps],['Building LLVM for aarch64-apple-darwin','  finished in 1234.567 seconds']);self.assertEqual(logs.last_line(),'x')

class Cohort(unittest.TestCase):
 def test_cohort_lists_every_carrier_file_and_the_workflow_pins_it(self):
  raw=(HERE/'PUBLIC-COHORT.json').read_bytes();self.assertEqual(raw,C.cohort_body(C.cohort_rows()))
  workflow=(HERE.parent/'workflows/native-rust198-producer.yml').read_text()
  self.assertIn("hexdigest()=='"+hashlib.sha256(raw).hexdigest()+"'",workflow)
  notices=(HERE.parent/'native-rust198-notices/PUBLIC-COHORT.json').read_bytes();self.assertIn("hexdigest()=='"+hashlib.sha256(notices).hexdigest()+"'",workflow)
 def test_the_pinned_release_key_is_committed(self):
  body=(HERE/C.RUST_KEY_FILE).read_bytes();self.assertEqual((len(body),hashlib.sha256(body).hexdigest()),(C.RUST_KEY_BYTES,C.RUST_KEY_SHA256))

if __name__=='__main__':unittest.main()
