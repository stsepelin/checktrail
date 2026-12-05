"""Verify a WASI SDK 34 producer evidence artifact and derive its public record.

Every outcome is derived from the raw receipts and the carrier's pins at the
run's head: phase outcomes from exit codes and observed leader exits, cleanup
from the reused supervisor's own observations, the window from the pinned
budget and the job clock, completeness from the member inventories. The
controller's own flags and summaries are treated as claims and must agree
with the derivation. Nothing in the artifact is executed, every read stays
inside the artifact, and the record holds aggregates only.
"""
import argparse, hashlib, json, os, re, stat, sys
from pathlib import Path, PurePosixPath

PHASE = re.compile(r'^[a-z][a-z0-9-]{0,63}$')
PREPARATION_PHASES = ('git-clone', 'git-checkout', 'git-fetch-tags', 'git-submodules', 'cargo-resolution-control')
ORIGINAL_PHASES = ('original-build', 'original-finalize')
CLEANUP_SECONDS = 10
GITHUB_TIME = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')


class Refusal(ValueError):
    pass


def need(value, message):
    if not value:
        raise Refusal(message)


class Artifact:
    """Reads only regular, non-linked files inside the artifact directory."""

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        need(self.root.is_dir(), 'Artifact directory required')

    def path(self, relative):
        parts = PurePosixPath(relative).parts
        need(relative and not PurePosixPath(relative).is_absolute() and all(p not in ('', '.', '..') for p in parts),
             'Artifact path escapes: ' + str(relative))
        current = self.root
        for part in parts:
            current = current / part
            need(not current.is_symlink(), 'Artifact path through a link: ' + str(relative))
        return current

    def exists(self, relative):
        return self.path(relative).exists()

    def bytes(self, relative):
        path = self.path(relative)
        info = path.lstat()
        need(stat.S_ISREG(info.st_mode), 'Not a regular artifact file: ' + str(relative))
        return path.read_bytes()

    def json(self, relative):
        return json.loads(self.bytes(relative))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def epoch(text):
    need(isinstance(text, str) and GITHUB_TIME.match(text), 'GitHub timestamp shape')
    import calendar, time
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


def cleanup_complete(observed):
    """The reused supervisor's completion rule, recomputed from its observations."""
    return (observed.get('leaderReaped') is True and observed.get('groupAbsent') is True
            and observed.get('ownershipUnknown') is False and observed.get('elapsedSeconds', CLEANUP_SECONDS) < CLEANUP_SECONDS)


def derive_phase(artifact, name, deadline_bound):
    need(PHASE.match(name), 'Phase name grammar: ' + name)
    receipt = artifact.json(name + '.json')
    need(receipt.get('phase') == name, 'Phase receipt names another phase: ' + name)
    log = artifact.bytes(name + '.log')
    need(len(log) == receipt['log']['bytes'] == receipt['logBytesRetained'] and sha256(log) == receipt['log']['sha256'],
         'Phase log differs from its receipt: ' + name)
    need(receipt['logBytesObserved'] >= receipt['logBytesRetained'], 'Phase log accounting: ' + name)
    started, ended, deadline = receipt['startedEpoch'], receipt['endedEpoch'], receipt['deadlineEpoch']
    need(started <= ended and abs((ended - started) - receipt['elapsedSeconds']) < 1, 'Phase timing: ' + name)
    need(deadline == deadline_bound(name), 'Phase deadline differs from the verified bound: ' + name)
    cleanup = receipt['ownedProcessCleanup']
    survivors = receipt.get('sessionSurvivors')
    clean = cleanup_complete(cleanup) and survivors == []
    exit_code = cleanup.get('leaderExitCode')
    need(exit_code == receipt['exitCode'], 'Phase exit code differs from the supervisor: ' + name)
    observed_exit = receipt.get('leaderExitObservedEpoch')
    if observed_exit is not None and observed_exit <= deadline and exit_code is not None:
        outcome = 'exited-zero' if exit_code == 0 else 'exited-nonzero'
    elif started < deadline:
        outcome = 'deadline-reached-while-running'
    else:
        outcome = 'not-started'
    need(outcome == receipt['outcome'], 'Phase outcome differs from its derivation: ' + name)
    return {'outcome': outcome, 'exitCode': exit_code, 'startedEpoch': started, 'endedEpoch': ended,
            'elapsedSeconds': ended - started, 'deadlineEpoch': deadline, 'leaderExitObservedEpoch': observed_exit,
            'leaderStateAtDeadline': receipt.get('leaderStateAtDeadline'), 'cleanupComplete': clean,
            'log': {'bytes': len(log), 'sha256': sha256(log)}, 'logBytesObserved': receipt['logBytesObserved']}


def derive_window(window, budget, job):
    reserve = sum(budget['reserveSeconds'].values())
    need(reserve == budget['finalizationReserveSeconds'] and window['reserveSeconds'] == budget['reserveSeconds'], 'Reserve differs from the pin')
    need(window['setupAllowanceSeconds'] == budget['setupAllowanceSeconds'], 'Setup allowance differs from the pin')
    start = window['jobStartEpoch']
    # The clock is taken by the first step, after GitHub's job start and inside the setup allowance.
    need(job['startedEpoch'] <= start <= job['startedEpoch'] + budget['setupAllowanceSeconds'], 'Job clock outside the GitHub job start')
    deadline = start - budget['setupAllowanceSeconds'] + budget['jobMinutes'] * 60
    end = deadline - reserve
    opened = window['windowStartEpoch']
    preparation, seconds = opened - start, end - opened
    need(window['jobDeadlineEpoch'] == deadline and window['windowEndEpoch'] == end, 'Window arithmetic')
    need(abs(window['preparationSeconds'] - preparation) < 1e-3 and abs(window['windowSeconds'] - seconds) < 1e-3, 'Window duration')
    need(0 <= preparation <= budget['preparationCeilingSeconds'], 'Preparation exceeded its pinned ceiling')
    need(seconds >= budget['minimumWindowSeconds'], 'Window shorter than its pinned minimum')
    need(job['completedEpoch'] <= job['startedEpoch'] + budget['jobMinutes'] * 60, 'Job ran past its five-hour limit')
    return {'jobStartEpoch': start, 'jobDeadlineEpoch': deadline, 'windowStartEpoch': opened, 'windowEndEpoch': end,
            'preparationSeconds': preparation, 'windowSeconds': seconds, 'finalizationReserveSeconds': reserve}


def usable(member, by_path, root):
    row = by_path.get(root + '/' + member['path'], {})
    if row.get('type') != member['type']:
        return False
    if member['type'] == 'file':
        return row.get('bytes', 0) > 0 and (not member.get('executable') or bool(row['mode'] & 0o111))
    if row.get('target') != member['target']:
        return False
    target = by_path.get(root + '/' + os.path.normpath(os.path.join(os.path.dirname(member['path']), member['target'])), {})
    return target.get('type') == 'file' and target.get('bytes', 0) > 0 and bool(target['mode'] & 0o111)


def derive_outputs(artifact, inputs):
    selected = inputs['selectedArtifact']
    publisher = artifact.json('PUBLISHER-MEMBERS.json')
    built = artifact.json('BUILT-MEMBERS.json')
    a = {r['path']: r for r in publisher}
    b = {r['path']: r for r in built}
    need(len(a) == len(publisher) == selected['members'] and len(b) == len(built), 'Member inventory duplicates or count')
    common = set(a) & set(b)
    identical = sum(1 for p in common if a[p] == b[p])
    differing = sorted(p for p in common if a[p] != b[p])
    root = selected['root']
    missing = [m['path'] for m in selected['requiredMembers'] if not usable(m, b, root)]
    version = b.get(root + '/VERSION', {})
    version_matches = version.get('sha256') == sha256(selected['version'].encode())
    publisher_version = a.get(root + '/VERSION', {}).get('sha256') == sha256(selected['version'].encode())
    need(publisher_version and not [m for m in selected['requiredMembers'] if not usable(m, a, root)],
         'Publisher inventory does not satisfy its own pins')
    categories = {}
    for path in differing:
        x, y = a[path], b[path]
        kind = 'content' if x.get('sha256') != y.get('sha256') or x.get('target') != y.get('target') else 'mode-only'
        area = '/'.join(path.split('/')[1:3])
        key = kind + ':' + area
        categories[key] = categories.get(key, 0) + 1
    derived = {'publisherMembers': len(a), 'builtMembers': len(b), 'samePathSet': set(a) == set(b),
               'identicalMembers': identical, 'differingMembers': len(differing), 'differingByKindAndArea': categories,
               'requiredMembers': len(selected['requiredMembers']), 'requiredMissing': missing, 'versionMatches': version_matches,
               'complete': not missing and version_matches}
    claimed = artifact.json('OUTPUTS.json')
    need(claimed['comparison']['identicalMembers'] == identical and claimed['comparison']['samePathSet'] == derived['samePathSet'],
         'Claimed member comparison differs from the inventories')
    need(claimed['completeness']['complete'] == derived['complete'], 'Claimed completeness differs from the inventories')
    need(claimed['embeddedCrates'] == sorted(inputs['cargo']['embeddedInPublisherBinary']), 'Rebuilt linker crate set differs from the pin')
    linker = b.get(root + '/bin/wasm-component-ld', {})
    derived['archive'] = {'name': claimed['archive']['name'], 'bytes': claimed['archive']['bytes'], 'sha256': claimed['archive']['sha256'],
                          'retainedInArtifact': False}
    derived['componentLinker'] = {'bytes': linker.get('bytes'), 'sha256': linker.get('sha256'), 'embeddedCratesEqualPin': True,
                                  'byteEqualToPublisher': linker == a.get(root + '/bin/wasm-component-ld')}
    return derived, claimed


CTEST = re.compile(rb'\n100% tests passed, 0 tests failed out of ([0-9]+)\n|\n([0-9]+)% tests passed, ([0-9]+) tests failed out of ([0-9]+)\n')
COMPILING = re.compile(rb'Compiling ([A-Za-z0-9_-]+) v([0-9][^ \r\n]*)')
SKIPPED_DOWNLOAD = b'-- File already exists and hash match (skip download):'
RECIPE_DOWNLOAD = re.compile(rb"-- Using src='(https://[^']+)'")


def lock_packages(lock):
    packages, current = [], None
    for line in lock.decode().splitlines():
        if line == '[[package]]':
            current = {}
            packages.append(current)
        elif current is not None and ' = "' in line and not line.startswith(' '):
            key, value = line.split(' = ', 1)
            current[key] = json.loads(value)
    return packages


def derive_build_log(artifact, inputs, lock):
    """Facts the original command printed itself: its own test summary, the
    crates Cargo compiled, and every archive the recipe fetched or reused."""
    log = artifact.bytes('original-build.log')
    totals = CTEST.findall(log)
    need(len(totals) == 1, 'One ctest summary expected in the build log')
    passed_all, percent, failed, total = totals[0]
    tests = {'total': int(passed_all or total), 'failed': 0 if passed_all else int(failed)}
    compiled = sorted(set((n.decode(), v.decode()) for n, v in COMPILING.findall(log)))
    locked = {(p['name'], p['version']) for p in lock_packages(lock)}
    root = inputs['cargo']['root']
    need(compiled and set(compiled) <= locked, 'Cargo compiled a crate outside the reconstructed lock')
    need(b'Installed package `' + root['name'].encode() + b' v' + root['version'].encode() + b'`' in log, 'Component linker install not observed')
    fetched = sorted(set(u.decode() for u in RECIPE_DOWNLOAD.findall(log)))
    pinned_urls = {r['url'] for r in inputs['externalProjectArchives']}
    return {'ctest': tests, 'cargoCompiledCrates': len(compiled), 'cargoLockPackages': len(locked),
            'seededArchivesReused': log.count(SKIPPED_DOWNLOAD), 'seededArchivesPinned': len(pinned_urls),
            'recipeDownloads': [{'url': u, 'times': log.count(b"-- Using src='" + u.encode() + b"'"), 'pinnedByCarrier': u in pinned_urls,
                                 'recipeHashVerified': False} for u in fetched]}


def derive_notices(artifact, inputs):
    claimed = artifact.json('NOTICES.json')
    rows = {r['file']: r for r in claimed['retained']}
    need(len(rows) == len(claimed['retained']) == len(inputs['notices']['retained']), 'Retained notice rows')
    equal = 0
    for pin in inputs['notices']['retained']:
        row = rows.get(pin['file'])
        need(row is not None and row['owner'] == pin['owner'] and row['retainedSHA256'] == pin['sha256'], 'Retained notice pin: ' + pin['file'])
        if pin['owner'] == 'A08':
            need(row['observedInThisBuild'] is True and (row['root'], row['member']) == (pin['root'], pin['member']), 'Notice source: ' + pin['file'])
            need(row['observedSHA256'] == pin['sha256'] and row['observedBytes'] == pin['bytes'], 'Notice body differs: ' + pin['file'])
            equal += 1
        else:
            need(row['observedInThisBuild'] is False, 'Non-A08 notice claimed as observed: ' + pin['file'])
    discovered = 0
    roots = {}
    for row in claimed['discovered']:
        body = artifact.bytes('notices/' + row['root'] + '/' + row['member'])
        need(len(body) == row['bytes'] and sha256(body) == row['sha256'], 'Discovered notice body differs: ' + row['member'])
        discovered += 1
        roots[row['root']] = roots.get(row['root'], 0) + 1
    return {'retained': len(rows), 'a08BodiesEqualToInputs': equal, 'binaryenHeldByHash': len(rows) - equal,
            'discoveredBodies': discovered, 'discoveredByRoot': roots}


def derive_acquisition(artifact, inputs):
    rows = artifact.json('ACQUISITION.json')
    ids = [r['id'] for r in rows]
    need(len(ids) == len(set(ids)), 'Duplicate acquisition receipt')
    pins = {r['id']: (r['bytes'], r['sha256']) for r in inputs['tools'] + inputs['externalProjectArchives'] + inputs['sourceArchives']}
    pins['publisher-artifact'] = (inputs['selectedArtifact']['bytes'], inputs['selectedArtifact']['sha256'])
    pins.update({'crate:' + c['name'] + '@' + c['version']: (c['bytes'], c['checksum']) for c in inputs['cargo']['crates']})
    need({r['id']: (r['bytes'], r['sha256']) for r in rows} == pins, 'Acquired inputs differ from the pins')
    return {'inputs': len(rows), 'retries': sum(r['attempts'] - 1 for r in rows)}


def verify(artifact, inputs, inputs_bytes, workflow_text, jobs, run, attempt, head, lock):
    pinned = re.findall(r'--sha256 ([0-9a-f]{64})', workflow_text)
    need(pinned == [sha256(inputs_bytes)], 'Inputs differ from the workflow pin at the head')
    need(sha256(lock) == inputs['cargo']['lockSHA256'], 'Lock differs from its pin')
    job_rows = [j for j in jobs['jobs'] if j['name'] == 'producer']
    need(len(job_rows) == 1, 'One producer job expected')
    gh = job_rows[0]
    need(str(gh['run_id']) == run and str(gh['run_attempt']) == attempt and gh['head_sha'] == head, 'Job identity differs')
    need(gh['status'] == 'completed', 'Job not completed')
    job = {'id': gh['id'], 'startedEpoch': epoch(gh['started_at']), 'completedEpoch': epoch(gh['completed_at']), 'conclusion': gh['conclusion'],
           'runner': gh['runner_name'], 'labels': gh['labels']}

    result = artifact.json('RESULT.json')
    need((result['run'], result['attempt'], result['head']) == (run, attempt, head), 'Result identity differs')
    need(result['selection'] == inputs['selection'] and result['sourceBuildClaimed'] is False, 'Result selection or claim')

    window = None
    if artifact.exists('WINDOW.json'):
        claimed_window = artifact.json('WINDOW.json')
        window = derive_window(claimed_window, inputs['budget'], job)
        need(result.get('window') == claimed_window, 'Result window differs from WINDOW.json')

    receipts = sorted(p.name[:-5] for p in artifact.root.iterdir() if p.name.endswith('.json') and PHASE.match(p.name[:-5]))
    need(sorted(result['phases']) == receipts, 'Phase receipts and result phases differ')
    # Preparation phases share one deadline: the controller's start plus the
    # pinned ceiling, which cannot lie past the GitHub job start plus that
    # ceiling and the setup allowance.
    prep = {artifact.json(n + '.json')['deadlineEpoch'] for n in result['phases'] if n not in ORIGINAL_PHASES}
    need(len(prep) <= 1, 'Preparation phases disagree on their deadline')
    prep_deadline = next(iter(prep), None)
    need(prep_deadline is None or prep_deadline <= job['startedEpoch'] + inputs['budget']['preparationCeilingSeconds'] + inputs['budget']['setupAllowanceSeconds'],
         'Preparation deadline past its ceiling')

    def bound(name):
        if name in ORIGINAL_PHASES:
            need(window is not None, 'Original phase without a window')
            return window['windowEndEpoch']
        need(name.split('-retry-')[0] in PREPARATION_PHASES, 'Unknown phase: ' + name)
        return prep_deadline

    phases = {}
    for name in result['phases']:
        phases[name] = derive_phase(artifact, name, bound)
        claim = result['phases'][name]
        for key in ('outcome', 'exitCode', 'startedEpoch', 'endedEpoch', 'deadlineEpoch', 'leaderStateAtDeadline', 'cleanupComplete'):
            need(claim.get(key) == phases[name][key], 'Result phase summary differs from its receipt: ' + name + '.' + key)
    if window is not None:
        need('original-build' in phases and abs(phases['original-build']['startedEpoch'] - window['windowStartEpoch']) < 5,
             'Original build did not start when the window opened')

    record = {'run': int(run), 'attempt': int(attempt), 'head': head, 'job': job, 'window': window,
              'phases': {k: {x: v[x] for x in ('outcome', 'exitCode', 'elapsedSeconds', 'cleanupComplete', 'log')} for k, v in phases.items()},
              'host': None, 'checks': {}}
    if result.get('host'):
        host = result['host']
        need(host['arch'] == 'arm64' and host['tools']['gtar']['version'] == inputs['hostToolVersions']['gtar'], 'Host admission differs from the pins')
        record['host'] = {'cpus': host['cpus'], 'macos': host['macos'], 'imageVersion': host['imageVersion'],
                          'tools': {k: v['version'] for k, v in host['tools'].items()}}
    if artifact.exists('ACQUISITION.json'):
        record['checks']['acquisition'] = derive_acquisition(artifact, inputs)
    if artifact.exists('SOURCE.json'):
        source, u = artifact.json('SOURCE.json'), inputs['upstream']
        need((source['head'], source['tree'], source['tagObject'], source['describe']) == (u['commit'], u['tree'], u['tagObject'], u['describe']),
             'Checkout identity differs')
        for row in inputs['submodules']:
            sub = source['submodules'][row['path']]
            need(sub['head'] == row['commit'] and sub.get('tree') == row.get('tree'), 'Submodule differs: ' + row['path'])
        record['checks']['checkout'] = 'pinned commit, tree, annotated tag, describe and submodules'
    if artifact.exists('CARGO-RESOLUTION.json'):
        cargo = artifact.json('CARGO-RESOLUTION.json')
        reproduced = cargo['observedLockSHA256'] == inputs['cargo']['lockSHA256']
        need(cargo['matchesReconstruction'] == reproduced and phases['cargo-resolution-control']['outcome'] == 'exited-zero', 'Cargo control claim')
        need(reproduced, 'Cargo resolution did not reproduce the reconstruction')
        record['checks']['cargoResolution'] = {'observedLockSHA256': cargo['observedLockSHA256'], 'packagedLockUsed': cargo['packagedLockUsed']}
    if artifact.exists('NOTICES.json'):
        record['checks']['notices'] = derive_notices(artifact, inputs)

    build = phases.get('original-build', {}).get('outcome')
    merge = phases.get('original-finalize', {}).get('outcome')
    outputs = None
    if build == 'exited-zero' and merge == 'exited-zero':
        outputs, claimed_outputs = derive_outputs(artifact, inputs)
        need(result.get('outputs') == claimed_outputs, 'Result outputs differ from OUTPUTS.json')
        version = inputs['selectedArtifact']['version'].split('\n', 1)[0]
        own = {'wasi-toolchain-' + version + '-arm64-macos.tar.gz', 'wasi-sysroot-' + version + '.tar.gz', 'libclang_rt-' + version + '.tar.gz'}
        need(sorted(result.get('finalizeInputs') or []) == sorted(own), 'Finalize inputs are not exactly this job\'s own three artifacts')
        outcome = 'completed'
    elif 'deadline-reached-while-running' in (build, merge):
        outcome = 'window-exhausted'
    elif 'exited-nonzero' in (build, merge):
        outcome = 'original-command-failed'
    else:
        outcome = 'preparation-refused' if window is None else 'controller-error'
    need(result['outcome'] == outcome or (result['outcome'] == 'controller-error' and window is not None), 'Result outcome differs from its derivation')
    record['outcome'] = outcome if result['outcome'] != 'controller-error' else 'controller-error'
    record['outputs'] = outputs
    if build in ('exited-zero', 'exited-nonzero') or outcome == 'completed':
        record['buildLog'] = derive_build_log(artifact, inputs, lock)
        need(build != 'exited-zero' or record['buildLog']['ctest']['failed'] == 0, 'Build exited zero with failed tests')

    cleanup = artifact.json('CLEANUP.json') if artifact.exists('CLEANUP.json') else None
    cleanup_ok = False
    if cleanup is not None and window is not None:
        limit = window['jobDeadlineEpoch'] - inputs['budget']['reserveSeconds']['upload'] - inputs['budget']['reserveSeconds']['jobCompletion']
        last = max(p['endedEpoch'] for p in phases.values())
        expected = {'cargo-home', 'ccache', 'finalize-bin', 'home', 'hostbin', 'notice-inputs', 'source', 'tmp', 'tools', 'vendor'}
        cleanup_ok = (cleanup['workTreeRemoved'] is True and set(cleanup['removed']) == expected and cleanup['startedEpoch'] >= last
                      and cleanup['endedEpoch'] <= limit and cleanup['cleanupDeadlineEpoch'] == limit)
        need(cleanup['withinCleanupReserve'] == (cleanup['endedEpoch'] <= limit), 'Cleanup reserve claim differs from its derivation')
        need(job['completedEpoch'] <= window['jobDeadlineEpoch'], 'Job completed after its budget deadline')
        record['cleanup'] = {'seconds': cleanup['endedEpoch'] - cleanup['startedEpoch'], 'endedBeforeLimitBySeconds': limit - cleanup['endedEpoch'],
                             'workTreeRemoved': cleanup['workTreeRemoved']}
    original_clean = all(phases[n]['cleanupComplete'] for n in ORIGINAL_PHASES if n in phases)
    if record['outcome'] == 'completed':
        provisional = original_clean and outputs['complete']
        kind = 'source-build-completed-in-window'
    elif record['outcome'] == 'window-exhausted':
        provisional = original_clean and all(p.get('leaderStateAtDeadline') != 'unknown' for p in phases.values())
        kind = 'budget-exhaustion'
    else:
        provisional, kind = False, record['outcome']
    # The controller's claim is made before cleanup; it must equal that part of the derivation.
    need(result['measurement']['counts'] is provisional, 'Measurement claim differs from its derivation')
    record['measurement'] = {'counts': provisional and cleanup_ok, 'kind': kind, 'cleanupConfirmed': cleanup_ok}
    progress = result.get('ninjaProgress') or []
    record['ninjaProgress'] = {'logs': len(progress), 'entries': sum(r['entries'] for r in progress)}
    record['failureCategory'] = None if result['failure'] is None else result['failure']['type']
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--workflow', required=True, type=Path)
    parser.add_argument('--jobs', required=True, type=Path, help='GitHub jobs API response for the run')
    parser.add_argument('--lock', required=True, type=Path, help='The carrier lock at the head')
    parser.add_argument('--run', required=True)
    parser.add_argument('--attempt', required=True)
    parser.add_argument('--head', required=True)
    args = parser.parse_args()
    inputs_bytes = args.inputs.read_bytes()
    record = verify(Artifact(args.artifact), json.loads(inputs_bytes), inputs_bytes, args.workflow.read_text(),
                    json.loads(args.jobs.read_bytes()), args.run, args.attempt, args.head, args.lock.read_bytes())
    print(json.dumps(record, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
