"""Bind the u14 trace to its same-attempt original build without executing it."""

import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
TRACE = runpy.run_path(str(HERE / 'consumer-trace.py'))
REPLAY = runpy.run_path(str(HERE / 'c-producer-replay-evidence.py'))
POLICY = runpy.run_path(str(HERE / 'gcc12-attestation.py'))
require = TRACE['require']
file_identity = TRACE['file_identity']
CONSUMER = 'glibc-2.36-9+deb12u14-debian-build'
WORKFLOW = '.github/workflows/consumer-trace-glibc-u14.yml'
CHECKTRAIL_REPOSITORY = {'id': 1379231839, 'fullName': 'stsepelin/checktrail'}
JOB = 'glibc-u14-consumer-trace'
ORIGINAL_MEMBER = 'glibc-evidence.zip'
ORIGINAL_LIMIT = 1536 * (1 << 20)
OBSERVER_FILES = {
    'observer': 'scripts/producer-qualification/consumer-trace.py',
    'program': 'scripts/producer-qualification/consumer-trace.bt',
}


CALIBRATION = 'Calibrate the observer with a control container from the pinned image'
NATIVE = 'Observe the original four-hour GLIBC profile and physical outputs'
RECORD = 'scripts/producer-qualification/gcc12-publisher-attestation.v1.json'


def check_run_steps(run):
    require(POLICY['successful_u14_steps'](run),
            'u14 needs one successful calibration followed by one successful native step')


def approved_trigger(run):
    return run['event'] == 'workflow_dispatch' or (
        run['event'] == 'push' and re.fullmatch(r'pr/consumer-trace/glibc-u14-[^/]*', run['headBranch']))


def check_repository_run(raw, run):
    pairs = [raw.get('repository'), raw.get('head_repository')]
    require(all(type(item) is dict and
                (item.get('id'), item.get('full_name')) == (CHECKTRAIL_REPOSITORY['id'], CHECKTRAIL_REPOSITORY['fullName'])
                for item in pairs), 'u14 trace run belongs to another repository')
    require(raw.get('status') == 'completed' and raw.get('conclusion') == 'success' and
            (raw.get('id'), raw.get('run_attempt'), raw.get('head_sha'), raw.get('head_branch'), raw.get('event'), raw.get('path')) ==
            (run['runId'], run['runAttempt'], run['headSha'], run['headBranch'], run['event'], WORKFLOW),
            'GitHub run metadata differs from the u14 trace attempt')


def check_artifact_repository(item, branch):
    source = item['workflow_run']
    require((source.get('repository_id'), source.get('head_repository_id')) ==
            (CHECKTRAIL_REPOSITORY['id'], CHECKTRAIL_REPOSITORY['id']) and source.get('head_branch') == branch,
            'u14 artifact belongs to another repository or branch')


def original_artifact(path, listed, run):
    name = 'original-glibc-%d-%d' % (run['runId'], run['runAttempt'])
    rows = [item for item in listed if item['name'] == name]
    require(len(rows) == 1, 'Expected one original build artifact from the trace attempt')
    row = rows[0]
    check_artifact_repository(row, run['headBranch'])
    expected = file_identity(path, ORIGINAL_LIMIT + (1 << 20))
    require(type(row['id']) is int and row['id'] > 0 and
            row['size_in_bytes'] == expected['bytes'] and row['digest'] == 'sha256:' + expected['sha256'],
            'Original build artifact bytes differ from GitHub metadata')
    require((row['workflow_run']['id'], row['workflow_run']['head_sha']) == (run['runId'], run['headSha']),
            'Original build artifact belongs to another run or head')
    timestamp = TRACE['utc_instant']
    require(timestamp(run['jobStartedAt']) <= timestamp(row['created_at']) <= timestamp(run['jobCompletedAt']),
            'Original build artifact was uploaded outside the trace job')
    return dict(expected, name=name, id=row['id'], githubDigest=row['digest'], recordedCreatedAt=row['created_at'])


def extract_original(archive_path, destination):
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        require(len(members) == 1, 'Expected a single inner original build archive')
        member = members[0]
        require(member.filename == ORIGINAL_MEMBER and 0 < member.file_size <= ORIGINAL_LIMIT and
                not member.flag_bits & 1 and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG),
                'Unexpected inner original build archive')
        with archive.open(member) as source, destination.open('xb') as target:
            count = 0
            while chunk := source.read(1 << 20):
                count += len(chunk)
                require(count <= member.file_size, 'Original build archive exceeds its ZIP bound')
                target.write(chunk)
            require(count == member.file_size, 'Original build archive was truncated')


def build_container(samples, containers, control_container):
    owners = {(row['id'], row['name']) for row in samples if row['nativeStarted'] is True and row['id'] is not None}
    require(len(owners) == 1, 'Original build custody has no unique native container')
    container_id, name = next(iter(owners))
    require(re.fullmatch(r'[0-9a-f]{64}', container_id) and container_id != control_container,
            'Original build container is malformed or is the calibration container')
    observed = [row for row in containers if row['container'] == container_id]
    require(len(observed) == 1 and observed[0]['name'] == name and observed[0]['cgroups'],
            'Original build container has no matching traced name and cgroup')
    require(POLICY['unique_native_groups'](observed[0], containers), 'u14 native cgroup identity is ambiguous')
    return {'id': container_id, 'name': name}


def installed_transaction(raw, profile):
    """Match the u14 recipe's GCC package/version/architecture rows after apt build-dep."""
    installed = {}
    for line in raw.decode('utf-8').splitlines():
        fields = line.split('\t')
        require(len(fields) == 3 and all(fields), 'Malformed installed package identity')
        name, version, architecture = fields
        require((name, architecture) not in installed, 'Repeated installed package identity')
        installed[name, architecture] = version
    selected = [row for row in profile['files'] if row.get('sourceDeclaration', '').split(' ')[0] == 'gcc-12']
    require(selected and all(installed.get((row['package'], row['architecture'])) == row['version']
                             for row in selected), 'Installed transaction differs from the u14 GCC package pins')
    return sorted(row['package'] for row in selected)


def observer_files(observation, repository):
    result = {}
    for key, path in OBSERVER_FILES.items():
        head = observation['run']['headSha']
        objects = TRACE['workflow_objects'](repository, head, path)
        body = TRACE['workflow_at_head'](head, path, objects)
        pin = dict(REPLAY['pin'](body), path=path)
        approved_path, digests = POLICY['U14_OBSERVER_FILES'][key]
        require(observation['header']['host'].get(key) == pin and path == approved_path and pin['sha256'] in digests,
                'Trace header differs from the %s at the run head' % key)
        result[key] = dict(pin, gitObjects=objects)
    return result


def bind(arguments, *, private_receipt=False):
    with tempfile.TemporaryDirectory(prefix='checktrail-original-glibc-') as scratch:
        scratch = Path(scratch).resolve()
        trace_args = argparse.Namespace(**vars(arguments))
        trace_args.output = scratch / 'bound-trace.json'
        trace_args.consumer, trace_args.workflow_path, trace_args.job = CONSUMER, WORKFLOW, JOB
        # Refuse ambiguous or oversized measurement members before the generic reader opens them.
        trace_args.artifact = scratch / 'trace-artifact'
        (trace_args.artifact / 'consumer-trace').mkdir(parents=True)
        trace_pin = file_identity(arguments.artifact_zip)
        with zipfile.ZipFile(arguments.artifact_zip) as zipped:
            for name in (*TRACE['ARTIFACT_FILES'], 'consumer-trace/control.cid'):
                found = [m for m in zipped.infolist() if m.filename == name]
                limit = 128 if name.endswith('.cid') else TRACE['LIMITS']['traceBytes']
                require(len(found) == 1 and 0 < found[0].file_size <= limit and
                        not found[0].flag_bits & 1 and stat.S_IFMT(found[0].external_attr >> 16) in (0, stat.S_IFREG),
                        'Missing, duplicate or oversized u14 trace member: ' + name)
                if name in TRACE['ARTIFACT_FILES']:
                    with zipped.open(found[0]) as source, (trace_args.artifact / name).open('xb') as target:
                        shutil.copyfileobj(source, target, 1 << 20)
            control_id = zipped.read('consumer-trace/control.cid').decode('ascii').strip()
        observation = TRACE['bind'](trace_args)
        require(re.fullmatch(r'[0-9a-f]{64}', control_id) and control_id == observation['control']['container'],
                'Replayed calibration differs from the control container ID in this attempt')
        run = observation['run']
        require(observation['complete'] is True and approved_trigger(run) and run['jobConclusion'] == 'success',
                'Original u14 intake needs a successful u14 carrier run')
        require(run['workflowName'] == POLICY['TRACE_CARRIERS'][CONSUMER]['workflowName'] and
                run['workflowFileSha256AtRun'] in (POLICY['U14_WORKFLOW_SHA256'], POLICY['U14_PROVISIONED_WORKFLOW_SHA256']), 'Unreviewed u14 carrier workflow')
        require(trace_pin == {key: observation['artifact'][key] for key in ('sha256', 'bytes')},
                'Trace artifact changed during intake')
        check_run_steps(run)
        require(POLICY['pinned_u14_control'](observation['control']), 'Calibration differs from the signed image libraries')
        record_objects = TRACE['workflow_objects'](arguments.repository, run['headSha'], RECORD)
        require(Path(arguments.record).read_bytes() == TRACE['workflow_at_head'](run['headSha'], RECORD, record_objects),
                'Calibration record differs from the record at the run head')
        check_repository_run(json.loads(Path(arguments.run_api).read_text()), run)
        listed = json.loads(Path(arguments.artifacts_json).read_text())['artifacts']
        trace_artifacts = [row for row in listed if row['id'] == observation['artifact']['id']]
        require(len(trace_artifacts) == 1, 'Expected one trace artifact from the u14 attempt')
        check_artifact_repository(trace_artifacts[0], run['headBranch'])
        require(trace_artifacts[0].get('size_in_bytes') == observation['artifact']['bytes'],
                'Trace artifact size differs from GitHub metadata')
        original = original_artifact(arguments.original_artifact_zip, listed, run)
        require(original['id'] != observation['artifact']['id'], 'Trace and original build artifact IDs must differ')
        tools = observer_files(observation, arguments.repository)
        inner = scratch / ORIGINAL_MEMBER
        extract_original(arguments.original_artifact_zip, inner)
        require(file_identity(arguments.original_artifact_zip, ORIGINAL_LIMIT + (1 << 20)) ==
                {key: original[key] for key in ('bytes', 'sha256')},
                'Original build artifact changed during intake')
        replayed = REPLAY['replay'](inner, arguments.repository, 'glibc', trace_join=True)
        origin = replayed['traceJoin']
        require(origin['head'] == run['headSha'], 'Original build startup belongs to another Git head')
        container = build_container(origin['samples'], observation['summary']['containers'], observation['control']['container'])
        with zipfile.ZipFile(inner) as archive:
            inventory = archive.read('result/work/installed-build-package-identities.txt')
            require(REPLAY['pin'](inventory) == origin['installedPackageIdentities'],
                    'Original installed package manifest changed after replay')
            receipt = archive.read('result/receipt.json')
            require(REPLAY['pin'](receipt) == origin['receipt'], 'Native receipt changed after replay')
        catalog_path = 'scripts/producer-qualification/c-producer-profiles.v1.json'
        catalog_objects = TRACE['workflow_objects'](arguments.repository, run['headSha'], catalog_path)
        catalog = json.loads(TRACE['workflow_at_head'](run['headSha'], catalog_path, catalog_objects))
        transaction = installed_transaction(inventory, catalog['profiles']['glibc'])
        observation['repository'] = CHECKTRAIL_REPOSITORY
        observation['originalBuild'] = {
            'artifact': original, 'innerArchive': file_identity(inner, ORIGINAL_LIMIT),
            'startup': origin['startup'], 'receipt': origin['receipt'],
            'installedPackageIdentities': origin['installedPackageIdentities'],
            'container': container, 'observerFiles': tools, 'installedGccTransaction': transaction,
            'sourceHead': run['headSha'], 'replayState': replayed['state'],
            'originalCommandExitCode': replayed['originalCommandExitCode'],
        }
        if private_receipt:
            return observation, receipt
        with open(arguments.output, 'x') as output:
            json.dump(observation, output, sort_keys=True, separators=(',', ':'))
            output.write('\n')
    return observation


def replay_bundle(directory, repository):
    """Rebuild the observation from both transports and the same attempt's metadata."""
    directory, repository = Path(directory), Path(repository)
    run = TRACE['run_metadata'](json.loads((directory / 'run.json').read_text()), JOB)
    return bind(argparse.Namespace(
        artifact_zip=directory / 'trace.zip',
        artifact_name=TRACE['expected_artifact_name'](WORKFLOW, run),
        artifacts_json=directory / 'artifacts.json', run=directory / 'run.json',
        run_api=directory / 'run-api.json', original_artifact_zip=directory / 'original.zip',
        workflow_at_head=repository / WORKFLOW, record=repository / RECORD,
        repository=repository), private_receipt=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('artifact-zip', 'artifact-name', 'artifacts-json', 'run', 'record',
                 'workflow-at-head', 'repository', 'run-api', 'original-artifact-zip', 'output'):
        parser.add_argument('--' + name, required=True)
    try:
        result = bind(parser.parse_args())
    except (TRACE['Refused'], ValueError, RuntimeError, KeyError, TypeError, OSError,
            subprocess.SubprocessError, zipfile.BadZipFile) as error:
        parser.exit(2, 'refused: %s\n' % error)
    print(json.dumps({'complete': result['complete'], 'runId': result['run']['runId']}))


if __name__ == '__main__':
    main()
