"""Verify a WASI SDK 34 producer evidence artifact and derive its public record.

Every outcome is derived from the raw receipts and the carrier's pins at the
run's head:
- phase outcomes from exit codes and observed leader exits, bound to the
  commands the carrier runs;
- cleanup from the reused supervisor's own observations;
- the window and the order of phases from the pinned budget and the GitHub
  job's clock, conclusion and steps;
- completeness from the member inventories;
- test, crate and download facts from the build log, when it was kept whole.

The controller's flags and summaries are claims that must agree with the
derivation. Nothing in the artifact is executed, every read stays inside the
artifact, and the record holds aggregates only. Its `derived` value is what
this script prints.
"""
import argparse, calendar, hashlib, json, os, re, stat, sys, time
from pathlib import Path, PurePosixPath

PHASE = re.compile(r'^[a-z][a-z0-9-]{0,63}$')
PREPARATION = ('git-clone', 'git-checkout', 'git-fetch-tags', 'git-submodules', 'cargo-resolution-control')
ORIGINAL = ('original-build', 'original-finalize')
CLEANUP_SECONDS = 10
CLOCK_SLACK = 2
CONTROLLER_STEP = 'Run the original build and finalize sequentially in this one job'
CLEANUP_STEP = 'Remove the owned build tree and record when, before the evidence is retained'
UPLOAD_STEP = 'Run actions/upload-artifact@'
WORK_ENTRIES = {'cargo-home', 'ccache', 'finalize-bin', 'home', 'hostbin', 'notice-inputs', 'source', 'tmp', 'tools', 'vendor'}
CTEST = re.compile(rb'\n([0-9]+)% tests passed, ([0-9]+) tests failed out of ([0-9]+)\n')
NOT_RUN = re.compile(rb'\nThe following tests did not run:\n((?:\t[^\n]*\n)*)')
COMPILING = re.compile(rb'Compiling ([A-Za-z0-9_-]+) v([0-9][^ \r\n]*)')
SKIPPED_DOWNLOAD = b'-- File already exists and hash match (skip download):'
RECIPE_DOWNLOAD = re.compile(rb"-- Using src='(https://[^']+)'")
SHA = re.compile(r'^[0-9a-f]{64}$')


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
        pure = PurePosixPath(relative)
        need(relative and not pure.is_absolute() and all(p not in ('', '.', '..') for p in pure.parts), 'Artifact path escapes: ' + str(relative))
        current = self.root
        for part in pure.parts:
            current = current / part
            need(not current.is_symlink(), 'Artifact path through a link: ' + str(relative))
        return current

    def exists(self, relative):
        return self.path(relative).exists()

    def bytes(self, relative):
        path = self.path(relative)
        need(path.exists() or path.is_symlink(), 'Evidence file missing: ' + str(relative))
        need(stat.S_ISREG(path.lstat().st_mode), 'Not a regular artifact file: ' + str(relative))
        return path.read_bytes()

    def json(self, relative):
        return json.loads(self.bytes(relative))

    def files_under(self, relative):
        base = self.path(relative)
        if not base.exists():
            return set()
        found = set()
        for folder, dirs, files in os.walk(base, followlinks=False):
            for name in dirs + files:
                need(not (Path(folder) / name).is_symlink(), 'Link inside the artifact: ' + name)
            for name in files:
                found.add((Path(folder) / name).relative_to(base).as_posix())
        return found


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def epoch(text):
    need(isinstance(text, str) and re.match(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$', text), 'GitHub timestamp shape')
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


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


def cleanup_complete(observed):
    """The reused supervisor's completion rule, recomputed from its observations."""
    return (observed.get('leaderReaped') is True and observed.get('groupAbsent') is True
            and observed.get('ownershipUnknown') is False and observed.get('elapsedSeconds', CLEANUP_SECONDS) < CLEANUP_SECONDS)


def expected_command(name, work, inputs):
    source = work + '/source'
    u = inputs['upstream']
    commands = {
        'git-clone': (['git', 'clone', '--no-checkout', u['repository'], source], work + '/tmp'),
        'git-checkout': (['git', '-C', source, 'checkout', '--detach', u['commit']], work),
        'git-fetch-tags': (['git', '-C', source, 'fetch', '--tags', '--force'], work),
        'git-submodules': (['git', '-C', source, 'submodule', 'update', '--init', '--depth', '64', '--jobs', '3'], work),
        'cargo-resolution-control': (['cargo', 'generate-lockfile', '--offline'], work + '/tmp/resolution-control'),
        'original-build': (['/bin/bash', './ci/build.sh'], source),
        'original-finalize': (['/bin/sh', './ci/merge-artifacts.sh'], source),
    }
    base = name.split('-retry-')[0]
    need(base in commands and (name == base or base in ('git-clone', 'git-submodules')), 'Unknown phase: ' + name)
    return commands[base]


def derive_phase(artifact, name, deadline, work, inputs):
    need(PHASE.match(name), 'Phase name grammar: ' + name)
    receipt = artifact.json(name + '.json')
    need(receipt.get('phase') == name, 'Phase receipt names another phase: ' + name)
    argv, cwd = expected_command(name, work, inputs)
    need(receipt.get('argv') == argv and receipt.get('cwd') == cwd, 'Phase command differs from the carrier: ' + name)
    # The carrier runs every phase as the runner account, never as root.
    allowed = receipt['ownedProcessCleanup'].get('allowedGroupUIDs')
    need(isinstance(receipt.get('account'), str) and receipt['account'] not in ('', 'root') and isinstance(allowed, list)
         and len(allowed) == 2 and allowed[0] == 0 and allowed[1] > 0, 'Phase not run as the non-root runner account: ' + name)
    log = artifact.bytes(name + '.log')
    need(len(log) == receipt['log']['bytes'] == receipt['logBytesRetained'] and sha256(log) == receipt['log']['sha256'],
         'Phase log differs from its receipt: ' + name)
    need(receipt['logBytesObserved'] >= receipt['logBytesRetained'], 'Phase log accounting: ' + name)
    started, ended = receipt['startedEpoch'], receipt['endedEpoch']
    need(started <= ended and abs((ended - started) - receipt['elapsedSeconds']) < 1, 'Phase timing: ' + name)
    need(receipt['deadlineEpoch'] == deadline, 'Phase deadline differs from the verified bound: ' + name)
    cleanup = receipt['ownedProcessCleanup']
    clean = cleanup_complete(cleanup) and receipt.get('sessionSurvivors') == []
    exit_code = cleanup.get('leaderExitCode')
    need(exit_code == receipt['exitCode'], 'Phase exit code differs from the supervisor: ' + name)
    observed = receipt.get('leaderExitObservedEpoch')
    state = receipt.get('leaderStateAtDeadline')
    need(observed is None or started <= observed <= ended, 'Leader exit observed outside its phase: ' + name)
    if receipt['outcome'] == 'interrupted':
        need(isinstance(receipt.get('interruption'), str), 'Interruption without its cause: ' + name)
        outcome = 'interrupted'
    elif observed is not None and observed <= deadline and exit_code is not None:
        outcome = 'exited-zero' if exit_code == 0 else 'exited-nonzero'
    elif ended >= deadline and state in ('running', 'exited-after', 'unknown'):
        outcome = 'deadline-reached-while-running'
    else:
        outcome = 'unobserved'
    need(outcome == receipt['outcome'], 'Phase outcome differs from its derivation: ' + name)
    return {'outcome': outcome, 'exitCode': exit_code, 'startedEpoch': started, 'endedEpoch': ended, 'elapsedSeconds': ended - started,
            'deadlineEpoch': deadline, 'leaderExitObservedEpoch': observed, 'leaderStateAtDeadline': state, 'cleanupComplete': clean,
            'logComplete': receipt['logBytesObserved'] == receipt['logBytesRetained'],
            'log': {'bytes': len(log), 'sha256': sha256(log), 'observedBytes': receipt['logBytesObserved']}}


def derive_job(jobs, run, attempt, head):
    rows = [j for j in jobs['jobs'] if j['name'] == 'producer']
    need(len(rows) == 1, 'One producer job expected')
    gh = rows[0]
    need(str(gh['run_id']) == run and str(gh['run_attempt']) == attempt and gh['head_sha'] == head, 'Job identity differs')
    need(gh['status'] == 'completed' and gh['labels'] == ['macos-15'], 'Job status or runner label differs')
    steps = {}
    for step in gh['steps']:
        for key, prefix in (('controller', CONTROLLER_STEP), ('cleanup', CLEANUP_STEP), ('upload', UPLOAD_STEP)):
            if step['name'].startswith(prefix):
                need(key not in steps, 'Duplicate job step: ' + key)
                steps[key] = {'conclusion': step['conclusion'], 'startedEpoch': epoch(step['started_at']), 'completedEpoch': epoch(step['completed_at'])}
    need(set(steps) == {'controller', 'cleanup', 'upload'}, 'Producer job steps missing')
    return {'id': gh['id'], 'startedEpoch': epoch(gh['started_at']), 'completedEpoch': epoch(gh['completed_at']), 'conclusion': gh['conclusion'],
            'runner': gh['runner_name'], 'labels': gh['labels'], 'steps': steps}


def derive_window(window, budget, job):
    reserve = sum(budget['reserveSeconds'].values())
    need(reserve == budget['finalizationReserveSeconds'] and window['reserveSeconds'] == budget['reserveSeconds'], 'Reserve differs from the pin')
    need(window['setupAllowanceSeconds'] == budget['setupAllowanceSeconds'], 'Setup allowance differs from the pin')
    start = window['jobStartEpoch']
    # The first step takes the clock after GitHub's job start, inside the setup allowance.
    need(job['startedEpoch'] - CLOCK_SLACK <= start <= job['startedEpoch'] + budget['setupAllowanceSeconds'], 'Job clock outside the GitHub job start')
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


def derive_outputs(artifact, inputs, result):
    selected = inputs['selectedArtifact']
    publisher = artifact.json('PUBLISHER-MEMBERS.json')
    built = artifact.json('BUILT-MEMBERS.json')
    a = {r['path']: r for r in publisher}
    b = {r['path']: r for r in built}
    need(len(a) == len(publisher) == selected['members'] and len(b) == len(built), 'Member inventory duplicates or count')
    common = set(a) & set(b)
    identical_entries = sum(1 for p in common if a[p] == b[p])
    files = [p for p in common if a[p]['type'] == b[p]['type'] == 'file']
    equal_bodies = sum(1 for p in files if (a[p]['bytes'], a[p]['sha256']) == (b[p]['bytes'], b[p]['sha256']))
    categories = {}
    for path in sorted(p for p in common if a[p] != b[p]):
        x, y = a[path], b[path]
        kind = 'content' if (x.get('sha256'), x.get('target'), x['type']) != (y.get('sha256'), y.get('target'), y['type']) else 'mode-only'
        key = kind + ':' + '/'.join(path.split('/')[1:3])
        categories[key] = categories.get(key, 0) + 1
    root = selected['root']
    missing = [m['path'] for m in selected['requiredMembers'] if not usable(m, b, root)]
    version_matches = b.get(root + '/VERSION', {}).get('sha256') == sha256(selected['version'].encode())
    need(a.get(root + '/VERSION', {}).get('sha256') == sha256(selected['version'].encode())
         and all(usable(m, a, root) for m in selected['requiredMembers']), 'Publisher inventory does not satisfy its own pins')
    claimed = artifact.json('OUTPUTS.json')
    need(result.get('outputs') == claimed, 'Result outputs differ from OUTPUTS.json')
    need(claimed['comparison']['identicalMembers'] == identical_entries and claimed['comparison']['samePathSet'] == (set(a) == set(b)),
         'Claimed member comparison differs from the inventories')
    need(claimed['completeness']['complete'] == (not missing and version_matches), 'Claimed completeness differs from the inventories')
    need(claimed['embeddedCrates'] == sorted(inputs['cargo']['embeddedInPublisherBinary']), 'Rebuilt linker crate set differs from the pin')
    archive = claimed['archive']
    need(archive['name'] == selected['root'] + '.tar.gz' and archive['bytes'] > 0 and SHA.match(archive['sha256'])
         and claimed['publisherArchiveSHA256'] == selected['sha256'] and claimed['dist'] == [archive['name']], 'Selected archive identity')
    linker = b.get(root + '/bin/wasm-component-ld', {})
    return {'publisherMembers': len(a), 'builtMembers': len(b), 'samePathSet': set(a) == set(b),
            'identicalInventoryEntries': identical_entries, 'regularFilesCompared': len(files), 'identicalFileBodies': equal_bodies,
            'differingEntriesByKindAndArea': categories, 'requiredMembers': len(selected['requiredMembers']), 'requiredMissing': missing,
            'versionMatches': version_matches, 'complete': not missing and version_matches,
            'archive': {'name': archive['name'], 'bytes': archive['bytes'], 'sha256': archive['sha256'], 'digestSource': 'producer-reported',
                        'retainedInArtifact': False},
            'componentLinker': {'bytes': linker.get('bytes'), 'sha256': linker.get('sha256'),
                                'bodyEqualToPublisher': linker.get('sha256') == a.get(root + '/bin/wasm-component-ld', {}).get('sha256')}}


def derive_build_log(artifact, phase, inputs, lock, succeeded):
    """Facts the original command printed itself. A truncated log keeps only
    what its retained prefix proves; a failed command keeps no success facts."""
    log = artifact.bytes('original-build.log')
    value = {'logComplete': phase['logComplete'], 'retainedBytes': phase['log']['bytes'], 'observedBytes': phase['log']['observedBytes']}
    compiled = sorted(set((n.decode(), v.decode()) for n, v in COMPILING.findall(log)))
    locked = {(p['name'], p['version']) for p in lock_packages(lock)}
    need(set(compiled) <= locked, 'Cargo compiled a crate outside the reconstructed lock')
    value['cargoCompiledCrates'] = len(compiled)
    value['cargoLockPackages'] = len(locked)
    fetched = sorted(set(u.decode() for u in RECIPE_DOWNLOAD.findall(log)))
    pinned = {r['url'] for r in inputs['externalProjectArchives']}
    value['seededArchivesReused'] = log.count(SKIPPED_DOWNLOAD)
    # The log shows which URL was used, not whether the recipe checked its hash.
    value['recipeDownloads'] = [{'url': u, 'times': log.count(b"-- Using src='" + u.encode() + b"'"), 'pinnedByCarrier': u in pinned,
                                 'hashVerificationFromLog': 'unknown'} for u in fetched]
    value['ctest'] = None
    if phase['logComplete']:
        totals = CTEST.findall(log)
        need(len(totals) <= 1, 'More than one ctest summary in the build log')
        if totals:
            percent, failed, total = (int(x) for x in totals[0])
            need(failed <= total and percent == (100 if total == 0 else ((total - failed) * 100) // total), 'ctest summary arithmetic')
            skipped = sum(len([l for l in block.split(b'\n') if l.strip()]) for block in NOT_RUN.findall(log))
            value['ctest'] = {'total': total, 'failed': failed, 'notRun': skipped,
                              'allExecutedAndPassed': total > 0 and failed == 0 and skipped == 0}
        if succeeded:
            root = inputs['cargo']['root']
            need(totals, 'A successful build without its ctest summary')
            need(compiled and b'Installed package `' + root['name'].encode() + b' v' + root['version'].encode() + b'`' in log,
                 'Component linker install not observed')
    return value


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
    listed = [(r['root'], r['member']) for r in claimed['discovered']]
    need(len(listed) == len(set(listed)), 'Duplicate discovered notice row')
    roots = {}
    for row in claimed['discovered']:
        body = artifact.bytes('notices/' + row['root'] + '/' + row['member'])
        need(len(body) == row['bytes'] and sha256(body) == row['sha256'], 'Discovered notice body differs: ' + row['member'])
        roots[row['root']] = roots.get(row['root'], 0) + 1
    need({r + '/' + m for r, m in listed} == artifact.files_under('notices'), 'Discovered notice rows and retained bodies differ')
    # A retained pin inside a discovery root must also be among the copied bodies, byte for byte.
    discover = {d['root']: d['glob'] for d in inputs['notices']['discoverIn']}
    for pin in inputs['notices']['retained']:
        if pin['owner'] == 'A08' and discover.get(pin['root']) == '.' and '/' not in pin['member']:
            body = artifact.bytes('notices/' + pin['root'] + '/' + pin['member'])
            need(len(body) == pin['bytes'] and sha256(body) == pin['sha256'], 'Copied body differs from its retained pin: ' + pin['file'])
    return {'retained': len(rows), 'a08BodiesEqualToInputs': equal, 'binaryenHeldByHash': len(rows) - equal,
            'discoveredBodies': len(listed), 'discoveredByRoot': roots}


def derive_preparation(artifact, inputs):
    rows = artifact.json('ACQUISITION.json')
    ids = [r['id'] for r in rows]
    need(len(ids) == len(set(ids)), 'Duplicate acquisition receipt')
    pins = {r['id']: (r['bytes'], r['sha256']) for r in inputs['tools'] + inputs['externalProjectArchives'] + inputs['sourceArchives']}
    pins['publisher-artifact'] = (inputs['selectedArtifact']['bytes'], inputs['selectedArtifact']['sha256'])
    pins.update({'crate:' + c['name'] + '@' + c['version']: (c['bytes'], c['checksum']) for c in inputs['cargo']['crates']})
    need({r['id']: (r['bytes'], r['sha256']) for r in rows} == pins, 'Acquired inputs differ from the pins')
    source, u = artifact.json('SOURCE.json'), inputs['upstream']
    need((source['head'], source['tree'], source['tagObject'], source['describe']) == (u['commit'], u['tree'], u['tagObject'], u['describe']),
         'Checkout identity differs')
    for row in inputs['submodules']:
        sub = source['submodules'][row['path']]
        need(sub['head'] == row['commit'] and sub.get('tree') == row.get('tree'), 'Submodule differs: ' + row['path'])
    cargo = artifact.json('CARGO-RESOLUTION.json')
    reproduced = cargo['observedLockSHA256'] == inputs['cargo']['lockSHA256']
    need(cargo['matchesReconstruction'] is reproduced and reproduced, 'Cargo resolution did not reproduce the reconstruction')
    need(cargo['packagedLockUsed'] is False, 'The packaged Cargo lock was used')
    return {'acquiredInputs': len(rows), 'acquisitionRetries': sum(r['attempts'] - 1 for r in rows),
            'checkout': 'pinned commit, tree, annotated tag, describe and submodules',
            'cargoResolution': {'observedLockSHA256': cargo['observedLockSHA256'], 'packagedLockUsed': False},
            'notices': derive_notices(artifact, inputs)}


def verify(artifact, inputs, inputs_bytes, workflow_text, jobs, run, attempt, head, lock):
    need(re.findall(r'--sha256 ([0-9a-f]{64})', workflow_text) == [sha256(inputs_bytes)], 'Inputs differ from the workflow pin at the head')
    need(sha256(lock) == inputs['cargo']['lockSHA256'], 'Lock differs from its pin')
    job = derive_job(jobs, run, attempt, head)
    work = '/private/tmp/checktrail-wasi34-' + run + '-' + attempt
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
    prep = {artifact.json(n + '.json')['deadlineEpoch'] for n in result['phases'] if n not in ORIGINAL}
    need(len(prep) <= 1, 'Preparation phases disagree on their deadline')
    prep_deadline = next(iter(prep), None)
    if prep_deadline is not None:
        # The controller fixes this deadline when it starts, inside the controller step.
        origin = prep_deadline - inputs['budget']['preparationCeilingSeconds']
        need(job['steps']['controller']['startedEpoch'] - CLOCK_SLACK <= origin <= job['steps']['controller']['startedEpoch'] + 60,
             'Preparation deadline is not anchored to the controller step')

    phases = {}
    for name in result['phases']:
        need(name not in ORIGINAL or window is not None, 'Original phase without a window')
        bound = window['windowEndEpoch'] if name in ORIGINAL else prep_deadline
        phases[name] = derive_phase(artifact, name, bound, work, inputs)
        claim = result['phases'][name]
        for key in ('outcome', 'exitCode', 'startedEpoch', 'endedEpoch', 'deadlineEpoch', 'leaderStateAtDeadline', 'cleanupComplete'):
            need(claim.get(key) == phases[name][key], 'Result phase summary differs from its receipt: ' + name + '.' + key)

    # Order: preparation inside the controller step, one command after another;
    # then the window and the build; then finalize; then cleanup.
    sequence = sorted((p['startedEpoch'], n) for n, p in phases.items() if n not in ORIGINAL)
    controller = job['steps']['controller']
    for index, (started, name) in enumerate(sequence):
        need(started >= controller['startedEpoch'] - CLOCK_SLACK, 'Preparation started before the controller step: ' + name)
        if index:
            need(started >= phases[sequence[index - 1][1]]['endedEpoch'], 'Preparation phases overlap: ' + name)
    attempts = {}
    for _, name in sequence:
        attempts.setdefault(name.split('-retry-')[0], []).append(name)
    for base, names in attempts.items():
        need(names == [base] + [base + '-retry-' + str(i) for i in range(1, len(names))], 'Preparation attempts out of order: ' + base)
        need(all(phases[n]['outcome'] == 'exited-nonzero' for n in names[:-1]), 'A preparation retry after a success: ' + base)
    if window is not None:
        need(list(attempts) and all(phases[names[-1]]['outcome'] == 'exited-zero' for names in attempts.values())
             and set(attempts) == set(PREPARATION), 'Window opened without every preparation command succeeding')
        need(all(phases[n]['cleanupComplete'] for _, n in sequence), 'Window opened after an unproved preparation cleanup')
        need(all(phases[n]['endedEpoch'] <= window['windowStartEpoch'] for _, n in sequence), 'Preparation overlaps the window')
        build = phases.get('original-build')
        need(build is None or 0 <= build['startedEpoch'] - window['windowStartEpoch'] < 5, 'Original build did not start when the window opened')
        if 'original-finalize' in phases:
            final = phases['original-finalize']
            # The carrier launches finalize only after a successful build, with only its own three artifacts.
            need(build is not None and build['outcome'] == 'exited-zero' and final['startedEpoch'] >= build['endedEpoch']
                 and final['startedEpoch'] < window['windowEndEpoch'], 'Finalize overlaps or does not follow a successful build')
            version = inputs['selectedArtifact']['version'].split('\n', 1)[0]
            own = {'wasi-toolchain-' + version + '-arm64-macos.tar.gz', 'wasi-sysroot-' + version + '.tar.gz', 'libclang_rt-' + version + '.tar.gz'}
            need(sorted(result.get('finalizeInputs') or []) == sorted(own), 'Finalize inputs are not exactly this job\'s own three artifacts')
    last = max([p['endedEpoch'] for p in phases.values()] or [job['startedEpoch']])
    need(last <= job['steps']['controller']['completedEpoch'] + CLOCK_SLACK, 'Phase ended after the controller step')

    record = {'run': int(run), 'attempt': int(attempt), 'head': head,
              'job': {k: job[k] for k in ('id', 'startedEpoch', 'completedEpoch', 'conclusion', 'runner', 'labels')}, 'window': window,
              'phases': {k: {x: v[x] for x in ('outcome', 'exitCode', 'elapsedSeconds', 'cleanupComplete', 'log')} for k, v in phases.items()},
              'host': None, 'preparation': None, 'outputs': None, 'buildLog': None}
    need(window is None or result.get('host'), 'Window opened without host admission evidence')
    if result.get('host'):
        host = result['host']
        need(host['arch'] == 'arm64' and host['freeBytes'] >= inputs['host']['minimumFreeBytes'] and sorted(host['tools']) == sorted(inputs['hostTools'])
             and all(host['tools'][k]['version'] == v for k, v in inputs['hostToolVersions'].items()), 'Host admission differs from the pins')
        record['host'] = {'cpus': host['cpus'], 'macos': host['macos'], 'imageVersion': host['imageVersion'],
                          'tools': {k: v['version'] for k, v in host['tools'].items()}}
    if window is not None:
        record['preparation'] = derive_preparation(artifact, inputs)

    outcomes = [phases.get(n, {}).get('outcome') for n in ORIGINAL]
    if 'interrupted' in outcomes or result['outcome'] == 'interrupted':
        # An interruption outside a phase is recorded as the controller's Stop failure.
        need('interrupted' in outcomes or (result['failure'] or {}).get('type') == 'Stop', 'Interruption without its evidence')
        outcome = 'interrupted'
    elif outcomes == ['exited-zero', 'exited-zero']:
        outcome = 'completed'
    elif 'deadline-reached-while-running' in outcomes:
        outcome = 'window-exhausted'
    elif 'exited-nonzero' in outcomes:
        outcome = 'original-command-failed'
    else:
        outcome = 'preparation-refused' if window is None else 'controller-error'
    # A controller failure after the window opened (staging, cleanup, capture) voids the run.
    need(result['outcome'] in (outcome, 'controller-error') and (result['outcome'] != 'controller-error' or window is not None),
         'Result outcome differs from its derivation')
    need(result['outcome'] != 'controller-error' or isinstance((result['failure'] or {}).get('type'), str), 'Controller error without its failure')
    record['outcome'] = result['outcome'] if result['outcome'] == 'controller-error' else outcome
    if 'original-build' in phases and phases['original-build']['outcome'] in ('exited-zero', 'exited-nonzero'):
        record['buildLog'] = derive_build_log(artifact, phases['original-build'], inputs, lock, phases['original-build']['outcome'] == 'exited-zero')
    if record['outcome'] == 'completed':
        record['outputs'] = derive_outputs(artifact, inputs, result)

    cleanup_ok = False
    if artifact.exists('CLEANUP.json') and window is not None:
        cleanup = artifact.json('CLEANUP.json')
        limit = window['jobDeadlineEpoch'] - inputs['budget']['reserveSeconds']['upload'] - inputs['budget']['reserveSeconds']['jobCompletion']
        step = job['steps']['cleanup']
        need(cleanup['startedEpoch'] >= last and step['startedEpoch'] - CLOCK_SLACK <= cleanup['startedEpoch'] <= cleanup['endedEpoch']
             and cleanup['endedEpoch'] <= step['completedEpoch'] + CLOCK_SLACK, 'Cleanup outside its job step')
        need(cleanup['withinCleanupReserve'] == (cleanup['endedEpoch'] <= limit) and cleanup['cleanupDeadlineEpoch'] == limit, 'Cleanup reserve claim')
        cleanup_ok = (cleanup['workTreeRemoved'] is True and set(cleanup['removed']) == WORK_ENTRIES and cleanup['endedEpoch'] <= limit
                      and step['conclusion'] == 'success' and job['steps']['upload']['conclusion'] == 'success'
                      and job['completedEpoch'] <= window['jobDeadlineEpoch'])
        record['cleanup'] = {'seconds': cleanup['endedEpoch'] - cleanup['startedEpoch'], 'secondsBeforeLimit': limit - cleanup['endedEpoch'],
                             'workTreeRemoved': cleanup['workTreeRemoved']}

    original_clean = all(phases[n]['cleanupComplete'] for n in ORIGINAL if n in phases)
    if record['outcome'] == 'completed':
        provisional = original_clean and record['outputs']['complete']
        kind, controller_step = 'source-build-completed-in-window', 'success'
    elif record['outcome'] == 'window-exhausted':
        provisional = original_clean and all(phases[n]['leaderStateAtDeadline'] in ('running', 'exited-after') for n in ORIGINAL
                                             if n in phases and phases[n]['outcome'] == 'deadline-reached-while-running')
        kind, controller_step = 'budget-exhaustion', 'failure'
    else:
        provisional, kind, controller_step = False, record['outcome'], None
    # The controller claims before cleanup; that claim must equal this part of the derivation.
    need(result['measurement']['counts'] is provisional, 'Measurement claim differs from its derivation')
    step_ok = controller_step is not None and job['steps']['controller']['conclusion'] == controller_step
    need(not provisional or step_ok, 'Controller step conclusion differs from the derived outcome')
    need(not (provisional and cleanup_ok) or job['conclusion'] == controller_step, 'Job conclusion differs from the derived outcome')
    record['measurement'] = {'counts': provisional and cleanup_ok and step_ok, 'kind': kind, 'cleanupConfirmed': cleanup_ok}
    progress = result.get('ninjaProgress') or []
    record['ninjaProgress'] = {'logs': len(progress), 'entries': sum(r['entries'] for r in progress)}
    record['failureCategory'] = None if result['failure'] is None else result['failure']['type']
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--inputs', required=True, type=Path, help='The carrier inputs.json at the head')
    parser.add_argument('--workflow', required=True, type=Path, help='The producer workflow at the head')
    parser.add_argument('--lock', required=True, type=Path, help='The carrier lock at the head')
    parser.add_argument('--jobs', required=True, type=Path, help='GitHub jobs API response for the run')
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
