"""Derive the public A10 record of a Fantomas default-pipeline carrier run from its retained evidence.

Subcommands:

* ``derive`` reads a downloaded capture, the GitHub job metadata, the
  published nupkg and a checkout of the FCS source commit, and prints the
  ``derived`` value. The capture's own summaries are claims; this script
  recomputes them:
  - each retained member against the capture manifest, through the carrier's
    own ``verify-capture``;
  - the Fun.Build stages and the test summaries, from the phase logs;
  - the package comparison, against the pinned published package;
  - the vendored ``.deps`` files, by replaying Fantomas's ``updateFileRaw``
    on the upstream blobs;
  - the window and step durations, from the job's clock.

  Nothing from the capture is executed. The only program run is ``git``,
  which reads the FCS source checkout as data.
* ``check-record`` is data-only. It checks the committed record's internal
  consistency and, with ``--repository``, binds it to the carrier at the run's
  head. It runs in ordinary validation.
"""
import argparse
import calendar
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time

PROFILE_PATH = '.github/fantomas-producer/profile.json'
CONTROLLER_DIR = '.github/fantomas-producer'
CONTROLLER_FILES = ('controller.py', 'winjob.py', 'profile.json', 'test_controller.py')
WORKFLOW_PATH = '.github/workflows/fantomas-default-pipeline.yml'
RETAINED_LICENSE = 'docs/measurements/artifact-identities-2026-10-21/fantomas-LICENSE.txt'
FCS_COMMIT = '5e9647f158fe282462aba57ed83ada910a91b90e'
FCS_TREE = 'bfbc86020ff2a277c0d5912d6c4c6db6d563a28b'
INIT_STAGES = ['Download FCS files']
PHASES = ['init', 'default-pipeline', 'separate-pack', 'package-signatures']
PUBLISHED_FILE = 'fantomas.8.0.7.nupkg'
# build.fsx pipeline "Build" at 13099e46, in order.
DEFAULT_STAGES = ['RestoreTools', 'Clean', 'CheckFormat', 'BuildDebug', 'CheckScripts', 'Build', 'CheckDocScripts',
                  'UnitTests', 'Pack', 'Docs']
ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')
STAGE_FINISHED = re.compile(r'^── STAGE #(\d+) (.+?) finished\. (\d+)ms\.')
PIPELINE_FINISHED = re.compile(r'^PIPELINE (\S+) is finished in (\d+) ms\s*$')
CREATED_PACKAGE = re.compile(r"Successfully created package '.*[\\/]([^\\/']+\.nupkg)'\.")
VERIFYING = re.compile(r'^Verifying (\S+)\s*$')
SIGNATURE_TYPE = re.compile(r'^Signature type: (\w+)\s*$')
VERIFIED = re.compile(r"^Successfully verified package '([^']+)'\.\s*$")
STEPS = {
    'controls': 'Run the first-party controls, including the Windows job ownership controls',
    'prepare': 'Verify the checkout and install the selected publisher SDK as the only resolvable SDK',
    'run': 'Run the original Init and default pipeline inside the declared window',
    'capture': 'Capture outcomes, generated documents, outputs and inputs',
    'cleanup': 'Remove the work directory and the Fantomas checkout',
}
CLASSIFICATIONS = ('source-built', 'measured-exhaustion', 'defect')
CLAIMS = {
    'publisherReleaseRunObserved': False,
    'historicalByteEqualityClaimed': False,
    'authorSignatureOfFantomasClaimed': False,
    'runnerImageRuntimesPinned': False,
    'a10Closed': False,
    'gateAComplete': False,
}


class Refusal(ValueError):
    pass


def need(value, message):
    if not value:
        raise Refusal(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def epoch(text):
    return calendar.timegm(time.strptime(text, '%Y-%m-%dT%H:%M:%SZ'))


TRUSTED_ROOT = Path(__file__).resolve().parents[2]


def load_controller(repository=TRUSTED_ROOT):
    """The carrier's verifier, from the tree that holds this script; a checked repository is only ever read as data."""
    spec = importlib.util.spec_from_file_location('fantomas_carrier', Path(repository) / CONTROLLER_DIR / 'controller.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------ pure readers

def plain(text):
    return ANSI.sub('', text)


def pipeline_stages(text, pipeline):
    """Finished stages and the pipeline's own finish line; a missing finish line is not a completion."""
    stages, finished = [], None
    for line in plain(text).splitlines():
        found = STAGE_FINISHED.match(line)
        if found:
            stages.append({'index': int(found.group(1)), 'name': found.group(2), 'milliseconds': int(found.group(3))})
            continue
        found = PIPELINE_FINISHED.match(line)
        if found:
            need(found.group(1) == pipeline and finished is None, 'Unexpected or repeated pipeline finish line')
            finished = int(found.group(2))
    return {'stages': stages, 'pipelineFinishedMilliseconds': finished}


def created_packages(text):
    return sorted({found.group(1) for found in CREATED_PACKAGE.finditer(plain(text))})


def signature_results(text):
    """Per package: the signature types nuget verify reported and whether it said it verified the package."""
    rows, current = {}, None
    for line in plain(text).splitlines():
        found = VERIFYING.match(line)
        if found:
            current = found.group(1)
            rows[current] = {'signatureTypes': [], 'verified': False}
            continue
        found = SIGNATURE_TYPE.match(line)
        if found and current:
            rows[current]['signatureTypes'].append(found.group(1))
            continue
        found = VERIFIED.match(line)
        if found:
            need(found.group(1) in rows, 'Verification reported for a package that was not being verified')
            rows[found.group(1)]['verified'] = True
    return rows


def update_file_raw(raw):
    """Fantomas build.fsx updateFileRaw at 13099e46: ReadAllLines, per-line rewrite, WriteAllLines on Windows."""
    lines = re.split(r'\r\n|\n|\r', raw.decode('utf-8-sig'))
    if lines and lines[-1] == '':
        lines.pop()
    out = []
    for line in lines:
        if line.startswith('namespace FSharp.Build'):
            line = line.replace('namespace FSharp.Build', 'namespace Fantomas.FCS.Build')
        elif 'FSharp.Compiler' in line:
            line = line.replace('FSharp.Compiler', 'Fantomas.FCS')
        elif '[<TailCall>]' in line:
            line = line.replace('[<TailCall>]', '[<Microsoft.FSharp.Core.TailCall>]')
        out.append(line + '\r\n')
    return ''.join(out).encode('utf-8')


def test_totals(tests):
    """Totals from per-assembly summaries, or from the terminal logger's run summary when that is all there is."""
    if tests['assemblies']:
        totals = {key: sum(row[key] for row in tests['assemblies']) for key in ('passed', 'failed', 'skipped')}
        for row in tests['summaries']:
            need({'passed': row['succeeded'], 'failed': row['failed'], 'skipped': row['skipped']} == totals,
                 'Terminal-logger summary disagrees with the assembly summaries')
        return {'format': 'assemblies', **totals}
    if tests['summaries']:
        return {'format': 'terminal-logger', 'passed': sum(row['succeeded'] for row in tests['summaries']),
                'failed': sum(row['failed'] for row in tests['summaries']), 'skipped': sum(row['skipped'] for row in tests['summaries'])}
    return {'format': None, 'passed': None, 'failed': None, 'skipped': None}


CLOCK_SLACK_SECONDS = 5


def build_evidence_retained(derived_like):
    """What a source-build facet needs retained beyond exit codes: outputs, the package, tests and a clean capture."""
    packages = derived_like['packages']
    return (derived_like['capture']['captureErrors'] == [] and derived_like['capture'].get('requiredEvidenceMissing') == []
            and derived_like['compileOutputs'] > 0
            and derived_like['tests']['format'] is not None and packages['comparison'] is not None
            and any(row['file'] == PUBLISHED_FILE for row in packages['created']))


def required_steps(steps):
    """The named run step supplies the clock. A duplicate leaves its identity ambiguous."""
    result = {}
    for key, name in STEPS.items():
        matches = [row for row in steps if row['step'] == name]
        need(len(matches) == 1, 'Job lacks a unique step: ' + name)
        result[key] = matches[0]
    return result


def original_seconds(phases):
    return round(sum(row['elapsedSeconds'] or 0 for row in phases if row['kind'] == 'original'), 3)


def check_clocks(job, window, phases, steps):
    run_seconds = steps['run']['seconds']
    need(window['runStepSeconds'] == run_seconds, 'Window duration disagrees with the retained run step')
    need(job['seconds'] == epoch(job['completedAt']) - epoch(job['startedAt'])
         and all(type(row['seconds']) is int and row['seconds'] >= 0 for row in job['steps'])
         and sum(row['seconds'] for row in job['steps']) <= job['seconds'], 'Step or job duration disagrees with the job clock')
    durations = [row['elapsedSeconds'] for row in phases if row['elapsedSeconds'] is not None]
    need(all(type(value) in (int, float) and value >= 0 for value in durations)
         and sum(durations) <= run_seconds + CLOCK_SLACK_SECONDS, 'Phase durations exceed the retained run step')
    need(window['originalCommandSeconds'] == original_seconds(phases), 'Original command duration disagrees with the phases')


def classify(derived):
    job, window, phases = derived['job'], derived['window'], derived['phases']
    steps = required_steps(job['steps'])
    check_clocks(job, window, phases, steps)
    run_seconds = steps['run']['seconds']
    originals = [row for row in phases if row['kind'] == 'original']
    stops = [row for row in originals if row['stoppedAtWindowEnd'] is True]
    need(window['originalCommandExhausted'] is bool(stops), 'Exhaustion claim disagrees with the original phases')
    if (derived['runComplete'] is not True or [row['name'] for row in phases] != PHASES
            or [row['kind'] for row in phases] != ['original', 'original', 'separate-facet', 'observation']
            or derived['capture'].get('requiredEvidenceMissing') != []
            or job['conclusion'] != 'success' or any(row['conclusion'] != 'success' for row in steps.values())
            or job['seconds'] > window['jobBudgetMinutes'] * 60 or run_seconds > window['runStepLimitSeconds']):
        return 'defect'

    ran = [row for row in phases if row['ran'] is True]
    if any(row['observed'] is not True or row['ownedCleanupComplete'] is not True or type(row['exitCode']) is not int
           or row['elapsedSeconds'] is None for row in ran):
        return 'defect'
    if stops:
        stop = stops[0]
        index = phases.index(stop)
        if (len(stops) == 1 and stop['ran'] is True and stop['timedOut'] is True
                and all(row['ran'] is True and row['exitCode'] == 0 and row['timedOut'] is False for row in phases[:index])
                and all(row['ran'] is False and row['reason'] == 'window-exhausted' for row in phases[index + 1:])
                and 'phaseSnapshots' not in derived['capture']['captureErrors']
                and run_seconds + CLOCK_SLACK_SECONDS >= window['seconds']):
            return 'measured-exhaustion'
        return 'defect'

    pack, signatures = phases[2:]
    if (derived['buildEvidenceRetained'] and window['originalCommandSeconds'] <= window['seconds'] + CLOCK_SLACK_SECONDS
            and all(row['ran'] is True and row['exitCode'] == 0 and row['timedOut'] is False for row in originals)
            and (pack['ran'] is True or (pack['ran'] is False and pack['reason'] == 'default-pipeline-produced-the-package'))
            and signatures['ran'] is True):
        return 'source-built'
    return 'defect'


# ------------------------------------------------------------ derivation

def derive_job(jobs, run, attempt, head, profile):
    rows = [row for row in jobs['jobs'] if row['run_id'] == run and row['run_attempt'] == attempt]
    need(len(rows) == 1, 'Exactly one job expected for the run attempt')
    job = rows[0]
    need(job['head_sha'] == head and job['status'] == 'completed', 'Job is not the completed run at the head')
    need(job['labels'] == [profile['runner']], 'Job ran on another runner label')
    steps = []
    previous_end = epoch(job['started_at'])
    job_end = epoch(job['completed_at'])
    for step in job['steps']:
        start, end = epoch(step['started_at']), epoch(step['completed_at'])
        need(previous_end <= start <= end <= job_end, 'Step timestamps disagree with the job clock: ' + step['name'])
        previous_end = end
        steps.append({'step': step['name'], 'conclusion': step['conclusion'],
                      'seconds': end - start})
    named = required_steps(steps)
    budget = profile['budget']
    limits = {'controls': budget['preparationStepMinutes']['controls'], 'prepare': budget['preparationStepMinutes']['prepare'],
              'run': budget['runStepMinutes'], 'capture': budget['finalizationStepMinutes']['capture'],
              'cleanup': budget['finalizationStepMinutes']['cleanup']}
    for key, name in STEPS.items():
        need(named[key]['seconds'] <= limits[key] * 60, 'Step exceeded its declared minutes: ' + name)
    return {'id': job['id'], 'run': job['run_id'], 'attempt': job['run_attempt'], 'head': job['head_sha'], 'runner': job['runner_name'], 'label': job['labels'][0], 'conclusion': job['conclusion'],
            'startedAt': job['started_at'], 'completedAt': job['completed_at'],
            'seconds': epoch(job['completed_at']) - epoch(job['started_at']), 'steps': steps}


def derive(arguments):
    repository = Path(arguments.repository).resolve()
    controller = load_controller()
    profile_raw = (repository / PROFILE_PATH).read_bytes()
    profile = json.loads(profile_raw)
    capture = Path(arguments.artifact).resolve(strict=True)
    summary_stream = io.StringIO()
    with contextlib.redirect_stdout(summary_stream):
        controller.verify_capture(type('A', (), {'profile': str(repository / PROFILE_PATH), 'capture': str(capture)}))
    verified = json.loads(summary_stream.getvalue())
    receipt = json.loads((capture / 'receipt.json').read_text(encoding='utf-8'))
    need(receipt['profileSha256'] == sha256(profile_raw), 'Capture was made with another profile')
    for name in CONTROLLER_FILES:
        body = (repository / CONTROLLER_DIR / name).read_bytes()
        need(receipt['controller'][name] == {'bytes': len(body), 'sha256': sha256(body)}, 'Run used another controller file: ' + name)
    host = receipt['host']
    need(str(host['GITHUB_RUN_ID']) == str(arguments.run) and str(host['GITHUB_RUN_ATTEMPT']) == str(arguments.attempt)
         and host['GITHUB_SHA'] == arguments.head, 'Capture belongs to another run')
    job = derive_job(json.loads(Path(arguments.jobs).read_text()), arguments.run, arguments.attempt, arguments.head, profile)
    run_step = next(row for row in job['steps'] if row['step'] == STEPS['run'])
    # An interrupted run step leaves an ordered prefix of phases, or no run record at all; both are recorded, as defects.
    run_record = receipt.get('run') or {'phases': [], 'complete': False, 'originalCommandExhausted': False,
                                         'requiredEvidenceMissing': None, 'windowSeconds': None}
    run_complete = run_record.get('complete') is True and run_record.get('phasesAccountedFor') is True
    window = controller.budget_plan(profile)['originalWindowSeconds']
    need(run_record['windowSeconds'] in (window, None), 'Run used another window')

    phases = []
    logs = {}
    for row in run_record['phases']:
        phase = {k: row.get(k) for k in ('name', 'kind', 'ran', 'reason', 'exitCode', 'timedOut', 'stoppedAtWindowEnd',
                                         'elapsedSeconds', 'lingeringCount', 'lingeringAtExit', 'ownedCleanupComplete', 'observed')}
        if row['ran']:
            # verify-capture checked logs/<phase>.log; read that file and no other.
            need(row['log']['file'] == row['name'] + '.log', 'Phase log is not at its verified path: ' + row['name'])
            if row.get('stoppedAtWindowEnd') is True:
                # The carrier gives each command the time left after earlier commands and their cleanup.
                timeout = row.get('timeoutSeconds')
                elapsed = row.get('elapsedSeconds')
                need(type(timeout) in (int, float) and 0 <= timeout <= window and type(elapsed) in (int, float)
                     and elapsed + CLOCK_SLACK_SECONDS >= timeout, 'Stopped phase did not reach its allotted timeout')
            if row['kind'] != 'observation' and row.get('observed') is True:
                need((row.get('outputsAfter') or {}).get('file') == 'snapshots/' + row['name'] + '.json',
                     'Observed phase lacks its verified output snapshot: ' + row['name'])
            logs[row['name']] = (capture / 'logs' / (row['name'] + '.log')).read_text(encoding='utf-8', errors='replace')
        phases.append(phase)
    names = [row['name'] for row in phases]
    need(names == PHASES if run_complete else names == PHASES[:len(names)], 'Run phases differ from the carrier phases')
    absent = {'ran': False, 'exitCode': None}
    by_name = {name: absent for name in PHASES}
    by_name.update({row['name']: row for row in phases})
    init_stages = pipeline_stages(logs.get('init', ''), 'Init')
    init_completed = [row['name'] for row in init_stages['stages']] == INIT_STAGES and init_stages['pipelineFinishedMilliseconds'] is not None
    if by_name['init']['ran']:
        need(init_completed == (by_name['init']['exitCode'] == 0), 'Init exit code and stage log disagree')
    default_stages = pipeline_stages(logs.get('default-pipeline', ''), 'Build')
    completed_stages = [row['name'] for row in default_stages['stages']]
    pipeline_completed = completed_stages == DEFAULT_STAGES and default_stages['pipelineFinishedMilliseconds'] is not None
    if by_name['default-pipeline']['ran']:
        need(pipeline_completed == (by_name['default-pipeline']['exitCode'] == 0), 'Exit code and stage log disagree')
    tests = controller.test_outcomes(logs.get('default-pipeline', ''))
    if 'UnitTests' in completed_stages:
        need(tests['parsed'], 'UnitTests finished but its test summaries were not found')
    totals = test_totals(tests)
    created = {name: created_packages(logs.get(name, '')) for name in ('default-pipeline', 'separate-pack')}
    built_rows = receipt.get('builtPackages') or []
    captured = sorted(path.name for path in (capture / 'packages').iterdir()) if (capture / 'packages').is_dir() else []
    # A fallback Pack can rewrite a companion package the default Pack already reported; the retained copy is the last one.
    need(sorted(set(created['default-pipeline']) | set(created['separate-pack'])) == captured == sorted(row['file'] for row in built_rows),
         'Packaged files differ from those the Pack stages reported')
    for row in built_rows:
        need(controller.file_identity(capture / 'packages' / row['file']) == {k: row[k] for k in ('bytes', 'sha256')},
             'Built package differs from the receipt: ' + row['file'])

    pin = profile['publishedPackage']
    comparison = None
    if pin['file'] in captured:
        published = Path(arguments.published)
        need(controller.file_identity(published) == {'bytes': pin['bytes'], 'sha256': pin['sha256']}, 'Published package differs from its pin')
        comparison = controller.compare_packages(capture / 'packages' / pin['file'], published)
        need({k: comparison[k] for k in ('wholeFileEqual', 'substantiveMembers', 'substantiveIdentical', 'substantiveAllIdentical')}
             == verified['packageComparison'], 'Package comparison differs from the capture')

    signatures = signature_results(logs.get('package-signatures', ''))

    manifest = json.loads((capture / 'manifest.json').read_text())['files']
    prefix = 'init-downloads/'
    members = sorted(row['path'][len(prefix):] for row in manifest if row['path'].startswith(prefix))
    rows = receipt.get('initDownloads') or []
    paths = sorted(row['path'] for row in rows)
    need(paths == members and len(set(paths)) == len(paths), 'Init download rows do not match the captured files one to one')
    replayed = mismatched = 0
    if rows:
        source = arguments.fcs_source
        tree = subprocess.run(['git', '-C', source, 'rev-parse', FCS_COMMIT + '^{tree}'], capture_output=True, timeout=120)
        need(tree.returncode == 0 and tree.stdout.decode().strip() == FCS_TREE, 'FCS source checkout is not the pinned tree')
    for row in rows:
        head, relative = row['path'].split('/', 1)
        need(head == FCS_COMMIT, 'Init download outside the FCS commit directory')
        got = (capture / 'init-downloads' / row['path']).read_bytes()
        need(sha256(got) == row['sha256'], 'Init download differs from the receipt')
        blob = subprocess.run(['git', '-C', arguments.fcs_source, 'show', FCS_COMMIT + ':' + relative], capture_output=True, timeout=300)
        need(blob.returncode == 0, 'Upstream blob missing: ' + relative)
        if update_file_raw(blob.stdout) == got:
            replayed += 1
        else:
            mismatched += 1

    license_row = [row for row in receipt['notices'] if row.get('path') == 'LICENSE.md']
    retained = (repository / RETAINED_LICENSE).read_bytes()
    crlf = retained.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    prepared = receipt['prepare']
    sdk = profile['sdk']
    need(prepared['sdk']['sha256'] == sdk['sha256'] and prepared['sdk']['listedSdks'] == [sdk['version']]
         and prepared['sdk']['resolvedInSource'] == sdk['version'], 'Run used another SDK')
    need(prepared['checkout']['commit'] == profile['fantomas']['commit'] and prepared['checkout']['tree'] == profile['fantomas']['tree'],
         'Run built another Fantomas commit')
    core_members = [row for row in comparison['members'] if row['member'].endswith('/FSharp.Core.dll')] if comparison else []
    run_step_limit = profile['budget']['runStepMinutes'] * 60
    budget_minutes = profile['budget']['jobTimeoutMinutes']
    expected = profile['generatedDocuments']
    document_rows = [{k: row[k] for k in ('path', 'project', 'bytes', 'sha256')} | {'matchesProjection': row.get('matchesProjection')}
                     for row in (receipt.get('generatedDocuments') or {}).get('documents', []) if row['project'] in expected['projects']]
    derived = {
        'classification': None,
        'job': job,
        'window': {'seconds': window, 'runStepSeconds': run_step['seconds'], 'runStepLimitSeconds': run_step_limit,
                   'jobBudgetMinutes': budget_minutes,
                   'originalCommandSeconds': original_seconds(phases),
                   'originalCommandExhausted': run_record['originalCommandExhausted']},
        'capture': {'members': verified['members'], 'manifestSha256': sha256((capture / 'manifest.json').read_bytes()),
                    'receiptSha256': sha256((capture / 'receipt.json').read_bytes()), 'captureErrors': verified['captureErrors'],
                    'requiredEvidenceMissing': run_record.get('requiredEvidenceMissing')},
        'host': {k: host[k] for k in ('ImageOS', 'ImageVersion', 'platform', 'python')},
        'sdk': {'version': sdk['version'], 'rid': sdk['rid'], 'sha256': sdk['sha256'], 'listedSdks': prepared['sdk']['listedSdks'],
                'listedRuntimes': prepared['listedRuntimes'], 'admittedImageDirectories': len(prepared['imageRuntimes'])},
        'checkout': {k: prepared['checkout'][k] for k in ('commit', 'tree', 'trackedFiles', 'clean', 'coreAutocrlf')},
        'runComplete': run_complete,
        'phases': phases,
        'initStages': {**init_stages, 'completed': init_completed},
        'defaultPipeline': {'stages': default_stages['stages'], 'pipelineFinishedMilliseconds': default_stages['pipelineFinishedMilliseconds'],
                            'allStagesCompleted': pipeline_completed},
        'tests': {'assemblies': tests['assemblies'], 'summaries': tests['summaries'], **totals},
        'packages': {'created': [dict(row) for row in built_rows], 'createdBy': created,
                     'comparison': None if comparison is None else {
                         k: comparison[k] for k in ('builtFile', 'publishedFile', 'wholeFileEqual', 'substantiveMembers',
                                                    'substantiveIdentical', 'substantiveAllIdentical')},
                     'differingMembers': [] if comparison is None else [
                         {'member': row['member'], 'relation': row['relation'], 'volatile': row['volatile'],
                          'built': row['built'], 'published': row['published']}
                         for row in comparison['members'] if row['relation'] != 'identical'],
                     'bundledFSharpCoreIdentical': len(core_members) == 1 and core_members[0]['relation'] == 'identical'},
        'generatedDocuments': {'projection': {k: expected[k] for k in ('fileName', 'projects', 'projectedBytes', 'projectedSha256')},
                               'matchedProjects': fully_matched(document_rows), 'documents': document_rows},
        'initDownloads': {'files': len(rows), 'capturedMembers': len(members), 'fcsCommit': FCS_COMMIT, 'fcsTree': FCS_TREE,
                          'replayedFromUpstream': replayed, 'mismatched': mismatched},
        'signatures': signatures,
        'fsharpCoreRestored': receipt['fsharpCoreRestored'],
        'notices': {'checkoutLicense': license_row[0] if license_row else None,
                    'checkoutLicenseIsRetainedWithCrlf': bool(license_row) and license_row[0]['sha256'] == sha256(crlf)},
        'nugetInputs': len(receipt.get('nugetInputs') or []),
        'compileOutputs': len(receipt.get('compileOutputs') or []),
    }
    derived['buildEvidenceRetained'] = build_evidence_retained(derived)
    derived['classification'] = classify(derived)
    return derived


# ------------------------------------------------------------ data-only checks

def fully_matched(rows):
    """Projects every one of whose documents matches the projection."""
    projects = sorted({row['project'] for row in rows})
    return [name for name in projects if all(row['matchesProjection'] is True for row in rows if row['project'] == name)]


def check_record(record):
    need(record.get('schemaVersion') == 1 and record.get('workPackage') == 'A10', 'Unexpected record')
    need(record.get('claims') == CLAIMS, 'Record claims differ from the fixed non-claims')
    derived = record['derived']
    need(derived['classification'] in CLASSIFICATIONS, 'Unknown classification')
    job = derived['job']
    need(job['id'] == record['job'] and record['terminalState'] == 'completed' and record['conclusion'] == job['conclusion'],
         'Record run fields disagree with the derived job')
    need(re.fullmatch(r'[0-9a-f]{40}', record.get('head') or '') is not None, 'Recorded head is not a commit id')
    need((job['run'], job['attempt'], job['head']) == (record['run'], record['attempt'], record['head'])
         and record['url'].endswith('/actions/runs/%d' % record['run'])
         and record['artifact']['name'].endswith('-%d-%d' % (record['run'], record['attempt'])), 'Record run identity disagrees with its evidence')
    phases = derived['phases']
    names = [row['name'] for row in phases]
    need(names == PHASES if derived['runComplete'] else names == PHASES[:len(names)], 'Record phases differ from the carrier phases')
    need(derived['buildEvidenceRetained'] == build_evidence_retained(derived), 'Retained-evidence claim differs from its fields')
    expected = classify(derived)
    need(derived['classification'] == expected, 'Classification disagrees with the derived outcomes')
    by_name = {name: {'ran': False, 'exitCode': None} for name in PHASES}
    by_name.update({row['name']: row for row in phases})
    init = derived['initStages']
    need(init['completed'] == ([row['name'] for row in init['stages']] == INIT_STAGES and init['pipelineFinishedMilliseconds'] is not None),
         'Init completion claim differs from its stages')
    if by_name['init']['ran']:
        need(init['completed'] == (by_name['init']['exitCode'] == 0), 'Init completion disagrees with its exit code')
    pipeline = derived['defaultPipeline']
    need(pipeline['allStagesCompleted'] == ([row['name'] for row in pipeline['stages']] == DEFAULT_STAGES
                                            and pipeline['pipelineFinishedMilliseconds'] is not None),
         'Stage completion claim differs from the stages')
    if by_name['default-pipeline']['ran']:
        need(pipeline['allStagesCompleted'] == (by_name['default-pipeline']['exitCode'] == 0), 'Stage completion disagrees with the exit code')
    tests = derived['tests']
    for row in tests['assemblies']:
        need(row['passed'] + row['failed'] + row['skipped'] == row['total'], 'Test assembly does not add up')
    recomputed = test_totals({'assemblies': tests['assemblies'], 'summaries': tests['summaries']})
    need({k: tests[k] for k in recomputed} == recomputed, 'Test totals differ from their summaries')
    if 'UnitTests' in [row['name'] for row in pipeline['stages']]:
        need(recomputed['format'] is not None, 'UnitTests finished without test summaries')
    packages = derived['packages']
    created_files = sorted(row['file'] for row in packages['created'])
    attributed = packages['createdBy']
    need(sorted(set(attributed['default-pipeline']) | set(attributed['separate-pack'])) == created_files,
         'Package attribution differs from the retained packages')
    for name, files in attributed.items():
        need(not files or by_name[name]['ran'], 'Packages attributed to a phase that did not run: ' + name)
    comparison = packages['comparison']
    need((comparison is not None) == (PUBLISHED_FILE in created_files), 'Package comparison presence differs from the retained packages')
    if comparison is not None:
        built = [row for row in packages['created'] if row['file'] == PUBLISHED_FILE][0]
        need(comparison['builtFile'] == {'bytes': built['bytes'], 'sha256': built['sha256']}, 'Compared package is not the retained one')
        need(comparison['substantiveAllIdentical'] == (comparison['substantiveIdentical'] == comparison['substantiveMembers']),
             'Package comparison flags disagree')
        need(comparison['wholeFileEqual'] == (comparison['builtFile'] == comparison['publishedFile']), 'Whole-file equality claim disagrees')
        substantive_differences = [row for row in derived['packages']['differingMembers'] if not row['volatile']]
        need(len(substantive_differences) == comparison['substantiveMembers'] - comparison['substantiveIdentical'],
             'Differing members disagree with the comparison counts')
    documents = derived['generatedDocuments']
    projection = documents['projection']
    for row in documents['documents']:
        matches = (row['path'].endswith('/' + projection['fileName']) and row['bytes'] == projection['projectedBytes']
                   and row['sha256'] == projection['projectedSha256'])
        need(row['matchesProjection'] is matches, 'Document match claim differs from its identity: ' + row['path'])
    need(fully_matched(documents['documents']) == documents['matchedProjects'], 'Matched projects differ from the document rows')
    deps = derived['initDownloads']
    need(deps['fcsCommit'] == FCS_COMMIT and deps['fcsTree'] == FCS_TREE, 'Init downloads were replayed against another FCS source')
    need(deps['replayedFromUpstream'] + deps['mismatched'] == deps['files'] == deps['capturedMembers'],
         'Init download replay does not account for every captured file')
    notices = derived['notices']
    need(notices['checkoutLicense'] is not None or notices['checkoutLicenseIsRetainedWithCrlf'] is False,
         'Notice equality claim without a checkout license')
    return {'classification': derived['classification'], 'jobSeconds': job['seconds'], 'testsPassed': tests['passed'],
            'testsFailed': tests['failed'], 'allStagesCompleted': pipeline['allStagesCompleted'],
            'generatedDocumentsMatched': documents['matchedProjects'],
            'initDownloadsReplayed': deps['replayedFromUpstream'], 'a10Closed': False}


def git_blob(repository, head, path):
    result = subprocess.run(['git', '-C', str(repository), 'cat-file', 'blob', head + ':' + path], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    need(result.returncode == 0, 'Recorded head lacks ' + path)
    return result.stdout


def cross_check(record, repository):
    """Bind the record to the carrier as committed at the run's head, and to the retained license.

    A shallow clone without the head cannot bind the carrier; that is reported as not bound, never as bound.
    """
    repository = Path(repository)
    head = record['head']
    need(re.fullmatch(r'[0-9a-f]{40}', head or '') is not None, 'Recorded head is not a commit id')
    present = subprocess.run(['git', '-C', str(repository), 'cat-file', '-e', head + '^{commit}'], stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=60)
    retained = (repository / RETAINED_LICENSE).read_bytes()
    crlf = retained.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
    notices = record['derived']['notices']
    license_row = notices['checkoutLicense']
    need(notices['checkoutLicenseIsRetainedWithCrlf'] == (license_row is not None and license_row['sha256'] == sha256(crlf)
                                                          and license_row['bytes'] == len(crlf)),
         'Checkout license claim differs from the retained license')
    if present.returncode != 0:
        return {'carrierBound': False, 'reason': 'head-not-in-clone'}
    for name in CONTROLLER_FILES:
        body = git_blob(repository, head, CONTROLLER_DIR + '/' + name)
        need(record['carrier'][name] == {'bytes': len(body), 'sha256': sha256(body)}, 'Carrier file differs from the recorded head: ' + name)
    profile = json.loads(git_blob(repository, head, PROFILE_PATH))
    derived = record['derived']
    need(derived['sdk']['sha256'] == profile['sdk']['sha256'] and derived['sdk']['version'] == profile['sdk']['version'],
         'Record SDK differs from the carrier profile')
    need(derived['checkout']['commit'] == profile['fantomas']['commit'] and derived['checkout']['tree'] == profile['fantomas']['tree'],
         'Record checkout differs from the carrier profile')
    comparison = derived['packages']['comparison']
    need(comparison is None or comparison['publishedFile'] == {k: profile['publishedPackage'][k] for k in ('bytes', 'sha256')},
         'Record compared another published package')
    budget = profile['budget']
    need(derived['window']['seconds'] == budget['runStepMinutes'] * 60 - budget['runStepTeardownSeconds']
         and derived['window']['runStepLimitSeconds'] == budget['runStepMinutes'] * 60
         and derived['window']['jobBudgetMinutes'] == budget['jobTimeoutMinutes'], 'Record window differs from the carrier budget')
    core = derived['fsharpCoreRestored']
    selected = {k: profile['fsharpCorePackage'][k] for k in ('bytes', 'sha256')}
    need(core is None or (core.get('matchesSelected') is True and {k: core[k] for k in ('bytes', 'sha256')} == selected),
         'Restored FSharp.Core differs from the selected package')
    projection = derived['generatedDocuments']['projection']
    need(projection == {k: profile['generatedDocuments'][k] for k in ('fileName', 'projects', 'projectedBytes', 'projectedSha256')},
         'Record projection differs from the carrier profile')
    return {'carrierBound': True}


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    derive_parser = commands.add_parser('derive')
    for name in ('artifact', 'jobs', 'published', 'fcs-source', 'repository', 'head'):
        derive_parser.add_argument('--' + name, required=True)
    derive_parser.add_argument('--run', type=int, required=True)
    derive_parser.add_argument('--attempt', type=int, required=True)
    check = commands.add_parser('check-record')
    check.add_argument('record')
    check.add_argument('--repository')
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == 'derive':
            print(json.dumps(derive(arguments), indent=2, sort_keys=True))
            return 0
        record = json.loads(Path(arguments.record).read_text())
        summary = check_record(record)
        if arguments.repository:
            summary['repositoryCrossCheck'] = cross_check(record, arguments.repository)
        print(json.dumps(summary, sort_keys=True))
        return 0
    except Exception as error:
        # The carrier's own verifier raises its Refused class; both are refusals, anything else is a bug.
        if type(error).__name__ not in ('Refusal', 'Refused'):
            raise
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
