#!/usr/bin/env python3
"""Public Binaryen132 source notice record: generate it, or bind a capsule to it.

Data only: reads a validated capsule and retained notice bodies. No network,
extraction, Git invocation or source execution.
"""
import argparse,hashlib,json,os,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from capsule import ROOTS,SELECTION,git_hash,load_capsule,need,pinned_object,read_physical,sha
from metadata_tools import NOTICE

RECORD='docs/measurements/binaryen132-source-notices/notices.v1.json'
FOLDER='docs/measurements/binaryen132-source-notices'
SELECTION_SHA256='33d419ee8fc76bcad488706a8f3ab731c1b02cad64f14e4f77c9b85ecdd13136'
RULE='Every ordinary blob of a selected root whose basename matches the intake notice pattern'
FIELDS=['schemaVersion','selection','selectionSHA256','rule','roots','namedNoticeFilesOnly','fullOriginalNoticeClosure','outputComponentRelationshipAssessed']

def capsule_notices(manifest,objects,expected_roots=ROOTS):
 """Per-root notice rows in selection order, derived only from the validated capsule."""
 rows=[]
 for root in manifest['roots']:
  # The listed notices must be exactly the ordinary files the intake pattern names.
  named={f['path'] for f in root['files'] if f['mode']!='120000' and NOTICE.fullmatch(f['path'].rsplit('/',1)[-1])}
  need({x['path'] for x in root['notices']}==named and len(root['notices'])==len(named),'Notice inventory differs from the named files of '+root['id'])
  notices=[]
  for notice in sorted(root['notices'],key=lambda x:x['path'].encode()):
   body=pinned_object(objects,notice['body'])
   notices.append({'path':notice['path'],'gitBlob':git_hash('blob',body),'bytes':len(body),'sha256':sha(body)})
  need(notices,'Selected root has no notice: '+root['id'])
  rows.append({'id':root['id'],'repository':root['repository'],'commit':root['commit'],'mountPath':root['mountPath'],'notices':notices})
 need([(r['id'],r['mountPath'],r['repository'],r['commit']) for r in rows]==list(expected_roots),'Notice roots differ from selection')
 return rows

def body_name(repository,path):
 name=repository.split('/')[1].lower()+'-'+path.replace('/','-')
 need(re.fullmatch('[A-Za-z0-9][A-Za-z0-9_.-]*',name),'Unsafe notice body name')
 return name if name.lower().endswith('.txt') else name+'.txt'

def existing_bodies(repository_root,folders):
 found={}
 for folder in folders:
  for path in sorted((repository_root/folder).iterdir()):
   if path.is_file() and not path.is_symlink():found.setdefault(sha(read_physical(path)),path.relative_to(repository_root).as_posix())
 return found

def generate(capsule,sha256,size,repository_root,existing=(),expected_roots=ROOTS):
 """Write each body not already retained elsewhere, then the record citing every body."""
 repository_root=Path(repository_root).resolve();manifest,objects,_=load_capsule(Path(capsule),sha256,size,expected_roots)
 folder=repository_root/FOLDER;stage=folder.with_name('.'+folder.name+'.next');need(not folder.exists() and not stage.exists(),'Fresh notice record folder required')
 previous=existing_bodies(repository_root,existing);rows=capsule_notices(manifest,objects,expected_roots);writes={}
 bodies={git_hash('blob',pinned_object(objects,n['body'])):pinned_object(objects,n['body']) for r in manifest['roots'] for n in r['notices']}
 for row in rows:
  for notice in row['notices']:
   cited=previous.get(notice['sha256'])
   if cited is None:
    cited=FOLDER+'/'+body_name(row['repository'],notice['path']);need(cited not in writes,'Notice body name collision');writes[cited]=bodies[notice['gitBlob']]
   notice['file']=cited
 record={'schemaVersion':1,'selection':SELECTION,'selectionSHA256':SELECTION_SHA256,'rule':RULE,'roots':rows,'namedNoticeFilesOnly':True,'fullOriginalNoticeClosure':False,'outputComponentRelationshipAssessed':False}
 # Publish the bodies and the record together, or nothing.
 stage.mkdir()
 for name,body in sorted(writes.items()):
  with (stage/Path(name).name).open('xb') as stream:stream.write(body)
 (stage/Path(RECORD).name).write_text(json.dumps(record,indent=2)+'\n')
 os.rename(stage,folder)
 return record

def load_record(repository_root,record=RECORD):
 repository_root=Path(repository_root).resolve();# Unresolved paths: read_physical refuses any linked component.
 value=json.loads(read_physical(repository_root/record))
 need(list(value)==FIELDS,'Unexpected notice record fields')
 need(value['schemaVersion']==1 and value['selection']==SELECTION and value['selectionSHA256']==SELECTION_SHA256 and value['rule']==RULE,'Notice record selection differs')
 need(value['namedNoticeFilesOnly'] is True and value['fullOriginalNoticeClosure'] is False and value['outputComponentRelationshipAssessed'] is False,'Notice record overstates its scope')
 for row in value['roots']:
  need(list(row)==['id','repository','commit','mountPath','notices'] and row['notices'],'Unexpected notice root fields')
  for notice in row['notices']:
   need(list(notice)==['path','gitBlob','bytes','sha256','file'],'Unexpected notice fields')
   need(re.fullmatch('docs/measurements/[A-Za-z0-9_./-]+',notice['file']) and '..' not in notice['file'].split('/'),'Unsafe notice body path')
   body=read_physical(repository_root/notice['file'])
   need(len(body)==notice['bytes'] and sha(body)==notice['sha256'] and git_hash('blob',body)==notice['gitBlob'],'Retained notice body differs: '+notice['file'])
 return value

def verify(capsule,sha256,size,repository_root,record=RECORD,expected_roots=ROOTS):
 """The capsule's notice set must equal the committed record, body for body."""
 value=load_record(repository_root,record);manifest,objects,_=load_capsule(Path(capsule),sha256,size,expected_roots)
 actual=capsule_notices(manifest,objects,expected_roots)
 committed=[{**row,'notices':[{k:v for k,v in n.items() if k!='file'} for n in row['notices']]} for row in value['roots']]
 need(actual==committed,'Selected source notices differ from the committed public record')
 return {'schemaVersion':1,'selection':SELECTION,'record':record,'recordSHA256':sha(read_physical(Path(repository_root).resolve()/record)),'roots':len(actual),'notices':sum(len(r['notices']) for r in actual),'capsuleSHA256':sha256,'boundToCommittedRecord':True,'fullOriginalNoticeClosure':False}

def capsule_receipt(path):
 """The data-only adapter's receipt names the capsule beside it and pins its bytes."""
 path=Path(path).resolve();value=json.loads(read_physical(path))
 need(value.get('selection')==SELECTION and value.get('capsule',{}).get('file')=='capsule.tar.gz','Unexpected capsule receipt')
 return path.parent/'capsule.tar.gz',value['capsule']['sha256'],value['capsule']['bytes']

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('mode',choices=['generate','verify']);p.add_argument('--receipt',required=True);p.add_argument('--repository',required=True);p.add_argument('--existing',action='append',default=[]);p.add_argument('--output')
 a=p.parse_args();capsule,identity,size=capsule_receipt(a.receipt)
 if a.mode=='generate':print(json.dumps(generate(capsule,identity,size,a.repository,a.existing),indent=2));return
 result=verify(capsule,identity,size,a.repository)
 if a.output:
  descriptor=os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o644)
  with os.fdopen(descriptor,'w') as stream:stream.write(json.dumps(result,indent=2)+'\n')
 print(json.dumps(result))

if __name__=='__main__':main()
