"""Attempt records derive their outcome from step conclusions; synthetic receipts only."""
import copy,json,os,re,subprocess,sys,tempfile,unittest
from pathlib import Path

HERE=Path(__file__).parent.resolve()
sys.path.insert(0,str(HERE))
import attempt_record as a

RECORD=HERE.parent.parent/'docs/measurements/binaryen132-original-producer-2026-12-07.json'

def job(failed=None,observe='skipped',runner='GitHub Actions 137'):
 names=['Set up job',*a.PREPARATION,a.OBSERVE,'Remove only the quiescent owned producer workspace']
 rows=[];state='success'
 for name in names:
  if name==failed:conclusion='failure';state='skipped'
  elif name==a.OBSERVE:conclusion=observe if failed is None else 'skipped'
  elif name in a.PREPARATION:conclusion=state
  else:conclusion='success'
  rows.append({'name':name,'conclusion':conclusion,'started_at':'2026-12-07T08:00:00Z','completed_at':'2026-12-07T08:00:01Z'})
 return {'name':'producer','run_id':137,'run_attempt':1,'head_sha':'1'*40,'runner_name':runner,'labels':['macos-15'],'conclusion':'failure','started_at':'2026-12-07T08:00:00Z','completed_at':'2026-12-07T08:00:05Z','steps':rows}

def receipts(failed=a.PREPARATION[2],observe='skipped',runner='GitHub Actions 137',intake_state='incomplete'):
 run={'databaseId':137,'url':'https://github.com/stsepelin/checktrail/actions/runs/137','attempt':1,'headSha':'1'*40,'event':'workflow_dispatch','conclusion':'failure','createdAt':'2026-12-07T07:59:58Z'}
 intake={'state':intake_state,'failure':'HTTPError: HTTP Error 429: too many requests' if intake_state=='incomplete' else None,'actualRequestsAndBytes':{'requests':1,'archiveRequests':0,'archiveBytes':0},'elapsedSeconds':0.137,'sourceCodeExecuted':False}
 code={'sourceCommit':'1'*40,'files':[{'path':'.github/binaryen-producer/controller.py','gitBlob':'2'*40}]}
 return run,{'jobs':[job(failed,observe,runner)]},intake,code

class Classification(unittest.TestCase):
 def derive(self,**kw):return a.derive(*receipts(**kw),'20261130.0572.1')['outcome']
 def test_a_job_from_another_run_attempt_or_commit_refuses(self):
  for key,value in [('run_id',138),('run_attempt',2),('head_sha','3'*40)]:
   run,jobs,intake,code=receipts();jobs['jobs'][0][key]=value
   with self.subTest(key=key),self.assertRaisesRegex(ValueError,'another run, attempt or commit'):a.derive(run,jobs,intake,code,'20261130.0572.1')
 def test_a_failed_control_step_needs_no_intake_receipt(self):
  run,jobs,_,code=receipts(failed=a.PREPARATION[1])
  record=a.derive(run,jobs,None,code,'20261130.0572.1')
  self.assertEqual((record['outcome']['classification'],record['outcome']['stage'],record['intake']),('setup-failure',a.PREPARATION[1],None))
  with self.assertRaisesRegex(ValueError,'exactly when the intake step ran'):a.derive(*receipts(failed=a.PREPARATION[1]),'20261130.0572.1')
 def test_private_diagnostics_become_public_categories(self):
  self.assertEqual(a.refusal('HTTPError: HTTP Error 403: rate limit exceeded'),{'category':'http-error','httpStatus':403,'reason':'rate limit exceeded'})
  for raw in ["FileNotFoundError: [Errno 2] No such file or directory: '/Users/runner/work/_temp/x'","OSError: /private/tmp/secret"]:
   with self.subTest(raw=raw):
    public=a.refusal(raw);self.assertEqual(public['category'],'exception');self.assertNotIn('/',json.dumps(public))
  run,jobs,intake,code=receipts();intake['failure']="ValueError: Physical output parent required at /Users/runner/work/_temp"
  record=a.derive(run,jobs,intake,code,'20261130.0572.1');self.assertNotIn('/Users/',json.dumps(record))
 def test_a_failed_preparation_step_is_a_setup_failure_with_its_receipt_refusal(self):
  outcome=self.derive()
  self.assertEqual((outcome['classification'],outcome['stage'],outcome['refusal']),('setup-failure',a.PREPARATION[2],{'category':'http-error','httpStatus':429,'reason':'too many requests'}))
  self.assertEqual((outcome['originalCommandsStarted'],outcome['section2aMeasurement'],outcome['sourceBuildFacetEstablished']),(False,False,False))
 def test_a_job_without_a_runner_is_not_a_measurement_and_has_no_receipts(self):
  run,jobs,intake,code=receipts();jobs['jobs'][0].update(runner_name='',steps=[])
  record=a.derive(run,jobs)
  self.assertEqual((record['outcome']['classification'],record['outcome']['section2aMeasurement']),('no-runner',False))
  self.assertEqual((record['host'],record['intake'],record['cohort']),(None,None,None))
  with self.assertRaisesRegex(ValueError,'exactly when'):a.derive(run,jobs,intake,code,'20261130.0572.1')
 def test_a_started_observation_is_never_classified_without_its_capture(self):
  for observe in ['success','failure','cancelled']:
   with self.subTest(observe=observe):
    outcome=self.derive(failed=None,observe=observe)
    self.assertEqual(outcome['classification'],'observation-'+observe);self.assertIsNone(outcome['section2aMeasurement']);self.assertIsNone(outcome['originalCommandsStarted'])
 def test_a_failed_intake_step_needs_a_failed_intake_receipt(self):
  with self.assertRaisesRegex(ValueError,'without a failed intake receipt'):self.derive(intake_state='eight-root-custody-verified-not-producer-complete')
 def test_a_cohort_receipt_from_another_commit_refuses(self):
  run,jobs,intake,code=receipts();code['sourceCommit']='3'*40
  with self.assertRaisesRegex(ValueError,'another commit'):a.derive(run,jobs,intake,code,'20261130.0572.1')

class CommittedRecord(unittest.TestCase):
 def setUp(self):self.r=json.loads(RECORD.read_bytes())
 def test_outcome_is_rederived_from_the_retained_steps(self):
  job=self.r['jobs'][0];derived=a.classify(job,self.r['intake'])
  self.assertEqual({k:self.r['outcome'][k] for k in derived},derived)
  self.assertEqual(self.r['outcome']['classification'],'setup-failure');self.assertEqual(self.r['outcome']['refusal'],self.r['intake']['failure'])
  observe=[s['conclusion'] for s in job['steps'] if s['name']==a.OBSERVE];self.assertEqual(observe,['skipped'])
  self.assertEqual((self.r['intake']['archiveRequests'],self.r['intake']['archiveBytes'],self.r['intake']['sourceCodeExecuted']),(0,0,False))
 def test_the_committed_refusal_is_a_public_category(self):
  self.assertEqual(self.r['outcome']['refusal'],{'category':'http-error','httpStatus':403,'reason':'rate limit exceeded'})
  self.assertEqual(self.r['jobs'][0]['runId'],self.r['run']['id']);self.assertEqual(self.r['jobs'][0]['runAttempt'],self.r['run']['attempt'])
 def test_the_record_claims_no_build_and_names_no_private_location(self):
  self.assertFalse(self.r['outcome']['sourceBuildFacetEstablished']);self.assertIn('a source build',self.r['notClaimed'])
  text=json.dumps(self.r);self.assertNotIn('/Users/',text);self.assertNotIn('checktrail-evidence',text);self.assertNotIn('ghs_',text)
  self.assertTrue(all(re.fullmatch(r'[A-Za-z0-9_.-]+',row['file']) and re.fullmatch('[0-9a-f]{64}',row['sha256']) for row in self.r['privateReceipts']))
  self.assertEqual(self.r['cohort']['sourceCommit'],self.r['run']['head'])

class Output(unittest.TestCase):
 def test_an_existing_record_is_never_replaced(self):
  with tempfile.TemporaryDirectory() as folder:
   folder=Path(folder);run,jobs,_,_=receipts();jobs['jobs'][0].update(runner_name='',steps=[])
   for name,value in [('run.json',run),('jobs.json',jobs)]:(folder/name).write_text(json.dumps(value))
   output=folder/'record.json';output.write_text('{"kept": true}\n')
   result=subprocess.run([sys.executable,'-I','-S','-B',str(HERE/'attempt_record.py'),'--run',str(folder/'run.json'),'--jobs',str(folder/'jobs.json'),'--output',str(output)],capture_output=True,text=True)
   self.assertNotEqual(result.returncode,0);self.assertIn('FileExistsError',result.stderr);self.assertEqual(output.read_text(),'{"kept": true}\n')
   output.unlink();result=subprocess.run([sys.executable,'-I','-S','-B',str(HERE/'attempt_record.py'),'--run',str(folder/'run.json'),'--jobs',str(folder/'jobs.json'),'--output',str(output)],capture_output=True,text=True)
   self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads(output.read_text())['outcome']['classification'],'no-runner')

if __name__=='__main__':unittest.main()
