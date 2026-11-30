import contextlib,gzip,hashlib,io,json,os,pathlib,re,subprocess,sys,tarfile,tempfile,time,unittest
from unittest.mock import patch
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parent;sys.path.insert(0,str(ROOT))
import common,driver,native_entry,capture,collect,meter,git_ack,threading,zipfile
class Controls(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory(prefix='ct-sdk10-synthetic-');self.root=pathlib.Path(self.tmp.name)
 def tearDown(self):self.tmp.cleanup()
 def test_expired_process_has_failure_receipt_and_no_child(self):
  with patch.object(common.subprocess,'Popen') as child:
   with self.assertRaises(common.Refusal):common.process([sys.executable,'-c','raise SystemExit(0)'],self.root/'expired',time.monotonic()-1)
   child.assert_not_called()
  row=common.read_json(self.root/'expired.receipt.json');self.assertEqual(row['ownedChildStarted'],False);self.assertIsNone(row['exitCode']);self.assertIn('before start',row['reason'])
 def test_first_party_child_exit_is_recorded_and_reaped(self):
  row,p=common.process([sys.executable,'-c','print("synthetic"); raise SystemExit(7)'],self.root/'child',time.monotonic()+10);self.assertEqual(row['exitCode'],7);self.assertTrue(row['ownedChildStarted']);self.assertTrue(row['ownedChildReaped']);self.assertEqual(p.read_text(),'synthetic\n')
 def controller(self,replies):
  c=object.__new__(driver.Controller);c.ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};calls=[]
  def fake(args,**kw):
   calls.append(args);exitcode,reason,body=replies.pop(0);p=self.root/('reply-'+str(len(calls)));p.write_text(body);return {'exitCode':exitcode,'reason':reason},p
  c.docker=fake;return c,calls
 def test_docker_inspect_deadline_is_unavailable_not_absence(self):
  c,calls=self.controller([(137,'owned command deadline','')]);self.assertRaises(common.Refusal,c.inspect,'container','owned-name');self.assertEqual(len(calls),1)
 def test_docker_failed_inspect_plus_failed_listing_is_unavailable(self):
  c,_=self.controller([(1,None,''),(1,None,'')]);self.assertRaises(common.Refusal,c.inspect,'volume','owned-volume')
 def test_docker_failed_inspect_plus_successful_exact_empty_listing_is_absent(self):
  c,calls=self.controller([(1,None,''),(0,None,'')]);self.assertIsNone(c.inspect('container','owned-name'));self.assertEqual(calls[1],['container','ls','-aq','--no-trunc','--filter','name=^/owned-name$'])
 def test_docker_failed_inspect_plus_existing_identity_refuses_absence(self):
  c,_=self.controller([(1,None,''),(0,None,'existing\n')]);self.assertRaises(common.Refusal,c.inspect,'image','owned:tag')
 def test_native_expired_budget_has_no_original_child(self):
  with patch.object(native_entry.subprocess,'Popen') as child:
   row=native_entry.supervise(['unexecuted'],time.monotonic()-1,str(self.root),{},self.root,{'context':'synthetic'})
   child.assert_not_called();self.assertFalse(row['originalCommandStarted']);self.assertIsNone(row['originalExitCode']);self.assertFalse(row['ownChildReaped'])
  self.assertFalse(common.read_json(self.root/'RESULT.json')['originalCommandStarted'])
 def test_native_original_nonzero_separate_supervisor_receipt(self):
  row=native_entry.supervise([sys.executable,'-c','raise SystemExit(9)'],time.monotonic()+5,str(self.root),{'GITHUB_TOKEN':'SYNTHETIC','HOME':str(self.root)},self.root,{'context':'synthetic'});self.assertTrue(row['originalCommandStarted']);self.assertEqual(row['originalExitCode'],9);self.assertTrue(row['ownChildReaped']);self.assertEqual(common.read_json(self.root/'RESULT.json')['originalExitCode'],9)
 def test_native_credentials_removed_by_whole_identifier_family(self):
  self.assertEqual(native_entry.clean_project_env({'GITHUB_TOKEN':'x','GH_DEBUG':'x','ACTIONS_RUNTIME_TOKEN':'x','NUGET_PASSWORD':'x','NORMAL':'literal'}),{'NORMAL':'literal'})
 def test_full_fsync_ancestry_through_preexisting_parent(self):
  folder=self.root/'collection'/'window'/'worker';folder.mkdir(parents=True);trace=[]
  with patch.object(common,'syncdir',side_effect=lambda p:trace.append(pathlib.Path(p))):common.sync_chain(folder,self.root)
  self.assertEqual(trace,[folder,folder.parent,folder.parent.parent,self.root])
 def test_capture_full_bytes_duplicate_aliases_modes_and_symlink(self):
  source=self.root/'source';source.mkdir();(source/'a').write_bytes(b'first-party synthetic body');(source/'b').write_bytes((source/'a').read_bytes());(source/'b').chmod(0o751);(source/'link').symlink_to('a');os.mkfifo(source/'pipe');archive=self.root/'snapshot.tar.gz';summary=capture.capture({'work':source},archive,time.monotonic()+10,1024**2);self.assertTrue(summary['archiveRoundtripVerified']);self.assertEqual(summary['persistentRegularPaths'],2);self.assertGreater(summary['provenDuplicateBodyBytesStoredByReference'],0);self.assertEqual(summary['IPCMetadataOnlyPaths'],1)
 def test_roundtrip_requires_a_zero_end_marker_and_only_bounded_zero_padding(self):
  # A captured archive is re-compressed with changed bytes from the aligned
  # end of its last member: inside the record tarfile has already read ahead,
  # appended, in a damaged or missing end marker, or at the padding bound.
  source=self.root/'source-6619';source.mkdir();(source/'a').write_bytes(b'first-party synthetic body 6619');archive=self.root/'snapshot-6619.tar.gz'
  self.assertTrue(capture.capture({'work':source},archive,time.monotonic()+10,1024**2)['archiveRoundtripVerified'])
  raw=gzip.decompress(archive.read_bytes())
  with tarfile.open(fileobj=io.BytesIO(raw)) as t:t.getmembers();end=t.offset
  self.assertEqual(raw[end:],bytes(len(raw)-end));self.assertGreaterEqual(len(raw)-end,1024)
  cases={'buffered-nonzero':(raw[:-7]+b'6619\x00\x00\x00',False),'appended-nonzero':(raw+b'appended-6619',False),'damaged-marker':(raw[:end]+b'6619'*128+raw[end+512:],False),'missing-marker':(raw[:end],False),'one-end-block':(raw[:end]+bytes(512),False),
   'over-the-bound':(raw[:end]+bytes(1024+capture.PADDING+1),False),'at-the-bound':(raw[:end]+bytes(1024+capture.PADDING),True),'appended-zero':(raw+bytes(6619),True),'unchanged':(raw,True)}
  for case,(body,accepted) in cases.items():
   with self.subTest(case=case):
    changed=self.root/(case+'.tar.gz');changed.write_bytes(gzip.compress(body))
    if accepted:self.assertTrue(capture.roundtrip(changed,time.monotonic()+10,1024**2)['internalMemberMapSHA256'])
    else:
     with self.assertRaisesRegex(common.Refusal,'zero tar end marker and bounded zero padding'):capture.roundtrip(changed,time.monotonic()+10,1024**2)
 def test_duplicate_internal_member_map_rejected(self):
  archive=self.root/'dup.tar.gz'
  with tarfile.open(archive,'w:gz') as t:
   for _ in range(2):
    item=tarfile.TarInfo(capture.MEMBER_MAP);item.size=0;t.addfile(item,io.BytesIO(b''))
  self.assertRaises(common.Refusal,capture.roundtrip,archive,time.monotonic()+10,1024**2)
 def test_member_map_cannot_erase_owner_or_alias_mismatch(self):
  source=self.root/'src';source.mkdir();(source/'a').write_bytes(b'synthetic');archive=self.root/'ok.tar.gz';capture.capture({'work':source},archive,time.monotonic()+10,1024**2);bad=self.root/'bad.tar.gz'
  with tarfile.open(archive,'r:gz') as incoming,tarfile.open(bad,'w:gz') as out:
   for item in incoming:
    raw=incoming.extractfile(item).read() if item.isfile() else None
    if item.name==capture.MEMBER_MAP:
     row=json.loads(raw);row['uid']+=1;raw=(json.dumps(row)+'\n').encode();item.size=len(raw)
    out.addfile(item,io.BytesIO(raw) if raw is not None else None)
  self.assertRaises(common.Refusal,capture.roundtrip,bad,time.monotonic()+10,1024**2)
 def test_partial_custody_error_cannot_trigger_delete(self):
  folder=self.root/'worker';folder.mkdir();(folder/'CUSTODY.json').write_bytes(b'{"state":"CUSTODIED"}');row={'workerDirectory':str(folder),'state':'CUSTODIED','error':'OSError','custodyReceiptSHA256':common.hash_file(folder/'CUSTODY.json')[1]}
  with patch.object(collect,'Calls') as calls:
   self.assertRaises(common.Refusal,collect.delete_after_custody,row,{},time.monotonic()+10,None);calls.assert_not_called()
 def test_partial_custody_receipt_hash_mismatch_cannot_trigger_delete(self):
  folder=self.root/'worker';folder.mkdir();(folder/'CUSTODY.json').write_bytes(b'{"state":"CUSTODIED"}');row={'workerDirectory':str(folder),'state':'CUSTODIED','error':None,'custodyReceiptSHA256':'a'*64}
  with patch.object(collect,'Calls') as calls:
   self.assertRaises(common.Refusal,collect.delete_after_custody,row,{},time.monotonic()+10,None);calls.assert_not_called()
 def test_failed_crypto_authentication_never_calls_plaintext_parser(self):
  series={'plan':{'payloadParts':1},'archive':{'plaintext':{'bytes':1,'sha256':'a'*64,'internalMemberMapSHA256':'b'*64}},'context':{}};p=self.root/'part';p.write_bytes(b'x');row={'ordinal':1,'state':'CUSTODIED','error':None,'physicalPartFile':str(p),'part':{'bytes':1,'sha256':common.hash_file(p)[1]}}
  with patch.object(collect,'operation',return_value={'authenticated':False}),patch.object(collect,'roundtrip') as parser:
   self.assertRaises(common.Refusal,collect.archive_roundtrip,self.root,[row],series,time.monotonic()+10,self.root/'TEST-ONLY-KEY');parser.assert_not_called()
 def test_actual_worker_partial_receipt_failure_remains_incomplete_and_cannot_delete(self):
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};data=b'abc';series={'context':ctx,'kind':'encrypted-original-sdk10-stopped-persistent-evidence','archive':{'bytes':3,'sha256':common.digest(data)},'plan':common.body_plan(3)};part={'series':series,'seriesSHA256':common.digest(common.encoded(series)),'ordinal':1,'window':1,'finalWindow':True,'payload':True,'offset':0,'bytes':3,'sha256':common.digest(data)};buffer=io.BytesIO()
  with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_STORED) as z:z.writestr('part.bin',data);z.writestr('part.json',common.encoded(part))
  raw=buffer.getvalue();meta={'id':11,'name':common.name(ctx,1),'size_in_bytes':len(raw),'expired':False,'workflow_run':{'id':123,'head_sha':ctx['head']},'digest':'sha256:'+common.digest(raw)};window=self.root/'collection'/'window';window.mkdir(parents=True);worker=window/'worker';original=collect.freeze
  class Calls:
   def __init__(this,folder,deadline,stop):this.events=[];this.startedPIDs=[];this.reapedPIDs=[];this.folder=folder
   def metadata(this,*args,**kwargs):return meta
   def run(this,*args):p=this.folder/'zip.stdout';p.write_bytes(raw);return 0,raw,p
  def fail_receipt(path,body):
   if pathlib.Path(path).name=='CUSTODY.json':pathlib.Path(path).write_bytes(b'{partial');raise OSError('synthetic partial receipt write')
   return original(path,body)
  with patch.object(collect,'Calls',Calls),patch.object(collect,'freeze',side_effect=fail_receipt):row=collect.worker(worker,ctx,1,meta,time.monotonic()+10,threading.Event())
  self.assertEqual(row['state'],'INCOMPLETE');self.assertEqual(row['error'],'OSError');self.assertIsNone(row.get('custodyReceiptSHA256'))
  with patch.object(collect,'Calls') as calls:self.assertRaises(common.Refusal,collect.delete_after_custody,row,ctx,time.monotonic()+10,threading.Event());calls.assert_not_called()
 def collector_worker(self,listed,by_id):
  # One real carrier ZIP; the listing and the by-ID read report the given digests.
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};data=b'digest-4093';series={'context':ctx,'kind':'encrypted-original-sdk10-stopped-persistent-evidence','archive':{'bytes':len(data),'sha256':common.digest(data)},'plan':common.body_plan(len(data))};part={'series':series,'seriesSHA256':common.digest(common.encoded(series)),'ordinal':1,'window':1,'finalWindow':True,'payload':True,'offset':0,'bytes':len(data),'sha256':common.digest(data)};buffer=io.BytesIO()
  with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_STORED) as z:z.writestr('part.bin',data);z.writestr('part.json',common.encoded(part))
  raw=buffer.getvalue();correct='sha256:'+common.digest(raw);pick=lambda x:correct if x=='correct' else x
  base={'id':4093,'name':common.name(ctx,1),'size_in_bytes':len(raw),'expired':False,'workflow_run':{'id':123,'head_sha':ctx['head']}}
  meta={**base,'digest':pick(listed)};actual={**base,'digest':pick(by_id)};worker=pathlib.Path(tempfile.mkdtemp(dir=self.root))/'collection'/'window'/'worker';worker.parent.mkdir(parents=True)
  class Calls:
   def __init__(this,folder,deadline,stop):this.events=[];this.startedPIDs=[];this.reapedPIDs=[];this.folder=folder
   def metadata(this,*args,**kwargs):return dict(actual)
   def run(this,*args):p=this.folder/'zip.stdout';p.write_bytes(raw);return 0,raw,p
  with patch.object(collect,'Calls',Calls):return collect.worker(worker,ctx,1,meta,time.monotonic()+10,threading.Event())
 def test_collector_verifies_a_digest_first_seen_by_id_and_keeps_an_observed_one(self):
  # The sender's rule: a digest once observed must not change or vanish; one
  # that becomes available later is checked against the downloaded ZIP.
  other='sha256:'+'4'*60+'4093'
  for listed,by_id,error in [(None,'correct',None),('correct','correct',None),(None,None,None),(None,other,'service original ZIP hash/size'),('correct',None,'original owned descriptor unchanged'),('correct',other,'original owned descriptor unchanged')]:
   with self.subTest(listed=listed,by_id=by_id):
    row=self.collector_worker(listed,by_id)
    self.assertEqual(row['state'],'INCOMPLETE' if error else 'CUSTODIED',row['error']);self.assertEqual(row['error'],None if error is None else 'Refusal: '+error)
    if error is None:self.assertEqual(row['serviceDigest'],None if by_id is None else 'sha256:'+row['carrierSHA256'])
 def test_meter_exact_regular_unlink_race_retries_without_counter_credit(self):
  (self.root/'temporary').write_bytes(b'123');(self.root/'stable').write_bytes(b'4567');removed=[]
  def hook(stage,fd,name,value):
   if stage=='after-stat' and name=='temporary' and not removed:os.unlink(name,dir_fd=fd);removed.append(True)
  result=meter.sample(str(self.root),hook);self.assertTrue(result['samplingComplete']);self.assertEqual(result['wholeSampleRetries'],1);self.assertEqual(result['regularLogicalBytes'],4);self.assertFalse(result['failedAttemptCountersCredited']);self.assertEqual(result['attempts'][0]['incompleteCode'],'entry-vanished-during-sample')
 def test_meter_persistent_regular_replacement_race_refuses_after_two_attempts(self):
  (self.root/'temporary').write_bytes(b'123')
  def hook(stage,fd,name,value):
   if stage=='before-attempt':(self.root/'temporary').write_bytes(b'123')
   if stage=='after-stat' and name=='temporary':os.unlink(name,dir_fd=fd)
  result=meter.sample(str(self.root),hook);self.assertFalse(result['samplingComplete']);self.assertEqual(result['wholeSampleRetries'],1);self.assertFalse(result['failedAttemptCountersCredited'])
 def test_ack_channel_requires_exact_preexisting_context_ref(self):
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};self.assertRaises(common.Refusal,git_ack.binding,{'ref':'heads/main','parent':'a'*40},ctx);self.assertRaises(common.Refusal,git_ack.binding,{'ref':'heads/diagnostic/sdk10-recovery-synthetic-test','parent':'malformed'},ctx)
 def test_unsigned_artifact_absence_has_no_cleanup_authority(self):
  import crypto_bridge
  series={'context':{'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1},'archive':{'bytes':100,'sha256':'a'*64,'headerSHA256':'b'*64,'plaintext':{'bytes':50,'sha256':'c'*64,'internalMemberMapSHA256':'d'*64}},'plan':{'payloadParts':1,'totalCarriers':2}}
  payload=crypto_bridge.ack_payload(series,'e'*64,'f'*64);self.assertEqual(crypto_bridge.validate_ack_payload(payload,series),payload);payload['plaintext']['sha256']='0'*64;self.assertRaises(common.Refusal,crypto_bridge.validate_ack_payload,payload,series)
 def test_final_exact404_pair_with_invalid_signature_keeps_recovery_false(self):
  import types,crypto_bridge
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};series={'context':ctx,'archive':{'bytes':100,'sha256':'a'*64,'headerSHA256':'b'*64,'plaintext':{'bytes':50,'sha256':'c'*64,'internalMemberMapSHA256':'d'*64}},'plan':{'payloadParts':1,'totalCarriers':2}};payload=crypto_bridge.ack_payload(series,'e'*64,'f'*64);state={'windows':{'1':{'window':1,'ids':[11,12],'ordinals':[1,2]}},'exportDeadline':time.monotonic()+20,'bodyPlan':{'windows':1},'series':series,'recoveryACKChannel':{},'publicRecipientJWK':{},'operatorFullRoundtripAcknowledged':False};c=types.SimpleNamespace(state=state,ctx=ctx,root=self.root,profile={'workflowPath':'.github/workflows/ci.yml'},save=lambda:None)
  class API:
   def __init__(this,*a):pass
   def bind(this,*a):pass
   def call(this,path,**kwargs):return {'total_count':0,'artifacts':[]} if '/runs/' in path else None
  class ACK:
   def __init__(this,*a):pass
   def fetch(this):return {'ack':{'payload':payload,'signature':'invalid'}}
  with patch.object(driver,'load_controller',return_value=c),patch.object(driver,'GitHub',API),patch.object(driver,'AckAPI',ACK),patch.object(driver,'operation',side_effect=common.Refusal('synthetic invalid signature')):
   self.assertRaises(common.Refusal,driver.wait_window,'synthetic-test','unused',1)
  self.assertFalse(state['operatorFullRoundtripAcknowledged']);self.assertFalse(state.get('authenticatedRecoveryACKVerified',False))
 def test_protected_control_ownership_precedes_enumeration(self):
  owner={'root':False};trace=[];original=pathlib.Path.iterdir
  def chown(path,uid,gid):owner['root']=True;trace.append('chown')
  def listing(path):
   if path==self.root:self.assertTrue(owner['root']);trace.append('enumerate')
   return original(path)
  with patch.object(native_entry.os,'chown',side_effect=chown),patch.object(native_entry.os,'chmod',side_effect=lambda *a:trace.append('chmod')),patch.object(pathlib.Path,'iterdir',listing):native_entry.protect_control(self.root)
  self.assertEqual(trace,['chown','chmod','enumerate'])
 def test_actual_mount_identity_and_rw_guards_reject_wrong_temp(self):
  c=object.__new__(driver.Controller);c.root=self.root;c.save=lambda:None;c.state={'volume':'owned-work','tempVolume':'owned-temp'};observer=str(c.publish_observer());name='synthetic-native';obj={'Mounts':[{'Destination':'/work','Type':'volume','Name':'owned-work','RW':True},{'Destination':'/tmp','Type':'volume','Name':'owned-temp','RW':True},{'Destination':'/work/tmp','Type':'volume','Name':'owned-temp','RW':True},{'Destination':'/observer','Type':'bind','Source':observer,'RW':False},{'Destination':'/native-control','Type':'bind','Source':str(self.root/'protected'/name),'RW':True}],'HostConfig':{'ReadonlyRootfs':True,'Privileged':False,'PidMode':'','CpusetCpus':'0-3','NetworkMode':'bridge','CapDrop':['ALL'],'SecurityOpt':['no-new-privileges:true'],'Mounts':[{'Type':'volume','Source':'owned-work','Target':'/work','VolumeOptions':{'NoCopy':True}},{'Type':'volume','Source':'owned-temp','Target':'/tmp','VolumeOptions':{'NoCopy':True}},{'Type':'volume','Source':'owned-temp','Target':'/work/tmp','VolumeOptions':{'NoCopy':True}}]}};self.assertTrue(c.validate_container(obj,name,[]));obj['Mounts'][1]['Name']='wrong-unowned-temp';self.assertRaises(common.Refusal,c.validate_container,obj,name,[]);obj['Mounts'][1]['Name']='owned-temp';obj['Mounts'][3]['RW']=True;self.assertRaises(common.Refusal,c.validate_container,obj,name,[])
 def test_ack_transport_is_one_existing_ref_append_without_force(self):
  import base64
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};channel={'ref':'heads/diagnostic/sdk10-recovery-synthetic-test','parent':'b'*40};ack={'payload':{'context':ctx,'syntheticHashesOnly':True},'signature':'SYNTHETIC','algorithm':'RSA-PSS-SHA256-salt32'};raw=common.encoded(ack);sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest();events=[];tip=[channel['parent']]
  class API(git_ack.AckAPI):
   def call(this,suffix,method='GET',payload=None):
    events.append((suffix,method,payload))
    if suffix=='git/ref/'+channel['ref']:return {'ref':'refs/'+channel['ref'],'object':{'type':'commit','sha':tip[0]}}
    if suffix=='git/commits/'+channel['parent']:return {'tree':{'sha':'c'*40}}
    if suffix=='git/blobs' and method=='POST':return {'sha':sha}
    if suffix=='git/trees' and method=='POST':return {'sha':'d'*40}
    if suffix=='git/commits' and method=='POST':return {'sha':'f'*40}
    if suffix=='git/refs/'+channel['ref'] and method=='PATCH':tip[0]=payload['sha'];return {}
    if suffix=='git/commits/'+'f'*40:return {'sha':'f'*40,'message':git_ack.MESSAGE,'parents':[{'sha':channel['parent']}],'tree':{'sha':'d'*40}}
    if suffix=='git/trees/'+'d'*40:return {'sha':'d'*40,'truncated':False,'tree':[{'path':'.checktrail-recovery','type':'tree','mode':'040000','sha':'e'*40}]}
    if suffix=='git/trees/'+'e'*40:return {'sha':'e'*40,'truncated':False,'tree':[{'path':git_ack.ack_path(ctx).split('/')[-1],'type':'blob','mode':'100644','sha':sha}]}
    if suffix=='git/blobs/'+sha:return {'size':len(raw),'encoding':'base64','content':base64.b64encode(raw).decode()}
    raise AssertionError('unexpected API effect '+suffix)
  api=API(self.root/'ack',time.monotonic()+10,channel,ctx,True);proof=api.publish(ack);self.assertEqual(proof['ack'],ack);writes=[x for x in events if x[1]!='GET'];self.assertEqual([x[1] for x in writes],['POST','POST','POST','PATCH']);self.assertEqual(writes[-1][2],{'sha':'f'*40,'force':False});self.assertEqual(writes[1][2]['base_tree'],'c'*40);self.assertEqual(writes[1][2]['tree'],[{'path':git_ack.ack_path(ctx),'mode':'100644','type':'blob','sha':sha}]);self.assertEqual(base64.b64decode(writes[0][2]['content']),raw)
 def test_ack_moved_parent_refuses_all_public_writes(self):
  ctx={'run':123,'head':'a'*40,'nonce':'synthetic-test','attempt':1};channel={'ref':'heads/diagnostic/sdk10-recovery-synthetic-test','parent':'b'*40};calls=[]
  class API(git_ack.AckAPI):
   def call(this,suffix,method='GET',payload=None):calls.append(method);return {'ref':'refs/'+channel['ref'],'object':{'type':'commit','sha':'c'*40}}
  api=API(self.root/'ack',time.monotonic()+10,channel,ctx,True);self.assertRaises(common.Refusal,api.publish,{'synthetic':True});self.assertEqual(calls,['GET'])

 def control_bundle(self):
  # Real run_checks.py/common.py beside synthetic controls. Each control's
  # import writes a marker, so an absent marker proves it was never imported.
  base=pathlib.Path(tempfile.mkdtemp(dir=self.root,prefix='controls-'));bundle=base/'bundle';bundle.mkdir();markers=base/'markers';markers.mkdir()
  for name in ['run_checks.py','common.py']:(bundle/name).write_bytes(common.bundle_bytes(ROOT/name))
  def control(name,label):
   (bundle/name).write_text('import pathlib,unittest\npathlib.Path('+repr(str(markers/label))+').write_text("imported-7319")\nclass Synthetic(unittest.TestCase):\n def test_'+label.replace('-','_')+'(self):self.assertEqual(7319,7319)\n')
  control('test_listed_marker.py','listed');control('test_protected_marker.py','protected')
  # Synthetic Node controls: the crypto child imports ./envelope.mjs beside its script.
  (bundle/'envelope.mjs').write_text("export const label='verified-5813';\n")
  (bundle/'test_crypto.mjs').write_text("import fs from 'node:fs';import path from 'node:path';import {label} from './envelope.mjs';const root=process.argv[2];fs.mkdirSync(root,{mode:0o700});fs.writeFileSync("+json.dumps(str(markers/'crypto'))+",label);fs.writeFileSync(path.join(root,'RESULT.json'),JSON.stringify({controls:[{name:label,passed:true}],skips:0}));\n")
  def rows(names):return [{'path':x,'bytes':len((bundle/x).read_bytes()),'sha256':hashlib.sha256((bundle/x).read_bytes()).hexdigest()} for x in names]
  def pin(protected=True,manifest_protected=True,extra=()):
   if protected:(bundle/'PROTECTED-CONTROLS.json').write_bytes(common.encoded({'schemaVersion':1,'firstPartyControlsOnly':True,'files':rows(['test_protected_marker.py'])}))
   raw=common.encoded({'schemaVersion':1,'files':rows(['run_checks.py','common.py','test_listed_marker.py','test_crypto.mjs','envelope.mjs']+list(extra)+(['PROTECTED-CONTROLS.json'] if manifest_protected else []))});(bundle/'MANIFEST.json').write_bytes(raw);return hashlib.sha256(raw).hexdigest()
  return bundle,markers,control,pin
 def control_worker(self,bundle,pin,write_bytecode=False):
  out=pathlib.Path(tempfile.mkdtemp(dir=self.root,prefix='out-'));args=[str(bundle/'run_checks.py'),'--python-worker','--out',str(out),'--manifest-sha256',pin]
  # Some interpreter builds never write bytecode; the wrapper turns it on so
  # only run_checks.py itself can keep a cache out of the verified directory.
  command=[sys.executable,'-I','-S','-c','import runpy,sys;sys.dont_write_bytecode=False;sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name="__main__")',*args] if write_bytecode else [sys.executable,'-I','-S','-B',*args]
  done=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
  return done.returncode,done.stdout.decode('utf8','replace'),out
 def test_reviewed_control_set_runs_listed_and_protected_controls(self):
  bundle,markers,control,pin=self.control_bundle();code,log,out=self.control_worker(bundle,pin())
  self.assertEqual(code,0,log);self.assertEqual(json.loads((out/'PYTHON.json').read_bytes())['tests'],2)
  self.assertEqual(sorted(x.name for x in markers.iterdir()),['listed','protected']);self.assertIn('test_protected',log)
 def test_every_pinned_module_needs_a_passing_case_and_no_expected_failure_counts(self):
  # Each extra module sits beside the two passing ones, so only a per-module
  # or per-outcome check can notice it. The expected-failure modules also
  # pass a case of their own, so only the outcome check refuses them.
  passing=' def test_passing_8817(self):self.assertEqual(8817,8817)\n'
  bodies={'empty':('import unittest\nclass Empty(unittest.TestCase):pass\n',(['test_extra_marker'],0,0)),
   'expected-failure':('import unittest\nclass Expected(unittest.TestCase):\n @unittest.expectedFailure\n def test_expected_8817(self):self.assertEqual(8817,0)\n'+passing,([],1,0)),
   'unexpected-success':('import unittest\nclass Unexpected(unittest.TestCase):\n @unittest.expectedFailure\n def test_unexpected_8817(self):self.assertEqual(8817,8817)\n'+passing,([],0,1))}
  for case,(body,expected) in bodies.items():
   with self.subTest(case=case):
    bundle,markers,control,pin=self.control_bundle();(bundle/'test_extra_marker.py').write_text(body)
    code,log,out=self.control_worker(bundle,pin(extra=['test_extra_marker.py']));row=json.loads((out/'PYTHON.json').read_bytes())
    self.assertNotEqual(code,0,log);self.assertEqual((row['failures'],row['errors'],row['skipped']),(0,0,0))
    self.assertEqual((row['modulesWithoutPassingTests'],row['expectedFailures'],row['unexpectedSuccesses']),expected)
  # A passing case a module supplies through load_tests, even as another
  # test type, is credited to that module.
  for case,body in {'plain':None,'load-tests':'import unittest\ndef load_tests(loader,tests,pattern):return unittest.TestSuite([unittest.FunctionTestCase(lambda:None)])\n'}.items():
   with self.subTest(near_miss=case):
    bundle,markers,control,pin=self.control_bundle()
    if body is None:control('test_extra_marker.py','extra')
    else:(bundle/'test_extra_marker.py').write_text(body)
    code,log,out=self.control_worker(bundle,pin(extra=['test_extra_marker.py']));row=json.loads((out/'PYTHON.json').read_bytes())
    self.assertEqual(code,0,log);self.assertEqual((row['tests'],row['modulesWithoutPassingTests'],row['expectedFailures'],row['unexpectedSuccesses']),(3,[],0,0))
 def test_repeated_runs_without_bytecode_flag_leave_no_cache_to_refuse(self):
  bundle,markers,control,pin=self.control_bundle();value=pin()
  for attempt in range(2):
   code,log,out=self.control_worker(bundle,value,True);self.assertEqual(code,0,(attempt,log));self.assertIn('test_listed',log)
  self.assertEqual(sorted(x.name for x in bundle.iterdir()),sorted(['MANIFEST.json','PROTECTED-CONTROLS.json','common.py','envelope.mjs','run_checks.py','test_crypto.mjs','test_listed_marker.py','test_protected_marker.py']))
 def test_unreviewed_directory_entry_is_refused_before_any_control_import(self):
  # An unlisted helper is importable by name just like an unlisted test, and
  # a stale bytecode cache can stand in for a pinned module.
  for extra in ['test_unlisted_marker.py','unlisted_helper.py','__pycache__']:
   with self.subTest(extra=extra):
    bundle,markers,control,pin=self.control_bundle();value=pin()
    if extra=='__pycache__':(bundle/extra).mkdir()
    else:control(extra,'unlisted')
    code,log,out=self.control_worker(bundle,value)
    self.assertNotEqual(code,0);self.assertIn('unreviewed entry in executed control directory: '+extra,log);self.assertEqual(list(markers.iterdir()),[]);self.assertFalse((out/'PYTHON.json').exists())
 def test_changed_listed_or_protected_control_or_unpinned_protected_manifest_is_refused(self):
  for case in ['listed','protected','verifier-helper','protected-manifest-unpinned','protected-manifest-changed']:
   with self.subTest(case=case):
    bundle,markers,control,pin=self.control_bundle();value=pin(manifest_protected=case!='protected-manifest-unpinned')
    if case in ['listed','protected']:target=bundle/('test_'+case+'_marker.py');target.write_bytes(target.read_bytes()+b'# foreign-7319\n');expected='frozen first-party control file changed: test_'+case+'_marker.py'
    elif case=='verifier-helper':
     # common.py is pinned like any control; changing it must not run before the pin is checked.
     target=bundle/'common.py';target.write_bytes(target.read_bytes()+('\nimport pathlib\npathlib.Path('+repr(str(markers/'helper'))+').write_text("imported-7319")\n').encode());expected='frozen first-party control file changed: common.py'
    elif case=='protected-manifest-changed':target=bundle/'PROTECTED-CONTROLS.json';target.write_bytes(target.read_bytes()+b' ');expected='frozen first-party control file changed: PROTECTED-CONTROLS.json'
    else:expected='unreviewed entry in executed control directory: PROTECTED-CONTROLS.json, test_protected_marker.py'
    code,log,out=self.control_worker(bundle,value)
    self.assertNotEqual(code,0);self.assertIn(expected,log);self.assertEqual(list(markers.iterdir()),[])
 def test_controller_refuses_unreviewed_entry_before_creating_output_or_children(self):
  import run_checks
  bundle,markers,control,pin=self.control_bundle();value=pin();control('test_unlisted_marker.py','unlisted');out=self.root/'controller-out'
  with patch.object(run_checks,'HERE',bundle),patch.object(run_checks.subprocess,'run') as child,self.assertRaisesRegex(run_checks.Unreviewed,'unreviewed entry in executed control directory: test_unlisted_marker.py'):run_checks.run(out,value)
  child.assert_not_called();self.assertFalse(out.exists());self.assertEqual(list(markers.iterdir()),[])
  (bundle/'test_unlisted_marker.py').unlink();self.assertEqual(run_checks.bound_tests(run_checks.reviewed_bundle(bundle,value)),['test_listed_marker','test_protected_marker'])
 def controller_run(self,change=None,crypto=False):
  import run_checks
  bundle,markers,control,pin=self.control_bundle();value=pin();out=self.root/'controller-out-6421';real=subprocess.run;children=[]
  class CryptoNotRun(BaseException):pass
  def child(args,**kwargs):
   if '--python-worker' not in args and not crypto:raise CryptoNotRun()
   # The bundle changes after the parent verified it, before each child starts.
   if change:change(bundle,markers)
   done=real(args,**kwargs);children.append(done.returncode);return done
  with patch.object(run_checks,'HERE',bundle),patch.object(run_checks.subprocess,'run',side_effect=child):
   try:run_checks.run(out,value);error=None
   except (run_checks.Unreviewed,CryptoNotRun) as caught:error=caught
  return out,markers,children,error,CryptoNotRun
 def test_controls_worker_runs_the_verified_launcher_bytes(self):
  out,markers,children,error,crypto=self.controller_run()
  self.assertEqual(children,[0]);self.assertIsInstance(error,crypto);self.assertEqual(common.read_json(out/'PYTHON.json')['tests'],2);self.assertEqual(sorted(x.name for x in markers.iterdir()),['listed','protected'])
 def swapped(self,markers,label):
  return ('import pathlib\npathlib.Path('+repr(str(markers/('swapped-'+label)))+').write_text("swapped-6421")\n').encode()
 def test_controls_worker_runs_the_verified_bytes_after_the_bundle_changes_on_disk(self):
  # The worker gets the bundle on stdin. A launcher, sibling or control
  # changed on disk never runs, and with every file removed the worker still
  # runs, so it never reads the directory at all.
  def removed(bundle,markers):
   for x in bundle.iterdir():x.unlink()
  cases={'launcher':lambda b,m:(b/'run_checks.py').write_bytes(self.swapped(m,'launcher')),'sibling':lambda b,m:(b/'common.py').write_bytes((b/'common.py').read_bytes()+b'\n'+self.swapped(m,'sibling')),
   'control':lambda b,m:(b/'test_listed_marker.py').write_bytes(self.swapped(m,'control')+b'import unittest\nclass Swapped(unittest.TestCase):\n def test_swapped(self):self.fail("swapped-6421")\n'),'removed':removed}
  for case,change in cases.items():
   with self.subTest(case=case):
    self.tmp.cleanup();self.tmp=tempfile.TemporaryDirectory(prefix='ct-sdk10-synthetic-');self.root=pathlib.Path(self.tmp.name)
    changed=[]
    def recorded(bundle,markers):before=sorted((x.name,x.read_bytes()) for x in bundle.iterdir());change(bundle,markers);changed.append(before!=sorted((x.name,x.read_bytes()) for x in bundle.iterdir()))
    out,markers,children,error,crypto=self.controller_run(recorded)
    self.assertEqual(changed,[True]);self.assertEqual(children,[0],(out/'python.log').read_text());self.assertIsInstance(error,crypto)
    self.assertEqual(common.read_json(out/'PYTHON.json')['tests'],2);self.assertEqual(sorted(x.name for x in markers.iterdir()),['listed','protected'])
 def test_crypto_controls_run_private_copies_of_the_verified_node_files(self):
  def swap(bundle,markers):
   if (bundle/'envelope.mjs').read_bytes().startswith(b'export const label=\'verified'):(bundle/'envelope.mjs').write_text("export const label='swapped-5813';\n");(bundle/'test_crypto.mjs').write_text("import fs from 'node:fs';fs.writeFileSync("+json.dumps(str(markers/'swapped-crypto'))+",'swapped-5813');\n")
  out,markers,children,error,_=self.controller_run(swap,crypto=True)
  self.assertIsNone(error);self.assertEqual(children,[0,0]);self.assertEqual((markers.parent/'bundle'/'envelope.mjs').read_text(),"export const label='swapped-5813';\n")
  self.assertEqual((markers/'crypto').read_text(),'verified-5813');self.assertFalse((markers/'swapped-crypto').exists())
  self.assertEqual(sorted(x.name for x in (out/'crypto-code').iterdir()),['envelope.mjs','test_crypto.mjs']);self.assertTrue(common.read_json(out/'RESULT.json')['complete'])
 def entry_bundle(self,listed=True):
  # An entry script that, like driver.py, puts its directory on sys.path and
  # imports a sibling at module level; both imports write marker files.
  bundle,markers,control,pin=self.control_bundle()
  (bundle/'helper_marker.py').write_text('import pathlib\npathlib.Path('+repr(str(markers/'helper'))+').write_text("imported-4421")\n')
  (bundle/'entry_marker.py').write_text('import pathlib,sys\nsys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))\nimport helper_marker\npathlib.Path('+repr(str(markers/'entry'))+').write_text(" ".join(sys.argv[1:]))\nraise SystemExit(7 if "--exit-7" in sys.argv else 0)\n')
  # A second entry also reads a pinned data file the way first-party code does.
  (bundle/'data_marker.json').write_text('{"data":"verified-5813"}')
  (bundle/'reading_marker.py').write_text('import pathlib,sys\nsys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))\nimport helper_marker,common\ndata=common.bundle_bytes(pathlib.Path(__file__).resolve().parent/"data_marker.json").decode()\ntry:import planted_marker\nexcept ModuleNotFoundError:planted="absent"\nelse:planted="imported"\nsys.path.insert(0,'+repr(str(markers.parent/'elsewhere'))+')\ntry:import elsewhere_marker\nexcept ModuleNotFoundError:planted+=",absent"\nelse:planted+=",imported"\npathlib.Path('+repr(str(markers/'entry'))+').write_text(" ".join(sys.argv[1:])+"|"+data+"|"+planted)\nraise SystemExit(7 if "--exit-7" in sys.argv else 0)\n')
  (bundle/'PROTECTED-CONTROLS.json').write_bytes(common.encoded({'schemaVersion':1,'firstPartyControlsOnly':True,'files':[{'path':x,'bytes':len((bundle/x).read_bytes()),'sha256':hashlib.sha256((bundle/x).read_bytes()).hexdigest()} for x in ['test_protected_marker.py']]}))
  names=['run_checks.py','common.py','test_listed_marker.py','test_crypto.mjs','envelope.mjs','PROTECTED-CONTROLS.json','entry_marker.py','reading_marker.py','data_marker.json']+(['helper_marker.py'] if listed else [])
  raw=common.encoded({'schemaVersion':1,'files':[{'path':x,'bytes':len((bundle/x).read_bytes()),'sha256':hashlib.sha256((bundle/x).read_bytes()).hexdigest()} for x in names]});(bundle/'MANIFEST.json').write_bytes(raw)
  return bundle,markers,hashlib.sha256(raw).hexdigest()
 def entry(self,bundle,pin,*argv):
  done=subprocess.run([sys.executable,'-I','-S','-B',str(bundle/'run_checks.py'),'--manifest-sha256',pin,'--entry',*argv],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
  return done.returncode,done.stdout.decode('utf8','replace')
 def test_pinned_entry_script_runs_with_its_arguments_and_exit_status(self):
  bundle,markers,pin=self.entry_bundle()
  code,log=self.entry(bundle,pin,'entry_marker.py','finalize','--nonce','synthetic-4421','--manifest-sha256',pin);self.assertEqual(code,0,log)
  self.assertEqual((markers/'helper').read_text(),'imported-4421');self.assertEqual((markers/'entry').read_text(),'finalize --nonce synthetic-4421 --manifest-sha256 '+pin)
  code,log=self.entry(bundle,pin,'entry_marker.py','--exit-7');self.assertEqual(code,7,log)
 def test_entry_script_and_its_siblings_are_verified_before_any_import(self):
  cases=[('changed-sibling','frozen first-party control file changed: helper_marker.py'),('unlisted-sibling','unreviewed entry in executed control directory: helper_marker.py'),('wrong-pin','operator-reviewed first-party bundle manifest'),
   ('unreviewed-entry','entry script is not a reviewed first-party file: absent_entry.py'),('path-entry','direct first-party entry script name'),('verifier-entry','direct first-party entry script name')]
  for case,expected in cases:
   with self.subTest(case=case):
    bundle,markers,pin=self.entry_bundle(listed=case!='unlisted-sibling');script='entry_marker.py'
    if case=='changed-sibling':(bundle/'helper_marker.py').write_bytes((bundle/'helper_marker.py').read_bytes()+b'# foreign-4421\n')
    if case=='wrong-pin':pin='0'*64
    if case=='unreviewed-entry':script='absent_entry.py'
    if case=='path-entry':script='../bundle/entry_marker.py'
    if case=='verifier-entry':script='run_checks.py'
    code,log=self.entry(bundle,pin,script,'finalize','--nonce','synthetic-4421')
    self.assertNotEqual(code,0);self.assertIn(expected,log);self.assertEqual(list(markers.iterdir()),[])
 def test_entry_runs_only_verified_bytes_when_the_bundle_changes_after_verification(self):
  # The hook swaps the entry, a sibling it imports, common.py and a data file
  # the moment the verified entry is compiled, and plants a module the entry
  # tries to import, then counts every later open or listing of the bundle; a
  # reopen would run or read a swapped file.
  bundle,markers,pin=self.entry_bundle();folder=os.path.realpath(bundle);count=self.root/'opens-5813'
  # A directory the entry adds to sys.path after verification, as a replaced
  # entry resolving elsewhere would, is never searched either.
  elsewhere=markers.parent/'elsewhere';elsewhere.mkdir();(elsewhere/'elsewhere_marker.py').write_bytes(self.swapped(markers,'elsewhere'))
  swaps={'reading_marker.py':self.swapped(markers,'entry'),'helper_marker.py':self.swapped(markers,'helper'),'common.py':common.bundle_bytes(ROOT/'common.py')+b'\n'+self.swapped(markers,'common'),'data_marker.json':b'{"data":"foreign-5813"}','planted_marker.py':self.swapped(markers,'planted')}
  wrapper=('import atexit,os,sys\nfolder='+repr(folder)+';entry=os.path.join(folder,"reading_marker.py");swaps='+repr(swaps)+'\nopens=[];busy=[];done=[]\n'
   'def inside(path):\n'
   ' try:path=os.path.realpath(os.fsdecode(path))\n'
   ' except TypeError:return False\n'
   ' return path==folder or path.startswith(folder+os.sep)\n'
   'def hook(event,args):\n'
   ' if busy:return\n'
   ' if done and event in ("open","os.listdir","os.scandir") and args and inside(args[0]):opens.append((event,args[0]))\n'
   ' if event=="compile" and args[1]==entry and not done:\n'
   '  busy.append(1)\n'
   '  for name,body in swaps.items():\n'
   '   with open(os.path.join(folder,name),"wb") as f:f.write(body)\n'
   '  busy.clear();done.append(1)\n'
   'sys.addaudithook(hook)\n'
   'atexit.register(lambda:open('+repr(str(count))+',"w").write(repr(opens)))\n')
  launcher=bundle/'run_checks.py'
  code,log=self.bootstrap(launcher,hashlib.sha256(launcher.read_bytes()).hexdigest(),'--manifest-sha256',pin,'--entry','reading_marker.py','finalize','--nonce','synthetic-5813','--exit-7',wrapper=wrapper)
  self.assertEqual({name:(bundle/name).read_bytes() for name in swaps},swaps)
  self.assertEqual(code,7,log);self.assertEqual(count.read_text(),'[]')
  self.assertEqual(sorted(x.name for x in markers.iterdir()),['entry','helper']);self.assertEqual((markers/'helper').read_text(),'imported-4421')
  self.assertEqual((markers/'entry').read_text(),'finalize --nonce synthetic-5813 --exit-7|{"data":"verified-5813"}|absent,absent')
 def test_container_command_runs_the_mounted_snapshot_only_after_verifying_it(self):
  # The container command reads the mounted copy once through the launcher:
  # an unchanged snapshot runs the entry with its arguments and exit status,
  # one changed after publication is refused before any of it runs.
  import run_checks
  bundle,markers,pin=self.entry_bundle();verified=run_checks.Bundle(bundle,run_checks.reviewed_bundle(bundle,pin),pin)
  for case in ['unchanged','changed']:
   with self.subTest(case=case):
    for x in markers.iterdir():x.unlink()
    snapshot=driver.publish_observer(pathlib.Path(tempfile.mkdtemp(dir=self.root)),verified)
    if case=='changed':
     target=snapshot/'helper_marker.py';os.chmod(snapshot,0o755);os.chmod(target,0o644);target.write_bytes(self.swapped(markers,'helper'));os.chmod(target,0o444);os.chmod(snapshot,0o555)
    argv=verified.observer_argv(str(snapshot),'entry_marker.py',['finalize','--nonce','synthetic-9157','--exit-7']);self.assertEqual(argv[0],'/usr/bin/python3');argv[0]=sys.executable
    done=subprocess.run(argv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60);log=done.stdout.decode('utf8','replace')
    if case=='unchanged':
     self.assertEqual(done.returncode,7,log);self.assertEqual((markers/'helper').read_text(),'imported-4421');self.assertEqual((markers/'entry').read_text(),'finalize --nonce synthetic-9157 --exit-7')
    else:
     self.assertNotEqual(done.returncode,0);self.assertIn('frozen first-party control file changed: helper_marker.py',log);self.assertEqual(list(markers.iterdir()),[])
 def test_verified_data_stays_readable_after_the_checkout_is_replaced(self):
  # The bundle answers for the directory it verified even once that path is a
  # symlink to somewhere else; a lookup never resolves it on disk again.
  import run_checks
  folder=self.root/'checkout-2207';folder.mkdir();(folder/'profile.json').write_bytes(b'{"verified":2207}')
  verified=run_checks.Bundle(folder,{'profile.json':b'{"verified":2207}'},'2'*64);path=verified.path('profile.json')
  folder.rename(self.root/'moved-2207');elsewhere=self.root/'elsewhere-2207';elsewhere.mkdir();(elsewhere/'profile.json').write_bytes(b'{"foreign":2207}');folder.symlink_to(elsewhere)
  self.assertEqual(verified.get_data(path),b'{"verified":2207}');self.assertEqual(verified.get_data(str(folder/'profile.json')),b'{"verified":2207}')
  with self.assertRaises(FileNotFoundError):verified.get_data(str(elsewhere/'profile.json'))
 def test_crypto_operation_runs_a_private_copy_of_the_verified_envelope(self):
  # The checkout's envelope.mjs is replaced after verification; the operation
  # runs the verified bytes, copied into its own fresh folder.
  import crypto_bridge
  folder=self.root/'checkout-5813';folder.mkdir();markers=self.root/'markers-5813';markers.mkdir()
  (folder/'envelope.mjs').write_text("import fs from 'node:fs';fs.writeFileSync("+json.dumps(str(markers/'swapped'))+",'swapped-5813');process.stdout.write('{\"swapped\":5813}\\n');\n")
  verified=("import fs from 'node:fs';const [mode,file]=process.argv.slice(2);process.stdout.write(JSON.stringify({mode,request:JSON.parse(fs.readFileSync(file)).label})+'\\n');\n").encode()
  def reviewed(path):
   self.assertEqual(path,folder/'envelope.mjs');return verified
  with patch.object(crypto_bridge,'HERE',folder),patch.object(crypto_bridge,'bundle_bytes',side_effect=reviewed):
   value=crypto_bridge.operation(self.root/'op-5813','validate-recipient',{'label':'verified-5813'},time.monotonic()+30)
  self.assertEqual(value,{'mode':'validate-recipient','request':'verified-5813'});self.assertEqual(list(markers.iterdir()),[]);self.assertEqual((self.root/'op-5813'/'envelope.mjs').read_bytes(),verified)
 def generated(self,launcher=None):
  import make_pause_workflow,make_workflow
  checkout=self.root/'generated';folder=checkout/'scripts'/'producer-sdk10';folder.mkdir(parents=True)
  for name in make_workflow.FILES:(folder/name).write_bytes(common.bundle_bytes(ROOT/name))
  if launcher is not None:(folder/'run_checks.py').write_bytes(launcher)
  data=make_pause_workflow.generate(folder,checkout/'pause.yml')
  commands={workflow:[x.strip().removeprefix('run: ') for x in (checkout/workflow).read_text().splitlines() if 'python' in x or '.py' in x] for workflow in ['pause.yml','ORIGINAL-NATIVE-UNGRANTED.yml']}
  return checkout,folder,commands,make_workflow.launcher(json.loads((folder/'MANIFEST.json').read_text())['files'][[x['path'] for x in json.loads((folder/'MANIFEST.json').read_text())['files']].index('run_checks.py')]['sha256'])
 def test_generated_launcher_digest_is_the_manifest_row_even_if_the_launcher_changes_during_generation(self):
  import make_pause_workflow,make_workflow
  checkout=self.root/'generated-race-7314';folder=checkout/'scripts'/'producer-sdk10';folder.mkdir(parents=True)
  for name in make_workflow.FILES:(folder/name).write_bytes(common.bundle_bytes(ROOT/name))
  launcher_path=folder/'run_checks.py';swapped=launcher_path.read_bytes()+b'# swapped-during-generation-7314\n';real_read=pathlib.Path.read_bytes;reads=[]
  def racing_read(path):
   if path==launcher_path:
    reads.append(path)
    if len(reads)>1:return swapped
   return real_read(path)
  with patch.object(pathlib.Path,'read_bytes',racing_read):make_pause_workflow.generate(folder,checkout/'pause.yml')
  manifest=json.loads((folder/'MANIFEST.json').read_text());row=[x for x in manifest['files'] if x['path']=='run_checks.py'][0]
  self.assertNotEqual(row['sha256'],hashlib.sha256(swapped).hexdigest())
  for workflow in ['pause.yml','ORIGINAL-NATIVE-UNGRANTED.yml']:
   with self.subTest(workflow=workflow):
    text=(checkout/workflow).read_text()
    self.assertIn(make_workflow.LAUNCHER+' '+row['sha256']+' ',text);self.assertNotIn(hashlib.sha256(swapped).hexdigest(),text)
 def job_socket(self):
  import socket
  # Cleanups run last-in first-out: the socket closes, then its directory goes.
  folder=tempfile.TemporaryDirectory(prefix='ct-sock-',dir='/tmp');self.addCleanup(folder.cleanup)
  path=pathlib.Path(folder.name)/'docker.sock';server=socket.socket(socket.AF_UNIX);server.bind(str(path))
  self.addCleanup(server.close);return path
 def test_job_socket_fixtures_leave_nothing_behind(self):
  import test_integration,test_target_pause_controls
  for label,make in [('core',lambda case:Controls.job_socket(case)),('integration',test_integration.job_docker_socket),('pause',test_target_pause_controls.job_docker_socket)]:
   with self.subTest(fixture=label):
    # Only this fixture's own directory is checked, so an overlapping run cannot
    # affect the result, and cleanup always runs so no patch outlives the case.
    case=unittest.TestCase()
    try:
     folder=pathlib.Path(make(case)).parent;self.assertTrue(folder.is_dir())
    finally:case.doCleanups()
    self.assertFalse(folder.exists())
 def test_exclusive_daemon_requires_a_hosted_runner_the_job_local_client_and_its_socket(self):
  hosted={'RUNNER_ENVIRONMENT':'github-hosted'};socket_path=self.job_socket();regular=self.root/'not-a-socket-6620';regular.write_bytes(b'')
  for label,env,path in [('self-hosted runner',{'RUNNER_ENVIRONMENT':'self-hosted'},socket_path),('no runner environment',{},socket_path),('remote daemon',{**hosted,'DOCKER_HOST':'tcp://shared-daemon-6620:2376'},socket_path),('other context',{**hosted,'DOCKER_CONTEXT':'shared-6620'},socket_path),('no job socket',hosted,self.root/'absent-6620.sock'),('socket path is a file',hosted,regular)]:
   with self.subTest(label=label),patch.dict(os.environ,env,clear=True),patch.object(common,'JOB_DOCKER_SOCKET',str(path)),self.assertRaises(common.Refusal):common.require_exclusive_hosted_daemon()
  with patch.dict(os.environ,hosted,clear=True),patch.object(common,'JOB_DOCKER_SOCKET',str(socket_path)):self.assertIsNone(common.require_exclusive_hosted_daemon())
 def test_docker_children_are_bound_to_the_job_socket_despite_a_saved_context(self):
  # A saved non-default CLI context would otherwise send the command to its daemon.
  tools=self.root/'tools-6620';tools.mkdir();config=self.root/'docker-config-6620';config.mkdir()
  (config/'config.json').write_text(json.dumps({'currentContext':'shared-daemon-6620'}))
  fake=tools/'docker';fake.write_text('#!/bin/sh\nprintf "%s|%s" "${DOCKER_HOST-unset}" "${DOCKER_CONTEXT-unset}"\n');fake.chmod(0o755)
  env={'PATH':str(tools)+os.pathsep+'/usr/bin:/bin','DOCKER_CONFIG':str(config),'DOCKER_CONTEXT':'shared-daemon-6620'}
  row,out=common.process([str(fake),'info'],self.root/'docker-info-6620',time.monotonic()+10,environment=env)
  self.assertEqual(row['exitCode'],0,row);self.assertEqual(out.read_text() if hasattr(out,'read_text') else pathlib.Path(out).read_text(),'unix://'+common.JOB_DOCKER_SOCKET+'|unset')
  row,out=common.process(['/bin/sh','-c','printf "%s" "${DOCKER_HOST-unset}"'],self.root/'not-docker-6620',time.monotonic()+10,environment=env)
  self.assertEqual(pathlib.Path(out).read_text() if not hasattr(out,'read_text') else out.read_text(),'unset')
 def test_every_direct_docker_spawn_carries_the_job_socket_binding(self):
  import make_workflow
  for name in make_workflow.FILES:
   if not name.endswith('.py') or name.startswith('test_'):continue
   for line in common.bundle_bytes(ROOT/name).decode().splitlines():
    if 'Popen([' in line and "'docker'" in line:
     with self.subTest(source=name):self.assertIn('env=docker_environment(',line)
 def test_every_dispatched_entry_requires_the_exclusive_daemon_right_after_its_dispatch_check(self):
  for name in ['driver.py','target_pause_controls.py','target_protected_controls.py']:
   with self.subTest(entry=name):
    text=common.bundle_bytes(ROOT/name).decode()
    dispatch=text.index("GITHUB_RUN_ATTEMPT");line_end=text.index('\n',dispatch);following=text[dispatch:text.index('\n',line_end+1)]
    self.assertIn('require_exclusive_hosted_daemon()',following)
 def test_no_first_party_source_gives_a_container_the_docker_daemon(self):
  import make_workflow
  # A container that reaches the daemon would be another client on it.
  forbidden=['docker.sock','/var/run/docker','--privileged','DOCKER_HOST','--pid=host',"'--pid','host'","'--pid', 'host'"]
  for name in make_workflow.FILES:
   if not name.endswith('.py') or name.startswith('test_'):continue
   text=common.bundle_bytes(ROOT/name).decode()
   # common.py binds the docker client to the job socket; that is the client side, not a container argument.
   with self.subTest(source=name):self.assertEqual([x for x in forbidden if x in text and name!='common.py'],[])
  self.assertEqual([n for n in make_workflow.FILES if n.endswith('.py') and not n.startswith('test_') and n!='common.py' and 'JOB_DOCKER_SOCKET =' in common.bundle_bytes(ROOT/n).decode()],[])
  container_args=common.bundle_bytes(ROOT/'driver.py').decode();self.assertNotIn('docker.sock',container_args);self.assertNotIn('JOB_DOCKER_SOCKET',container_args)
 def test_every_generated_workflow_job_runs_on_a_github_hosted_label(self):
  checkout,_,_,_=self.generated()
  for workflow in ['pause.yml','ORIGINAL-NATIVE-UNGRANTED.yml']:
   with self.subTest(workflow=workflow):
    labels=[x.split(':',1)[1].strip() for x in (checkout/workflow).read_text().splitlines() if x.strip().startswith('runs-on:')]
    self.assertTrue(labels);self.assertTrue(all(re.fullmatch(r'ubuntu-[0-9]+\.[0-9]+',x) for x in labels),labels)
 def test_every_generated_first_party_step_enters_through_the_pinned_verifier(self):
  import make_workflow
  _,folder,generated,boot=self.generated()
  entry='--manifest-sha256 "$CHECKTRAIL_MANIFEST_SHA256" --entry '
  self.assertTrue(boot.endswith(' scripts/producer-sdk10/run_checks.py '+hashlib.sha256(common.bundle_bytes(ROOT/'run_checks.py')).hexdigest()+' '))
  for workflow,controls,entries in [('pause.yml',0,5),('ORIGINAL-NATIVE-UNGRANTED.yml',1,1+49*3+1)]:
   with self.subTest(workflow=workflow):
    commands=generated[workflow]
    # Every first-party command starts run_checks.py only through the bootstrap, in one
    # interpreter, and a failure ends the whole shell.
    self.assertEqual([x for x in commands if not x.startswith(boot) or not x.endswith(' || exit 1') or x.count('python3 ')!=1],[]);commands=[x[len(boot):-len(' || exit 1')] for x in commands]
    routed=[x for x in commands if x.startswith(entry)];checked=[x for x in commands if x.startswith('--out ')]
    self.assertEqual(sorted(routed+checked),sorted(commands));self.assertEqual((len(checked),len(routed)),(controls,entries))
    for command in routed:self.assertIn(command[len(entry):].split()[0],make_workflow.FILES)
 def run_generated(self,checkout,commands,markers):
  # One command of every distinct shape, as the hosted bash step runs it.
  shapes={}
  for command in commands:
   words=command.split();shapes.setdefault(tuple(words[words.index('--entry')+1:words.index('--entry')+3]) if '--entry' in words else 'controls',command)
  env={**os.environ,'CHECKTRAIL_MANIFEST_SHA256':'5'*64,'CHECKTRAIL_NONCE':'synthetic-6421','EXACT_ARTIFACT_IDS':'61,62','RUNNER_TEMP':str(self.root/'runner-6421')}
  results=[]
  for command in shapes.values():
   done=subprocess.run(['bash','--noprofile','--norc','-eo','pipefail','-c',command],cwd=checkout,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60);results.append((done.returncode,done.stdout.decode('utf8','replace')))
  return results
 def marker_launcher(self,markers):
  return ('import pathlib,sys\npathlib.Path('+repr(str(markers))+').joinpath(str(len(list(pathlib.Path('+repr(str(markers))+').iterdir())))).write_text(" ".join(sys.argv[1:]))\nraise SystemExit(7 if "--exit-7" in sys.argv else 0)\n').encode()
 def test_generated_steps_run_the_launcher_whose_bytes_were_pinned_at_generation(self):
  markers=self.root/'markers-6421';markers.mkdir();checkout,folder,generated,_=self.generated(self.marker_launcher(markers))
  for workflow,commands in generated.items():
   with self.subTest(workflow=workflow):
    before=len(list(markers.iterdir()));results=self.run_generated(checkout,commands,markers)
    self.assertEqual([code for code,_ in results],[0]*len(results),results);self.assertEqual(len(list(markers.iterdir()))-before,len(results))
  written=[x.read_text() for x in markers.iterdir()];self.assertEqual(len(written),11)
  self.assertIn('--manifest-sha256 '+'5'*64+' --entry driver.py produce --nonce synthetic-6421 --manifest-sha256 '+'5'*64,written)
 def test_failed_launcher_check_on_an_early_line_fails_the_whole_controls_block(self):
  markers=self.root/'markers-6421';markers.mkdir();checkout,folder,generated,check=self.generated(self.marker_launcher(markers))
  block=[x for x in generated['pause.yml'] if 'test_' in x];self.assertEqual(len(block),4)
  # Only the first line's pin is wrong, so later lines alone would pass.
  pin=hashlib.sha256((folder/'run_checks.py').read_bytes()).hexdigest();block[0]=block[0].replace(pin,'0'*64,1);self.assertNotIn(pin,block[0])
  env={**os.environ,'CHECKTRAIL_MANIFEST_SHA256':'5'*64}
  done=subprocess.run(['bash','--noprofile','--norc','-eo','pipefail','-c','\n'.join(block)],cwd=checkout,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
  self.assertNotEqual(done.returncode,0,done.stdout);self.assertIn(b'run_checks.py differs from its pinned SHA256',done.stdout);self.assertEqual(list(markers.iterdir()),[])
 def bootstrap(self,launcher,pin,*argv,wrapper=''):
  import make_workflow
  code=wrapper+'exec('+repr(make_workflow.BOOTSTRAP)+')'
  done=subprocess.run(['python3','-I','-S','-B','-c',code,str(launcher),pin,*argv],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
  return done.returncode,done.stdout.decode('utf8','replace')
 def test_bootstrap_executes_the_bytes_it_hashed_and_never_reopens_the_launcher(self):
  markers=self.root/'markers-6421';markers.mkdir();launcher=self.root/'run_checks.py';original=self.marker_launcher(markers);launcher.write_bytes(original)
  swapped=('import pathlib\npathlib.Path('+repr(str(markers/'swapped'))+').write_text("swapped-6421")\n').encode();count=self.root/'opens-6421'
  # The hook swaps the file the moment the verified bytes are compiled and
  # counts every open of it; a bootstrap that reopened it would run the swap.
  wrapper=('import atexit,sys\nopens=[];path='+repr(str(launcher))+'\nbusy=[]\n'
   'def hook(event,args):\n'
   ' if busy:return\n'
   ' if event=="open" and str(args[0])==path:opens.append(args[1])\n'
   ' if event=="compile" and args[1]==path:\n'
   '  busy.append(1)\n'
   '  with open(path,"wb") as f:f.write('+repr(swapped)+')\n'
   '  busy.clear()\n'
   'sys.addaudithook(hook)\n'
   'atexit.register(lambda:open('+repr(str(count))+',"w").write(str(len(opens))))\n')
  code,log=self.bootstrap(launcher,hashlib.sha256(original).hexdigest(),'--entry','driver.py','finalize','--exit-7',wrapper=wrapper)
  self.assertEqual(code,7,log);self.assertEqual(launcher.read_bytes(),swapped);self.assertFalse((markers/'swapped').exists())
  self.assertEqual([x.read_text() for x in markers.iterdir()],['--entry driver.py finalize --exit-7']);self.assertEqual(count.read_text(),'1')
 def test_bootstrap_runs_the_real_launcher_with_its_arguments_and_exit_status(self):
  bundle,markers,pin=self.entry_bundle();launcher=bundle/'run_checks.py'
  code,log=self.bootstrap(launcher,hashlib.sha256(launcher.read_bytes()).hexdigest(),'--manifest-sha256',pin,'--entry','entry_marker.py','finalize','--nonce','synthetic-6421','--exit-7')
  self.assertEqual(code,7,log);self.assertEqual((markers/'helper').read_text(),'imported-4421');self.assertEqual((markers/'entry').read_text(),'finalize --nonce synthetic-6421 --exit-7')
  code,log=self.bootstrap(launcher,hashlib.sha256(launcher.read_bytes()).hexdigest(),'--manifest-sha256','0'*64,'--entry','entry_marker.py')
  self.assertNotEqual(code,0);self.assertIn('operator-reviewed first-party bundle manifest',log)
 def test_bootstrap_refuses_a_changed_launcher_without_running_it(self):
  markers=self.root/'markers-6421';markers.mkdir();launcher=self.root/'run_checks.py';original=self.marker_launcher(markers);launcher.write_bytes(original+b'# changed-6421\n')
  code,log=self.bootstrap(launcher,hashlib.sha256(original).hexdigest(),'--entry','driver.py')
  self.assertEqual(code,1);self.assertIn('run_checks.py differs from its pinned SHA256',log);self.assertEqual(list(markers.iterdir()),[])
 def test_generated_steps_refuse_a_changed_launcher_before_it_runs(self):
  markers=self.root/'markers-6421';markers.mkdir();checkout,folder,generated,_=self.generated(self.marker_launcher(markers))
  (folder/'run_checks.py').write_bytes((folder/'run_checks.py').read_bytes()+b'# changed-6421\n')
  for workflow,commands in generated.items():
   with self.subTest(workflow=workflow):
    results=self.run_generated(checkout,commands,markers)
    self.assertTrue(results);self.assertTrue(all(code!=0 and 'run_checks.py differs from its pinned SHA256' in log for code,log in results),results)
  self.assertEqual(list(markers.iterdir()),[])
if __name__=='__main__':
 result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Controls));print(json.dumps({'testsRun':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skips':len(result.skipped),'nativeUpstreamDockerNetworkActions':0}));sys.exit(not result.wasSuccessful())
