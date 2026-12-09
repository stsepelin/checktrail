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
import datetime
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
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
    'checkout': 'Run actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1',
    'sourceCheckout': 'Check out the exact Fantomas release commit the way its release workflow does',
    'controls': 'Run the first-party controls, including the Windows job ownership controls',
    'prepare': 'Verify the checkout and install the selected publisher SDK as the only resolvable SDK',
    'run': 'Run the original Init and default pipeline inside the declared window',
    'capture': 'Capture outcomes, generated documents, outputs and inputs',
    'upload': 'Run actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9',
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
    if spec is None or spec.loader is None:
        raise Refusal('Carrier verifier cannot be loaded')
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


PHASE_KINDS = ['original', 'original', 'separate-facet', 'observation']
OUTCOME_FIELDS = ('exitCode', 'timedOut', 'stoppedAtWindowEnd', 'elapsedSeconds', 'lingeringCount',
                  'lingeringAtExit', 'ownedCleanupComplete', 'observed')
PHASE_EVIDENCE = ('startedAt', 'endedAt', 'timeoutSeconds', 'windowEndStopUnconfirmed', 'errors', 'outputsAfter')


def duration(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def phase_time(value):
    need(isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', value),
         'Invalid phase timestamp')
    try:
        return datetime.datetime.fromisoformat(value[:-1] + '+00:00').timestamp()
    except ValueError as error:
        raise Refusal('Invalid phase timestamp') from error


def phase_errors(row, raw):
    errors = row['errors']
    need(isinstance(errors, list), 'Phase errors must be a list')
    if raw:
        need(all(isinstance(e, dict) and isinstance(e.get('message'), str) and isinstance(e.get('type'), str) for e in errors),
             'Invalid phase error')
        # Retain which operation failed without publishing private runner messages or paths.
        return ['snapshot' if e['message'].startswith('snapshot:') else 'command' for e in errors]
    need(all(e in ('snapshot', 'command') for e in errors), 'Invalid public phase error')
    return errors


def check_phase(row, detailed, raw=False):
    name = row['name']
    need(name in PHASES and row.get('kind') == PHASE_KINDS[PHASES.index(name)], 'Phase kind disagrees with its name')
    need(type(row.get('ran')) is bool, 'Invalid phase execution flag: ' + name)
    if not row['ran']:
        need(isinstance(row.get('reason'), str) and row['reason']
             and all(row.get(k) is None for k in (*OUTCOME_FIELDS, *PHASE_EVIDENCE, 'argv', 'log')),
             'Skipped phase carries execution evidence or lacks a reason: ' + name)
        reason = row['reason']
        allowed = {'window-used', 'window-exhausted', 'an-original-phase-was-not-observed'}
        if name in ('default-pipeline', 'separate-pack'):
            allowed.add('init-failed')
        if name == 'separate-pack':
            allowed.add('default-pipeline-produced-the-package')
        input_reasons = ('input-absent', 'input-differs-from-selected')
        if name == 'package-signatures':
            allowed.update(input_reasons)
        need(reason in allowed, 'Skip reason does not apply to this phase: ' + name)
        inputs = row.get('inputs')
        if reason in input_reasons and (detailed or inputs is not None):
            need(isinstance(inputs, list) and inputs and all(key in ('{publishedPackage}', '{fsharpCorePackage}') for key in inputs)
                 and len(set(inputs)) == len(inputs), 'Skipped observation lacks valid input evidence')
        else:
            need(inputs is None, 'Skip reason disagrees with input evidence: ' + name)
        return
    need(row.get('reason') is None and row.get('inputs') is None, 'Executed phase carries a skip reason or inputs: ' + name)
    need(all(type(row.get(k)) is bool for k in ('observed', 'timedOut', 'stoppedAtWindowEnd', 'ownedCleanupComplete')),
         'Invalid phase state flags: ' + name)
    observed = row['observed']
    exit_code = row.get('exitCode')
    need(exit_code is None or type(exit_code) is int, 'Invalid phase exit code: ' + name)
    elapsed = row.get('elapsedSeconds')
    need(elapsed is None or duration(elapsed), 'Invalid phase elapsed time: ' + name)
    need(not observed or (exit_code is not None and row['ownedCleanupComplete'] and elapsed is not None),
         'Observed phase lacks its exit, duration or cleanup: ' + name)
    count, images = row.get('lingeringCount'), row.get('lingeringAtExit')
    need(isinstance(images, list) and all(isinstance(image, str) and image for image in images)
         and images == sorted(set(images))
         and ((not observed and count is None and not images) or
              (type(count) is int and count >= len(images) and bool(count) == bool(images))), 'Invalid lingering processes: ' + name)
    confirmed = row['stoppedAtWindowEnd']
    need(not confirmed or (observed and row['timedOut']), 'Invalid confirmed stop: ' + name)
    if not detailed:
        if row['kind'] != 'observation' and observed:
            need(row['timedOut'] == confirmed, 'Uncapped phase timeout lacks its window stop: ' + name)
        return
    need(raw or all(k in row for k in OUTCOME_FIELDS), 'Executed phase lacks retained outcomes: ' + name)
    need(all(k in row for k in PHASE_EVIDENCE if k != 'outputsAfter'), 'Phase lacks retained state or timing: ' + name)
    errors = phase_errors(row, raw)
    need(observed == (exit_code is not None and not errors and row['ownedCleanupComplete']),
         'Phase observation disagrees with errors, exit or cleanup: ' + name)
    unconfirmed = row['windowEndStopUnconfirmed']
    need(type(unconfirmed) is bool and (not unconfirmed or (not observed and row['timedOut'] and not confirmed)),
         'Invalid unconfirmed stop: ' + name)
    if row['kind'] != 'observation':
        need(row['timedOut'] == (confirmed or unconfirmed), 'Uncapped phase timeout lacks its window stop: ' + name)
    need(row['kind'] != 'observation' or 'snapshot' not in errors, 'Observation reports a snapshot error: ' + name)
    snapshot = row.get('outputsAfter')
    if snapshot is not None:
        need(row['kind'] != 'observation' and 'snapshot' not in errors and isinstance(snapshot, dict)
             and snapshot.get('file') == 'snapshots/' + name + '.json' and type(snapshot.get('bytes')) is int
             and snapshot['bytes'] > 0 and isinstance(snapshot.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', snapshot['sha256']),
             'Invalid verified output snapshot: ' + name)
    need(not observed or row['kind'] == 'observation' or snapshot is not None, 'Observed phase lacks its verified output snapshot: ' + name)
    need(duration(row['timeoutSeconds']), 'Invalid phase timeout: ' + name)


def check_phase_clocks(phases, run, window, profile):
    """Use the first original as the wall-clock anchor for the shared window armed just before Init."""
    cap = next(phase['maxSeconds'] for phase in profile['phases'] if phase['name'] == 'package-signatures')
    # After termination, run_phase waits this long for the process exit before recording elapsedSeconds.
    exit_grace = profile['limits']['lingeringTerminationSeconds'] + CLOCK_SLACK_SECONDS
    start = phase_time(run['startedAt'])
    previous = None
    first = None
    for row in phases:
        if not row['ran']:
            continue
        began, ended = phase_time(row['startedAt']), phase_time(row['endedAt'])
        need(start - CLOCK_SLACK_SECONDS <= began and began <= ended <= start + run['seconds'] + CLOCK_SLACK_SECONDS
             and (previous is None or began >= previous), 'Phase timestamps disagree with the run step or phase order')
        previous = ended
        if first is None:
            first = began
        elapsed, timeout = row['elapsedSeconds'], row['timeoutSeconds']
        need(elapsed is None or elapsed <= ended - began + CLOCK_SLACK_SECONDS, 'Phase elapsed time exceeds its wall clock')
        remaining = window - (began - first)
        allotted = min(remaining, cap) if row['kind'] == 'observation' else remaining
        need(abs(allotted - timeout) <= CLOCK_SLACK_SECONDS, 'Phase timeout disagrees with its remaining window')
        if not row['timedOut'] and elapsed is not None:
            need(elapsed <= timeout + CLOCK_SLACK_SECONDS, 'Command exceeded its timeout without a stop')
        if row['timedOut'] and elapsed is not None:
            need(elapsed + CLOCK_SLACK_SECONDS >= timeout, 'Stopped phase did not reach its allotted timeout')
            need(elapsed <= timeout + exit_grace, 'Stopped phase exceeded its termination allowance')
        if row['stoppedAtWindowEnd'] or row['windowEndStopUnconfirmed']:
            need(abs(remaining - timeout) <= CLOCK_SLACK_SECONDS, 'Phase timeout was not the shared window deadline')
            if row['stoppedAtWindowEnd']:
                need(elapsed is not None and first + window - CLOCK_SLACK_SECONDS <= began + elapsed <= first + window + exit_grace,
                     'Command stop is outside its window deadline tolerance')
        elif row['kind'] == 'observation' and row['timedOut']:
            need(remaining >= cap - CLOCK_SLACK_SECONDS, 'Timed-out observation lacks its window stop')


def check_job_budget(job, budget, named, detailed):
    limits = {**budget['preparationStepMinutes'], 'run': budget['runStepMinutes'], **budget['finalizationStepMinutes']}
    for key, step in named.items():
        need(type(step['seconds']) is int and 0 <= step['seconds'] <= limits[key] * 60, 'Step exceeded its declared minutes: ' + key)
    indices = [job['steps'].index(step) for step in named.values()]
    need(indices == sorted(indices), 'Job steps are out of carrier order')
    start, end = epoch(job['startedAt']), epoch(job['completedAt'])
    if detailed:
        previous = start
        for step in job['steps']:
            need('startedAt' in step, 'Job lacks a retained step timestamp')
            began = phase_time(step['startedAt'])
            need(previous <= began and began + step['seconds'] <= end,
                 'Step timestamps disagree with the job clock')
            previous = began + step['seconds']
        final_seconds = (phase_time(named['cleanup']['startedAt']) + named['cleanup']['seconds']
                         - phase_time(named['run']['startedAt']) - named['run']['seconds'])
    else:
        # Legacy summaries retain durations only. Charge every unattributed second to the reserve.
        first, last = job['steps'].index(named['run']) + 1, job['steps'].index(named['cleanup'])
        final_seconds = end - start - sum(step['seconds'] for step in job['steps'][:first] + job['steps'][last + 1:])
    need(final_seconds <= sum(budget['finalizationStepMinutes'].values()) * 60, 'Finalization exceeded its total reserve')


def original_seconds(phases):
    return round(sum(row.get('elapsedSeconds') or 0 for row in phases if row['kind'] == 'original'), 3)


def check_clocks(job, window, phases, steps):
    run_seconds = steps['run']['seconds']
    need(window['runStepSeconds'] == run_seconds, 'Window duration disagrees with the retained run step')
    need(job['seconds'] == epoch(job['completedAt']) - epoch(job['startedAt'])
         and all(type(row['seconds']) is int and row['seconds'] >= 0 for row in job['steps'])
         and sum(row['seconds'] for row in job['steps']) <= job['seconds'], 'Step or job duration disagrees with the job clock')
    durations = [row['elapsedSeconds'] for row in phases if row.get('elapsedSeconds') is not None]
    need(all(type(value) in (int, float) and value >= 0 for value in durations)
         and sum(durations) <= run_seconds + CLOCK_SLACK_SECONDS, 'Phase durations exceed the retained run step')
    need(window['originalCommandSeconds'] == original_seconds(phases), 'Original command duration disagrees with the phases')


def classify(derived, profile, *, schema_version):
    job, window, phases = derived['job'], derived['window'], derived['phases']
    steps = required_steps(job['steps'])
    # Schema 1 was published both with and without clocks. Validate any detail it retained.
    detailed = (schema_version == 2 or any('startedAt' in step for step in job['steps'])
                or any(k in row for row in phases for k in PHASE_EVIDENCE))
    check_clocks(job, window, phases, steps)
    budget = profile['budget']
    check_job_budget(job, budget, steps, detailed)
    run_step = steps['run']
    need((window['seconds'], window['runStepLimitSeconds'], window['jobBudgetMinutes']) ==
         (budget['runStepMinutes'] * 60 - budget['runStepTeardownSeconds'], budget['runStepMinutes'] * 60, budget['jobTimeoutMinutes']),
         'Record window differs from the carrier budget')
    ran = [row for row in phases if row['ran']]
    require_commands = schema_version == 2 or 'phaseFiles' in derived['capture'] or any('argv' in row for row in ran)
    for row in phases:
        check_phase(row, detailed)
        if row['ran'] and require_commands:
            need('argv' in row, 'Executed phase lacks its command argv')
            check_command(row, profile)
    check_phase_files(derived, schema_version)
    if detailed:
        check_phase_clocks(phases, run_step, window['seconds'], profile)
    run_seconds = steps['run']['seconds']
    originals = [row for row in phases if row['kind'] == 'original']
    stops = [row for row in originals if row.get('stoppedAtWindowEnd') is True]
    need(window['originalCommandExhausted'] is bool(stops), 'Exhaustion claim disagrees with the original phases')
    if (derived['runComplete'] is not True or [row['name'] for row in phases] != PHASES
            or [row['kind'] for row in phases] != PHASE_KINDS
            or derived['capture'].get('requiredEvidenceMissing') != []
            or job['conclusion'] != 'success' or any(row['conclusion'] != 'success' for row in steps.values())
            or job['seconds'] > window['jobBudgetMinutes'] * 60):
        return 'defect'

    if any(not row['observed'] for row in phases if row['ran']):
        return 'defect'
    if stops:
        stop = stops[0]
        index = phases.index(stop)
        if (len(stops) == 1 and stop['ran'] is True and stop['timedOut'] is True
                and all(row['ran'] is True and row['exitCode'] == 0 and row['timedOut'] is False for row in phases[:index])
                and all(row['ran'] is False and row['reason'] == 'window-exhausted' for row in phases[index + 1:])
                and 'phaseSnapshots' not in derived['capture']['captureErrors']
                and schema_version == 2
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
    for step in job['steps']:
        need(isinstance(step.get('started_at'), str) and isinstance(step.get('completed_at'), str), 'Job lacks a retained step timestamp')
        steps.append({'step': step['name'], 'conclusion': step['conclusion'], 'startedAt': step['started_at'],
                      'seconds': epoch(step['completed_at']) - epoch(step['started_at'])})
    return {'id': job['id'], 'run': job['run_id'], 'attempt': job['run_attempt'], 'head': job['head_sha'], 'runner': job['runner_name'], 'label': job['labels'][0], 'conclusion': job['conclusion'],
            'startedAt': job['started_at'], 'completedAt': job['completed_at'],
            'seconds': epoch(job['completed_at']) - epoch(job['started_at']), 'steps': steps}


def derive(arguments):
    repository = Path(arguments.repository).resolve()
    controller = load_controller()
    need(re.fullmatch(r'[0-9a-f]{40}', arguments.head or '') is not None, 'Recorded head is not a commit id')
    profile_raw = git_blob(repository, arguments.head, PROFILE_PATH)
    profile = json.loads(profile_raw)
    capture = Path(arguments.artifact).resolve(strict=True)
    summary_stream = io.StringIO()
    with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(summary_stream):
        selected_profile = Path(directory) / 'profile.json'
        selected_profile.write_bytes(profile_raw)
        controller.verify_capture(type('A', (), {'profile': str(selected_profile), 'capture': str(capture)}))
    verified = json.loads(summary_stream.getvalue())
    receipt = json.loads((capture / 'receipt.json').read_text(encoding='utf-8'))
    need(receipt['profileSha256'] == sha256(profile_raw), 'Capture was made with another profile')
    for name in CONTROLLER_FILES:
        body = git_blob(repository, arguments.head, CONTROLLER_DIR + '/' + name)
        need(receipt['controller'][name] == {'bytes': len(body), 'sha256': sha256(body)}, 'Run used another controller file: ' + name)
    host = receipt['host']
    need(str(host['GITHUB_RUN_ID']) == str(arguments.run) and str(host['GITHUB_RUN_ATTEMPT']) == str(arguments.attempt)
         and host['GITHUB_SHA'] == arguments.head, 'Capture belongs to another run')
    job = derive_job(json.loads(Path(arguments.jobs).read_text()), arguments.run, arguments.attempt, arguments.head, profile)
    run_step = required_steps(job['steps'])['run']
    # An interrupted run step leaves an ordered prefix of phases, or no run record at all; both are recorded, as defects.
    run_record = receipt.get('run') or {'phases': [], 'complete': False, 'originalCommandExhausted': False,
                                         'requiredEvidenceMissing': None, 'windowSeconds': None}
    run_complete = run_record.get('complete') is True and run_record.get('phasesAccountedFor') is True
    window = controller.budget_plan(profile)['originalWindowSeconds']
    need(run_record['windowSeconds'] == window or (not receipt.get('run') and run_record['windowSeconds'] is None),
         'Run used another window')

    phases = []
    logs = {}
    for row in run_record['phases']:
        check_phase(row, detailed=True, raw=True)
        phase = {k: row.get(k) for k in ('name', 'kind', 'ran', 'reason', *OUTCOME_FIELDS)}
        if row.get('inputs') is not None:
            phase['inputs'] = row['inputs']
        if row['ran']:
            check_command(row, profile)
            phase.update({k: row[k] for k in ('argv', 'startedAt', 'endedAt', 'timeoutSeconds', 'windowEndStopUnconfirmed')})
            phase['errors'] = phase_errors(row, raw=True)
            if row.get('outputsAfter') is not None:
                phase['outputsAfter'] = {k: row['outputsAfter'][k] for k in ('file', 'bytes', 'sha256')}
            # verify-capture checked logs/<phase>.log; read that file and no other.
            need(row['log']['file'] == row['name'] + '.log', 'Phase log is not at its verified path: ' + row['name'])
            logs[row['name']] = (capture / 'logs' / (row['name'] + '.log')).read_text(encoding='utf-8', errors='replace')
        phases.append(phase)
    for key, observed in controller.summarize_phases(profile, run_record['phases']).items():
        if receipt.get('run') and key in run_record:
            need(type(run_record[key]) is type(observed) and run_record[key] == observed,
                 'Run summary disagrees with its phases: ' + key)
    names = [row['name'] for row in phases]
    need(names == PHASES if run_complete else names == PHASES[:len(names)], 'Run phases differ from the carrier phases')
    init_stages = pipeline_stages(logs.get('init', ''), 'Init')
    init_completed = [row['name'] for row in init_stages['stages']] == INIT_STAGES and init_stages['pipelineFinishedMilliseconds'] is not None
    default_stages = pipeline_stages(logs.get('default-pipeline', ''), 'Build')
    completed_stages = [row['name'] for row in default_stages['stages']]
    pipeline_completed = completed_stages == DEFAULT_STAGES and default_stages['pipelineFinishedMilliseconds'] is not None
    for name, log in logs.items():
        try:
            outcome = controller.test_outcomes(log)
        except controller.Refused as error:
            outcome = {'parsed': False, 'error': str(error)}
        need((receipt['tests'] or {}).get(name) == outcome, 'Receipt test results differ from the phase log: ' + name)
    tests = controller.test_outcomes(logs.get('default-pipeline', ''))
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
    phase_files = [row['path'] for row in manifest if row['path'].startswith(('logs/', 'snapshots/'))]
    need(sorted('logs/' + name + '.log' for name in receipt['tests']) ==
         sorted(path for path in phase_files if path.startswith('logs/')), 'Receipt test inventory differs from the phase logs')
    snapshots = [{'file': row['path'][len('snapshots/'):], 'bytes': row['bytes'], 'sha256': row['sha256']}
                 for row in manifest if row['path'].startswith('snapshots/')]
    need(receipt['phaseSnapshots'] == snapshots or
         (receipt['phaseSnapshots'] is None and 'phaseSnapshots' in verified['captureErrors']),
         'Receipt snapshot inventory differs from the captured snapshots')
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
        'capture': {'phaseFiles': phase_files, 'members': verified['members'], 'manifestSha256': sha256((capture / 'manifest.json').read_bytes()),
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
    check_phase_observations(derived)
    derived['classification'] = classify(derived, profile, schema_version=2)
    return derived


# ------------------------------------------------------------ data-only checks

def fully_matched(rows):
    """Projects every one of whose documents matches the projection."""
    projects = sorted({row['project'] for row in rows})
    return [name for name in projects if all(row['matchesProjection'] is True for row in rows if row['project'] == name)]


def check_command(row, profile):
    selected = [phase for phase in profile['phases'] if phase['name'] == row['name']]
    need(len(selected) == 1 and selected[0]['kind'] == row['kind'], 'Phase differs from the selected profile')
    argv = selected[0]['argv']
    # The Windows carrier records the SDK executable basename and the selected logical package arguments.
    need(argv[:1] == ['{dotnet}'] and row.get('argv') == ['dotnet.exe', *argv[1:]], 'Command argv differs from profile: ' + row['name'])


def check_pipeline_observations(name, row, pipeline, expected, completion):
    stages, finished = pipeline['stages'], pipeline['pipelineFinishedMilliseconds']
    need(isinstance(stages, list), 'Pipeline stage observations must be a list')
    need(row['ran'] or (not stages and finished is None), 'Skipped phase carries pipeline observations: ' + name)
    completed = [stage['name'] for stage in stages] == expected and finished is not None
    need(pipeline[completion] is completed, ('Init' if name == 'init' else 'Stage') + ' completion claim differs from its stages')
    if row['ran']:
        need(completed == (row['exitCode'] == 0), 'Pipeline completion disagrees with its exit code: ' + name)
    need(all(type(stage['milliseconds']) is int and stage['milliseconds'] >= 0 for stage in stages)
         and (finished is None or (type(finished) is int and finished >= 0)), 'Invalid pipeline duration: ' + name)
    indices = [stage['index'] for stage in stages]
    need(all(type(i) is int and 0 <= i < len(expected) and stage['name'] == expected[i] for i, stage in zip(indices, stages))
         and indices == sorted(set(indices)), 'Pipeline stages disagree with their selected order: ' + name)
    total = sum(stage['milliseconds'] for stage in stages)
    if finished is not None:
        need(total <= finished + CLOCK_SLACK_SECONDS * 1000, 'Stage durations exceed the pipeline clock: ' + name)
    elapsed = row.get('elapsedSeconds')
    if elapsed is not None:
        need(max(total, finished or 0) / 1000 <= elapsed + CLOCK_SLACK_SECONDS,
             'Pipeline duration exceeds its command clock: ' + name)


def check_phase_files(derived, schema_version):
    files = derived['capture'].get('phaseFiles')
    if schema_version == 2:
        need(isinstance(files, list), 'Record lacks the capture phase file inventory')
        capture = derived['capture']
        need(all(isinstance(capture.get(key), str) and re.fullmatch(r'[0-9a-f]{64}', capture[key])
                 for key in ('manifestSha256', 'receiptSha256')), 'Invalid capture manifest or receipt identity')
        need(type(capture.get('members')) is int and capture['members'] >= len(files) + 1,
             'Capture member count cannot contain its phase files and receipt')
    if files is not None:
        required, allowed = set(), set()
        for row in derived['phases']:
            if row['ran']:
                required.add('logs/' + row['name'] + '.log')
                if row.get('outputsAfter') is not None:
                    required.add(row['outputsAfter']['file'])
                elif row['kind'] != 'observation' and not row['observed']:
                    allowed.add('snapshots/' + row['name'] + '.json')
        # A command may have opened its log before the interrupted controller persisted its phase.
        if not derived['runComplete'] and len(derived['phases']) < len(PHASES):
            allowed.add('logs/' + PHASES[len(derived['phases'])] + '.log')
        need(isinstance(files, list) and all(isinstance(path, str) for path in files) and files == sorted(set(files)) and required <= set(files) <= required | allowed,
             'Capture phase file inventory disagrees with phase execution')


def check_phase_observations(derived):
    phases = derived['phases']
    by_name = {name: {'ran': False, 'exitCode': None} for name in PHASES}
    by_name.update({row['name']: row for row in phases})
    for name, field, expected, completion in (('init', 'initStages', INIT_STAGES, 'completed'),
                                              ('default-pipeline', 'defaultPipeline', DEFAULT_STAGES, 'allStagesCompleted')):
        row, pipeline = by_name[name], derived[field]
        check_pipeline_observations(name, row, pipeline, expected, completion)

    pipeline = derived['defaultPipeline']
    tests = derived['tests']
    need(by_name['default-pipeline']['ran'] or not (tests['assemblies'] or tests['summaries']),
         'Skipped Build carries test results')
    need(by_name['package-signatures']['ran'] or not derived['signatures'], 'Skipped observation carries signature results')
    for row in tests['assemblies']:
        need(row['passed'] + row['failed'] + row['skipped'] == row['total'], 'Test assembly does not add up')
    recomputed = test_totals({'assemblies': tests['assemblies'], 'summaries': tests['summaries']})
    need({k: tests[k] for k in recomputed} == recomputed, 'Test totals differ from their summaries')
    if 'UnitTests' in [row['name'] for row in pipeline['stages']]:
        need(recomputed['format'] is not None, 'UnitTests finished without test summaries')
    packages = derived['packages']
    created_files = sorted(row['file'] for row in packages['created'])
    attributed = packages['createdBy']
    need(set(attributed) == {'default-pipeline', 'separate-pack'}, 'Unknown package attribution')
    need(sorted(set(attributed['default-pipeline']) | set(attributed['separate-pack'])) == created_files,
         'Package attribution differs from the retained packages')
    for name, files in attributed.items():
        need(not files or by_name[name]['ran'], 'Packages attributed to a phase that did not run: ' + name)


def check_record(record, repository=None):
    schema_version = record.get('schemaVersion')
    need(type(schema_version) is int and schema_version in (1, 2) and record.get('workPackage') == 'A10', 'Unexpected record')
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
    binding, profile = bind_carrier(record, repository) if repository is not None else (None, None)
    if profile is None:
        raw = (TRUSTED_ROOT / PROFILE_PATH).read_bytes()
        need(record['carrier']['profile.json'] == {'bytes': len(raw), 'sha256': sha256(raw)},
             'Local profile differs from the recorded profile; the carrier revision is required')
        profile = json.loads(raw)
    expected = classify(derived, profile, schema_version=schema_version)
    if derived['classification'] != expected:
        if schema_version == 1 and derived['classification'] == 'measured-exhaustion':
            raise Refusal('A legacy cutoff requires re-derivation from the raw capture to verify the original command')
        raise Refusal('Classification disagrees with the derived outcomes')
    check_phase_observations(derived)
    packages = derived['packages']
    created_files = [row['file'] for row in packages['created']]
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
    ran = [row for row in phases if row['ran']]
    return {**({'repositoryCrossCheck': binding} if binding is not None else {}),
            'phaseCommandsVerified': bool(ran) and all('argv' in row for row in ran),
            'classification': derived['classification'], 'jobSeconds': job['seconds'], 'testsPassed': derived['tests']['passed'],
            'testsFailed': derived['tests']['failed'], 'allStagesCompleted': derived['defaultPipeline']['allStagesCompleted'],
            'generatedDocumentsMatched': documents['matchedProjects'],
            'initDownloadsReplayed': deps['replayedFromUpstream'], 'a10Closed': False}


def git_blob(repository, head, path):
    result = subprocess.run(['git', '-C', str(repository), 'cat-file', 'blob', head + ':' + path], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    need(result.returncode == 0, 'Recorded head lacks ' + path)
    return result.stdout


def bind_carrier(record, repository):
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
        return {'carrierBound': False, 'reason': 'head-not-in-clone'}, None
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
    core = derived['fsharpCoreRestored']
    selected = {k: profile['fsharpCorePackage'][k] for k in ('bytes', 'sha256')}
    need(core is None or (core.get('matchesSelected') is True and {k: core[k] for k in ('bytes', 'sha256')} == selected),
         'Restored FSharp.Core differs from the selected package')
    projection = derived['generatedDocuments']['projection']
    need(projection == {k: profile['generatedDocuments'][k] for k in ('fileName', 'projects', 'projectedBytes', 'projectedSha256')},
         'Record projection differs from the carrier profile')
    need(derived['job']['label'] == profile['runner'] and derived['sdk']['rid'] == profile['sdk']['rid'],
         'Recorded runner or SDK platform differs from the carrier profile')
    return {'carrierBound': True}, profile


def main(argv):
    parser = argparse.ArgumentParser(description=(__doc__ or '').split('\n', 1)[0])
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
        summary = check_record(record, arguments.repository)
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
