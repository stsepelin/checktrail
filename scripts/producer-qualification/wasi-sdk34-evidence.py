"""Verify a WASI SDK 34 producer evidence artifact and derive its public record.

Reads the downloaded `wasi-sdk34-producer-evidence-<run>-<attempt>` directory
and the carrier's `inputs.json` at the run's head. Nothing in the artifact is
executed; every check is a byte, hash or arithmetic comparison. The derived
record holds aggregates only: hashes, sizes, timings and outcomes.
"""
import argparse, hashlib, json, sys
from pathlib import Path


class Refusal(ValueError):
    pass


def need(value, message):
    if not value:
        raise Refusal(message)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load(folder, name, required=True):
    path = folder / name
    if not path.is_file():
        need(not required, 'Evidence file missing: ' + name)
        return None
    return json.loads(path.read_bytes())


def physical(folder, receipt):
    """A receipt's file must be in the artifact with the bytes and hash it records."""
    path = folder / Path(receipt['path']).name
    need(path.is_file(), 'Receipt file missing: ' + path.name)
    need(path.stat().st_size == receipt['bytes'] and sha256(path) == receipt['sha256'], 'Receipt file differs: ' + path.name)
    return {'file': path.name, 'bytes': receipt['bytes'], 'sha256': receipt['sha256']}


def verify(folder, inputs, run, attempt, head):
    result = load(folder, 'RESULT.json')
    need((result['run'], result['attempt'], result['head']) == (run, attempt, head), 'Run identity differs')
    need(result['selection'] == inputs['selection'], 'Selection differs')
    need(result['sourceBuildClaimed'] is False and result['historicalPublisherByteEqualityClaimed'] is False, 'Unexpected claim in result')
    record = {'run': run, 'attempt': attempt, 'head': head, 'outcome': result['outcome'], 'failure': result['failure'],
              'measurement': result['measurement'], 'host': None, 'phases': {}, 'checks': {}}
    host = result.get('host')
    if host:
        record['host'] = {k: host.get(k) for k in ('cpus', 'freeBytes', 'macos', 'arch', 'imageVersion')}
        record['host']['tools'] = {k: {'version': v.get('version'), 'sha256': v['sha256']} for k, v in host['tools'].items()}

    # Phase receipts: every summary in RESULT has a receipt whose log is retained.
    for name, summary in result['phases'].items():
        receipt = load(folder, name + '.json')
        need(receipt['outcome'] == summary['outcome'] and receipt['exitCode'] == summary['exitCode'], 'Phase summary differs: ' + name)
        need(receipt['ownedProcessCleanup']['complete'] == summary['cleanupComplete'], 'Phase cleanup differs: ' + name)
        record['phases'][name] = {**summary, 'log': physical(folder, receipt['log']), 'logBytesObserved': receipt['logBytesObserved'],
                                  'sessionSurvivors': receipt.get('sessionSurvivors')}

    acquisition = load(folder, 'ACQUISITION.json', required=False)
    if acquisition is not None:
        expected = {r['id']: r['sha256'] for r in inputs['tools'] + inputs['externalProjectArchives'] + inputs['sourceArchives']}
        expected['publisher-artifact'] = inputs['selectedArtifact']['sha256']
        expected.update({'crate:' + c['name'] + '@' + c['version']: c['checksum'] for c in inputs['cargo']['crates']})
        need({r['id']: r['sha256'] for r in acquisition} == expected, 'Acquired inputs differ from the pinned set')
        record['checks']['acquiredInputs'] = len(acquisition)

    source = load(folder, 'SOURCE.json', required=False)
    if source is not None:
        u = inputs['upstream']
        need((source['head'], source['tree'], source['tagObject'], source['describe']) == (u['commit'], u['tree'], u['tagObject'], u['describe']),
             'Checkout identity differs')
        for row in inputs['submodules']:
            sub = source['submodules'][row['path']]
            need(sub['head'] == row['commit'] and sub.get('tree') == row.get('tree'), 'Submodule differs: ' + row['path'])
        record['checks']['checkoutIdentity'] = True

    cargo = load(folder, 'CARGO-RESOLUTION.json', required=False)
    if cargo is not None:
        need(cargo['matchesReconstruction'] is True and cargo['observedLockSHA256'] == inputs['cargo']['lockSHA256'], 'Cargo resolution differs')
        record['checks']['cargoResolutionReproduced'] = True

    notices = load(folder, 'NOTICES.json', required=False)
    if notices is not None:
        pinned = {n['file']: n['sha256'] for n in inputs['notices']['retained']}
        need({r['file']: r['retainedSHA256'] for r in notices['retained']} == pinned, 'Retained notice set differs')
        observed = [r for r in notices['retained'] if r['observedInThisBuild']]
        need(len(observed) == 7 and all(r['matchesRetained'] for r in observed), 'WASI notice bodies differ')
        for row in notices['discovered']:
            body = folder / 'notices' / row['root'] / row['member']
            need(body.is_file() and sha256(body) == row['sha256'], 'Discovered notice body differs: ' + row['member'])
        record['checks']['notices'] = {'retained': len(notices['retained']), 'observedEqual': len(observed),
                                       'discovered': len(notices['discovered'])}

    window = load(folder, 'WINDOW.json', required=False)
    if window is not None:
        b = inputs['budget']
        need(window['jobDeadlineEpoch'] == window['jobStartEpoch'] - b['setupAllowanceSeconds'] + b['jobMinutes'] * 60, 'Job deadline arithmetic')
        need(window['windowEndEpoch'] == window['jobDeadlineEpoch'] - b['finalizationReserveSeconds'], 'Window arithmetic')
        need(result.get('window') == window, 'Result window differs')
        record['window'] = window

    cleanup = load(folder, 'CLEANUP.json', required=False)
    record['cleanup'] = cleanup
    record['countsAfterCleanup'] = bool(result['measurement'].get('counts') is True and cleanup and cleanup.get('withinCleanupReserve') is True)

    outputs = load(folder, 'OUTPUTS.json', required=False)
    if outputs is not None:
        record['outputs'] = {k: outputs[k] for k in ('archive', 'completeness', 'embeddedCratesMatchPublisher')}
        record['outputs']['comparison'] = {k: v for k, v in outputs['comparison'].items() if not k.startswith('only') or k.endswith('Count')}
    record['ninjaProgress'] = result.get('ninjaProgress')
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('artifact', type=Path)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--run', required=True)
    parser.add_argument('--attempt', required=True)
    parser.add_argument('--head', required=True)
    args = parser.parse_args()
    record = verify(args.artifact, json.loads(args.inputs.read_bytes()), args.run, args.attempt, args.head)
    print(json.dumps(record, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
