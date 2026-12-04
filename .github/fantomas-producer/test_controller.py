"""Synthetic controls for the Fantomas A10 carrier controller. No SDK or project code runs here.

The Windows job controls run only on Windows (the carrier runs this file before
any producer step); elsewhere they are reported as skipped, not passed.
"""
import contextlib
import copy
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
import unittest.mock
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import controller  # noqa: E402

PROFILE_PATH = HERE / 'profile.json'
PROFILE = json.loads(PROFILE_PATH.read_text())
LIMITS = dict(PROFILE['limits'], lingeringTerminationSeconds=2)


class FakeJob:
    """Spawns a real child; membership is scripted so lingering and stuck cases are reachable."""

    def __init__(self, lingering=(), stuck=False):
        self.lingering = list(lingering)
        self.stuck = stuck
        self.terminated = 0
        self.closed = False
        self.process = None

    def spawn(self, argv, cwd, env, stdout):
        self.process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT)
        return self.process

    def members(self):
        rows = list(self.lingering)
        if self.process is not None and self.process.poll() is None:
            rows.append({'pid': self.process.pid, 'image': 'python'})
        return rows

    def terminate(self, code=1):
        self.terminated += 1
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
        if not self.stuck:
            self.lingering = []

    def close(self):
        self.closed = True


def python(code):
    return [sys.executable, '-I', '-S', '-c', code]


class Budget(unittest.TestCase):
    def test_committed_profile_fits_five_hours_with_declared_reserve(self):
        plan = controller.budget_plan(PROFILE)
        self.assertEqual(plan['declaredMinutesTotal'], 300)
        self.assertEqual(plan['preparationMinutes'], 30)
        self.assertEqual(plan['finalizationReserveMinutes'], 35)
        self.assertEqual(plan['originalWindowSeconds'], 235 * 60 - 240)

    def test_a_step_beyond_five_hours_is_refused(self):
        changed = copy.deepcopy(PROFILE)
        changed['budget']['runStepMinutes'] += 1
        with self.assertRaisesRegex(controller.Refused, 'five-hour'):
            controller.budget_plan(changed)

    def test_a_job_timeout_above_five_hours_is_refused_even_when_steps_fit(self):
        changed = copy.deepcopy(PROFILE)
        changed['budget']['jobTimeoutMinutes'] = 301
        with self.assertRaisesRegex(controller.Refused, 'five-hour'):
            controller.budget_plan(changed)

    def test_teardown_shorter_than_two_termination_waits_is_refused(self):
        changed = copy.deepcopy(PROFILE)
        changed['budget']['runStepTeardownSeconds'] = 2 * PROFILE['limits']['lingeringTerminationSeconds'] - 1
        with self.assertRaisesRegex(controller.Refused, 'teardown'):
            controller.budget_plan(changed)


class Environment(unittest.TestCase):
    def test_credentials_and_other_sdk_locations_are_removed_and_recorded_by_name(self):
        sdk = os.path.join(os.sep, 'work', 'dotnet')
        holding = os.path.join(os.sep, 'preinstalled', 'dotnet')
        base = {'PATH': os.pathsep.join([holding, os.path.join(os.sep, 'tools', 'git')]), 'GITHUB_TOKEN': 'x7',
                'ACTIONS_RUNTIME_URL': 'u', 'MY_SECRET_VALUE': 's', 'DOTNET_ROOT': holding, 'NuGet_Packages': 'n',
                'DOTNET_NOLOGO': '1', 'GITHUB_ACTIONS': 'true', 'CI': 'false'}
        env, record = controller.build_environment(base, sdk, os.path.join(os.sep, 'work', 'nuget'), PROFILE,
                                                   exists=lambda path: path.startswith(holding))
        self.assertEqual(record['removedCredentialNames'], ['ACTIONS_RUNTIME_URL', 'GITHUB_TOKEN', 'MY_SECRET_VALUE'])
        self.assertEqual(record['replacedLocationNames'], ['DOTNET_ROOT', 'NuGet_Packages'])
        self.assertEqual(record['droppedPathEntriesHoldingDotnet'], 1)
        self.assertEqual(env['PATH'].split(os.pathsep), [sdk, os.path.join(os.sep, 'tools', 'git')])
        self.assertNotIn('GITHUB_TOKEN', env)
        self.assertNotIn('NuGet_Packages', env)
        self.assertEqual(env['DOTNET_ROOT'], sdk)
        self.assertEqual(env['CI'], 'true')
        self.assertEqual(env['DOTNET_MULTILEVEL_LOOKUP'], '0')
        # Near miss: runner-image settings that are not locations or credentials stay as the original run had them.
        self.assertEqual(env['DOTNET_NOLOGO'], '1')
        self.assertEqual(env['GITHUB_ACTIONS'], 'true')

    def test_placeholders_resolve_and_unknown_ones_refuse(self):
        phase = {'argv': ['{dotnet}', 'nuget', 'verify', '{publishedPackage}']}
        argv = controller.phase_argv(phase, Path('/sdk/dotnet.exe'), {'{publishedPackage}': Path('/w/p.nupkg')})
        self.assertEqual(argv, [str(Path('/sdk/dotnet.exe')), 'nuget', 'verify', str(Path('/w/p.nupkg'))])
        with self.assertRaisesRegex(controller.Refused, 'placeholder'):
            controller.phase_argv({'argv': ['{dotnet}', '{other}']}, Path('/sdk/dotnet'), {})


class Phase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def phase(self, code, job, seconds=30, name='phase-one', limits=LIMITS):
        return controller.run_phase(name, python(code), self.root, dict(os.environ), self.root / (name + '.log'),
                                    seconds, lambda: job, limits, poll=0.2)

    def test_a_failing_original_command_is_observed_with_its_exit_code(self):
        job = FakeJob()
        record = self.phase('import sys; print("stage UnitTests failed"); sys.exit(37)', job)
        self.assertEqual(record['exitCode'], 37)
        self.assertTrue(record['observed'])
        self.assertFalse(record['timedOut'])
        self.assertTrue(job.closed)
        self.assertEqual(record['log']['bytes'], len('stage UnitTests failed' + os.linesep))

    def test_lingering_members_are_named_then_terminated(self):
        job = FakeJob(lingering=[{'pid': 4242, 'image': 'MSBuild.exe'}, {'pid': 4243, 'image': None}])
        record = self.phase('print(1)', job)
        self.assertEqual(record['exitCode'], 0)
        self.assertEqual(record['lingeringAtExit'], ['MSBuild.exe', 'unknown'])
        self.assertEqual(record['lingeringCount'], 2)
        self.assertEqual(job.terminated, 1)
        self.assertTrue(record['ownedCleanupComplete'])
        self.assertTrue(record['observed'])

    def test_no_lingering_member_means_no_termination(self):
        job = FakeJob()
        record = self.phase('print(1)', job)
        self.assertEqual(job.terminated, 0)
        self.assertEqual(record['lingeringCount'], 0)

    def test_members_that_never_leave_make_the_phase_unobserved(self):
        job = FakeJob(lingering=[{'pid': 4242, 'image': 'testhost.exe'}], stuck=True)
        record = self.phase('print(1)', job)
        self.assertFalse(record['ownedCleanupComplete'])
        self.assertFalse(record['observed'])

    def test_a_command_past_its_window_is_stopped_and_marked(self):
        job = FakeJob()
        started = time.monotonic()
        record = self.phase('import time; time.sleep(60)', job, seconds=0.5)
        self.assertTrue(record['timedOut'])
        self.assertIsNotNone(record['exitCode'])
        self.assertGreaterEqual(job.terminated, 1)
        self.assertLess(time.monotonic() - started, 20)

    def test_a_log_past_its_bound_stops_the_phase_while_it_runs(self):
        job = FakeJob()
        started = time.monotonic()
        code = 'import sys,time; sys.stdout.write("x" * 4096); sys.stdout.flush(); time.sleep(60)'
        record = self.phase(code, job, limits=dict(LIMITS, logBytes=1024))
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual([row['type'] for row in record['errors']], ['LogBound'])
        self.assertFalse(record['timedOut'])
        self.assertFalse(record['observed'])
        self.assertGreaterEqual(job.terminated, 1)

    def test_a_log_at_its_bound_is_a_near_miss(self):
        job = FakeJob()
        record = self.phase('import sys; sys.stdout.write("x" * 1024)', job, limits=dict(LIMITS, logBytes=1024))
        self.assertEqual(record['errors'], [])
        self.assertTrue(record['observed'])

    def test_a_spawn_failure_is_an_error_not_an_outcome(self):
        class Broken(FakeJob):
            def spawn(self, *args):
                raise OSError('no such program')
        job = Broken()
        record = self.phase('print(1)', job)
        self.assertIsNone(record['exitCode'])
        self.assertFalse(record['observed'])
        self.assertTrue(job.closed)
        self.assertEqual(record['errors'][0]['type'], 'OSError')


class Phases(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        self.work = self.root / 'work'
        self.source.mkdir()
        (self.work / 'downloads').mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def profile(self, codes, kinds=None):
        changed = copy.deepcopy(PROFILE)
        for phase in changed['phases']:
            code = codes[phase['name']]
            phase['argv'] = ['{dotnet}', '-I', '-S', '-c', code] + [item for item in phase['argv'] if item.startswith('{') and item != '{dotnet}']
        changed['limits'] = LIMITS
        for key, body in (('publishedPackage', b'published-137'), ('fsharpCorePackage', b'core-137')):
            changed[key].update(bytes=len(body), sha256=controller.sha256(body))
        return changed

    def observation_inputs(self, core=b'core-137'):
        (self.work / 'downloads' / PROFILE['publishedPackage']['file']).write_bytes(b'published-137')
        path = controller.fsharp_core_cache_path(self.work, PROFILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(core)

    def package(self):
        path = self.source / 'artifacts' / 'package' / 'release' / PROFILE['publishedPackage']['file']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'built')

    def run_all(self, profile, window, factory=FakeJob):
        return controller.run_phases(profile, self.source, self.work, window, factory, dict(os.environ), Path(sys.executable),
                                     poll=0.2)

    def snapshot(self, row):
        return json.loads((self.work / row['outputsAfter']['file']).read_text())

    def test_separate_pack_runs_only_when_the_pipeline_left_no_package(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'import sys; sys.exit(1)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        phases = {row['name']: row for row in result['phases']}
        self.assertEqual(phases['default-pipeline']['exitCode'], 1)
        self.assertTrue(phases['separate-pack']['ran'])
        self.assertEqual(phases['separate-pack']['kind'], 'separate-facet')
        self.assertEqual(phases['package-signatures']['reason'], 'input-absent')
        # Every phase that ran was observed, but the signature evidence is missing.
        self.assertTrue(result['allRanPhasesObserved'])
        self.assertFalse(result['requiredPhasesObserved'])
        self.assertEqual(result['requiredEvidenceMissing'], ['package-signatures'])
        self.assertFalse(result['originalCommandExhausted'])
        self.assertTrue(result['complete'])

    def test_a_failed_init_stops_the_pipeline_as_the_original_workflow_does(self):
        self.observation_inputs()
        codes = {'init': 'import sys; sys.exit(1)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        phases = {row['name']: row for row in result['phases']}
        self.assertEqual(phases['init']['exitCode'], 1)
        self.assertEqual(phases['default-pipeline']['reason'], 'init-failed')
        self.assertEqual(phases['separate-pack']['reason'], 'init-failed')
        self.assertTrue(phases['package-signatures']['ran'])
        self.assertTrue(result['requiredPhasesObserved'])

    def test_a_restored_package_other_than_the_selected_one_is_not_verified(self):
        self.package()
        self.observation_inputs(core=b'core-138')
        codes = {'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)', 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        row = {r['name']: r for r in result['phases']}['package-signatures']
        self.assertEqual(row['reason'], 'input-differs-from-selected')
        self.assertEqual(row['inputs'], ['{fsharpCorePackage}'])
        self.assertFalse(result['requiredPhasesObserved'])

    def test_an_interrupted_snapshot_keeps_the_phase_outcome(self):
        class Interrupted(BaseException):
            pass

        def interrupted(source, limits):
            raise Interrupted()
        original = controller.output_snapshot
        controller.output_snapshot = interrupted
        codes = {'init': 'import sys; sys.exit(7)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        try:
            with self.assertRaises(Interrupted):
                self.run_all(self.profile(codes), 60)
        finally:
            controller.output_snapshot = original
        saved = json.loads((self.work / 'run.json').read_text())
        self.assertFalse(saved['complete'])
        self.assertEqual([(row['name'], row['exitCode']) for row in saved['phases']], [('init', 7)])

    def test_run_json_is_written_after_each_phase(self):
        seen = []

        def factory():
            path = self.work / 'run.json'
            seen.append(json.loads(path.read_text())['phases'] if path.exists() else None)
            return FakeJob()
        codes = {'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)', 'package-signatures': 'print(3)'}
        self.run_all(self.profile(codes), 60, factory=factory)
        self.assertIsNone(seen[0])
        self.assertEqual([row['name'] for row in seen[1]], ['init'])
        self.assertFalse(json.loads((self.work / 'run.json').read_text())['phases'][0].get('outputsAfter') is None)

    def test_snapshots_tell_fallback_outputs_from_pipeline_outputs(self):
        made = ('from pathlib import Path; p = Path("artifacts/package/release/fantomas.8.0.7.nupkg"); '
                'p.parent.mkdir(parents=True); p.write_bytes(b"fallback-137")')
        codes = {'init': 'print(0)', 'default-pipeline': 'import sys; sys.exit(1)', 'separate-pack': made,
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        phases = {row['name']: row for row in result['phases']}
        self.assertIsNone(self.snapshot(phases['default-pipeline'])['package'])
        self.assertEqual([row['path'] for row in self.snapshot(phases['separate-pack'])['package']],
                         ['release/fantomas.8.0.7.nupkg'])
        self.assertNotIn('outputsAfter', phases['package-signatures'])

    def test_a_fallback_reaching_the_window_end_is_not_original_exhaustion(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'import sys; sys.exit(1)', 'separate-pack': 'import time; time.sleep(60)',
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 3)
        phases = {row['name']: row for row in result['phases']}
        self.assertTrue(phases['separate-pack']['timedOut'])
        self.assertTrue(phases['separate-pack']['stoppedAtWindowEnd'])
        self.assertFalse(result['originalCommandExhausted'])
        self.assertEqual(phases['package-signatures']['reason'], 'window-used')
        self.assertIn('package-signatures', result['requiredEvidenceMissing'])

    def test_nothing_but_originals_runs_after_an_unobserved_original(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)', 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60, factory=lambda: FakeJob(lingering=[{'pid': 9, 'image': 'x'}], stuck=True))
        phases = {row['name']: row for row in result['phases']}
        self.assertFalse(phases['init']['observed'])
        self.assertEqual(phases['default-pipeline']['reason'], 'an-original-phase-was-not-observed')
        self.assertEqual(phases['separate-pack']['reason'], 'an-original-phase-was-not-observed')
        self.assertFalse(result['allRanPhasesObserved'])
        self.assertFalse(result['requiredPhasesObserved'])

    def test_separate_pack_is_skipped_when_the_pipeline_packed(self):
        self.package()
        codes = {'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)', 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        phases = {row['name']: row for row in result['phases']}
        self.assertFalse(phases['separate-pack']['ran'])
        self.assertEqual(phases['separate-pack']['reason'], 'default-pipeline-produced-the-package')

    def test_observation_runs_when_both_packages_exist_and_records_placeholders_not_paths(self):
        self.package()
        self.observation_inputs()
        codes = {'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)', 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 60)
        row = {r['name']: r for r in result['phases']}['package-signatures']
        self.assertTrue(row['ran'])
        self.assertEqual(row['argv'][-2:], ['{publishedPackage}', '{fsharpCorePackage}'])

    def test_the_window_end_stops_the_pipeline_and_counts_as_exhaustion(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'import time; time.sleep(60)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 2)
        phases = {row['name']: row for row in result['phases']}
        self.assertTrue(phases['default-pipeline']['timedOut'])
        self.assertTrue(phases['default-pipeline']['stoppedAtWindowEnd'])
        self.assertTrue(result['originalCommandExhausted'])
        self.assertEqual(phases['separate-pack']['reason'], 'window-exhausted')
        self.assertEqual(phases['package-signatures']['reason'], 'window-exhausted')

    def test_a_window_stop_whose_termination_is_not_confirmed_credits_no_exhaustion(self):
        class Unkillable(FakeJob):
            """terminate() reports success but the command keeps running, so its exit is never observed."""
            def terminate(self, code=1):
                self.terminated += 1
        class Stuck(FakeJob):
            def __init__(self):
                super().__init__(lingering=[{'pid': 4242, 'image': 'MSBuild.exe'}], stuck=True)
        codes = {'init': 'print(0)', 'default-pipeline': 'import time; time.sleep(60)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        for factory in (Unkillable, Stuck):
            self.work = self.root / ('work-' + factory.__name__)
            (self.work / 'downloads').mkdir(parents=True)
            jobs = []
            def make(factory=factory):
                # init (the first job) ends normally; only the pipeline's stop goes unconfirmed.
                jobs.append(factory() if len(jobs) == 1 else FakeJob())
                return jobs[-1]
            try:
                result = self.run_all(self.profile(codes), 2, factory=make)
            finally:
                for job in jobs:
                    if job.process is not None and job.process.poll() is None:
                        job.process.kill()
                        job.process.wait()
            phases = {row['name']: row for row in result['phases']}
            pipeline = phases['default-pipeline']
            self.assertTrue(pipeline['timedOut'], factory.__name__)
            self.assertFalse(pipeline['observed'], factory.__name__)
            self.assertFalse(pipeline['stoppedAtWindowEnd'], factory.__name__)
            self.assertTrue(pipeline['windowEndStopUnconfirmed'], factory.__name__)
            self.assertFalse(result['originalCommandExhausted'], factory.__name__)
            # The later phases are missing evidence, not outcomes of a measured exhaustion.
            self.assertIn(phases['separate-pack']['reason'], controller.MISSING_SKIPS, factory.__name__)
            self.assertIn('default-pipeline', result['requiredEvidenceMissing'], factory.__name__)

    def test_a_window_stop_whose_snapshot_fails_credits_no_exhaustion(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'import time; time.sleep(60)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        original = controller.output_snapshot
        def snapshot(source, limits):
            if (self.work / 'snapshots' / 'init.json').exists():
                raise controller.Refused('catalog exceeds catalogFiles')
            return original(source, limits)
        controller.output_snapshot = snapshot
        try:
            result = self.run_all(self.profile(codes), 2)
        finally:
            controller.output_snapshot = original
        phases = {row['name']: row for row in result['phases']}
        pipeline = phases['default-pipeline']
        self.assertEqual((pipeline['timedOut'], pipeline['observed'], pipeline['stoppedAtWindowEnd'], pipeline['windowEndStopUnconfirmed']),
                         (True, False, False, True))
        self.assertFalse(result['originalCommandExhausted'])
        self.assertNotEqual(phases['separate-pack']['reason'], 'window-exhausted')
        self.assertIn('default-pipeline', result['requiredEvidenceMissing'])
        saved = json.loads((self.work / 'run.json').read_text())
        self.assertFalse(saved['originalCommandExhausted'])

    def test_a_confirmed_window_stop_is_not_marked_unconfirmed(self):
        codes = {'init': 'print(0)', 'default-pipeline': 'import time; time.sleep(60)', 'separate-pack': 'print(2)',
                 'package-signatures': 'print(3)'}
        result = self.run_all(self.profile(codes), 2)
        pipeline = {row['name']: row for row in result['phases']}['default-pipeline']
        self.assertEqual((pipeline['observed'], pipeline['stoppedAtWindowEnd'], pipeline['windowEndStopUnconfirmed']), (True, True, False))
        self.assertTrue(result['originalCommandExhausted'])

    def test_an_observation_capped_below_the_window_is_not_exhaustion(self):
        self.package()
        self.observation_inputs()
        profile = self.profile({'init': 'print(0)', 'default-pipeline': 'print(1)', 'separate-pack': 'print(2)',
                                'package-signatures': 'import time; time.sleep(60)'})
        profile['phases'][3]['maxSeconds'] = 1
        result = self.run_all(profile, 60)
        row = {r['name']: r for r in result['phases']}['package-signatures']
        self.assertTrue(row['timedOut'])
        self.assertFalse(row['stoppedAtWindowEnd'])
        self.assertFalse(result['originalCommandExhausted'])


class Outcomes(unittest.TestCase):
    CLASSIC = ('Passed!  - Failed:     0, Passed:  2471, Skipped:     3, Total:  2474, Duration: 41 s - '
               'D:\\a\\x\\artifacts\\bin\\Fantomas.Core.Tests\\release\\Fantomas.Core.Tests.dll (net10.0)')

    def test_classic_and_terminal_logger_summaries_are_read_after_stripping_colour(self):
        text = '\x1b[32m' + self.CLASSIC + '\x1b[0m\nFailed!  - Failed:     2, Passed:    17, Skipped:     0, Total:    19, ' \
               'Duration: 3 s - /a/Fantomas.Client.Tests.dll (net10.0)\n\x1b]9;4;0;\x07Test summary: total: 2493, failed: 2, ' \
               'succeeded: 2488, skipped: 3, duration: 52.1s\n'
        value = controller.test_outcomes(text)
        self.assertTrue(value['parsed'])
        self.assertEqual([row['assembly'] for row in value['assemblies']], ['Fantomas.Core.Tests.dll', 'Fantomas.Client.Tests.dll'])
        self.assertEqual(value['assemblies'][0]['passed'], 2471)
        self.assertEqual(value['assemblies'][1]['failed'], 2)
        self.assertEqual(value['summaries'], [{'total': 2493, 'failed': 2, 'succeeded': 2488, 'skipped': 3}])

    def test_a_log_without_summaries_is_unparsed_not_passing(self):
        value = controller.test_outcomes('Build succeeded.\n  Passed: 5\n')
        self.assertFalse(value['parsed'])

    def test_counts_that_do_not_add_up_are_refused(self):
        with self.assertRaisesRegex(controller.Refused, 'add up'):
            controller.test_outcomes(self.CLASSIC.replace('Total:  2474', 'Total:  2475'))

    def test_a_passed_result_with_failures_is_refused(self):
        with self.assertRaisesRegex(controller.Refused, 'disagrees'):
            controller.test_outcomes(self.CLASSIC.replace('Failed:     0, Passed:  2471', 'Failed:     1, Passed:  2470'))


def write_package(path, members):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, 'w') as archive:
        for name, body in members.items():
            archive.writestr(name, body)


class Packages(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_member_comparison_separates_volatile_from_substantive_members(self):
        common = {'tools/net10.0/any/Fantomas.Core.dll': b'core-137', 'fantomas.nuspec': b'<package/>'}
        write_package(self.root / 'built.nupkg', {**common, '[Content_Types].xml': b'a',
                                                  'package/services/metadata/core-properties/1.psmdcp': b'x'})
        write_package(self.root / 'published.nupkg', {**common, '[Content_Types].xml': b'b', '.signature.p7s': b'sig',
                                                      'package/services/metadata/core-properties/2.psmdcp': b'y'})
        value = controller.compare_packages(self.root / 'built.nupkg', self.root / 'published.nupkg')
        self.assertFalse(value['wholeFileEqual'])
        self.assertTrue(value['substantiveAllIdentical'])
        self.assertEqual(value['substantiveMembers'], 2)
        relations = {row['member']: row['relation'] for row in value['members']}
        self.assertEqual(relations['.signature.p7s'], 'only-published')

    def test_a_changed_assembly_is_a_substantive_difference(self):
        write_package(self.root / 'built.nupkg', {'tools/Fantomas.Core.dll': b'core-137'})
        write_package(self.root / 'published.nupkg', {'tools/Fantomas.Core.dll': b'core-138'})
        value = controller.compare_packages(self.root / 'built.nupkg', self.root / 'published.nupkg')
        self.assertFalse(value['substantiveAllIdentical'])
        self.assertEqual(value['members'][0]['relation'], 'different')

    def test_generated_documents_match_only_the_projected_crlf_bytes(self):
        expected = PROFILE['generatedDocuments']
        body = self.projection()
        self.assertEqual(len(body), expected['projectedBytes'])
        obj = self.root / 'artifacts' / 'obj'
        for project, content in (('Fantomas.Core', body), ('Fantomas.FCS', body.replace(b'\r\n', b'\n')),
                                 ('Fantomas', b'other')):
            path = obj / project / 'release' / (expected['fileName'] if project != 'Fantomas' else '.NETCoreApp,Version=v10.0.AssemblyAttributes.fs')
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
        value = controller.generated_documents(self.root, expected)
        self.assertEqual(value['matchedProjects'], ['Fantomas.Core'])
        rows = {row['project']: row for row in value['documents']}
        self.assertFalse(rows['Fantomas.FCS']['matchesProjection'])
        self.assertNotIn('matchesProjection', rows['Fantomas'])

    @staticmethod
    def projection():
        indent = ' ' * 16
        return ('namespace Microsoft.BuildSettings\r\n' + indent + '[<System.Runtime.Versioning.TargetFrameworkAttribute('
                '".NETStandard,Version=v2.0", FrameworkDisplayName=".NET Standard 2.0")>]\r\n' + indent + 'do ()\r\n').encode()


class Archives(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def zip(self, members, symlink=None):
        path = self.root / 'sdk.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            for name, body in members.items():
                info = zipfile.ZipInfo(name)
                # ZipInfo turns a backslash into "/" on Windows; store the raw name the test means.
                info.filename = name
                archive.writestr(info, body)
            if symlink:
                info = zipfile.ZipInfo(symlink)
                info.external_attr = (0o120777 << 16)
                archive.writestr(info, 'target')
        return path

    def test_a_regular_sdk_layout_extracts(self):
        path = self.zip({'dotnet.exe': b'host', 'sdk/11.0.100-rc.1.26425.128/dotnet.dll': b'sdk', 'LICENSE.txt': b'MIT'})
        self.assertEqual(controller.safe_extract(path, self.root / 'out', 10), 3)
        self.assertEqual((self.root / 'out' / 'sdk' / '11.0.100-rc.1.26425.128' / 'dotnet.dll').read_bytes(), b'sdk')

    def test_escaping_absolute_backslash_and_link_entries_are_refused(self):
        for index, members in enumerate(({'../outside.txt': b'x'}, {'/abs.txt': b'x'}, {'sdk\\x.dll': b'x'}, {'C:/x.dll': b'x'})):
            path = self.zip(members)
            with self.assertRaisesRegex(controller.Refused, 'escapes'):
                controller.safe_extract(path, self.root / ('out%d' % index), 10)
            path.unlink()
        path = self.zip({'sdk/x.dll': b'x'})
        self.assertEqual(controller.safe_extract(path, self.root / 'near-miss', 10), 1)
        path.unlink()
        path = self.zip({'dotnet.exe': b'host'}, symlink='sdk/link')
        with self.assertRaisesRegex(controller.Refused, 'not a file'):
            controller.safe_extract(path, self.root / 'link-out', 10)

    def test_an_entry_count_beyond_the_bound_is_refused(self):
        path = self.zip({'a': b'1', 'b': b'2'})
        with self.assertRaisesRegex(controller.Refused, 'bound'):
            controller.safe_extract(path, self.root / 'out', 1)

    def test_catalog_refuses_absent_roots_and_links(self):
        with self.assertRaisesRegex(controller.Refused, 'absent'):
            controller.catalog(self.root / 'missing', 10)
        (self.root / 'tree').mkdir()
        (self.root / 'tree' / 'a.txt').write_bytes(b'137.75')
        self.assertEqual(controller.catalog(self.root / 'tree', 10)[0]['bytes'], 6)
        if hasattr(os, 'symlink') and sys.platform != 'win32':
            os.symlink(self.root / 'tree' / 'a.txt', self.root / 'tree' / 'b.txt')
            with self.assertRaisesRegex(controller.Refused, 'regular'):
                controller.catalog(self.root / 'tree', 10)
            os.unlink(self.root / 'tree' / 'b.txt')
            os.symlink(self.root, self.root / 'tree' / 'dir')
            with self.assertRaisesRegex(controller.Refused, 'link'):
                controller.catalog(self.root / 'tree', 10)


class ImageRuntimes(unittest.TestCase):
    SPEC = {'directories': ['shared', 'packs'], 'belowMajor': 11}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.image = self.root / 'image'
        for relative in ('shared/Microsoft.NETCore.App/8.0.22/a.dll', 'shared/Microsoft.NETCore.App/10.0.3/b.dll',
                         'shared/Microsoft.NETCore.App/11.0.0/c.dll', 'shared/Microsoft.NETCore.App/notes/d.txt',
                         'packs/Microsoft.NETCore.App.Ref/10.0.3/ref/e.dll', 'sdk/10.0.100/f.dll', 'host/fxr/10.0.3/g.dll'):
            (self.image / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.image / relative).write_bytes(relative.encode())
        self.sdk = self.root / 'sdk'
        (self.sdk / 'shared' / 'Microsoft.NETCore.App' / '11.0.0-rc.1.26425.128').mkdir(parents=True)

    def tearDown(self):
        self.temporary.cleanup()

    def test_runtimes_and_packs_below_the_selected_major_are_admitted_and_nothing_else(self):
        rows = controller.admit_image_runtimes(self.image, self.sdk, self.SPEC)
        self.assertEqual([row['directory'] for row in rows], ['shared/Microsoft.NETCore.App/10.0.3', 'shared/Microsoft.NETCore.App/8.0.22',
                                                              'packs/Microsoft.NETCore.App.Ref/10.0.3'])
        self.assertTrue((self.sdk / 'shared' / 'Microsoft.NETCore.App' / '10.0.3' / 'b.dll').is_file())
        self.assertFalse((self.sdk / 'shared' / 'Microsoft.NETCore.App' / '11.0.0').exists())
        self.assertFalse((self.sdk / 'sdk').exists())
        self.assertFalse((self.sdk / 'host').exists())
        self.assertEqual(rows[0]['files'], 1)

    def test_an_admitted_version_that_would_replace_a_selected_member_is_refused(self):
        (self.sdk / 'packs' / 'Microsoft.NETCore.App.Ref' / '10.0.3').mkdir(parents=True)
        with self.assertRaisesRegex(controller.Refused, 'replace'):
            controller.admit_image_runtimes(self.image, self.sdk, self.SPEC)

    def test_an_image_without_admissible_runtimes_is_refused(self):
        with self.assertRaisesRegex(controller.Refused, 'absent'):
            controller.admit_image_runtimes(self.root / 'missing', self.sdk, self.SPEC)
        with self.assertRaisesRegex(controller.Refused, 'No runner image runtime'):
            controller.admit_image_runtimes(self.image, self.sdk, dict(self.SPEC, belowMajor=8))


class RunBinding(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / 'work').mkdir()
        (self.root / 'source').mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def run_with(self, prepared):
        (self.root / 'work' / 'prepare.json').write_text(json.dumps(prepared))
        arguments = type('A', (), {'profile': str(PROFILE_PATH), 'source': str(self.root / 'source'), 'work': str(self.root / 'work')})
        return controller.run(arguments, job_factory=FakeJob)

    def test_a_profile_changed_after_preparation_is_refused(self):
        with self.assertRaisesRegex(controller.Refused, 'prepared profile'):
            self.run_with({'profileSha256': '0' * 64, 'source': str((self.root / 'source').resolve()), 'checkout': {}})

    def test_another_source_than_the_prepared_one_is_refused(self):
        digest = controller.sha256(PROFILE_PATH.read_bytes())
        with self.assertRaisesRegex(controller.Refused, 'prepared checkout'):
            self.run_with({'profileSha256': digest, 'source': str(self.root / 'other'), 'checkout': {}})


class Capture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        self.work = self.root / 'work'
        (self.source / 'artifacts' / 'bin' / 'Fantomas.Core' / 'release').mkdir(parents=True)
        (self.source / 'artifacts' / 'bin' / 'Fantomas.Core' / 'release' / 'Fantomas.Core.dll').write_bytes(b'core-137')
        (self.source / 'LICENSE.md').write_bytes(b'Apache')
        (self.source / '.deps' / 'abc' / 'src' / 'Compiler').mkdir(parents=True)
        (self.source / '.deps' / 'abc' / 'src' / 'Compiler' / 'lex.fsl').write_bytes(b'lexer')
        # Near miss: a directory named like the old guess is not the Init output.
        (self.source / 'deps').mkdir()
        (self.source / 'deps' / 'unrelated.txt').write_bytes(b'x')
        write_package(self.source / 'artifacts' / 'package' / 'release' / 'fantomas.8.0.7.nupkg',
                      {'tools/Fantomas.Core.dll': b'core-137', 'LICENSE.md': b'Apache'})
        write_package(self.work / 'downloads' / 'fantomas.8.0.7.nupkg',
                      {'tools/Fantomas.Core.dll': b'core-137', 'LICENSE.md': b'Apache', '.signature.p7s': b's'})
        obj = self.source / 'artifacts' / 'obj' / 'Fantomas.Core' / 'release'
        obj.mkdir(parents=True)
        (obj / PROFILE['generatedDocuments']['fileName']).write_bytes(Packages.projection())
        (self.work / 'logs').mkdir()
        (self.work / 'logs' / 'default-pipeline.log').write_bytes(Outcomes.CLASSIC.encode() + b'\n')
        (self.work / 'snapshots').mkdir()
        snapshot = self.work / 'snapshots' / 'default-pipeline.json'
        snapshot.write_text(json.dumps(controller.output_snapshot(self.source, LIMITS)))
        run_record = {'phases': [{'name': row['name'], 'ran': row['name'] == 'default-pipeline', 'reason': None,
                                  'log': controller.file_identity(self.work / 'logs' / 'default-pipeline.log'),
                                  'outputsAfter': {'file': 'snapshots/default-pipeline.json', **controller.file_identity(snapshot)}}
                                 for row in PROFILE['phases']], 'originalCommandExhausted': False, 'complete': True}
        (self.work / 'run.json').write_text(json.dumps(run_record))

    def tearDown(self):
        self.temporary.cleanup()

    def capture(self):
        arguments = type('A', (), {'profile': str(PROFILE_PATH), 'source': str(self.source), 'work': str(self.work),
                                   'out': str(self.root / 'capture')})
        self.assertEqual(controller.capture(arguments), 0)
        return json.loads((self.root / 'capture' / 'receipt.json').read_text())

    def verify(self):
        arguments = type('A', (), {'profile': str(PROFILE_PATH), 'capture': str(self.root / 'capture')})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            controller.verify_capture(arguments)
        return json.loads(output.getvalue())

    def test_capture_records_what_exists_and_names_what_is_missing(self):
        receipt = self.capture()
        self.assertEqual(receipt['generatedDocuments']['matchedProjects'], ['Fantomas.Core'])
        self.assertTrue(receipt['packageComparison']['substantiveAllIdentical'])
        self.assertEqual(receipt['tests']['default-pipeline']['assemblies'][0]['passed'], 2471)
        self.assertEqual([row['path'] for row in receipt['initDownloads']], ['abc/src/Compiler/lex.fsl'])
        self.assertTrue((self.root / 'capture' / 'init-downloads' / 'abc' / 'src' / 'Compiler' / 'lex.fsl').is_file())
        self.assertEqual(receipt['phaseSnapshots'][0]['file'], 'default-pipeline.json')
        self.assertEqual(receipt['compileOutputs'][0]['bytes'], 8)
        self.assertIn({'path': 'LICENSE.md', 'bytes': 6, 'sha256': controller.sha256(b'Apache')}, receipt['notices'])
        missing = sorted(row['section'] for row in receipt['errors'])
        self.assertEqual(missing, ['fsharpCoreRestored', 'prepare'])
        self.assertIsNone(receipt['prepare'])
        summary = self.verify()
        self.assertEqual(summary['captureErrors'], ['prepare', 'fsharpCoreRestored'])
        self.assertTrue(summary['packageComparison']['substantiveAllIdentical'])

    def test_a_changed_captured_member_is_refused(self):
        self.capture()
        log = self.root / 'capture' / 'logs' / 'default-pipeline.log'
        log.write_bytes(log.read_bytes().replace(b'2471', b'2472'))
        with self.assertRaisesRegex(controller.Refused, 'manifest'):
            self.verify()

    def test_a_changed_snapshot_is_refused_even_with_a_matching_manifest(self):
        self.capture()
        snapshot = self.root / 'capture' / 'snapshots' / 'default-pipeline.json'
        snapshot.write_text(snapshot.read_text().replace('Fantomas.Core', 'Fantomas.Kore'))
        manifest = json.loads((self.root / 'capture' / 'manifest.json').read_text())
        for row in manifest['files']:
            if row['path'] == 'snapshots/default-pipeline.json':
                row.update(controller.file_identity(snapshot))
        (self.root / 'capture' / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(controller.Refused, 'snapshot differs'):
            self.verify()

    def test_a_claimed_document_match_without_its_bytes_is_refused(self):
        self.capture()
        receipt_path = self.root / 'capture' / 'receipt.json'
        receipt = json.loads(receipt_path.read_text())
        receipt['generatedDocuments']['matchedProjects'] = ['Fantomas.Core', 'Fantomas.FCS']
        receipt_path.write_text(json.dumps(receipt))
        manifest = json.loads((self.root / 'capture' / 'manifest.json').read_text())
        for row in manifest['files']:
            if row['path'] == 'receipt.json':
                row.update(controller.file_identity(receipt_path))
        (self.root / 'capture' / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(controller.Refused, 'Matched projects differ'):
            self.verify()

    def test_an_interrupted_run_is_reported_incomplete_not_refused(self):
        run_record = json.loads((self.work / 'run.json').read_text())
        run_record['phases'] = run_record['phases'][:2]
        run_record['complete'] = False
        (self.work / 'run.json').write_text(json.dumps(run_record))
        self.capture()
        self.assertFalse(self.verify()['runComplete'])

    def test_a_restored_fsharp_core_other_than_the_selected_package_is_an_error(self):
        core = controller.fsharp_core_cache_path(self.work, PROFILE)
        core.parent.mkdir(parents=True)
        core.write_bytes(b'not-the-selected-core')
        receipt = self.capture()
        self.assertIsNone(receipt['fsharpCoreRestored'])
        self.assertIn('differs from the selected package', [row['message'] for row in receipt['errors']
                                                            if row['section'] == 'fsharpCoreRestored'][0])

    def test_an_unbounded_capture_is_never_exposed_for_upload(self):
        self.capture()
        written = len(json.loads((self.root / 'capture' / 'manifest.json').read_text())['files'])
        shutil.rmtree(self.root / 'capture')
        profile = json.loads(PROFILE_PATH.read_text())
        # Exactly the members before the manifest: the manifest itself is the one too many.
        profile['limits']['captureFiles'] = written
        changed = self.root / 'profile.json'
        changed.write_text(json.dumps(profile))
        arguments = type('A', (), {'profile': str(changed), 'source': str(self.source), 'work': str(self.work),
                                   'out': str(self.root / 'capture')})
        original = controller.load_profile
        controller.load_profile = lambda path: (profile, controller.sha256(changed.read_bytes()))
        try:
            with self.assertRaisesRegex(controller.Refused, 'file bound'):
                controller.capture(arguments)
        finally:
            controller.load_profile = original
        self.assertFalse((self.root / 'capture').exists())
        self.assertTrue((self.root / 'capture.partial').exists())

    def test_a_capture_that_drops_a_phase_is_refused(self):
        run_record = json.loads((self.work / 'run.json').read_text())
        run_record['phases'] = run_record['phases'][:-1]
        (self.work / 'run.json').write_text(json.dumps(run_record))
        self.capture()
        with self.assertRaisesRegex(controller.Refused, 'every phase'):
            self.verify()


class Cleanup(unittest.TestCase):
    """Cleanup removes the trees it is named, never a tree a link or junction in their place points to.

    The links are junctions on the Windows carrier runner, so these controls exercise a real junction there."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.outside = self.root / 'outside'
        self.outside.mkdir()
        (self.outside / 'keep.txt').write_text('outside-sentinel-4127')

    def tearDown(self):
        self.temporary.cleanup()

    def cleanup(self, work, source=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = controller.main(['cleanup', '--work', str(work)] + (['--source', str(source)] if source else []))
        return code, json.loads(output.getvalue())

    @staticmethod
    def link_directory(link, target):
        """A junction on Windows, which needs no symlink privilege on the runner; a symbolic link elsewhere."""
        if sys.platform == 'win32':
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)

    def tree(self, name):
        folder = self.root / name
        (folder / 'nested').mkdir(parents=True)
        (folder / 'nested' / 'member.bin').write_bytes(b'member-7731')
        return folder

    def test_a_linked_root_is_refused_and_its_target_survives(self):
        work = self.root / 'work'
        self.link_directory(work, self.outside)
        source = self.tree('source')
        code, result = self.cleanup(work, source)
        self.assertEqual(code, 2)
        self.assertIn('link or junction', result['refused']['work'])
        self.assertEqual((result['removed']['work'], result['removed']['source']), (False, True))
        self.assertEqual((self.outside / 'keep.txt').read_text(), 'outside-sentinel-4127')
        self.assertTrue(controller.redirected(os.lstat(work)))
        self.assertFalse(os.path.lexists(source))

    def test_a_reparse_point_is_redirected_even_when_its_mode_reads_as_a_directory(self):
        # The shape os.lstat reports for a Windows junction: a directory mode with the reparse attribute.
        class Junction:
            st_mode = 0o040755
            st_file_attributes = 0x10 | 0x400

        class Plain:
            st_mode = 0o040755
            st_file_attributes = 0x10
        self.assertTrue(controller.redirected(Junction()))
        self.assertFalse(controller.redirected(Plain()))

    def test_a_root_that_is_not_a_directory_is_refused(self):
        work = self.root / 'work'
        work.write_text('not-a-tree')
        code, result = self.cleanup(work)
        self.assertEqual(code, 2)
        self.assertIn('not a directory', result['refused']['work'])
        self.assertTrue(work.is_file())

    def test_a_real_root_is_removed_without_following_a_link_inside_it(self):
        work = self.tree('work')
        self.link_directory(work / 'nested' / 'escape', self.outside)
        code, result = self.cleanup(work)
        self.assertEqual((code, result), (0, {'removed': {'work': True, 'source': None}, 'refused': {}}))
        self.assertFalse(os.path.lexists(work))
        self.assertEqual((self.outside / 'keep.txt').read_text(), 'outside-sentinel-4127')

    def test_a_link_reported_to_the_error_handler_is_removed_as_an_entry(self):
        # Python 3.12 on Windows reports a junction inside the tree to the handler instead of removing it.
        work = self.tree('work')
        escape = work / 'nested' / 'escape'
        self.link_directory(escape, self.outside)
        real, seen = shutil.rmtree, []

        def reporting(path, onerror):
            onerror(os.path.islink, str(escape), (OSError, OSError('Cannot call rmtree on a symbolic link'), None))
            seen.append(os.path.lexists(escape))
            real(path, onerror=onerror)
        with unittest.mock.patch.object(controller.shutil, 'rmtree', side_effect=reporting):
            code, result = self.cleanup(work)
        self.assertEqual((code, result['removed']['work'], seen), (0, True, [False]))
        self.assertEqual((self.outside / 'keep.txt').read_text(), 'outside-sentinel-4127')

    def test_a_real_root_below_a_linked_parent_is_removed(self):
        # Only the root's own entry decides; the runner's temporary folder may itself sit behind a link.
        parent = self.root / 'parent'
        self.link_directory(parent, self.outside)
        (self.outside / 'work').mkdir()
        (self.outside / 'work' / 'member.bin').write_bytes(b'member-7731')
        code, result = self.cleanup(parent / 'work')
        self.assertEqual((code, result['removed']['work']), (0, True))
        self.assertFalse(os.path.lexists(self.outside / 'work'))
        self.assertEqual((self.outside / 'keep.txt').read_text(), 'outside-sentinel-4127')

    def test_an_absent_root_is_already_removed(self):
        code, result = self.cleanup(self.root / 'absent')
        self.assertEqual((code, result['removed']['work']), (0, True))


@unittest.skipUnless(sys.platform == 'win32', 'Windows job objects exist only on the Windows carrier runner')
class WindowsJobControls(unittest.TestCase):
    def setUp(self):
        import winjob
        self.winjob = winjob
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_grandchild_left_running_is_a_member_until_the_job_is_terminated(self):
        job = self.winjob.WindowsJob()
        marker = self.root / 'grandchild.pid'
        code = ('import subprocess,sys;p=subprocess.Popen([sys.executable,"-I","-S","-c","import time;time.sleep(120)"]);'
                'open(sys.argv[1],"w").write(str(p.pid))')
        with open(self.root / 'log', 'xb') as log:
            process = job.spawn(python(code) + [str(marker)], self.root, dict(os.environ), log)
            process.wait(60)
        grandchild = int(marker.read_text())
        pids = [row['pid'] for row in job.members()]
        self.assertEqual(process.returncode, 0)
        self.assertIn(grandchild, pids)
        self.assertNotIn(process.pid, pids)
        job.terminate(1)
        self.assertTrue(controller.wait_empty(job, 30))
        job.close()

    def test_a_process_outside_the_job_is_not_a_member_and_survives(self):
        outsider = subprocess.Popen(python('import time; time.sleep(120)'))
        try:
            job = self.winjob.WindowsJob()
            with open(self.root / 'log', 'xb') as log:
                process = job.spawn(python('import time; time.sleep(120)'), self.root, dict(os.environ), log)
            self.assertEqual([row['pid'] for row in job.members()], [process.pid])
            job.terminate(1)
            self.assertTrue(controller.wait_empty(job, 30))
            job.close()
            self.assertIsNone(outsider.poll())
        finally:
            outsider.kill()
            outsider.wait(30)

    def test_closing_the_last_handle_kills_every_member(self):
        job = self.winjob.WindowsJob()
        with open(self.root / 'log', 'xb') as log:
            process = job.spawn(python('import time; time.sleep(120)'), self.root, dict(os.environ), log)
        job.close()
        self.assertIsNotNone(process.wait(30))

    def test_run_phase_with_the_real_job_records_a_lingering_grandchild(self):
        code = 'import subprocess,sys;subprocess.Popen([sys.executable,"-I","-S","-c","import time;time.sleep(120)"])'
        record = controller.run_phase('phase-one', python(code), self.root, dict(os.environ), self.root / 'phase.log', 60,
                                      self.winjob.WindowsJob, LIMITS)
        self.assertEqual(record['exitCode'], 0)
        self.assertEqual(record['lingeringCount'], 1)
        self.assertTrue(record['ownedCleanupComplete'])
        self.assertTrue(record['observed'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
