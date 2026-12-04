"""Synthetic first-party composition controls; no SDK/project execution or GET."""
import contextlib,hashlib,importlib.util,io,json,os,resource,shutil,signal,stat,struct,subprocess,sys,tempfile,threading,time,unittest,uuid
from pathlib import Path
from unittest.mock import patch
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('controller_under_test',HERE/'native-controller.py');C=importlib.util.module_from_spec(spec);spec.loader.exec_module(C)
MANIFEST=json.loads((HERE/'native-inputs.json').read_bytes())
LOCKS={'Cargo.lock':'bf2323906cebdc3c72d307d70c0b5da58d83098590a842ee3deb7f5a7af5db82','package-lock.json':'79e6bf76f4898222e1359af392c9f49504987a4061f5c9dd57dea203dfe97980'}
MACHO=struct.pack('<8I',0xfeedfacf,0x0100000c,0,2,1,24,0,0)+struct.pack('<6I',0x32,24,1,11<<16,15<<16|5<<8,0)
class Response(io.BytesIO):
 status=200
 headers={}
 def __enter__(self):return self
 def __exit__(self,*args):self.close()
class Tests(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory(prefix='tree-firstparty-controls-');self.root=Path(self.temp.name).resolve()
 def tearDown(self):
  for f in self.root.rglob('*'):
   if f.is_dir() and not f.is_symlink():f.chmod(0o700)
  self.temp.cleanup()
 def write_outputs(self,source):
  for relative in C.OUTPUTS:
   path=source/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(MACHO if relative==C.OUTPUTS[0] else b'fresh synthetic output')
 def test_all_original_profiles_and_scopes(self):
  profiles=C.D.profiles(self.root/'source',self.root/'emsdk');self.assertEqual(len(profiles),14);self.assertEqual(profiles[-1]['argv'],['cargo','build','--release','--target=aarch64-apple-darwin','--features=wasm']);self.assertEqual(profiles[0]['argv'],['./emsdk','install','4.0.15']);self.assertEqual(profiles[0]['env'],{'EMSDK_KEEP_DOWNLOADS':'1'})
  self.assertEqual([p['env'].get('CJS') for p in profiles[9:13]],['true','true',None,None]);self.assertEqual([p['id'] for p in profiles if 'CFLAGS' in p['env']],['original-c-make']);self.assertTrue(all('test' not in p['argv'] for p in profiles));self.assertEqual([p['argv'][p['argv'].index('-DBUILD_SHARED_LIBS=OFF')] for p in profiles if '-DBUILD_SHARED_LIBS=OFF' in p['argv']],['-DBUILD_SHARED_LIBS=OFF'])
 def test_source_git_tree_modes_and_symlink(self):
  source=self.root/'source';source.mkdir();(source/'regular').write_bytes(b'original');(source/'executable').write_bytes(b'run');(source/'executable').chmod(0o755);(source/'link').symlink_to('regular');entries={'regular':('100644',C.G.git_blob(b'original')),'executable':('100755',C.G.git_blob(b'run')),'link':('120000',C.G.git_blob(b'regular'))};tree=C.G.git_tree(entries);proof=C.source_tree_proof(source,tree);self.assertEqual(proof['blobs'],3);(source/'executable').chmod(0o644)
  with self.assertRaisesRegex(ValueError,'Git tree'):C.source_tree_proof(source,tree)
 def test_installed_sdk_bound_file_and_escaping_link(self):
  root=self.root/'emsdk';root.mkdir();(root/'target').write_bytes(b'fixed');(root/'node').symlink_to('target');manifest={'installedSDKKeyFiles':[{'installedPath':'node','bytes':5,'sha256':hashlib.sha256(b'fixed').hexdigest()}]};self.assertEqual(len(C.installed_sdk_identity(self.root,manifest)),1);(root/'target').write_bytes(b'wrong')
  with self.assertRaisesRegex(ValueError,'identity differs'):C.installed_sdk_identity(self.root,manifest)
  (root/'node').unlink();outside=self.root/'outside';outside.write_bytes(b'fixed');(root/'node').symlink_to('../outside')
  with self.assertRaisesRegex(ValueError,'escaped'):C.installed_sdk_identity(self.root,manifest)
 def test_capture_all_original_outputs_and_bound_cmake_link(self):
  source=self.root/'source';source.mkdir();(self.root/'capture').mkdir();self.write_outputs(source);link=source/'build/shared/libtree-sitter.dylib';physical=link.with_name('libtree-sitter.0.27.dylib');link.rename(physical);link.symlink_to(physical.name);rows=C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()});self.assertEqual(len(rows),len(C.OUTPUTS));row=next(x for x in rows if x['sourcePath']=='build/shared/libtree-sitter.dylib');self.assertEqual(row['originalSourceLink'],physical.name);self.assertEqual((self.root/'capture/outputs'/row['sourcePath']).read_bytes(),physical.read_bytes());self.assertFalse((self.root/'capture/outputs'/row['sourcePath']).is_symlink())
 def test_missing_make_output_exports_nothing(self):
  source=self.root/'source';source.mkdir();(self.root/'capture').mkdir();self.write_outputs(source);(source/'libtree-sitter.a').unlink()
  with self.assertRaises(FileNotFoundError):C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()})
  self.assertFalse((self.root/'capture/outputs').exists())
 def test_escaping_or_hardlinked_outputs_export_nothing(self):
  source=self.root/'source';source.mkdir();(self.root/'capture').mkdir();self.write_outputs(source);path=source/C.OUTPUTS[-1];path.unlink();outside=self.root/'outside';outside.write_bytes(b'escape');path.symlink_to(outside)
  with self.assertRaisesRegex(ValueError,'escaping'):C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()})
  self.assertFalse((self.root/'capture/outputs').exists());path.unlink();os.link(outside,path)
  with self.assertRaisesRegex(ValueError,'hardlinked'):C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()})
 def test_wrong_cli_sdk_refuses_complete_capture(self):
  source=self.root/'source';source.mkdir();(self.root/'capture').mkdir();self.write_outputs(source);(source/C.OUTPUTS[0]).write_bytes(MACHO[:-8]+struct.pack('<2I',26<<16|2<<8,0))
  with self.assertRaisesRegex(ValueError,'15.5'):C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()})
 def test_manifest_partition_and_all_pin_validation(self):
  self.assertEqual(len(C.I.validate(MANIFEST)),543)
  for modify in [lambda m:m['cargo'].pop(),lambda m:m['primary'][0].update(sha256='g'*64),lambda m:m['primary'][0].update(url='https://nodejs.org.evil.invalid/input'),lambda m:m['primary'][0].update(bytes=m['primary'][0]['bytes']+1),lambda m:m['cargo'][0].update(sha256=m['cargo'][1]['sha256'])]:
   m=json.loads(json.dumps(MANIFEST));modify(m)
   with self.assertRaises(ValueError):C.I.validate(m)
 def synthetic_inputs(self):
  rows=[];bodies={}
  for i in range(543):
   body=('synthetic '+str(i)).encode();row={'id':'in'+str(i),'url':'https://registry.npmjs.org/synthetic/'+str(i),'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest(),'kind':'npm'};rows.append(row);bodies[row['url']]=body
  return rows,bodies
 def test_actual_whole_transport_result_reconciles_all543(self):
  rows,bodies=self.synthetic_inputs();opener=type('Opener',(),{'open':lambda s,req,**kw:Response(bodies[req.full_url])})()
  with patch.object(C.I,'validate',return_value=rows),patch.object(C.I.urllib.request,'build_opener',return_value=opener):proof=C.I.acquire({},self.root/'archives',C.P.Budget)
  saved=json.loads((self.root/'archives/CURATOR-RESULT.json').read_bytes());self.assertTrue(saved['complete']);self.assertEqual({r['id'] for r in saved['records']},{r['id'] for r in rows});self.assertEqual(saved['actualTransportBytes'],sum(r['bytes'] for r in rows));self.assertEqual(proof,saved)
  for r in saved['records']:self.assertEqual(C.M.digest(Path(r['file'])),r['sha256'])
 def test_transport_hash_failure_never_complete(self):
  rows,bodies=self.synthetic_inputs();bodies[rows[0]['url']]=b'X'*len(bodies[rows[0]['url']]);opener=type('Opener',(),{'open':lambda s,req,**kw:Response(bodies[req.full_url])})()
  with patch.object(C.I,'validate',return_value=rows),patch.object(C.I.urllib.request,'build_opener',return_value=opener):
   with self.assertRaisesRegex(ValueError,'incomplete'):C.I.acquire({},self.root/'archives',C.P.Budget)
  saved=json.loads((self.root/'archives/CURATOR-RESULT.json').read_bytes());self.assertFalse(saved['complete']);self.assertLess(len(saved['records']),543);self.assertIsNotNone(saved['failure'])
 def test_original_lock_guard_before_any_stage(self):
  source=self.root/'source';(source/'lib/binding_web').mkdir(parents=True);(source/'Cargo.lock').write_bytes(b'wrong');(source/'lib/binding_web/package-lock.json').write_bytes(b'wrong');native=type('Never',(),{'run':lambda *a: self.fail('lock failure must precede execution')})()
  with self.assertRaisesRegex(ValueError,'Cargo.lock differs'):C.D.run(native,source,self.root/'emsdk',{'RUSTFLAGS':'-D warnings','CARGO_NET_OFFLINE':'true'},lambda:None,lambda v:None)
 def test_output_byte_bound_precedes_any_export(self):
  source=self.root/'source';source.mkdir();(self.root/'capture').mkdir();self.write_outputs(source)
  with patch.dict(C.LIMITS,{'outputBytes':1}):
   with self.assertRaisesRegex(ValueError,'output bound'):C.capture_outputs(self.root,MANIFEST,{'buildUid':os.getuid()})
  self.assertFalse((self.root/'capture/outputs').exists())
 def test_offline_capture_failure_and_hash_corruption(self):
  spec=importlib.util.spec_from_file_location('capture_validator',HERE/'validate-capture.py');V=importlib.util.module_from_spec(spec);spec.loader.exec_module(V);root=self.root/'capture';root.mkdir();head='a'*40;result={'run':'1','attempt':'1','controllerCommit':head,'sourceCommit':MANIFEST['sourceCommit'],'sourceTree':MANIFEST['sourceTree'],'complete':False,'failure':{'reason':'observed refusal'}};file=root/'RESULT.json';file.write_text(json.dumps(result));index={'runId':'1','attempt':'1','controllerCommit':head,'files':[{'relativePath':'RESULT.json','bytes':file.stat().st_size,'sha256':C.M.digest(file)}]};(root/'CAPTURE-INDEX.json').write_text(json.dumps(index));self.assertFalse(V.validate(root,MANIFEST,'1','1',head)['acceptedOriginalProducerObservation']);file.write_bytes(file.read_bytes()+b' ')
  with self.assertRaisesRegex(ValueError,'hash mismatch'):V.validate(root,MANIFEST,'1','1',head)
 def test_offline_capture_missing_extra_link_and_owner(self):
  spec=importlib.util.spec_from_file_location('capture_validator2',HERE/'validate-capture.py');V=importlib.util.module_from_spec(spec);spec.loader.exec_module(V);root=self.root/'capture';root.mkdir();(root/'CAPTURE-INDEX.json').write_text(json.dumps({'runId':'1','attempt':'1','controllerCommit':'a'*40,'files':[]}));(root/'unexpected').write_bytes(b'extra')
  with self.assertRaisesRegex(ValueError,'Unindexed'):V.validate(root,MANIFEST,'1','1','a'*40)
  with self.assertRaisesRegex(ValueError,'owner'):V.validate(root,MANIFEST,'1','1','b'*40)
 def test_foreign_namespace_refused_before_any_file_access(self):
  with patch.object(C,'namespace',return_value=self.root/'owned'):
   with self.assertRaisesRegex(ValueError,'Foreign'):C.owned_marker(self.root/'foreign',{})
 def composition(self,failing=None,late=False):
  root=self.root/'run';calls=[];env={'GITHUB_SHA':'a'*40,'GITHUB_RUN_ID':'1','GITHUB_RUN_ATTEMPT':'1'};real_digest=C.D.digest
  def digest(path):return LOCKS[path.name] if path.name in LOCKS else real_digest(path)
  def ready(work,env):(work/'control/build-home').mkdir();return {'allDeclaredHostChecksObserved':True}
  def prepare(work,manifest,curated):
   for name in ['source','emsdk','cargo-home','npm-tool','downloads','inputs/node24/bin','inputs/rust/bin']:(work/name).mkdir(parents=True,exist_ok=True)
   (work/'source/lib/binding_web').mkdir(parents=True);(work/'source/Cargo.lock').write_bytes(b'synthetic lock');(work/'source/lib/binding_web/package-lock.json').write_bytes(b'synthetic lock')
  def acquire(manifest,out,budget):out.mkdir();return {'complete':True,'records':[]}
  testcase=self
  class Native:
   def __init__(self,work,host):self.work=work;self.receipts=[];self.baseline_nobody=set()
   def run(self,name,args,environment,cwd,seconds):
    calls.append((name,args,dict(environment)));record={'phase':name,'success':False};self.receipts.append(record)
    if name==failing:raise ValueError('synthetic actual phase refusal')
    work=self.work
    text={'sdk-runtime-rustc':'release: 1.98.0\nhost: aarch64-apple-darwin\n','sdk-runtime-cargo':'release: 1.98.0\n','sdk-runtime-node':'v24.18.0\n','sdk-runtime-npm':'11.16.0\n'}.get(name,'synthetic phase complete\n');log=work/'capture'/(name+'.log');log.write_text(text);record.update(success=True,log={'path':str(log)})
    if name=='sdk-npm-cache':(work/'npm-cache/proof.json').write_text(json.dumps({'lockedPaths':253,'uniqueArchives':245,'offlineReads':245,'corruptPayloadRejected':True,'restoredReads':245}))
    if name=='original-wasmtime-version':Path(environment['CHECKTRAIL_WASMTIME_VERSION_RECEIPT']).write_bytes(b'48.0.1\n')
    if name=='original-rust-cli':testcase.write_outputs(work/'source')
    return record
  fake_host={'buildUid':os.getuid(),'buildGid':os.getgid(),'buildHome':str(root/'home'),'tools':{k:{'path':'/usr/bin/'+k} for k in ['cmake','git','python3']},'developerDir':'/fixed/developer','sdk':'/fixed/sdk'}
  # Explicit injected metadata/transport/UID boundaries; real original-stage driver,
  # result writer, SDK version guard, output bytes/Mach-O checks remain exercised.
  with contextlib.ExitStack() as stack:
   for obj,name,value in [(C,'namespace',lambda e:root),(C.I,'validate',lambda m:[]),(C.N,'ps_rows',lambda:[]),(C.pwd,'getpwnam',lambda n:type('Account',(),{'pw_uid':os.getuid()})()),(C,'fresh_host',ready),(C,'runtime_host',lambda *a:fake_host),(C.I,'acquire',acquire),(C,'prepare_payload',prepare),(C,'own_tree',lambda *a:None),(C.N,'Native',Native),(C,'permission_admission',lambda *a,**k:None),(C,'freeze_emsdk',lambda *a:{'EMSDK_NODE':str(root/'emsdk/node/22.16.0_64bit/bin/node')}),(C.D,'digest',digest),(C,'owned_marker',lambda *a:{}),(C.signal,'setitimer',lambda *a:None)]:stack.enter_context(patch.object(obj,name,value))
   stack.enter_context(patch.dict(C.os.environ,env,clear=True))
   if late:
    start=[0]
    def clock():start[0]+=1;return 0 if start[0]==1 else 3601
    stack.enter_context(patch.object(C.time,'monotonic',clock))
   work,result=C.observe(MANIFEST)
  self.assertEqual(result,json.loads((work/'capture/RESULT.json').read_bytes()));return work,result,calls
 def test_whole_composition_physical_result_and_no_flag_leak(self):
  work,result,calls=self.composition();self.assertTrue(result['complete']);self.assertEqual(len(result['phases']),19);self.assertFalse(result['fullCompilerSDKSourceBuildLegalOrGateAClosureClaimed']);self.assertEqual(len(json.loads((work/'capture/OUTPUTS.json').read_bytes())['records']),12)
  byname={name:env for name,args,env in calls};self.assertEqual(byname['original-c-make']['CC'],'gcc');self.assertNotIn('CFLAGS',byname['original-rust-cli']);self.assertNotIn('CJS',byname['original-esm-debug']);self.assertEqual(byname['original-cjs-debug']['CJS'],'true');self.assertNotIn(str(work/'inputs/node24/bin'),byname['original-emsdk-install']['PATH'].split(':'));self.assertNotIn('EM_CACHE',byname['original-emsdk-install']);self.assertIn(str(work/'inputs/node24/bin'),byname['original-rust-cli']['PATH'].split(':'))
 def test_complete_capture_validator_reads_real_files_and_rejects_missing_stage(self):
  work,result,calls=self.composition();capture=work/'capture'
  for file in capture.rglob('*'):
   if file.is_file():file.chmod(0o644)
  spec=importlib.util.spec_from_file_location('capture_whole_success',HERE/'validate-capture.py');V=importlib.util.module_from_spec(spec);spec.loader.exec_module(V)
  names=['input-permissions','input-permissions-counterfactual','sdk-runtime-rustc','sdk-runtime-cargo','sdk-runtime-node','sdk-runtime-npm','sdk-npm-cache','original-emsdk-install','original-emsdk-activate','activated-sdk-permissions','activated-sdk-permissions-counterfactual','sdk-runtime-emsdk-node','sdk-runtime-emsdk-python']+[p['id'] for p in C.D.profiles(Path('/source'),Path('/emsdk'))][2:]
  settled={'complete':True,'leaderReaped':True,'groupAbsent':True,'ownershipUnknown':False,'signals':[]}
  result['phases']=[{'phase':n,'success':True,'exitCode':0,'unreapedBuildUidProcesses':[],'ownedProcessCleanup':dict(settled)} for n in names];(capture/'RESULT.json').write_text(json.dumps(result));(capture/'host-readiness').mkdir();(capture/'host-readiness/admission.json').write_text(json.dumps({'allDeclaredHostChecksObserved':True,'checks':{str(i):True for i in range(14)}}))
  for name in ['input-permissions','activated-sdk-permissions']:(capture/(name+'.json')).write_text(json.dumps({'metadataEndpointMatched':True,'observed':{'allSelectedEntriesReadableExecutableAndProtected':True,'failureCount':0}}))
  (capture/'ORIGINAL-SOURCE-TREES.json').write_text(json.dumps([{'id':r['id'],'observedTree':r['materialization']['sourceGitTree'],'complete':True} for r in MANIFEST['primary'] if r['materialization'].get('sourceGitTree')]))
  (capture/'CURATOR-RESULT.json').write_text(json.dumps({'complete':True,'records':[{'id':r['id'],'sha256':r['sha256'],'bytes':r['bytes']} for r in C.I.validate(MANIFEST)]}));(capture/'EMSDK-INSTALLED-IDENTITIES.json').write_text(json.dumps({'keyFiles':[{**r,'observed':{'bytes':r['bytes'],'sha256':r['sha256']}} for r in MANIFEST['installedSDKKeyFiles']]}))
  def index():
   rows=[{'relativePath':p.relative_to(capture).as_posix(),'bytes':p.stat().st_size,'sha256':C.M.digest(p)} for p in capture.rglob('*') if p.is_file() and p.name!='CAPTURE-INDEX.json'];(capture/'CAPTURE-INDEX.json').write_text(json.dumps({'runId':'1','attempt':'1','controllerCommit':'a'*40,'files':rows}))
  index();self.assertTrue(V.validate(capture,MANIFEST,'1','1','a'*40)['acceptedOriginalProducerObservation'])
  def write(phases):(capture/'RESULT.json').write_text(json.dumps({**result,'phases':phases}));index()
  # Near miss: a cleanup that had to signal its own group and then settled is complete evidence.
  phases=json.loads(json.dumps(result['phases']));phases[9]['ownedProcessCleanup']['signals']=[{'kind':'group','signal':15,'sent':True}];write(phases)
  self.assertTrue(V.validate(capture,MANIFEST,'1','1','a'*40)['acceptedOriginalProducerObservation'])
  broken=[('unreapedBuildUidProcesses',None),('unreapedBuildUidProcesses',[{'pid':4242}]),('ownedProcessCleanup',None),('ownedProcessCleanup',{**settled,'complete':False}),('ownedProcessCleanup',{**settled,'leaderReaped':False}),('ownedProcessCleanup',{**settled,'groupAbsent':False}),('ownedProcessCleanup',{**settled,'ownershipUnknown':True}),('ownedProcessCleanup',{k:v for k,v in settled.items() if k!='ownershipUnknown'})]
  for case,(key,value) in enumerate(broken):
   phases=json.loads(json.dumps(result['phases']));phases[(5*case+3)%len(phases)][key]=value;write(phases)
   with self.assertRaisesRegex(ValueError,'lifecycle evidence',msg=str((key,value))):V.validate(capture,MANIFEST,'1','1','a'*40)
  phases=json.loads(json.dumps(result['phases']));del phases[len(phases)-1]['ownedProcessCleanup'];write(phases)
  with self.assertRaisesRegex(ValueError,'lifecycle evidence'):V.validate(capture,MANIFEST,'1','1','a'*40)
  write(result['phases']);result['phases'].pop(3);(capture/'RESULT.json').write_text(json.dumps(result));index()
  with self.assertRaisesRegex(ValueError,'completion/order'):V.validate(capture,MANIFEST,'1','1','a'*40)
 def test_whole_composition_phase_failure_writes_unaccepted_result(self):
  work,result,calls=self.composition('original-cmake-static-build');self.assertFalse(result['complete']);self.assertIn('refusal',result['failure']['reason']);self.assertFalse((work/'capture/outputs').exists());self.assertNotIn('original-rust-cli',[x[0] for x in calls])
 def test_late_zero_is_revoked_in_physical_result(self):
  work,result,calls=self.composition(late=True);self.assertFalse(result['complete']);self.assertEqual(result['failure']['type'],'TimeoutError');self.assertIn('apparent completion',result['failure']['reason'])
class RunnerSignals(unittest.TestCase):
 """Real first-party children and real SIGTERM delivery to this controller process.

 Every fixture command ends on its own within seconds, so one orphaned by a runner
 that dies abruptly cannot run on. Each also carries a per-test token, and cleanup
 kills the process group of any process still carrying it, including after a test error."""
 def setUp(self):
  self.token='tree-runner-fixture-'+uuid.uuid4().hex
  self.temp=tempfile.TemporaryDirectory(prefix='tree-runner-signal-');self.root=Path(self.temp.name).resolve()
 def fixture_argv(self,code):return [sys.executable,'-I','-c','#'+self.fixture_token()+'\n'+code]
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
 def tearDown(self):self.temp.cleanup()
 def signalled_phase(self,code,delays):
  work=self.root/'signalled';(work/'capture').mkdir(parents=True);spawned=[];original=C.N.subprocess.Popen
  def spawn(*a,**k):
   # cleanup_owned's own /bin/ps queries also pass through Popen; record only the phase child.
   p=original(*a,**k)
   if k.get('start_new_session'):spawned.append(p)
   return p
  limits={**C.N.LIMITS,'minimumFreeBytes':0,'logBytes':4096,'sampledRssBytes':1024**3,'wholeSeconds':60}
  timers=[threading.Timer(d,os.kill,(os.getpid(),signal.SIGTERM)) for d in delays];error=None;guard=None
  # Without the guard a SIGTERM must not end the test process; the phase then simply runs on.
  previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with patch.dict(C.N.LIMITS,limits),patch.object(C.N,'ps_rows',return_value=[]),patch.object(C.N.subprocess,'Popen',side_effect=spawn):
    native=C.N.Native(work,{'buildUid':os.getuid()+1000000,'buildUser':'synthetic-not-used-as-build'});started=time.monotonic()
    try:
     with C.termination_unwinds() as guard:
      for timer in timers:timer.start()
      native.run('firstparty',self.fixture_argv(code),{'PATH':'/usr/bin:/bin'},work,20,as_build=False)
    except BaseException as caught:error=caught
    elapsed=time.monotonic()-started
  finally:
   for timer in timers:timer.cancel()
   signal.signal(signal.SIGTERM,previous)
   for p in spawned:
    if p.returncode is None:
     with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(p.pid,signal.SIGKILL)
     p.wait(timeout=5)
  self.assertEqual(1,len(spawned))
  return error,json.loads((work/'capture/PHASES.json').read_bytes())[0],guard,elapsed,spawned[0]
 def assert_settled(self,record):
  cleanup=record['ownedProcessCleanup'];self.assertTrue(cleanup['complete']);self.assertTrue(cleanup['leaderReaped']);self.assertTrue(cleanup['groupAbsent']);self.assertFalse(cleanup['ownershipUnknown']);self.assertFalse(record['success'])
  return cleanup
 def test_runner_sigterm_unwinds_the_active_phase_through_owned_cleanup(self):
  error,record,guard,elapsed,child=self.signalled_phase('import time;time.sleep(8)',[0.5])
  self.assertIsInstance(error,C.RunnerTermination);self.assertLess(elapsed,5);self.assertEqual([signal.SIGTERM],guard.received)
  self.assertEqual('RunnerTermination',record['primaryFailure']['type']);self.assert_settled(record);self.assertEqual(-signal.SIGTERM,child.returncode)
 def test_repeated_runner_signal_cannot_abort_owned_cleanup(self):
  # The child ignores SIGTERM, so cleanup must escalate; the second runner signal lands during that escalation.
  error,record,guard,elapsed,child=self.signalled_phase('import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(8)',[0.5,0.9])
  self.assertIsInstance(error,C.RunnerTermination);self.assertEqual([signal.SIGTERM,signal.SIGTERM],guard.received)
  cleanup=self.assert_settled(record);self.assertIn(int(signal.SIGKILL),[row['signal'] for row in cleanup['signals'] if row.get('sent')]);self.assertEqual(-signal.SIGKILL,child.returncode)
 def test_first_runner_signal_during_owned_cleanup_is_deferred_until_the_group_is_gone(self):
  # The phase overruns its deadline; the first SIGTERM is delivered from inside cleanup's first group observation.
  work=self.root/'during-cleanup';(work/'capture').mkdir(parents=True);spawned=[];original=C.N.subprocess.Popen;real_frame=C.N.owned_group_frame;observed=[]
  def spawn(*a,**k):
   p=original(*a,**k)
   if k.get('start_new_session'):spawned.append(p)
   return p
  def frame(pid,timeout=1):
   observed.append(pid)
   if len(observed)==1:os.kill(os.getpid(),signal.SIGTERM)
   return real_frame(pid,timeout=timeout)
  # Both members hold 8 s past the 2 s deadline, so only cleanup ends the leader with TERM.
  family="import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-I','-c',"+repr('#'+self.fixture_token()+'\nimport time;time.sleep(10)')+"])\ntime.sleep(10)\n"
  def fixture_limits():
   # This busy ambient UID cannot necessarily fork after NPROC is lowered; test-lifecycle pins the real limits.
   os.umask(0o022);resource.setrlimit(resource.RLIMIT_NOFILE,(256,256))
  limits={**C.N.LIMITS,'minimumFreeBytes':0,'logBytes':4096,'sampledRssBytes':1024**3,'wholeSeconds':60};error=None;guard=None
  previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with patch.dict(C.N.LIMITS,limits),patch.object(C.N,'ps_rows',return_value=[]),patch.object(C.N.subprocess,'Popen',side_effect=spawn),patch.object(C.N,'owned_group_frame',frame),patch.object(C.N,'child_limits',fixture_limits):
    native=C.N.Native(work,{'buildUid':os.getuid()+1000000,'buildUser':'synthetic-not-used-as-build'})
    try:
     with C.termination_unwinds() as guard:native.run('firstparty',self.fixture_argv(family),{'PATH':'/usr/bin:/bin'},work,2,as_build=False)
    except BaseException as caught:error=caught
   group=spawned[0].pid if spawned else None;group_alive=False
   if group is not None:
    try:os.killpg(group,0);group_alive=True
    except ProcessLookupError:pass
  finally:
   signal.signal(signal.SIGTERM,previous)
   for p in spawned:
    with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(p.pid,signal.SIGKILL)
    if p.returncode is None:p.wait(timeout=5)
  self.assertEqual(1,len(spawned));self.assertGreaterEqual(len(observed),2)
  self.assertIsInstance(error,C.RunnerTermination);self.assertEqual([signal.SIGTERM],guard.received)
  self.assertFalse(group_alive,'phase process group must be gone before the deferred stop is raised')
  self.assertEqual(-signal.SIGTERM,spawned[0].returncode)
  record=json.loads((work/'capture/PHASES.json').read_bytes())[0];self.assert_settled(record)
  self.assertEqual('ValueError',record['primaryFailure']['type']);self.assertEqual('Native phase/whole deadline',record['primaryFailure']['reason'])
  self.assertEqual('RunnerTermination',record['deferredTermination']['type'])
 def test_first_runner_signal_during_receipt_persistence_revokes_phase_success(self):
  # A passing phase; the first SIGTERM is delivered while its receipt is being written.
  work=self.root/'during-receipt';(work/'capture').mkdir(parents=True);real_atomic=C.N.atomic_json;writes=[];error=None;guard=None;value=None;after_run=False
  def atomic(path,data,*a,**k):
   writes.append(path.name)
   if path.name=='PHASES.json' and len(writes)==1:os.kill(os.getpid(),signal.SIGTERM)
   return real_atomic(path,data,*a,**k)
  previous=signal.signal(signal.SIGTERM,lambda *_:None)
  try:
   with patch.dict(C.N.LIMITS,{**C.N.LIMITS,'minimumFreeBytes':0,'logBytes':4096,'sampledRssBytes':1024**3,'wholeSeconds':60}),patch.object(C.N,'ps_rows',return_value=[]),patch.object(C.N,'atomic_json',atomic):
    native=C.N.Native(work,{'buildUid':os.getuid()+1000000,'buildUser':'synthetic-not-used-as-build'})
    try:
     with C.termination_unwinds() as guard:
      value=native.run('firstparty',self.fixture_argv('pass'),{'PATH':'/usr/bin:/bin'},work,10,as_build=False);after_run=True
    except BaseException as caught:error=caught
  finally:signal.signal(signal.SIGTERM,previous)
  self.assertEqual([signal.SIGTERM],guard.received);self.assertIsNone(value,'a stopped phase must not return passing credit')
  self.assertFalse(after_run,'the deferred stop must be raised before native.run returns')
  self.assertIsInstance(error,C.RunnerTermination)
  record=json.loads((work/'capture/PHASES.json').read_bytes())[0]
  self.assertEqual(0,record['exitCode']);self.assertFalse(record['success']);self.assertEqual('RunnerTermination',record['deferredTermination']['type']);self.assert_settled(record)
 def test_runner_termination_is_outside_the_errors_owned_cleanup_absorbs(self):
  # cleanup_owned records and continues past OSError/ValueError/SubprocessError; a runner stop must not be one of them.
  import subprocess
  self.assertTrue(issubclass(C.RunnerTermination,Exception))
  for absorbed in (OSError,ValueError,subprocess.SubprocessError,C.N.subprocess.TimeoutExpired):self.assertFalse(issubclass(C.RunnerTermination,absorbed),absorbed)
 def test_observe_entry_point_runs_inside_the_termination_guard(self):
  manifest=self.root/'manifest.json';manifest.write_text('{}');seen={};before={n:signal.getsignal(n) for n in (signal.SIGTERM,signal.SIGINT)}
  def observe(value):
   seen.update({n:signal.getsignal(n) for n in (signal.SIGTERM,signal.SIGINT)});return self.root,{'complete':True,'failure':None}
  with patch.object(C,'observe',observe),patch.object(C,'need',lambda *_:None),patch.object(sys,'argv',['native-controller.py','observe',str(manifest),'--sha256','0'*64]),contextlib.redirect_stdout(io.StringIO()):
   self.assertEqual(0,C.main())
  self.assertEqual({signal.SIGTERM,signal.SIGINT},set(seen))
  for number,handler in seen.items():self.assertIsInstance(getattr(handler,'__self__',None),C.termination_unwinds,number)
  self.assertEqual(before,{n:signal.getsignal(n) for n in (signal.SIGTERM,signal.SIGINT)})
if __name__=='__main__':unittest.main()
