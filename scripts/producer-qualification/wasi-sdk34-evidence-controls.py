"""Synthetic controls for the WASI SDK 34 evidence verifier.

Each artifact is built in the producer's receipt formats against the carrier's
committed pins, then broken one field at a time. Nothing here runs upstream code.
"""
import copy, hashlib, importlib.util, json, os, shutil, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parent.parent
CARRIER = REPOSITORY / '.github/wasi-sdk34-producer'
spec = importlib.util.spec_from_file_location('wasi34_evidence', HERE / 'wasi-sdk34-evidence.py')
V = importlib.util.module_from_spec(spec)
spec.loader.exec_module(V)

INPUTS_BYTES = (CARRIER / 'inputs.json').read_bytes()
INPUTS = json.loads(INPUTS_BYTES)
WORKFLOW = (REPOSITORY / '.github/workflows/wasi-sdk34-producer.yml').read_text()
LOCK = (CARRIER / INPUTS['cargo']['lockFile']).read_bytes()
RUN, ATTEMPT, HEAD = '47463490759', '1', '5887862377284518b3606df8b00e9b15b70b1326'
T0 = 1_796_435_197
B = INPUTS['budget']


def sha(data):
    return hashlib.sha256(data).hexdigest()


def stamp(epoch):
    import time
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(epoch))


WORK = '/private/tmp/checktrail-wasi34-' + RUN + '-' + ATTEMPT


def phase(name, log, started, ended, deadline, exit_code=0, observed=True, survivors=()):
    argv, cwd = V.expected_command(name, WORK, INPUTS)
    return {'phase': name, 'argv': argv, 'cwd': cwd, 'account': 'runner', 'log': {'path': '/private/tmp/w/capture/' + name + '.log', 'bytes': len(log), 'sha256': sha(log)},
            'logBytesObserved': len(log), 'logBytesRetained': len(log), 'startedEpoch': started, 'endedEpoch': ended,
            'elapsedSeconds': ended - started, 'deadlineEpoch': deadline, 'exitCode': exit_code,
            'leaderExitObservedEpoch': ended - 0.05 if observed else None,
            'leaderStateAtDeadline': None if observed else 'running',
            'outcome': ('exited-zero' if exit_code == 0 else 'exited-nonzero') if observed else 'deadline-reached-while-running',
            'ownedProcessCleanup': {'leaderReaped': True, 'groupAbsent': True, 'ownershipUnknown': False, 'elapsedSeconds': 0.031, 'allowedGroupUIDs': [0, 501],
                                    'leaderExitCode': exit_code, 'complete': True},
            'sessionSurvivors': list(survivors)}


def summary(receipt):
    keys = ('outcome', 'exitCode', 'startedEpoch', 'endedEpoch', 'deadlineEpoch', 'leaderStateAtDeadline')
    value = {k: receipt[k] for k in keys}
    value['cleanupComplete'] = True
    value['elapsedSeconds'] = receipt['elapsedSeconds']
    return value


def members():
    root = INPUTS['selectedArtifact']['root']
    rows = [{'path': root, 'type': 'dir', 'mode': 0o755}]
    for m in INPUTS['selectedArtifact']['requiredMembers']:
        if m['type'] == 'file':
            body = INPUTS['selectedArtifact']['version'].encode() if m['path'] == 'VERSION' else (m['path'] + ' 4127').encode()
            rows.append({'path': root + '/' + m['path'], 'type': 'file', 'bytes': len(body), 'sha256': sha(body),
                         'mode': 0o755 if m.get('executable') else 0o644})
        else:
            rows.append({'path': root + '/' + m['path'], 'type': 'symlink', 'target': m['target'], 'mode': 0o755})
    index = 0
    while len(rows) < INPUTS['selectedArtifact']['members']:
        body = ('sysroot member %d' % index).encode()
        rows.append({'path': root + '/share/wasi-sysroot/include/f%05d.h' % index, 'type': 'file', 'bytes': len(body),
                     'sha256': sha(body), 'mode': 0o644})
        index += 1
    return rows


def completed():
    """Files of a completed run, in the controller's formats."""
    files = {}
    job_start = T0 + 1
    deadline = job_start - B['setupAllowanceSeconds'] + B['jobMinutes'] * 60
    end = deadline - B['finalizationReserveSeconds']
    opened = job_start + 199.25
    window = {'jobStartEpoch': job_start, 'setupAllowanceSeconds': B['setupAllowanceSeconds'], 'jobDeadlineEpoch': deadline,
              'finalizationReserveSeconds': B['finalizationReserveSeconds'], 'reserveSeconds': B['reserveSeconds'],
              'preparationSeconds': opened - job_start, 'windowStartEpoch': opened, 'windowEndEpoch': end, 'windowSeconds': end - opened}
    prep_deadline = job_start + 23.5 + B['preparationCeilingSeconds']
    phases = {}
    clock = job_start + 50
    for name in ('git-clone', 'git-checkout', 'git-fetch-tags', 'git-submodules', 'cargo-resolution-control'):
        log = (name + ' output\n').encode()
        phases[name] = phase(name, log, clock, clock + 2, prep_deadline)
        files[name + '.log'] = log
        clock += 3
    locked = [p for p in V.lock_packages(LOCK) if 'source' in p][:5]
    build_log = b''.join(b'   Compiling ' + p['name'].encode() + b' v' + p['version'].encode() + b'\n' for p in locked)
    build_log += (V.SKIPPED_DOWNLOAD + b'\n') * 2
    build_log += b"-- Using src='https://github.com/bytecodealliance/wasm-tools/releases/download/v1.257.0/wasm-tools-1.257.0-aarch64-macos.tar.gz'\n"
    build_log += b'   Installed package `wasm-component-ld v0.5.30` (executable `wasm-component-ld`)\n'
    build_log += b'\n100% tests passed, 0 tests failed out of 348\n\nTotal Test time (real) =   9.63 sec\n'
    files['original-build.log'] = build_log
    phases['original-build'] = phase('original-build', build_log, opened + 0.001, opened + 6345.96, end)
    files['original-finalize.log'] = b'+ tar czf dist/wasi-sdk-34.0-arm64-macos.tar.gz\n'
    phases['original-finalize'] = phase('original-finalize', files['original-finalize.log'], opened + 6346.3, opened + 6380.9, end)
    publisher = members()
    built = copy.deepcopy(publisher)
    built[-1]['sha256'] = '0' * 64
    outputs = {'archive': {'name': 'wasi-sdk-34.0-arm64-macos.tar.gz', 'bytes': 176850612, 'sha256': '6' * 64},
               'dist': ['wasi-sdk-34.0-arm64-macos.tar.gz'], 'publisherArchiveSHA256': INPUTS['selectedArtifact']['sha256'],
               'comparison': {'identicalMembers': len(publisher) - 1, 'samePathSet': True},
               'completeness': {'complete': True}, 'embeddedCrates': sorted(INPUTS['cargo']['embeddedInPublisherBinary'])}
    acquisition = [{'id': r['id'], 'bytes': r['bytes'], 'sha256': r['sha256'], 'attempts': 1}
                   for r in INPUTS['tools'] + INPUTS['externalProjectArchives'] + INPUTS['sourceArchives']]
    acquisition.append({'id': 'publisher-artifact', 'bytes': INPUTS['selectedArtifact']['bytes'], 'sha256': INPUTS['selectedArtifact']['sha256'], 'attempts': 1})
    acquisition += [{'id': 'crate:' + c['name'] + '@' + c['version'], 'bytes': c['bytes'], 'sha256': c['checksum'], 'attempts': 1}
                    for c in INPUTS['cargo']['crates']]
    u = INPUTS['upstream']
    source = {'head': u['commit'], 'tree': u['tree'], 'tagObject': u['tagObject'], 'describe': u['describe'],
              'submodules': {r['path']: {k: v for k, v in (('head', r['commit']), ('tree', r.get('tree'))) if v} for r in INPUTS['submodules']}}
    retained = []
    for pin in INPUTS['notices']['retained']:
        row = {'file': pin['file'], 'owner': pin['owner'], 'retainedSHA256': pin['sha256'], 'observedInThisBuild': pin['owner'] == 'A08'}
        if pin['owner'] == 'A08':
            row.update(root=pin['root'], member=pin['member'], observedSHA256=pin['sha256'], observedBytes=pin['bytes'], matchesRetained=True)
        retained.append(row)
    notice = b'MIT License 4127\n'
    files['notices/vendor/anyhow-1.0.104/LICENSE-MIT'] = notice
    copying = (REPOSITORY / 'docs/measurements/artifact-identities-2026-10-21/wasm-tool-notices/libedit-COPYING.txt').read_bytes()
    files['notices/libedit/COPYING'] = copying
    limit = deadline - B['reserveSeconds']['upload'] - B['reserveSeconds']['jobCompletion']
    last = opened + 6380.9
    cleanup = {'removed': ['cargo-home', 'ccache', 'finalize-bin', 'home', 'hostbin', 'notice-inputs', 'source', 'tmp', 'tools', 'vendor'],
               'startedEpoch': last + 7, 'endedEpoch': last + 58, 'cleanupDeadlineEpoch': limit, 'withinCleanupReserve': True, 'workTreeRemoved': True}
    result = {'selection': INPUTS['selection'], 'run': RUN, 'attempt': ATTEMPT, 'head': HEAD, 'outcome': 'completed', 'failure': None,
              'phases': {n: summary(r) for n, r in phases.items()}, 'window': window, 'budgetAligned': True,
              'measurement': {'counts': True, 'kind': 'original-commands-completed-in-window'}, 'sourceBuildClaimed': False,
              'historicalPublisherByteEqualityClaimed': False, 'finalizeInputs': ['libclang_rt-34.0.tar.gz', 'wasi-sysroot-34.0.tar.gz',
              'wasi-toolchain-34.0-arm64-macos.tar.gz'], 'outputs': outputs, 'ninjaProgress': [{'path': 'toolchain/.ninja_log', 'entries': 4127}],
              'host': {'arch': 'arm64', 'cpus': 3, 'macos': '15.8.2', 'imageVersion': '20261130.0572.1', 'freeBytes': 45 * 1024 ** 3,
                       'tools': {name: {'version': INPUTS['hostToolVersions'].get(name, name + ' 4127')} for name in INPUTS['hostTools']}}}
    files.update({n + '.json': r for n, r in phases.items()})
    files.update({'RESULT.json': result, 'WINDOW.json': window, 'OUTPUTS.json': outputs, 'ACQUISITION.json': acquisition, 'SOURCE.json': source,
                  'CARGO-RESOLUTION.json': {'matchesReconstruction': True, 'observedLockSHA256': INPUTS['cargo']['lockSHA256'], 'packagedLockUsed': False},
                  'NOTICES.json': {'retained': retained, 'discovered': [{'root': 'vendor', 'member': 'anyhow-1.0.104/LICENSE-MIT', 'bytes': len(notice), 'sha256': sha(notice)},
                                                                        {'root': 'libedit', 'member': 'COPYING', 'bytes': len(copying), 'sha256': sha(copying)}]},
                  'PUBLISHER-MEMBERS.json': publisher, 'BUILT-MEMBERS.json': built, 'CLEANUP.json': cleanup})
    steps = [{'name': V.CONTROLLER_STEP, 'conclusion': 'success', 'started_at': stamp(T0 + 23), 'completed_at': stamp(int(last) + 2)},
             {'name': V.CLEANUP_STEP, 'conclusion': 'success', 'started_at': stamp(int(last) + 3), 'completed_at': stamp(int(last) + 60)},
             {'name': V.UPLOAD_STEP + 'cf430e030ddbb5b0abf93d22962f4752f3646cd9', 'conclusion': 'success', 'started_at': stamp(int(last) + 60),
              'completed_at': stamp(int(last) + 63)}]
    jobs = {'jobs': [{'name': 'producer', 'id': 145494472280, 'run_id': int(RUN), 'run_attempt': int(ATTEMPT), 'head_sha': HEAD, 'status': 'completed',
                      'conclusion': 'success', 'started_at': stamp(T0), 'completed_at': stamp(int(last) + 70), 'runner_name': 'GitHub Actions 1',
                      'labels': ['macos-15'], 'steps': steps}]}
    return files, jobs


def retime(files, jobs):
    """Place the GitHub steps around the receipts, as a run with these receipts would have them."""
    last = max(files[n + '.json']['endedEpoch'] for n in files['RESULT.json']['phases'])
    cleanup = files.get('CLEANUP.json')
    start, end = (cleanup['startedEpoch'], cleanup['endedEpoch']) if cleanup else (last + 3, last + 4)
    steps = jobs['jobs'][0]['steps']
    steps[0]['completed_at'] = stamp(int(last) + 2)
    steps[1].update(started_at=stamp(int(start) - 1), completed_at=stamp(int(end) + 2))
    steps[2].update(started_at=stamp(int(end) + 2), completed_at=stamp(int(end) + 5))
    jobs['jobs'][0]['completed_at'] = stamp(int(end) + 12)


def resync(files):
    """Recompute claimed phase summaries from edited receipts, as a consistent forger would."""
    result = files['RESULT.json']
    for name in list(result['phases']):
        result['phases'][name] = summary(files[name + '.json'])
        receipt = files[name + '.json']
        result['phases'][name]['cleanupComplete'] = V.cleanup_complete(receipt['ownedProcessCleanup']) and receipt['sessionSurvivors'] == []


class Evidence(unittest.TestCase):
    def verify(self, files, jobs, inputs_bytes=INPUTS_BYTES, symlinks=()):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'artifact'
            root.mkdir()
            for name, value in files.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
            for link, target in symlinks:
                (root / link).unlink()
                os.symlink(target, root / link)
            return V.verify(V.Artifact(root), json.loads(inputs_bytes), inputs_bytes, WORKFLOW, jobs, RUN, ATTEMPT, HEAD, LOCK)

    def refuses(self, message, change, **kwargs):
        files, jobs = completed()
        change(files, jobs)
        with self.assertRaisesRegex(V.Refusal, message):
            self.verify(files, jobs, **kwargs)

    # Valid cases and near misses.
    def test_a_completed_run_is_derived_from_its_receipts(self):
        record = self.verify(*completed())
        self.assertEqual((record['outcome'], record['measurement']), ('completed', {'counts': True, 'kind': 'source-build-completed-in-window', 'cleanupConfirmed': True}))
        self.assertEqual((record['outputs']['identicalInventoryEntries'], record['outputs']['identicalFileBodies']), (INPUTS['selectedArtifact']['members'] - 1, record['outputs']['regularFilesCompared'] - 1))
        self.assertEqual(record['buildLog']['ctest'], {'total': 348, 'failed': 0, 'notRun': 0, 'allExecutedAndPassed': True})
        self.assertEqual((record['buildLog']['recipeDownloads'][0]['pinnedByCarrier'], record['buildLog']['recipeDownloads'][0]['hashVerificationFromLog']), (False, 'unknown'))
        self.assertEqual(record['preparation']['notices']['a08BodiesEqualToInputs'], 7)
        self.assertEqual(record['ninjaProgress'], {'logs': 1, 'entries': 4127})

    def test_a_clean_cutoff_counts_as_budget_exhaustion(self):
        files, jobs = completed()
        build = files['original-build.json']
        build.update(exitCode=-15, leaderExitObservedEpoch=None, leaderStateAtDeadline='running', outcome='deadline-reached-while-running',
                     endedEpoch=build['deadlineEpoch'] + 4)
        build['elapsedSeconds'] = build['endedEpoch'] - build['startedEpoch']
        build['ownedProcessCleanup']['leaderExitCode'] = -15
        for name in ('original-finalize.json', 'original-finalize.log', 'OUTPUTS.json', 'BUILT-MEMBERS.json'):
            files.pop(name)
        result = files['RESULT.json']
        result['phases'].pop('original-finalize')
        result.update(outcome='window-exhausted', outputs=None, finalizeInputs=None)
        resync(files)
        files['CLEANUP.json'].update(startedEpoch=build['endedEpoch'] + 5, endedEpoch=build['endedEpoch'] + 60)
        retime(files, jobs)
        jobs['jobs'][0]['steps'][0]['conclusion'] = 'failure'
        jobs['jobs'][0]['conclusion'] = 'failure'
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts'], record['measurement']['kind']), ('window-exhausted', True, 'budget-exhaustion'))

    def test_cleanup_past_its_reserve_verifies_but_does_not_count(self):
        files, jobs = completed()
        limit = files['CLEANUP.json']['cleanupDeadlineEpoch']
        files['CLEANUP.json'].update(endedEpoch=limit + 1, withinCleanupReserve=False)
        retime(files, jobs)
        record = self.verify(files, jobs)
        self.assertEqual(record['measurement']['counts'], False)

    def test_a_preparation_refusal_verifies_and_never_counts(self):
        files, jobs = completed()
        keep = {'git-clone.json', 'git-clone.log', 'RESULT.json', 'CLEANUP.json'}
        for name in list(files):
            if name not in keep:
                files.pop(name)
        clone = files['git-clone.json']
        clone.update(exitCode=128, outcome='exited-nonzero')
        clone['ownedProcessCleanup']['leaderExitCode'] = 128
        result = files['RESULT.json']
        result.update(outcome='preparation-refused', phases={'git-clone': summary(clone)}, window=None, outputs=None, host=None,
                      measurement={'counts': False}, failure={'type': 'Refusal', 'reason': '/private/tmp/x: details'})
        result['phases']['git-clone']['cleanupComplete'] = True
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts'], record['failureCategory']), ('preparation-refused', False, 'Refusal'))
        self.assertNotIn('/private/tmp/x', json.dumps(record))

    # Broken cases.
    def test_refuses_a_changed_log(self):
        self.refuses('Phase log differs', lambda f, j: f.update({'original-build.log': f['original-build.log'] + b'x'}))

    def test_refuses_an_exit_observed_after_the_deadline_claimed_as_in_window(self):
        def change(f, j):
            build = f['original-build.json']
            build.update(endedEpoch=build['deadlineEpoch'] + 0.5, leaderExitObservedEpoch=build['deadlineEpoch'] + 0.3)
            build['elapsedSeconds'] = build['endedEpoch'] - build['startedEpoch']
            for name in ('original-finalize.json', 'original-finalize.log'):
                f.pop(name)
            f['RESULT.json']['phases'].pop('original-finalize')
            resync(f)
            f['CLEANUP.json'].update(startedEpoch=build['endedEpoch'] + 5, endedEpoch=build['endedEpoch'] + 60)
            retime(f, j)
        self.refuses('Phase outcome differs', change)

    def test_refuses_a_claimed_cleanup_the_observations_do_not_prove(self):
        self.refuses('summary differs from its receipt: original-build.cleanupComplete',
                     lambda f, j: f['original-build.json']['ownedProcessCleanup'].update(groupAbsent=False))

    def test_refuses_a_session_survivor(self):
        def change(f, j):
            f['original-build.json']['sessionSurvivors'] = [4127]
            resync(f)
        self.refuses('Measurement claim differs', change)

    def test_refuses_a_job_clock_outside_the_github_job(self):
        self.refuses('Job clock outside', lambda f, j: j['jobs'][0].update(started_at=stamp(T0 + 600)))

    def test_refuses_a_preparation_past_its_ceiling(self):
        def change(f, j):
            w = f['WINDOW.json']
            w['windowStartEpoch'] = w['jobStartEpoch'] + B['preparationCeilingSeconds'] + 1
            w['preparationSeconds'] = w['windowStartEpoch'] - w['jobStartEpoch']
            w['windowSeconds'] = w['windowEndEpoch'] - w['windowStartEpoch']
            f['RESULT.json']['window'] = w
        self.refuses('Preparation exceeded', change)

    def test_refuses_a_window_that_skips_the_reserve(self):
        def change(f, j):
            w = f['WINDOW.json']
            w['windowEndEpoch'] = w['jobDeadlineEpoch']
            f['RESULT.json']['window'] = w
        self.refuses('Window arithmetic', change)

    def test_refuses_a_duplicate_acquisition_receipt(self):
        self.refuses('Duplicate acquisition', lambda f, j: f['ACQUISITION.json'].append(f['ACQUISITION.json'][0]))

    def test_refuses_a_wrong_size_acquisition_receipt(self):
        self.refuses('Acquired inputs differ', lambda f, j: f['ACQUISITION.json'][0].update(bytes=1))

    def test_refuses_an_a08_notice_whose_observed_body_differs(self):
        self.refuses('Notice body differs', lambda f, j: f['NOTICES.json']['retained'][0].update(observedSHA256='1' * 64))

    def test_refuses_a_discovered_notice_outside_the_artifact(self):
        self.refuses('escapes', lambda f, j: f['NOTICES.json']['discovered'][0].update(member='../../RESULT.json'))

    def test_refuses_a_linked_receipt(self):
        files, jobs = completed()
        with self.assertRaisesRegex(V.Refusal, 'link'):
            self.verify(files, jobs, symlinks=[('SOURCE.json', '/etc/hosts')])

    def test_refuses_claimed_completeness_with_an_empty_required_member(self):
        def change(f, j):
            for row in f['BUILT-MEMBERS.json']:
                if row['path'].endswith('/bin/clang-23'):
                    row.update(bytes=0, sha256=sha(b''))
            f['OUTPUTS.json']['comparison']['identicalMembers'] -= 1
            f['RESULT.json']['outputs'] = f['OUTPUTS.json']
        self.refuses('Claimed completeness differs', change)

    def test_refuses_another_jobs_finalize_input(self):
        self.refuses('own three artifacts', lambda f, j: f['RESULT.json']['finalizeInputs'].__setitem__(2, 'wasi-toolchain-34.0-x86_64-linux.tar.gz'))

    def test_failed_tests_are_reported_not_hidden(self):
        def change(f, j):
            log = f['original-build.log'].replace(b'100% tests passed, 0 tests failed out of 348', b'99% tests passed, 2 tests failed out of 348')
            f['original-build.log'] = log
            f['original-build.json']['log'].update(bytes=len(log), sha256=sha(log))
            f['original-build.json'].update(logBytesObserved=len(log), logBytesRetained=len(log))
        files, jobs = completed()
        change(files, jobs)
        record = self.verify(files, jobs)
        self.assertEqual(record['buildLog']['ctest'], {'total': 348, 'failed': 2, 'notRun': 0, 'allExecutedAndPassed': False})

    def test_refuses_a_compiled_crate_outside_the_lock(self):
        def change(f, j):
            log = f['original-build.log'] + b'   Compiling anyhow v1.0.999\n'
            f['original-build.log'] = log
            f['original-build.json']['log'].update(bytes=len(log), sha256=sha(log))
            f['original-build.json'].update(logBytesObserved=len(log), logBytesRetained=len(log))
        self.refuses('outside the reconstructed lock', change)

    def test_refuses_inputs_that_are_not_the_workflow_pin(self):
        files, jobs = completed()
        with self.assertRaisesRegex(V.Refusal, 'workflow pin'):
            self.verify(files, jobs, inputs_bytes=INPUTS_BYTES + b'\n')

    def test_refuses_an_unlisted_phase_receipt(self):
        self.refuses('Phase receipts and result phases differ', lambda f, j: f.update({'extra-phase.json': f['git-clone.json']}))

    def test_refuses_a_counting_claim_after_unproved_cleanup(self):
        def change(f, j):
            f['original-build.json']['ownedProcessCleanup']['elapsedSeconds'] = 11
            resync(f)
        self.refuses('Measurement claim differs', change)

    def test_an_unproved_cleanup_run_verifies_and_does_not_count(self):
        files, jobs = completed()
        files['original-build.json']['ownedProcessCleanup']['ownershipUnknown'] = True
        resync(files)
        files['RESULT.json'].update(outcome='controller-error', measurement={'counts': False}, failure={'type': 'Refusal', 'reason': 'x'})
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts']), ('controller-error', False))


    # Round of checks binding receipts to the carrier and the GitHub job.
    def test_refuses_a_build_receipt_for_another_command(self):
        self.refuses('Phase command differs', lambda f, j: f['original-build.json'].update(argv=['/bin/true']))

    def test_refuses_a_cutoff_that_ended_before_its_deadline(self):
        def change(f, j):
            build = f['original-build.json']
            build.update(exitCode=-15, leaderExitObservedEpoch=None, leaderStateAtDeadline=None, outcome='deadline-reached-while-running')
            build['ownedProcessCleanup']['leaderExitCode'] = -15
        self.refuses('Phase outcome differs', change)

    def test_refuses_a_finalize_inside_the_build(self):
        def change(f, j):
            final, build = f['original-finalize.json'], f['original-build.json']
            final.update(startedEpoch=build['endedEpoch'] - 100, endedEpoch=build['endedEpoch'] - 60, leaderExitObservedEpoch=build['endedEpoch'] - 61)
            final['elapsedSeconds'] = 40
            resync(f)
        self.refuses('Finalize overlaps', change)

    def test_refuses_a_counted_build_in_a_cancelled_job(self):
        self.refuses('Job conclusion differs', lambda f, j: j['jobs'][0].update(conclusion='cancelled'))

    def test_refuses_another_runner_label(self):
        self.refuses('runner label', lambda f, j: j['jobs'][0].update(labels=['macos-26']))

    def test_refuses_cleanup_after_its_job_step(self):
        self.refuses('Cleanup outside its job step', lambda f, j: j['jobs'][0]['steps'][1].update(completed_at=stamp(T0 + 30)))

    def test_refuses_the_packaged_cargo_lock(self):
        self.refuses('packaged Cargo lock', lambda f, j: f['CARGO-RESOLUTION.json'].update(packagedLockUsed=True))

    def test_refuses_missing_preparation_evidence(self):
        self.refuses('Evidence file missing: ACQUISITION.json', lambda f, j: f.pop('ACQUISITION.json'))

    def test_an_empty_test_run_is_reported_as_not_executed(self):
        files, jobs = completed()
        log = files['original-build.log'].replace(b'0 tests failed out of 348', b'0 tests failed out of 0')
        files['original-build.log'] = log
        files['original-build.json']['log'].update(bytes=len(log), sha256=sha(log))
        files['original-build.json'].update(logBytesObserved=len(log), logBytesRetained=len(log))
        record = self.verify(files, jobs)
        self.assertEqual(record['buildLog']['ctest']['allExecutedAndPassed'], False)

    def test_refuses_another_archive_identity(self):
        def change(f, j):
            f['OUTPUTS.json']['archive'].update(name='other.tar.gz')
            f['RESULT.json']['outputs'] = f['OUTPUTS.json']
        self.refuses('Selected archive identity', change)

    def test_refuses_a_duplicate_discovered_notice_row(self):
        self.refuses('Duplicate discovered', lambda f, j: f['NOTICES.json']['discovered'].append(f['NOTICES.json']['discovered'][0]))

    def test_refuses_an_unlisted_retained_notice_body(self):
        self.refuses('rows and retained bodies differ', lambda f, j: f.update({'notices/vendor/extra/LICENSE': b'unlisted'}))

    # Genuine non-counting records still verify.
    def test_a_failure_before_ctest_verifies_as_a_failed_command(self):
        files, jobs = completed()
        build = files['original-build.json']
        log = b'   Compiling anyhow v1.0.104\nninja: build stopped: subcommand failed.\n'
        files['original-build.log'] = log
        build.update(exitCode=2, outcome='exited-nonzero', log=dict(build['log'], bytes=len(log), sha256=sha(log)), logBytesObserved=len(log), logBytesRetained=len(log))
        build['ownedProcessCleanup']['leaderExitCode'] = 2
        for name in ('original-finalize.json', 'original-finalize.log', 'OUTPUTS.json', 'BUILT-MEMBERS.json'):
            files.pop(name)
        result = files['RESULT.json']
        result['phases'].pop('original-finalize')
        result.update(outcome='original-command-failed', outputs=None, measurement={'counts': False})
        resync(files)
        retime(files, jobs)
        jobs['jobs'][0]['conclusion'] = 'failure'
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts'], record['buildLog']['ctest']), ('original-command-failed', False, None))

    def test_a_capture_failure_verifies_as_a_controller_error(self):
        files, jobs = completed()
        for name in ('OUTPUTS.json', 'BUILT-MEMBERS.json'):
            files.pop(name)
        files['RESULT.json'].update(outcome='controller-error', outputs=None, measurement={'counts': False}, failure={'type': 'Refusal', 'reason': 'x'})
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts'], record['outputs']), ('controller-error', False, None))

    def test_an_interrupted_build_verifies_and_does_not_count(self):
        files, jobs = completed()
        build = files['original-build.json']
        build.update(outcome='interrupted', interruption='Stop', exitCode=-15, leaderExitObservedEpoch=None)
        build['ownedProcessCleanup']['leaderExitCode'] = -15
        for name in ('original-finalize.json', 'original-finalize.log', 'OUTPUTS.json', 'BUILT-MEMBERS.json'):
            files.pop(name)
        result = files['RESULT.json']
        result['phases'].pop('original-finalize')
        result.update(outcome='interrupted', outputs=None, measurement={'counts': False})
        resync(files)
        retime(files, jobs)
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts']), ('interrupted', False))

    def test_a_truncated_build_log_withholds_its_test_conclusions(self):
        files, jobs = completed()
        files['original-build.json']['logBytesObserved'] += 4127
        record = self.verify(files, jobs)
        self.assertEqual((record['buildLog']['logComplete'], record['buildLog']['ctest'], record['measurement']['counts']), (False, None, True))


    # Second-round bindings.
    def test_refuses_cleanup_that_ends_before_it_starts(self):
        self.refuses('Cleanup outside its job step', lambda f, j: f['CLEANUP.json'].update(endedEpoch=f['CLEANUP.json']['startedEpoch'] - 1))

    def test_refuses_an_opened_window_without_host_admission(self):
        self.refuses('without host admission', lambda f, j: f['RESULT.json'].update(host=None))

    def test_refuses_an_opened_window_after_unclean_preparation(self):
        def change(f, j):
            f['git-clone.json']['sessionSurvivors'] = [4127]
            resync(f)
        self.refuses('unproved preparation cleanup', change)

    def test_refuses_a_finalize_after_a_failed_build(self):
        def change(f, j):
            build = f['original-build.json']
            build.update(exitCode=2, outcome='exited-nonzero')
            build['ownedProcessCleanup']['leaderExitCode'] = 2
            resync(f)
        self.refuses('does not follow a successful build', change)

    def test_refuses_preparation_before_the_controller_step(self):
        def change(f, j):
            clone = f['git-clone.json']
            clone.update(startedEpoch=T0 - 1000, endedEpoch=T0 - 998, leaderExitObservedEpoch=T0 - 998.05)
            resync(f)
        self.refuses('before the controller step', change)

    def test_refuses_an_interruption_claim_without_evidence(self):
        self.refuses('Interruption without its evidence', lambda f, j: f['RESULT.json'].update(outcome='interrupted', measurement={'counts': False}))

    def test_refuses_a_controller_error_without_its_failure(self):
        self.refuses('Controller error without its failure', lambda f, j: f['RESULT.json'].update(outcome='controller-error', measurement={'counts': False}))

    def test_refuses_a_copied_notice_that_differs_from_its_pin(self):
        def change(f, j):
            body = f['notices/libedit/COPYING'] + b'x'
            f['notices/libedit/COPYING'] = body
            f['NOTICES.json']['discovered'][1].update(bytes=len(body), sha256=sha(body))
        self.refuses('Copied body differs from its retained pin', change)

    def test_refuses_a_phase_run_as_root(self):
        self.refuses('non-root runner account', lambda f, j: f['original-build.json'].update(account='root'))

    def test_a_recovered_clone_retry_verifies(self):
        files, jobs = completed()
        clone = files['git-clone.json']
        failed = phase('git-clone', b'fatal: 502\n', clone['startedEpoch'], clone['startedEpoch'] + 0.5, clone['deadlineEpoch'], exit_code=128)
        retry = phase('git-clone-retry-1', files['git-clone.log'], clone['startedEpoch'] + 0.6, clone['startedEpoch'] + 0.9, clone['deadlineEpoch'])
        files.update({'git-clone.json': failed, 'git-clone.log': b'fatal: 502\n', 'git-clone-retry-1.json': retry, 'git-clone-retry-1.log': files['git-clone.log']})
        files['RESULT.json']['phases']['git-clone-retry-1'] = {}
        resync(files)
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['phases']['git-clone']['outcome'], record['measurement']['counts']), ('completed', 'exited-nonzero', True))

    def test_refuses_a_retry_after_a_successful_attempt(self):
        def change(f, j):
            clone = f['git-clone.json']
            retry = phase('git-clone-retry-1', f['git-clone.log'], clone['endedEpoch'] + 0.1, clone['endedEpoch'] + 0.4, clone['deadlineEpoch'])
            f.update({'git-clone-retry-1.json': retry, 'git-clone-retry-1.log': f['git-clone.log']})
            f['RESULT.json']['phases']['git-clone-retry-1'] = {}
            resync(f)
        self.refuses('retry after a success', change)

    def test_exhausted_clone_retries_verify_as_a_preparation_refusal(self):
        files, jobs = completed()
        clone = files['git-clone.json']
        keep = {}
        for index, name in enumerate(['git-clone', 'git-clone-retry-1', 'git-clone-retry-2']):
            start = clone['startedEpoch'] + index
            keep[name + '.json'] = phase(name, b'fatal: 502\n', start, start + 0.5, clone['deadlineEpoch'], exit_code=128)
            keep[name + '.log'] = b'fatal: 502\n'
        result = files['RESULT.json']
        result.update(outcome='preparation-refused', window=None, outputs=None, host=None, measurement={'counts': False},
                      failure={'type': 'Refusal', 'reason': 'Source materialization failed: git-clone'},
                      phases={n[:-5]: {} for n in keep if n.endswith('.json')})
        files = dict(keep, **{'RESULT.json': result, 'CLEANUP.json': files['CLEANUP.json']})
        resync(files)
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts']), ('preparation-refused', False))

    def test_a_window_without_a_build_receipt_verifies_as_a_controller_error(self):
        files, jobs = completed()
        for name in ('original-build.json', 'original-build.log', 'original-finalize.json', 'original-finalize.log', 'OUTPUTS.json', 'BUILT-MEMBERS.json'):
            files.pop(name)
        result = files['RESULT.json']
        for name in ORIGINAL_NAMES:
            result['phases'].pop(name)
        result.update(outcome='controller-error', outputs=None, measurement={'counts': False}, failure={'type': 'OSError', 'reason': 'x'})
        files['CLEANUP.json'].update(startedEpoch=files['WINDOW.json']['windowStartEpoch'] + 2, endedEpoch=files['WINDOW.json']['windowStartEpoch'] + 50)
        retime(files, jobs)
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts']), ('controller-error', False))


ORIGINAL_NAMES = ('original-build', 'original-finalize')

if __name__ == '__main__':
    unittest.main()
