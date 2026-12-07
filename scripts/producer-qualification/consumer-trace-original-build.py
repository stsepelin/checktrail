"""Bind the u14 trace to its same-attempt original build without executing it."""

import argparse
import json
from pathlib import Path
import re
import runpy
import stat
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
TRACE = runpy.run_path(str(HERE / 'consumer-trace.py'))
REPLAY = runpy.run_path(str(HERE / 'c-producer-replay-evidence.py'))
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


def check_repository_run(raw, run):
    pairs = [raw.get('repository'), raw.get('head_repository')]
    require(all(type(item) is dict and
                (item.get('id'), item.get('full_name')) == (CHECKTRAIL_REPOSITORY['id'], CHECKTRAIL_REPOSITORY['fullName'])
                for item in pairs), 'u14 trace run belongs to another repository')
    require(raw.get('status') == 'completed' and raw.get('conclusion') == 'success' and
            (raw.get('id'), raw.get('run_attempt'), raw.get('head_sha'), raw.get('head_branch'), raw.get('event'), raw.get('path')) ==
            (run['runId'], run['runAttempt'], run['headSha'], 'main', 'workflow_dispatch', WORKFLOW),
            'GitHub run metadata differs from the u14 trace attempt')


def check_artifact_repository(item):
    source = item['workflow_run']
    require((source.get('repository_id'), source.get('head_repository_id')) ==
            (CHECKTRAIL_REPOSITORY['id'], CHECKTRAIL_REPOSITORY['id']) and source.get('head_branch') == 'main',
            'u14 artifact belongs to another repository or branch')


def original_artifact(path, listed, run):
    name = 'original-glibc-%d-%d' % (run['runId'], run['runAttempt'])
    rows = [item for item in listed if item['name'] == name]
    require(len(rows) == 1, 'Expected one original build artifact from the trace attempt')
    row = rows[0]
    check_artifact_repository(row)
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
    return {'id': container_id, 'name': name}


def observer_files(observation, repository):
    result = {}
    for key, path in OBSERVER_FILES.items():
        head = observation['run']['headSha']
        objects = TRACE['workflow_objects'](repository, head, path)
        body = TRACE['workflow_at_head'](head, path, objects)
        pin = dict(REPLAY['pin'](body), path=path)
        require(observation['header']['host'].get(key) == pin,
                'Trace header differs from the %s at the run head' % key)
        result[key] = dict(pin, gitObjects=objects)
    return result


def bind(arguments):
    with tempfile.TemporaryDirectory(prefix='checktrail-original-glibc-') as scratch:
        scratch = Path(scratch).resolve()
        trace_args = argparse.Namespace(**vars(arguments))
        trace_args.output = scratch / 'bound-trace.json'
        trace_args.consumer, trace_args.workflow_path, trace_args.job = CONSUMER, WORKFLOW, JOB
        observation = TRACE['bind'](trace_args)
        run = observation['run']
        require(observation['complete'] is True and run['event'] == 'workflow_dispatch' and
                run['headBranch'] == 'main' and run['jobConclusion'] == 'success',
                'Original u14 intake needs a complete manual main run')
        check_repository_run(json.loads(Path(arguments.run_api).read_text()), run)
        listed = json.loads(Path(arguments.artifacts_json).read_text())['artifacts']
        trace_artifacts = [row for row in listed if row['id'] == observation['artifact']['id']]
        require(len(trace_artifacts) == 1, 'Expected one trace artifact from the u14 attempt')
        check_artifact_repository(trace_artifacts[0])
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
        observation['repository'] = CHECKTRAIL_REPOSITORY
        observation['originalBuild'] = {
            'artifact': original, 'innerArchive': file_identity(inner, ORIGINAL_LIMIT),
            'startup': origin['startup'], 'receipt': origin['receipt'],
            'installedPackageIdentities': origin['installedPackageIdentities'],
            'container': container, 'observerFiles': tools,
            'sourceHead': run['headSha'], 'replayState': replayed['state'],
            'originalCommandExitCode': replayed['originalCommandExitCode'],
        }
        with open(arguments.output, 'x') as output:
            json.dump(observation, output, sort_keys=True, separators=(',', ':'))
            output.write('\n')
    return observation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('artifact', 'artifact-zip', 'artifact-name', 'artifacts-json', 'run', 'record',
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
