"""WASI SDK 34 arm64-macos original producer controller (manual operator run).

Importing this module, the synthetic controls and pin generation execute no
upstream code. Only `run`, started by the manual workflow, executes the
original upstream commands: `ci/build.sh` and then `ci/merge-artifacts.sh`,
sequentially in one hosted job, as the runner account under owned-process
supervision. Executed upstream code is not sandboxed.
"""
import argparse, hashlib, importlib.util, json, os, pwd, re, selectors, shutil, signal, stat, subprocess, sys, tarfile, time, urllib.error, urllib.request, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REUSED = {
    # Byte-identical copies of the Rust 1.98 carrier's owned-process lifecycle
    # and the Tree-sitter carrier's Git tree proof; the npm controls compare them.
    'process_supervisor.py': 'c3ad47c07f0c55eb5f623851c2759b52e92a96ef54328ae457bdce998bc28459',
    'git_source_root_proof.py': 'be8fad6e264ee4ec82e734648b2b8fdc6de0efa5ec9fd394c3cf09e39f9b3e16',
}
GIB = 1024 ** 3
AGENT = 'checktrail-producer-client'
PREFIX = 'checktrail-wasi34-'
NOTICE_NAME = re.compile(r'^(LICEN[CS]E|COPYING|COPYRIGHT|NOTICE|UNLICENSE|Copyright|AUTHORS)([._-].*)?$', re.I)
# The publisher compiled from Cargo's registry cache; the rebuild compiles from
# the reconstructed directory source. Both name each crate as <name>-<version>.
EMBEDDED_CRATE = re.compile(rb'(?:index\.crates\.io-[0-9a-f]{16}|/vendor)/([A-Za-z0-9_-]+-[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.+-]*)?)/')


class Refusal(ValueError):
    pass


def need(value, message):
    if not value:
        raise Refusal(message)


def load(name):
    path = HERE / 'reused' / name
    need(hashlib.sha256(path.read_bytes()).hexdigest() == REUSED[name], 'Reused primitive differs: ' + name)
    spec = importlib.util.spec_from_file_location('wasi34_' + name[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


P = load('process_supervisor.py')
G = load('git_source_root_proof.py')


def digest(path, deadline=None):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while True:
            need(deadline is None or time.monotonic() < deadline, 'Hashing deadline')
            body = stream.read(1024 * 1024)
            if not body:
                break
            h.update(body)
    return h.hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    P.atomic_json(path, value, mode=0o644)


# ---------------------------------------------------------------- budget


def budget(inputs, job_start, now):
    """Fix the original command window from the job clock before it starts.

    The job limit includes setup before the first step, preparation, the
    original commands, capture, upload and cleanup. The window for the original
    commands is what remains after preparation and the declared finalization
    reserve; a command still running at its end is the measured exhaustion.
    """
    b = inputs['budget']
    need(b['jobMinutes'] <= 300, 'Job limit must stay inside the five-hour budget')
    reserve = sum(b['reserveSeconds'].values())
    need(reserve == b['finalizationReserveSeconds'], 'Reserve parts must add up to the declared reserve')
    need(0 <= now - job_start <= b['preparationCeilingSeconds'], 'Preparation exceeded its ceiling or the job clock is wrong')
    job_deadline = job_start - b['setupAllowanceSeconds'] + b['jobMinutes'] * 60
    window_end = job_deadline - reserve
    need(window_end - now >= b['minimumWindowSeconds'], 'No admissible original command window remains')
    return {'jobStartEpoch': job_start, 'setupAllowanceSeconds': b['setupAllowanceSeconds'], 'jobDeadlineEpoch': job_deadline,
            'finalizationReserveSeconds': reserve, 'reserveSeconds': b['reserveSeconds'], 'preparationSeconds': now - job_start,
            'windowStartEpoch': now, 'windowEndEpoch': window_end, 'windowSeconds': window_end - now}


# ---------------------------------------------------------------- inputs


def validate_inputs(inputs, lock_bytes):
    need(inputs['schemaVersion'] == 1 and inputs['selection'] == 'wasi-sdk-34.0-arm64-macos', 'Input profile identity')
    need(hashlib.sha256(lock_bytes).hexdigest() == inputs['cargo']['lockSHA256'], 'Reconstructed Cargo.lock differs from its pin')
    locked = lock_packages(lock_bytes)
    root = inputs['cargo']['root']
    crates = {(c['name'], c['version']): c['checksum'] for c in inputs['cargo']['crates']}
    need(all(re.fullmatch('[0-9a-f]{64}', v or '') for v in crates.values()), 'Every crate needs a registry checksum')
    roots = [p for p in locked if 'source' not in p]
    need([(p['name'], p['version']) for p in roots] == [(root['name'], root['version'])], 'The lock root must be the installed crate')
    need(crates.get((root['name'], root['version'])) == root['sha256'], 'Root crate must be vendored with its registry checksum')
    registry = {(p['name'], p['version']): p.get('checksum') for p in locked if 'source' in p}
    need(all(p['source'] == 'registry+https://github.com/rust-lang/crates.io-index' for p in locked if 'source' in p), 'Only crates.io sources')
    need(registry == {k: v for k, v in crates.items() if k != (root['name'], root['version'])}, 'Vendored crate set must equal the reconstructed lock')
    embedded = set(inputs['cargo']['embeddedInPublisherBinary'])
    need(embedded <= {n + '-' + v for n, v in crates}, 'Reconstruction must contain every crate the publisher binary embeds')
    ids = [r['id'] for r in downloads(inputs)]
    need(len(ids) == len(set(ids)), 'Duplicate download identity')
    for row in downloads(inputs):
        need(row['url'].startswith('https://') and row['bytes'] > 0 and re.fullmatch('[0-9a-f]{64}', row['sha256']), 'Download pin shape: ' + row['id'])
    notices = inputs['notices']['retained']
    need(len(notices) == 11 and len({n['file'] for n in notices}) == 11, 'All 11 retained notices stay in custody')
    return locked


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


def downloads(inputs):
    rows = [dict(r) for r in inputs['tools']] + [dict(r) for r in inputs['externalProjectArchives']] + [dict(r) for r in inputs['sourceArchives']]
    rows.append(dict(inputs['selectedArtifact'], id='publisher-artifact'))
    for crate in inputs['cargo']['crates']:
        rows.append({'id': 'crate:' + crate['name'] + '@' + crate['version'], 'url': crate['url'], 'bytes': crate['bytes'], 'sha256': crate['checksum']})
    return rows


def fetch(row, destination, deadline):
    need(not os.path.lexists(destination), 'Fresh download target required')
    request = urllib.request.Request(row['url'], headers={'User-Agent': AGENT})
    for attempt in range(3):
        try:
            h, total = hashlib.sha256(), 0
            with urllib.request.urlopen(request, timeout=120) as response, open(destination, 'xb') as out:
                while True:
                    need(time.monotonic() < deadline, 'Acquisition deadline')
                    body = response.read(1024 * 1024)
                    if not body:
                        break
                    total += len(body)
                    need(total <= row['bytes'], 'Download exceeds pinned size: ' + row['id'])
                    h.update(body)
                    out.write(body)
            need(total == row['bytes'] and h.hexdigest() == row['sha256'], 'Download identity differs: ' + row['id'])
            return {'id': row['id'], 'bytes': total, 'sha256': row['sha256'], 'attempts': attempt + 1}
        except (OSError, urllib.error.URLError) as error:
            if os.path.lexists(destination):
                os.unlink(destination)
            if attempt == 2:
                raise Refusal('Download failed: ' + row['id'] + ': ' + type(error).__name__)
            time.sleep(5 * (attempt + 1))


def safe_relative(name):
    need(isinstance(name, str) and name and not name.startswith('/') and '\\' not in name and '\0' not in name, 'Unsafe archive path')
    parts = [p for p in name.split('/') if p not in ('', '.')]
    need(parts and '..' not in parts, 'Unsafe archive path component')
    return parts


def no_link_ancestor(destination, relative):
    """Refuse a write whose path passes through an extracted symlink, so a
    member can never land outside the extraction root through an earlier link."""
    current = destination
    for part in relative[:-1]:
        current = current / part
        need(not current.is_symlink(), 'Archive write through a link refused')


def extract_tar(archive, destination, prefix, strip=1, component=None):
    """Extract regular files, directories and contained symlinks only."""
    destination.mkdir(parents=True, exist_ok=True)
    count = 0
    with tarfile.open(archive, 'r:*') as opened:
        for member in opened:
            parts = safe_relative(member.name)
            need(parts[0] == prefix, 'Archive prefix differs: ' + member.name)
            if component is not None:
                # Each Rust component carries its own installer manifest.in.
                if len(parts) < 3 or parts[1] != component or parts[2] == 'manifest.in':
                    continue
            relative = parts[strip:]
            if not relative:
                continue
            target = destination.joinpath(*relative)
            need(not member.mode & 0o7000 and not member.issparse(), 'Privileged or sparse archive member')
            no_link_ancestor(destination, relative + [''])
            if member.isdir():
                need(not target.is_symlink(), 'Archive directory over a link refused')
                target.mkdir(parents=True, exist_ok=True)
                continue
            no_link_ancestor(destination, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            if member.issym():
                link = member.linkname
                need(link and not link.startswith('/'), 'Absolute archive link')
                resolved = os.path.normpath(os.path.join(os.path.dirname(str(target)), link))
                need(resolved == str(destination) or resolved.startswith(str(destination) + '/'), 'Archive link escapes')
                os.symlink(link, target)
            else:
                need(member.isfile(), 'Special archive member: ' + member.name)
                with opened.extractfile(member) as source, open(target, 'xb') as out:
                    shutil.copyfileobj(source, out, 1024 * 1024)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
            count += 1
    need(count > 0, 'Archive selection is empty: ' + archive.name)
    return count


def extract_zip(archive, destination):
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as opened:
        for info in opened.infolist():
            parts = safe_relative(info.filename)
            need(not stat.S_ISLNK(info.external_attr >> 16), 'Zip symlink refused')
            target = destination.joinpath(*parts)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with opened.open(info) as source, open(target, 'xb') as out:
                shutil.copyfileobj(source, out)
            target.chmod(0o755)


def materialize_tools(inputs, archives, prefix):
    for row in inputs['tools']:
        m = row['materialization']
        archive = archives[row['id']]
        if m['kind'] == 'zip':
            extract_zip(archive, prefix / m['destination'])
        else:
            extract_tar(archive, prefix / m['destination'], row['archivePrefix'], m.get('strip', 1), m.get('component'))
    paths = [prefix / p for p in inputs['toolPath']]
    for path in paths:
        need(path.is_dir(), 'Tool path missing after materialization: ' + str(path))
    return paths


def materialize_vendor(crates, archives, vendor):
    """Directory source with exactly the reconstructed crate set."""
    vendor.mkdir(parents=True)
    for crate in crates:
        name = crate['name'] + '-' + crate['version']
        extract_tar(archives['crate:' + crate['name'] + '@' + crate['version']], vendor / name, name)
        (vendor / name / '.cargo-checksum.json').write_text(json.dumps({'files': {}, 'package': crate['checksum']}))
    return sorted(p.name for p in vendor.iterdir())


def cargo_config(vendor):
    return ('[source.crates-io]\nreplace-with = "reconstructed-2026-08-24"\n'
            '[source.reconstructed-2026-08-24]\ndirectory = ' + json.dumps(str(vendor)) + '\n[net]\noffline = true\n')


def archive_git_tree(archive, prefix, gitlinks):
    """Git tree of a pinned source archive, with its submodule gitlinks added.

    Directories carry no Git identity, so the empty submodule directories in a
    GitHub archive drop out and each pinned gitlink takes their place."""
    entries = {}
    with tarfile.open(archive, 'r:*') as opened:
        for member in opened:
            parts = safe_relative(member.name)
            need(parts[0] == prefix, 'Source archive prefix differs')
            relative = '/'.join(parts[1:])
            if not relative or member.isdir() or member.type == tarfile.XGLTYPE:
                continue
            if member.issym():
                entries[relative] = ('120000', G.git_blob(member.linkname.encode('utf-8', 'surrogateescape')))
            else:
                need(member.isfile(), 'Source archive special member')
                entries[relative] = ('100755' if member.mode & 0o111 else '100644', G.git_blob(opened.extractfile(member).read()))
    for path, commit in gitlinks.items():
        need(path not in entries, 'Gitlink collides with an archive file')
        entries[path] = ('160000', commit)
    return G.git_tree(entries)


# ---------------------------------------------------------------- phases


class Stop(Exception):
    """A runner signal; raised inside the active phase so its group is torn down."""


def leader_exited(process, timeout=5):
    """Whether the Popen leader has exited, read from process state without
    reaping it: the unreaped leader is what authorizes signalling its group.
    None means the process table could not be read, which a loaded runner can
    cause; the caller decides what an unknown state may not be credited as."""
    if process.returncode is not None:
        return True
    try:
        rows = [r for r in P.owned_group_frame(process.pid, timeout=timeout)['members'] if r['pid'] == process.pid]
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return not rows or rows[0]['state'].startswith('Z')


def session_survivors(sid, uids, seconds=5.0):
    """Live processes still in the phase's session after group cleanup.

    A tool can move work into another process group without leaving the
    session; the reused cleanup sees only the launch group. Membership is read
    with getsid() for processes of the allowed accounts only, so unrelated
    processes of the shared runner account are never attributed to the phase."""
    end = time.monotonic() + seconds
    while True:
        survivors = []
        query = subprocess.run(['/bin/ps', '-axo', 'pid=,uid=,stat='], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5)
        need(query.returncode == 0 and len(query.stdout) <= 2 * 1024 ** 2, 'Process query failed or exceeded its bound')
        for line in query.stdout.decode().splitlines():
            fields = line.split()
            if len(fields) != 3 or int(fields[1]) & 0xffffffff not in uids or fields[2].startswith('Z') or int(fields[0]) == os.getpid():
                continue
            try:
                if os.getsid(int(fields[0])) == sid:
                    survivors.append(int(fields[0]))
            except (ProcessLookupError, PermissionError):
                continue
        if not survivors or time.monotonic() >= end:
            return survivors
        time.sleep(0.2)


def run_phase(capture, name, argv, env, cwd, deadline, account=None, log_limit=256 * 1024 ** 2, poll=1.0, limits=P.child_limits,
              grace=5.0, phases=None):
    """Run one command in its own session and process group.

    The outcome is decided by the leader, not by its output pipe: a descendant
    holding stdout open neither turns an exit into a cutoff nor keeps the phase
    alive past `grace` seconds after the leader exits. A leader still running
    at the deadline is the cutoff. The group is torn down through the reused
    owned-group cleanup, and a phase whose cleanup is not proved complete is
    refused after its receipt is written.
    """
    need(re.fullmatch('[a-z][a-z0-9-]{0,63}', name), 'Fixed phase name')
    log = capture / (name + '.log')
    need(not os.path.lexists(log), 'Fresh phase log')
    need(time.time() < deadline, 'Window expired before ' + name + ' could start')
    allowed = {os.getuid()}
    launch = list(argv)
    if account is not None:
        allowed.add(account['uid'])
        launch = ['/usr/bin/sudo', '-n', '-u', account['name'], '/usr/bin/env', '-i', *[k + '=' + v for k, v in sorted(env.items())], *argv]
    started = time.time()
    record = {'phase': name, 'argv': list(argv), 'cwd': str(cwd), 'account': account['name'] if account else None,
              'startedEpoch': started, 'deadlineEpoch': deadline, 'outcome': None, 'exitCode': None}
    process = subprocess.Popen(launch, cwd=cwd, env=env if account is None else {'PATH': '/usr/bin:/bin'}, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=limits)
    record['pid'] = process.pid
    selector = selectors.DefaultSelector()
    selector.register(process.stdout, selectors.EVENT_READ)
    written, stop, exited_at = 0, None, None
    try:
        with log.open('xb') as stream:
            while selector.get_map():
                now = time.time()
                if exited_at is None and leader_exited(process) is True:
                    exited_at = now
                if exited_at is not None and now - exited_at >= grace:
                    record['outputHeldAfterLeaderExit'] = True
                    break
                if now >= deadline:
                    if exited_at is None:
                        state = leader_exited(process)
                        record['leaderStateAtDeadline'] = {True: 'exited-after', False: 'running', None: 'unknown'}[state]
                        record['outcome'] = 'deadline-reached-while-running'
                    break
                for key, _ in selector.select(timeout=max(0.0, min(poll, deadline - time.time()))):
                    body = os.read(key.fileobj.fileno(), 65536)
                    if not body:
                        selector.unregister(key.fileobj)
                        continue
                    keep = body[:max(0, log_limit - written)]
                    stream.write(keep)
                    written += len(body)
            stream.flush()
            os.fsync(stream.fileno())
        if record['outcome'] is None and exited_at is None:
            while time.time() < deadline:
                if leader_exited(process) is True:
                    exited_at = time.time()
                    break
                time.sleep(max(0.0, min(poll, 0.2, deadline - time.time())))
        # An exit is credited to the window only if it was observed inside it.
        if record['outcome'] is None and (exited_at is None or exited_at > deadline):
            record['outcome'] = 'deadline-reached-while-running'
            if exited_at is None:
                state = leader_exited(process)
                record['leaderStateAtDeadline'] = {True: 'exited-after', False: 'running', None: 'unknown'}[state]
            else:
                record['leaderStateAtDeadline'] = 'exited-after'
        record['leaderExitObservedEpoch'] = exited_at
    except BaseException as error:
        stop = error
        record['outcome'] = 'interrupted'
        record['interruption'] = type(error).__name__
    finally:
        selector.close()
        record['ownedProcessCleanup'] = P.cleanup_owned(process, allowed, seconds=10)
        process.stdout.close()
        try:
            record['sessionSurvivors'] = session_survivors(process.pid, allowed)
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            record['sessionSurvivors'] = None
            record['sessionObservationError'] = type(error).__name__
        if record['sessionSurvivors'] != []:
            record['ownedProcessCleanup'] = dict(record['ownedProcessCleanup'], complete=False)
        record['exitCode'] = process.returncode
        if record['outcome'] is None:
            # The leader exited; cleanup reaped it and now holds its status.
            record['outcome'] = 'unknown' if process.returncode is None else 'exited-zero' if process.returncode == 0 else 'exited-nonzero'
        record.update(endedEpoch=time.time(), elapsedSeconds=time.time() - started, logBytesObserved=written,
                      logBytesRetained=min(written, log_limit), log=P.physical_file(log))
        write_json(capture / (name + '.json'), record)
        if phases is not None:
            phases[name] = summary(record)
    if stop is not None:
        raise stop
    need(record['ownedProcessCleanup']['complete'], 'Owned process cleanup incomplete after ' + name)
    need(record['outcome'] != 'unknown', 'Leader exit status unknown after ' + name)
    return record


def install_signal_stop():
    received = []

    def stopped(number, _frame):
        received.append(number)
        if len(received) == 1:
            raise Stop('Runner signal ' + str(number))
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, stopped)
    return received


# ---------------------------------------------------------------- custody


def notice_custody(inputs, roots, capture):
    """Bind each retained notice body to the original input this build reads.

    The four Binaryen notices are not inputs of this build; they stay in
    custody by hash and are attributed to Binaryen (B1)."""
    rows = []
    for notice in inputs['notices']['retained']:
        row = {'file': notice['file'], 'retainedSHA256': notice['sha256'], 'owner': notice['owner']}
        if notice['owner'] != 'A08':
            row.update(observedInThisBuild=False, reason='not an input of the WASI SDK 34 build')
        else:
            path = roots[notice['root']] / notice['member']
            need(path.is_file() and not path.is_symlink(), 'Original notice missing: ' + notice['file'])
            body = path.read_bytes()
            row.update(observedInThisBuild=True, root=notice['root'], member=notice['member'], observedBytes=len(body),
                       observedSHA256=hashlib.sha256(body).hexdigest())
            row['matchesRetained'] = row['observedSHA256'] == notice['sha256'] and len(body) == notice['bytes']
        rows.append(row)
    need(all(r['matchesRetained'] for r in rows if r['observedInThisBuild']), 'A retained WASI notice differs from its original input')
    discovered = []
    target = capture / 'notices'
    for selector in inputs['notices']['discoverIn']:
        base = roots[selector['root']]
        for folder in sorted(base.glob(selector['glob'])) if selector['glob'] != '.' else [base]:
            if not folder.is_dir():
                continue
            for item in sorted(folder.iterdir()):
                if item.is_file() and not item.is_symlink() and NOTICE_NAME.match(item.name) and item.stat().st_size <= 1024 * 1024:
                    relative = item.relative_to(base).as_posix()
                    body = item.read_bytes()
                    out = target / selector['root'] / relative
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(body)
                    out.chmod(0o644)
                    discovered.append({'root': selector['root'], 'member': relative, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()})
    result = {'retained': rows, 'retainedCount': len(rows), 'discovered': discovered, 'discoveredBodiesRetained': True,
              'completeNoticeClosureClaimed': False}
    write_json(capture / 'NOTICES.json', result)
    return result


# ---------------------------------------------------------------- outputs


def member_inventory(archive, deadline):
    rows, embedded = [], None
    with tarfile.open(archive, 'r:gz') as opened:
        for member in opened:
            need(time.monotonic() < deadline, 'Inventory deadline')
            row = {'path': member.name.rstrip('/'), 'mode': member.mode & 0o7777}
            if member.isdir():
                row['type'] = 'dir'
            elif member.issym():
                row.update(type='symlink', target=member.linkname)
            elif member.islnk():
                row.update(type='hardlink', target=member.linkname)
            elif member.isfile():
                body = opened.extractfile(member).read()
                row.update(type='file', bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
                if member.name.endswith('/bin/wasm-component-ld'):
                    embedded = embedded_crates(body)
            else:
                row['type'] = 'special:' + member.type.decode('latin-1')
            rows.append(row)
    return rows, embedded


def embedded_crates(binary):
    return sorted({m.decode() for m in EMBEDDED_CRATE.findall(binary)})


def compare_inventories(publisher, built):
    a = {r['path']: r for r in publisher}
    b = {r['path']: r for r in built}
    common = sorted(set(a) & set(b))
    same = [p for p in common if a[p] == b[p]]
    return {'publisherMembers': len(a), 'builtMembers': len(b), 'onlyInPublisher': sorted(set(a) - set(b))[:200],
            'onlyInPublisherCount': len(set(a) - set(b)), 'onlyInBuilt': sorted(set(b) - set(a))[:200],
            'onlyInBuiltCount': len(set(b) - set(a)), 'commonMembers': len(common), 'identicalMembers': len(same),
            'samePathSet': set(a) == set(b), 'historicalPublisherByteEqualityClaimed': False}


def stage_finalize(source, artifact):
    """Lay out the one build's `build/dist` as the finalize job downloads it.

    The arm64-macos build makes its own sysroot and compiler-rt, so
    merge-artifacts.sh needs no other job's output; any other dist-* input
    is refused."""
    dist = source / 'build' / 'dist'
    need(dist.is_dir(), 'Original build produced no dist directory')
    others = [p.name for p in source.glob('dist-*')]
    need(not others, 'Cross-job finalize inputs are refused: ' + ','.join(others))
    staged = source / ('dist-' + artifact)
    staged.mkdir()
    names = []
    for item in sorted(dist.iterdir()):
        need(item.is_file() and not item.is_symlink(), 'Unexpected dist entry: ' + item.name)
        shutil.copyfile(item, staged / item.name)
        names.append(item.name)
    need(any(n.startswith('wasi-toolchain-') for n in names), 'Own toolchain artifact missing')
    need(any(n.startswith('wasi-sysroot-') for n in names), 'Own sysroot artifact missing; the finalize would need x86_64-linux')
    need(any(n.startswith('libclang_rt') for n in names), 'Own compiler-rt artifact missing; the finalize would need x86_64-linux')
    return names


def ninja_progress(build, deadline):
    rows = []
    for log in build.rglob('.ninja_log'):
        need(time.monotonic() < deadline, 'Progress capture deadline')
        lines = log.read_bytes().splitlines()
        rows.append({'path': log.relative_to(build).as_posix(), 'entries': max(0, len(lines) - 1)})
        if len(rows) >= 200:
            break
    return sorted(rows, key=lambda r: r['path'])


# ---------------------------------------------------------------- run


def run_context(env):
    need(os.getuid() == 0 and env.get('GITHUB_ACTIONS') == 'true' and env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
         and env.get('RUNNER_ENVIRONMENT') == 'github-hosted', 'Manual hosted operator dispatch required')
    need(env.get('GITHUB_REPOSITORY') == 'stsepelin/checktrail' and re.fullmatch('[0-9a-f]{40}', env.get('GITHUB_SHA', '')), 'Repository/head binding')
    for key in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'CHECKTRAIL_CONTROLLER_UID'):
        need(re.fullmatch('[0-9]+', env.get(key, '')), 'Numeric ' + key)
    return Path('/private/tmp') / (PREFIX + env['GITHUB_RUN_ID'] + '-' + env['GITHUB_RUN_ATTEMPT'])


def host_tools(inputs):
    """Resolve and identify each host tool; a tool with a pinned version is
    refused before the build window when its version line differs."""
    tools = {}
    for name in inputs['hostTools']:
        path = shutil.which(name, path='/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin')
        need(path is not None, 'Host tool unavailable: ' + name)
        version = P.quick([path, '--version'], timeout=30).splitlines()[0]
        expected = inputs['hostToolVersions'].get(name)
        need(expected is None or version == expected, 'Host tool version differs: ' + name + ': ' + version)
        tools[name] = {'path': path, 'version': version, **P.physical_file(path)}
    return tools


def chown(path, account):
    subprocess.run(['/usr/sbin/chown', '-R', str(account['uid']) + ':' + str(account['gid']), str(path)], check=True)


def finalize_environment(env, finalize_bin):
    """The original finalize ran on ubuntu-24.04, whose `tar` is GNU tar 1.35.
    The runner's GNU tar 1.35 stands in for it; the script is unchanged."""
    return dict(env, PATH=str(finalize_bin) + ':' + env['PATH'])


def build_environment(inputs, work, tool_paths, hostbin):
    env = {'PATH': ':'.join([str(p) for p in tool_paths] + [str(hostbin), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
           'HOME': str(work / 'home'), 'TMPDIR': str(work / 'tmp'), 'LANG': 'en_US.UTF-8',
           'DEVELOPER_DIR': inputs['host']['developerDir'], 'CARGO_HOME': str(work / 'cargo-home'),
           'CCACHE_DIR': str(work / 'ccache'), 'GIT_TERMINAL_PROMPT': '0'}
    env.update(inputs['environment'])
    return env


def run(inputs_path, expected_sha, job_start):
    env = dict(os.environ)
    work = run_context(env)
    need(digest(inputs_path) == expected_sha, 'Frozen input profile required')
    inputs = json.loads(inputs_path.read_bytes())
    lock = (HERE / inputs['cargo']['lockFile']).read_bytes()
    validate_inputs(inputs, lock)
    need(not os.path.lexists(work), 'Fresh run namespace required')
    account = pwd.getpwuid(int(env['CHECKTRAIL_CONTROLLER_UID']))
    runner = {'name': account.pw_name, 'uid': account.pw_uid, 'gid': account.pw_gid}
    need(runner['uid'] != 0, 'Original commands run as the runner account, not root')
    work.mkdir(mode=0o755)
    capture = work / 'capture'
    capture.mkdir(mode=0o755)
    write_json(work / 'OWNERSHIP.json', {'selection': inputs['selection'], 'run': env['GITHUB_RUN_ID'], 'attempt': env['GITHUB_RUN_ATTEMPT'],
                                         'head': env['GITHUB_SHA'], 'work': str(work)})
    received = install_signal_stop()
    result = {'selection': inputs['selection'], 'run': env['GITHUB_RUN_ID'], 'attempt': env['GITHUB_RUN_ATTEMPT'], 'head': env['GITHUB_SHA'],
              'outcome': 'controller-error', 'failure': None, 'phases': {}, 'budgetAligned': True,
              'sourceBuildClaimed': False, 'historicalPublisherByteEqualityClaimed': False}
    window = None
    try:
        prep_deadline = time.monotonic() + inputs['budget']['preparationCeilingSeconds']
        need(Path(inputs['host']['developerDir']).is_dir(), 'Selected Xcode is not on this runner')
        need(shutil.disk_usage(work).free >= inputs['host']['minimumFreeBytes'], 'Free disk admission')
        result['host'] = {'cpus': os.cpu_count(), 'freeBytes': shutil.disk_usage(work).free,
                          'macos': P.quick(['/usr/bin/sw_vers', '-productVersion']), 'arch': P.quick(['/usr/bin/uname', '-m']),
                          'imageVersion': env.get('ImageVersion'), 'tools': host_tools(inputs)}
        need(result['host']['arch'] == 'arm64', 'arm64 runner required')
        # Acquisition.
        archives = {}
        (work / 'archives').mkdir()
        receipts = []
        for row in downloads(inputs):
            path = work / 'archives' / re.sub('[^A-Za-z0-9_.@-]', '_', row['id'])
            receipts.append(fetch(row, path, prep_deadline))
            archives[row['id']] = path
        write_json(capture / 'ACQUISITION.json', receipts)
        for row in inputs['sourceArchives']:
            observed = archive_git_tree(archives[row['id']], row['archivePrefix'], row['gitlinks'])
            need(observed == row['gitTree'], 'Pinned source archive does not reproduce its Git tree: ' + row['id'])
        # Runner-owned work tree.
        for name in ('home', 'tmp', 'ccache', 'cargo-home', 'tools', 'hostbin'):
            (work / name).mkdir()
        for name, tool in result['host']['tools'].items():
            os.symlink(tool['path'], work / 'hostbin' / name)
        (work / 'finalize-bin').mkdir()
        os.symlink(result['host']['tools']['gtar']['path'], work / 'finalize-bin' / 'tar')
        tool_paths = materialize_tools(inputs, archives, work / 'tools')
        vendor = work / 'vendor'
        materialize_vendor(inputs['cargo']['crates'], archives, vendor)
        (work / 'cargo-home' / 'config.toml').write_text(cargo_config(vendor))
        source = work / 'source'
        source.mkdir()
        # Tools, crates and this controller stay root-owned; the build writes only here.
        for path in [work / n for n in ('home', 'tmp', 'ccache', 'cargo-home', 'source')]:
            chown(path, runner)
        build_env = build_environment(inputs, work, tool_paths, work / 'hostbin')
        deadline = time.time() + max(0.0, prep_deadline - time.monotonic())
        u = inputs['upstream']
        steps = [
            ('git-clone', ['git', 'clone', '--no-checkout', u['repository'], str(source)], work / 'tmp'),
            ('git-checkout', ['git', '-C', str(source), 'checkout', '--detach', u['commit']], work),
            ('git-fetch-tags', ['git', '-C', str(source), 'fetch', '--tags', '--force'], work),
            ('git-submodules', ['git', '-C', str(source), 'submodule', 'update', '--init', '--depth', '64', '--jobs', '3'], work),
        ]
        for name, argv, cwd in steps:
            for attempt in range(3 if name in ('git-clone', 'git-submodules') else 1):
                phase = name if attempt == 0 else name + '-retry-' + str(attempt)
                record = run_phase(capture, phase, argv, build_env, cwd, deadline, runner, phases=result['phases'])
                if record['outcome'] == 'exited-zero':
                    break
            need(record['outcome'] == 'exited-zero', 'Source materialization failed: ' + name)
        identity = verify_checkout(source, inputs, build_env)
        write_json(capture / 'SOURCE.json', identity)
        # Cargo also reads .cargo/config from every ancestor of its working
        # directory; neither the installing build nor the control may have one.
        no_cargo_config(source / 'build' / 'toolchain')
        cargo_control(capture, inputs, lock, vendor, build_env, runner, deadline, result['phases'])
        for row in inputs['externalProjectArchives']:
            seed = source / row['seedPath']
            seed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(archives[row['id']], seed)
        chown(source / 'build', runner)
        roots = {'wasi-sdk': source, 'vendor': vendor}
        for row in inputs['externalProjectArchives']:
            roots[row['id']] = work / 'notice-inputs' / row['id']
            extract_tar(archives[row['id']], roots[row['id']], row['archivePrefix'])
        notice_custody(inputs, roots, capture)
        publisher, publisher_embedded = member_inventory(archives['publisher-artifact'], prep_deadline)
        write_json(capture / 'PUBLISHER-MEMBERS.json', publisher)
        need(publisher_embedded == sorted(inputs['cargo']['embeddedInPublisherBinary']), 'Publisher binary embedded crate set differs from its pin')
        shutil.rmtree(work / 'archives')
        # The window is fixed once, before the first original command starts.
        window = budget(inputs, job_start, time.time())
        write_json(capture / 'WINDOW.json', window)
        result['window'] = window
        build = run_phase(capture, 'original-build', ['/bin/bash', './ci/build.sh'], build_env, source, window['windowEndEpoch'], runner,
                          log_limit=512 * 1024 ** 2, phases=result['phases'])
        if build['outcome'] == 'exited-zero':
            names = stage_finalize(source, 'arm64-macos')
            result['finalizeInputs'] = names
            chown(source / 'dist-arm64-macos', runner)
            run_phase(capture, 'original-finalize', ['/bin/sh', './ci/merge-artifacts.sh'], finalize_environment(build_env, work / 'finalize-bin'),
                      source, window['windowEndEpoch'], runner, phases=result['phases'])
        result['outcome'] = classify(result['phases'])
        capture_deadline = time.monotonic() + inputs['budget']['reserveSeconds']['capture']
        result['ninjaProgress'] = ninja_progress(source / 'build', capture_deadline)
        if result['outcome'] == 'completed':
            result['outputs'] = capture_outputs(source, capture, publisher, inputs, capture_deadline)
    except Stop as error:
        result.update(outcome='interrupted', failure={'type': 'Stop', 'reason': str(error)})
    except Exception as error:
        result['failure'] = {'type': type(error).__name__, 'reason': str(error)[:2000]}
        result.update(failure_outcome(window, result['phases']))
    finally:
        result['signalsReceived'] = received
        result['endedEpoch'] = time.time()
        result['measurement'] = measurement(result)
        write_json(capture / 'RESULT.json', result)
    return result


def failure_outcome(window, phases):
    """Once the window is open, any controller failure (staging, cleanup,
    capture) voids the run as evidence; the phase receipts stay retained."""
    if window is None:
        return {'outcome': 'preparation-refused'}
    return {'outcome': 'controller-error', 'originalCommandOutcome': classify(phases)}


def summary(record):
    return {k: record.get(k) for k in ('outcome', 'exitCode', 'startedEpoch', 'endedEpoch', 'elapsedSeconds', 'deadlineEpoch', 'leaderStateAtDeadline')} | {
        'cleanupComplete': record['ownedProcessCleanup']['complete']}


def classify(phases):
    build = phases.get('original-build', {})
    merge = phases.get('original-finalize', {})
    if build.get('outcome') == 'deadline-reached-while-running' or merge.get('outcome') == 'deadline-reached-while-running':
        return 'window-exhausted'
    if build.get('outcome') == 'exited-zero' and merge.get('outcome') == 'exited-zero':
        return 'completed'
    if build.get('outcome') == 'exited-nonzero' or merge.get('outcome') == 'exited-nonzero':
        return 'original-command-failed'
    return 'controller-error'


def measurement(result):
    """Summarize what the run can count as under the section 2a rules.

    The value is provisional: it becomes final only when CLEANUP.json, written
    before the upload, shows the work tree removed inside its reserve."""
    value = measurement_before_cleanup(result)
    value['provisionalUntil'] = 'CLEANUP.json withinCleanupReserve'
    return value


def counts_after_cleanup(result, cleanup_record):
    return result['measurement']['counts'] is True and cleanup_record.get('withinCleanupReserve') is True


def measurement_before_cleanup(result):
    window = result.get('window')
    if window is None:
        return {'counts': False, 'reason': 'stopped before the original command window'}
    phases = [p for k, p in result['phases'].items() if k.startswith('original-')]
    clean = all(p['cleanupComplete'] for p in phases)
    if result['outcome'] == 'window-exhausted':
        # A leader whose state could not be read at the deadline may have exited in time.
        known = all(p.get('leaderStateAtDeadline') != 'unknown' for p in phases)
        return {'counts': clean and known, 'kind': 'budget-exhaustion', 'windowSeconds': window['windowSeconds'],
                'preparationSeconds': window['preparationSeconds'], 'finalizationReserveSeconds': window['finalizationReserveSeconds'],
                'reason': None if clean and known else 'owned process cleanup incomplete or leader state unknown at the cutoff'}
    if result['outcome'] == 'completed':
        complete = result.get('outputs', {}).get('completeness', {}).get('complete') is True
        return {'counts': clean and complete, 'kind': 'original-commands-completed-in-window',
                'reason': None if clean and complete else 'selected SDK outputs incomplete or cleanup unproved'}
    return {'counts': False, 'kind': result['outcome']}


def verify_checkout(source, inputs, env):
    u = inputs['upstream']
    q = lambda *a, cwd=source: P.quick(['git', '-c', 'safe.directory=*', '-C', str(cwd), *a], env=env, timeout=60)
    observed = {'head': q('rev-parse', 'HEAD'), 'tree': q('rev-parse', 'HEAD^{tree}'),
                'describe': q('describe', '--long', '--candidates=999', '--match=wasi-sdk-*', '--dirty=+m', '--abbrev=12'),
                'tagObject': q('rev-parse', 'refs/tags/' + u['tag']), 'submodules': {}}
    need(observed['head'] == u['commit'] and observed['tree'] == u['tree'] and observed['tagObject'] == u['tagObject'], 'Checkout identity differs')
    need(observed['describe'] == u['describe'], 'Original version derivation differs: ' + observed['describe'])
    for row in inputs['submodules']:
        path = source / row['path']
        sub = {'head': q('rev-parse', 'HEAD', cwd=path)}
        if row.get('tree'):
            sub['tree'] = q('rev-parse', 'HEAD^{tree}', cwd=path)
        need(sub['head'] == row['commit'] and sub.get('tree') == row.get('tree'), 'Submodule identity differs: ' + row['path'])
        observed['submodules'][row['path']] = sub
    need(q('status', '--porcelain', '--untracked-files=no') == '', 'Fresh checkout must be clean')
    return observed


def no_cargo_config(directory):
    for folder in [directory, *directory.parents]:
        for name in ('config', 'config.toml'):
            need(not (folder / '.cargo' / name).exists(), 'Cargo configuration in an ancestor: ' + str(folder))


def cargo_control(capture, inputs, lock, vendor, env, runner, deadline, phases):
    """Resolve the root crate against the reconstructed set before the build;
    the bytes must equal the committed reconstruction."""
    root = inputs['cargo']['root']
    scratch = Path(env['TMPDIR']) / 'resolution-control'
    shutil.copytree(vendor / (root['name'] + '-' + root['version']), scratch)
    (scratch / '.cargo-checksum.json').unlink()
    packaged = scratch / 'Cargo.lock'
    packaged_sha = digest(packaged) if packaged.exists() else None
    if packaged.exists():
        packaged.unlink()
    chown(scratch, runner)
    no_cargo_config(scratch)
    record = run_phase(capture, 'cargo-resolution-control', ['cargo', 'generate-lockfile', '--offline'], env, scratch, deadline, runner, phases=phases)
    need(record['outcome'] == 'exited-zero', 'Resolution control failed')
    observed = (scratch / 'Cargo.lock').read_bytes()
    write_json(capture / 'CARGO-RESOLUTION.json', {'packagedLockSHA256': packaged_sha, 'packagedLockUsed': False,
                                                   'observedLockSHA256': hashlib.sha256(observed).hexdigest(),
                                                   'matchesReconstruction': observed == lock})
    need(observed == lock, 'Cargo resolved differently from the reconstruction')


def usable(member, by_path, root):
    """A required file is non-empty and, where the publisher's is executable,
    executable; a required link has the publisher's target, which resolves to
    a usable file in the same archive."""
    row = by_path.get(root + '/' + member['path'], {})
    if row.get('type') != member['type']:
        return False
    if member['type'] == 'file':
        return row.get('bytes', 0) > 0 and (not member.get('executable') or bool(row['mode'] & 0o111))
    if row.get('target') != member['target']:
        return False
    target = by_path.get(root + '/' + os.path.normpath(os.path.join(os.path.dirname(member['path']), member['target'])), {})
    return target.get('type') == 'file' and target.get('bytes', 0) > 0 and bool(target['mode'] & 0o111)


def required_members(rows, selected):
    """The selected SDK's essential members, usable as the publisher's are, and
    the VERSION text the original Git checkout determines."""
    by_path = {r['path']: r for r in rows}
    root = selected['root']
    missing = [m for m in selected['requiredMembers'] if not usable(m, by_path, root)]
    version = by_path.get(root + '/VERSION', {})
    expected = hashlib.sha256(selected['version'].encode()).hexdigest()
    return {'requiredMembers': len(selected['requiredMembers']), 'missing': missing, 'versionMatches': version.get('sha256') == expected,
            'complete': not missing and version.get('sha256') == expected}


def capture_outputs(source, capture, publisher, inputs, deadline):
    built = source / 'dist' / (inputs['selection'] + '.tar.gz')
    need(built.is_file() and not built.is_symlink(), 'Finalize produced no selected archive')
    rows, embedded = member_inventory(built, deadline)
    write_json(capture / 'BUILT-MEMBERS.json', rows)
    completeness = required_members(rows, inputs['selectedArtifact'])
    installed = source / 'build' / 'toolchain' / 'wasm-component-ld' / '.crates2.json'
    value = {'archive': {'name': built.name, 'bytes': built.stat().st_size, 'sha256': digest(built, deadline)},
             'dist': sorted(p.name for p in (source / 'dist').iterdir()),
             'comparison': compare_inventories(publisher, rows), 'embeddedCrates': embedded,
             'embeddedCratesMatchPublisher': embedded == sorted(inputs['cargo']['embeddedInPublisherBinary']),
             'cargoInstallRecord': json.loads(installed.read_bytes()) if installed.is_file() else None, 'completeness': completeness,
             'publisherArchiveSHA256': inputs['selectedArtifact']['sha256']}
    write_json(capture / 'OUTPUTS.json', value)
    return value


def owned_namespace(work_arg, env):
    work = run_context(env)
    need(Path(work_arg) == work, 'Foreign cleanup namespace')
    if not os.path.lexists(work):
        return None
    need(work == work.resolve(strict=True) and work.lstat().st_uid == 0, 'Root-owned namespace required')
    marker = json.loads((work / 'OWNERSHIP.json').read_bytes())
    need(marker['run'] == env['GITHUB_RUN_ID'] and marker['attempt'] == env['GITHUB_RUN_ATTEMPT'] and marker['work'] == str(work), 'Ownership marker differs')
    return work


def remove_work_tree(work):
    """Remove everything the run created except its evidence, then record when.

    This runs before the upload, so the retained evidence says whether the
    build tree was gone inside the reserve that leaves time for the upload and
    the job's completion. A measurement counts only with that confirmation."""
    started = time.time()
    capture = work / 'capture'
    removed = []
    for item in sorted(work.iterdir()):
        if item.name in ('capture', 'OWNERSHIP.json'):
            continue
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
        removed.append(item.name)
    remaining = sorted(p.name for p in work.iterdir())
    need(set(remaining) <= {'capture', 'OWNERSHIP.json'}, 'Work tree not fully removed')
    window = json.loads((capture / 'WINDOW.json').read_bytes()) if (capture / 'WINDOW.json').is_file() else None
    ended = time.time()
    limit = None if window is None else window['jobDeadlineEpoch'] - window['reserveSeconds']['upload'] - window['reserveSeconds']['jobCompletion']
    value = {'removed': removed, 'startedEpoch': started, 'endedEpoch': ended, 'workTreeRemoved': True,
             'cleanupDeadlineEpoch': limit, 'withinCleanupReserve': limit is not None and ended <= limit}
    write_json(capture / 'CLEANUP.json', value)
    return value


def cleanup(work_arg):
    work = owned_namespace(work_arg, dict(os.environ))
    if work is None:
        return {'deleted': False, 'reason': 'namespace never created'}
    return remove_work_tree(work)


def discard(work_arg):
    """After the upload, drop the retained copy of the evidence itself."""
    work = owned_namespace(work_arg, dict(os.environ))
    if work is None:
        return {'deleted': False, 'reason': 'namespace never created'}
    shutil.rmtree(work)
    return {'deleted': not os.path.lexists(work)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='mode', required=True)
    produce = sub.add_parser('run')
    produce.add_argument('inputs')
    produce.add_argument('--sha256', required=True)
    produce.add_argument('--job-start-epoch', required=True, type=int)
    sub.add_parser('cleanup').add_argument('work')
    sub.add_parser('discard').add_argument('work')
    args = parser.parse_args()
    if args.mode == 'run':
        result = run(Path(args.inputs), args.sha256, args.job_start_epoch)
        print(json.dumps({'outcome': result['outcome'], 'failure': result['failure'], 'measurement': result['measurement']}))
        return 0 if result['outcome'] == 'completed' and result['measurement']['counts'] else 1
    value = cleanup(args.work) if args.mode == 'cleanup' else discard(args.work)
    print(json.dumps(value))
    return 0


if __name__ == '__main__':
    sys.exit(main())
