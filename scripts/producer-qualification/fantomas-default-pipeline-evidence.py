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


def load_controller(repository):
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


def classify(job, phases, window_seconds, run_step_seconds, budget_minutes, exhausted):
    originals = [row for row in phases if row['kind'] == 'original']
    if exhausted:
        return 'measured-exhaustion'
    if (job['conclusion'] == 'success' and job['seconds'] <= budget_minutes * 60 and run_step_seconds <= window_seconds
            and originals and all(row['ran'] and row['observed'] and row['exitCode'] == 0 and not row['timedOut'] for row in originals)):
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
    for step in job['steps']:
        steps.append({'step': step['name'], 'conclusion': step['conclusion'],
                      'seconds': epoch(step['completed_at']) - epoch(step['started_at'])})
    by_name = {row['step']: row for row in steps}
    budget = profile['budget']
    limits = {'controls': budget['preparationStepMinutes']['controls'], 'prepare': budget['preparationStepMinutes']['prepare'],
              'run': budget['runStepMinutes'], 'capture': budget['finalizationStepMinutes']['capture'],
              'cleanup': budget['finalizationStepMinutes']['cleanup']}
    for key, name in STEPS.items():
        need(name in by_name, 'Job lacks the step: ' + name)
        need(by_name[name]['seconds'] <= limits[key] * 60, 'Step exceeded its declared minutes: ' + name)
    return {'id': job['id'], 'runner': job['runner_name'], 'label': job['labels'][0], 'conclusion': job['conclusion'],
            'startedAt': job['started_at'], 'completedAt': job['completed_at'],
            'seconds': epoch(job['completed_at']) - epoch(job['started_at']), 'steps': steps}


def derive(arguments):
    repository = Path(arguments.repository).resolve()
    controller = load_controller(repository)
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
    run_record = receipt['run']
    need(run_record['complete'] is True and run_record['phasesAccountedFor'] is True, 'Run record is incomplete')
    window = controller.budget_plan(profile)['originalWindowSeconds']
    need(run_record['windowSeconds'] == window, 'Run used another window')

    phases = []
    logs = {}
    for row in run_record['phases']:
        phase = {k: row.get(k) for k in ('name', 'kind', 'ran', 'reason', 'exitCode', 'timedOut', 'stoppedAtWindowEnd',
                                         'elapsedSeconds', 'lingeringCount', 'lingeringAtExit', 'ownedCleanupComplete', 'observed')}
        if row['ran']:
            text = (capture / 'logs' / row['log']['file']).read_text(encoding='utf-8', errors='replace')
            logs[row['name']] = text
        phases.append(phase)
    by_name = {row['name']: row for row in phases}
    init_stages = pipeline_stages(logs.get('init', ''), 'Init')
    default_stages = pipeline_stages(logs.get('default-pipeline', ''), 'Build')
    need([row['name'] for row in init_stages['stages']] == INIT_STAGES and init_stages['pipelineFinishedMilliseconds'] is not None,
         'Init did not finish its stages')
    completed_stages = [row['name'] for row in default_stages['stages']]
    pipeline_completed = completed_stages == DEFAULT_STAGES and default_stages['pipelineFinishedMilliseconds'] is not None
    need(pipeline_completed == (by_name['default-pipeline']['exitCode'] == 0), 'Exit code and stage log disagree')
    tests = controller.test_outcomes(logs.get('default-pipeline', ''))
    need(tests['parsed'], 'Default pipeline test summaries were not found')
    created = created_packages(logs.get('default-pipeline', ''))
    captured = sorted(path.name for path in (capture / 'packages').iterdir())
    need(created == captured, 'Packaged files differ from those the Pack stage reported')
    for row in receipt['builtPackages']:
        need(controller.file_identity(capture / 'packages' / row['file']) == {k: row[k] for k in ('bytes', 'sha256')},
             'Built package differs from the receipt: ' + row['file'])

    published = Path(arguments.published)
    pin = profile['publishedPackage']
    need(controller.file_identity(published) == {'bytes': pin['bytes'], 'sha256': pin['sha256']}, 'Published package differs from its pin')
    comparison = controller.compare_packages(capture / 'packages' / pin['file'], published)
    need({k: comparison[k] for k in ('wholeFileEqual', 'substantiveMembers', 'substantiveIdentical', 'substantiveAllIdentical')}
         == verified['packageComparison'], 'Package comparison differs from the capture')

    signatures = signature_results(logs.get('package-signatures', ''))

    source = arguments.fcs_source
    tree = subprocess.run(['git', '-C', source, 'rev-parse', FCS_COMMIT + '^{tree}'], capture_output=True, timeout=120)
    need(tree.returncode == 0 and tree.stdout.decode().strip() == FCS_TREE, 'FCS source checkout is not the pinned tree')
    replayed = mismatched = 0
    for row in receipt['initDownloads']:
        head, relative = row['path'].split('/', 1)
        need(head == FCS_COMMIT, 'Init download outside the FCS commit directory')
        got = (capture / 'init-downloads' / row['path']).read_bytes()
        need(sha256(got) == row['sha256'], 'Init download differs from the receipt')
        blob = subprocess.run(['git', '-C', source, 'show', FCS_COMMIT + ':' + relative], capture_output=True, timeout=300)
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
    core_members = [row for row in comparison['members'] if row['member'].endswith('/FSharp.Core.dll')]
    classification = classify(job, phases, window, run_step['seconds'], profile['budget']['jobTimeoutMinutes'],
                              run_record['originalCommandExhausted'])
    return {
        'classification': classification,
        'job': job,
        'window': {'seconds': window, 'runStepSeconds': run_step['seconds'],
                   'originalCommandSeconds': round(sum(row['elapsedSeconds'] or 0 for row in phases if row['kind'] == 'original'), 3),
                   'originalCommandExhausted': run_record['originalCommandExhausted']},
        'capture': {'members': verified['members'], 'manifestSha256': sha256((capture / 'manifest.json').read_bytes()),
                    'receiptSha256': sha256((capture / 'receipt.json').read_bytes()), 'captureErrors': verified['captureErrors'],
                    'requiredEvidenceMissing': run_record['requiredEvidenceMissing']},
        'host': {k: host[k] for k in ('ImageOS', 'ImageVersion', 'platform', 'python')},
        'sdk': {'version': sdk['version'], 'rid': sdk['rid'], 'sha256': sdk['sha256'], 'listedSdks': prepared['sdk']['listedSdks'],
                'listedRuntimes': prepared['listedRuntimes'], 'admittedImageDirectories': len(prepared['imageRuntimes'])},
        'checkout': {k: prepared['checkout'][k] for k in ('commit', 'tree', 'trackedFiles', 'clean', 'coreAutocrlf')},
        'phases': phases,
        'initStages': init_stages,
        'defaultPipeline': {'stages': default_stages['stages'], 'pipelineFinishedMilliseconds': default_stages['pipelineFinishedMilliseconds'],
                            'allStagesCompleted': pipeline_completed},
        'tests': {'assemblies': tests['assemblies'], 'passed': sum(row['passed'] for row in tests['assemblies']),
                  'failed': sum(row['failed'] for row in tests['assemblies']),
                  'skipped': sum(row['skipped'] for row in tests['assemblies'])},
        'packages': {'created': [dict(row) for row in receipt['builtPackages']],
                     'comparison': {k: comparison[k] for k in ('builtFile', 'publishedFile', 'wholeFileEqual', 'substantiveMembers',
                                                               'substantiveIdentical', 'substantiveAllIdentical')},
                     'differingMembers': [{'member': row['member'], 'relation': row['relation'], 'volatile': row['volatile'],
                                           'built': row['built'], 'published': row['published']}
                                          for row in comparison['members'] if row['relation'] != 'identical'],
                     'bundledFSharpCoreIdentical': len(core_members) == 1 and core_members[0]['relation'] == 'identical'},
        'generatedDocuments': {'matchedProjects': verified['generatedDocumentsMatched'],
                               'documents': [{k: row[k] for k in ('path', 'project', 'bytes', 'sha256')} | {'matchesProjection': row.get('matchesProjection')}
                                             for row in receipt['generatedDocuments']['documents']
                                             if row['project'] in profile['generatedDocuments']['projects']]},
        'initDownloads': {'files': len(receipt['initDownloads']), 'fcsCommit': FCS_COMMIT, 'fcsTree': FCS_TREE,
                          'replayedFromUpstream': replayed, 'mismatched': mismatched},
        'signatures': signatures,
        'fsharpCoreRestored': receipt['fsharpCoreRestored'],
        'notices': {'checkoutLicense': license_row[0] if license_row else None,
                    'checkoutLicenseIsRetainedWithCrlf': bool(license_row) and license_row[0]['sha256'] == sha256(crlf)},
        'nugetInputs': len(receipt['nugetInputs']),
        'compileOutputs': len(receipt['compileOutputs']),
    }


# ------------------------------------------------------------ data-only checks

def check_record(record):
    need(record.get('schemaVersion') == 1 and record.get('workPackage') == 'A10', 'Unexpected record')
    need(record.get('claims') == CLAIMS, 'Record claims differ from the fixed non-claims')
    derived = record['derived']
    need(derived['classification'] in CLASSIFICATIONS, 'Unknown classification')
    job = derived['job']
    need(job['id'] == record['job'] and record['terminalState'] == 'completed' and record['conclusion'] == job['conclusion'],
         'Record run fields disagree with the derived job')
    need(job['seconds'] == epoch(job['completedAt']) - epoch(job['startedAt']), 'Job duration disagrees with its clock')
    phases = derived['phases']
    window = derived['window']
    expected = classify(job, phases, window['seconds'], window['runStepSeconds'], 300, window['originalCommandExhausted'])
    need(derived['classification'] == expected, 'Classification disagrees with the derived outcomes')
    pipeline = derived['defaultPipeline']
    need(pipeline['allStagesCompleted'] == ([row['name'] for row in pipeline['stages']] == DEFAULT_STAGES
                                            and pipeline['pipelineFinishedMilliseconds'] is not None),
         'Stage completion claim differs from the stages')
    default = [row for row in phases if row['name'] == 'default-pipeline'][0]
    need(pipeline['allStagesCompleted'] == (default['exitCode'] == 0), 'Stage completion disagrees with the exit code')
    tests = derived['tests']
    for key in ('passed', 'failed', 'skipped'):
        need(tests[key] == sum(row[key] for row in tests['assemblies']), 'Test total differs from its assemblies: ' + key)
    for row in tests['assemblies']:
        need(row['passed'] + row['failed'] + row['skipped'] == row['total'], 'Test assembly does not add up')
    comparison = derived['packages']['comparison']
    need(comparison['substantiveAllIdentical'] == (comparison['substantiveIdentical'] == comparison['substantiveMembers']),
         'Package comparison flags disagree')
    need(not comparison['wholeFileEqual'] or comparison['builtFile'] == comparison['publishedFile'], 'Whole-file equality claim disagrees')
    substantive_differences = [row for row in derived['packages']['differingMembers'] if not row['volatile']]
    need(len(substantive_differences) == comparison['substantiveMembers'] - comparison['substantiveIdentical'],
         'Differing members disagree with the comparison counts')
    deps = derived['initDownloads']
    need(deps['replayedFromUpstream'] + deps['mismatched'] == deps['files'], 'Init download replay does not account for every file')
    notices = derived['notices']
    need(notices['checkoutLicenseIsRetainedWithCrlf'] is (notices['checkoutLicense'] is not None and notices['checkoutLicenseIsRetainedWithCrlf']),
         'Notice equality claim without a checkout license')
    stage_seconds = sum(row['seconds'] for row in job['steps'])
    need(stage_seconds <= job['seconds'] + len(job['steps']), 'Steps take longer than the job')
    return {'classification': derived['classification'], 'jobSeconds': job['seconds'], 'testsPassed': tests['passed'],
            'testsFailed': tests['failed'], 'allStagesCompleted': pipeline['allStagesCompleted'],
            'generatedDocumentsMatched': derived['generatedDocuments']['matchedProjects'],
            'initDownloadsReplayed': deps['replayedFromUpstream'], 'a10Closed': False}


def cross_check(record, repository):
    """Bind the record to the carrier files at the run's head as they are in this repository."""
    repository = Path(repository)
    for name in CONTROLLER_FILES:
        body = (repository / CONTROLLER_DIR / name).read_bytes()
        need(record['carrier'][name] == {'bytes': len(body), 'sha256': sha256(body)}, 'Carrier file changed since the run: ' + name)
    profile = json.loads((repository / PROFILE_PATH).read_text())
    derived = record['derived']
    need(derived['sdk']['sha256'] == profile['sdk']['sha256'] and derived['sdk']['version'] == profile['sdk']['version'],
         'Record SDK differs from the carrier profile')
    need(derived['checkout']['commit'] == profile['fantomas']['commit'] and derived['checkout']['tree'] == profile['fantomas']['tree'],
         'Record checkout differs from the carrier profile')
    need(derived['packages']['comparison']['publishedFile'] == {k: profile['publishedPackage'][k] for k in ('bytes', 'sha256')},
         'Record compared another published package')
    need(derived['window']['seconds'] == profile['budget']['runStepMinutes'] * 60 - profile['budget']['runStepTeardownSeconds'],
         'Record window differs from the carrier budget')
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
