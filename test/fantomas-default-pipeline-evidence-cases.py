"""Refusal and near-miss cases for the A10 default-pipeline evidence record and its readers.

Arguments: the producer-qualification directory, the committed record, the repository root.
"""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

DIRECTORY, RECORD, ROOT = (Path(value) for value in sys.argv[1:4])
del sys.argv[1:4]
_spec = importlib.util.spec_from_file_location('evidence', DIRECTORY / 'fantomas-default-pipeline-evidence.py')
evidence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evidence)
BASE = json.loads(RECORD.read_text())


class Record(unittest.TestCase):
    def refuses(self, change, message):
        record = copy.deepcopy(BASE)
        change(record)
        with self.assertRaisesRegex(evidence.Refusal, message):
            evidence.check_record(record)

    def phase(self, record, name):
        return [row for row in record['derived']['phases'] if row['name'] == name][0]

    def test_the_committed_record_holds_and_is_a_source_build(self):
        summary = evidence.check_record(BASE)
        self.assertEqual(summary['classification'], 'source-built')
        self.assertEqual(summary['testsPassed'], 4198)
        self.assertFalse(summary['a10Closed'])

    def test_near_miss_reordered_keys_and_an_extra_runner_detail_hold(self):
        record = json.loads(json.dumps(BASE, sort_keys=False))
        record['derived']['host'] = dict(reversed(list(record['derived']['host'].items())))
        evidence.check_record(record)

    def test_overclaims_are_refused(self):
        for key in evidence.CLAIMS:
            with self.subTest(key):
                self.refuses(lambda r, key=key: r['claims'].__setitem__(key, True), 'non-claims')

    def test_a_classification_the_outcomes_do_not_support_is_refused(self):
        self.refuses(lambda r: r['derived'].__setitem__('classification', 'measured-exhaustion'), 'Classification disagrees')
        self.refuses(lambda r: self.phase(r, 'default-pipeline').__setitem__('exitCode', 1), 'Classification disagrees')
        self.refuses(lambda r: self.phase(r, 'init').__setitem__('timedOut', True), 'Classification disagrees')
        self.refuses(lambda r: r['derived']['window'].__setitem__('runStepSeconds', 13861), 'Classification disagrees')

    def test_a_job_clock_or_identity_that_disagrees_is_refused(self):
        self.refuses(lambda r: r['derived']['job'].__setitem__('seconds', 5540), 'duration')
        self.refuses(lambda r: r.__setitem__('job', 1), 'derived job')
        self.refuses(lambda r: r.__setitem__('terminalState', 'in_progress'), 'derived job')

    def test_stage_and_test_claims_must_agree_with_their_rows(self):
        self.refuses(lambda r: r['derived']['defaultPipeline']['stages'].pop(), 'Stage completion claim')
        self.refuses(lambda r: r['derived']['tests'].__setitem__('passed', 4199), 'Test total')
        self.refuses(lambda r: r['derived']['tests']['assemblies'][0].__setitem__('total', 217), 'does not add up')

    def test_package_and_replay_claims_must_agree_with_their_counts(self):
        self.refuses(lambda r: r['derived']['packages']['comparison'].__setitem__('substantiveAllIdentical', True), 'flags disagree')
        self.refuses(lambda r: r['derived']['packages']['differingMembers'].pop(), 'Differing members')
        self.refuses(lambda r: r['derived']['initDownloads'].__setitem__('replayedFromUpstream', 92), 'every file')
        self.refuses(lambda r: r['derived']['notices'].__setitem__('checkoutLicense', None), 'Notice equality claim')


class Readers(unittest.TestCase):
    LOG = ('\x1b[38;5;244m── STAGE #0 \x1b[0mRestoreTools finished. 6607ms. ──\n'
           '── STAGE #1 Clean finished. 3ms. ──\nPIPELINE \x1b[1mBuild\x1b[0m is finished in 6612 ms\n')

    def test_stages_and_finish_line_are_read_through_colour(self):
        value = evidence.pipeline_stages(self.LOG, 'Build')
        self.assertEqual([row['name'] for row in value['stages']], ['RestoreTools', 'Clean'])
        self.assertEqual(value['pipelineFinishedMilliseconds'], 6612)

    def test_a_log_without_its_finish_line_is_not_complete(self):
        value = evidence.pipeline_stages(self.LOG.rsplit('PIPELINE', 1)[0], 'Build')
        self.assertIsNone(value['pipelineFinishedMilliseconds'])

    def test_a_finish_line_of_another_pipeline_or_twice_is_refused(self):
        with self.assertRaisesRegex(evidence.Refusal, 'pipeline finish'):
            evidence.pipeline_stages(self.LOG, 'Release')
        with self.assertRaisesRegex(evidence.Refusal, 'pipeline finish'):
            evidence.pipeline_stages(self.LOG + 'PIPELINE Build is finished in 1 ms\n', 'Build')

    def test_signature_results_count_only_reported_verifications(self):
        text = ("Verifying fantomas.8.0.7\nSignature type: Repository\nSuccessfully verified package 'fantomas.8.0.7'.\n"
                "Verifying FSharp.Core.10.1.203\nSignature type: Author\nSignature type: Repository\n")
        value = evidence.signature_results(text)
        self.assertEqual(value['fantomas.8.0.7'], {'signatureTypes': ['Repository'], 'verified': True})
        self.assertEqual(value['FSharp.Core.10.1.203'], {'signatureTypes': ['Author', 'Repository'], 'verified': False})
        with self.assertRaisesRegex(evidence.Refusal, 'not being verified'):
            evidence.signature_results("Successfully verified package 'other.1.0.0'.\n")

    def test_update_file_raw_matches_the_fsharp_script(self):
        raw = '﻿namespace FSharp.Build.Tasks\nopen FSharp.Compiler.Text\r\n[<TailCall>] let f x = x\nFSharp.Compiler and [<TailCall>]'.encode()
        self.assertEqual(evidence.update_file_raw(raw),
                         b'namespace Fantomas.FCS.Build.Tasks\r\nopen Fantomas.FCS.Text\r\n'
                         b'[<Microsoft.FSharp.Core.TailCall>] let f x = x\r\nFantomas.FCS and [<TailCall>]\r\n')

    def test_near_miss_an_untouched_line_keeps_its_bytes_and_gains_crlf(self):
        self.assertEqual(evidence.update_file_raw(b'let x = 137.75\n'), b'let x = 137.75\r\n')
        self.assertNotEqual(evidence.update_file_raw(b'let x = 137.75\n'), b'let x = 137.75\n')


class Classification(unittest.TestCase):
    JOB = {'conclusion': 'success', 'seconds': 554}

    def phases(self, **change):
        rows = [{'name': 'init', 'kind': 'original', 'ran': True, 'observed': True, 'exitCode': 0, 'timedOut': False},
                {'name': 'default-pipeline', 'kind': 'original', 'ran': True, 'observed': True, 'exitCode': 0, 'timedOut': False}]
        rows[1].update(change)
        return rows

    def test_a_completed_original_inside_the_window_is_a_source_build(self):
        self.assertEqual(evidence.classify(self.JOB, self.phases(), 13860, 314, 300, False), 'source-built')

    def test_a_window_stop_is_measured_exhaustion(self):
        self.assertEqual(evidence.classify(self.JOB, self.phases(timedOut=True), 13860, 13860, 300, True), 'measured-exhaustion')

    def test_everything_else_is_a_defect_never_a_build(self):
        for job, phases, step in ((self.JOB, self.phases(exitCode=1), 314), (self.JOB, self.phases(observed=False), 314),
                                  (self.JOB, self.phases(ran=False), 314), (dict(self.JOB, seconds=18001), self.phases(), 314),
                                  (dict(self.JOB, conclusion='failure'), self.phases(), 314), (self.JOB, self.phases(), 13861)):
            self.assertEqual(evidence.classify(job, phases, 13860, step, 300, False), 'defect')


class Repository(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for name in evidence.CONTROLLER_FILES:
            target = self.root / evidence.CONTROLLER_DIR / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / evidence.CONTROLLER_DIR / name, target)

    def tearDown(self):
        self.temporary.cleanup()

    def test_the_scratch_copy_holds(self):
        self.assertEqual(evidence.cross_check(BASE, self.root), {'carrierBound': True})

    def test_a_carrier_changed_since_the_run_is_refused(self):
        path = self.root / evidence.CONTROLLER_DIR / 'controller.py'
        before = path.read_bytes()
        path.write_bytes(before + b'\n')
        self.assertNotEqual(path.read_bytes(), before)
        with self.assertRaisesRegex(evidence.Refusal, 'changed since the run'):
            evidence.cross_check(BASE, self.root)

    def test_a_record_of_another_published_package_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['packages']['comparison']['publishedFile']['sha256'] = '7' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'another published package'):
            evidence.cross_check(record, self.root)


if __name__ == '__main__':
    unittest.main()
