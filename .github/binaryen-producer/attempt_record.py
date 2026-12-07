#!/usr/bin/env python3
"""Public Binaryen132 attempt record, derived from retained run receipts.

The outcome comes from the job's step conclusions and the intake receipt, never
from a controller's own completion flags. Data only: no network or source runs.
"""
import argparse,datetime,hashlib,json,os,re,sys
from pathlib import Path

KIND='binaryen132-original-arm64-producer-attempt'
SELECTION='binaryen132-original-arm64-hosted-v1'
WORKFLOW='.github/workflows/native-binaryen132-producer.yml'
PREPARATION=['Bind the complete first-party helper cohort to the dispatched commit','Verify the synthetic controller and refusal controls','Acquire exact official source inputs as inert data','Validate all eight source and original raw Git objects before materialization','Bind every selected source notice to the committed public record']
OBSERVE='Observe the unchanged selected ARM64 build commands under the reviewed controller'

def need(value,message):
 if not value:raise ValueError(message)

def seconds(row):
 if not row.get('started_at') or not row.get('completed_at'):return None
 parse=lambda s:datetime.datetime.strptime(s,'%Y-%m-%dT%H:%M:%SZ')
 return int((parse(row['completed_at'])-parse(row['started_at'])).total_seconds())

def steps(job):
 return [{'name':s['name'],'conclusion':s['conclusion'],'startedAt':s.get('started_at'),'completedAt':s.get('completed_at'),'seconds':seconds(s)} for s in job.get('steps') or []]

def classify(job,intake=None):
 """The section 2a class of one attempt, from what its steps actually did."""
 need(job.get('status','completed')=='completed' and job.get('conclusion') in ('success','failure','cancelled'),'Job is not terminal; nothing can be classified yet')
 rows={s['name']:s['conclusion'] for s in job['steps']}
 if not job.get('runner'):
  # Only a cancellation with neither runner nor steps confirms non-assignment.
  need(job['conclusion']=='cancelled' and not job['steps'],'Missing runner without a confirmed non-assignment')
  return {'classification':'no-runner','stage':None,'originalCommandsStarted':False,'section2aMeasurement':False}
 need(job['steps'],'Runner assigned but its step evidence is missing')
 failed=[name for name in PREPARATION if rows.get(name)=='failure']
 if failed:
  return {'classification':'setup-failure','stage':failed[0],'originalCommandsStarted':False,'section2aMeasurement':False}
 observe=rows.get(OBSERVE)
 need(observe in ('success','failure','cancelled','skipped'),'Observation step outcome missing')
 if observe=='skipped':
  return {'classification':'setup-failure','stage':None,'originalCommandsStarted':False,'section2aMeasurement':False}
 # A started observation needs its terminal capture to say more; never guess it.
 return {'classification':'observation-'+observe,'stage':OBSERVE,'originalCommandsStarted':None,'section2aMeasurement':None}

def file_pin(path):
 body=Path(path).read_bytes();return {'file':Path(path).name,'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}

# Server reason text never reaches the public record; only these fixed categories do.
HTTP_REASONS={(403,'rate limit exceeded'):'rate-limited',(429,'too many requests'):'rate-limited'}

def refusal(failure):
 """A public category for a private diagnostic; the raw text stays in its receipt."""
 http=re.fullmatch(r'HTTPError: HTTP Error ([1-5][0-9][0-9]): (.{0,256})',failure,re.S)
 if http:
  status=int(http[1]);return {'category':'http-error','httpStatus':status,'reason':HTTP_REASONS.get((status,http[2].strip().lower()),'other')}
 kind=re.match(r'([A-Za-z][A-Za-z0-9]{0,63}):',failure)
 return {'category':'exception','type':kind[1] if kind else 'unknown'}

def ran(job,name):return any(s['name']==name and s['conclusion'] in ('success','failure') for s in job['steps'])
def succeeded(job,name):return any(s['name']==name and s['conclusion']=='success' for s in job['steps'])

INTAKE_DONE='eight-root-custody-verified-not-producer-complete'

def derive(run,jobs,artifact=None,intake=None,code=None,image=None):
 """Every receipt is bound to this repository, workflow, run and attempt first."""
 need(run.get('repository',{}).get('full_name')=='stsepelin/checktrail' and run.get('path')==WORKFLOW,'Run receipt is not this repository\'s Binaryen workflow')
 need(run['event']=='workflow_dispatch' and run['status']=='completed' and re.fullmatch('[0-9a-f]{40}',run['head_sha']),'Run is not a completed manual dispatch')
 identity=(run['id'],run['run_attempt'],run['head_sha'])
 producer=[j for j in jobs['jobs'] if j['name']=='producer'];need(len(producer)==1,'One producer job required')
 job=producer[0]
 need((job.get('run_id'),job.get('run_attempt'),job.get('head_sha'))==identity,'Producer job belongs to another run, attempt or commit')
 record_job={'name':'producer','runId':job['run_id'],'runAttempt':job['run_attempt'],'headSha':job['head_sha'],'runner':job.get('runner_name') or None,'labels':job.get('labels'),'status':job['status'],'conclusion':job['conclusion'],'startedAt':job.get('started_at'),'completedAt':job.get('completed_at'),'seconds':seconds(job),'steps':steps(job)}
 if intake is not None or code is not None:
  # The upload names its run and attempt; the cohort receipt names its installed root.
  need(artifact=='binaryen132-%d-%d'%identity[:2],'Receipts are not from this attempt\'s artifact')
 need((code is not None)==succeeded(record_job,PREPARATION[0]),'Cohort receipt must exist exactly when the binding step succeeded')
 if code is not None:
  need(code['sourceCommit']==run['head_sha'],'Cohort receipt is from another commit')
  need(code.get('installedRoot')=='/private/tmp/checktrail-binaryen-controller-%d-%d'%identity[:2],'Cohort receipt is from another run or attempt')
 need(intake is None or ran(record_job,PREPARATION[2]),'Intake receipt without an intake step')
 need(intake is not None or not succeeded(record_job,PREPARATION[2]),'A successful intake step needs its receipt')
 if intake is not None:
  need('githubRun' not in intake or intake['githubRun']=={'runId':identity[0],'runAttempt':identity[1]},'Intake receipt is stamped for another run or attempt')
  need(intake['state']==(INTAKE_DONE if succeeded(record_job,PREPARATION[2]) else 'incomplete'),'Intake receipt contradicts its step outcome')
 need((image is not None)==bool(record_job['runner']),'Image version must exist exactly when a runner was assigned')
 outcome=classify(record_job,intake)
 if outcome['classification']=='setup-failure' and outcome['stage']==PREPARATION[2]:
  if intake is None:outcome['refusal']={'category':'receipt-absent'}
  else:
   need(isinstance(intake.get('failure'),str),'Failed intake step without a failed intake receipt')
   outcome['refusal']=refusal(intake['failure'])
 outcome.update(sourceBuildFacetEstablished=False,dispatchedAgain=False)
 record={'schemaVersion':1,'kind':KIND,'selection':SELECTION,
  'run':{'id':run['id'],'url':run['html_url'],'attempt':run['run_attempt'],'head':run['head_sha'],'event':run['event'],'workflow':WORKFLOW,'conclusion':run['conclusion'],'createdAt':run['created_at']},
  'host':{'image':'macos-15-arm64','imageVersion':image} if image else None,
  'outcome':outcome,'jobs':[record_job],'intake':None,'cohort':None,
  'notClaimed':['a source build','a section 2a measurement','historical runner, SDK 14.5 or publisher byte equality','upstream test execution']}
 if intake is not None:
  counts=intake['actualRequestsAndBytes']
  record['intake']={'state':intake['state'],'failure':refusal(intake['failure']) if intake.get('failure') else None,'requests':counts['requests'],'archiveRequests':counts['archiveRequests'],'archiveBytes':counts['archiveBytes'],'elapsedSeconds':round(intake['elapsedSeconds'],3),'sourceCodeExecuted':intake['sourceCodeExecuted']}
 if code is not None:record['cohort']={'sourceCommit':code['sourceCommit'],'files':[{'path':f['path'],'gitBlob':f['gitBlob']} for f in code['files']]}
 return record

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for name in ['run','jobs','output']:p.add_argument('--'+name,required=True)
 p.add_argument('--artifact',help='The downloaded upload directory; its receipts are read from it');p.add_argument('--image-version');p.add_argument('--repair')
 p.add_argument('--receipt',action='append',default=[])
 a=p.parse_args();load=lambda x:json.loads(Path(x).read_text())
 need(a.image_version is None or re.fullmatch('20[0-9]{6}\\.[0-9]+\\.[0-9]+',a.image_version),'Malformed image version')
 folder=Path(a.artifact) if a.artifact else None
 found=lambda relative:folder/relative if folder is not None and (folder/relative).is_file() else None
 intake_path,code_path=found('binaryen-intake/INTAKE.json'),found('binaryen-code.json')
 record=derive(load(a.run),load(a.jobs),folder.name if folder else None,load(intake_path) if intake_path else None,load(code_path) if code_path else None,a.image_version)
 record['privateReceipts']=[file_pin(x) for x in [a.run,a.jobs,*[x for x in (intake_path,code_path) if x],*a.receipt]]
 if a.repair:
  repair=load(a.repair);need(set(repair)=={'cause','changes','retry'},'Unexpected repair fields');record['repair']=repair
 descriptor=os.open(a.output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
 with os.fdopen(descriptor,'w') as stream:stream.write(json.dumps(record,indent=2)+'\n')
 print(json.dumps(record['outcome']))

if __name__=='__main__':main()
