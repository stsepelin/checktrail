"""Attempt records derive their outcome from step conclusions; synthetic receipts only."""
import json,re,subprocess,sys,tempfile,unittest
from pathlib import Path

HERE=Path(__file__).parent.resolve()
sys.path.insert(0,str(HERE))
import attempt_record as a

RECORD=HERE.parent.parent/'docs/measurements/binaryen132-original-producer-2026-12-07.json'
IMAGE='20261130.0572.1'

def job(failed=None,observe='skipped',runner='GitHub Actions 137',conclusion='failure'):
 names=['Set up job',*a.PREPARATION,a.OBSERVE,'Remove only the quiescent owned producer workspace']
 rows=[];state='success'
 for name in names:
  if name==failed:step='failure';state='skipped'
  elif name==a.OBSERVE:step=observe if failed is None else 'skipped'
  elif name in a.PREPARATION:step=state
  else:step='success'
  rows.append({'name':name,'conclusion':step,'started_at':'2026-12-07T08:00:00Z','completed_at':'2026-12-07T08:00:01Z'})
 return {'name':'producer','run_id':137,'run_attempt':1,'head_sha':'1'*40,'status':'completed','runner_name':runner,'labels':['macos-15'],'conclusion':conclusion,'started_at':'2026-12-07T08:00:00Z','completed_at':'2026-12-07T08:00:05Z','steps':rows}

def receipts(failed=a.PREPARATION[2],observe='skipped',failure='HTTPError: HTTP Error 429: Too Many Requests'):
 run={'id':137,'run_attempt':1,'head_sha':'1'*40,'event':'workflow_dispatch','status':'completed','conclusion':'failure','created_at':'2026-12-07T07:59:58Z','html_url':'https://github.com/stsepelin/checktrail/actions/runs/137','path':a.WORKFLOW,'repository':{'full_name':'stsepelin/checktrail'}}
 done=failed is None or a.PREPARATION.index(failed)>2
 intake={'state':a.INTAKE_DONE if done else 'incomplete','failure':None if done else failure,'actualRequestsAndBytes':{'requests':24 if done else 1,'archiveRequests':8 if done else 0,'archiveBytes':137 if done else 0},'elapsedSeconds':0.137,'sourceCodeExecuted':False}
 code={'sourceCommit':'1'*40,'installedRoot':'/private/tmp/checktrail-binaryen-controller-137-1','files':[{'path':'.github/binaryen-producer/controller.py','gitBlob':'2'*40}]}
 return run,{'jobs':[job(failed,observe)]},'binaryen132-137-1',intake,code

class Identity(unittest.TestCase):
 def test_a_run_of_another_workflow_or_repository_refuses(self):
  for change in [lambda r:r.update(path='.github/workflows/native-rust198-producer.yml'),lambda r:r['repository'].update(full_name='fork/checktrail')]:
   run,jobs,artifact,intake,code=receipts();change(run)
   with self.subTest(run=run['path']),self.assertRaisesRegex(ValueError,'Binaryen workflow'):a.derive(run,jobs,artifact,intake,code,IMAGE)
 def test_a_job_from_another_run_attempt_or_commit_refuses(self):
  for key,value in [('run_id',138),('run_attempt',2),('head_sha','3'*40)]:
   run,jobs,artifact,intake,code=receipts();jobs['jobs'][0][key]=value
   with self.subTest(key=key),self.assertRaisesRegex(ValueError,'another run, attempt or commit'):a.derive(run,jobs,artifact,intake,code,IMAGE)
 def test_receipts_from_another_attempt_refuse(self):
  run,jobs,artifact,intake,code=receipts()
  with self.assertRaisesRegex(ValueError,"this attempt's artifact"):a.derive(run,jobs,'binaryen132-137-2',intake,code,IMAGE)
  code['installedRoot']='/private/tmp/checktrail-binaryen-controller-137-2'
  with self.assertRaisesRegex(ValueError,'Cohort receipt is from another run'):a.derive(run,jobs,artifact,intake,code,IMAGE)
  run,jobs,artifact,intake,code=receipts();intake['githubRun']={'runId':137,'runAttempt':2}
  with self.assertRaisesRegex(ValueError,'stamped for another run'):a.derive(run,jobs,artifact,intake,code,IMAGE)
  intake['githubRun']={'runId':137,'runAttempt':1};self.assertEqual(a.derive(run,jobs,artifact,intake,code,IMAGE)['outcome']['classification'],'setup-failure')

class Classification(unittest.TestCase):
 def derive(self,**kw):return a.derive(*receipts(**kw),IMAGE)['outcome']
 def test_a_failed_intake_step_is_a_setup_failure_with_a_public_refusal(self):
  outcome=self.derive()
  self.assertEqual((outcome['classification'],outcome['stage'],outcome['refusal']),('setup-failure',a.PREPARATION[2],{'category':'http-error','httpStatus':429,'reason':'rate-limited'}))
  self.assertEqual((outcome['originalCommandsStarted'],outcome['section2aMeasurement'],outcome['sourceBuildFacetEstablished']),(False,False,False))
 def test_a_failed_intake_step_without_its_receipt_is_recorded_as_absent(self):
  run,jobs,artifact,_,code=receipts();record=a.derive(run,jobs,artifact,None,code,IMAGE)
  self.assertEqual((record['outcome']['refusal'],record['intake']),({'category':'receipt-absent'},None))
 def test_a_cancelled_job_without_runner_or_steps_is_no_runner(self):
  run,jobs,*_=receipts();jobs['jobs'][0].update(runner_name='',steps=[],conclusion='cancelled')
  record=a.derive(run,jobs)
  self.assertEqual((record['outcome']['classification'],record['outcome']['section2aMeasurement']),('no-runner',False))
  self.assertEqual((record['host'],record['intake'],record['cohort']),(None,None,None))
 def test_queued_or_unevidenced_jobs_are_never_classified(self):
  for label,change,message in [
   ('queued',lambda j:j.update(status='queued',conclusion=None,runner_name='',steps=[]),'not terminal'),
   ('failed-without-runner',lambda j:j.update(runner_name='',steps=[]),'confirmed non-assignment'),
   ('runner-without-steps',lambda j:j.update(steps=[]),'step evidence is missing')]:
   run,jobs,*_=receipts();change(jobs['jobs'][0])
   image=IMAGE if jobs['jobs'][0]['runner_name'] else None
   with self.subTest(label),self.assertRaisesRegex(ValueError,message):a.derive(run,jobs,None,None,None,image)
 def test_a_started_observation_is_never_classified_without_its_capture(self):
  for observe in ['success','failure','cancelled']:
   with self.subTest(observe=observe):
    outcome=self.derive(failed=None,observe=observe)
    self.assertEqual(outcome['classification'],'observation-'+observe);self.assertIsNone(outcome['section2aMeasurement'])
 def test_an_intake_receipt_must_agree_with_its_step(self):
  run,jobs,artifact,intake,code=receipts(failed=None,observe='success');intake.update(state='incomplete',failure='HTTPError: HTTP Error 429: Too Many Requests')
  with self.assertRaisesRegex(ValueError,'contradicts its step'):a.derive(run,jobs,artifact,intake,code,IMAGE)
  run,jobs,artifact,intake,code=receipts();intake.update(state=a.INTAKE_DONE,failure=None)
  with self.assertRaisesRegex(ValueError,'contradicts its step'):a.derive(run,jobs,artifact,intake,code,IMAGE)
  run,jobs,artifact,_,code=receipts(failed=None,observe='success')
  with self.assertRaisesRegex(ValueError,'successful intake step needs'):a.derive(run,jobs,artifact,None,code,IMAGE)
 def test_a_failed_control_step_needs_no_intake_receipt(self):
  run,jobs,artifact,_,code=receipts(failed=a.PREPARATION[1])
  record=a.derive(run,jobs,artifact,None,code,IMAGE)
  self.assertEqual((record['outcome']['classification'],record['outcome']['stage'],record['intake']),('setup-failure',a.PREPARATION[1],None))
  _,_,_,intake,_=receipts()
  with self.assertRaisesRegex(ValueError,'without an intake step'):a.derive(run,jobs,artifact,intake,code,IMAGE)
 def test_private_diagnostics_become_fixed_public_categories(self):
  self.assertEqual(a.refusal('HTTPError: HTTP Error 403: rate limit exceeded'),{'category':'http-error','httpStatus':403,'reason':'rate-limited'})
  self.assertEqual(a.refusal('HTTPError: HTTP Error 403: Internal account suspended'),{'category':'http-error','httpStatus':403,'reason':'other'})
  for raw in ["FileNotFoundError: [Errno 2] No such file or directory: '/Users/runner/work/_temp/x'","OSError: /private/tmp/secret"]:
   with self.subTest(raw=raw):
    public=a.refusal(raw);self.assertEqual(public['category'],'exception');self.assertNotIn('/',json.dumps(public))
  run,jobs,artifact,intake,code=receipts(failure='HTTPError: HTTP Error 403: Internal account suspended')
  self.assertNotIn('suspended',json.dumps(a.derive(run,jobs,artifact,intake,code,IMAGE)))

class CommittedRecord(unittest.TestCase):
 def setUp(self):self.r=json.loads(RECORD.read_bytes())
 def test_outcome_is_rederived_from_the_retained_steps(self):
  job=self.r['jobs'][0];derived=a.classify(job)
  self.assertEqual({k:self.r['outcome'][k] for k in derived},derived)
  self.assertEqual(self.r['outcome']['refusal'],{'category':'http-error','httpStatus':403,'reason':'rate-limited'});self.assertEqual(self.r['outcome']['refusal'],self.r['intake']['failure'])
  self.assertEqual([s['conclusion'] for s in job['steps'] if s['name']==a.OBSERVE],['skipped'])
  self.assertEqual((self.r['intake']['archiveRequests'],self.r['intake']['archiveBytes'],self.r['intake']['sourceCodeExecuted']),(0,0,False))
  self.assertEqual((job['runId'],job['runAttempt'],job['headSha']),(self.r['run']['id'],self.r['run']['attempt'],self.r['run']['head']))
 def test_the_record_claims_no_build_and_names_no_private_location(self):
  self.assertFalse(self.r['outcome']['sourceBuildFacetEstablished']);self.assertIn('a source build',self.r['notClaimed'])
  text=json.dumps(self.r);self.assertNotIn('/Users/',text);self.assertNotIn('checktrail-evidence',text);self.assertNotIn('ghs_',text)
  self.assertTrue(all(re.fullmatch(r'[A-Za-z0-9_.-]+',row['file']) and re.fullmatch('[0-9a-f]{64}',row['sha256']) for row in self.r['privateReceipts']))
  self.assertEqual((self.r['cohort']['sourceCommit'],self.r['run']['workflow']),(self.r['run']['head'],a.WORKFLOW))

class Output(unittest.TestCase):
 def test_an_existing_record_is_never_replaced(self):
  with tempfile.TemporaryDirectory() as folder:
   folder=Path(folder);run,jobs,*_=receipts();jobs['jobs'][0].update(runner_name='',steps=[],conclusion='cancelled')
   for name,value in [('run.json',run),('jobs.json',jobs)]:(folder/name).write_text(json.dumps(value))
   command=[sys.executable,'-I','-S','-B',str(HERE/'attempt_record.py'),'--run',str(folder/'run.json'),'--jobs',str(folder/'jobs.json'),'--output',str(folder/'record.json')]
   (folder/'record.json').write_text('{"kept": true}\n')
   result=subprocess.run(command,capture_output=True,text=True)
   self.assertNotEqual(result.returncode,0);self.assertIn('FileExistsError',result.stderr);self.assertEqual((folder/'record.json').read_text(),'{"kept": true}\n')
   (folder/'record.json').unlink();result=subprocess.run(command,capture_output=True,text=True)
   self.assertEqual(result.returncode,0,result.stderr);self.assertEqual(json.loads((folder/'record.json').read_text())['outcome']['classification'],'no-runner')

if __name__=='__main__':unittest.main()
