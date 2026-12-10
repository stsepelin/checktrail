"""Host-side trace of the files a containerized consumer build executes and reads.

The consumer's own carrier runs unchanged. This observer runs beside it on the
runner host, outside every build container, and adds nothing to the build's
argv, environment, mounts or filesystem.

Subcommands:

* ``start`` (root, operator step) records the host tool identities, attaches
  ``consumer-trace.bt`` with the host's bpftrace, waits until every probe is
  attached, then continues in the background. It streams each first-seen exec
  and permitted ``/usr`` open of every container started afterwards into
  ``trace.jsonl``, and hashes each file opened with read access or for
  execution through that container's ``/proc/PID/root``, refusing a hash
  unless the file reached there is the inode the kernel reported.
* ``control`` (root, operator step) runs a calibration container from the
  pinned image and requires the trace to show its exec, its ELF interpreter,
  a library and a data file with the expected identities, and nothing from
  outside ``/usr``.
* ``stop`` ends the observer and requires a footer proving that every event
  the kernel recorded reached the trace.
* ``summarize`` is data-only. It reduces a finished trace to one set of
  executed programs and opened files per container.
* ``bind`` is data-only. It turns a downloaded trace artifact and the run's
  metadata into a public observation record: the summary and control check
  are derived again from the raw trace, which is bound by hash and retained
  outside Git. The workflow file is read at the run's head from the
  repository's Git objects (``git cat-file``: no hook, filter or fetch runs),
  and the objects from that commit to the file are recorded with its digest.

``start``, ``control`` and ``stop`` need ``--operator-trust-execution``.
Executed project code is not sandboxed by this observer; it only watches.
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import signal
import stat
import subprocess
import sys
import threading
import time
import zipfile

SCHEMA_VERSION = 1
PROFILE = 'consumer-exec-open-trace-v1'
HERE = Path(__file__).resolve().parent
PROGRAM = HERE / 'consumer-trace.bt'
BPFTRACE = '/usr/bin/bpftrace'
DOCKER = '/usr/bin/docker'
OVERLAY_SUPER_MAGIC = 0x794c7630
PATH_PREFIX = '/usr/'
PRINTED_PATH_LIMIT = 511
PROBES = 5
ACCESS = {0: 'read', 1: 'write', 2: 'read-write'}
DIRECTORY_FLAGS = getattr(os, 'O_PATH', os.O_RDONLY) | os.O_DIRECTORY
CONTAINER_COMPONENT = re.compile(r'^docker-([0-9a-f]{64})\.scope$|^([0-9a-f]{64})$')
LIMITS = {
    'events': 400000,
    'traceBytes': 512 * 1024 * 1024,
    'hashedFileBytes': 1024 * 1024 * 1024,
    'dockerEvents': 20000,
    'readySeconds': 180,
    'stopSeconds': 600,
    'controlSeconds': 120,
    'gitObjectBytes': 16 * 1024 * 1024,
}
SCOPE = {
    'cgroups': 'created after attachment with a path containing "docker"',
    'filesystem': 'overlay (container root) only',
    'pathPrefix': PATH_PREFIX,
    'events': 'opens the security layer permitted, including exec and ELF-interpreter opens, and successful execs',
    'deduplication': 'first (path, opened inode, cgroup, opener executable, access mode, exec flag) and first (cgroup, executable, invoked name)',
    'contentHashed': 'files opened with read access or for execution, through the container root, with a dev/inode identity check',
    'notObserved': 'package files whose resolved path is outside /usr, such as configuration under /etc',
}
CONTROL = {
    'argv': ['/usr/bin/cat', '/usr/lib/os-release', '/etc/debian_version', '-'],
    'executed': '/usr/bin/cat',
    'interpreter': '/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2',
    'library': '/usr/lib/x86_64-linux-gnu/libc.so.6',
    'data': '/usr/lib/os-release',
    'outOfScope': '/etc/debian_version',
}


class Refused(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Refused(message)


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def file_identity(path, limit=LIMITS['hashedFileBytes']):
    digest, size = hashlib.sha256(), 0
    with open(path, 'rb') as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            require(size <= limit, 'file exceeds the hashing limit: %s' % path)
            digest.update(chunk)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def kernel_dev(value):
    """Split a kernel-internal dev_t (12-bit major, 20-bit minor)."""
    return value >> 20, value & 0xfffff


def container_id(cgroup_path):
    """The Docker container a cgroup belongs to: the last path component that
    is a systemd scope "docker-ID.scope", or a bare ID directly under a
    "docker" component (cgroupfs driver). Descendant cgroups belong to it."""
    found = None
    parts = cgroup_path.split('/')
    for index, part in enumerate(parts):
        match = CONTAINER_COMPONENT.match(part)
        if match and (match.group(1) or (index > 0 and parts[index - 1] == 'docker')):
            found = match.group(1) or match.group(2)
    return found


def truncated(name):
    """A name that fills the program's string buffer may have been cut."""
    return len(name.encode('utf-8', 'surrogateescape')) >= PRINTED_PATH_LIMIT


def parse_line(text):
    """Parse one printf payload of consumer-trace.bt into an event dict."""
    require(text.endswith('\n'), 'unterminated trace line')
    body = text[:-1]
    kind = body[:1]
    if kind == 'B' and body == 'B':
        return {'kind': 'begin'}
    if kind == 'C':
        parts = body.split(' ', 2)
        require(len(parts) == 3 and parts[1].isdigit(), 'malformed cgroup line')
        return {'kind': 'cgroup', 'cgroup': int(parts[1]), 'path': parts[2],
                'containerId': container_id(parts[2])}
    if kind == 'X':
        parts = body.split(' ', 5)
        require(len(parts) == 6 and all(p.isdigit() for p in parts[1:5]), 'malformed exec line')
        return {'kind': 'exec', 'cgroup': int(parts[1]), 'pid': int(parts[2]),
                'exe': {'dev': int(parts[3]), 'ino': int(parts[4])}, 'invoked': parts[5],
                'nameTruncated': truncated(parts[5])}
    if kind == 'O':
        parts = body.split(' ', 9)
        require(len(parts) == 10 and all(p.isdigit() for p in parts[1:9]), 'malformed open line')
        access, executed = int(parts[7]), int(parts[8])
        require(access in ACCESS and executed in (0, 1), 'malformed open flags')
        path = parts[9]
        require(path.startswith(PATH_PREFIX), 'open outside the traced prefix')
        return {'kind': 'open', 'cgroup': int(parts[1]), 'pid': int(parts[2]),
                'opener': {'dev': int(parts[3]), 'ino': int(parts[4])},
                'file': {'dev': int(parts[5]), 'ino': int(parts[6])},
                'access': ACCESS[access], 'exec': executed == 1, 'path': path,
                'pathTruncated': truncated(path)}
    if kind == 'E':
        parts = body.split(' ')
        require(len(parts) == 5 and all(p.isdigit() for p in parts[1:]), 'malformed end line')
        return {'kind': 'end', 'opens': int(parts[1]), 'execs': int(parts[2]), 'scopes': int(parts[3]),
                'unresolvedPaths': int(parts[4]) != 0}
    raise Refused('unknown trace line')


def event_key(event):
    """The in-kernel deduplication key; a key printed twice is a race between
    CPUs checking the same key, and the reader keeps the first."""
    if event['kind'] == 'cgroup':
        return ('cgroup', event['cgroup'])
    if event['kind'] == 'exec':
        return ('exec', event['cgroup'], event['exe']['dev'], event['exe']['ino'], event['invoked'])
    return ('open', event['path'], event['file']['dev'], event['file']['ino'], event['cgroup'],
            event['opener']['dev'], event['opener']['ino'], event['access'], event['exec'])


def canonical_components(path):
    require(path.startswith('/'), 'relative traced path')
    parts = path.split('/')[1:]
    require(parts and all(part not in ('', '.', '..') for part in parts), 'non-canonical traced path')
    return parts


def hash_in_root(root, path, dev, ino, limit=LIMITS['hashedFileBytes']):
    """Hash PATH under ROOT without following any symlink, and only when the
    final file is the inode the kernel reported (kernel dev_t encoding)."""
    parts = canonical_components(path)
    directory = os.open(root, DIRECTORY_FLAGS)
    try:
        for part in parts[:-1]:
            child = os.open(part, DIRECTORY_FLAGS | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        handle = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    try:
        status = os.fstat(handle)
        require(stat.S_ISREG(status.st_mode), 'traced path is not a regular file')
        stream = os.fdopen(handle, 'rb')
    except BaseException:
        os.close(handle)
        raise
    with stream:
        major, minor = kernel_dev(dev)
        require((os.major(status.st_dev), os.minor(status.st_dev), status.st_ino) == (major, minor, ino),
                'file at the traced path is not the traced inode')
        digest, size = hashlib.sha256(), 0
        while True:
            chunk = stream.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            require(size <= limit, 'traced file exceeds the hashing limit')
            digest.update(chunk)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def cgroup_pids(cgroup_path, base='/sys/fs/cgroup'):
    """Live pids of a kernel cgroup path, read in this process's cgroup
    namespace, whose root may sit below the kernel's cgroup root."""
    parts = [part for part in cgroup_path.split('/') if part]
    for start in range(len(parts)):
        try:
            text = Path(base, *parts[start:], 'cgroup.procs').read_text()
        except OSError:
            continue
        return [int(value) for value in text.split()]
    return []


class Recorder(object):
    """Turns bpftrace JSON output into trace.jsonl rows and the footer."""

    def __init__(self, sink, roots=None, pids=None):
        self.sink = sink
        self.roots = roots or (lambda pid: '/proc/%d/root' % pid)
        self.pids = pids or cgroup_pids
        self.cgroups = {}
        self.hashes = {}
        self.seen = set()
        self.started = set()
        self.traced_containers = set()
        self.counts = {'opens': 0, 'execs': 0, 'cgroups': 0, 'hashed': 0, 'hashUnavailable': 0,
                       'truncatedNames': 0, 'lostEvents': 0, 'helperErrors': 0, 'unparsed': 0,
                       'unexpectedTypes': 0, 'dockerEvents': 0, 'duplicates': 0}
        self.problems = []
        self.attached = None
        self.begun = False
        self.end = None
        self.events = 0

    def problem(self, message):
        if len(self.problems) < 50:
            self.problems.append(message)

    def emit(self, row):
        self.events += 1
        if self.events > LIMITS['events']:
            if self.events == LIMITS['events'] + 1:
                self.problem('event limit exceeded')
            return
        self.sink(row)

    def content(self, event):
        key = (event['cgroup'], event['file']['dev'], event['file']['ino'])
        if key in self.hashes:
            return self.hashes[key]
        # A failure to reach the file is retried by later opens of the same
        # inode; a hash, or a refusal of the file itself, is final.
        candidates = [event['pid']]
        cgroup_path = self.cgroups.get(event['cgroup'])
        if cgroup_path is not None:
            candidates += [pid for pid in self.pids(cgroup_path) if pid != event['pid']]
        reason, final = 'no live process in the container', False
        for pid in candidates:
            try:
                value = hash_in_root(self.roots(pid), event['path'], event['file']['dev'], event['file']['ino'])
                self.counts['hashed'] += 1
                self.hashes[key] = value
                return value
            except Refused as error:
                reason = str(error)
                final = final or 'hashing limit' in reason
            except OSError as error:
                reason = 'unreachable: ' + (error.strerror or type(error).__name__)
        self.counts['hashUnavailable'] += 1
        value = {'unavailable': reason}
        if final:
            self.hashes[key] = value
        return value

    def bpftrace_line(self, raw):
        try:
            message = json.loads(raw)
        except ValueError:
            self.counts['unparsed'] += 1
            self.problem('non-JSON bpftrace output')
            return
        kind = message.get('type') if isinstance(message, dict) else None
        if kind == 'attached_probes':
            self.attached = message.get('data', {}).get('probes')
            return
        if kind == 'lost_events':
            self.counts['lostEvents'] += int(message.get('data', {}).get('events', 1) or 1)
            self.problem('bpftrace lost events')
            return
        if kind == 'helper_error':
            self.counts['helperErrors'] += 1
            self.problem('bpftrace helper error: %s' % message.get('helper'))
            return
        if kind != 'printf' or not isinstance(message.get('data'), str):
            self.counts['unexpectedTypes'] += 1
            self.problem('unexpected bpftrace output type: %r' % (kind,))
            return
        try:
            event = parse_line(message['data'])
        except Refused as error:
            self.counts['unparsed'] += 1
            self.problem(str(error))
            return
        self.event(event)

    def event(self, event):
        kind = event['kind']
        if kind == 'begin':
            self.begun = True
            return
        if kind == 'end':
            self.end = event
            return
        if self.end is not None:
            self.problem('event after the end line')
        key = event_key(event)
        if key in self.seen:
            self.counts['duplicates'] += 1
            return
        self.seen.add(key)
        if kind == 'cgroup':
            self.counts['cgroups'] += 1
            self.cgroups[event['cgroup']] = event['path']
            if event['containerId']:
                self.traced_containers.add(event['containerId'])
        elif kind == 'exec':
            self.counts['execs'] += 1
            if event['nameTruncated']:
                self.counts['truncatedNames'] += 1
        else:
            self.counts['opens'] += 1
            if event['pathTruncated']:
                self.counts['truncatedNames'] += 1
            if event['access'] != 'write':
                event['content'] = self.content(event)
        self.emit(event)

    def docker_event(self, raw):
        self.counts['dockerEvents'] += 1
        if self.counts['dockerEvents'] > LIMITS['dockerEvents']:
            self.problem('docker event limit exceeded')
            return
        try:
            message = json.loads(raw)
            actor = message.get('Actor') or {}
            attributes = actor.get('Attributes') or {}
            row = {'kind': 'container', 'action': message.get('Action') or message.get('status'),
                   'containerId': actor.get('ID') or message.get('id'), 'timeNano': message.get('timeNano'),
                   'name': attributes.get('name'), 'image': attributes.get('image'),
                   'exitCode': attributes.get('exitCode'),
                   'labels': {key: value for key, value in sorted(attributes.items())
                              if key.startswith('io.checktrail.')}}
        except (ValueError, AttributeError):
            self.problem('malformed docker event')
            return
        if row['action'] == 'start':
            self.started.add(row['containerId'])
        self.emit(row)

    def footer(self, bpftrace_exit, docker_events_alive):
        reasons = list(self.problems)
        if not self.begun:
            reasons.append('no begin line')
        if self.attached != PROBES:
            reasons.append('attached probes %r, expected %d' % (self.attached, PROBES))
        if self.end is None:
            reasons.append('no end line')
        else:
            if self.end['opens'] != self.counts['opens']:
                reasons.append('kernel recorded %d distinct opens, trace holds %d' % (self.end['opens'], self.counts['opens']))
            if self.end['execs'] != self.counts['execs']:
                reasons.append('kernel recorded %d distinct execs, trace holds %d' % (self.end['execs'], self.counts['execs']))
            if self.end['scopes'] != self.counts['cgroups']:
                reasons.append('kernel recorded %d container cgroups, trace holds %d' % (self.end['scopes'], self.counts['cgroups']))
            if self.end['unresolvedPaths']:
                reasons.append('an in-scope open had a path the kernel could not resolve into the buffer')
        if bpftrace_exit != 0:
            reasons.append('bpftrace exit %r' % (bpftrace_exit,))
        if not docker_events_alive:
            reasons.append('docker event stream ended early')
        for missing in sorted(self.started - self.traced_containers):
            reasons.append('started container %s has no traced cgroup' % missing)
        for key in ('lostEvents', 'helperErrors', 'unparsed', 'unexpectedTypes', 'truncatedNames'):
            if self.counts[key]:
                reasons.append('%s: %d' % (key, self.counts[key]))
        if self.events > LIMITS['events']:
            reasons.append('event limit exceeded')
        return {'kind': 'footer', 'stoppedAt': utc_now(), 'bpftraceExitCode': bpftrace_exit,
                'kernelCounts': self.end, 'counts': dict(self.counts), 'complete': not reasons,
                'incompleteReasons': sorted(set(reasons))}


def host_identity():
    require(os.geteuid() == 0, 'the observer needs root on the runner host')
    require(os.path.isfile(BPFTRACE) and not os.path.islink(BPFTRACE), 'host bpftrace is missing')
    version = subprocess.run([BPFTRACE, '--version'], capture_output=True, text=True, timeout=30)
    require(version.returncode == 0, 'bpftrace --version failed')
    package = subprocess.run(['dpkg-query', '-W', '-f=${Package}\t${Version}\t${Architecture}', 'bpftrace'],
                             capture_output=True, text=True, timeout=30)
    require(package.returncode == 0, 'bpftrace is not a dpkg-installed package')
    require(os.path.isfile('/sys/kernel/btf/vmlinux'), 'kernel BTF is missing')
    name, package_version, architecture = package.stdout.split('\t')
    return {
        'bpftrace': dict(file_identity(BPFTRACE), path=BPFTRACE, version=version.stdout.strip(),
                         package=name, packageVersion=package_version, architecture=architecture),
        'program': dict(file_identity(PROGRAM), path='scripts/producer-qualification/consumer-trace.bt'),
        'observer': dict(file_identity(Path(__file__).resolve()), path='scripts/producer-qualification/consumer-trace.py'),
        'kernel': os.uname().release,
        'machine': os.uname().machine,
    }


def write_json(path, value):
    temporary = Path(str(path) + '.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True) + '\n')
    os.replace(temporary, path)


def observe(output, header):
    """Run in the background session until SIGTERM/SIGINT."""
    trace = open(output / 'trace.jsonl', 'a', buffering=1)
    written = [0]
    lock = threading.Lock()

    def sink(row):
        line = json.dumps(row, sort_keys=True) + '\n'
        with lock:
            written[0] += len(line)
            if written[0] <= LIMITS['traceBytes']:
                trace.write(line)

    sink(header)
    recorder = Recorder(sink)
    lines = queue.Queue()
    tracer = subprocess.Popen([BPFTRACE, '-B', 'line', '-f', 'json', str(PROGRAM)], stdout=subprocess.PIPE,
                              stderr=open(output / 'bpftrace.stderr', 'wb'), stdin=subprocess.DEVNULL,
                              start_new_session=True)
    docker = subprocess.Popen([DOCKER, 'events', '--filter', 'type=container', '--format', '{{json .}}'],
                              stdout=subprocess.PIPE, stderr=open(output / 'docker-events.stderr', 'wb'),
                              stdin=subprocess.DEVNULL, start_new_session=True)
    stopping = threading.Event()
    docker_alive_at_stop = []

    def pump(stream, tag):
        for raw in iter(stream.readline, b''):
            lines.put((tag, raw.decode('utf-8', 'surrogateescape')))
        lines.put((tag, None))

    threading.Thread(target=pump, args=(tracer.stdout, 'bpftrace'), daemon=True).start()
    threading.Thread(target=pump, args=(docker.stdout, 'docker'), daemon=True).start()

    def stop(*_):
        if not stopping.is_set():
            docker_alive_at_stop.append(docker.poll() is None)
        stopping.set()
        if tracer.poll() is None:
            tracer.send_signal(signal.SIGINT)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    ready_written = False
    open_streams = {'bpftrace', 'docker'}
    while open_streams:
        try:
            tag, raw = lines.get(timeout=1)
        except queue.Empty:
            if tracer.poll() is not None and not stopping.is_set():
                recorder.problem('bpftrace exited before stop')
                docker_alive_at_stop.append(False)
                stopping.set()
            if 'bpftrace' not in open_streams and docker.poll() is None:
                docker.terminate()
            continue
        if raw is None:
            open_streams.discard(tag)
            if tag == 'docker' and not stopping.is_set():
                recorder.problem('docker event stream ended before stop')
            if tag == 'bpftrace' and docker.poll() is None:
                # The stop request is the boundary; rows the client already
                # wrote are drained before the footer.
                docker.terminate()
            continue
        if tag == 'docker':
            recorder.docker_event(raw)
        else:
            recorder.bpftrace_line(raw)
        if not ready_written and recorder.attached is not None and recorder.begun:
            write_json(output / ('ready.json' if recorder.attached == PROBES else 'failed.json'),
                       {'attachedProbes': recorder.attached, 'at': utc_now()})
            ready_written = True
    if docker.poll() is None:
        docker.terminate()
    try:
        docker.wait(timeout=30)
    except subprocess.TimeoutExpired:
        docker.kill()
    code = tracer.wait()
    footer = recorder.footer(code, docker_alive_at_stop == [True])
    sink(footer)
    trace.close()
    if written[0] > LIMITS['traceBytes']:
        footer = dict(footer, complete=False,
                      incompleteReasons=sorted(set(footer['incompleteReasons'] + ['trace byte limit exceeded'])))
    write_json(output / 'footer.json', footer)
    return 0 if footer['complete'] else 1


def start(arguments):
    output = Path(arguments.output)
    output.mkdir(mode=0o755)
    header = dict(schemaVersion=SCHEMA_VERSION, kind='header', profile=PROFILE, startedAt=utc_now(),
                  scope=SCOPE, limits=LIMITS, host=host_identity(),
                  overlaySuperMagic='0x%x' % OVERLAY_SUPER_MAGIC)
    child = os.fork()
    if child == 0:
        os.setsid()
        log = os.open(output / 'observer.log', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        write_json(output / 'observer.pid', {'pid': os.getpid(), 'startTicks': process_start(os.getpid())})
        try:
            code = observe(output, header)
        except BaseException as error:  # the footer is the only completion signal
            write_json(output / 'footer.json', {'kind': 'footer', 'complete': False,
                                                'incompleteReasons': ['observer failed: %r' % (error,)]})
            code = 3
        os._exit(code)
    deadline = time.monotonic() + LIMITS['readySeconds']
    while time.monotonic() < deadline:
        if (output / 'ready.json').exists():
            print(json.dumps({'ready': True, 'output': str(output)}))
            return 0
        if (output / 'failed.json').exists() or (output / 'footer.json').exists():
            break
        time.sleep(0.5)
    raise Refused('the trace observer did not attach every probe; see %s' % output)


def process_start(pid):
    """Boot-relative start time of PID, which a reused pid does not share."""
    text = Path('/proc/%d/stat' % pid).read_text()
    return int(text[text.rindex(')') + 2:].split()[19])


def stop_observer(arguments):
    output = Path(arguments.output)
    if not (output / 'footer.json').exists():
        owner = json.loads((output / 'observer.pid').read_text())
        try:
            alive = process_start(owner['pid']) == owner['startTicks']
        except (OSError, ValueError, IndexError):
            alive = False
        require(alive, 'the recorded observer is gone and left no footer')
        os.kill(owner['pid'], signal.SIGTERM)
    deadline = time.monotonic() + LIMITS['stopSeconds']
    while time.monotonic() < deadline and not (output / 'footer.json').exists():
        time.sleep(1)
    require((output / 'footer.json').exists(), 'the trace observer did not finish')
    footer = json.loads((output / 'footer.json').read_text())
    print(json.dumps({'complete': footer['complete'], 'incompleteReasons': footer['incompleteReasons'],
                      'counts': footer.get('counts')}, sort_keys=True))
    return 0 if footer['complete'] else 1


def read_trace(path):
    rows = []
    with open(path, encoding='utf-8', errors='surrogateescape') as handle:
        for line in handle:
            rows.append(json.loads(line))
    require(rows and rows[0].get('kind') == 'header', 'trace has no header')
    require(rows[0].get('schemaVersion') == SCHEMA_VERSION and rows[0].get('profile') == PROFILE,
            'trace has a different schema')
    return rows


def check_control(rows, control_container, loader_sha256, libc_sha256):
    """The calibration container's events must show exactly what it did."""
    cgroups = {row['cgroup'] for row in rows if row['kind'] == 'cgroup' and row['containerId'] == control_container}
    require(cgroups, 'no traced cgroup for the control container')
    opens = [row for row in rows if row['kind'] == 'open' and row['cgroup'] in cgroups]
    execs = [row for row in rows if row['kind'] == 'exec' and row['cgroup'] in cgroups]

    def opened(path, executed):
        found = [row for row in opens if row['path'] == path and row['exec'] == executed and row['access'] == 'read']
        require(found, 'control %s %s was not traced' % ('exec of' if executed else 'read of', path))
        content = found[0].get('content') or {}
        require('sha256' in content, 'control %s was not hashed: %s' % (path, content.get('unavailable')))
        return found[0]

    program = opened(CONTROL['executed'], True)
    loader = opened(CONTROL['interpreter'], True)
    library = opened(CONTROL['library'], False)
    data = opened(CONTROL['data'], False)
    require(loader['content']['sha256'] == loader_sha256, 'control interpreter hash differs from the pinned loader')
    require(library['content']['sha256'] == libc_sha256, 'control libc hash differs from the pinned libc')
    require(any(row['exe'] == program['file'] and row['invoked'] == CONTROL['executed'] for row in execs),
            'control exec was not traced with its executable identity')
    require(library['opener'] == program['file'] and data['opener'] == program['file'],
            'control reads are not attributed to the executed program')
    require(not any(row['path'] == CONTROL['outOfScope'] for row in opens), 'an out-of-scope path was traced')
    return {'container': control_container, 'cgroups': sorted(cgroups), 'executed': CONTROL['executed'],
            'interpreterSha256': loader_sha256, 'librarySha256': libc_sha256,
            'data': {'path': data['path'], **data['content']}}


def control(arguments):
    output = Path(arguments.output)
    require((output / 'ready.json').exists() and not (output / 'footer.json').exists(), 'the trace observer is not running')
    record = json.loads(Path(arguments.record).read_text())
    require(arguments.image == record['image']['reference'], 'the control image is not the record\'s pinned image')
    loader_sha256, libc_sha256 = control_pins(record)
    cidfile = output / 'control.cid'
    process = subprocess.Popen([DOCKER, 'run', '-i', '--rm', '--pull=never', '--network', 'none', '--cidfile', str(cidfile),
                                '--label', 'io.checktrail.consumer-trace=control', '--entrypoint', CONTROL['argv'][0],
                                arguments.image] + CONTROL['argv'][1:],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    deadline = time.monotonic() + LIMITS['controlSeconds']
    result, error = None, 'control events did not arrive'
    try:
        while time.monotonic() < deadline:
            time.sleep(1)
            if not cidfile.exists() or not cidfile.read_text().strip():
                continue
            try:
                result = check_control(read_trace(output / 'trace.jsonl'), cidfile.read_text().strip(),
                                       loader_sha256, libc_sha256)
                break
            except Refused as failure:
                error = str(failure)
    finally:
        process.stdin.close()
        process.wait(timeout=60)
    require(result is not None, error)
    require(process.returncode == 0, 'control container failed')
    write_json(output / 'control.json', result)
    print(json.dumps(result, sort_keys=True))
    return 0


def footer_problems(footer):
    """Check the v1 termination record even if its producer declared success."""
    if type(footer) is not dict:
        return ['missing trace footer']
    declared = footer.get('incompleteReasons')
    if type(declared) is not list or not all(type(message) is str and message for message in declared):
        return ['malformed footer incompleteReasons']
    reasons = list(declared)
    if type(footer.get('complete')) is not bool or footer['complete'] != (not declared):
        reasons.append('footer completion flag contradicts its reasons')
    if footer.get('kind') != 'footer':
        reasons.append('missing trace footer')
    if type(footer.get('bpftraceExitCode')) is not int or footer['bpftraceExitCode'] != 0:
        reasons.append('unsuccessful bpftrace exit')
    counts = footer.get('counts')
    errors = ('lostEvents', 'helperErrors', 'unparsed', 'unexpectedTypes', 'truncatedNames')
    fields = {'opens', 'execs', 'cgroups', 'dockerEvents', 'hashed', 'hashUnavailable', 'duplicates', *errors}
    if type(counts) is not dict or set(counts) != fields or not all(type(v) is int and v >= 0 for v in counts.values()):
        reasons.append('missing or malformed observer counters')
    else:
        reasons.extend('%s: %d' % (key, counts[key]) for key in errors if counts[key])
        if counts['dockerEvents'] > LIMITS['dockerEvents']:
            reasons.append('docker event limit exceeded')
        if sum(counts[key] for key in ('dockerEvents', 'opens', 'execs', 'cgroups')) > LIMITS['events']:
            reasons.append('event limit exceeded')
    kernel = footer.get('kernelCounts')
    if (type(kernel) is not dict or kernel.get('kind') != 'end' or kernel.get('unresolvedPaths') is not False or
            not all(type(kernel.get(k)) is int and kernel[k] >= 0 for k in ('opens', 'execs', 'scopes'))):
        reasons.append('missing, unresolved or malformed kernel end counters')
    elif type(counts) is dict:
        for name, end in (('opens', 'opens'), ('execs', 'execs'), ('cgroups', 'scopes')):
            if counts.get(name) != kernel[end]:
                reasons.append('observer %s differs from kernel %s' % (name, end))
    return reasons


def summarize(rows):
    """Reconcile the raw footer, retained event identities and Docker starts."""
    footer = rows[-1]
    require(footer.get('kind') == 'footer', 'trace has no footer')
    reasons = footer_problems(footer)
    counts = footer.get('counts') if type(footer.get('counts')) is dict else {}
    keys = {'open': set(), 'exec': set(), 'cgroup': set()}
    hashed, unavailable = {}, set()
    unavailable_rows = docker_rows = 0
    repeated = bad_name = False
    for row in rows[1:-1]:
        kind = row.get('kind')
        if kind == 'container':
            docker_rows += 1
            continue
        require(kind in keys, 'unknown or misplaced trace row: %r' % kind)
        key = event_key(row)
        repeated = repeated or key in keys[kind]
        keys[kind].add(key)
        if kind == 'cgroup':
            require(row['containerId'] == container_id(row['path']), 'cgroup container differs from its path')
            continue
        name, flag = ('path', 'pathTruncated') if kind == 'open' else ('invoked', 'nameTruncated')
        bad_name = bad_name or row.get(flag) is not False or truncated(row[name])
        if kind == 'open' and row['access'] != 'write':
            identity = (row['cgroup'], row['file']['dev'], row['file']['ino'])
            content = row.get('content')
            require(type(content) is dict, 'readable open lacks a content result')
            if 'sha256' in content:
                require(type(content.get('bytes')) is int and content['bytes'] >= 0 and
                        type(content['sha256']) is str and re.fullmatch(r'[0-9a-f]{64}', content['sha256']),
                        'malformed observed file size or digest')
                pin = (content['bytes'], content['sha256'])
                require(hashed.setdefault(identity, pin) == pin, 'cached inode has contradictory content')
            elif type(content.get('unavailable')) is str and content['unavailable']:
                require(identity not in hashed, 'cached inode lost its observed content')
                unavailable.add(identity)
                unavailable_rows += 1
            else:
                raise Refused('readable open lacks a hash or an unavailable reason')
    if repeated:
        reasons.append('duplicate retained event identity')
    if bad_name:
        reasons.append('retained trace has a truncated or unverified name')
    for kind, name in (('open', 'opens'), ('exec', 'execs'), ('cgroup', 'cgroups')):
        if counts.get(name) != len(keys[kind]):
            reasons.append('retained %d distinct %s rows, observer recorded %r' % (len(keys[kind]), kind, counts.get(name)))
    if docker_rows != counts.get('dockerEvents'):
        reasons.append('retained %d Docker rows, the observer received %r' % (docker_rows, counts.get('dockerEvents')))
    if counts.get('hashed') != len(hashed):
        reasons.append('hash count differs from the distinct hashed inodes')
    # A refused hash may be cached, or retried on later opens of the same inode.
    failures = counts.get('hashUnavailable')
    if type(failures) is not int or not len(unavailable) <= failures <= unavailable_rows:
        reasons.append('unavailable hash count differs from retained opens')
    names, started = {}, set()
    for row in rows:
        if row['kind'] == 'container' and row.get('containerId'):
            if row.get('name'):
                names.setdefault(row['containerId'], row['name'])
            if row.get('action') == 'start':
                started.add(row['containerId'])
    containers = {}
    for row in rows:
        if row['kind'] == 'cgroup':
            key = row['containerId'] or 'cgroup:%d' % row['cgroup']
            containers.setdefault(key, set()).add(row['cgroup'])
    for missing in sorted(started - set(containers)):
        reasons.append('started container %s has no traced cgroup' % missing)
    by_cgroup = {cgroup: key for key, value in containers.items() for cgroup in value}
    exe_paths = {}
    for row in rows:
        if row['kind'] == 'open' and row['exec']:
            exe_paths.setdefault((row['cgroup'], row['file']['dev'], row['file']['ino']), set()).add(row['path'])

    def exe_path(cgroup, identity):
        found = exe_paths.get((cgroup, identity['dev'], identity['ino']))
        return sorted(found)[0] if found else 'unresolved:%d:%d' % (identity['dev'], identity['ino'])

    # A digest is taken at the first permitted open of a key; an inode that
    # was also opened for writing may have changed after it was hashed.
    writable = {(row['cgroup'], row['file']['dev'], row['file']['ino'])
                for row in rows if row['kind'] == 'open' and row['access'] != 'read'}
    sets = {key: {'executed': {}, 'opened': {}, 'written': set()} for key in containers}
    for row in rows:
        if row['kind'] not in ('open', 'exec'):
            continue
        key = by_cgroup.get(row['cgroup'])
        require(key is not None, 'event from an unannounced cgroup')
        target = sets[key]
        if row['kind'] == 'exec':
            entry = target['executed'].setdefault(exe_path(row['cgroup'], row['exe']),
                                                  {'invoked': set(), 'nameTruncated': False})
            entry['invoked'].add(row['invoked'])
            entry['nameTruncated'] = entry['nameTruncated'] or row['nameTruncated']
        elif row['access'] == 'write':
            target['written'].add(row['path'])
        else:
            identity = (row['path'], row['file']['dev'], row['file']['ino'])
            entry = target['opened'].setdefault(identity, {'access': set(), 'exec': False, 'openers': set(),
                                                           'content': row.get('content'),
                                                           'pathTruncated': row['pathTruncated'],
                                                           'openedForWriting': False})
            entry['openedForWriting'] = entry['openedForWriting'] or (
                (row['cgroup'], row['file']['dev'], row['file']['ino']) in writable)
            entry['access'].add(row['access'])
            entry['exec'] = entry['exec'] or row['exec']
            entry['openers'].add(exe_path(row['cgroup'], row['opener']))
            if 'sha256' not in (entry['content'] or {}) and 'sha256' in (row.get('content') or {}):
                entry['content'] = row['content']
    result = []
    for key in sorted(containers):
        value = sets[key]
        result.append({
            'container': key, 'name': names.get(key), 'cgroups': sorted(containers[key]),
            'executed': [{'path': path, 'invoked': sorted(entry['invoked']), 'nameTruncated': entry['nameTruncated']}
                         for path, entry in sorted(value['executed'].items())],
            'opened': [{'path': path, 'file': {'dev': dev, 'ino': ino}, 'access': sorted(entry['access']),
                        'exec': entry['exec'], 'openers': sorted(entry['openers']), 'content': entry['content'],
                        'pathTruncated': entry['pathTruncated'], 'openedForWriting': entry['openedForWriting']}
                       for (path, dev, ino), entry in sorted(value['opened'].items())],
            'written': sorted(value['written']),
        })
    return {'schemaVersion': SCHEMA_VERSION, 'profile': PROFILE,
            'complete': footer.get('complete') is True and not reasons,
            'incompleteReasons': sorted(set(reasons)), 'containers': result}


OBSERVATION_PROFILE = 'consumer-trace-observation-v1'
ARTIFACT_FILES = ('consumer-trace/trace.jsonl', 'consumer-trace/footer.json', 'consumer-trace/control.json',
                  'consumer-trace-summary.json')


def control_pins(record):
    pins = {}
    for consumer in record['consumers']:
        for entry in consumer.get('executedEntryPoints', []):
            for library in entry['loadedLibraries']:
                pins.setdefault(library['path'], library['sha256'])
    return pins[CONTROL['interpreter']], pins[CONTROL['library']]


def writes(rows):
    """Every open with write access, by container and inode, with the program that made it.

    The kernel prints a key once, so a repeated write through the same path by
    the same program is not seen again; a consumer of this list cannot tell
    when the last write happened."""
    containers = {row['cgroup']: row['containerId'] or 'cgroup:%d' % row['cgroup'] for row in rows if row['kind'] == 'cgroup'}
    exe_paths = {}
    for row in rows:
        if row['kind'] == 'open' and row['exec']:
            exe_paths.setdefault((row['cgroup'], row['file']['dev'], row['file']['ino']), set()).add(row['path'])
    found = []
    for row in rows:
        if row['kind'] == 'open' and row['access'] != 'read':
            known = exe_paths.get((row['cgroup'], row['opener']['dev'], row['opener']['ino']))
            opener = sorted(known)[0] if known else 'unresolved:%d:%d' % (row['opener']['dev'], row['opener']['ino'])
            found.append({'container': containers[row['cgroup']], 'file': dict(row['file']), 'path': row['path'],
                          'access': row['access'], 'opener': opener})
    return sorted(found, key=lambda row: (row['container'], row['file']['dev'], row['file']['ino'], row['path'], row['opener'], row['access']))


def run_metadata(run, job_name):
    """The fields of `gh run view --json ...` that identify one single-job run."""
    jobs = [job for job in run['jobs'] if job['name'] == job_name]
    require(len(jobs) == 1, 'run has no single job named ' + job_name)
    job = jobs[0]
    return {'runId': run['databaseId'], 'runUrl': run['url'], 'runAttempt': run['attempt'], 'event': run['event'],
            'headSha': run['headSha'], 'headBranch': run['headBranch'], 'workflowName': run['workflowName'],
            'status': run['status'], 'conclusion': run['conclusion'], 'jobName': job_name, 'jobId': job['databaseId'],
            'jobConclusion': job['conclusion'], 'jobStartedAt': job['startedAt'], 'jobCompletedAt': job['completedAt'],
            'steps': [{key: step[key] for key in ('name', 'conclusion', 'startedAt', 'completedAt')} for step in job['steps']]}


def expected_artifact_name(workflow_path, run):
    """The trace upload's name: each trace workflow names it after its own file, run ID and attempt."""
    name = Path(workflow_path).name
    require(re.fullmatch(r'consumer-trace-[a-z0-9]+(?:-[a-z0-9]+)*\.yml', name) is not None and workflow_path == '.github/workflows/' + name,
            'the workflow path is not a consumer-trace workflow: ' + workflow_path)
    require(type(run['runId']) is int and type(run['runAttempt']) is int and run['runAttempt'] >= 1,
            'the run metadata names no run ID and attempt')
    return '%s-%d-%d' % (name[:-len('.yml')], run['runId'], run['runAttempt'])


def utc_instant(text):
    """A GitHub API timestamp; one without an explicit UTC zone is refused rather than guessed."""
    require(type(text) is str and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', text) is not None,
            'not a UTC GitHub timestamp: %r' % (text,))
    return datetime.datetime.fromisoformat(text[:-1] + '+00:00')


def git_object_id(kind, body):
    return hashlib.sha1(kind.encode('ascii') + b' %d\x00' % len(body) + body).hexdigest()


def tree_entry(body, name):
    """The mode and object ID a raw tree object lists for NAME."""
    found, position = [], 0
    while position < len(body):
        space = body.find(b' ', position)
        end = body.find(b'\x00', space + 1)
        require(space > position and end > space and end + 21 <= len(body), 'malformed tree object')
        if body[space + 1:end] == name.encode('utf-8'):
            found.append((body[position:space].decode('ascii'), body[end + 1:end + 21].hex()))
        position = end + 21
    require(len(found) == 1, 'the tree lists no single entry named ' + name)
    return found[0]


def workflow_at_head(head, path, objects):
    """The bytes of PATH in commit HEAD, proven by the raw objects from that commit to the file's blob.

    Each object must hash to the ID its parent names, starting from HEAD itself,
    so the bytes are the ones the run's head holds, wherever the objects were read.
    The GCC 12 verifier applies the same rule to a committed observation."""
    require(type(head) is str and re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'the run head is not a full commit ID')
    names = path.split('/')
    require(type(objects) is list and len(objects) == len(names) + 2,
            'the workflow objects do not run from the commit to the file')
    kind, oid = 'commit', head
    for index, row in enumerate(objects):
        require(type(row) is dict and set(row) == {'type', 'oid', 'base64'} and (row['type'], row['oid']) == (kind, oid),
                'workflow object %d is not the %s %s' % (index, kind, oid))
        body = base64.b64decode(row['base64'], validate=True)
        require(git_object_id(kind, body) == oid, 'workflow object %d does not hash to %s' % (index, oid))
        if kind == 'commit':
            match = re.match(rb'tree ([0-9a-f]{40})\n', body)
            require(match is not None, 'the run head names no tree')
            kind, oid = 'tree', match.group(1).decode('ascii')
        elif kind == 'tree':
            last = index == len(names)
            mode, oid = tree_entry(body, names[index - 1])
            require(mode in ('100644', '100755') if last else mode == '40000',
                    '%s is not a %s at the run head' % (names[index - 1], 'regular file' if last else 'directory'))
            kind = 'blob' if last else 'tree'
        else:
            return body
    require(False, 'the workflow objects end before the file')


def git_object(repository, kind, oid):
    """One raw object from the repository's object store, read as data: no hook, filter, replacement or fetch runs."""
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
           'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0'}
    result = subprocess.run(['git', '-C', str(repository), 'cat-file', kind, oid], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=60)
    require(result.returncode == 0, 'the repository holds no %s %s' % (kind, oid))
    require(len(result.stdout) <= LIMITS['gitObjectBytes'], 'git object %s exceeds its limit' % oid)
    return result.stdout


def workflow_objects(repository, head, path):
    """The raw objects from commit HEAD to PATH's blob, read from the repository's objects."""
    names = path.split('/')
    rows, kind, oid = [], 'commit', head
    for index in range(len(names) + 2):
        body = git_object(repository, kind, oid)
        rows.append({'type': kind, 'oid': oid, 'base64': base64.b64encode(body).decode('ascii')})
        if kind == 'commit':
            match = re.match(rb'tree ([0-9a-f]{40})\n', body)
            require(match is not None, 'the run head names no tree')
            kind, oid = 'tree', match.group(1).decode('ascii')
        elif kind == 'tree':
            _, oid = tree_entry(body, names[index - 1])
            kind = 'blob' if index == len(names) else 'tree'
    workflow_at_head(head, path, rows)
    return rows


def bind(arguments):
    """Public observation of one traced consumer run, derived from the raw artifact."""
    artifact = Path(arguments.artifact)
    with zipfile.ZipFile(arguments.artifact_zip) as archive:
        for name in ARTIFACT_FILES:
            require((artifact / name).is_file(), 'artifact lacks ' + name)
            require(name in archive.namelist() and archive.read(name) == (artifact / name).read_bytes(),
                    'the artifact archive does not hold the bytes of ' + name)
    rows = read_trace(artifact / 'consumer-trace/trace.jsonl')
    summary = summarize(rows)
    uploaded = json.loads((artifact / 'consumer-trace-summary.json').read_text())
    require(uploaded.get('complete') is summary['complete'] and uploaded == summary, 'the uploaded summary differs from the summary of the uploaded trace')
    footer = json.loads((artifact / 'consumer-trace/footer.json').read_text())
    # JSON booleans and numeric counters must retain their types across copies.
    require(json.dumps(footer, sort_keys=True) == json.dumps(rows[-1], sort_keys=True),
            'footer.json differs from the trace footer')
    record = json.loads(Path(arguments.record).read_text())
    recorded_control = json.loads((artifact / 'consumer-trace/control.json').read_text())
    control_result = check_control(rows, recorded_control['container'], *control_pins(record))
    require(control_result == recorded_control, 'control.json differs from the control derived from the trace')
    run = run_metadata(json.loads(Path(arguments.run).read_text()), arguments.job)
    archive = Path(arguments.artifact_zip)
    # GitHub's own record of the artifact ties the zip to this run and head.
    listed = [row for row in json.loads(Path(arguments.artifacts_json).read_text())['artifacts'] if row['name'] == arguments.artifact_name]
    require(len(listed) == 1, 'the run lists no single artifact named ' + arguments.artifact_name)
    github = listed[0]
    require(github['digest'] == 'sha256:' + file_identity(archive)['sha256'], 'the artifact zip is not the one GitHub recorded for the run')
    require((github['workflow_run']['id'], github['workflow_run']['head_sha']) == (run['runId'], run['headSha']),
            'the artifact belongs to another run or head')
    # A rerun keeps the run ID and head, and GitHub's artifact record names no
    # attempt, so the attempt is bound twice: by the name the trace workflows
    # give their upload, and by the upload falling inside this attempt's job.
    require(arguments.artifact_name == expected_artifact_name(arguments.workflow_path, run),
            'the artifact name is not the one the workflow uploads for run %s attempt %s' % (run['runId'], run['runAttempt']))
    require(utc_instant(run['jobStartedAt']) <= utc_instant(github['created_at']) <= utc_instant(run['jobCompletedAt']),
            'the artifact was not uploaded during this attempt\'s job')
    # The workflow that ran is the file at the run's head, read from the repository's objects.
    # The objects from the head to the file are recorded, so the verifier can check the digest
    # against that head without a repository that holds it.
    objects = workflow_objects(arguments.repository, run['headSha'], arguments.workflow_path)
    at_head = workflow_at_head(run['headSha'], arguments.workflow_path, objects)
    require(Path(arguments.workflow_at_head).read_bytes() == at_head,
            'the workflow file given is not %s at the run head %s' % (arguments.workflow_path, run['headSha']))
    observation = {
        'schemaVersion': SCHEMA_VERSION, 'profile': OBSERVATION_PROFILE, 'consumer': arguments.consumer,
        'run': dict(run, workflowFile=arguments.workflow_path, workflowFileSha256AtRun=hashlib.sha256(at_head).hexdigest(),
                    workflowFileObjectsAtRun=objects),
        'artifact': dict(file_identity(archive), name=arguments.artifact_name, id=github['id'], githubDigest=github['digest'],
                         retainedInRepository=False, retainedOutsideGit=True),
        'trace': dict(file_identity(artifact / 'consumer-trace/trace.jsonl'), file='consumer-trace/trace.jsonl',
                      rows=len(rows), retainedInRepository=False, retainedOutsideGit=True),
        'header': rows[0], 'footer': footer, 'control': control_result,
        'summary': summary,
        'writes': writes(rows),
        'complete': summary['complete'] and run['conclusion'] == 'success',
    }
    with open(arguments.output, 'x') as handle:
        # One container per line keeps the file reviewable without indenting every row.
        handle.write(json.dumps(observation, sort_keys=True, separators=(',', ':')).replace('{"cgroups":', '\n{"cgroups":'))
        handle.write('\n')
    return observation


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('start', 'control', 'stop'):
        command = commands.add_parser(name)
        command.add_argument('--operator-trust-execution', action='store_true')
        command.add_argument('--output', required=True)
    commands.choices['control'].add_argument('--image', required=True)
    commands.choices['control'].add_argument('--record', required=True)
    reduce = commands.add_parser('summarize')
    reduce.add_argument('trace')
    binding = commands.add_parser('bind')
    for name in ('consumer', 'artifact', 'artifact-zip', 'artifact-name', 'artifacts-json', 'run', 'job', 'record', 'workflow-path',
                 'workflow-at-head', 'repository', 'output'):
        binding.add_argument('--' + name, required=True)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == 'bind':
            observation = bind(arguments)
            print(json.dumps({'complete': observation['complete'], 'containers': len(observation['summary']['containers'])}))
            return 0 if observation['complete'] else 1
        if arguments.command == 'summarize':
            summary = summarize(read_trace(arguments.trace))
            print(json.dumps(summary, sort_keys=True))
            return 0 if summary['complete'] else 1
        require(arguments.operator_trust_execution,
                '%s needs --operator-trust-execution; project data and tool arguments cannot grant it' % arguments.command)
        return {'start': start, 'control': control, 'stop': stop_observer}[arguments.command](arguments)
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
