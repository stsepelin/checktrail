"""Synthetic encrypted capture integration; no upstream/project/native execution."""
import contextlib,hashlib,importlib.util,io,json,os,resource,shutil,signal,subprocess,sys,tempfile,time,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('private_tree_capture',HERE/'encrypted-capture.py');E=importlib.util.module_from_spec(spec);spec.loader.exec_module(E)
class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.keytemp=tempfile.TemporaryDirectory(prefix='tree-crypto-test-key-');cls.keys=Path(cls.keytemp.name).resolve();node='''const fs=require('node:fs'),c=require('node:crypto');const k=c.generateKeyPairSync('rsa',{modulusLength:3072});fs.writeFileSync(process.argv[1]+'/key.pem',k.privateKey.export({type:'pkcs8',format:'pem'}),{mode:0o600,flag:'wx'});fs.writeFileSync(process.argv[1]+'/public.json',JSON.stringify(k.publicKey.export({format:'jwk'})),{mode:0o600,flag:'wx'});''';subprocess.run(['node','-e',node,str(cls.keys)],capture_output=True,check=True,timeout=30);cls.public=json.loads((cls.keys/'public.json').read_bytes())
 @classmethod
 def tearDownClass(cls):cls.keytemp.cleanup()
 def setUp(self):self.temp=tempfile.TemporaryDirectory(prefix='tree-capture-integration-');self.root=Path(self.temp.name).resolve();self.capture=self.root/'capture';self.capture.mkdir();(self.capture/'RESULT.json').write_bytes(b'{"complete":false,"source":"synthetic"}');(self.capture/'public-upstream-output.bin').write_bytes(bytes(range(256))*1024);self.context={'run':123,'head':'a'*40,'attempt':1,'nonce':'tree-synthetic-capture'}
 def tearDown(self):
  for p in self.root.rglob('*'):
   if p.is_file() and not p.is_symlink():p.chmod(0o600)
   elif p.is_dir():p.chmod(0o700)
  self.temp.cleanup()
 def encrypt(self):
  archive=self.root/'capture.tar.gz';plain=E.pack(self.capture,archive,time.monotonic()+30);envelope=E.operation(self.root/'encrypt','encrypt',{'source':str(archive),'out':str(self.root/'capture.ctenc'),'seconds':30,'plaintext':plain,'context':self.context,'publicJWK':self.public},time.monotonic()+30);return archive,plain,envelope
 def decrypt(self,envelope,context=None):return E.operation(self.root/'decrypt','decrypt',{'privateKey':str(self.keys/'key.pem'),'parts':[{'path':str(self.root/'capture.ctenc'),'bytes':envelope['bytes'],'sha256':envelope['sha256']}],'envelope':envelope,'context':context or self.context,'out':str(self.root/'authenticated.tar.gz'),'seconds':30},time.monotonic()+30)
 @unittest.skipUnless(sys.platform=='darwin','macOS carrier profile required')
 def test_profiled_inner_envelope_and_private_failure_through_native_supervisor(self):
  archive=self.root/'synthetic-private-input.tar.gz'
  plain=E.pack(self.capture,archive,time.monotonic()+30)
  driver=self.root/'profiled-entry.py'
  driver.write_text(PROFILED_ENTRY)
  node=Path(shutil.which('node')).resolve()
  clean={'PATH':str(node.parent)+':/usr/bin:/bin','TMPDIR':str(self.root),'HOME':str(self.root)}
  cases=[('good',0,None),('missing',1,'utility, child exit 71'),('unobserved',0,'utility-cleanup, child exit 72')]
  for case,utility_exit,failure in cases:
   with self.subTest(case=case):
    folder=self.root/case;folder.mkdir()
    supervisor=folder/'supervisor';(supervisor/'capture').mkdir(parents=True)
    native=E.C.N.Native(supervisor,{'buildUid':os.getuid()+1000000})
    real_run=native.run
    def launch_as_test_user(phase,argv,env,cwd,seconds,**kwargs):
     command=['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network*)',*argv]
     return real_run(phase,command,env,cwd,seconds,as_build=False,**kwargs)
    source=self.root/'synthetic-private-missing-input' if case=='missing' else archive
    target=folder/'capture.ctenc';request=folder/'request.json';evidence=folder/'evidence'
    request.write_text(json.dumps({'folder':str(evidence),'request':{'source':str(source),'out':str(target),
     'seconds':30,'plaintext':plain,'context':self.context,'publicJWK':self.public}}))
    argv=[sys.executable,'-I','-S','-B',str(driver),str(HERE),str(request),case]
    with patch.object(native,'run',launch_as_test_user),patch.object(E.C.N,'child_limits',lambda:os.umask(0o022)):
     if failure:
      with self.assertRaises(ValueError) as caught:E.run_envelope(native,argv,clean,folder)
      self.assertEqual(str(caught.exception),'Native phase failed: private-capture-envelope ('+failure+')')
      self.assertEqual(Path(native.receipts[-1]['log']['path']).read_bytes(),b'')
      self.assertFalse(native.receipts[-1]['success'])
     else:
      record=E.run_envelope(native,argv,clean,folder)
      envelope=json.loads(Path(record['log']['path']).read_bytes())
      self.assertEqual((envelope['bytes'],envelope['sha256']),E.hash_file(target))
      self.assertEqual(envelope['plaintext'],plain)
    row=json.loads((evidence/'NODE.receipt.json').read_bytes())
    self.assertEqual(target.exists(),case!='missing')
    self.assertEqual(row['exitCode'],utility_exit)
    self.assertEqual(row['stderrBytes']>0,case=='missing')
    self.assertEqual(row['ownedProcessCleanup']['groupAbsent'],case!='unobserved')
    self.assertEqual(row['ownedProcessCleanup']['complete'],case!='unobserved')
 def test_recovery_reads_only_the_zip_bytes_that_matched_the_digest(self):
  self.failed_producer_capture();archive,plain,envelope=self.encrypt();zpath=self.artifact(envelope);other=self.artifact(envelope,extra=[('NOTE.txt','synthetic')],name='other.zip');R,github=self.github(zpath);extract=R.extract
  # Near miss: the path is replaced after the digest check; recovery keeps reading the verified descriptor.
  def swapped(handle,*a):os.replace(other,zpath);return extract(handle,*a)
  with patch.object(R,'HERE',self.code()),patch.object(R,'extract',swapped):receipt=R.recover(zpath,self.root/'swapped',self.keys/'key.pem',self.context,github)
  self.assertTrue(receipt['authenticatedRecovery']);self.assertEqual((self.root/'capture.ctenc').read_bytes(),(self.root/'swapped/artifact/capture.ctenc').read_bytes())
  # Broken: the verified file itself grows during extraction, so its bytes are no longer the digested ones.
  again=self.artifact(envelope,name='again.zip');R,github=self.github(again);extract=R.extract
  def grown(handle,*a):
   value=extract(handle,*a)
   with again.open('ab') as f:f.write(b'appended after the digest')
   return value
  with patch.object(R,'HERE',self.code()),patch.object(R,'extract',grown):
   with self.assertRaisesRegex(ValueError,'changed during recovery'):R.recover(again,self.root/'grown',self.keys/'key.pem',self.context,github)
  self.assertFalse((self.root/'grown/AUTHENTICATED.tar.gz').exists());self.assertFalse((self.root/'grown/crypto').exists())
  with again.open('rb') as handle:
   with self.assertRaisesRegex(ValueError,'budget exhausted'):R.digest_open(handle,time.monotonic()-1)
 def test_recovery_cli_guards_its_own_children_and_keeps_each_attempts_api_receipts(self):
  R=self.recovery();seen=[]
  def recover(archive,output,key,context,github):
   handlers={n:signal.getsignal(n) for n in (signal.SIGTERM,signal.SIGINT)};seen.append(({getattr(h,'__self__',None) for h in handlers.values()},github.folder,context));raise ValueError('synthetic lookup failure')
  argv=[str(self.root/'artifact.zip'),str(self.root/'recovery'),'--private-key',str(self.keys/'key.pem'),'--run','123','--head','a'*40,'--nonce=-tree-synthetic']
  with patch.object(R,'recover',recover):
   for _ in range(2):
    with self.assertRaisesRegex(ValueError,'synthetic lookup failure'):R.main(argv)
  for guards,folder,context in seen:
   self.assertEqual(1,len(guards));guard=next(iter(guards));self.assertIsInstance(guard,R.E.C.termination_unwinds);self.assertIs(R.E.common.TEARDOWN,guard.state)
   self.assertEqual(self.root,folder.parent);self.assertTrue(folder.name.startswith('recovery-github-api-'));self.assertTrue(folder.is_dir());self.assertEqual('-tree-synthetic',context['nonce'])
  self.assertNotEqual(seen[0][1],seen[1][1]);self.assertFalse((self.root/'recovery').exists())
 def test_frozen_operator_recipient_contains_only_valid_public_rsa_fields(self):
  public=json.loads((HERE/'recipient-public.json').read_bytes());self.assertEqual(set(public),{'kty','n','e'});proof=E.operation(self.root/'recipient-validation','validate-recipient',{'publicJWK':public},time.monotonic()+30);self.assertTrue(proof['validPublicRecipient'])
 def test_actual_pack_envelope_authenticated_recovery_and_all_members(self):
  archive,plain,envelope=self.encrypt();proof=self.decrypt(envelope);restored=self.root/'restored';result=E.unpack_authenticated(self.root/'authenticated.tar.gz',restored,plain,proof,time.monotonic()+30);self.assertTrue(result['complete']);self.assertEqual(result['members'],2);self.assertEqual({p.name for p in restored.iterdir()},{p.name for p in self.capture.iterdir()});self.assertEqual((restored/'public-upstream-output.bin').read_bytes(),(self.capture/'public-upstream-output.bin').read_bytes());self.assertNotEqual((self.root/'capture.ctenc').read_bytes(),archive.read_bytes());self.assertNotIn(b'public-upstream-output.bin',(self.root/'capture.ctenc').read_bytes())
 def test_wrong_context_refuses_before_plaintext_and_parsing(self):
  archive,plain,envelope=self.encrypt()
  with self.assertRaisesRegex(Exception,'incomplete'):self.decrypt(envelope,{**self.context,'run':124})
  self.assertFalse((self.root/'authenticated.tar.gz').exists());self.assertFalse((self.root/'restored').exists())
 def test_ciphertext_bit_flip_refuses_authentication_without_output(self):
  archive,plain,envelope=self.encrypt();p=self.root/'capture.ctenc';b=bytearray(p.read_bytes());b[-1]^=1;p.chmod(0o600);p.write_bytes(b);envelope['sha256']=hashlib.sha256(b).hexdigest()
  with self.assertRaisesRegex(Exception,'incomplete'):self.decrypt(envelope)
  self.assertFalse((self.root/'authenticated.tar.gz').exists());self.assertFalse((self.root/'authenticated.tar.gz.UNAUTHENTICATED.pending').exists())
 def test_plaintext_parse_requires_authenticated_receipt(self):
  archive=self.root/'capture.tar.gz';plain=E.pack(self.capture,archive,time.monotonic()+30)
  with self.assertRaisesRegex(ValueError,'before parsing'):E.unpack_authenticated(archive,self.root/'restored',plain,{'authenticated':False},time.monotonic()+30)
  self.assertFalse((self.root/'restored').exists())
 def recovery(self):
  spec=importlib.util.spec_from_file_location('local_recovery_whole',HERE/'recover-private-capture.py');R=importlib.util.module_from_spec(spec);spec.loader.exec_module(R);return R
 def artifact(self,envelope,ready=None,public=None,extra=(),name='artifact.zip'):
  zpath=self.root/name;ready=ready or {'context':self.context,'encryptedCaptureReady':True,'completionCreditFinalized':True,'completionBudgetExhausted':False,'bytes':envelope['bytes'],'sha256':envelope['sha256']}
  public={**self.public_hashes(envelope),**(public or {})}
  with zipfile.ZipFile(zpath,'x') as z:
   for member,body in [('READY.json',json.dumps(ready)),('capture.ctenc',(self.root/'capture.ctenc').read_bytes()),('ENVELOPE.json',json.dumps(envelope)),('PUBLIC-HASHES.json',json.dumps(public)),*extra]:z.writestr(member,body)
  return zpath
 def public_hashes(self,envelope):
  return {'run':123,'head':'a'*40,'attempt':1,'nonce':'tree-synthetic-capture','ciphertextBytes':envelope['bytes'],'ciphertextSHA256':envelope['sha256'],'plaintextArchiveSHA256':envelope['plaintext']['sha256'],'internalMemberMapSHA256':envelope['plaintext']['internalMemberMapSHA256'],'publicRecipientSHA256':E.digest(E.encoded(self.public)),'privateOriginalOutputOrLogBodiesEmitted':False}
 def github(self,zpath,run=None,artifact=None,total=1):
  digest='sha256:'+hashlib.sha256(zpath.read_bytes()).hexdigest();R=self.recovery()
  run={'id':123,'run_attempt':1,'head_sha':'a'*40,'event':'workflow_dispatch','path':'.github/workflows/native-tree027-producer.yml',**(run or {})}
  item={'id':9001,'name':'treesitter027-native6070-private-123-1','workflow_run':{'id':123,'head_sha':'a'*40},'expired':False,'digest':digest,**(artifact or {})}
  class GitHub(R.E.common.GitHub):
   def __init__(self):self.calls=[]
   def call(self,path,method='GET',missing=False):
    self.calls.append(path)
    if path=='repos/stsepelin/checktrail/actions/runs/123':return run
    if path=='repos/stsepelin/checktrail/actions/runs/123/artifacts?name=treesitter027-native6070-private-123-1':return {'total_count':total,'artifacts':[item]*total}
    raise AssertionError(path)
  return R,GitHub()
 def code(self):
  code=self.root/'code';code.mkdir(exist_ok=True);(code/'recipient-public.json').write_text(json.dumps(self.public));(code/'native-inputs.json').write_bytes((HERE/'native-inputs.json').read_bytes());return code
 def failed_producer_capture(self):
  result={'run':'123','attempt':'1','controllerCommit':'a'*40,'sourceCommit':'6070dbfefd326bd735e5683eb128cc1b57dad0c0','sourceTree':'4014272399391bf64752dc1564f09be2ff4ed3a9','complete':False,'failure':{'reason':'synthetic actual producer refusal'}};(self.capture/'RESULT.json').write_text(json.dumps(result));rows=[{'relativePath':p.name,'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in self.capture.iterdir()];(self.capture/'CAPTURE-INDEX.json').write_text(json.dumps({'runId':'123','attempt':'1','controllerCommit':'a'*40,'files':rows}))
 def test_actual_local_recovery_wrapper_retains_failed_producer_without_accepting_it(self):
  self.failed_producer_capture();archive,plain,envelope=self.encrypt();zpath=self.artifact(envelope);R,github=self.github(zpath)
  with patch.object(R,'HERE',self.code()):receipt=R.recover(zpath,self.root/'recovery',self.keys/'key.pem',self.context,github)
  self.assertEqual(9001,receipt['producerArtifact']['artifactId']);self.assertEqual('sha256:'+hashlib.sha256(zpath.read_bytes()).hexdigest(),receipt['producerArtifact']['artifactDigest']);self.assertEqual('.github/workflows/native-tree027-producer.yml',receipt['producerArtifact']['workflowPath']);self.assertEqual(2,len(github.calls))
  self.assertTrue(receipt['authenticatedRecovery']);self.assertFalse(receipt['producerObservation']['acceptedOriginalProducerObservation']);self.assertFalse(receipt['fullSDKSourceBuildLegalOrGateAClosureClaimed']);self.assertEqual((self.root/'recovery/capture/RESULT.json').read_bytes(),(self.capture/'RESULT.json').read_bytes());self.assertFalse((self.root/'recovery/key.pem').exists())
 def test_local_recovery_rejects_nonfinal_ready_before_decryption_or_plaintext(self):
  archive,plain,envelope=self.encrypt();zpath=self.artifact(envelope,ready={'context':self.context,'encryptedCaptureReady':False,'completionCreditFinalized':True,'completionBudgetExhausted':True});R,github=self.github(zpath)
  with patch.object(R,'HERE',self.code()):
   with self.assertRaisesRegex(ValueError,'timely'):R.recover(zpath,self.root/'recovery',self.keys/'key.pem',self.context,github)
  self.assertFalse((self.root/'recovery').exists())
 def test_recovery_binds_the_bundle_to_the_producer_run_artifact_before_any_output(self):
  archive,plain,envelope=self.encrypt();zpath=self.artifact(envelope);other=self.artifact(envelope,extra=[('NOTE.txt','synthetic')],name='other.zip');stale=self.artifact(envelope,public={'nonce':'tree-other-capture'},name='stale.zip');mapped=self.artifact(envelope,public={'internalMemberMapSHA256':'e'*64},name='mapped.zip');recipient=self.artifact(envelope,public={'publicRecipientSHA256':'f'*64},name='recipient.zip');unstated=self.artifact(envelope,public={'internalMemberMapSHA256':None},name='unstated.zip')
  cases=[('digest',zpath,{'artifact':{'digest':'sha256:'+'e'*64}},'differs from the producer run artifact'),('artifact run',zpath,{'artifact':{'workflow_run':{'id':124,'head_sha':'a'*40}}},'another run'),('artifact head',zpath,{'artifact':{'workflow_run':{'id':123,'head_sha':'b'*40}}},'another run'),('artifact attempt',zpath,{'artifact':{'name':'treesitter027-native6070-private-123-2'}},'another run'),('expired',zpath,{'artifact':{'expired':True}},'expired'),('two artifacts',zpath,{'total':2},'Exactly one'),('workflow',zpath,{'run':{'path':'.github/workflows/ci.yml'}},'workflow/run/head/attempt'),('run attempt',zpath,{'run':{'run_attempt':2}},'workflow/run/head/attempt'),('event',zpath,{'run':{'event':'push'}},'workflow/run/head/attempt'),('extra member',other,{},'Exact producer artifact members'),('public hashes',stale,{},'Public producer hashes differ'),('member map hash',mapped,{},'Public producer hashes differ'),('recipient hash',recipient,{},'Public producer hashes differ'),('missing member map hash',unstated,{},'Public producer hashes differ')]
  for label,archive_path,change,message in cases:
   with self.subTest(label):
    R,github=self.github(archive_path,**change)
    with patch.object(R,'HERE',self.code()):
     with self.assertRaisesRegex(Exception,message):R.recover(archive_path,self.root/('recovery-'+label.replace(' ','-')),self.keys/'key.pem',self.context,github)
    self.assertFalse((self.root/('recovery-'+label.replace(' ','-'))).exists())
 def test_timely_capture_ready_is_physical_readable_hash_metadata(self):
  upload=self.root/'upload';upload.mkdir()
  with patch.object(E.time,'monotonic',return_value=10):ready=E.finalize_upload(upload,self.context,5,'a'*64,100,0)
  self.assertTrue(ready['encryptedCaptureReady']);self.assertTrue(ready['completionCreditFinalized']);self.assertFalse(ready['completionBudgetExhausted']);self.assertEqual(json.loads((upload/'READY.json').read_bytes()),ready);self.assertEqual((upload/'READY.json').stat().st_mode&0o777,0o444)
 def test_expired_capture_ready_never_credits_physical_result(self):
  upload=self.root/'upload';upload.mkdir()
  with patch.object(E.time,'monotonic',return_value=101):ready=E.finalize_upload(upload,self.context,5,'a'*64,100,0)
  self.assertFalse(ready['encryptedCaptureReady']);self.assertTrue(ready['completionBudgetExhausted']);self.assertEqual(json.loads((upload/'READY.json').read_bytes()),ready)
 def test_capture_ready_late_after_persistence_is_revoked(self):
  upload=self.root/'upload';upload.mkdir();clock=iter([10,10,101])
  with patch.object(E.time,'monotonic',side_effect=lambda:next(clock,101)):ready=E.finalize_upload(upload,self.context,5,'a'*64,100,0)
  self.assertFalse(ready['encryptedCaptureReady']);self.assertTrue(ready['completionBudgetExhausted']);self.assertEqual(json.loads((upload/'READY.json').read_bytes()),ready)
 def test_pack_cap_and_symbolic_member_refuse(self):
  with patch.object(E,'MAX_PACK',10):
   with self.assertRaisesRegex(ValueError,'ceiling'):E.pack(self.capture,self.root/'too-big.tar.gz',time.monotonic()+30)
  (self.capture/'link').symlink_to('RESULT.json')
  with self.assertRaisesRegex(ValueError,'Physical'):E.pack(self.capture,self.root/'link.tar.gz',time.monotonic()+30)
  self.assertFalse((self.root/'link.tar.gz').exists())
# Stand in only for a root-owned request file. The ordinary CI control user runs
# the carrier's real --inner entry point, Node and process supervision.
PROFILED_ENTRY="""import importlib.util,os,stat,sys
from pathlib import Path
from unittest.mock import patch
here=Path(sys.argv[1]);request=Path(sys.argv[2])
spec=importlib.util.spec_from_file_location('capture',here/'encrypted-capture.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
real_stat=Path.stat
def fixture_stat(path,*args,**kwargs):
 value=real_stat(path,*args,**kwargs)
 if path!=request:return value
 fields=list(value);fields[stat.ST_UID]=0
 return os.stat_result(fields)
def refuse_observation(*args,**kwargs):raise PermissionError('synthetic private observation detail')
if sys.argv[3]=='unobserved':module.darwin_group_frame=refuse_observation
with patch.object(Path,'stat',fixture_stat):
 raise SystemExit(module.main(['--inner',str(request)]))
"""
DRIVER="""import importlib.util,sys,time
from pathlib import Path
here=Path(sys.argv[1]);ready=sys.argv[2];out=Path(sys.argv[3]);family=sys.argv[4]
spec=importlib.util.spec_from_file_location('inner_driver',here/'encrypted-capture.py');E=importlib.util.module_from_spec(spec);spec.loader.exec_module(E)
# The crypto utility stands in for Node: a real new-session family started by the real common.process.
E.inner=lambda request:E.common.process([sys.executable,'-I','-c',family,ready],out/'NODE',time.monotonic()+60)
raise SystemExit(E.main(['--inner','synthetic-request']))
"""
def utility_family(stubborn):
 """A leader that reports its PID and a grandchild in its group; a stubborn one ignores SIGTERM."""
 ignore='import signal\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\n' if stubborn else ''
 return 'import os,subprocess,sys,time\n'+ignore+'subprocess.Popen([sys.executable,"-I","-c",'+repr(ignore+'import time\ntime.sleep(60)\n')+'])\nopen(sys.argv[1],"w").write(str(os.getpid()))\ntime.sleep(60)\n'
def group_gone(pgid):
 try:os.killpg(pgid,0)
 except ProcessLookupError:return True
 return False
class EntryPoints(unittest.TestCase):
 def setUp(self):self.temp=tempfile.TemporaryDirectory(prefix='tree-capture-entry-');self.root=Path(self.temp.name).resolve()
 def tearDown(self):
  for p in self.root.rglob('*'):
   if p.is_file() and not p.is_symlink():p.chmod(0o600)
   elif p.is_dir():p.chmod(0o700)
  self.temp.cleanup()
 def test_inner_mode_settles_the_utility_session_when_its_own_process_is_stopped(self):
  driver=self.root/'driver.py';driver.write_text(DRIVER);ready=self.root/'utility.pid';out=self.root/'evidence';out.mkdir();family=None
  process=subprocess.Popen([sys.executable,'-I','-S','-B',str(driver),str(HERE),str(ready),str(out),utility_family(False)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
  try:
   deadline=time.monotonic()+15
   while not (ready.exists() and ready.read_text()):
    self.assertLess(time.monotonic(),deadline,'utility family never started');self.assertIsNone(process.poll());time.sleep(.02)
   family=int(ready.read_text());self.assertNotEqual(os.getsid(family),os.getsid(process.pid),'the utility runs in its own session')
   # The outer phase's group signal reaches the inner process, never the utility's session.
   os.kill(process.pid,signal.SIGTERM);_,stderr=process.communicate(timeout=20);gone=group_gone(family)
  finally:
   # Signal only a group seen alive just now; the driver's group only while it is unreaped.
   if family and not group_gone(family):
    with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(family,signal.SIGKILL)
   if process.poll() is None:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=5)
  self.assertEqual(E.EnvelopeExit.SUPERVISION,process.returncode);self.assertEqual(stderr,b'');self.assertTrue(gone,'the utility session must not outlive the stopped inner process')
  row=json.loads((out/'NODE.receipt.json').read_bytes());self.assertEqual('RunnerTermination',row['startOrSupervisionErrorType']);self.assertTrue(row['ownedProcessCleanup']['complete']);self.assertEqual(family,row['ownedPID'])
 def test_outer_cleanup_gives_the_inner_utility_cleanup_time_to_finish(self):
  # The real nested path: Native.run's cleanup signals the inner process, whose own
  # cleanup must escalate against a utility that ignores SIGTERM before it is killed.
  E=self.module();N=E.C.N;driver=self.root/'driver.py';driver.write_text(DRIVER);ready=self.root/'utility.pid';out=self.root/'evidence';out.mkdir();work=self.root/'outer';(work/'capture').mkdir(parents=True);spawned=[];original=N.subprocess.Popen;family=None
  def spawn(*a,**k):
   p=original(*a,**k)
   if k.get('start_new_session'):spawned.append(p)
   return p
  def fixture_limits():
   # This busy ambient UID cannot necessarily fork after NPROC is lowered; test-lifecycle pins the real limits.
   os.umask(0o022);resource.setrlimit(resource.RLIMIT_NOFILE,(256,256))
  try:
   with patch.dict(N.LIMITS,{**N.LIMITS,'minimumFreeBytes':0,'logBytes':65536,'sampledRssBytes':1024**3,'wholeSeconds':60}),patch.object(N,'ps_rows',return_value=[]),patch.object(N,'child_limits',fixture_limits),patch.object(N.subprocess,'Popen',side_effect=spawn):
    native=N.Native(work,{'buildUid':os.getuid()+1000000,'buildUser':'synthetic-not-used-as-build'})
    with self.assertRaisesRegex(ValueError,'Native phase/whole deadline'):native.run('private-capture-envelope',[sys.executable,'-I','-S','-B',str(driver),str(HERE),str(ready),str(out),utility_family(True)],{'PATH':'/usr/bin:/bin'},work,5,as_build=False,term_grace=E.INNER_TEARDOWN_GRACE)
   self.assertTrue(ready.exists() and ready.read_text(),'utility family never started inside the phase deadline');family=int(ready.read_text());gone=group_gone(family)
  finally:
   if family and not group_gone(family):
    with contextlib.suppress(ProcessLookupError,PermissionError):os.killpg(family,signal.SIGKILL)
   for p in spawned:
    if p.returncode is None:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=5)
  self.assertTrue(gone,'the utility session must not outlive the outer cleanup')
  outer=json.loads((work/'capture/PHASES.json').read_bytes())[0]['ownedProcessCleanup'];self.assertTrue(outer['complete']);self.assertEqual([int(signal.SIGTERM)],[r['signal'] for r in outer['signals'] if r['kind']=='group' and r.get('sent')])
  inner=json.loads((out/'NODE.receipt.json').read_bytes());self.assertEqual('RunnerTermination',inner['startOrSupervisionErrorType']);self.assertTrue(inner['ownedProcessCleanup']['complete']);self.assertIn(int(signal.SIGKILL),[r['signal'] for r in inner['ownedProcessCleanup']['signals'] if r.get('sent')])
 @unittest.skipUnless(sys.platform=='darwin','macOS carrier profile required')
 def test_live_group_cleanup_under_the_capture_profile(self):
  # Run the existing two-live-member and foreign-identity controls inside the
  # actual profile, including when this file runs from the locked carrier copy.
  cases=['CommonLifecycle.test_two_live_same_session_members_are_observed_and_reaped',
         'CommonLifecycle.test_foreign_uid_and_unknown_sid_do_not_grant_group_authority']
  driver=self.root/'profiled-lifecycle.py'
  driver.write_text('''import importlib.util,sys,unittest
from pathlib import Path
here=Path(sys.argv.pop(1))
def load(name,file):
 spec=importlib.util.spec_from_file_location(name,here/file)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
capture=load('capture','encrypted-capture.py')
tests=load('group_tests','test-common-lifecycle.py')
tests.C.owned_group_frame=capture.darwin_group_frame
unittest.main(module=tests)
''')
  cmd=['/usr/bin/sandbox-exec','-p','(version 1)(allow default)(deny network*)',
       sys.executable,'-I','-S','-B',str(driver),str(HERE),*cases]
  result=subprocess.run(cmd,capture_output=True,timeout=20)
  self.assertEqual(result.returncode,0,result.stderr)
  self.assertIn(b'Ran 2 tests',result.stderr)
 def test_darwin_group_query_never_credits_an_error_or_partial_listing_as_absence(self):
  import ctypes,errno
  cases=[('denied',0,errno.EPERM,PermissionError),('partial',1,0,E.common.Refusal),
         ('saturated',129*ctypes.sizeof(ctypes.c_int),0,E.common.Refusal)]
  for label,size,error,expected in cases:
   with self.subTest(case=label),patch.object(ctypes,'CDLL') as load:
    def listing(*args):
     ctypes.set_errno(error)
     return size
    lib=load.return_value;lib.proc_listpids.side_effect=listing
    with self.assertRaises(expected):E.darwin_group_frame(os.getpid(),1)
    lib.proc_pidinfo.assert_not_called()
 def test_invalid_inner_request_reports_only_a_fixed_failure_code(self):
  request=self.root/'synthetic-private-request'
  request.write_text('synthetic private contents')
  result=subprocess.run([sys.executable,'-I','-S','-B',str(HERE/'encrypted-capture.py'),'--inner',str(request)],
                        capture_output=True,timeout=10)
  self.assertEqual((result.returncode,result.stdout,result.stderr),(70,b'',b''))
 def test_a_producer_refused_before_its_namespace_reports_cleanly(self):
  E=self.module();work=self.root/'checktrail-tree027-137-1'
  with patch.object(E.C,'run_context',lambda env:('137','1')),patch.object(E.C,'namespace',lambda env:work),patch.object(E,'pack',side_effect=AssertionError('nothing to pack')),contextlib.redirect_stdout(io.StringIO()) as printed:
   self.assertEqual(1,E.main(['--work',str(work),'--nonce=a11-tree027-r2']))
  ready=json.loads(printed.getvalue());self.assertFalse(ready['encryptedCaptureReady']);self.assertFalse(ready['captureNamespaceCreated']);self.assertFalse(os.path.lexists(work))
 def test_an_owned_namespace_proceeds_to_capture_staging(self):
  E=self.module();work=self.root/'checktrail-tree027-137-1';env={'GITHUB_RUN_ID':'137','GITHUB_RUN_ATTEMPT':'1'};seen=[]
  class Staged(Exception):pass
  def stage(w,e):seen.append((w,e));raise Staged()
  with patch.object(E.C,'run_context',lambda e:('137','1')),patch.object(E.C,'owned_marker',lambda w,e:{'work':str(w)}),patch.object(E.C,'stage_capture',stage):
   with self.assertRaises(Staged):E.capture(work,env,'a11-tree027-r2')
  self.assertEqual([(work,env)],seen)
 def test_a_nonce_with_a_leading_hyphen_reaches_capture_as_one_argument(self):
  E=self.module();seen=[]
  with patch.object(E,'capture',lambda work,env,nonce:seen.append(nonce) or {'encryptedCaptureReady':True}),contextlib.redirect_stdout(io.StringIO()):self.assertEqual(0,E.main(['--work','/private/tmp/checktrail-tree027-1-1','--nonce=-release1']))
  self.assertEqual(['-release1'],seen)
 def module(self):
  spec=importlib.util.spec_from_file_location('entry_capture',HERE/'encrypted-capture.py');E=importlib.util.module_from_spec(spec);spec.loader.exec_module(E);return E
 def test_outer_and_inner_modes_run_inside_guards_on_their_own_teardown_markers(self):
  E=self.module();seen={}
  def record(key):
   def run(*a):
    handlers={n:signal.getsignal(n) for n in (signal.SIGTERM,signal.SIGINT)};seen[key]={n:getattr(h,'__self__',None) for n,h in handlers.items()}
    return {'encryptedCaptureReady':True} if key=='outer' else {'inner':True}
   return run
  with patch.object(E,'capture',record('outer')),patch.object(E,'inner',record('inner')),contextlib.redirect_stdout(io.StringIO()):
   self.assertEqual(0,E.main(['--work','/private/tmp/checktrail-tree027-1-1','--nonce','tree-0-27-0']));self.assertEqual(0,E.main(['--inner','request']))
  for key,state in [('outer',E.C.N.TEARDOWN),('inner',E.common.TEARDOWN)]:
   guards=set(seen[key].values());self.assertEqual(1,len(guards),key);guard=guards.pop();self.assertIsInstance(guard,E.C.termination_unwinds,key);self.assertIs(state,guard.state,key)
  self.assertIsNot(E.C.N.TEARDOWN,E.common.TEARDOWN)
 def test_a_revoked_ready_receipt_fails_the_step_and_stays_in_the_upload(self):
  E=self.module();context={'run':137,'head':'c'*40,'attempt':1,'nonce':'tree-0-27-0'}
  for name,now,code in [('late',101,1),('timely',10,0)]:
   upload=self.root/name;upload.mkdir()
   def capture(work,env,nonce):
    with patch.object(E.time,'monotonic',return_value=now):return E.finalize_upload(upload,context,5,'d'*64,100,0)
   with patch.object(E,'capture',capture),contextlib.redirect_stdout(io.StringIO()) as printed:self.assertEqual(code,E.main(['--work','/private/tmp/checktrail-tree027-137-1','--nonce','tree-0-27-0']),name)
   kept=json.loads((upload/'READY.json').read_bytes());self.assertEqual(kept,json.loads(printed.getvalue()));self.assertIs(code==0,kept['encryptedCaptureReady'])
 def test_envelope_runs_as_main_from_a_path_with_a_space_or_a_link(self):
  folder=self.root/'controller with space';folder.mkdir();copy=folder/'envelope.mjs';shutil.copyfile(HERE/'reused-sdk-crypto/envelope.mjs',copy);linked=self.root/'linked';linked.symlink_to(folder)
  request=self.root/'request.json';request.write_text(json.dumps({'publicJWK':json.loads((HERE/'recipient-public.json').read_bytes())}))
  for script in [copy,linked/'envelope.mjs']:
   result=subprocess.run(['node',str(script),'validate-recipient',str(request)],capture_output=True,timeout=30)
   self.assertEqual(0,result.returncode,result.stderr);self.assertEqual({'validPublicRecipient':True},json.loads(result.stdout),str(script))
  # Imported, not run: the module performs no operation.
  result=subprocess.run(['node','--input-type=module','-e','await import('+json.dumps(copy.as_uri())+');'],capture_output=True,timeout=30);self.assertEqual(0,result.returncode,result.stderr);self.assertEqual(b'',result.stdout)
if __name__=='__main__':unittest.main()
