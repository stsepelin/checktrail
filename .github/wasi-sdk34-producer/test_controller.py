"""Synthetic controls for the WASI SDK 34 producer controller.

They run real child processes and real archives, never upstream code."""
import copy, hashlib, importlib.util, io, json, os, resource, shutil, signal, subprocess, sys, tarfile, tempfile, time, unittest, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_controller(folder=HERE):
    spec = importlib.util.spec_from_file_location('wasi34_controller_under_test', folder / 'controller.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = load_controller()


def tar_bytes(members, compression='gz'):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:' + compression) as archive:
        for name, kind, value in members:
            info = tarfile.TarInfo(name)
            if kind == 'dir':
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
            elif kind == 'link':
                info.type, info.linkname = tarfile.SYMTYPE, value
                archive.addfile(info)
            else:
                info.size, info.mode = len(value), 0o755 if kind == 'exec' else 0o644
                archive.addfile(info, io.BytesIO(value))
    return buffer.getvalue()


def budget_inputs(**override):
    value = {'budget': {'jobMinutes': 300, 'setupAllowanceSeconds': 180, 'preparationCeilingSeconds': 3600, 'minimumWindowSeconds': 3600,
                        'reserveSeconds': {'capture': 300, 'upload': 300, 'cleanup': 600, 'jobCompletion': 300}, 'finalizationReserveSeconds': 1500}}
    value['budget'].update(override)
    return value


class Budget(unittest.TestCase):
    def test_window_is_the_job_limit_minus_preparation_and_reserve(self):
        start = 1_700_000_137
        window = C.budget(budget_inputs(), start, start + 917)
        self.assertEqual(window['jobDeadlineEpoch'], start - 180 + 18000)
        self.assertEqual(window['windowEndEpoch'], start - 180 + 18000 - 1500)
        self.assertEqual(window['windowSeconds'], 18000 - 180 - 1500 - 917)
        self.assertEqual(window['preparationSeconds'], 917)

    def test_preparation_at_its_ceiling_still_opens_a_window(self):
        start = 1_700_000_137
        self.assertEqual(C.budget(budget_inputs(), start, start + 3600)['preparationSeconds'], 3600)
        with self.assertRaisesRegex(C.Refusal, 'Preparation exceeded'):
            C.budget(budget_inputs(), start, start + 3601)

    def test_a_job_limit_past_five_hours_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'five-hour'):
            C.budget(budget_inputs(jobMinutes=301), 1_700_000_000, 1_700_000_100)

    def test_reserve_parts_must_add_up(self):
        with self.assertRaisesRegex(C.Refusal, 'Reserve parts'):
            C.budget(budget_inputs(finalizationReserveSeconds=1499), 1_700_000_000, 1_700_000_100)

    def test_too_short_a_window_is_refused_not_measured(self):
        with self.assertRaisesRegex(C.Refusal, 'No admissible'):
            C.budget(budget_inputs(minimumWindowSeconds=18000), 1_700_000_000, 1_700_000_100)


def limits_without_process_cap():
    """The reused child limits, except the per-user process cap: a developer
    machine can already run close to 1024 processes, so a fork here could fail
    for reasons unrelated to the phase under test."""
    resource.setrlimit(resource.RLIMIT_NOFILE, (4096, 4096))
    resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 ** 3, 8 * 1024 ** 3))
    resource.setrlimit(resource.RLIMIT_CPU, (21600, 21600))


class Phases(unittest.TestCase):
    """Every fixture command ends on its own within seconds and writes a bounded amount,
    so one orphaned by a runner that dies abruptly cannot run on. Each also carries a
    per-test token, and cleanup kills the process group of any process still carrying
    it, including after a test error and for a descendant that left the launch group."""

    def setUp(self):
        self.token = 'wasi34-fixture-' + uuid.uuid4().hex
        self.temporary = tempfile.TemporaryDirectory()
        self.capture = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def sh(self, body):
        """A trailing `:` after a sleep keeps the shell running it from exec'ing that
        sleep, so a token-carrying shell stays in the group as long as the sleep does."""
        return ['/bin/sh', '-c', ': ' + self.fixture_token() + '; ' + body]

    def fixture_token(self):
        # Registered at the first launch, so a case that starts no process never scans the host.
        if not getattr(self, 'fixtures_armed', False):
            self.fixtures_armed = True
            self.addCleanup(self.kill_fixtures)
        return self.token

    def fixture_groups(self):
        scan = subprocess.run(['/bin/ps', '-axww', '-o', 'pid=,pgid=,command='], capture_output=True, text=True, timeout=10)
        if scan.returncode != 0:
            raise RuntimeError('Fixture process scan failed: ' + scan.stderr.strip()[:200])
        fields = (line.split(None, 2) for line in scan.stdout.splitlines())
        return {(int(row[0]), int(row[1])) for row in fields if len(row) == 3 and self.token in row[2]}

    def kill_fixtures(self):
        own, denied = os.getpgid(0), []
        for pid, group in self.fixture_groups():
            try:
                if group == own:
                    os.kill(pid, signal.SIGKILL)
                else:
                    os.killpg(group, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError as error:
                denied.append([pid, group, error.errno])
        # A killed process leaves the scan once it exits; one still listed survived cleanup.
        deadline, left = time.monotonic() + 5, self.fixture_groups()
        while left and time.monotonic() < deadline:
            time.sleep(0.05)
            left = self.fixture_groups()
        if left:
            raise RuntimeError('Fixture processes survived cleanup: ' + repr(sorted(left)) + ' denied ' + repr(denied))

    def assert_gone(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            # ps answers 1 with no output for a PID it cannot find; any other failure is not proof of absence.
            query = subprocess.run(['/bin/ps', '-o', 'stat=', '-p', str(pid)], capture_output=True, text=True, timeout=5)
            state = query.stdout.strip()
            if query.returncode == 1 and not state and not query.stderr.strip():
                return
            if query.returncode != 0:
                raise RuntimeError('Process query failed: ' + query.stderr.strip()[:200])
            if state.startswith('Z'):
                return
            time.sleep(0.05)
        self.fail('Group member %d survived fixture cleanup' % pid)

    def test_fixture_cleanup_kills_a_surviving_group(self):
        # The holder's own child carries no token, so only a kill of the whole group reaches it.
        holder = subprocess.Popen(self.sh('sleep 8 & echo $!; wait; :'), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  start_new_session=True)
        try:
            member = int(holder.stdout.readline())
            self.assertIn((holder.pid, holder.pid), self.fixture_groups())
            self.kill_fixtures()
            self.assertEqual(holder.wait(timeout=5), -signal.SIGKILL)
            self.assert_gone(member)
        finally:
            # Signal the group while the unreaped holder still reserves its ID; its child carries no token.
            if holder.returncode is None:
                try:
                    os.killpg(holder.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                holder.wait(timeout=5)
            holder.stdout.close()

    def test_fixture_cleanup_finds_a_descendant_after_its_leader_exits(self):
        holder = subprocess.Popen(self.sh('(sleep 8; :) & echo $!; exit 0'), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  start_new_session=True)
        try:
            member = int(holder.stdout.readline())
            self.assertEqual(holder.wait(timeout=5), 0)
            self.assertIn((member, holder.pid), self.fixture_groups())
            self.kill_fixtures()
            self.assert_gone(member)
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.wait(timeout=5)
            holder.stdout.close()

    def test_a_command_running_at_the_deadline_is_stopped_with_its_group(self):
        marker = self.capture / 'grandchild-survived'
        # Each member outlives the 1.5 s deadline by seconds; the marker is written only by one the cutoff missed.
        script = '{ sleep 8; :; } & (sleep 3; touch ' + str(marker) + ') & sleep 8; :'
        started = time.time()
        record = C.run_phase(self.capture, 'window-cutoff', self.sh(script), {'PATH': '/usr/bin:/bin'}, self.capture,
                             time.time() + 1.5, poll=0.2, limits=limits_without_process_cap)
        self.assertEqual(record['outcome'], 'deadline-reached-while-running')
        self.assertTrue(record['ownedProcessCleanup']['complete'])
        self.assertLess(time.time() - started, 15)
        time.sleep(3.5)
        self.assertFalse(marker.exists(), 'a group member outlived the cutoff')
        self.assertEqual(json.loads((self.capture / 'window-cutoff.json').read_text())['outcome'], 'deadline-reached-while-running')

    def test_a_command_finishing_before_the_deadline_is_not_a_cutoff(self):
        record = C.run_phase(self.capture, 'quick', self.sh('echo original-output-4127'), {'PATH': '/usr/bin:/bin'}, self.capture,
                             time.time() + 20, poll=0.2, limits=limits_without_process_cap)
        self.assertEqual((record['outcome'], record['exitCode']), ('exited-zero', 0))
        self.assertIn(b'original-output-4127', (self.capture / 'quick.log').read_bytes())

    def held(self, name, script, deadline, grace, poll=0.2):
        """Run a phase whose descendant outlives its leader. Whether cleanup can
        prove the group is platform-specific: macOS gives a zombie leader no
        readable session, so the phase is refused there, while Linux can tear
        the group down. The leader's real exit is in the receipt either way."""
        phases = {}
        try:
            C.run_phase(self.capture, name, self.sh(script), {'PATH': '/usr/bin:/bin'}, self.capture, deadline, poll=poll,
                        grace=grace, limits=limits_without_process_cap, phases=phases)
        except C.Refusal as error:
            self.assertIn('cleanup incomplete', str(error))
            self.assertFalse(phases[name]['cleanupComplete'])
        return json.loads((self.capture / (name + '.json')).read_text()), phases

    def test_a_leader_that_exited_before_the_deadline_is_not_a_cutoff(self):
        record, phases = self.held('held-output', '(sleep 3; :) & exit 37', time.time() + 1.5, 30)
        self.assertEqual((record['outcome'], record['exitCode']), ('exited-nonzero', 37))
        self.assertEqual(C.classify({'original-build': phases['held-output']}), 'original-command-failed')

    def test_output_held_after_the_leader_exits_ends_the_phase_after_grace(self):
        started = time.time()
        record, _ = self.held('grace', '(sleep 3; :) & exit 0', time.time() + 60, 0.6)
        self.assertEqual((record['outcome'], record['exitCode'], record.get('outputHeldAfterLeaderExit')), ('exited-zero', 0, True))
        self.assertLess(time.time() - started, 30)

    def test_an_exit_first_observed_after_the_deadline_is_not_credited(self):
        # The leader ends 0.3 s after the deadline and a descendant writes 0.6 s
        # after it, both inside one five-second poll interval.
        record, _ = self.held('late-exit', '(sleep 1.6; echo late) & sleep 1.3', time.time() + 1.0, 30, poll=5)
        self.assertEqual(record['outcome'], 'deadline-reached-while-running')
        self.assertIn(record['leaderStateAtDeadline'], ('running', 'exited-after'))

    def test_an_unreadable_leader_state_at_the_cutoff_does_not_count(self):
        real = C.P.owned_group_frame
        def flaky(pid, timeout=1):
            if time.time() >= deadline:
                raise subprocess.TimeoutExpired(['/bin/ps'], timeout)
            return real(pid, timeout=timeout)
        deadline = time.time() + 1.0
        C.P.owned_group_frame = flaky
        try:
            record = C.run_phase(self.capture, 'unknown-state', self.sh('sleep 0.2; exec ' + sys.executable + ' -I -S -c "import time; time.sleep(8)" ' + self.token), {'PATH': '/usr/bin:/bin'},
                                 self.capture, deadline, poll=0.2, limits=limits_without_process_cap)
        except C.Refusal:
            record = json.loads((self.capture / 'unknown-state.json').read_text())
        finally:
            C.P.owned_group_frame = real
        self.assertEqual((record['outcome'], record['leaderStateAtDeadline']), ('deadline-reached-while-running', 'unknown'))
        phases = {'original-build': {'outcome': record['outcome'], 'cleanupComplete': True, 'leaderStateAtDeadline': 'unknown'}}
        result = {'phases': phases, 'outcome': C.classify(phases), 'window': Classification.window}
        self.assertFalse(C.measurement(result)['counts'])

    def test_a_descendant_in_another_group_of_the_session_voids_cleanup(self):
        phases = {}
        with self.assertRaisesRegex(C.Refusal, 'cleanup incomplete'):
            # The descendant leaves the launch group but not the session.
            escape = sys.executable + ' -I -S -c "import os,time; os.setpgid(0, 0); time.sleep(8)" ' + self.token + ' & exit 0'
            C.run_phase(self.capture, 'escaped', self.sh(escape), {'PATH': '/usr/bin:/bin'}, self.capture,
                        time.time() + 20, poll=0.2, grace=0.3, limits=limits_without_process_cap, phases=phases)
        record = json.loads((self.capture / 'escaped.json').read_text())
        self.assertEqual(len(record['sessionSurvivors']), 1)
        self.assertEqual(record['outcome'], 'exited-zero')
        os.kill(record['sessionSurvivors'][0], 9)

    def test_a_phase_is_not_started_once_its_window_has_expired(self):
        with self.assertRaisesRegex(C.Refusal, 'Window expired'):
            C.run_phase(self.capture, 'late', ['/bin/sh', '-c', 'exit 0'], {'PATH': '/usr/bin:/bin'}, self.capture, time.time() - 1,
                        limits=limits_without_process_cap)
        self.assertFalse((self.capture / 'late.log').exists())

    def test_unproved_cleanup_is_refused_after_its_receipt_is_kept(self):
        real = C.P.cleanup_owned
        C.P.cleanup_owned = lambda *a, **k: dict(real(*a, **k), complete=False)
        phases = {}
        try:
            with self.assertRaisesRegex(C.Refusal, 'cleanup incomplete'):
                C.run_phase(self.capture, 'unproved', self.sh('exit 0'), {'PATH': '/usr/bin:/bin'}, self.capture, time.time() + 20,
                            poll=0.2, limits=limits_without_process_cap, phases=phases)
        finally:
            C.P.cleanup_owned = real
        self.assertEqual(phases['unproved']['cleanupComplete'], False)
        self.assertTrue((self.capture / 'unproved.json').is_file())

    def test_a_failing_command_keeps_its_exit_code(self):
        record = C.run_phase(self.capture, 'fails', self.sh('exit 37'), {'PATH': '/usr/bin:/bin'}, self.capture, time.time() + 20, poll=0.2, limits=limits_without_process_cap)
        self.assertEqual((record['outcome'], record['exitCode']), ('exited-nonzero', 37))

    def test_the_log_is_bounded_but_its_size_is_recorded(self):
        record = C.run_phase(self.capture, 'chatty', self.sh('head -c 300000 /dev/zero'), {'PATH': '/usr/bin:/bin'}, self.capture,
                             time.time() + 20, log_limit=1000, poll=0.2, limits=limits_without_process_cap)
        self.assertEqual((record['logBytesObserved'], record['logBytesRetained']), (300000, 1000))
        self.assertEqual((self.capture / 'chatty.log').stat().st_size, 1000)


class Classification(unittest.TestCase):
    window = {'windowSeconds': 15000, 'preparationSeconds': 900, 'finalizationReserveSeconds': 1500}

    def phase(self, outcome, clean=True):
        return {'outcome': outcome, 'cleanupComplete': clean}

    def test_a_clean_cutoff_counts_as_budget_exhaustion(self):
        phases = {'original-build': self.phase('deadline-reached-while-running')}
        result = {'phases': phases, 'outcome': C.classify(phases), 'window': self.window}
        self.assertEqual(result['outcome'], 'window-exhausted')
        self.assertEqual(C.measurement(result), dict(counts=True, kind='budget-exhaustion', reason=None,
                                                     provisionalUntil='CLEANUP.json withinCleanupReserve', **self.window))

    def test_a_cutoff_with_unproved_cleanup_does_not_count(self):
        phases = {'original-build': self.phase('deadline-reached-while-running', clean=False)}
        self.assertFalse(C.measurement({'phases': phases, 'outcome': C.classify(phases), 'window': self.window})['counts'])

    def test_a_cutoff_during_finalize_is_still_exhaustion(self):
        phases = {'original-build': self.phase('exited-zero'), 'original-finalize': self.phase('deadline-reached-while-running')}
        self.assertEqual(C.classify(phases), 'window-exhausted')

    def test_completion_needs_both_original_commands_and_complete_outputs(self):
        phases = {'original-build': self.phase('exited-zero'), 'original-finalize': self.phase('exited-zero')}
        self.assertEqual(C.classify(phases), 'completed')
        base = {'phases': phases, 'outcome': 'completed', 'window': self.window}
        self.assertFalse(C.measurement(base)['counts'])
        self.assertFalse(C.measurement(dict(base, outputs={'completeness': {'complete': False}}))['counts'])
        self.assertTrue(C.measurement(dict(base, outputs={'completeness': {'complete': True}}))['counts'])
        self.assertEqual(C.classify({'original-build': self.phase('exited-zero')}), 'controller-error')

    def test_a_controller_failure_inside_the_window_voids_the_run(self):
        phases = {'original-build': self.phase('exited-zero'), 'original-finalize': self.phase('exited-zero')}
        value = C.failure_outcome(self.window, phases)
        self.assertEqual(value, {'outcome': 'controller-error', 'originalCommandOutcome': 'completed'})
        self.assertFalse(C.measurement(dict(value, phases=phases, window=self.window))['counts'])
        self.assertEqual(C.failure_outcome(None, {}), {'outcome': 'preparation-refused'})

    def test_a_genuine_failure_is_kept_and_never_a_measurement(self):
        phases = {'original-build': self.phase('exited-nonzero')}
        result = {'phases': phases, 'outcome': C.classify(phases), 'window': self.window}
        self.assertEqual(result['outcome'], 'original-command-failed')
        self.assertFalse(C.measurement(result)['counts'])

    def test_a_stop_before_the_window_is_not_a_measurement(self):
        self.assertFalse(C.measurement({'phases': {}, 'outcome': 'preparation-refused'})['counts'])


class Cleanup(unittest.TestCase):
    def test_the_build_tree_goes_first_and_the_evidence_records_when(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work = Path(temporary.name)
        for name in ('source/build/x', 'tools/rust/bin', 'capture'):
            (work / name).mkdir(parents=True)
        (work / 'OWNERSHIP.json').write_text('{}')
        (work / 'finalize-link').symlink_to('/usr/bin/true')
        now = time.time()
        window = {'jobDeadlineEpoch': now + 1000, 'reserveSeconds': {'capture': 300, 'upload': 300, 'cleanup': 600, 'jobCompletion': 300}}
        (work / 'capture/WINDOW.json').write_text(json.dumps(window))
        value = C.remove_work_tree(work)
        self.assertEqual(sorted(p.name for p in work.iterdir()), ['OWNERSHIP.json', 'capture'])
        self.assertEqual(value['removed'], ['finalize-link', 'source', 'tools'])
        self.assertTrue(value['withinCleanupReserve'])
        self.assertEqual(json.loads((work / 'capture/CLEANUP.json').read_text())['cleanupDeadlineEpoch'], now + 400)
        self.assertTrue(Path('/usr/bin/true').exists())

    def test_cleanup_past_its_reserve_keeps_the_measurement_from_counting(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        work = Path(temporary.name)
        (work / 'capture').mkdir()
        window = {'jobDeadlineEpoch': time.time() + 599, 'reserveSeconds': {'capture': 300, 'upload': 300, 'cleanup': 600, 'jobCompletion': 300}}
        (work / 'capture/WINDOW.json').write_text(json.dumps(window))
        late = C.remove_work_tree(work)
        self.assertFalse(late['withinCleanupReserve'])
        result = {'measurement': {'counts': True}}
        self.assertFalse(C.counts_after_cleanup(result, late))
        self.assertTrue(C.counts_after_cleanup(result, dict(late, withinCleanupReserve=True)))
        self.assertFalse(C.counts_after_cleanup({'measurement': {'counts': False}}, dict(late, withinCleanupReserve=True)))


class HostTools(unittest.TestCase):
    def test_a_pinned_host_tool_version_is_enforced(self):
        actual = C.host_tools({'hostTools': ['python3'], 'hostToolVersions': {}})['python3']['version']
        self.assertTrue(actual.startswith('Python 3.'))
        self.assertEqual(C.host_tools({'hostTools': ['python3'], 'hostToolVersions': {'python3': actual}})['python3']['version'], actual)
        with self.assertRaisesRegex(C.Refusal, 'version differs'):
            C.host_tools({'hostTools': ['python3'], 'hostToolVersions': {'python3': 'Python 3.0.1'}})


class Finalize(unittest.TestCase):
    def source(self, names):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        source = Path(temporary.name)
        (source / 'build' / 'dist').mkdir(parents=True)
        for name in names:
            (source / 'build' / 'dist' / name).write_bytes(name.encode())
        return source

    def test_the_own_three_artifacts_are_staged_as_the_finalize_downloads_them(self):
        names = ['libclang_rt-34.0.tar.gz', 'wasi-sysroot-34.0.tar.gz', 'wasi-toolchain-34.0-arm64-macos.tar.gz']
        source = self.source(names)
        self.assertEqual(C.stage_finalize(source, 'arm64-macos'), names)
        self.assertEqual(sorted(p.name for p in (source / 'dist-arm64-macos').iterdir()), names)

    def test_a_missing_sysroot_would_need_the_linux_job_and_is_refused(self):
        source = self.source(['libclang_rt-34.0.tar.gz', 'wasi-toolchain-34.0-arm64-macos.tar.gz'])
        with self.assertRaisesRegex(C.Refusal, 'x86_64-linux'):
            C.stage_finalize(source, 'arm64-macos')

    def test_another_jobs_output_is_refused(self):
        source = self.source(['libclang_rt-34.0.tar.gz', 'wasi-sysroot-34.0.tar.gz', 'wasi-toolchain-34.0-arm64-macos.tar.gz'])
        (source / 'dist-x86_64-linux').mkdir()
        with self.assertRaisesRegex(C.Refusal, 'Cross-job'):
            C.stage_finalize(source, 'arm64-macos')


class Archives(unittest.TestCase):
    def write(self, body):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / 'a.tar.gz'
        path.write_bytes(body)
        return path, Path(temporary.name)

    def test_archive_tree_includes_gitlinks_and_ignores_empty_submodule_directories(self):
        archive, _ = self.write(tar_bytes([('p/', 'dir', None), ('p/README', 'file', b'wasi 34\n'), ('p/run.sh', 'exec', b'#!/bin/sh\n'),
                                           ('p/link', 'link', 'README'), ('p/src/llvm/', 'dir', None)]))
        gitlink = '895aa2c896ada719451be2e3673c83da8ddf1141'
        expected = C.G.git_tree({'README': ('100644', C.G.git_blob(b'wasi 34\n')), 'run.sh': ('100755', C.G.git_blob(b'#!/bin/sh\n')),
                                 'link': ('120000', C.G.git_blob(b'README')), 'src/llvm': ('160000', gitlink)})
        self.assertEqual(C.archive_git_tree(archive, 'p', {'src/llvm': gitlink}), expected)
        self.assertNotEqual(C.archive_git_tree(archive, 'p', {'src/llvm': '1' * 40}), expected)

    def test_a_changed_byte_changes_the_tree(self):
        first, _ = self.write(tar_bytes([('p/README', 'file', b'wasi 34\n')]))
        second, _ = self.write(tar_bytes([('p/README', 'file', b'wasi 35\n')]))
        self.assertNotEqual(C.archive_git_tree(first, 'p', {}), C.archive_git_tree(second, 'p', {}))

    def test_a_write_through_an_extracted_link_is_refused(self):
        archive, folder = self.write(tar_bytes([('p/real/', 'dir', None), ('p/alias', 'link', 'real'), ('p/alias/x', 'file', b'through')]))
        with self.assertRaisesRegex(C.Refusal, 'through a link'):
            C.extract_tar(archive, folder / 'out', 'p')
        self.assertFalse((folder / 'out/real/x').exists())

    def test_cargo_configuration_in_an_ancestor_is_refused(self):
        _, folder = self.write(b'')
        (folder / 'a/b/c').mkdir(parents=True)
        C.no_cargo_config(folder / 'a/b/c')
        (folder / 'a/.cargo').mkdir()
        (folder / 'a/.cargo/config.toml').write_text('[build]\nrustc-wrapper = "x"\n')
        with self.assertRaisesRegex(C.Refusal, 'Cargo configuration'):
            C.no_cargo_config(folder / 'a/b/c')

    def test_unsafe_members_are_refused(self):
        for members, message in [([('p/../x', 'file', b'x')], 'Unsafe'), ([('/p/x', 'file', b'x')], 'Unsafe'),
                                 ([('p/x', 'link', '../../etc/passwd')], 'escapes'), ([('q/x', 'file', b'x')], 'prefix')]:
            archive, folder = self.write(tar_bytes(members))
            with self.assertRaisesRegex(C.Refusal, message):
                C.extract_tar(archive, folder / 'out', 'p')

    def test_component_extraction_skips_each_installer_manifest(self):
        archive, folder = self.write(tar_bytes([('rustc-x/rustc/manifest.in', 'file', b'file:bin/rustc\n'), ('rustc-x/rustc/bin/rustc', 'exec', b'R'),
                                                ('rustc-x/install.sh', 'exec', b'#!/bin/sh\n'), ('rustc-x/rust-docs/x', 'file', b'd')]))
        C.extract_tar(archive, folder / 'rust', 'rustc-x', strip=2, component='rustc')
        self.assertEqual(sorted(p.relative_to(folder / 'rust').as_posix() for p in (folder / 'rust').rglob('*') if p.is_file()), ['bin/rustc'])

    def test_vendor_directory_records_each_crate_checksum(self):
        archive, folder = self.write(tar_bytes([('anyhow-1.0.104/Cargo.toml', 'file', b'[package]\n'), ('anyhow-1.0.104/src/lib.rs', 'file', b'')]))
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        names = C.materialize_vendor([{'name': 'anyhow', 'version': '1.0.104', 'checksum': checksum}], {'crate:anyhow@1.0.104': archive}, folder / 'vendor')
        self.assertEqual(names, ['anyhow-1.0.104'])
        self.assertEqual(json.loads((folder / 'vendor/anyhow-1.0.104/.cargo-checksum.json').read_text()), {'files': {}, 'package': checksum})
        self.assertIn('replace-with = "reconstructed-2026-08-24"', C.cargo_config(folder / 'vendor'))
        self.assertIn('offline = true', C.cargo_config(folder / 'vendor'))


class Outputs(unittest.TestCase):
    def test_embedded_crate_directories_are_read_from_binary_bytes(self):
        body = (b'\0/Users/runner/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/wasmparser-0.257.1/src/lib.rs\0'
                b'x/index.crates.io-1949cf8c6b5b557f/wasm-component-ld-0.5.30/src/main.rs\0'
                b'/rustc/abc/library/core/src/lib.rs\0index.crates.io-1949cf8c6b5b557f/wasmparser-0.257.1/src/x.rs')
        self.assertEqual(C.embedded_crates(body), ['wasm-component-ld-0.5.30', 'wasmparser-0.257.1'])

    def test_the_rebuilds_vendored_source_paths_are_recognized(self):
        body = b'/private/tmp/checktrail-wasi34-1-1/vendor/anyhow-1.0.104/src/lib.rs\0/x/vendor/wasm-encoder-0.258.0/src/a.rs'
        self.assertEqual(C.embedded_crates(body), ['anyhow-1.0.104', 'wasm-encoder-0.258.0'])

    def test_hard_links_keep_their_targets(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        rows = []
        for target in ('sdk/a', 'sdk/b'):
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
                for name in ('sdk/a', 'sdk/b'):
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    archive.addfile(info, io.BytesIO(name[-1:].encode()))
                link = tarfile.TarInfo('sdk/c')
                link.type, link.linkname = tarfile.LNKTYPE, target
                archive.addfile(link)
            path = Path(temporary.name) / (target[-1] + '.tar.gz')
            path.write_bytes(buffer.getvalue())
            rows.append(C.member_inventory(path, time.monotonic() + 30)[0])
        self.assertEqual([r for r in rows[0] if r['path'] == 'sdk/c'], [{'path': 'sdk/c', 'mode': 0o644, 'type': 'hardlink', 'target': 'sdk/a'}])
        self.assertEqual(C.compare_inventories(rows[0], rows[1])['identicalMembers'], 2)

    def test_required_members_and_version_decide_completeness(self):
        clang = {'path': 'bin/clang', 'type': 'symlink', 'target': 'clang-23'}
        compiler = {'path': 'bin/clang-23', 'type': 'file', 'executable': True}
        selected = {'root': 'sdk', 'version': '34.0\n', 'requiredMembers': [{'path': 'VERSION', 'type': 'file', 'executable': False}, compiler, clang]}
        version = hashlib.sha256(b'34.0\n').hexdigest()
        rows = {'VERSION': {'path': 'sdk/VERSION', 'type': 'file', 'bytes': 5, 'mode': 0o644, 'sha256': version},
                'clang-23': {'path': 'sdk/bin/clang-23', 'type': 'file', 'bytes': 7337, 'mode': 0o755, 'sha256': '3' * 64},
                'clang': {'path': 'sdk/bin/clang', 'type': 'symlink', 'mode': 0o777, 'target': 'clang-23'}}
        def check(**changes):
            return C.required_members([dict(rows[k], **changes.get(k, {})) for k in rows], selected)
        self.assertTrue(check()['complete'])
        self.assertFalse(C.required_members([], selected)['complete'])
        self.assertEqual(check(clang={'type': 'file', 'bytes': 9, 'sha256': '1' * 64})['missing'], [clang])
        self.assertEqual(check(VERSION={'sha256': '2' * 64})['versionMatches'], False)
        self.assertEqual(check(**{'clang-23': {'bytes': 0}})['missing'], [compiler, clang])
        self.assertEqual(check(**{'clang-23': {'mode': 0o644}})['missing'], [compiler, clang])
        self.assertEqual(check(clang={'target': 'clang-22'})['missing'], [clang])
        dangling = C.required_members([rows['VERSION'], rows['clang']], dict(selected, requiredMembers=[clang]))
        self.assertEqual(dangling['missing'], [clang])

    def test_member_inventory_reads_the_built_component_linker(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        archive = Path(temporary.name) / 'sdk.tar.gz'
        linker = b'..index.crates.io-1949cf8c6b5b557f/anyhow-1.0.104/src/lib.rs..'
        archive.write_bytes(tar_bytes([('sdk/', 'dir', None), ('sdk/bin/wasm-component-ld', 'exec', linker), ('sdk/lib/libedit.dylib', 'link', 'libedit.0.dylib')]))
        rows, embedded = C.member_inventory(archive, time.monotonic() + 30)
        self.assertEqual(embedded, ['anyhow-1.0.104'])
        self.assertEqual([r['type'] for r in rows], ['dir', 'file', 'symlink'])
        self.assertEqual(rows[1]['sha256'], hashlib.sha256(linker).hexdigest())

    def test_inventory_comparison_counts_identical_and_differing_members(self):
        publisher = [{'path': 'a', 'type': 'file', 'sha256': '1'}, {'path': 'b', 'type': 'file', 'sha256': '2'}, {'path': 'c', 'type': 'dir'}]
        built = [{'path': 'a', 'type': 'file', 'sha256': '1'}, {'path': 'b', 'type': 'file', 'sha256': '3'}, {'path': 'd', 'type': 'dir'}]
        value = C.compare_inventories(publisher, built)
        self.assertEqual((value['identicalMembers'], value['commonMembers'], value['onlyInPublisher'], value['onlyInBuilt'], value['samePathSet']),
                         (1, 2, ['c'], ['d'], False))


class Inputs(unittest.TestCase):
    def committed(self):
        return json.loads((HERE / 'inputs.json').read_bytes()), (HERE / 'wasm-component-ld.lock').read_bytes()

    def test_committed_pins_are_consistent(self):
        inputs, lock = self.committed()
        locked = C.validate_inputs(inputs, lock)
        self.assertEqual(len(locked), len(inputs['cargo']['crates']))
        self.assertEqual(sum(1 for n in inputs['notices']['retained'] if n['owner'] == 'A08'), 7)

    def test_a_changed_crate_checksum_is_refused(self):
        inputs, lock = self.committed()
        changed = copy.deepcopy(inputs)
        row = next(c for c in changed['cargo']['crates'] if c['name'] == 'wasmparser')
        row['checksum'] = '0' * 64
        with self.assertRaisesRegex(C.Refusal, 'crate set'):
            C.validate_inputs(changed, lock)

    def test_a_dropped_crate_is_refused(self):
        inputs, lock = self.committed()
        changed = copy.deepcopy(inputs)
        changed['cargo']['crates'] = [c for c in changed['cargo']['crates'] if c['name'] != 'anyhow']
        with self.assertRaises(C.Refusal):
            C.validate_inputs(changed, lock)

    def test_an_edited_lock_is_refused(self):
        inputs, lock = self.committed()
        with self.assertRaisesRegex(C.Refusal, 'Cargo.lock'):
            C.validate_inputs(inputs, lock.replace(b'name = "anyhow"', b'name = "anyhow2"', 1))

    def test_a_publisher_embedded_crate_outside_the_reconstruction_is_refused(self):
        inputs, lock = self.committed()
        changed = copy.deepcopy(inputs)
        changed['cargo']['embeddedInPublisherBinary'].append('wasmparser-0.245.1')
        with self.assertRaisesRegex(C.Refusal, 'embeds'):
            C.validate_inputs(changed, lock)

    def test_every_retained_notice_stays_in_custody(self):
        inputs, lock = self.committed()
        changed = copy.deepcopy(inputs)
        changed['notices']['retained'] = changed['notices']['retained'][:10]
        with self.assertRaisesRegex(C.Refusal, '11 retained'):
            C.validate_inputs(changed, lock)


class Notices(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'sdk/src/wasi-libc').mkdir(parents=True)
        (self.root / 'sdk/LICENSE').write_bytes(b'Apache-2.0 WITH LLVM-exception 34\n')
        (self.root / 'sdk/src/wasi-libc/LICENSE').write_bytes(b'wasi-libc notice 2e6f\n')
        (self.root / 'vendor/anyhow-1.0.104').mkdir(parents=True)
        (self.root / 'vendor/anyhow-1.0.104/LICENSE-MIT').write_bytes(b'MIT 1.0.104\n')
        (self.root / 'vendor/anyhow-1.0.104/lib.rs').write_bytes(b'not a notice\n')
        (self.root / 'capture').mkdir()

    def inputs(self):
        rows = []
        for name, member in [('wasi-sdk-LICENSE.txt', 'LICENSE'), ('wasi-libc-LICENSE.txt', 'src/wasi-libc/LICENSE')]:
            body = (self.root / 'sdk' / member).read_bytes()
            rows.append({'file': name, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest(), 'owner': 'A08', 'root': 'wasi-sdk', 'member': member})
        rows.append({'file': 'binaryen-LICENSE.txt', 'bytes': 1, 'sha256': '0' * 64, 'owner': 'B1'})
        return {'notices': {'retained': rows, 'discoverIn': [{'root': 'vendor', 'glob': '*'}]}}

    def roots(self):
        return {'wasi-sdk': self.root / 'sdk', 'vendor': self.root / 'vendor'}

    def test_original_inputs_match_the_retained_bodies(self):
        value = C.notice_custody(self.inputs(), self.roots(), self.root / 'capture')
        self.assertEqual([(r['file'], r['observedInThisBuild'], r.get('matchesRetained')) for r in value['retained']],
                         [('wasi-sdk-LICENSE.txt', True, True), ('wasi-libc-LICENSE.txt', True, True), ('binaryen-LICENSE.txt', False, None)])
        self.assertEqual([d['member'] for d in value['discovered']], ['anyhow-1.0.104/LICENSE-MIT'])
        self.assertEqual((self.root / 'capture/notices/vendor/anyhow-1.0.104/LICENSE-MIT').read_bytes(), b'MIT 1.0.104\n')

    def test_a_changed_original_notice_is_refused(self):
        inputs = self.inputs()
        (self.root / 'sdk/src/wasi-libc/LICENSE').write_bytes(b'wasi-libc notice 2e6g\n')
        with self.assertRaisesRegex(C.Refusal, 'differs'):
            C.notice_custody(inputs, self.roots(), self.root / 'capture')

    def test_a_missing_original_notice_is_refused(self):
        inputs = self.inputs()
        (self.root / 'sdk/LICENSE').unlink()
        with self.assertRaisesRegex(C.Refusal, 'missing'):
            C.notice_custody(inputs, self.roots(), self.root / 'capture')


class ReusedPrimitives(unittest.TestCase):
    def test_a_modified_reused_primitive_is_refused_at_import(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        shutil.copyfile(HERE / 'controller.py', folder / 'controller.py')
        # The workflow installs the controller read-only; copy contents, not modes.
        shutil.copytree(HERE / 'reused', folder / 'reused', copy_function=shutil.copyfile)
        load_controller(folder)
        path = folder / 'reused' / 'process_supervisor.py'
        path.write_bytes(path.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'Reused primitive differs'):
            load_controller(folder)


if __name__ == '__main__':
    unittest.main()
