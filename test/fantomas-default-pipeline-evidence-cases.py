"""Refusal and near-miss cases for the A10 default-pipeline evidence record and its readers.

Arguments: the producer-qualification directory, the committed record, the repository root.
"""
import contextlib
import copy
import datetime
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

DIRECTORY, RECORD, ROOT = (Path(value) for value in sys.argv[1:4])
del sys.argv[1:4]
_spec = importlib.util.spec_from_file_location('evidence', DIRECTORY / 'fantomas-default-pipeline-evidence.py')
if _spec is None or _spec.loader is None:
    raise ImportError('Cannot load the Fantomas evidence verifier')
evidence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evidence)
BASE = json.loads(RECORD.read_text())


def stamp(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat().replace('+00:00', 'Z')


def set_clocks(derived, step_seconds, job_seconds=None):
    """Keep the other job steps and their overhead as observed."""
    job = derived['job']
    run_step = next(row for row in job['steps'] if row['step'] == evidence.STEPS['run'])
    if job_seconds is None:
        job_seconds = job['seconds'] - run_step['seconds'] + step_seconds
    delta = step_seconds - run_step['seconds']
    for row in job['steps'][job['steps'].index(run_step) + 1:]:
        row['startedAt'] = stamp(evidence.phase_time(row['startedAt']) + delta)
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
        self.refuses(lambda r: self.phase(r, 'init').__setitem__('timedOut', True), 'Uncapped phase timeout')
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

    def test_source_built_requires_the_command_clock_and_its_retained_arguments(self):
        for elapsed, valid in ((1, False), (292.402, False), (292.403, True), (302.797, True)):
            with self.subTest(elapsed=elapsed):
                record = copy.deepcopy(BASE)
                d = record['derived']
                self.phase(record, 'default-pipeline')['elapsedSeconds'] = elapsed
                d['window']['originalCommandSeconds'] = evidence.original_seconds(d['phases'])
                if valid:
                    summary = evidence.check_record(record)
                    self.assertTrue(summary['phaseCommandsVerified'])
                    self.assertEqual(summary['classification'], 'source-built')
                else:
                    with self.assertRaisesRegex(evidence.Refusal, 'exceeds its command clock'):
                        evidence.check_record(record)
        self.refuses(lambda r: self.phase(r, 'default-pipeline').update(argv=['dotnet.exe', '--version']), 'Command argv')
        self.refuses(lambda r: self.phase(r, 'init').pop('argv'), 'lacks its command argv')
        self.refuses(lambda r: r['derived']['capture'].pop('phaseFiles'), 'lacks the capture phase file inventory')

    def test_completed_record_needs_required_evidence_and_owned_cleanup(self):
        for missing in (['package-signatures'], None):
            with self.subTest(missing=missing):
                self.refuses(lambda r: r['derived']['capture'].update(requiredEvidenceMissing=missing), 'Retained-evidence claim')
        for name in ('init', 'default-pipeline', 'package-signatures'):
            for field in ('ownedCleanupComplete', 'observed'):
                with self.subTest(name=name, field=field):
                    self.refuses(lambda r: self.phase(r, name).update({field: False}), 'cleanup')
        self.refuses(lambda r: self.phase(r, 'package-signatures').update(ran=False, reason='input-absent'),
                     'Skipped phase carries execution evidence')

    def test_current_schema_requires_step_and_phase_clocks_and_snapshot_identities_together(self):
        for remove_steps, remove_phase_details, remove_inventory_snapshots in (
                (True, True, True), (True, False, False), (False, True, True), (False, False, True)):
            with self.subTest(steps=remove_steps, details=remove_phase_details, inventory=remove_inventory_snapshots):
                record = copy.deepcopy(BASE)
                d = record['derived']
                if remove_steps:
                    for step in d['job']['steps']:
                        del step['startedAt']
                if remove_phase_details:
                    for row in d['phases']:
                        for key in evidence.PHASE_EVIDENCE:
                            row.pop(key, None)
                if remove_inventory_snapshots:
                    d['capture']['phaseFiles'] = [path for path in d['capture']['phaseFiles'] if path.startswith('logs/')]
                with self.assertRaisesRegex(evidence.Refusal, 'step timestamp|retained state or timing|phase file inventory'):
                    evidence.check_record(record)

    def test_schema_version_is_an_integer_declaration(self):
        for version in (True, 1.0, 2.0, '2', 3, None):
            with self.subTest(version=version):
                self.refuses(lambda r: r.update(schemaVersion=version), 'Unexpected record')

    def test_schema_two_requires_the_applicable_capture_and_snapshot_identities(self):
        for key in ('manifestSha256', 'receiptSha256'):
            self.refuses(lambda r: r['derived']['capture'].pop(key), 'manifest or receipt identity')
        self.refuses(lambda r: r['derived']['capture'].update(members=1), 'member count')
        for key in ('file', 'bytes', 'sha256'):
            self.refuses(lambda r: self.phase(r, 'init')['outputsAfter'].pop(key), 'Invalid verified output snapshot')
        def omit_both(record):
            row = self.phase(record, 'default-pipeline')
            snapshot = row.pop('outputsAfter')
            record['derived']['capture']['phaseFiles'].remove(snapshot['file'])
        self.refuses(omit_both, 'lacks its verified output snapshot')

    def test_legacy_source_builds_with_and_without_clocks_retain_their_verification_scope(self):
        for retain_clocks in (True, False):
            with self.subTest(clocks=retain_clocks):
                record = copy.deepcopy(BASE)
                record['schemaVersion'] = 1
                d = record['derived']
                del d['capture']['phaseFiles']
                for row in d['phases']:
                    row.pop('argv', None)
                    if not retain_clocks:
                        for key in evidence.PHASE_EVIDENCE:
                            row.pop(key, None)
                if not retain_clocks:
                    for step in d['job']['steps']:
                        del step['startedAt']
                summary = evidence.check_record(record)
                self.assertEqual(summary['classification'], 'source-built')
                self.assertFalse(summary['phaseCommandsVerified'])
                self.assertEqual(summary['testsPassed'], 4198)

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
    def classify(self, derived):
        return evidence.classify(derived, json.loads((ROOT / evidence.PROFILE_PATH).read_bytes()), schema_version=2)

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
            row.update({field: None for field in (*evidence.OUTCOME_FIELDS, *evidence.PHASE_EVIDENCE)})
            row.pop('argv', None)
            row.update(ran=False, reason='window-exhausted')
        window.update(originalCommandSeconds=command_seconds, originalCommandExhausted=True)
        pipeline['endedAt'] = stamp(evidence.phase_time(pipeline['startedAt']) + pipeline['elapsedSeconds'])
        d['buildEvidenceRetained'] = False
        d['capture']['phaseFiles'].remove('logs/package-signatures.log')
        return d

    def test_source_build_with_teardown_at_the_step_and_job_limits(self):
        for step, job, expected in ((13860, 15000, 'source-built'), (14100, 18000, 'source-built'),
                                    (14100, 18001, 'defect')):
            with self.subTest(step=step, job=job):
                self.assertEqual(self.classify(self.completed(step, job)), expected)

    def test_run_step_beyond_its_own_limit_is_refused(self):
        for d in (self.completed(14101, 18000), self.stopped(14101, 18000)):
            with self.assertRaisesRegex(evidence.Refusal, 'declared minutes'):
                self.classify(d)

    def test_exhaustion_at_the_slack_step_and_job_limits(self):
        for step, job, expected in ((13855, 15000, 'measured-exhaustion'),
                                    (13860, 15000, 'measured-exhaustion'), (14100, 18000, 'measured-exhaustion'),
                                    (14100, 18001, 'defect')):
            with self.subTest(step=step, job=job):
                self.assertEqual(self.classify(self.stopped(step, job)), expected)

    def test_a_short_step_and_job_do_not_confirm_a_claimed_cutoff(self):
        for d in (self.stopped(13854, 15000), self.stopped(314, 554)):
            with self.assertRaisesRegex(evidence.Refusal, 'allotted timeout'):
                self.classify(d)
        d['window']['runStepSeconds'] = 13860
        with self.assertRaisesRegex(evidence.Refusal, 'run step'):
            self.classify(d)

    def test_cutoff_needs_confirmed_cleanup_and_no_missing_required_evidence(self):
        for name in ('init', 'default-pipeline'):
            d = self.stopped(13860)
            next(row for row in d['phases'] if row['name'] == name)['ownedCleanupComplete'] = False
            with self.assertRaisesRegex(evidence.Refusal, 'cleanup'):
                self.classify(d)
        d = self.stopped(13860)
        d['capture']['requiredEvidenceMissing'] = ['init']
        self.assertEqual(self.classify(d), 'defect')

    def test_a_stop_requires_the_exhaustion_claim(self):
        d = self.stopped(13860)
        d['window']['originalCommandExhausted'] = False
        with self.assertRaisesRegex(evidence.Refusal, 'Exhaustion claim'):
            self.classify(d)

    def test_an_observed_fallback_still_needs_cleanup(self):
        d = self.completed()
        pack = d['phases'][2]
        start = evidence.phase_time(d['phases'][1]['endedAt'])
        first = evidence.phase_time(d['phases'][0]['startedAt'])
        d['capture']['phaseFiles'] = sorted(d['capture']['phaseFiles'] + ['logs/separate-pack.log', 'snapshots/separate-pack.json'])
        pack.update(argv=['dotnet.exe', 'pack', '-c', 'Release'], ran=True, reason=None, observed=True, ownedCleanupComplete=True, exitCode=0, timedOut=False, elapsedSeconds=0.1,
                    stoppedAtWindowEnd=False, windowEndStopUnconfirmed=False, errors=[], lingeringCount=0, lingeringAtExit=[],
                    startedAt=stamp(start), endedAt=stamp(start + 0.1), timeoutSeconds=round(13860 - (start - first), 3),
                    outputsAfter={'file': 'snapshots/separate-pack.json', 'bytes': 3, 'sha256': 'a' * 64})
        self.assertEqual(self.classify(d), 'source-built')
        pack['ownedCleanupComplete'] = False
        with self.assertRaisesRegex(evidence.Refusal, 'cleanup'):
            self.classify(d)

    def test_no_later_phase_can_run_after_a_confirmed_stop(self):
        d = self.stopped(13920)
        d['phases'][-1] = self.completed()['phases'][-1]
        d['capture']['phaseFiles'] = self.completed()['capture']['phaseFiles']
        with self.assertRaisesRegex(evidence.Refusal, 'phase order'):
            self.classify(d)

    def test_failed_or_unobserved_runs_and_unretained_builds_are_defects(self):
        for edit in (lambda d: d.update(runComplete=False), lambda d: d.update(buildEvidenceRetained=False),
                     lambda d: d['phases'][1].update(exitCode=1), lambda d: d['phases'][0].update(observed=False, errors=['command']),
                     lambda d: d['job'].update(conclusion='failure'),
                     lambda d: next(s for s in d['job']['steps'] if s['step'] == evidence.STEPS['cleanup']).update(conclusion='failure')):
            d = self.completed()
            edit(d)
            self.assertEqual(self.classify(d), 'defect')


class RepositoryHead(unittest.TestCase):
    """Needs the run's head commit in this clone; shallow clones run RepositoryLicense only."""

    def test_the_record_binds_to_the_carrier_at_its_head(self):
        self.assertEqual(evidence.check_record(BASE, ROOT)['repositoryCrossCheck'], {'carrierBound': True})

    def test_a_carrier_hash_other_than_the_heads_is_refused(self):
        record = copy.deepcopy(BASE)
        record['carrier']['controller.py']['sha256'] = '6' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'differs from the recorded head'):
            evidence.check_record(record, ROOT)


    def test_a_restored_fsharp_core_other_than_the_selected_package_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['fsharpCoreRestored']['sha256'] = '5' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'Restored FSharp.Core'):
            evidence.check_record(record, ROOT)

    def test_a_record_of_another_published_package_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['packages']['comparison']['publishedFile']['sha256'] = '7' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'another published package'):
            evidence.check_record(record, ROOT)

class RepositoryLicense(unittest.TestCase):
    def test_cli_classifies_with_the_committed_profile_in_both_directions(self):
        # Both selected budget variants move minutes between upload and capture, leaving the total fixed.
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            def git(*args):
                return subprocess.check_output(['git', '-C', directory, *args], text=True).strip()
            git('init', '-q')
            for path in [evidence.RETAINED_LICENSE, *(evidence.CONTROLLER_DIR + '/' + n for n in evidence.CONTROLLER_FILES)]:
                (repo / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, repo / path)
            profile_path = repo / evidence.PROFILE_PATH
            original = profile_path.read_bytes()
            for limit, seconds, valid in ((1, 60, True), (1, 61, False), (11, 660, True), (11, 661, False)):
                with self.subTest(limit=limit, seconds=seconds):
                    record = copy.deepcopy(BASE)
                    profile = json.loads(original)
                    profile['budget']['finalizationStepMinutes'].update(upload=limit, capture=25 - limit)
                    profile['phases'][-1]['argv'].append('--synthetic-profile')
                    record['derived']['phases'][-1]['argv'].append('--synthetic-profile')
                    profile_path.write_text(json.dumps(profile))
                    raw = profile_path.read_bytes()
                    record['carrier']['profile.json'] = {'sha256': evidence.sha256(raw), 'bytes': len(raw)}
                    git('add', '.github', 'docs')
                    git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                        '-c', 'commit.gpgsign=false', 'commit', '-qm', 'Selected profile', '--allow-empty')
                    profile_path.write_bytes(original)
                    job = record['derived']['job']
                    job['head'] = record['head'] = git('rev-parse', 'HEAD')
                    upload = next(row for row in job['steps'] if row['step'] == evidence.STEPS['upload'])
                    delta = seconds - upload['seconds']
                    upload['seconds'] = seconds
                    for row in job['steps'][job['steps'].index(upload) + 1:]:
                        row['startedAt'] = stamp(evidence.phase_time(row['startedAt']) + delta)
                    job['seconds'] += delta
                    job['completedAt'] = stamp(evidence.phase_time(job['completedAt']) + delta)
                    path = repo / 'record.json'
                    path.write_text(json.dumps(record))
                    result = subprocess.run([sys.executable, '-I', '-S', '-B', str(DIRECTORY / 'fantomas-default-pipeline-evidence.py'),
                                             'check-record', str(path), '--repository', directory], text=True, capture_output=True)
                    if valid:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        summary = json.loads(result.stdout)
                        self.assertTrue(summary['repositoryCrossCheck']['carrierBound'])
                        self.assertTrue(summary['phaseCommandsVerified'])
                        self.assertEqual(summary['classification'], 'source-built')
                    else:
                        self.assertEqual(result.returncode, 2)
                        self.assertIn('declared minutes: upload', result.stderr)

    def test_a_head_missing_from_the_clone_is_not_bound(self):
        record = copy.deepcopy(BASE)
        record['derived']['job']['head'] = record['head'] = '0' * 40
        self.assertEqual(evidence.check_record(record, ROOT)['repositoryCrossCheck'], {'carrierBound': False, 'reason': 'head-not-in-clone'})

    def test_a_license_claim_the_retained_license_does_not_support_is_refused(self):
        record = copy.deepcopy(BASE)
        record['derived']['notices']['checkoutLicense']['sha256'] = '9' * 64
        with self.assertRaisesRegex(evidence.Refusal, 'retained license'):
            evidence.check_record(record, ROOT)


class Derive(unittest.TestCase):
    """derive over synthetic captures that the carrier's own capture() writes."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.head = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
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
            selected = next(phase for phase in self.profile['phases'] if phase['name'] == name)
            row['argv'] = ['dotnet.exe', *selected['argv'][1:]]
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
        started = evidence.epoch('2026-12-07T08:00:00Z')
        run_start = started + 1 + list(evidence.STEPS).index('run')
        offset = 0
        for row in phases:
            if row['ran']:
                row.setdefault('startedAt', stamp(run_start + offset))
                row.setdefault('endedAt', stamp(run_start + offset + row['elapsedSeconds']))
                remaining = window - offset
                row.setdefault('timeoutSeconds', min(remaining, 600) if row['kind'] == 'observation' else remaining)
                row.setdefault('errors', [])
                row.setdefault('windowEndStopUnconfirmed', False)
                offset += row['elapsedSeconds']
        if write_run:
            (self.work / 'run.json').write_text(json.dumps(run))
        environment = {'GITHUB_RUN_ID': '137', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': self.head, 'ImageOS': 'win25',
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
        elapsed = 0
        steps = []
        for name in ('Set up job', *evidence.STEPS.values()):
            end = elapsed + (run_seconds if name == evidence.STEPS['run'] else 1)
            steps.append({'name': name, 'conclusion': 'success', 'started_at': stamp(started + elapsed), 'completed_at': stamp(started + end)})
            elapsed = end
        jobs = {'jobs': [{'id': 9, 'run_id': 137, 'run_attempt': 1, 'head_sha': self.head, 'status': 'completed', 'conclusion': 'success',
                          'labels': [self.profile['runner']], 'runner_name': 'synthetic', 'started_at': stamp(started),
                          'completed_at': stamp(started + elapsed), 'steps': steps}]}
        (self.root / 'jobs.json').write_text(json.dumps(jobs))

    def derive(self):
        arguments = type('A', (), {'artifact': str(self.root / 'capture'), 'jobs': str(self.root / 'jobs.json'),
                                   'published': str(self.root / 'absent.nupkg'), 'fcs_source': str(self.root / 'absent'),
                                   'repository': str(ROOT), 'head': self.head, 'run': 137, 'attempt': 1})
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

    def test_legacy_projection_cannot_establish_which_command_reached_the_cutoff(self):
        d = self.stopped_init(13860)
        self.assertEqual(self.public(d), 'measured-exhaustion')
        wrong = ['dotnet.exe', '--version']
        self.changed_phase(d, 0, lambda phase: phase.update(argv=wrong), 'Command argv')
        # A v1 projection of either receipt is identical once the argv and file inventory are lost.
        d['phases'][0].pop('argv')
        del d['capture']['phaseFiles']
        with self.assertRaisesRegex(evidence.Refusal, 'raw capture'):
            self.public(d, schema_version=1)
        d['classification'] = 'defect'
        self.assertEqual(self.public(d, schema_version=1), 'defect')

    def test_raw_capture_cannot_drop_its_phase_details_snapshots_and_job_clocks(self):
        self.stopped_init(13860)
        capture = self.root / 'capture'
        def strip(receipt):
            for row in receipt['run']['phases']:
                for key in evidence.PHASE_EVIDENCE:
                    row.pop(key, None)
            receipt['phaseSnapshots'] = []
        self.retouch_receipt(strip)
        (capture / 'snapshots' / 'init.json').unlink()
        manifest = self.controller.catalog(capture, 1000)
        (capture / 'manifest.json').write_text(json.dumps({'files': [row for row in manifest if row['path'] != 'manifest.json']}))
        with self.assertRaisesRegex(evidence.Refusal, 'retained state or timing'):
            self.derive()
        path = self.root / 'jobs.json'
        jobs = json.loads(path.read_bytes())
        for step in jobs['jobs'][0]['steps']:
            del step['started_at']
        path.write_text(json.dumps(jobs))
        with self.assertRaisesRegex(evidence.Refusal, 'step timestamp'):
            self.derive()

    def test_an_early_stop_flag_without_the_window_on_the_job_clock_is_a_defect(self):
        with self.assertRaisesRegex(evidence.Refusal, 'remaining window'):
            self.stopped_init(59)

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
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n' + made, exitCode=1, elapsedSeconds=7),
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
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n', exitCode=1, elapsedSeconds=7),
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

    def replace_phase_log(self, name, log):
        capture = self.root / 'capture'
        path = capture / 'logs' / (name + '.log')
        path.write_text(log)
        identity = self.controller.file_identity(path)
        def change(raw):
            next(row for row in raw['run']['phases'] if row['name'] == name)['log'].update(identity)
            raw['tests'][name] = self.controller.test_outcomes(log)
        self.retouch_receipt(change)
        manifest = json.loads((capture / 'manifest.json').read_bytes())
        next(row for row in manifest['files'] if row['path'] == 'logs/' + path.name).update(identity)
        (capture / 'manifest.json').write_text(json.dumps(manifest))

    def public(self, derived, schema_version=2):
        job = derived['job']
        record = {'schemaVersion': schema_version, 'workPackage': 'A10', 'claims': dict(evidence.CLAIMS), 'carrier': BASE['carrier'],
                  'head': job['head'], 'run': job['run'], 'attempt': job['attempt'], 'job': job['id'],
                  'url': 'https://example.invalid/actions/runs/137', 'artifact': {'name': 'synthetic-137-1'},
                  'terminalState': 'completed', 'conclusion': job['conclusion'], 'derived': derived}
        return evidence.check_record(record)['classification']

    def changed_phase(self, original, index, change, error, public_change=None):
        """Mutate the normalized record and the manifest-verified raw receipt independently."""
        derived = copy.deepcopy(original)
        (public_change or change)(derived['phases'][index])
        capture = self.root / 'capture'
        receipt, manifest = (capture / 'receipt.json').read_bytes(), (capture / 'manifest.json').read_bytes()
        try:
            self.retouch_receipt(lambda raw: change(raw['run']['phases'][index]))
            with self.assertRaisesRegex(evidence.Refusal, error):
                self.public(derived)
            with self.assertRaisesRegex((evidence.Refusal, self.controller.Refused), error):
                self.derive()
        finally:
            (capture / 'receipt.json').write_bytes(receipt)
            (capture / 'manifest.json').write_bytes(manifest)

    def test_command_identity_includes_executable_and_all_profile_arguments_for_every_phase(self):
        phases = [self.phase('init', 'original', self.INIT_DONE),
                  self.phase('default-pipeline', 'original', 'Build failed', exitCode=1),
                  self.phase('separate-pack', 'separate-facet', 'no packages'),
                  self.phase('package-signatures', 'observation', 'verifying')]
        self.build(phases)
        d = self.derive()
        self.assertEqual(self.public(d), 'defect')
        for index, row in enumerate(phases):
            argv = row['argv']
            self.assertEqual(d['phases'][index]['argv'], argv)
            for changed in (['dotnet', *argv[1:]], ['D:/other/dotnet.exe', *argv[1:]], argv[:-1], argv + ['extra'],
                            [argv[0], *reversed(argv[1:])]):
                with self.subTest(name=row['name'], changed=changed):
                    self.changed_phase(d, index, lambda phase: phase.update(argv=changed), 'Command argv')
            self.changed_phase(d, index, lambda phase: phase.pop('argv'), 'command argv|Command argv')

    def test_skipped_phase_cannot_own_logs_snapshots_or_public_observations(self):
        d = self.stopped_init(13860)
        self.assertEqual(self.public(d), 'measured-exhaustion')
        self.changed_phase(d, 0, lambda phase: phase.update(argv=['dotnet.exe', '--info']), 'Command argv')
        capture = self.root / 'capture'
        receipt = (capture / 'receipt.json').read_bytes()
        manifest = (capture / 'manifest.json').read_bytes()
        for filename in ('logs/default-pipeline.log', 'logs/separate-pack.log', 'logs/package-signatures.log',
                         'snapshots/default-pipeline.json', 'snapshots/separate-pack.json', 'snapshots/package-signatures.json',
                         'logs/unknown.log'):
            with self.subTest(file=filename):
                path = capture / filename
                path.write_text('── STAGE #0 RestoreTools finished. 1ms. ──' if filename.startswith('logs/') else '{}')
                r = json.loads(receipt)
                if filename.startswith('logs/'):
                    r['tests'][path.stem] = self.controller.test_outcomes(path.read_text())
                else:
                    r['phaseSnapshots'].append({'file': path.name, **self.controller.file_identity(path)})
                    r['phaseSnapshots'].sort(key=lambda row: row['file'])
                (capture / 'receipt.json').write_text(json.dumps(r))
                (capture / 'manifest.json').write_text(json.dumps({'files': [row for row in self.controller.catalog(capture, 1000)
                                                                            if row['path'] != 'manifest.json']}))
                public = copy.deepcopy(d)
                public['capture']['members'] += 1
                public['capture']['phaseFiles'] = sorted([*public['capture']['phaseFiles'], filename])
                for read in (self.derive, lambda: self.public(public)):
                    with self.assertRaisesRegex(evidence.Refusal, 'phase file inventory'):
                        read()
                path.unlink()
                (capture / 'receipt.json').write_bytes(receipt)
                (capture / 'manifest.json').write_bytes(manifest)
        for field, change, error in (
                ('defaultPipeline', {'stages': [{'index': 0, 'name': 'RestoreTools', 'milliseconds': 1}]}, 'Skipped phase'),
                ('defaultPipeline', {'pipelineFinishedMilliseconds': 0}, 'Skipped phase'),
                ('tests', {'summaries': [{'succeeded': 1, 'failed': 0, 'skipped': 0}]}, 'Skipped Build'),
                ('signatures', {'fantomas': {'verified': True, 'signatureTypes': []}}, 'Skipped observation')):
            with self.subTest(field=field):
                public = copy.deepcopy(d)
                public[field].update(change)
                with self.assertRaisesRegex(evidence.Refusal, error):
                    self.public(public)

    def test_interrupted_before_init_cannot_report_its_pipeline(self):
        self.build([], write_run=False)
        d = self.derive()
        self.assertEqual(self.public(d), 'defect')
        d['initStages'] = copy.deepcopy(BASE['derived']['initStages'])
        with self.assertRaisesRegex(evidence.Refusal, 'Skipped phase'):
            self.public(d)

    def test_command_clock_bounds_finished_and_partial_pipelines_in_both_readers(self):
        phases = [self.phase('init', 'original', self.INIT_DONE),
                  self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 3000ms. ──\n', exitCode=1),
                  self.phase('separate-pack', 'separate-facet', 'no packages'),
                  self.phase('package-signatures', 'observation', 'verifying')]
        self.build(phases)
        d = self.derive()
        for name, field, pipeline in (('init', 'initStages', 'Init'), ('default-pipeline', 'defaultPipeline', 'Build')):
            for first, second, finish, valid in ((3000, 0, 6500, True), (3000, 0, 6501, False), (3000, 0, 297403, False),
                                                  (6501, 0, None, False), (3300, 3200, None, True), (3300, 3201, None, False)):
                if name == 'init' and (second or finish is None):
                    continue
                with self.subTest(name=name, first=first, second=second, finish=finish):
                    public = copy.deepcopy(d)
                    stages = public[field]['stages']
                    stages[0]['milliseconds'] = first
                    if second:
                        stages.append({'index': 1, 'name': 'Clean', 'milliseconds': second})
                    public[field]['pipelineFinishedMilliseconds'] = finish
                    log = ''.join('── STAGE #{index} {name} finished. {milliseconds}ms. ──\n'.format(**row) for row in stages)
                    if finish is not None:
                        log += f'PIPELINE {pipeline} is finished in {finish} ms\n'
                    self.replace_phase_log(name, log)
                    if valid:
                        self.assertEqual(self.derive()[field], public[field])
                        self.assertEqual(self.public(public), 'defect')
                    else:
                        for read in (self.derive, lambda: self.public(public)):
                            with self.assertRaisesRegex(evidence.Refusal, 'exceeds its command clock'):
                                read()
            # Restore the first phase before independently exercising the second.
            if name == 'init':
                self.replace_phase_log(name, self.INIT_DONE)

    def test_init_timeout_and_actual_exit_must_reach_the_window_on_both_readers(self):
        derived = self.stopped_init(13860)
        self.assertEqual(self.public(derived), 'measured-exhaustion')
        for timeout, elapsed, valid in ((1, 1, False), (13860, 1, False), (13855, 13850, False),
                                        (13860, 13854, False), (13860, 13855, True), (13860, 13860, True)):
            with self.subTest(timeout=timeout, elapsed=elapsed):
                def change(row):
                    row.update(timeoutSeconds=timeout, elapsedSeconds=elapsed,
                               endedAt=stamp(evidence.phase_time(row['startedAt']) + elapsed))
                public = copy.deepcopy(derived)
                change(public['phases'][0])
                public['window']['originalCommandSeconds'] = elapsed
                self.retouch_receipt(lambda raw: change(raw['run']['phases'][0]))
                if valid:
                    replay = self.derive()
                    self.assertEqual(replay['phases'], public['phases'])
                    self.assertEqual(self.public(replay), 'measured-exhaustion')
                    self.assertEqual(self.public(public), 'measured-exhaustion')
                else:
                    for read in (self.derive, lambda: self.public(public)):
                        with self.assertRaisesRegex(evidence.Refusal, 'remaining window|allotted timeout|window deadline'):
                            read()

        # A current cutoff cannot fall back to a duration-only clock.
        for phase in derived['phases']:
            for key in evidence.PHASE_EVIDENCE:
                phase.pop(key, None)
        for step in derived['job']['steps']:
            step.pop('startedAt')
        with self.assertRaisesRegex(evidence.Refusal, 'step timestamp'):
            self.public(derived)

    def test_exit_may_take_the_bounded_termination_wait_after_the_deadline(self):
        self.build([self.phase('init', 'original', 'Run PIPELINE Init.', exitCode=1, timedOut=True, stoppedAtWindowEnd=True,
                               elapsedSeconds=13925, timeoutSeconds=13860),
                    self.phase('default-pipeline', 'original'), self.phase('separate-pack', 'separate-facet'),
                    self.phase('package-signatures', 'observation')], exhausted=True, run_seconds=14000)
        d = self.derive()
        self.assertEqual(self.public(d), 'measured-exhaustion')
        row = d['phases'][0]
        def late(row):
            row.update(elapsedSeconds=13926, endedAt=stamp(evidence.phase_time(row['startedAt']) + 13926))
        late(row)
        d['window']['originalCommandSeconds'] = row['elapsedSeconds']
        self.retouch_receipt(lambda raw: late(raw['run']['phases'][0]))
        for read in (self.derive, lambda: self.public(d)):
            with self.assertRaisesRegex(evidence.Refusal, 'termination allowance'):
                read()

    def test_later_original_uses_time_left_after_init_and_its_cleanup(self):
        start = evidence.epoch('2026-12-07T08:00:00Z') + 1 + list(evidence.STEPS).index('run')
        self.build([self.phase('init', 'original', self.INIT_DONE),
                    self.phase('default-pipeline', 'original', 'Run PIPELINE Build.', exitCode=1, timedOut=True,
                               stoppedAtWindowEnd=True, startedAt=stamp(start + 30), endedAt=stamp(start + 13860),
                               elapsedSeconds=13830, timeoutSeconds=13830),
                    self.phase('separate-pack', 'separate-facet'), self.phase('package-signatures', 'observation')],
                   exhausted=True, run_seconds=13920)
        d = self.derive()
        self.assertEqual(self.public(d), 'measured-exhaustion')
        for index in (0, 1):
            self.changed_phase(d, index, lambda phase: phase.update(argv=['dotnet.exe', '--version']), 'Command argv')
        self.changed_phase(d, 1, lambda row: row.update(timeoutSeconds=1), 'remaining window')
        self.changed_phase(d, 1, lambda row: row.update(startedAt=stamp(start + 10)), 'remaining window')
        self.changed_phase(d, 1, lambda row: row.update(endedAt=stamp(start + 31)), 'wall clock')

    def test_contradictory_ran_and_skipped_states_are_refused_in_both_forms(self):
        d = self.stopped_init(13860)
        self.changed_phase(d, 0, lambda row: row.update(windowEndStopUnconfirmed=True), 'unconfirmed stop')
        self.changed_phase(d, 0, lambda row: row.update(reason='init-failed'), 'skip reason')
        self.changed_phase(d, 0, lambda row: row.update(lingeringCount=2), 'lingering')
        self.changed_phase(d, 0, lambda row: row.update(errors=[{'type': 'OSError', 'message': 'snapshot: synthetic'}]),
                           'observation disagrees', lambda row: row.update(errors=['snapshot']))
        self.changed_phase(d, 2, lambda row: row.update(inputs=['{publishedPackage}']), 'Skip reason disagrees')
        self.changed_phase(d, 2, lambda row: row.update(reason='input-absent'), 'Skip reason does not apply')
        for key, value in {'exitCode': 0, 'timedOut': False, 'stoppedAtWindowEnd': True, 'windowEndStopUnconfirmed': False,
                           'observed': False, 'ownedCleanupComplete': False, 'elapsedSeconds': 0, 'timeoutSeconds': 1,
                           'lingeringCount': 0, 'lingeringAtExit': [], 'errors': [], 'startedAt': '2026-12-07T08:00:00Z',
                           'endedAt': '2026-12-07T08:00:00Z', 'outputsAfter': {}, 'argv': [], 'log': {}}.items():
            with self.subTest(key=key):
                self.changed_phase(d, 2, lambda row: row.update({key: value}), 'Skipped phase')

    def test_run_summary_must_agree_with_the_observed_phases(self):
        self.stopped_init(13860)
        for key in ('allRanPhasesObserved', 'requiredPhasesObserved', 'phasesAccountedFor'):
            with self.subTest(key=key):
                self.retouch_receipt(lambda raw: raw['run'].update({key: False}))
                with self.assertRaisesRegex(evidence.Refusal, 'Run summary.*' + key):
                    self.derive()
                self.retouch_receipt(lambda raw: raw['run'].update({key: True}))

    def test_skipped_signature_observation_retains_the_missing_input(self):
        phases = [self.phase('init', 'original', self.INIT_DONE),
                  self.phase('default-pipeline', 'original', 'Run PIPELINE Build.', exitCode=1),
                  self.phase('separate-pack', 'separate-facet', 'no packages'),
                  self.phase('package-signatures', 'observation', reason='input-absent', inputs=['{publishedPackage}'])]
        self.build(phases)
        self.retouch_receipt(lambda raw: raw['run'].update(requiredEvidenceMissing=['package-signatures']))
        d = self.derive()
        self.assertEqual(self.public(d), 'defect')
        self.assertEqual(d['phases'][-1]['inputs'], ['{publishedPackage}'])
        self.changed_phase(d, 3, lambda row: row.update(inputs=[]), 'valid input evidence')

    def test_unconfirmed_timeout_with_a_snapshot_failure_is_a_retained_defect(self):
        init = self.phase('init', 'original', 'Run PIPELINE Init.', exitCode=1, timedOut=True, observed=False,
                          elapsedSeconds=13860, windowEndStopUnconfirmed=True, errors=[{'type': 'OSError', 'message': 'snapshot: private detail'}])
        del init['outputsAfter']
        self.build([init, self.phase('default-pipeline', 'original', reason='window-used'),
                    self.phase('separate-pack', 'separate-facet', reason='window-used'),
                    self.phase('package-signatures', 'observation', reason='window-used')], run_seconds=13860)
        self.retouch_receipt(lambda r: r['run'].update(requiredEvidenceMissing=['default-pipeline', 'separate-pack', 'package-signatures', 'init']))
        d = self.derive()
        self.assertEqual(d['phases'][0]['errors'], ['snapshot'])
        self.assertEqual(self.public(d), 'defect')

    def test_capped_observation_timeout_can_precede_the_window(self):
        self.build([self.phase('init', 'original', self.INIT_DONE),
                    self.phase('default-pipeline', 'original', 'Run PIPELINE Build.', exitCode=1),
                    self.phase('separate-pack', 'separate-facet', 'no packages'),
                    self.phase('package-signatures', 'observation', 'verifying', elapsedSeconds=600, timedOut=True, exitCode=1)],
                   run_seconds=610)
        d = self.derive()
        self.assertEqual(self.public(d), 'defect')
        self.changed_phase(d, 3, lambda row: row.update(stoppedAtWindowEnd=True), 'shared window deadline')
        self.changed_phase(d, 3, lambda row: row.update(outputsAfter=d['phases'][0]['outputsAfter']), 'output snapshot')

    def test_profile_step_limits_and_finalization_wall_time_in_both_readers(self):
        template = self.stopped_init(13860)
        path = self.root / 'jobs.json'
        original = json.loads(path.read_bytes())
        limits = {**self.profile['budget']['preparationStepMinutes'], **self.profile['budget']['finalizationStepMinutes']}
        def run_case(lengths, gap, error):
            metadata = copy.deepcopy(original)
            job = metadata['jobs'][0]
            d = copy.deepcopy(template)
            # Grow preparation towards an earlier job start so the captured phase clocks remain fixed.
            before_run = d['job']['steps'][:1 + list(evidence.STEPS).index('run')]
            clock = evidence.epoch(job['started_at']) - sum(lengths.get(s['step'], s['seconds']) - s['seconds'] for s in before_run)
            job['started_at'] = d['job']['startedAt'] = stamp(clock)
            for row, public in zip(job['steps'], d['job']['steps']):
                if row['name'] == evidence.STEPS['upload']:
                    clock += gap
                seconds = lengths.get(row['name'], public['seconds'])
                row['started_at'] = public['startedAt'] = stamp(clock)
                public['seconds'] = seconds
                clock += seconds
                row['completed_at'] = stamp(clock)
            job['completed_at'] = d['job']['completedAt'] = stamp(clock)
            d['job']['seconds'] = clock - evidence.epoch(job['started_at'])
            path.write_text(json.dumps(metadata))
            if error:
                for read in (self.derive, lambda: self.public(d)):
                    with self.assertRaisesRegex(evidence.Refusal, error):
                        read()
            else:
                self.assertEqual(self.derive(), d)
                self.assertEqual(self.public(d), 'measured-exhaustion')
        for key, minutes in limits.items():
            with self.subTest(key=key):
                run_case({evidence.STEPS[key]: minutes * 60 + 1}, 0, 'declared minutes')
        for key in limits:
            with self.subTest(boundary=key):
                run_case({evidence.STEPS[key]: limits[key] * 60}, 0, None)
        final = {evidence.STEPS[k]: limits[k] * 60 for k in ('capture', 'upload', 'cleanup')}
        run_case(final, 0, None)
        run_case(final, 1, 'total reserve')
        run_case({evidence.STEPS['upload']: 1817}, 0, 'declared minutes')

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
                    self.phase('default-pipeline', 'original', '── STAGE #0 RestoreTools finished. 6607ms. ──\n', exitCode=1, elapsedSeconds=7),
                    self.phase('separate-pack', 'separate-facet', 'nothing packed\n'), self.phase('package-signatures', 'observation')])
        with self.assertRaisesRegex(evidence.Refusal, 'Packaged files differ'):
            self.derive()


if __name__ == '__main__':
    unittest.main()
