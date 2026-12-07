"""Attempt records derive their outcome from step conclusions; synthetic receipts only."""
import copy,json,re,sys,unittest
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
 return {'name':'producer','runner_name':runner,'labels':['macos-15'],'conclusion':'failure','started_at':'2026-12-07T08:00:00Z','completed_at':'2026-12-07T08:00:05Z','steps':rows}

def receipts(failed=a.PREPARATION[2],observe='skipped',runner='GitHub Actions 137',intake_state='incomplete'):
 run={'databaseId':137,'url':'https://github.com/stsepelin/checktrail/actions/runs/137','attempt':1,'headSha':'1'*40,'event':'workflow_dispatch','conclusion':'failure','createdAt':'2026-12-07T07:59:58Z'}
 intake={'state':intake_state,'failure':'HTTPError: synthetic 403' if intake_state=='incomplete' else None,'actualRequestsAndBytes':{'requests':1,'archiveRequests':0,'archiveBytes':0},'elapsedSeconds':0.137,'sourceCodeExecuted':False}
 code={'sourceCommit':'1'*40,'files':[{'path':'.github/binaryen-producer/controller.py','gitBlob':'2'*40}]}
 return run,{'jobs':[job(failed,observe,runner)]},intake,code

class Classification(unittest.TestCase):
 def derive(self,**kw):return a.derive(*receipts(**kw),'20261130.0572.1')['outcome']
 def test_a_failed_preparation_step_is_a_setup_failure_with_its_receipt_refusal(self):
  outcome=self.derive()
  self.assertEqual((outcome['classification'],outcome['stage'],outcome['refusal']),('setup-failure',a.PREPARATION[2],'HTTPError: synthetic 403'))
  self.assertEqual((outcome['originalCommandsStarted'],outcome['section2aMeasurement'],outcome['sourceBuildFacetEstablished']),(False,False,False))
 def test_a_job_without_a_runner_is_not_a_measurement(self):
  run,jobs,intake,code=receipts();jobs['jobs'][0].update(runner_name='',steps=[])
  outcome=a.derive(run,jobs,intake,code,'20261130.0572.1')['outcome']
  self.assertEqual((outcome['classification'],outcome['section2aMeasurement']),('no-runner',False))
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
 def test_the_record_claims_no_build_and_names_no_private_location(self):
  self.assertFalse(self.r['outcome']['sourceBuildFacetEstablished']);self.assertIn('a source build',self.r['notClaimed'])
  text=json.dumps(self.r);self.assertNotIn('/Users/',text);self.assertNotIn('checktrail-evidence',text);self.assertNotIn('ghs_',text)
  self.assertTrue(all(re.fullmatch(r'[A-Za-z0-9_.-]+',row['file']) and re.fullmatch('[0-9a-f]{64}',row['sha256']) for row in self.r['privateReceipts']))
  self.assertEqual(self.r['cohort']['sourceCommit'],self.r['run']['head'])

if __name__=='__main__':unittest.main()
