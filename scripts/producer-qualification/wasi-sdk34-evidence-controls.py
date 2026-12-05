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


def phase(name, log, started, ended, deadline, exit_code=0, observed=True, survivors=()):
    return {'phase': name, 'log': {'path': '/private/tmp/w/capture/' + name + '.log', 'bytes': len(log), 'sha256': sha(log)},
            'logBytesObserved': len(log), 'logBytesRetained': len(log), 'startedEpoch': started, 'endedEpoch': ended,
            'elapsedSeconds': ended - started, 'deadlineEpoch': deadline, 'exitCode': exit_code,
            'leaderExitObservedEpoch': ended - 0.05 if observed else None,
            'leaderStateAtDeadline': None if observed else 'running',
            'outcome': ('exited-zero' if exit_code == 0 else 'exited-nonzero') if observed else 'deadline-reached-while-running',
            'ownedProcessCleanup': {'leaderReaped': True, 'groupAbsent': True, 'ownershipUnknown': False, 'elapsedSeconds': 0.031,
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
    prep_deadline = job_start + 3.5 + B['preparationCeilingSeconds']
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
    limit = deadline - B['reserveSeconds']['upload'] - B['reserveSeconds']['jobCompletion']
    last = opened + 6380.9
    cleanup = {'removed': ['cargo-home', 'ccache', 'finalize-bin', 'home', 'hostbin', 'notice-inputs', 'source', 'tmp', 'tools', 'vendor'],
               'startedEpoch': last + 7, 'endedEpoch': last + 58, 'cleanupDeadlineEpoch': limit, 'withinCleanupReserve': True, 'workTreeRemoved': True}
    result = {'selection': INPUTS['selection'], 'run': RUN, 'attempt': ATTEMPT, 'head': HEAD, 'outcome': 'completed', 'failure': None,
              'phases': {n: summary(r) for n, r in phases.items()}, 'window': window, 'budgetAligned': True,
              'measurement': {'counts': True, 'kind': 'original-commands-completed-in-window'}, 'sourceBuildClaimed': False,
              'historicalPublisherByteEqualityClaimed': False, 'finalizeInputs': ['libclang_rt-34.0.tar.gz', 'wasi-sysroot-34.0.tar.gz',
              'wasi-toolchain-34.0-arm64-macos.tar.gz'], 'outputs': outputs, 'ninjaProgress': [{'path': 'toolchain/.ninja_log', 'entries': 4127}],
              'host': {'arch': 'arm64', 'cpus': 3, 'macos': '15.8.2', 'imageVersion': '20261130.0572.1',
                       'tools': {'gtar': {'version': INPUTS['hostToolVersions']['gtar']}, 'git': {'version': 'git version 2.56.1'}}}}
    files.update({n + '.json': r for n, r in phases.items()})
    files.update({'RESULT.json': result, 'WINDOW.json': window, 'OUTPUTS.json': outputs, 'ACQUISITION.json': acquisition, 'SOURCE.json': source,
                  'CARGO-RESOLUTION.json': {'matchesReconstruction': True, 'observedLockSHA256': INPUTS['cargo']['lockSHA256'], 'packagedLockUsed': False},
                  'NOTICES.json': {'retained': retained, 'discovered': [{'root': 'vendor', 'member': 'anyhow-1.0.104/LICENSE-MIT', 'bytes': len(notice), 'sha256': sha(notice)}]},
                  'PUBLISHER-MEMBERS.json': publisher, 'BUILT-MEMBERS.json': built, 'CLEANUP.json': cleanup})
    jobs = {'jobs': [{'name': 'producer', 'id': 145494472280, 'run_id': int(RUN), 'run_attempt': int(ATTEMPT), 'head_sha': HEAD, 'status': 'completed',
                      'conclusion': 'success', 'started_at': stamp(T0), 'completed_at': stamp(T0 + 6650), 'runner_name': 'GitHub Actions 1',
                      'labels': ['macos-15']}]}
    return files, jobs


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
        self.assertEqual(record['outputs']['identicalMembers'], INPUTS['selectedArtifact']['members'] - 1)
        self.assertEqual(record['buildLog']['ctest'], {'total': 348, 'failed': 0})
        self.assertEqual(record['buildLog']['recipeDownloads'][0]['pinnedByCarrier'], False)
        self.assertEqual(record['checks']['notices']['a08BodiesEqualToInputs'], 7)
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
        record = self.verify(files, jobs)
        self.assertEqual((record['outcome'], record['measurement']['counts'], record['measurement']['kind']), ('window-exhausted', True, 'budget-exhaustion'))

    def test_cleanup_past_its_reserve_verifies_but_does_not_count(self):
        files, jobs = completed()
        limit = files['CLEANUP.json']['cleanupDeadlineEpoch']
        files['CLEANUP.json'].update(endedEpoch=limit + 1, withinCleanupReserve=False)
        jobs['jobs'][0]['completed_at'] = stamp(int(limit) + 30)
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
            build['leaderExitObservedEpoch'] = build['deadlineEpoch'] + 0.3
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

    def test_refuses_failed_tests_under_a_zero_exit(self):
        def change(f, j):
            log = f['original-build.log'].replace(b'100% tests passed, 0 tests failed out of 348', b'99% tests passed, 2 tests failed out of 348')
            f['original-build.log'] = log
            f['original-build.json']['log'].update(bytes=len(log), sha256=sha(log))
            f['original-build.json'].update(logBytesObserved=len(log), logBytesRetained=len(log))
        self.refuses('failed tests', change)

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


if __name__ == '__main__':
    unittest.main()
