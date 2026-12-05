"""Carrier controller for Fantomas 8.0.7's original default pipeline (Gate A A10).

Subcommands, in workflow order:

* ``prepare`` verifies the Fantomas checkout, downloads and verifies the selected
  publisher SDK and the published package, and installs the SDK into an
  isolated root that is the only SDK the build can resolve.
* ``run`` runs the phases in ``profile.json`` inside one budget window. Each
  phase owns its process tree through a Windows job; what is still running when
  a phase ends is recorded, then terminated.
* ``capture`` writes the bounded evidence directory that is uploaded.
* ``cleanup`` removes the work and source directories. A root that is a link
  or junction is refused, never followed.
* ``verify-capture`` re-checks a downloaded capture against its own manifest.

``prepare`` and ``run`` execute the publisher SDK and Fantomas's own build code,
so they require ``--operator-trust-execution``; no project file or tool argument
grants it. The job object bounds process lifetime; it is not a sandbox.
A phase's failing exit code is an observed outcome, not a controller failure:
``run`` exits 0 whenever every phase was observed and recorded.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
CONTROLLER_FILES = ('controller.py', 'winjob.py', 'profile.json', 'test_controller.py')
SECRET_NAME = re.compile(r'TOKEN|SECRET|PASSWORD|CREDENTIAL|^ACTIONS_', re.I)
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)')
CLASSIC_SUMMARY = re.compile(
    r'^\s*(Passed|Failed)!\s+-\s+Failed:\s+(\d+),\s+Passed:\s+(\d+),\s+Skipped:\s+(\d+),\s+Total:\s+(\d+),'
    r'\s+Duration:\s+.+?\s+-\s+(\S+\.dll)\s+\(([^)]+)\)\s*$')
TL_SUMMARY = re.compile(
    r'^\s*Test summary:\s+total:\s+(\d+),\s+failed:\s+(\d+),\s+succeeded:\s+(\d+),\s+skipped:\s+(\d+),\s+duration:\s+.+$')
NOTICE_NAME = re.compile(r'^(LICEN[CS]E|COPYING|NOTICE|THIRD-?PARTY-?NOTICES?)([._-].*)?$', re.I)
PACKAGE_VOLATILE = re.compile(r'^(\.signature\.p7s|\[Content_Types\]\.xml|_rels/\.rels|package/services/metadata/core-properties/[^/]+\.psmdcp)$')


class Refused(Exception):
    """A pin, binding, bound or ownership rule did not hold."""


def need(condition, message):
    if not condition:
        raise Refused(message)


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def file_identity(path, algorithms=('sha256',)):
    digests = {name: hashlib.new(name) for name in algorithms}
    size = 0
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            size += len(chunk)
            for digest in digests.values():
                digest.update(chunk)
    return {'bytes': size, **{name: digest.hexdigest() for name, digest in digests.items()}}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    with open(path, 'x', encoding='utf-8', newline='\n') as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write('\n')


def load_profile(path):
    raw = Path(path).read_bytes()
    profile = json.loads(raw)
    need(profile.get('schemaVersion') == 1 and profile.get('profile') == 'fantomas-8.0.7-default-pipeline-v1', 'Unexpected profile')
    return profile, sha256(raw)


# ------------------------------------------------------------ budget

def budget_plan(profile):
    """Declared preparation, window and reserve. The window is what the original commands may use."""
    budget = profile['budget']
    preparation = sum(budget['preparationStepMinutes'].values())
    finalization = sum(budget['finalizationStepMinutes'].values())
    total = preparation + budget['runStepMinutes'] + finalization + budget['jobOverheadMinutes']
    need(total <= budget['jobTimeoutMinutes'] <= 300, 'Declared steps exceed the five-hour job budget')
    window = budget['runStepMinutes'] * 60 - budget['runStepTeardownSeconds']
    need(window > 0 and budget['runStepTeardownSeconds'] >= profile['limits']['lingeringTerminationSeconds'] * 2,
         'Run step teardown cannot hold the lingering-process termination')
    return {'jobTimeoutMinutes': budget['jobTimeoutMinutes'], 'preparationMinutes': preparation,
            'finalizationReserveMinutes': finalization + budget['jobOverheadMinutes'],
            'runStepMinutes': budget['runStepMinutes'], 'originalWindowSeconds': window,
            'declaredMinutesTotal': total}


# ------------------------------------------------------------ environment

def build_environment(base, sdk_root, nuget_root, profile, exists=os.path.exists):
    """The phase environment: the runner's own, minus credentials and other SDK locations."""
    replaced = {name.upper() for name in profile['environment']['locationVariablesReplaced']}
    removed_secret = sorted(name for name in base if SECRET_NAME.search(name))
    removed_location = sorted(name for name in base if name.upper() in replaced)
    env = {name: value for name, value in base.items() if name not in removed_secret and name not in removed_location}
    path_name = next((name for name in env if name.upper() == 'PATH'), 'PATH')
    kept, dropped = [], []
    for entry in env.get(path_name, '').split(os.pathsep):
        if not entry:
            continue
        if any(exists(os.path.join(entry, name)) for name in ('dotnet.exe', 'dotnet')):
            dropped.append(entry)
        else:
            kept.append(entry)
    env[path_name] = os.pathsep.join([str(sdk_root)] + kept)
    env.update(profile['environment']['set'])
    env['DOTNET_ROOT'] = str(sdk_root)
    env['NUGET_PACKAGES'] = str(nuget_root)
    return env, {'removedCredentialNames': removed_secret, 'replacedLocationNames': removed_location,
                 'droppedPathEntriesHoldingDotnet': len(dropped), 'set': sorted(profile['environment']['set']),
                 'dotnetRoot': 'work/dotnet', 'nugetPackages': 'work/nuget-packages'}


def phase_argv(phase, dotnet, substitutions):
    argv = []
    for item in phase['argv']:
        if item == '{dotnet}':
            argv.append(str(dotnet))
        elif item.startswith('{'):
            need(item in substitutions, 'Unknown argument placeholder ' + item)
            argv.append(str(substitutions[item]))
        else:
            argv.append(item)
    return argv


# ------------------------------------------------------------ phase lifecycle

def run_phase(name, argv, cwd, env, log_path, seconds, job_factory, limits, clock=time.monotonic, poll=5):
    """Run one phase in its own job; record its outcome and everything it left running."""
    need(re.fullmatch(r'[a-z][a-z-]{1,40}', name), 'Fixed phase name required')
    record = {'name': name, 'startedAt': now(), 'timeoutSeconds': round(seconds, 3), 'exitCode': None, 'timedOut': False,
              'lingeringAtExit': [], 'ownedCleanupComplete': False, 'errors': []}
    started = clock()
    job = job_factory()
    try:
        with open(log_path, 'xb') as log:
            process = job.spawn(argv, cwd, env, log)
            deadline = started + max(0.001, seconds)
            while True:
                try:
                    process.wait(timeout=max(0.001, min(poll, deadline - clock())))
                    break
                except subprocess.TimeoutExpired:
                    if log_path.stat().st_size > limits['logBytes']:
                        record['errors'].append({'type': 'LogBound', 'message': 'log exceeded its bound while running'})
                        job.terminate(1)
                        process.wait(timeout=limits['lingeringTerminationSeconds'])
                        break
                    if clock() >= deadline:
                        record['timedOut'] = True
                        job.terminate(1)
                        process.wait(timeout=limits['lingeringTerminationSeconds'])
                        break
            record['exitCode'] = process.returncode
            record['elapsedSeconds'] = round(clock() - started, 3)
            lingering = job.members()
            record['lingeringAtExit'] = sorted({row['image'] or 'unknown' for row in lingering})
            record['lingeringCount'] = len(lingering)
            if lingering:
                job.terminate(1)
            record['ownedCleanupComplete'] = wait_empty(job, limits['lingeringTerminationSeconds'], clock)
    except Exception as error:
        record['errors'].append({'type': type(error).__name__, 'message': str(error)[:500]})
        try:
            job.terminate(1)
        except Exception as inner:
            record['errors'].append({'type': type(inner).__name__, 'message': 'terminate: ' + str(inner)[:200]})
    finally:
        job.close()
    record['endedAt'] = now()
    if log_path.exists():
        record['log'] = {'file': log_path.name, **file_identity(log_path)}
        if record['log']['bytes'] > limits['logBytes'] and not any(row['type'] == 'LogBound' for row in record['errors']):
            record['errors'].append({'type': 'LogBound', 'message': 'log exceeds its bound'})
    record['observed'] = record['exitCode'] is not None and not record['errors'] and record['ownedCleanupComplete']
    return record


def wait_empty(job, seconds, clock=time.monotonic):
    deadline = clock() + seconds
    while job.members():
        if clock() >= deadline:
            return False
        time.sleep(0.25)
    return True


def windows_job():
    sys.path.insert(0, str(HERE))
    import winjob
    return winjob.WindowsJob()


def output_snapshot(source, limits):
    """Identities of every build output present now, so later phases cannot be mistaken for earlier ones."""
    artifacts = Path(source) / 'artifacts'
    value = {}
    for label, relative in (('bin', 'bin'), ('package', 'package')):
        value[label] = catalog(artifacts / relative, limits['catalogFiles']) if (artifacts / relative).is_dir() else None
    obj = artifacts / 'obj'
    value['generatedDocuments'] = ([{'path': path.relative_to(obj).as_posix(), **file_identity(path)}
                                    for path in sorted(obj.rglob('*AssemblyAttributes.fs'))] if obj.is_dir() else None)
    return value


# Skips that are themselves outcomes of the original run, and skips that leave required evidence missing.
OUTCOME_SKIPS = ('default-pipeline-produced-the-package', 'init-failed', 'window-exhausted')
MISSING_SKIPS = ('input-absent', 'input-differs-from-selected', 'window-used', 'an-original-phase-was-not-observed')


def run_phases(profile, source, work, window_seconds, job_factory, env, dotnet, clock=time.monotonic, poll=5):
    """Every phase shares one window. Only an original command stopped at the window end is the measured exhaustion.

    run.json is rewritten after every phase, before that phase's output snapshot, so an interrupted
    run step keeps every outcome already observed.
    """
    limits = profile['limits']
    logs = work / 'logs'
    logs.mkdir()
    snapshots = work / 'snapshots'
    snapshots.mkdir()
    deadline = clock() + window_seconds
    substitutions = {'{publishedPackage}': work / 'downloads' / profile['publishedPackage']['file'],
                     '{fsharpCorePackage}': fsharp_core_cache_path(work, profile)}
    selected = {'{publishedPackage}': profile['publishedPackage'], '{fsharpCorePackage}': profile['fsharpCorePackage']}
    state = {'windowSeconds': window_seconds, 'phases': [], 'originalCommandExhausted': False, 'complete': False}
    phases = state['phases']

    def persist():
        state.update(summarize_phases(profile, phases))
        atomic_json(work / 'run.json', state)

    for phase in profile['phases']:
        row = {'name': phase['name'], 'kind': phase['kind'], 'origin': phase['origin']}
        remaining = deadline - clock()
        skip = None
        if state['originalCommandExhausted']:
            skip = 'window-exhausted'
        elif remaining <= 0:
            skip = 'window-used'
        elif not original_completed(phases):
            skip = 'an-original-phase-was-not-observed'
        elif phase.get('requires') == 'init-succeeded' and not init_succeeded(phases):
            skip = 'init-failed'
        elif phase.get('when') == 'no-package-after-default-pipeline' and built_package(source, profile) is not None:
            skip = 'default-pipeline-produced-the-package'
        elif phase['kind'] == 'observation':
            missing = [key for key in substitutions if key in phase['argv'] and not Path(substitutions[key]).is_file()]
            differing = [key for key in substitutions if key in phase['argv'] and key not in missing
                         and file_identity(substitutions[key]) != {'bytes': selected[key]['bytes'], 'sha256': selected[key]['sha256']}]
            if missing or differing:
                skip = 'input-absent' if missing else 'input-differs-from-selected'
                row['inputs'] = missing or differing
        if skip:
            phases.append({**row, 'ran': False, 'reason': skip})
            persist()
            continue
        seconds = min(remaining, phase.get('maxSeconds') or remaining)
        argv = phase_argv(phase, dotnet, substitutions)
        record = run_phase(phase['name'], argv, source, env, logs / (phase['name'] + '.log'), seconds, job_factory, limits, clock,
                           poll)
        # A stop at the window end is a measurement only once the phase is fully observed: its exit
        # seen, its job emptied and its outputs snapshotted. Until then it is unconfirmed, and an
        # unconfirmed stop keeps its timeout and errors and credits nothing.
        reached = bool(record['timedOut'] and seconds >= remaining)
        record.update(stoppedAtWindowEnd=False, windowEndStopUnconfirmed=reached)
        phases.append({**row, 'ran': True, 'argv': [Path(argv[0]).name] + phase['argv'][1:], **record})
        persist()
        current = phases[-1]
        if phase['kind'] != 'observation':
            try:
                target = snapshots / (phase['name'] + '.json')
                write_json(target, output_snapshot(source, limits))
                current['outputsAfter'] = {'file': 'snapshots/' + target.name, **file_identity(target)}
            except (OSError, ValueError, Refused) as error:
                current['errors'].append({'type': type(error).__name__, 'message': 'snapshot: ' + str(error)[:300]})
                current['observed'] = False
        current.update(stoppedAtWindowEnd=reached and current['observed'], windowEndStopUnconfirmed=reached and not current['observed'])
        if phase['kind'] == 'original' and current['stoppedAtWindowEnd']:
            state['originalCommandExhausted'] = True
        persist()
    state['complete'] = True
    persist()
    return state


def summarize_phases(profile, phases):
    ran = [row for row in phases if row['ran']]
    missing = [row['name'] for row in phases if not row['ran'] and row['reason'] in MISSING_SKIPS]
    missing += [row['name'] for row in ran if not row.get('observed')]
    return {'allRanPhasesObserved': all(row.get('observed') for row in ran),
            'phasesAccountedFor': [row['name'] for row in phases] == [row['name'] for row in profile['phases']],
            'requiredEvidenceMissing': missing,
            'requiredPhasesObserved': not missing}


def original_completed(phases):
    return all(row.get('observed') for row in phases if row['kind'] == 'original' and row['ran'])


def init_succeeded(phases):
    init = [row for row in phases if row['name'] == 'init']
    return len(init) == 1 and init[0].get('observed') is True and init[0].get('exitCode') == 0


def atomic_json(path, value):
    temporary = path.with_name(path.name + '.next')
    with open(temporary, 'w', encoding='utf-8', newline='\n') as handle:
        json.dump(value, handle, indent=2, sort_keys=True)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def fsharp_core_cache_path(work, profile):
    package = profile['fsharpCorePackage']
    return work / 'nuget-packages' / package['id'].lower() / package['version'] / (
        '%s.%s.nupkg' % (package['id'].lower(), package['version']))


def built_package(source, profile):
    path = Path(source) / 'artifacts' / 'package' / 'release' / profile['publishedPackage']['file']
    return path if path.is_file() else None


# ------------------------------------------------------------ preparation

def download(url, target, limit):
    request = urllib.request.Request(url, headers={'User-Agent': 'fantomas-a10-carrier/1'})
    size = 0
    with urllib.request.urlopen(request, timeout=600) as response, open(target, 'xb') as handle:
        need(response.status == 200, 'Unexpected HTTP status for ' + url)
        for chunk in iter(lambda: response.read(1024 * 1024), b''):
            size += len(chunk)
            need(size <= limit, 'Download exceeds its bound: ' + url)
            handle.write(chunk)


def safe_extract(archive_path, destination, limit_files):
    """Extract the SDK zip as data: no absolute, drive, backslash or parent paths; regular members only."""
    destination.mkdir()
    count = 0
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        need(0 < len(infos) <= limit_files, 'SDK archive entry count outside its bound')
        for info in infos:
            name = info.filename
            parts = PurePosixPath(name).parts
            # zipfile rewrites a backslash to "/" in filename on Windows; orig_filename keeps the stored name.
            raw = info.orig_filename
            need(not name.startswith('/') and '\\' not in raw and ':' not in raw and '..' not in parts and parts,
                 'SDK archive entry escapes its root: ' + raw)
            mode = (info.external_attr >> 16) & 0o170000
            need(mode in (0, stat.S_IFREG, stat.S_IFDIR), 'SDK archive entry is not a file or directory: ' + name)
            target = destination.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as body, open(target, 'xb') as handle:
                shutil.copyfileobj(body, handle, 1024 * 1024)
            count += 1
    return count


def admit_image_runtimes(image_root, dotnet_root, spec):
    """Copy the runner image's runtimes and targeting packs below the selected SDK's major, never an SDK.

    setup-dotnet installs the selected SDK beside the image's own runtimes, so net10.0 tests and tools
    run on a .NET 10 runtime there. Each admitted version directory is recorded by a content digest.
    """
    need(image_root.is_dir(), 'Runner image dotnet root is absent')
    rows = []
    for top in spec['directories']:
        if not (image_root / top).is_dir():
            continue
        for framework in sorted((image_root / top).iterdir()):
            if not framework.is_dir():
                continue
            for version in sorted(framework.iterdir()):
                major = version.name.split('.')[0]
                if not version.is_dir() or not major.isdigit() or int(major) >= spec['belowMajor']:
                    continue
                target = dotnet_root / top / framework.name / version.name
                need(not target.exists(), 'Admitted runtime would replace a selected SDK member: ' + target.name)
                files = catalog(version, 100000)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(version, target, symlinks=False)
                need(catalog(target, 100000) == files, 'Admitted runtime changed while copying: ' + version.name)
                digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
                rows.append({'directory': top + '/' + framework.name + '/' + version.name, 'files': len(files),
                             'bytes': sum(row['bytes'] for row in files), 'contentSha256': digest})
    need(rows, 'No runner image runtime was admitted')
    return rows


def git(source, *args):
    result = subprocess.run(['git', '-C', str(source), *args], capture_output=True, timeout=300)
    need(result.returncode == 0, 'git %s failed' % args[0])
    return result.stdout.decode('utf-8', 'replace')


def verify_checkout(source, fantomas):
    head = git(source, 'rev-parse', 'HEAD').strip()
    tree = git(source, 'rev-parse', 'HEAD^{tree}').strip()
    need(head == fantomas['commit'], 'Fantomas checkout is not the pinned commit')
    need(tree == fantomas['tree'], 'Fantomas checkout tree differs from its pin')
    status = git(source, 'status', '--porcelain=v1', '--untracked-files=all', '--ignored')
    need(status == '', 'Fantomas checkout is not clean before the build')
    tracked = git(source, 'ls-files', '-z').split('\0')
    need(len([row for row in tracked if row]) == fantomas['trackedFiles'], 'Fantomas checkout tracked file count differs')
    autocrlf = subprocess.run(['git', '-C', str(source), 'config', '--show-origin', '--get-all', 'core.autocrlf'],
                              capture_output=True, timeout=60).stdout.decode('utf-8', 'replace').strip().splitlines()
    return {'commit': head, 'tree': tree, 'clean': True, 'trackedFiles': fantomas['trackedFiles'],
            'coreAutocrlf': [line.split('\t')[-1] for line in autocrlf], 'coreAutocrlfOrigins': len(autocrlf),
            'gitVersion': subprocess.run(['git', '--version'], capture_output=True, timeout=60).stdout.decode().strip()}


def prepare(arguments):
    profile, profile_sha = load_profile(arguments.profile)
    source, work = Path(arguments.source).resolve(), Path(arguments.work).resolve()
    need(not work.exists(), 'Work directory must be fresh')
    started = time.monotonic()
    work.mkdir(parents=True)
    downloads = work / 'downloads'
    downloads.mkdir()
    checkout = verify_checkout(source, profile['fantomas'])
    (work / 'source-eol.txt').write_bytes(git(source, 'ls-files', '--eol').encode('utf-8'))
    sdk = profile['sdk']
    archive = downloads / Path(sdk['url']).name
    download(sdk['url'], archive, sdk['bytes'])
    identity = file_identity(archive, ('sha256', 'sha512'))
    need(identity == {'bytes': sdk['bytes'], 'sha256': sdk['sha256'], 'sha512': sdk['sha512']}, 'SDK archive differs from its pin')
    published = profile['publishedPackage']
    download(published['url'], downloads / published['file'], published['bytes'])
    need(file_identity(downloads / published['file']) == {'bytes': published['bytes'], 'sha256': published['sha256']},
         'Published package differs from its pin')
    dotnet_root = work / 'dotnet'
    extracted = safe_extract(archive, dotnet_root, profile['limits']['catalogFiles'])
    archive.unlink()
    runtimes = admit_image_runtimes(Path(profile['imageRuntimes']['root']), dotnet_root, profile['imageRuntimes'])
    (work / 'nuget-packages').mkdir()
    env, environment = build_environment(dict(os.environ), dotnet_root, work / 'nuget-packages', profile)
    dotnet = dotnet_root / 'dotnet.exe'
    need(dotnet.is_file(), 'SDK root has no dotnet.exe')
    probes = {}
    outputs = {}
    for label, argv in (('listSdks', ['--list-sdks']), ('listRuntimes', ['--list-runtimes']), ('version', ['--version']),
                        ('info', ['--info'])):
        result = subprocess.run([str(dotnet), *argv], cwd=source, env=env, capture_output=True, timeout=300)
        (work / ('dotnet-' + label + '.txt')).write_bytes(result.stdout)
        probes[label] = {'exitCode': result.returncode, 'bytes': len(result.stdout), 'sha256': sha256(result.stdout)}
        need(result.returncode == 0, 'dotnet ' + argv[0] + ' failed')
        outputs[label] = result.stdout.decode('utf-8', 'replace')
    listed = [line.split(' [')[0] for line in outputs['listSdks'].splitlines() if line.strip()]
    resolved = outputs['version'].strip()
    need(listed == [sdk['version']], 'The isolated root resolves other SDKs: %s' % listed)
    need(resolved == sdk['version'], 'global.json resolves another SDK: ' + resolved)
    available = [line.split(' [')[0] for line in outputs['listRuntimes'].splitlines() if line.strip()]
    for required in profile['imageRuntimes']['requiredRuntimes']:
        need(any(row.startswith(required) for row in available), 'The isolated root lacks the runtime ' + required)
    write_json(work / 'prepare.json', {
        'profileSha256': profile_sha, 'checkout': checkout, 'sdk': {**{k: sdk[k] for k in ('version', 'rid', 'url', 'bytes', 'sha256', 'sha512')},
                                                                    'extractedFiles': extracted, 'listedSdks': listed,
                                                                    'resolvedInSource': resolved},
        'source': str(source), 'imageRuntimes': runtimes, 'listedRuntimes': available,
        'publishedPackage': published, 'environment': environment, 'probes': probes,
        'budget': budget_plan(profile), 'elapsedSeconds': round(time.monotonic() - started, 3), 'endedAt': now(),
    })
    return 0


def run(arguments, job_factory=windows_job):
    profile, _ = load_profile(arguments.profile)
    source, work = Path(arguments.source).resolve(), Path(arguments.work).resolve()
    profile_sha = sha256(Path(arguments.profile).read_bytes())
    need((work / 'prepare.json').is_file() and not (work / 'run.json').exists(), 'Run needs a prepared, unused work directory')
    prepared = json.loads((work / 'prepare.json').read_text(encoding='utf-8'))
    need(prepared['profileSha256'] == profile_sha, 'Run profile differs from the prepared profile')
    need(prepared['source'] == str(source), 'Run source differs from the prepared checkout')
    need(verify_checkout(source, profile['fantomas']) == prepared['checkout'], 'Checkout changed after preparation')
    plan = budget_plan(profile)
    dotnet_root = work / 'dotnet'
    env, _ = build_environment(dict(os.environ), dotnet_root, work / 'nuget-packages', profile)
    result = run_phases(profile, source, work, plan['originalWindowSeconds'], job_factory, env, dotnet_root / 'dotnet.exe')
    return 0 if result['requiredPhasesObserved'] and result['phasesAccountedFor'] else 1


# ------------------------------------------------------------ capture

def catalog(root, limit, skip=()):
    rows = []
    root = Path(root)
    need(root.is_dir() and not root.is_symlink(), 'Catalog root is absent: ' + root.name)
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in dirs:
            need(not (Path(folder) / name).is_symlink(), 'Catalog directory is a link: ' + name)
        dirs[:] = sorted(name for name in dirs if name not in skip)
        for name in sorted(files):
            path = Path(folder) / name
            info = path.lstat()
            need(stat.S_ISREG(info.st_mode), 'Catalog member is not a regular file: ' + str(path.relative_to(root)))
            rows.append({'path': path.relative_to(root).as_posix(), **file_identity(path)})
            need(len(rows) <= limit, 'Catalog exceeds its file bound')
    return rows


def strip_ansi(text):
    return ANSI.sub('', text)


def test_outcomes(text):
    """Test summaries printed by dotnet test; an unparsed log yields no outcome, never a pass."""
    assemblies, totals = [], []
    for line in strip_ansi(text).splitlines():
        found = CLASSIC_SUMMARY.match(line)
        if found:
            assemblies.append({'result': found.group(1), 'failed': int(found.group(2)), 'passed': int(found.group(3)),
                               'skipped': int(found.group(4)), 'total': int(found.group(5)),
                               'assembly': re.split(r'[\\/]', found.group(6))[-1], 'target': found.group(7)})
            continue
        found = TL_SUMMARY.match(line)
        if found:
            totals.append({'total': int(found.group(1)), 'failed': int(found.group(2)), 'succeeded': int(found.group(3)),
                           'skipped': int(found.group(4))})
    for row in assemblies:
        need(row['failed'] + row['passed'] + row['skipped'] == row['total'], 'Test summary does not add up')
        need((row['result'] == 'Passed') == (row['failed'] == 0), 'Test summary result disagrees with its counts')
    for row in totals:
        need(row['failed'] + row['succeeded'] + row['skipped'] == row['total'], 'Test summary does not add up')
    return {'assemblies': assemblies, 'summaries': totals, 'parsed': bool(assemblies or totals)}


def package_members(path):
    with zipfile.ZipFile(path) as archive:
        return {info.filename: {'bytes': info.file_size, 'sha256': sha256(archive.read(info))}
                for info in archive.infolist() if not info.is_dir()}


def compare_packages(built, published):
    """Member-level comparison. Equality is recorded either way and is not required."""
    left, right = package_members(built), package_members(published)
    rows = []
    for name in sorted(set(left) | set(right)):
        a, b = left.get(name), right.get(name)
        relation = 'identical' if a == b else 'only-built' if b is None else 'only-published' if a is None else 'different'
        rows.append({'member': name, 'relation': relation, 'volatile': bool(PACKAGE_VOLATILE.match(name)),
                     'built': a, 'published': b})
    substantive = [row for row in rows if not row['volatile']]
    return {'builtFile': file_identity(built), 'publishedFile': file_identity(published),
            'wholeFileEqual': file_identity(built) == file_identity(published), 'members': rows,
            'substantiveMembers': len(substantive),
            'substantiveIdentical': sum(1 for row in substantive if row['relation'] == 'identical'),
            'substantiveAllIdentical': all(row['relation'] == 'identical' for row in substantive)}


def generated_documents(source, expected):
    """Every SDK-generated AssemblyAttributes.fs the build wrote, compared with the N5 projection."""
    rows = []
    obj = Path(source) / 'artifacts' / 'obj'
    if not obj.is_dir():
        return {'documents': rows, 'expectedProjects': expected['projects'], 'matchedProjects': []}
    for path in sorted(obj.rglob('*AssemblyAttributes.fs')):
        relative = path.relative_to(source).as_posix()
        project = path.relative_to(obj).parts[0]
        identity = file_identity(path)
        row = {'path': relative, 'project': project, 'fileName': path.name, **identity}
        if project in expected['projects'] and path.name == expected['fileName']:
            row['matchesProjection'] = identity == {'bytes': expected['projectedBytes'], 'sha256': expected['projectedSha256']}
        rows.append(row)
    matched = sorted({row['project'] for row in rows if row.get('matchesProjection')})
    return {'documents': rows, 'expectedProjects': expected['projects'], 'matchedProjects': matched}


def nuget_inputs(root):
    rows = []
    root = Path(root)
    if not root.is_dir():
        return rows
    for metadata in sorted(root.glob('*/*/.nupkg.metadata')):
        package, version = metadata.parent.parent.name, metadata.parent.name
        value = json.loads(metadata.read_text(encoding='utf-8-sig'))
        hashes = list(metadata.parent.glob('*.nupkg.sha512'))
        rows.append({'id': package, 'version': version, 'contentHash': value.get('contentHash'), 'source': value.get('source'),
                     'sha512File': hashes[0].read_text().strip() if len(hashes) == 1 else None})
    return rows


def copy_bounded(source_path, target, budget):
    size = Path(source_path).stat().st_size
    need(budget['bytes'] + size <= budget['limit'], 'Capture exceeds its byte bound')
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source_path, target)
    budget['bytes'] += size


def capture(arguments):
    """Write whatever exists. A missing part is recorded as an error, never as an empty success."""
    profile, profile_sha = load_profile(arguments.profile)
    source, work, out = Path(arguments.source).resolve(), Path(arguments.work).resolve(), Path(arguments.out).resolve()
    final = out
    need(not final.exists(), 'Capture directory must be fresh')
    out = final.with_name(final.name + '.partial')
    need(not out.exists(), 'A previous partial capture exists')
    out.mkdir(parents=True)
    limits = profile['limits']
    budget = {'bytes': 0, 'limit': limits['captureBytes']}
    receipt = {'schemaVersion': 1, 'profile': profile['profile'], 'profileSha256': profile_sha, 'capturedAt': now(),
               'budget': budget_plan(profile),
               'controller': {name: file_identity(HERE / name) for name in CONTROLLER_FILES},
               'host': {'platform': platform.platform(), 'python': platform.python_version(),
                        **{name: os.environ.get(name) for name in ('ImageOS', 'ImageVersion', 'RUNNER_OS', 'RUNNER_ARCH',
                                                                   'GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA',
                                                                   'GITHUB_REPOSITORY', 'GITHUB_WORKFLOW_REF')}},
               'errors': []}

    def section(name, function):
        try:
            receipt[name] = function()
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, Refused) as error:
            receipt[name] = None
            receipt['errors'].append({'section': name, 'type': type(error).__name__, 'message': str(error)[:500]})

    for name in ('prepare', 'run'):
        section(name, lambda name=name: json.loads((work / (name + '.json')).read_text(encoding='utf-8')))

    def prepare_logs():
        copied = []
        for name in ('source-eol.txt', 'dotnet-listSdks.txt', 'dotnet-listRuntimes.txt', 'dotnet-version.txt', 'dotnet-info.txt'):
            if (work / name).is_file():
                copy_bounded(work / name, out / 'prepare' / name, budget)
                copied.append(name)
        return copied

    def tests():
        outcomes = {}
        for log in sorted((work / 'logs').glob('*.log')):
            copy_bounded(log, out / 'logs' / log.name, budget)
            try:
                outcomes[log.stem] = test_outcomes(log.read_text(encoding='utf-8', errors='replace'))
            except Refused as error:
                outcomes[log.stem] = {'parsed': False, 'error': str(error)}
        return outcomes

    def generated():
        value = generated_documents(source, profile['generatedDocuments'])
        for row in value['documents']:
            copy_bounded(source / row['path'], out / 'generated' / row['path'], budget)
        return value

    packages = source / 'artifacts' / 'package' / 'release'

    def built_packages():
        rows = []
        for path in sorted(packages.iterdir()):
            if path.is_file():
                copy_bounded(path, out / 'packages' / path.name, budget)
                rows.append({'file': path.name, **file_identity(path)})
        return rows

    def comparison():
        built = built_package(source, profile)
        published = work / 'downloads' / profile['publishedPackage']['file']
        need(built is not None, 'No built Fantomas package to compare')
        return compare_packages(built, published)

    def init_downloads():
        deps = source / profile['initDownloadsDirectory']
        rows = catalog(deps, limits['catalogFiles'])
        for row in rows:
            copy_bounded(deps / row['path'], out / 'init-downloads' / row['path'], budget)
        return rows

    def snapshots():
        copied = []
        need((work / 'snapshots').is_dir(), 'No phase output snapshots were written')
        for path in sorted((work / 'snapshots').glob('*.json')):
            copy_bounded(path, out / 'snapshots' / path.name, budget)
            copied.append({'file': path.name, **file_identity(path)})
        return copied

    def notices():
        rows = [{'path': path.name, **file_identity(path)}
                for path in sorted(source.iterdir()) if path.is_file() and NOTICE_NAME.match(path.name)]
        for path in sorted(packages.glob('*.nupkg')):
            for member, identity in package_members(path).items():
                if NOTICE_NAME.match(PurePosixPath(member).name):
                    rows.append({'package': path.name, 'member': member, **identity})
        return rows

    def restored_core():
        core = fsharp_core_cache_path(work, profile)
        need(core.is_file(), 'FSharp.Core was not restored')
        identity = file_identity(core)
        selected = {k: profile['fsharpCorePackage'][k] for k in ('bytes', 'sha256')}
        need(identity == selected, 'Restored FSharp.Core differs from the selected package: ' + identity['sha256'])
        return {**identity, 'matchesSelected': True}

    section('prepareLogs', prepare_logs)
    section('tests', tests)
    section('generatedDocuments', generated)
    section('compileOutputs', lambda: catalog(source / 'artifacts' / 'bin', limits['catalogFiles']))
    section('builtPackages', built_packages)
    section('packageComparison', comparison)
    section('initDownloads', init_downloads)
    section('phaseSnapshots', snapshots)
    section('nugetInputs', lambda: nuget_inputs(work / 'nuget-packages'))
    section('fsharpCoreRestored', restored_core)
    section('notices', notices)
    write_json(out / 'receipt.json', receipt)
    manifest = catalog(out, limits['captureFiles'])
    body = (json.dumps({'files': manifest}, indent=2, sort_keys=True) + '\n').encode('utf-8')
    need(len(manifest) + 1 <= limits['captureFiles'], 'Capture exceeds its file bound')
    need(sum(row['bytes'] for row in manifest) + len(body) <= limits['captureBytes'], 'Capture exceeds its byte bound')
    with open(out / 'manifest.json', 'xb') as handle:
        handle.write(body)
    out.rename(final)
    return 0


def verify_capture(arguments):
    """Offline re-check of a downloaded capture: every member against the manifest, then the receipt's shape."""
    profile, profile_sha = load_profile(arguments.profile)
    out = Path(arguments.capture).resolve()
    manifest = json.loads((out / 'manifest.json').read_text())['files']
    actual = [row for row in catalog(out, profile['limits']['captureFiles']) if row['path'] != 'manifest.json']
    need(actual == manifest, 'Capture members differ from the manifest')
    receipt = json.loads((out / 'receipt.json').read_text())
    need(receipt['profileSha256'] == profile_sha, 'Capture was made with another profile')
    run_record = receipt.get('run') or {}
    phases = {row['name']: row for row in run_record.get('phases', [])}
    expected_names = [row['name'] for row in profile['phases']]
    if run_record.get('complete'):
        need(list(phases) == expected_names, 'Capture does not account for every phase')
    else:
        need(list(phases) == expected_names[:len(phases)], 'An interrupted run recorded phases out of order')
    documents = (receipt.get('generatedDocuments') or {}).get('documents') or []
    recomputed = []
    for row in documents:
        path = out / 'generated' / row['path']
        need(path.is_file() and file_identity(path) == {k: row[k] for k in ('bytes', 'sha256')}, 'Generated document differs: ' + row['path'])
        expected = profile['generatedDocuments']
        if row['project'] in expected['projects'] and row['fileName'] == expected['fileName']:
            matches = file_identity(path) == {'bytes': expected['projectedBytes'], 'sha256': expected['projectedSha256']}
            need(row.get('matchesProjection') is matches, 'Generated document match claim differs from its bytes: ' + row['path'])
            if matches:
                recomputed.append(row['project'])
    if receipt.get('generatedDocuments') is not None:
        need(sorted(set(recomputed)) == receipt['generatedDocuments']['matchedProjects'], 'Matched projects differ from the retained documents')
    for name, row in phases.items():
        if row['ran']:
            log = out / 'logs' / (name + '.log')
            need(log.is_file() and file_identity(log) == {k: row['log'][k] for k in ('bytes', 'sha256')}, 'Phase log differs: ' + name)
            if 'outputsAfter' in row:
                snapshot = out / row['outputsAfter']['file']
                need(snapshot.is_file() and file_identity(snapshot) == {k: row['outputsAfter'][k] for k in ('bytes', 'sha256')},
                     'Phase output snapshot differs: ' + name)
    summary = {
        'phases': {name: {k: row.get(k) for k in ('ran', 'reason', 'exitCode', 'timedOut', 'stoppedAtWindowEnd', 'windowEndStopUnconfirmed',
                                                  'elapsedSeconds', 'lingeringCount', 'ownedCleanupComplete', 'observed')}
                   for name, row in phases.items()},
        'originalCommandExhausted': run_record.get('originalCommandExhausted'),
        'runComplete': run_record.get('complete') is True,
        'requiredEvidenceMissing': run_record.get('requiredEvidenceMissing'),
        'testsParsed': {name: value.get('parsed') for name, value in receipt.get('tests', {}).items()},
        'generatedDocumentsMatched': (receipt.get('generatedDocuments') or {}).get('matchedProjects'),
        'captureErrors': [row['section'] for row in receipt.get('errors', [])],
        'packageComparison': None if not receipt.get('packageComparison') else {
            k: receipt['packageComparison'][k] for k in ('wholeFileEqual', 'substantiveMembers', 'substantiveIdentical',
                                                         'substantiveAllIdentical')},
        'members': len(manifest),
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


# ------------------------------------------------------------ cleanup

def redirected(info):
    """A symbolic link or any Windows reparse point, such as a junction: removal through it reaches another tree."""
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def owned_root(path):
    """The root's own entry, read without following it; None when it is absent.

    A link or junction in place of the root is refused rather than followed, and
    so is anything other than a directory."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    need(not redirected(info), 'Cleanup root is a link or junction; its target is not removed: ' + path)
    need(stat.S_ISDIR(info.st_mode), 'Cleanup root is not a directory: ' + path)
    return info


def remove_tree(path, seconds=240):
    def writable(function, target, _):
        # A member that is a link or junction is removed as an entry, never followed or made writable
        # through. Python 3.12 on Windows reports a junction inside the tree here instead of removing it;
        # removing a junction with rmdir removes the junction only.
        info = os.lstat(target)
        if redirected(info):
            (os.rmdir if stat.S_ISDIR(info.st_mode) else os.unlink)(target)
            return
        os.chmod(target, stat.S_IWRITE)
        function(target)
    # Lexically absolute: the entry checked and removed is the one named, never its target.
    path = os.path.abspath(path)
    deadline = time.monotonic() + seconds
    # The root is checked before every attempt, so one replaced between attempts is refused too.
    while owned_root(path) is not None:
        need(time.monotonic() < deadline, 'Cleanup did not finish in time: ' + path)
        try:
            shutil.rmtree(path, onerror=writable)
        except OSError:
            time.sleep(1)
    return True


def cleanup(arguments):
    removed, refused = {}, {}
    for label, path in (('work', arguments.work), ('source', arguments.source)):
        if not path:
            removed[label] = None
            continue
        try:
            removed[label] = remove_tree(path)
        except Refused as error:
            removed[label] = False
            refused[label] = str(error)
    print(json.dumps({'removed': removed, 'refused': refused}, sort_keys=True))
    return 2 if refused else 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('prepare', 'run'):
        command = commands.add_parser(name)
        command.add_argument('--operator-trust-execution', action='store_true')
    for name in ('prepare', 'run', 'capture'):
        command = commands.choices[name] if name in commands.choices else commands.add_parser(name)
        command.add_argument('--profile', required=True)
        command.add_argument('--source', required=True)
        command.add_argument('--work', required=True)
    commands.choices['capture'].add_argument('--out', required=True)
    clean = commands.add_parser('cleanup')
    clean.add_argument('--work', required=True)
    clean.add_argument('--source')
    check = commands.add_parser('verify-capture')
    check.add_argument('--profile', required=True)
    check.add_argument('--capture', required=True)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command in ('prepare', 'run'):
            need(arguments.operator_trust_execution, arguments.command + ' executes the SDK and project code and needs '
                 '--operator-trust-execution; project data and tool arguments cannot grant it')
            need(sys.platform == 'win32', arguments.command + ' runs only on the selected Windows runner')
        return {'prepare': prepare, 'run': run, 'capture': capture, 'cleanup': cleanup,
                'verify-capture': verify_capture}[arguments.command](arguments)
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
