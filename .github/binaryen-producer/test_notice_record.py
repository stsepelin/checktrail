"""Synthetic capsules plus the committed public record. No network or source runs."""
import copy,json,sys,tempfile,unittest
from pathlib import Path

HERE=Path(__file__).parent.resolve()
sys.path.insert(0,str(HERE))
import capsule as c
import notice_record as r
from test_controller import archive,fixture

REPOSITORY=HERE.parent.parent

class NoticeRecordTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='checktrail-binaryen-notices-');self.root=Path(self.temp.name).resolve()
  # One Gitlink root carries a second named file with its own bytes.
  m,o,e=fixture({4:[('third_party/COPYING',b'Synthetic second notice 137\n')]})
  copying=next(f for f in m['roots'][4]['files'] if f['path']=='third_party/COPYING')
  m['roots'][4]['notices'].append({'path':copying['path'],'body':copying['body']})
  self.m,self.o,self.e=m,o,e
  existing=self.root/'docs/measurements/existing';existing.mkdir(parents=True);(existing/'kept-LICENSE.txt').write_bytes(b'Original synthetic notice\n')
 def tearDown(self):self.temp.cleanup()
 def capsule(self,m=None):
  body=archive(m or self.m,self.o);path=self.root/('capsule-'+c.sha(body)[:12]+'.tar.gz');path.write_bytes(body);return path,c.sha(body),len(body)
 def generate(self,existing=('docs/measurements/existing',)):
  return r.generate(*self.capsule(),self.root,list(existing),self.e)
 def verify(self,m=None):
  return r.verify(*self.capsule(m),self.root,expected_roots=self.e)

 def test_generated_record_cites_existing_bodies_writes_the_rest_and_verifies(self):
  record=self.generate()
  self.assertEqual([x['id'] for x in record['roots']],[x[0] for x in self.e])
  files=[n['file'] for row in record['roots'] for n in row['notices']]
  self.assertEqual(files.count('docs/measurements/existing/kept-LICENSE.txt'),8)
  self.assertEqual(sorted(p.name for p in (self.root/r.FOLDER).iterdir()),['notices.v1.json','source4-third_party-COPYING.txt'])
  self.assertEqual((self.root/r.FOLDER/'source4-third_party-COPYING.txt').read_bytes(),b'Synthetic second notice 137\n')
  self.assertFalse((self.root/r.FOLDER).with_name('.'+r.FOLDER.rsplit('/',1)[1]+'.next').exists())
  result=self.verify();self.assertEqual((result['roots'],result['notices']),(8,9));self.assertTrue(result['boundToCommittedRecord'])
 def test_without_existing_bodies_every_notice_is_retained_beside_the_record(self):
  record=self.generate(existing=())
  self.assertEqual(len({n['file'] for row in record['roots'] for n in row['notices']}),9)
  self.assertEqual(len(list((self.root/r.FOLDER).iterdir())),10);self.assertEqual(self.verify()['notices'],9)
 def test_capsule_notice_order_is_not_part_of_the_binding(self):
  self.generate();reordered=copy.deepcopy(self.m);reordered['roots'][4]['notices'].reverse()
  self.assertEqual(self.verify(reordered)['notices'],9)
 def test_capsule_notice_lists_must_equal_the_named_files(self):
  omitted=copy.deepcopy(self.m);omitted['roots'][4]['notices'].pop()
  unnamed=copy.deepcopy(self.m);unnamed['roots'][2]['notices'].append({'path':'bin/control','body':unnamed['roots'][2]['files'][1]['body']})
  for label,changed in [('omitted',omitted),('unnamed',unnamed)]:
   with self.subTest(label),self.assertRaisesRegex(ValueError,'Notice inventory differs'):r.generate(*self.capsule(changed),self.root,[],self.e)
  self.assertFalse((self.root/r.FOLDER).exists())
 def test_a_record_missing_or_adding_a_notice_refuses(self):
  self.generate();path=self.root/r.RECORD;original=json.loads(path.read_text())
  missing=copy.deepcopy(original);missing['roots'][4]['notices'].pop()
  extra=copy.deepcopy(original);extra['roots'][2]['notices'].append(copy.deepcopy(extra['roots'][2]['notices'][0]))
  for label,value in [('missing',missing),('extra',extra)]:
   path.write_text(json.dumps(value))
   with self.subTest(label),self.assertRaisesRegex(ValueError,'differ from the committed public record'):self.verify()
 def test_a_changed_retained_body_or_record_scope_refuses(self):
  self.generate();body=self.root/r.FOLDER/'source4-third_party-COPYING.txt';body.write_bytes(b'Synthetic second notice 138\n')
  with self.assertRaisesRegex(ValueError,'Retained notice body differs'):self.verify()
  body.write_bytes(b'Synthetic second notice 137\n');self.verify()
  path=self.root/r.RECORD;original=json.loads(path.read_text())
  for label,change,message in [
   ('closure',lambda v:v.update(fullOriginalNoticeClosure=True),'overstates'),
   ('selection',lambda v:v.update(selectionSHA256='0'*64),'selection differs'),
   ('escape',lambda v:v['roots'][4]['notices'][1].update(file='docs/measurements/../../outside.txt'),'Unsafe notice body path'),
   ('blob',lambda v:v['roots'][4]['notices'][1].update(gitBlob='0'*40),'Retained notice body differs'),
   ('extra-field',lambda v:v['roots'][0]['notices'][0].update(scope='synthetic'),'Unexpected notice fields')]:
   value=copy.deepcopy(original);change(value);path.write_text(json.dumps(value))
   with self.subTest(label),self.assertRaisesRegex(ValueError,message):self.verify()
 def test_a_linked_notice_body_or_record_refuses_even_with_identical_bytes(self):
  self.generate();body=self.root/r.FOLDER/'source4-third_party-COPYING.txt'
  outside=self.root.parent/(self.root.name+'-outside-COPYING.txt');outside.write_bytes(body.read_bytes())
  try:
   body.unlink();body.symlink_to(outside)
   with self.assertRaisesRegex(ValueError,'Physical absolute file required'):self.verify()
   body.unlink();body.write_bytes(outside.read_bytes());self.verify()
   record=self.root/r.RECORD;moved=self.root.parent/(self.root.name+'-outside-record.json');record.rename(moved);record.symlink_to(moved)
   with self.assertRaisesRegex(ValueError,'Physical absolute file required'):self.verify()
  finally:
   outside.unlink();(self.root.parent/(self.root.name+'-outside-record.json')).unlink(missing_ok=True)
 def test_generation_refuses_an_existing_record_folder(self):
  self.generate()
  with self.assertRaisesRegex(ValueError,'Fresh notice record folder'):self.generate()

class CommittedRecordTests(unittest.TestCase):
 def test_committed_record_covers_every_selected_root_with_retained_bodies(self):
  value=r.load_record(REPOSITORY)
  self.assertEqual([(x['id'],x['mountPath'],x['repository'],x['commit']) for x in value['roots']],c.ROOTS)
  counts={x['id']:len(x['notices']) for x in value['roots']}
  self.assertEqual(counts,{'binaryen132-main':5,'direct-gitlink-1':1,'direct-gitlink-2':2,'direct-gitlink-3':2,'direct-gitlink-4':1,'direct-gitlink-5':1,'direct-gitlink-6':1,'simde-munit':1})
  cited=sorted(n['file'] for n in value['roots'][0]['notices'] if 'artifact-identities-2026-10-21' in n['file'])
  self.assertEqual(len(cited),4,'the four previously retained Binaryen notices are cited, not copied')
  self.assertEqual(value['selectionSHA256'],c.sha((HERE/'selection.json').read_bytes()))

if __name__=='__main__':unittest.main()
