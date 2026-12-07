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

def classify(job,intake):
 """The section 2a class of one attempt, from what its steps actually did."""
 rows={s['name']:s['conclusion'] for s in job['steps']}
 if not job.get('runner') or not job['steps']:
  return {'classification':'no-runner','stage':None,'originalCommandsStarted':False,'section2aMeasurement':False}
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

def derive(run,jobs,intake,code,image):
 need(run['event']=='workflow_dispatch' and re.fullmatch('[0-9a-f]{40}',run['headSha']),'Unexpected run identity')
 producer=[j for j in jobs['jobs'] if j['name']=='producer'];need(len(producer)==1,'One producer job required')
 job=producer[0];need(code['sourceCommit']==run['headSha'],'Cohort receipt is from another commit')
 record_job={'name':'producer','runner':job.get('runner_name') or None,'labels':job.get('labels'),'conclusion':job['conclusion'],'startedAt':job.get('started_at'),'completedAt':job.get('completed_at'),'seconds':seconds(job),'steps':steps(job)}
 outcome=classify(record_job,intake)
 if outcome['classification']=='setup-failure' and outcome['stage']==PREPARATION[2]:
  need(intake['state']=='incomplete' and isinstance(intake.get('failure'),str),'Failed intake step without a failed intake receipt')
  outcome['refusal']=intake['failure']
 outcome.update(sourceBuildFacetEstablished=False,dispatchedAgain=False)
 return {'schemaVersion':1,'kind':KIND,'selection':SELECTION,
  'run':{'id':run['databaseId'],'url':run['url'],'attempt':run['attempt'],'head':run['headSha'],'event':run['event'],'workflow':WORKFLOW,'conclusion':run['conclusion'],'createdAt':run['createdAt']},
  'host':{'image':'macos-15-arm64','imageVersion':image},
  'outcome':outcome,'jobs':[record_job],
  'intake':{'state':intake['state'],'failure':intake.get('failure'),'requests':intake['actualRequestsAndBytes']['requests'],'archiveRequests':intake['actualRequestsAndBytes']['archiveRequests'],'archiveBytes':intake['actualRequestsAndBytes']['archiveBytes'],'elapsedSeconds':round(intake['elapsedSeconds'],3),'sourceCodeExecuted':intake['sourceCodeExecuted']},
  'cohort':{'sourceCommit':code['sourceCommit'],'files':[{'path':f['path'],'gitBlob':f['gitBlob']} for f in code['files']]},
  'notClaimed':['a source build','a section 2a measurement','historical runner, SDK 14.5 or publisher byte equality','upstream test execution']}

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for name in ['run','jobs','intake','code','output']:p.add_argument('--'+name,required=True)
 p.add_argument('--image-version',required=True);p.add_argument('--receipt',action='append',default=[])
 p.add_argument('--repair',help='JSON file: the observed cause and the section 5.5 repair, reviewed prose')
 a=p.parse_args();load=lambda x:json.loads(Path(x).read_text())
 need(re.fullmatch('20[0-9]{6}\\.[0-9]+\\.[0-9]+',a.image_version),'Image version required')
 record=derive(load(a.run),load(a.jobs),load(a.intake),load(a.code),a.image_version)
 record['privateReceipts']=[file_pin(x) for x in [a.run,a.jobs,a.intake,a.code,*a.receipt]]
 if a.repair:
  repair=load(a.repair);need(set(repair)=={'cause','changes','retry'},'Unexpected repair fields');record['repair']=repair
 output=Path(a.output);need(not output.exists(),'Fresh record path required')
 output.write_text(json.dumps(record,indent=2)+'\n');print(json.dumps(record['outcome']))

if __name__=='__main__':main()
