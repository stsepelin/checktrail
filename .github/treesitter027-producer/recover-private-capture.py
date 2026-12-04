"""Local-only authenticated recovery; never copies a private key to a runner."""
import argparse,hashlib,importlib.util,json,os,re,stat,tempfile,time,zipfile
from pathlib import Path
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('tree_private_recovery',HERE/'encrypted-capture.py');E=importlib.util.module_from_spec(spec);spec.loader.exec_module(E)
V=E.C.load('tree_private_validation','validate-capture.py')
WORKFLOW='.github/workflows/native-tree027-producer.yml'
MEMBERS=frozenset(('capture.ctenc','ENVELOPE.json','PUBLIC-HASHES.json','READY.json'))
def artifact_name(context):return 'treesitter027-native6070-private-'+str(context['run'])+'-1'
def digest_open(handle,deadline):
 need=E.need;handle.seek(0);h=hashlib.sha256();n=0
 for block in iter(lambda:handle.read(1024**2),b''):need(time.monotonic()<deadline,'Private recovery budget exhausted');h.update(block);n+=len(block)
 return n,h.hexdigest()
def bind_artifact(github,context,handle,deadline):
 """Anyone can encrypt to the public recipient, so the envelope alone names no producer.

 GitHub's own records tie the downloaded bundle to this workflow's first-attempt
 run at the expected head: the run, its single named artifact, and that
 artifact's digest of the zip bytes being recovered. The caller hashes and
 extracts through one open descriptor and re-hashes it afterwards, so the bytes
 recovered are the bytes that matched the digest.
 """
 need=E.need;run=github.bind(context,WORKFLOW)
 listing=github.call('repos/stsepelin/checktrail/actions/runs/'+str(context['run'])+'/artifacts?name='+artifact_name(context));items=listing.get('artifacts')
 need(listing.get('total_count')==1 and type(items) is list and len(items)==1 and type(items[0]) is dict,'Exactly one named producer artifact for the run')
 meta=items[0];origin=meta.get('workflow_run') or {}
 need(meta.get('name')==artifact_name(context) and origin.get('id')==context['run'] and origin.get('head_sha')==context['head'] and meta.get('expired') is False and type(meta.get('id')) is int,'Artifact belongs to another run or expired')
 n,h=digest_open(handle,deadline);need(meta.get('digest')=='sha256:'+h,'Downloaded zip differs from the producer run artifact')
 return {'runId':run['id'],'runAttempt':run['run_attempt'],'workflowPath':run['path'],'headSHA':run['head_sha'],'artifactId':meta['id'],'artifactName':meta['name'],'artifactDigest':meta['digest'],'zipBytes':n}
def artifact_members(handle):
 need=E.need;handle.seek(0);opened=zipfile.ZipFile(handle);infos=opened.infolist()
 try:
  need(len(infos)==len(MEMBERS) and {i.filename for i in infos}==MEMBERS,'Exact producer artifact members required')
  for info in infos:
   kind=(info.external_attr>>16)&0o170000
   need(not info.is_dir() and kind in (0,stat.S_IFREG) and info.file_size<=(E.MAX_PACK+65536 if info.filename=='capture.ctenc' else 131072),'Regular bounded producer artifact member required')
 except BaseException:opened.close();raise
 return opened
def recover(archive,output,private_key,context,github):
 deadline=time.monotonic()+300;need=E.need;need(not os.path.lexists(output) and output.parent==output.parent.resolve(strict=True),'Fresh physical private recovery path required');need(private_key==private_key.resolve(strict=True) and private_key.is_file() and private_key.stat().st_size<=8192 and private_key.stat().st_uid==os.getuid() and not private_key.stat().st_mode&0o077,'Local-only private recipient key required');need(output.parent.stat().st_uid==os.getuid() and not output.parent.stat().st_mode&0o077,'Private local recovery parent required')
 handle=os.fdopen(os.open(archive,os.O_RDONLY|os.O_NOFOLLOW),'rb')
 with handle:
  s=os.fstat(handle.fileno());need(stat.S_ISREG(s.st_mode) and s.st_size<=E.MAX_PACK+1024**2,'Bounded regular producer artifact zip required')
  origin=bind_artifact(github,context,handle,deadline)
  extract(handle,output,context,deadline)
  need(digest_open(handle,deadline)==(origin['zipBytes'],origin['artifactDigest'][len('sha256:'):]),'Producer artifact zip changed during recovery')
 return decrypt(output,private_key,context,origin,deadline)
def extract(handle,output,context,deadline):
 need=E.need
 # Every identity check runs on the zip's small metadata before anything is written.
 with artifact_members(handle) as opened:
  ready,envelope,public=(json.loads(opened.read(name)) for name in ('READY.json','ENVELOPE.json','PUBLIC-HASHES.json'));recipient=json.loads((HERE/'recipient-public.json').read_bytes())
  need(ready['context']==context==envelope['context'] and ready['encryptedCaptureReady'] is True and ready['completionCreditFinalized'] is True and ready['completionBudgetExhausted'] is False,'Exact timely original encrypted context required')
  need(envelope['publicRecipientJWK']==recipient and ready['bytes']==envelope['bytes']<=E.MAX_PACK+65536 and ready['sha256']==envelope['sha256'],'Original recipient/cipher envelope identity differs')
  need({k:public.get(k) for k in ('run','head','attempt','nonce')}==context and public.get('ciphertextBytes')==envelope['bytes'] and public.get('ciphertextSHA256')==envelope['sha256'] and public.get('plaintextArchiveSHA256')==envelope['plaintext']['sha256'] and public.get('internalMemberMapSHA256')==envelope['plaintext']['internalMemberMapSHA256'] and public.get('publicRecipientSHA256')==E.digest(E.encoded(recipient)),'Public producer hashes differ from the envelope')
  need(opened.getinfo('capture.ctenc').file_size==envelope['bytes'],'Physical bounded ciphertext required')
  output.mkdir(mode=0o700);bundle=output/'artifact';bundle.mkdir(mode=0o700)
  for name in sorted(MEMBERS):
   with opened.open(name) as source,(bundle/name).open('xb') as sink:
    for block in iter(lambda:source.read(1024**2),b''):need(time.monotonic()<deadline,'Private recovery budget exhausted');sink.write(block)
   (bundle/name).chmod(0o400)
def decrypt(output,private_key,context,origin,deadline):
 need=E.need;bundle=output/'artifact';envelope=json.loads((bundle/'ENVELOPE.json').read_bytes())
 source=bundle/'capture.ctenc';n,h=E.hash_file(source,deadline=deadline);need(n==envelope['bytes'] and h==envelope['sha256'],'Extracted ciphertext differs from the envelope')
 plain=output/'AUTHENTICATED.tar.gz';request={'privateKey':str(private_key),'parts':[{'path':str(source),'bytes':envelope['bytes'],'sha256':envelope['sha256']}],'envelope':envelope,'context':context,'out':str(plain),'seconds':min(240,deadline-time.monotonic())};authentication=E.operation(output/'crypto','decrypt',request,deadline);capture=output/'capture';roundtrip=E.unpack_authenticated(plain,capture,envelope['plaintext'],authentication,deadline);manifest=json.loads((HERE/'native-inputs.json').read_bytes());proof=V.validate(capture,manifest,str(context['run']),'1',context['head']);need(time.monotonic()<deadline,'Private recovery budget exhausted');receipt={'authenticatedRecovery':True,'producerArtifact':origin,'roundtrip':roundtrip,'producerObservation':proof,'privateKeyCopiedOrPublicPlaintextEmitted':False,'fullSDKSourceBuildLegalOrGateAClosureClaimed':False};(output/'RECOVERY.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n');(output/'RECOVERY.json').chmod(0o400);return receipt
def main(argv=None):
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('artifact_zip');p.add_argument('output');p.add_argument('--private-key',required=True);p.add_argument('--run',required=True,type=int);p.add_argument('--head',required=True);p.add_argument('--nonce',required=True);a=p.parse_args(argv);E.need(a.run>0 and re.fullmatch('[a-f0-9]{40}',a.head) and re.fullmatch('[a-z0-9-]{8,40}',a.nonce),'Exact recovery context required')
 # Each attempt keeps its gh api receipts in a fresh directory beside the recovery.
 output=Path(a.output);github=E.common.GitHub(tempfile.mkdtemp(prefix=output.name+'-github-api-',dir=output.parent),time.monotonic()+120)
 # gh and the decrypting Node utility run in their own sessions under common.process.
 with E.C.termination_unwinds(E.common.TEARDOWN):receipt=recover(Path(a.artifact_zip),output,Path(a.private_key),{'run':a.run,'head':a.head,'attempt':1,'nonce':a.nonce},github)
 print(json.dumps(receipt,sort_keys=True));return 0
if __name__=='__main__':raise SystemExit(main())
