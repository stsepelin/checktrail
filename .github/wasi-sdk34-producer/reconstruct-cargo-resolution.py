"""Reconstruct the unlocked `cargo install wasm-component-ld@0.5.30` resolution.

The original WASI SDK 34 arm64-macos job ran that command without `--locked`
(cmake/wasi-sdk-toolchain.cmake:276-285 at 5a0bf653), so Cargo resolved the
dependency graph against crates.io at build time and ignored the lock file
packaged in the crate. The job log has expired, so the resolution is rebuilt
here from the crates.io index as it stood during the job: every index entry
is kept only if its `pubtime` is at or before the cut-off, a version yanked
after the cut-off is restored as available, and the selected Cargo resolves
against that filtered local registry. The cut-off is evaluated at both ends of
the original job window; differing results are refused, because then the
actual install moment would decide the graph.

Only Cargo's resolver runs. No crate build script, proc macro or other crate
code is executed: `cargo generate-lockfile` reads manifests and the index.
This is planning-time evidence collection with network access; it is not run
by the producer workflow.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tarfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT_CRATE = 'wasm-component-ld'
ROOT_VERSION = '0.5.30'
# WebAssembly/wasi-sdk run 32770691650, job 97570129091 ("Build arm64-macos").
WINDOW = ('2026-08-24T19:52:56Z', '2026-08-24T21:26:57Z')
INDEX = 'https://index.crates.io/'
STATIC = 'https://static.crates.io/crates/'
API = 'https://crates.io/api/v1/crates/'
AGENT = 'checktrail-evidence-client'
MAX_BODY = 64 * 1024 ** 2


def need(value, message):
    if not value:
        raise ValueError(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch(url, pause=0.0):
    request = urllib.request.Request(url, headers={'User-Agent': AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read(MAX_BODY + 1)
                need(len(body) <= MAX_BODY, 'Response bound: ' + url)
                time.sleep(pause)
                return body
        except urllib.error.HTTPError as error:
            if error.code == 404:
                raise
            if attempt == 3:
                raise
        except urllib.error.URLError:
            if attempt == 3:
                raise
        time.sleep(2 ** attempt)


def index_path(name):
    name = name.lower()
    if len(name) <= 2:
        return str(len(name)) + '/' + name
    if len(name) == 3:
        return '3/' + name[0] + '/' + name
    return name[:2] + '/' + name[2:4] + '/' + name


def parse_time(text):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.strptime(text[:19], '%Y-%m-%dT%H:%M:%S'))


def closure(work, extra=(), seen=None):
    """Fetch the index files reachable through mandatory dependencies.

    Optional dependencies are fetched only when Cargo reports that it needs
    one (see `resolve`). Today's index bytes are hashed so the snapshot is named."""
    raw = work / 'index-raw'
    raw.mkdir(parents=True, exist_ok=True)
    pending = [ROOT_CRATE, *extra]
    seen = {} if seen is None else seen
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        cached = raw / name
        body = cached.read_bytes() if cached.exists() else fetch(INDEX + index_path(name))
        if not cached.exists():
            cached.write_bytes(body)
        rows = [json.loads(line) for line in body.splitlines() if line.strip()]
        need(rows and all(r['name'].lower() == name.lower() for r in rows), 'Index file identity: ' + name)
        seen[name] = {'rows': rows, 'sha256': sha256(body), 'bytes': len(body)}
        for row in rows:
            # Cargo never resolves another package's dev-dependencies, and a
            # version published after the window cannot be selected. A name
            # this walk omits but Cargo needs fails resolution loudly.
            if (row.get('pubtime') or '') > WINDOW[1]:
                continue
            for dep in row['deps']:
                if dep.get('registry') or dep.get('kind') == 'dev' or dep.get('optional'):
                    continue
                target = dep.get('package') or dep['name']
                if target not in seen:
                    pending.append(target)
    return seen


def yank_actions(name, version, cache):
    key = name + '@' + version
    if key not in cache:
        body = json.loads(fetch(API + urllib.parse.quote(name) + '/' + urllib.parse.quote(version), pause=1.0))
        cache[key] = [{'action': a['action'], 'time': parse_time(a['time'])} for a in body['version'].get('audit_actions', [])]
        cache[key + '#created'] = parse_time(body['version']['created_at'])
    return cache[key]


def yanked_at(actions, cutoff):
    state = False
    for action in sorted(actions, key=lambda a: a['time']):
        if action['time'] > cutoff:
            break
        if action['action'] == 'yank':
            state = True
        elif action['action'] == 'unyank':
            state = False
    return state


def filtered_registry(index, cutoff, directory, restore):
    if directory.exists():
        shutil.rmtree(directory)
    (directory / 'index').mkdir(parents=True)
    kept = 0
    restored = []
    for name, value in sorted(index.items()):
        lines = []
        for row in value['rows']:
            published = row.get('pubtime')
            need(published is not None, 'Index entry without pubtime: ' + row['name'] + '@' + row['vers'])
            if published > cutoff:
                continue
            row = dict(row)
            if row['yanked'] and row['name'] + '@' + row['vers'] in restore:
                row['yanked'] = False
                restored.append(row['name'] + '@' + row['vers'])
            lines.append(json.dumps(row, separators=(',', ':')))
        if lines:
            target = directory / 'index' / index_path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('\n'.join(lines) + '\n')
            kept += len(lines)
    return {'entries': kept, 'yankedAfterCutoffRestored': sorted(restored)}


def version_key(text):
    core = text.split('+', 1)[0].split('-', 1)[0]
    return tuple(int(x) for x in core.split('.'))


def compatible(a, b):
    """Cargo caret compatibility: same leftmost non-zero component."""
    for x, y in zip(a, b):
        if x != y:
            return False
        if x != 0:
            return True
    return True


def yank_candidates(index, lock, cutoff):
    """Currently yanked versions that would outrank a selected version in its
    compatible series if they were still available at the cut-off."""
    rows = []
    for package in lock_packages(lock):
        if 'source' not in package:
            continue
        chosen = version_key(package['version'])
        for row in index[package['name']]['rows']:
            if row['yanked'] and row['pubtime'] <= cutoff and '-' not in row['vers'].split('+', 1)[0]:
                key = version_key(row['vers'])
                if key > chosen and compatible(key, chosen):
                    rows.append((row['name'], row['vers']))
    return sorted(set(rows))


def unpack_root(crate, destination):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    prefix = ROOT_CRATE + '-' + ROOT_VERSION + '/'
    with tarfile.open(crate, 'r:gz') as archive:
        for member in archive.getmembers():
            need(member.name.startswith(prefix) and '..' not in member.name.split('/'), 'Crate member path')
            need(member.isfile() or member.isdir(), 'Crate member kind')
            relative = member.name[len(prefix):]
            if not relative:
                continue
            target = destination / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
    packaged = destination / 'Cargo.lock'
    packaged_hash = sha256(packaged.read_bytes()) if packaged.exists() else None
    if packaged.exists():
        packaged.unlink()
    return packaged_hash


MISSING = re.compile(r'no matching package named `([^`]+)` found')


def resolve(cargo, rustc, work, index, cutoff, crate, audit, extra_env=None):
    """Resolve; fetch any index file Cargo names as missing, and restore any
    outranking version that was yanked only after the cut-off, until stable."""
    restore, checked = set(), {}
    for _ in range(400):
        lock, stats, packaged, output = resolve_once(cargo, rustc, work, index, cutoff, crate, restore, extra_env)
        if lock is not None:
            pending = [c for c in yank_candidates(index, lock, cutoff) if c[0] + '@' + c[1] not in checked]
            if not pending:
                stats['yankCandidatesChecked'] = checked
                return lock, stats, packaged
            for name, version in pending:
                yanked = yanked_at(yank_actions(name, version, audit), cutoff)
                checked[name + '@' + version] = 'yanked-at-cutoff' if yanked else 'available-at-cutoff'
                if not yanked:
                    restore.add(name + '@' + version)
            continue
        missing = MISSING.search(output)
        need(missing is not None and missing.group(1) not in index, 'cargo generate-lockfile failed: ' + output[-2000:])
        closure(work, [missing.group(1)], index)
    raise ValueError('Resolution did not converge')


def resolve_once(cargo, rustc, work, index, cutoff, crate, restore, extra_env=None):
    label = cutoff.replace(':', '') + ('-msrv-allow' if extra_env else '')
    registry = work / ('registry-' + label)
    stats = filtered_registry(index, cutoff, registry, restore)
    root = work / ('root-' + label)
    packaged = unpack_root(crate, root)
    home = work / ('cargo-home-' + label)
    if home.exists():
        shutil.rmtree(home)
    home.mkdir()
    (home / 'config.toml').write_text(
        '[source.crates-io]\nreplace-with = "snapshot"\n[source.snapshot]\nlocal-registry = ' + json.dumps(str(registry)) + '\n')
    # Cargo merges .cargo/config from every ancestor of its working directory;
    # one there could redirect sources or wrap rustc, so none may exist.
    for folder in [root, *root.parents]:
        for name in ('config', 'config.toml'):
            need(not (folder / '.cargo' / name).exists(), 'Cargo configuration in an ancestor: ' + str(folder))
    environment = {'PATH': '/usr/bin:/bin', 'HOME': str(home), 'CARGO_HOME': str(home), 'RUSTC': str(rustc),
                   'CARGO_NET_OFFLINE': 'true', 'CARGO_TERM_COLOR': 'never', **(extra_env or {})}
    result = subprocess.run([str(cargo), 'generate-lockfile', '--offline'], cwd=root, env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    if result.returncode != 0:
        return None, stats, packaged, result.stdout.decode(errors='replace')
    return (root / 'Cargo.lock').read_bytes(), stats, packaged, ''



def lock_packages(lock):
    packages = []
    current = None
    for line in lock.decode().splitlines():
        if line == '[[package]]':
            current = {}
            packages.append(current)
        elif current is not None and ' = ' in line and not line.startswith(' '):
            key, value = line.split(' = ', 1)
            if value.startswith('"'):
                current[key] = json.loads(value)
    return packages


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--cargo', required=True, type=Path)
    parser.add_argument('--rustc', required=True, type=Path)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--lock-out', required=True, type=Path)
    parser.add_argument('--evidence-out', required=True, type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    resolver = subprocess.run([str(args.cargo), '--version'], stdout=subprocess.PIPE, env={'PATH': '/usr/bin:/bin', 'RUSTC': str(args.rustc)}, check=True).stdout.decode().strip()
    need(resolver.startswith('cargo 1.96.0 '), 'Resolution must use the original image cargo 1.96.0: ' + resolver)
    index = closure(work)
    root_rows = [r for r in index[ROOT_CRATE]['rows'] if r['vers'] == ROOT_VERSION]
    need(len(root_rows) == 1 and root_rows[0]['pubtime'] <= WINDOW[0], 'Root crate must exist before the window')
    crate = work / (ROOT_CRATE + '-' + ROOT_VERSION + '.crate')
    if not crate.exists():
        crate.write_bytes(fetch(STATIC + ROOT_CRATE + '/' + ROOT_CRATE + '-' + ROOT_VERSION + '.crate'))
    need(sha256(crate.read_bytes()) == root_rows[0]['cksum'], 'Root crate checksum differs from the index')
    audit_file = work / 'audit-cache.json'
    audit = json.loads(audit_file.read_text()) if audit_file.exists() else {}
    results = {}
    for cutoff in WINDOW:
        results[cutoff] = resolve(args.cargo, args.rustc, work, index, cutoff, crate, audit)
        audit_file.write_text(json.dumps(audit, sort_keys=True, indent=1))
    locks = {cutoff: value[0] for cutoff, value in results.items()}
    need(locks[WINDOW[0]] == locks[WINDOW[1]], 'Resolution differs across the original job window')
    lock = locks[WINDOW[0]]
    # The crate is edition 2024 (rust-version 1.85.0), so Cargo 1.96 prefers
    # MSRV-compatible versions. `cargo install` may judge compatibility by the
    # running rustc instead; with the preference disabled the graph must not move.
    ignoring_msrv = resolve(args.cargo, args.rustc, work, index, WINDOW[0], crate, audit, {'CARGO_RESOLVER_INCOMPATIBLE_RUST_VERSIONS': 'allow'})[0]
    need(ignoring_msrv == lock, 'Resolution depends on the MSRV preference')
    packages = lock_packages(lock)
    selected = []
    for package in packages:
        name, version = package['name'], package['version']
        actions = yank_actions(name, version, audit)
        created = audit[name + '@' + version + '#created']
        need(created <= WINDOW[0], 'Selected version published after the window start: ' + name + '@' + version)
        need(not yanked_at(actions, WINDOW[0]) and not yanked_at(actions, WINDOW[1]), 'Selected version was yanked during the window: ' + name + '@' + version)
        row = {'name': name, 'version': version, 'checksum': package.get('checksum'), 'publishedAt': created, 'yankActions': actions}
        if 'source' in package:
            stored = work / 'crates' / (name + '-' + version + '.crate')
            stored.parent.mkdir(exist_ok=True)
            if not stored.exists():
                stored.write_bytes(fetch(STATIC + name + '/' + name + '-' + version + '.crate'))
            body = stored.read_bytes()
            need(sha256(body) == package['checksum'], 'Downloaded crate differs from its lock checksum: ' + name)
            row['bytes'] = len(body)
        else:
            row.update(checksum=root_rows[0]['cksum'], bytes=crate.stat().st_size, root=True)
        selected.append(row)
    audit_file.write_text(json.dumps(audit, sort_keys=True, indent=1))
    # Any candidate published inside the window would make the install moment matter.
    inside = sorted(r['name'] + '@' + r['vers'] for v in index.values() for r in v['rows']
                    if r.get('pubtime') and WINDOW[0] < r['pubtime'] <= WINDOW[1])
    args.lock_out.write_bytes(lock)
    evidence = {
        'schemaVersion': 1,
        'command': 'cargo install --root <build>/wasm-component-ld --target=aarch64-apple-darwin wasm-component-ld@0.5.30',
        'commandSource': 'WebAssembly/wasi-sdk 5a0bf653 cmake/wasi-sdk-toolchain.cmake:269-287; RUST_TARGET from .github/workflows/main.yml:46-52,97-106',
        'originalJobWindow': {'start': WINDOW[0], 'end': WINDOW[1], 'run': 32770691650, 'job': 97570129091},
        'originalJobLogAvailable': False,
        'resolverCargo': resolver,
        'rootCrate': {'name': ROOT_CRATE, 'version': ROOT_VERSION, 'sha256': root_rows[0]['cksum'], 'publishedAt': root_rows[0]['pubtime'],
                      'packagedLockSHA256': results[WINDOW[0]][2], 'packagedLockUsed': False},
        'indexSnapshot': {'source': INDEX, 'files': len(index),
                          'filesSHA256': sha256(json.dumps({k: v['sha256'] for k, v in sorted(index.items())}, sort_keys=True).encode())},
        'filteredRegistry': {cutoff: value[1] for cutoff, value in results.items()},
        'publishedInsideWindow': inside,
        'resolvedLockSHA256': sha256(lock),
        'resolvedPackages': len(packages),
        'selected': selected,
        'identicalAtBothWindowEnds': True,
        'identicalWithMsrvPreferenceDisabled': True,
    }
    args.evidence_out.write_text(json.dumps(evidence, sort_keys=True, indent=2) + '\n')
    print(json.dumps({'packages': len(packages), 'lockSHA256': sha256(lock), 'insideWindow': len(inside)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
