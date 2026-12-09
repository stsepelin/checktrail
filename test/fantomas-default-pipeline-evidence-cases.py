"""Refusal and near-miss cases for the A10 default-pipeline evidence record and its readers.

Arguments: the producer-qualification directory, the committed record, the repository root.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
import zipfile

DIRECTORY, RECORD, ROOT = (Path(value) for value in sys.argv[1:4])
del sys.argv[1:4]
_spec = importlib.util.spec_from_file_location('evidence', DIRECTORY / 'fantomas-default-pipeline-evidence.py')
evidence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evidence)
BASE = json.loads(RECORD.read_text())


def set_clocks(derived, step_seconds, job_seconds=None):
    """Keep the other job steps and their overhead as observed."""
    job = derived['job']
    run_step = next(row for row in job['steps'] if row['step'] == evidence.STEPS['run'])
    if job_seconds is None:
        job_seconds = job['seconds'] - run_step['seconds'] + step_seconds
    run_step['seconds'] = derived['window']['runStepSeconds'] = step_seconds
    job['seconds'] = job_seconds
    job['completedAt'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(evidence.epoch(job['startedAt']) + job_seconds))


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
        self.refuses(lambda r: r['derived']['window'].__setitem__('runStepSeconds', 13860), 'run step')

    def test_a_job_clock_or_identity_that_disagrees_is_refused(self):
        self.refuses(lambda r: r['derived']['job'].__setitem__('seconds', 5540), 'duration')
        self.refuses(lambda r: r.__setitem__('job', 1), 'derived job')
        self.refuses(lambda r: r.__setitem__('terminalState', 'in_progress'), 'derived job')

    def test_stage_and_test_claims_must_agree_with_their_rows(self):
        self.refuses(lambda r: r['derived']['defaultPipeline']['stages'].pop(), 'Stage completion claim')
        self.refuses(lambda r: r['derived']['tests'].__setitem__('passed', 4199), 'Test total')
        self.refuses(lambda r: r['derived']['tests']['assemblies'][0].__setitem__('total', 217), 'does not add up')

    def test_missing_originals_and_unsupported_exhaustion_are_refused(self):
        self.refuses(lambda r: r['derived']['phases'].pop(0), 'Record phases differ')
        self.refuses(lambda r: r['derived']['window'].__setitem__('originalCommandExhausted', True), 'Exhaustion claim')
        self.refuses(lambda r: r['derived']['initStages'].__setitem__('completed', False), 'Init completion claim')
        self.refuses(lambda r: r['derived']['initStages'].__setitem__('pipelineFinishedMilliseconds', None), 'Init completion claim')

    def test_near_miss_a_run_step_past_the_command_window_but_inside_its_limit_holds(self):
        record = copy.deepcopy(BASE)
        set_clocks(record['derived'], 13920)
        self.assertEqual(evidence.check_record(record)['classification'], 'source-built')

    def test_a_missing_or_ambiguous_run_step_cannot_supply_a_duration(self):
        for how in ('missing', 'duplicate'):
            def change(record):
                steps = record['derived']['job']['steps']
                run = next(row for row in steps if row['step'] == evidence.STEPS['run'])
                if how == 'missing':
                    steps.remove(run)
                else:
                    steps.append(run.copy())
            with self.subTest(how):
                self.refuses(change, 'unique step')

    def test_phase_and_job_measurements_must_support_the_window(self):
        self.refuses(lambda r: set_clocks(r['derived'], 13860, 554), 'job clock')
        self.refuses(lambda r: set_clocks(r['derived'], 30), 'Phase durations')
        self.refuses(lambda r: r['derived']['window'].__setitem__('originalCommandSeconds', 13860), 'Original command duration')

    def test_completed_record_needs_required_evidence_and_owned_cleanup(self):
        for missing in (['package-signatures'], None):
            with self.subTest(missing=missing):
                self.refuses(lambda r: r['derived']['capture'].update(requiredEvidenceMissing=missing), 'Retained-evidence claim')
        for name in ('init', 'default-pipeline', 'package-signatures'):
            for field in ('ownedCleanupComplete', 'observed'):
                with self.subTest(name=name, field=field):
                    self.refuses(lambda r: self.phase(r, name).update({field: False}), 'Classification disagrees')
        self.refuses(lambda r: self.phase(r, 'package-signatures').update(ran=False, reason='input-absent'),
                     'Classification disagrees')

    def test_retained_evidence_attribution_and_identity_are_rechecked(self):
        self.refuses(lambda r: r['derived']['capture'].__setitem__('captureErrors', ['compileOutputs']), 'Retained-evidence claim')
        self.refuses(lambda r: r['derived'].__setitem__('compileOutputs', 0), 'Retained-evidence claim')
        self.refuses(lambda r: r['derived']['packages'].__setitem__('createdBy', {'default-pipeline': [], 'separate-pack': []}),
                     'attribution differs')
        self.refuses(lambda r: r['derived']['packages']['createdBy'].__setitem__('separate-pack', ['fantomas.8.0.7.nupkg']),
                     'did not run')
        self.refuses(lambda r: r['derived']['packages']['comparison']['builtFile'].__setitem__('bytes', 1), 'not the retained one')
        self.refuses(lambda r: r.__setitem__('run', 47783297743), 'run identity')
        self.refuses(lambda r: r.__setitem__('attempt', 2), 'run identity')
        self.refuses(lambda r: r.__setitem__('head', 'HEAD'), 'not a commit id')
        self.refuses(lambda r: r['derived']['initDownloads'].__setitem__('fcsCommit', '0' * 40), 'another FCS source')

    def test_one_mismatching_document_unmatches_its_project(self):
        def change(r):
            row = [d for d in r['derived']['generatedDocuments']['documents'] if d['project'] == 'Fantomas.Core'][0]
            row['sha256'] = '8' * 64
            row['matchesProjection'] = False
        self.refuses(change, 'Matched projects differ')

    def test_document_claims_are_recomputed_from_their_rows(self):
        self.refuses(lambda r: r['derived']['generatedDocuments'].__setitem__('documents', []), 'Matched projects differ')
        self.refuses(lambda r: r['derived']['generatedDocuments']['documents'][0].__setitem__('sha256', '8' * 64), 'Document match claim')

    def test_package_and_replay_claims_must_agree_with_their_counts(self):
        self.refuses(lambda r: r['derived']['packages']['comparison'].__setitem__('substantiveAllIdentical', True), 'flags disagree')
        self.refuses(lambda r: r['derived']['packages']['differingMembers'].pop(), 'Differing members')
        self.refuses(lambda r: r['derived']['initDownloads'].__setitem__('replayedFromUpstream', 92), 'every captured file')
        self.refuses(lambda r: r['derived']['initDownloads'].__setitem__('capturedMembers', 90), 'every captured file')
        self.refuses(lambda r: r['derived']['notices'].__setitem__('checkoutLicense', None), 'Notice equality claim')
        self.refuses(lambda r: r['derived']['tests'].__setitem__('failed', 1), 'Test totals differ')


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

    def test_terminal_logger_totals_are_kept_and_reconciled(self):
        summary = {'total': 14, 'failed': 1, 'succeeded': 12, 'skipped': 1}
        self.assertEqual(evidence.test_totals({'assemblies': [], 'summaries': [summary]}),
                         {'format': 'terminal-logger', 'passed': 12, 'failed': 1, 'skipped': 1})
        row = {'passed': 12, 'failed': 1, 'skipped': 1, 'total': 14}
        self.assertEqual(evidence.test_totals({'assemblies': [row], 'summaries': [summary]})['format'], 'assemblies')
        with self.assertRaisesRegex(evidence.Refusal, 'disagrees'):
            evidence.test_totals({'assemblies': [dict(row, failed=0, passed=13)], 'summaries': [summary]})
        self.assertEqual(evidence.test_totals({'assemblies': [], 'summaries': []})['format'], None)

    def test_update_file_raw_matches_the_fsharp_script(self):
        raw = '﻿namespace FSharp.Build.Tasks\nopen FSharp.Compiler.Text\r\n[<TailCall>] let f x = x\nFSharp.Compiler and [<TailCall>]'.encode()
        self.assertEqual(evidence.update_file_raw(raw),
                         b'namespace Fantomas.FCS.Build.Tasks\r\nopen Fantomas.FCS.Text\r\n'
                         b'[<Microsoft.FSharp.Core.TailCall>] let f x = x\r\nFantomas.FCS and [<TailCall>]\r\n')

    def test_near_miss_an_untouched_line_keeps_its_bytes_and_gains_crlf(self):
        self.assertEqual(evidence.update_file_raw(b'let x = 137.75\n'), b'let x = 137.75\r\n')
        self.assertNotEqual(evidence.update_file_raw(b'let x = 137.75\n'), b'let x = 137.75\n')


class Classification(unittest.TestCase):
    def completed(self, step_seconds=314, job_seconds=None):
        d = copy.deepcopy(BASE['derived'])
        set_clocks(d, step_seconds, job_seconds)
        return d

    def stopped(self, step_seconds, job_seconds=None):
        d = self.completed(step_seconds, job_seconds)
        window = d['window']
        init, pipeline, *remaining = d['phases']
        command_seconds = min(step_seconds, window['seconds'])
        pipeline.update(timedOut=True, stoppedAtWindowEnd=True, exitCode=1, elapsedSeconds=command_seconds - init['elapsedSeconds'])
        for row in remaining:
            row.update(ran=False, reason='window-exhausted', observed=None, ownedCleanupComplete=None,
                       exitCode=None, timedOut=None, stoppedAtWindowEnd=None, elapsedSeconds=None)
        window.update(originalCommandSeconds=command_seconds, originalCommandExhausted=True)
        d['buildEvidenceRetained'] = False
        return d

    def test_source_build_with_teardown_at_the_step_and_job_limits(self):
        for step, job, expected in ((13860, 15000, 'source-built'), (14100, 18000, 'source-built'),
                                    (14101, 18000, 'defect'), (14100, 18001, 'defect')):
            with self.subTest(step=step, job=job):
                self.assertEqual(evidence.classify(self.completed(step, job)), expected)

    def test_exhaustion_at_the_slack_step_and_job_limits(self):
        for step, job, expected in ((13854, 15000, 'defect'), (13855, 15000, 'measured-exhaustion'),
                                    (13860, 15000, 'measured-exhaustion'), (14100, 18000, 'measured-exhaustion'),
                                    (14101, 18000, 'defect'), (14100, 18001, 'defect')):
            with self.subTest(step=step, job=job):
                self.assertEqual(evidence.classify(self.stopped(step, job)), expected)

    def test_a_short_step_and_job_do_not_confirm_a_claimed_cutoff(self):
        d = self.stopped(314, 554)
        self.assertEqual(evidence.classify(d), 'defect')
        d['window']['runStepSeconds'] = 13860
        with self.assertRaisesRegex(evidence.Refusal, 'run step'):
            evidence.classify(d)

    def test_cutoff_needs_confirmed_cleanup_and_no_missing_required_evidence(self):
        for name in ('init', 'default-pipeline'):
            d = self.stopped(13860)
            next(row for row in d['phases'] if row['name'] == name)['ownedCleanupComplete'] = False
            self.assertEqual(evidence.classify(d), 'defect')
        d = self.stopped(13860)
        d['capture']['requiredEvidenceMissing'] = ['init']
        self.assertEqual(evidence.classify(d), 'defect')

    def test_a_stop_requires_the_exhaustion_claim(self):
        d = self.stopped(13860)
        d['window']['originalCommandExhausted'] = False
        with self.assertRaisesRegex(evidence.Refusal, 'Exhaustion claim'):
            evidence.classify(d)

    def test_an_observed_fallback_still_needs_cleanup(self):
        d = self.completed()
        pack = d['phases'][2]
        pack.update(ran=True, reason=None, observed=True, ownedCleanupComplete=True, exitCode=0, timedOut=False, elapsedSeconds=0.1)
        self.assertEqual(evidence.classify(d), 'source-built')
        pack['ownedCleanupComplete'] = False
        self.assertEqual(evidence.classify(d), 'defect')

    def test_no_later_phase_can_run_after_a_confirmed_stop(self):
        d = self.stopped(13860)
        d['phases'][-1] = self.completed()['phases'][-1]
        self.assertEqual(evidence.classify(d), 'defect')

    def test_failed_or_unobserved_runs_and_unretained_builds_are_defects(self):
        for edit in (lambda d: d.update(runComplete=False), lambda d: d.update(buildEvidenceRetained=False),
                     lambda d: d['phases'][1].update(exitCode=1), lambda d: d['phases'][0].update(observed=False),
                     lambda d: d['job'].update(conclusion='failure'),
                     lambda d: next(s for s in d['job']['steps'] if s['step'] == evidence.STEPS['cleanup']).update(conclusion='failure')):
            d = self.completed()
            edit(d)
            self.assertEqual(evidence.classify(d), 'defect')


class RepositoryHead(unittest.TestCase):
    """Needs the run's head commit in this clone; shallow clones run RepositoryLicense only."""

    def test_the_record_binds_to_the_carrier_at_its_head(self):
        self.assertEqual(evidence.cross_check(BASE, ROOT), {'carrierBound': True})

    def test_a_carrier_hash_other_than_the_heads_is_refused(self):
        record = copy.deepcopy(BASE)
        record['carrier']['controller.py']['sha256'] = '6' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'differs from the recorded head'):
            evidence.cross_check(record, ROOT)


    def test_a_restored_fsharp_core_other_than_the_selected_package_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['fsharpCoreRestored']['sha256'] = '5' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'Restored FSharp.Core'):
            evidence.cross_check(record, ROOT)

    def test_a_record_of_another_published_package_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['packages']['comparison']['publishedFile']['sha256'] = '7' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'another published package'):
            evidence.cross_check(record, ROOT)

class RepositoryLicense(unittest.TestCase):
    def test_a_head_missing_from_the_clone_is_not_bound(self):
        record = copy.deepcopy(BASE)
        record['head'] = '0' * 40
        self.assertEqual(evidence.cross_check(record, ROOT), {'carrierBound': False, 'reason': 'head-not-in-clone'})

    def test_a_license_claim_the_retained_license_does_not_support_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['notices']['checkoutLicense']['sha256'] = '9' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'retained license'):
            evidence.cross_check(record, ROOT)


class Derive(unittest.TestCase):
    """derive over synthetic captures that the carrier's own capture() writes."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source, self.work = self.root / 'source', self.root / 'work'
        (self.work / 'logs').mkdir(parents=True)
        self.source.mkdir()
        self.controller = evidence.load_controller(ROOT)
        self.profile_path = ROOT / evidence.PROFILE_PATH
        self.profile = json.loads(self.profile_path.read_text())

    def tearDown(self):
        self.temporary.cleanup()

    def phase(self, name, kind, log=None, **fields):
        row = {'name': name, 'kind': kind, 'origin': 'synthetic', 'ran': log is not None, 'reason': None if log is not None else 'window-exhausted'}
        if log is not None:
            path = self.work / 'logs' / (name + '.log')
            path.write_text(log)
            row.update({'exitCode': 0, 'timedOut': False, 'stoppedAtWindowEnd': False, 'observed': True, 'ownedCleanupComplete': True,
                        'elapsedSeconds': 1.5, 'lingeringCount': 0, 'lingeringAtExit': [],
                        'log': {'file': path.name, **self.controller.file_identity(path)}})
            if kind != 'observation':
                snapshot = self.work / 'snapshots' / (name + '.json')
                snapshot.parent.mkdir(exist_ok=True)
                snapshot.write_text(json.dumps(self.controller.output_snapshot(self.source, self.profile['limits'])))
                row['outputsAfter'] = {'file': 'snapshots/' + snapshot.name, **self.controller.file_identity(snapshot)}
        row.update(fields)
        return row

    def build(self, phases, exhausted=False, run_seconds=59, write_run=True):
        sdk = self.profile['sdk']
        prepared = {'profileSha256': evidence.sha256(self.profile_path.read_bytes()), 'source': str(self.source),
                    'checkout': {'commit': self.profile['fantomas']['commit'], 'tree': self.profile['fantomas']['tree'],
                                 'trackedFiles': 6263, 'clean': True, 'coreAutocrlf': ['true']},
                    'sdk': {'sha256': sdk['sha256'], 'listedSdks': [sdk['version']], 'resolvedInSource': sdk['version']},
                    'listedRuntimes': ['Microsoft.NETCore.App 10.0.15'], 'imageRuntimes': [{'directory': 'shared/x/10.0.15'}]}
        (self.work / 'prepare.json').write_text(json.dumps(prepared))
        window = self.controller.budget_plan(self.profile)['originalWindowSeconds']
        run = {'phases': phases, 'complete': True, 'phasesAccountedFor': True, 'windowSeconds': window,
               'originalCommandExhausted': exhausted, 'requiredEvidenceMissing': []}
        if write_run:
            (self.work / 'run.json').write_text(json.dumps(run))
        environment = {'GITHUB_RUN_ID': '137', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40, 'ImageOS': 'win25',
                       'ImageVersion': '1', 'GITHUB_REPOSITORY': 'synthetic/synthetic', 'GITHUB_WORKFLOW_REF': 'w'}
        saved = {key: os.environ.get(key) for key in environment}
        os.environ.update(environment)
        try:
            arguments = type('A', (), {'profile': str(self.profile_path), 'source': str(self.source), 'work': str(self.work),
                                       'out': str(self.root / 'capture')})
            self.controller.capture(arguments)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        started = evidence.epoch('2026-12-07T08:00:00Z')
        def stamp(seconds):
            return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(started + seconds))
        elapsed = 0
        steps = []
        for name in ('Set up job', *evidence.STEPS.values()):
            end = elapsed + (run_seconds if name == evidence.STEPS['run'] else 1)
            steps.append({'name': name, 'conclusion': 'success', 'started_at': stamp(elapsed), 'completed_at': stamp(end)})
            elapsed = end
        jobs = {'jobs': [{'id': 9, 'run_id': 137, 'run_attempt': 1, 'head_sha': 'a' * 40, 'status': 'completed', 'conclusion': 'success',
                          'labels': [self.profile['runner']], 'runner_name': 'synthetic', 'started_at': stamp(0),
                          'completed_at': stamp(elapsed), 'steps': steps}]}
        (self.root / 'jobs.json').write_text(json.dumps(jobs))

    def derive(self):
        arguments = type('A', (), {'artifact': str(self.root / 'capture'), 'jobs': str(self.root / 'jobs.json'),
                                   'published': str(self.root / 'absent.nupkg'), 'fcs_source': str(self.root / 'absent'),
                                   'repository': str(ROOT), 'head': 'a' * 40, 'run': 137, 'attempt': 1})
        with contextlib.redirect_stdout(io.StringIO()):
            return evidence.derive(arguments)

    INIT_DONE = '── STAGE #0 Download FCS files finished. 440ms. ──\nPIPELINE Init is finished in 446 ms\n'

    def stopped_init(self, run_seconds):
        self.build([self.phase('init', 'original', 'Run PIPELINE Init.\n', exitCode=1, timedOut=True, stoppedAtWindowEnd=True,
                               elapsedSeconds=run_seconds, timeoutSeconds=run_seconds),
                    self.phase('default-pipeline', 'original'), self.phase('separate-pack', 'separate-facet'),
                    self.phase('package-signatures', 'observation')], exhausted=True, run_seconds=run_seconds)
        return self.derive()

    def test_an_init_stopped_at_the_window_end_is_measured_exhaustion(self):
        derived = self.stopped_init(13860)
        self.assertEqual(derived['classification'], 'measured-exhaustion')
        self.assertFalse(derived['initStages']['completed'])
        self.assertIsNone(derived['tests']['format'])
        self.assertIsNone(derived['packages']['comparison'])

    def test_an_early_stop_flag_without_the_window_on_the_job_clock_is_a_defect(self):
        self.assertEqual(self.stopped_init(59)['classification'], 'defect')

    def test_an_interrupted_run_without_a_run_record_is_a_defect(self):
        self.build([], write_run=False)
        derived = self.derive()
        self.assertEqual(derived['classification'], 'defect')
        self.assertFalse(derived['runComplete'])
        self.assertEqual(derived['phases'], [])

    def test_a_companion_package_both_packs_reported_is_counted_once(self):
        package = self.source / 'artifacts' / 'package' / 'release' / 'Fantomas.Client.0.12.0-beta-003.nupkg'
        package.parent.mkdir(parents=True)
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('lib/Fantomas.Client.dll', b'client-137')
        made = "  Successfully created package 'D:\\a\\Fantomas.Client.0.12.0-beta-003.nupkg'.\n"
        self.build([self.phase('init', 'original', self.INIT_DONE),
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n' + made, exitCode=1),
                    self.phase('separate-pack', 'separate-facet', made), self.phase('package-signatures', 'observation')])
        derived = self.derive()
        self.assertEqual(derived['packages']['createdBy']['default-pipeline'], derived['packages']['createdBy']['separate-pack'])
        self.assertEqual(derived['classification'], 'defect')

    def test_a_failed_pipeline_is_a_defect_and_fallback_packages_are_attributed_to_the_fallback(self):
        package = self.source / 'artifacts' / 'package' / 'release' / 'Fantomas.Client.0.12.0-beta-003.nupkg'
        package.parent.mkdir(parents=True)
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('lib/Fantomas.Client.dll', b'client-137')
        made = "  Successfully created package 'D:\\a\\artifacts\\package\\release\\Fantomas.Client.0.12.0-beta-003.nupkg'.\n"
        self.build([self.phase('init', 'original', self.INIT_DONE),
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n', exitCode=1),
                    self.phase('separate-pack', 'separate-facet', made), self.phase('package-signatures', 'observation')])
        derived = self.derive()
        self.assertEqual(derived['classification'], 'defect')
        self.assertFalse(derived['defaultPipeline']['allStagesCompleted'])
        self.assertEqual(derived['packages']['createdBy'], {'default-pipeline': [], 'separate-pack': ['Fantomas.Client.0.12.0-beta-003.nupkg']})

    def retouch_receipt(self, change):
        capture = self.root / 'capture'
        receipt = json.loads((capture / 'receipt.json').read_text())
        change(receipt)
        (capture / 'receipt.json').write_text(json.dumps(receipt))
        manifest = json.loads((capture / 'manifest.json').read_text())
        for row in manifest['files']:
            if row['path'] == 'receipt.json':
                row.update(self.controller.file_identity(capture / 'receipt.json'))
        (capture / 'manifest.json').write_text(json.dumps(manifest))

    def test_a_long_step_with_a_short_command_does_not_confirm_its_timeout(self):
        self.stopped_init(13860)
        self.retouch_receipt(lambda receipt: receipt['run']['phases'][0].update(elapsedSeconds=314))
        with self.assertRaisesRegex(evidence.Refusal, 'allotted timeout'):
            self.derive()

    def test_an_observed_stop_needs_its_own_snapshot(self):
        self.stopped_init(13860)
        self.retouch_receipt(lambda receipt: receipt['run']['phases'][0].pop('outputsAfter'))
        with self.assertRaisesRegex(evidence.Refusal, 'verified output snapshot'):
            self.derive()

    def test_an_exhausted_run_step_must_be_inside_the_job(self):
        self.stopped_init(13860)
        path = self.root / 'jobs.json'
        jobs = json.loads(path.read_text())
        job = jobs['jobs'][0]
        job['completed_at'] = job['steps'][0]['completed_at']
        path.write_text(json.dumps(jobs))
        with self.assertRaisesRegex(evidence.Refusal, 'job clock'):
            self.derive()

    def test_a_phase_log_selector_other_than_the_verified_file_is_refused(self):
        self.build([self.phase('init', 'original', self.INIT_DONE), self.phase('default-pipeline', 'original'),
                    self.phase('separate-pack', 'separate-facet'), self.phase('package-signatures', 'observation')])

        def change(receipt):
            receipt['run']['phases'][0]['log']['file'] = 'other.log'
        self.retouch_receipt(change)
        with self.assertRaisesRegex(evidence.Refusal, 'verified path'):
            self.derive()

    def test_init_download_rows_must_match_the_captured_files_one_to_one(self):
        deps = self.source / '.deps' / evidence.FCS_COMMIT / 'src' / 'Compiler'
        deps.mkdir(parents=True)
        (deps / 'lex.fsl').write_bytes(b'lexer-137')
        (deps / 'pars.fsy').write_bytes(b'parser-137')
        self.build([self.phase('init', 'original', self.INIT_DONE), self.phase('default-pipeline', 'original'),
                    self.phase('separate-pack', 'separate-facet'), self.phase('package-signatures', 'observation')])

        def change(receipt):
            receipt['initDownloads'][1] = dict(receipt['initDownloads'][0])
        self.retouch_receipt(change)
        with self.assertRaisesRegex(evidence.Refusal, 'one to one'):
            self.derive()

    def test_a_package_no_pack_stage_reported_is_refused(self):
        package = self.source / 'artifacts' / 'package' / 'release' / 'Fantomas.Client.0.12.0-beta-003.nupkg'
        package.parent.mkdir(parents=True)
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('lib/Fantomas.Client.dll', b'client-137')
        self.build([self.phase('init', 'original', self.INIT_DONE),
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n', exitCode=1),
                    self.phase('separate-pack', 'separate-facet', 'nothing packed\n'), self.phase('package-signatures', 'observation')])
        with self.assertRaisesRegex(evidence.Refusal, 'Packaged files differ'):
            self.derive()


if __name__ == '__main__':
    unittest.main()
