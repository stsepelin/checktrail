"""Synthetic controls for the host-side consumer exec/open trace observer.

Nothing here attaches a probe, starts a container or needs root: bpftrace
output, cgroup trees and container roots are built in temporary directories.
The first argument names the directory holding consumer-trace.py and
consumer-trace.bt, so a changed copy can be tested.
"""
import argparse
import base64
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

DIRECTORY = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('consumer_trace', DIRECTORY / 'consumer-trace.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ID = '3f' * 32
CGROUP = 7341
CGROUP_PATH = '/system.slice/docker-%s.scope' % ID
DEV = (0 << 20) | 137
LOADER_SHA = hashlib.sha256(b'synthetic loader 137').hexdigest()
LIBC_SHA = hashlib.sha256(b'synthetic libc 137').hexdigest()
GIT_ENV = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
           'GIT_AUTHOR_NAME': 'Synthetic', 'GIT_AUTHOR_EMAIL': 'synthetic@example.invalid', 'GIT_AUTHOR_DATE': '2026-12-04T03:00:00Z',
           'GIT_COMMITTER_NAME': 'Synthetic', 'GIT_COMMITTER_EMAIL': 'synthetic@example.invalid', 'GIT_COMMITTER_DATE': '2026-12-04T03:00:00Z'}


def git(repository, *arguments):
    return subprocess.run(['git', '-C', str(repository)] + list(arguments), env=GIT_ENV, check=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60).stdout.decode().strip()


def commit(repository, files):
    """Commit FILES (path -> bytes) on top of the repository's head and return the new commit ID."""
    if not (repository / '.git').exists():
        git(repository, 'init', '-q')
    for name, body in files.items():
        (repository / name).parent.mkdir(parents=True, exist_ok=True)
        (repository / name).write_bytes(body)
    git(repository, 'add', '-A')
    git(repository, 'commit', '-q', '--no-verify', '-m', 'synthetic')
    return git(repository, 'rev-parse', 'HEAD')


def synthetic_objects(path, body, mode=b'100644', directory_mode=b'40000'):
    """A commit holding BODY at PATH, built here without git: its ID and the raw objects from it to the blob."""
    def oid(kind, raw):
        return hashlib.sha1(kind.encode() + b' %d\x00' % len(raw) + raw).hexdigest()
    chain, child, entry_mode = [('blob', body)], oid('blob', body), mode
    for name in reversed(path.split('/')):
        sibling = b'100644 a-sibling\x00' + bytes.fromhex(oid('blob', b'sibling'))
        tree = sibling + entry_mode + b' ' + name.encode() + b'\x00' + bytes.fromhex(child)
        chain.insert(0, ('tree', tree))
        child, entry_mode = oid('tree', tree), directory_mode
    head = b'tree ' + child.encode() + b'\nauthor S <s@example.invalid> 1 +0000\ncommitter S <s@example.invalid> 1 +0000\n\nsynthetic\n'
    chain.insert(0, ('commit', head))
    return oid('commit', head), [{'type': kind, 'oid': oid(kind, raw), 'base64': base64.b64encode(raw).decode()} for kind, raw in chain]


def printf(text):
    return json.dumps({'type': 'printf', 'data': text})


def o_line(path, opener=(DEV, 501), file=(DEV, 9001), access=0, executed=0, cgroup=CGROUP, pid=4242):
    return 'O %d %d %d %d %d %d %d %d %s\n' % (cgroup, pid, opener[0], opener[1], file[0], file[1], access, executed, path)


def x_line(invoked, exe=(DEV, 9001), cgroup=CGROUP, pid=4242):
    return 'X %d %d %d %d %s\n' % (cgroup, pid, exe[0], exe[1], invoked)


class Collect(object):
    def __init__(self):
        self.rows = []

    def __call__(self, row):
        self.rows.append(copy.deepcopy(row))


def recorder(hashes=None):
    sink = Collect()
    rec = m.Recorder(sink, roots=lambda pid: '/proc/%d/root' % pid, pids=lambda path: [])
    rec.calls = []

    def fake_content(event, rec=rec, hashes=hashes):
        key = (event['cgroup'], event['file']['dev'], event['file']['ino'])
        rec.calls.append(key)
        if key in rec.hashes:
            return rec.hashes[key]
        value = (hashes or {}).get(event['path'], {'bytes': 137, 'sha256': 'ab' * 32})
        rec.counts['hashUnavailable' if 'unavailable' in value else 'hashed'] += 1
        rec.hashes[key] = value
        return value
    rec.content = fake_content
    return rec, sink


def feed(rec, lines, attached=5, end=None):
    rec.bpftrace_line(json.dumps({'type': 'attached_probes', 'data': {'probes': attached}}))
    rec.bpftrace_line(printf('B\n'))
    rec.bpftrace_line(printf('C %d %s\n' % (CGROUP, CGROUP_PATH)))
    for line in lines:
        rec.bpftrace_line(printf(line) if not line.startswith('{') else line)
    if end is not False:
        rec.bpftrace_line(printf(end or 'E %d %d 1 0\n' % (
            sum(1 for line in set(lines) if line.startswith('O ')),
            sum(1 for line in set(lines) if line.startswith('X ')))))


class Parse(unittest.TestCase):
    def test_lines(self):
        self.assertEqual(m.parse_line('B\n'), {'kind': 'begin'})
        row = m.parse_line('C 7341 %s\n' % CGROUP_PATH)
        self.assertEqual(row['containerId'], ID)
        self.assertEqual(m.parse_line('C 9 /docker/%s\n' % ID)['containerId'], ID)
        self.assertEqual(m.parse_line('C 9 /scon/container/x/child/docker/%s\n' % ID)['containerId'], ID)
        row = m.parse_line(o_line('/usr/lib/gcc/x86_64-linux-gnu/12/include/std def.h', executed=1))
        self.assertEqual(row['path'], '/usr/lib/gcc/x86_64-linux-gnu/12/include/std def.h')
        self.assertEqual((row['access'], row['exec'], row['pathTruncated']), ('read', True, False))
        self.assertEqual(m.parse_line(o_line('/usr/x', access=1))['access'], 'write')
        self.assertEqual(m.parse_line(o_line('/usr/x', access=2))['access'], 'read-write')
        row = m.parse_line(x_line('/usr/bin/gcc'))
        self.assertEqual((row['exe'], row['invoked']), ({'dev': DEV, 'ino': 9001}, '/usr/bin/gcc'))
        self.assertEqual(m.parse_line('E 3 2 1 0\n'),
                         {'kind': 'end', 'opens': 3, 'execs': 2, 'scopes': 1, 'unresolvedPaths': False})
        self.assertTrue(m.parse_line('E 3 2 1 1\n')['unresolvedPaths'])

    def test_container_id_near_misses(self):
        for path in ('/system.slice/docker-%s.scope' % ID[:-1], '/system.slice/docker-%s.scope.bak' % ID,
                     '/system.slice/docker-%s.scope' % ID.upper(), '/system.slice/containerd.service',
                     '/system.slice/xdocker-%s.scope' % ID, '/kubepods/%s' % ID, '/docker-notes/%s' % ID):
            self.assertIsNone(m.container_id(path), path)
        self.assertEqual(m.container_id('/system.slice/docker-%s.scope/workers' % ID), ID)
        self.assertEqual(m.container_id('/scon/docker/%s/child' % ID), ID)

    def test_truncation_boundary(self):
        stem = '/usr/' + 'a' * 600
        self.assertTrue(m.parse_line(o_line(stem[:511]))['pathTruncated'])
        self.assertFalse(m.parse_line(o_line(stem[:510]))['pathTruncated'])
        self.assertTrue(m.parse_line(x_line(stem[:511]))['nameTruncated'])
        self.assertFalse(m.parse_line(x_line(stem[:510]))['nameTruncated'])

    def test_malformed_refused(self):
        for line in ('B', 'B extra\n', 'C x /docker/a\n', 'C 9\n', o_line('/usr/x').replace(' 4242 ', ' 42a2 '),
                     o_line('/usr/x', access=3), o_line('/usr/x', executed=2), o_line('/usrlocal/x'),
                     o_line('/etc/usr/x'), 'X 1 2 3\n', 'E 1 2\n', 'E 1 2 3\n', 'Q 1\n', ''):
            with self.assertRaises(m.Refused, msg=repr(line)):
                m.parse_line(line)


class Footer(unittest.TestCase):
    def lines(self):
        return [x_line('/usr/bin/gcc', exe=(DEV, 9001)),
                o_line('/usr/bin/x86_64-linux-gnu-gcc-12', file=(DEV, 9001), executed=1),
                o_line('/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h', opener=(DEV, 9002), file=(DEV, 9003)),
                o_line('/usr/lib32/libgcc_s.so.1.dpkg-new', opener=(DEV, 9004), file=(DEV, 9005), access=1)]

    def test_complete(self):
        rec, sink = recorder()
        feed(rec, self.lines())
        footer = rec.footer(0, True)
        self.assertTrue(footer['complete'], footer['incompleteReasons'])
        self.assertEqual(footer['counts']['opens'], 3)
        self.assertEqual(footer['counts']['execs'], 1)
        hashed = [row for row in sink.rows if row['kind'] == 'open' and 'content' in row]
        self.assertEqual(sorted(row['path'] for row in hashed),
                         ['/usr/bin/x86_64-linux-gnu-gcc-12', '/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h'])
        written = [row for row in sink.rows if row['kind'] == 'open' and row['access'] == 'write']
        self.assertEqual(len(written), 1)
        self.assertNotIn('content', written[0])

    def test_cross_cpu_duplicate_is_kept_once(self):
        rec, sink = recorder()
        lines = self.lines()
        feed(rec, lines + [lines[2]], end='E 3 1 1 0\n')
        footer = rec.footer(0, True)
        self.assertTrue(footer['complete'], footer['incompleteReasons'])
        self.assertEqual(footer['counts']['duplicates'], 1)
        self.assertEqual(sum(1 for row in sink.rows if row['kind'] == 'open'), 3)

    def test_kernel_count_mismatch(self):
        for end in ('E 4 1 1 0\n', 'E 2 1 1 0\n', 'E 3 2 1 0\n', 'E 3 1 2 0\n'):
            rec, _ = recorder()
            feed(rec, self.lines(), end=end)
            footer = rec.footer(0, True)
            self.assertFalse(footer['complete'], end)

    def test_stream_faults(self):
        faults = [json.dumps({'type': 'lost_events', 'data': {'events': 3}}),
                  json.dumps({'type': 'helper_error', 'helper': 'map_update_elem', 'retcode': -7}),
                  json.dumps({'type': 'map', 'data': {}}),
                  'not json at all',
                  printf('Z 1\n')]
        for fault in faults:
            rec, _ = recorder()
            feed(rec, self.lines() + [fault])
            footer = rec.footer(0, True)
            self.assertFalse(footer['complete'], fault)

    def test_attachment_end_exit_and_docker(self):
        rec, _ = recorder()
        feed(rec, self.lines(), attached=4)
        self.assertFalse(rec.footer(0, True)['complete'])
        rec, _ = recorder()
        feed(rec, self.lines(), end=False)
        self.assertFalse(rec.footer(0, True)['complete'])
        rec, _ = recorder()
        feed(rec, self.lines())
        self.assertFalse(rec.footer(1, True)['complete'])
        self.assertFalse(rec.footer(0, False)['complete'])
        self.assertTrue(rec.footer(0, True)['complete'])

    def test_unresolved_path_is_incomplete(self):
        rec, _ = recorder()
        feed(rec, self.lines(), end='E 3 1 1 1\n')
        footer = rec.footer(0, True)
        self.assertFalse(footer['complete'])
        self.assertTrue(any('could not resolve' in reason for reason in footer['incompleteReasons']))

    def test_event_after_end(self):
        rec, _ = recorder()
        feed(rec, self.lines())
        rec.bpftrace_line(printf(o_line('/usr/late', file=(DEV, 9999))))
        self.assertFalse(rec.footer(0, True)['complete'])

    def test_event_limit(self):
        rec, _ = recorder()
        with mock.patch.dict(m.LIMITS, {'events': 3}):
            feed(rec, self.lines())
            footer = rec.footer(0, True)
        self.assertFalse(footer['complete'])
        self.assertIn('event limit exceeded', footer['incompleteReasons'])

    def test_truncated_name_is_incomplete(self):
        rec, _ = recorder()
        feed(rec, self.lines() + [x_line('/usr/' + 'b' * 600, exe=(DEV, 9100))])
        footer = rec.footer(0, True)
        self.assertFalse(footer['complete'])
        self.assertIn('truncatedNames: 1', footer['incompleteReasons'])

    def test_started_container_without_cgroup(self):
        rec, _ = recorder()
        feed(rec, self.lines())
        for container in (ID, '4e' * 32):
            rec.docker_event(json.dumps({'Action': 'start', 'Actor': {'ID': container, 'Attributes': {}}}))
        footer = rec.footer(0, True)
        self.assertFalse(footer['complete'])
        self.assertEqual([reason for reason in footer['incompleteReasons'] if 'started container' in reason],
                         ['started container %s has no traced cgroup' % ('4e' * 32)])

    def test_replaced_path_keeps_both_inodes(self):
        rec, sink = recorder()
        path = '/usr/lib32/libgcc_s.so.1'
        feed(rec, [o_line(path, file=(DEV, 400)), o_line(path, file=(DEV, 401))])
        self.assertTrue(rec.footer(0, True)['complete'])
        self.assertEqual(sorted(row['file']['ino'] for row in sink.rows if row['kind'] == 'open'), [400, 401])


class Content(unittest.TestCase):
    """The production hash cache, with only the filesystem walk replaced."""

    def make(self, outcomes):
        sink = Collect()
        rec = m.Recorder(sink, roots=lambda pid: 'root-%d' % pid, pids=lambda path: [])
        calls = []

        def walk(root, path, dev, ino):
            calls.append((root, ino))
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return rec, calls, walk

    def test_one_hash_per_inode(self):
        rec, calls, walk = self.make([{'bytes': 137, 'sha256': '7' * 64}])
        with mock.patch.object(m, 'hash_in_root', walk):
            feed(rec, [o_line('/usr/lib/x86_64-linux-gnu/libc.so.6', opener=(DEV, opener), file=(DEV, 77))
                       for opener in (1, 2, 3)])
        self.assertEqual(calls, [('root-4242', 77)])
        self.assertEqual(rec.counts['hashed'], 1)

    def test_read_write_open_is_hashed(self):
        rec, calls, walk = self.make([{'bytes': 1, 'sha256': '8' * 64}])
        with mock.patch.object(m, 'hash_in_root', walk):
            feed(rec, [o_line('/usr/lib/x', file=(DEV, 78), access=2), o_line('/usr/lib/y', file=(DEV, 79), access=1)])
        self.assertEqual(calls, [('root-4242', 78)])

    def test_unreachable_root_is_retried(self):
        rec, calls, walk = self.make([FileNotFoundError(2, 'No such file or directory'),
                                      {'bytes': 137, 'sha256': '9' * 64}])
        with mock.patch.object(m, 'hash_in_root', walk):
            feed(rec, [o_line('/usr/lib/z', opener=(DEV, 1), file=(DEV, 80), pid=11),
                       o_line('/usr/lib/z', opener=(DEV, 2), file=(DEV, 80), pid=12)])
        self.assertEqual(calls, [('root-11', 80), ('root-12', 80)])
        self.assertEqual(rec.hashes[(CGROUP, DEV, 80)]['sha256'], '9' * 64)

    def test_limit_refusal_is_final(self):
        rec, calls, walk = self.make([m.Refused('traced file exceeds the hashing limit')])
        with mock.patch.object(m, 'hash_in_root', walk):
            feed(rec, [o_line('/usr/lib/big', opener=(DEV, 1), file=(DEV, 81)),
                       o_line('/usr/lib/big', opener=(DEV, 2), file=(DEV, 81))])
        self.assertEqual(len(calls), 1)


class Docker(unittest.TestCase):
    def test_container_rows(self):
        rec, sink = recorder()
        rec.docker_event(json.dumps({'Action': 'start', 'timeNano': 1700000000000000137, 'Actor': {
            'ID': ID, 'Attributes': {'name': 'checktrail-producer-a', 'image': 'img',
                                     'io.checktrail.producer-role': 'go-bootstrap', 'other': 'dropped'}}}))
        self.assertEqual(sink.rows[-1]['labels'], {'io.checktrail.producer-role': 'go-bootstrap'})
        self.assertEqual(sink.rows[-1]['containerId'], ID)
        rec.docker_event('{broken')
        self.assertTrue(rec.problems)


class HashInRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'usr/lib/gcc').mkdir(parents=True)
        self.body = b'synthetic crtbegin.o 137\n'
        self.file = self.root / 'usr/lib/gcc/crtbegin.o'
        self.file.write_bytes(self.body)
        status = os.stat(self.file)
        self.dev = (os.major(status.st_dev) << 20) | os.minor(status.st_dev)
        self.ino = status.st_ino

    def tearDown(self):
        self.tmp.cleanup()

    def test_hashes_the_traced_inode(self):
        value = m.hash_in_root(str(self.root), '/usr/lib/gcc/crtbegin.o', self.dev, self.ino)
        self.assertEqual(value, {'bytes': len(self.body), 'sha256': hashlib.sha256(self.body).hexdigest()})

    def test_replaced_file_refused(self):
        with self.assertRaisesRegex(m.Refused, 'not the traced inode'):
            m.hash_in_root(str(self.root), '/usr/lib/gcc/crtbegin.o', self.dev, self.ino + 1)
        with self.assertRaisesRegex(m.Refused, 'not the traced inode'):
            m.hash_in_root(str(self.root), '/usr/lib/gcc/crtbegin.o', self.dev + 1, self.ino)

    def test_symlinks_refused(self):
        (self.root / 'usr/lib/gcc/link.o').symlink_to('crtbegin.o')
        with self.assertRaises(OSError):
            m.hash_in_root(str(self.root), '/usr/lib/gcc/link.o', self.dev, self.ino)
        (self.root / 'usr/lib64').symlink_to('lib')
        with self.assertRaises(OSError):
            m.hash_in_root(str(self.root), '/usr/lib64/gcc/crtbegin.o', self.dev, self.ino)

    def test_non_regular_refused_without_leaking(self):
        status = os.stat(self.root / 'usr/lib/gcc')
        # Count descriptors: a leaked one sits above the lowest free number,
        # because the walk closes its directory descriptors below it.
        before = len(os.listdir('/dev/fd'))
        for _ in range(5):
            with self.assertRaisesRegex(m.Refused, 'not a regular file'):
                m.hash_in_root(str(self.root), '/usr/lib/gcc', self.dev, status.st_ino)
        self.assertEqual(len(os.listdir('/dev/fd')), before, 'a descriptor leaked')

    def test_non_canonical_refused(self):
        for path in ('usr/lib/gcc/crtbegin.o', '/usr/lib/gcc/../gcc/crtbegin.o', '/usr//lib/gcc/crtbegin.o',
                     '/usr/lib/./gcc/crtbegin.o', '/'):
            with self.assertRaises(m.Refused, msg=path):
                m.hash_in_root(str(self.root), path, self.dev, self.ino)

    def test_size_limit(self):
        with self.assertRaisesRegex(m.Refused, 'hashing limit'):
            m.hash_in_root(str(self.root), '/usr/lib/gcc/crtbegin.o', self.dev, self.ino, limit=len(self.body) - 1)

    def test_recorder_falls_back_to_cgroup_pids(self):
        sink = Collect()
        roots = {11: '/nonexistent-root-137', 12: str(self.root)}
        rec = m.Recorder(sink, roots=lambda pid: roots[pid], pids=lambda path: [11, 12] if path == CGROUP_PATH else [])
        rec.cgroups[CGROUP] = CGROUP_PATH
        event = m.parse_line(o_line('/usr/lib/gcc/crtbegin.o', file=(self.dev, self.ino), pid=11))
        self.assertEqual(rec.content(event)['sha256'], hashlib.sha256(self.body).hexdigest())
        event = m.parse_line(o_line('/usr/lib/gcc/crtbegin.o', file=(self.dev, self.ino + 5), pid=11))
        self.assertIn('not the traced inode', rec.content(event)['unavailable'])
        self.assertEqual(rec.counts['hashUnavailable'], 1)


class CgroupPids(unittest.TestCase):
    def test_namespace_offset(self):
        with tempfile.TemporaryDirectory() as base:
            target = Path(base, 'docker', ID)
            target.mkdir(parents=True)
            (target / 'cgroup.procs').write_text('137\n2741\n')
            self.assertEqual(m.cgroup_pids('/scon/container/x/docker/' + ID, base), [137, 2741])
            self.assertEqual(m.cgroup_pids('/docker/' + ID, base), [137, 2741])
            self.assertEqual(m.cgroup_pids('/docker/' + ID[:-1] + '0', base), [])


def control_rows(**changes):
    cat, loader, libc, data = (DEV, 301), (DEV, 302), (DEV, 303), (DEV, 304)
    rows = [{'kind': 'header'},
            {'kind': 'cgroup', 'cgroup': CGROUP, 'path': CGROUP_PATH, 'containerId': ID},
            {'kind': 'open', 'cgroup': CGROUP, 'path': m.CONTROL['executed'], 'exec': True, 'access': 'read',
             'opener': {'dev': 0, 'ino': 1}, 'file': {'dev': cat[0], 'ino': cat[1]},
             'content': {'bytes': 1, 'sha256': 'c' * 64}},
            {'kind': 'open', 'cgroup': CGROUP, 'path': m.CONTROL['interpreter'], 'exec': True, 'access': 'read',
             'opener': {'dev': 0, 'ino': 1}, 'file': {'dev': loader[0], 'ino': loader[1]},
             'content': {'bytes': 215000, 'sha256': LOADER_SHA}},
            {'kind': 'exec', 'cgroup': CGROUP, 'exe': {'dev': cat[0], 'ino': cat[1]}, 'invoked': m.CONTROL['executed']},
            {'kind': 'open', 'cgroup': CGROUP, 'path': m.CONTROL['library'], 'exec': False, 'access': 'read',
             'opener': {'dev': cat[0], 'ino': cat[1]}, 'file': {'dev': libc[0], 'ino': libc[1]},
             'content': {'bytes': 1926232, 'sha256': LIBC_SHA}},
            {'kind': 'open', 'cgroup': CGROUP, 'path': m.CONTROL['data'], 'exec': False, 'access': 'read',
             'opener': {'dev': cat[0], 'ino': cat[1]}, 'file': {'dev': data[0], 'ino': data[1]},
             'content': {'bytes': 267, 'sha256': 'd' * 64}}]
    for index, change in changes.items():
        position = int(index[1:])
        if change is None:
            del rows[position]
        else:
            rows[position] = dict(rows[position], **change)
    return rows


class Control(unittest.TestCase):
    def test_complete(self):
        result = m.check_control(control_rows(), ID, LOADER_SHA, LIBC_SHA)
        self.assertEqual(result['data']['path'], '/usr/lib/os-release')
        self.assertEqual(result['cgroups'], [CGROUP])

    def test_near_misses(self):
        cases = {
            'exec flag missing on the program': {'r2': {'exec': False}},
            'interpreter opened as data': {'r3': {'exec': False}},
            'library opened for exec': {'r5': {'exec': True}},
            'loader bytes differ': {'r3': {'content': {'bytes': 215000, 'sha256': '0' * 64}}},
            'libc bytes differ': {'r5': {'content': {'bytes': 1926232, 'sha256': '1' * 64}}},
            'libc not hashed': {'r5': {'content': {'unavailable': 'no live process in the container'}}},
            'library read by another program': {'r5': {'opener': {'dev': DEV, 'ino': 999}}},
            'data written, not read': {'r6': {'access': 'write'}},
            'exec event missing': {'r4': None},
            'exec event for another file': {'r4': {'exe': {'dev': DEV, 'ino': 999}}},
            'control in another container': {'r1': {'containerId': '4e' * 32}},
            'out-of-scope path traced': {'r6': {'path': m.CONTROL['outOfScope']}},
        }
        for name, change in cases.items():
            rows = control_rows(**change)
            if name == 'out-of-scope path traced':
                rows = control_rows() + [dict(control_rows()[6], path=m.CONTROL['outOfScope'])]
            with self.assertRaises(m.Refused, msg=name):
                m.check_control(rows, ID, LOADER_SHA, LIBC_SHA)


class Summarize(unittest.TestCase):
    def trace(self):
        rec, sink = recorder({'/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h': {'bytes': 9, 'sha256': '5' * 64}})
        rec.docker_event(json.dumps({'Action': 'create', 'Actor': {'ID': ID, 'Attributes': {'name': 'build-137'}}}))
        feed(rec, [x_line('/usr/bin/gcc', exe=(DEV, 10)),
                   o_line('/usr/bin/x86_64-linux-gnu-gcc-12', opener=(DEV, 5), file=(DEV, 10), executed=1),
                   o_line('/usr/lib/gcc/x86_64-linux-gnu/12/cc1', opener=(DEV, 10), file=(DEV, 11), executed=1),
                   x_line('/usr/lib/gcc/x86_64-linux-gnu/12/cc1', exe=(DEV, 11)),
                   o_line('/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h', opener=(DEV, 11), file=(DEV, 12)),
                   o_line('/usr/lib32/x.dpkg-new', opener=(DEV, 13), file=(DEV, 14), access=1),
                   x_line('/work/a.out', exe=(DEV, 15))])
        sink(rec.footer(0, True))
        return [{'kind': 'header', 'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE}] + sink.rows

    def test_consumption_set(self):
        summary = m.summarize(self.trace())
        self.assertTrue(summary['complete'])
        [container] = summary['containers']
        self.assertEqual((container['container'], container['name']), (ID, 'build-137'))
        executed = {row['path']: row['invoked'] for row in container['executed']}
        self.assertFalse(any(row['nameTruncated'] for row in container['executed']))
        self.assertEqual(executed['/usr/bin/x86_64-linux-gnu-gcc-12'], ['/usr/bin/gcc'])
        self.assertEqual(executed['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'], ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'])
        self.assertEqual(executed['unresolved:%d:15' % DEV], ['/work/a.out'])
        header = [row for row in container['opened'] if row['path'].endswith('stddef.h')][0]
        self.assertEqual(header['openers'], ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'])
        self.assertEqual(header['content'], {'bytes': 9, 'sha256': '5' * 64})
        self.assertEqual((header['exec'], header['access'], header['file']), (False, ['read'], {'dev': DEV, 'ino': 12}))
        self.assertEqual(container['written'], ['/usr/lib32/x.dpkg-new'])

    def test_refusals(self):
        rows = self.trace()
        with self.assertRaises(m.Refused):
            m.summarize(rows[:-1])
        stray = dict([row for row in rows if row['kind'] == 'open'][0], cgroup=CGROUP + 1)
        with self.assertRaises(m.Refused):
            m.summarize(rows[:-1] + [stray, rows[-1]])
        rows[-1] = dict(rows[-1], complete=False, incompleteReasons=['lostEvents: 1'])
        self.assertFalse(m.summarize(rows)['complete'])

    def test_complete_footer_is_rechecked_against_independent_raw_counters(self):
        rows = self.trace()
        footer = rows[-1]
        self.assertTrue(m.summarize(rows)['complete'])
        for key in ('lostEvents', 'helperErrors', 'unparsed', 'unexpectedTypes', 'truncatedNames',
                    'opens', 'execs', 'cgroups', 'dockerEvents', 'hashed', 'hashUnavailable'):
            changed = dict(footer['counts'])
            changed[key] += 1
            with self.subTest(counter=key):
                self.assertFalse(m.summarize(rows[:-1] + [dict(footer, counts=changed)])['complete'])
        for field in footer['counts']:
            for invalid in (False, -1, 0.0, '0', None):
                counts = dict(footer['counts'], **{field:invalid})
                with self.subTest(counter=field, value=invalid):
                    self.assertFalse(m.summarize(rows[:-1] + [dict(footer,counts=counts)])['complete'])
            missing = dict(footer['counts'])
            del missing[field]
            self.assertFalse(m.summarize(rows[:-1] + [dict(footer,counts=missing)])['complete'])
        for change in ({'complete':1}, {'incompleteReasons':None}, {'incompleteReasons':'lost'},
                       {'incompleteReasons':['bpftrace exited before stop']}, {'complete':False},
                       {'bpftraceExitCode':1}, {'bpftraceExitCode':False}, {'kernelCounts':None},
                       *({'kernelCounts':dict(footer['kernelCounts'], **{field:value})}
                         for field,value in [('kind','begin'), ('unresolvedPaths',True), ('unresolvedPaths',0),
                                             ('opens',True), ('execs',0.0), ('scopes',True)])):
            with self.subTest(change=change):
                self.assertFalse(m.summarize(rows[:-1] + [dict(footer, **change)])['complete'])
        # Duplicate notifications discarded by the recorder are valid. A repeated
        # retained event contradicts the recorder's deduplicated output.
        counts = dict(footer['counts'], duplicates=1)
        self.assertTrue(m.summarize(rows[:-1] + [dict(footer,counts=counts)])['complete'])
        event = next(row for row in rows if row['kind'] == 'open')
        self.assertFalse(m.summarize(rows[:-1] + [event, dict(footer,counts=counts)])['complete'])

    def test_retained_rows_must_reproduce_the_footer(self):
        rows = self.trace()
        self.assertTrue(m.summarize(rows)['complete'])
        for kind in ('open', 'exec', 'cgroup'):
            dropped = [rows[0]] + [row for row in rows[1:-1] if row['kind'] != kind] + [rows[-1]]
            if kind != 'cgroup':
                summary = m.summarize(dropped)
                self.assertFalse(summary['complete'], kind)
            else:
                with self.assertRaises(m.Refused):
                    m.summarize(dropped)
        started = rows[:-1] + [{'kind': 'container', 'action': 'start', 'containerId': '4e' * 32}, rows[-1]]
        summary = m.summarize(started)
        self.assertFalse(summary['complete'])
        self.assertIn('started container %s has no traced cgroup' % ('4e' * 32), summary['incompleteReasons'])

    def test_retained_docker_rows_must_reproduce_the_footer(self):
        rows = self.trace()
        self.assertEqual(sum(1 for row in rows if row['kind'] == 'container'), 1)
        dropped = [row for row in rows if row['kind'] != 'container']
        summary = m.summarize(dropped)
        self.assertFalse(summary['complete'])
        self.assertIn('retained 0 Docker rows, the observer received 1', summary['incompleteReasons'])

    def test_inode_also_opened_for_writing_is_flagged(self):
        rows = self.trace()
        header = [row for row in rows if row['kind'] == 'open' and row['path'].endswith('stddef.h')][0]
        [container] = m.summarize(rows)['containers']
        self.assertFalse([row for row in container['opened'] if row['path'].endswith('stddef.h')][0]['openedForWriting'])
        writer = dict(header, access='read-write', opener={'dev': DEV, 'ino': 77})
        footer = copy.deepcopy(rows[-1])
        footer['kernelCounts']['opens'] += 1
        footer['counts']['opens'] += 1
        summary = m.summarize(rows[:-1] + [writer, footer])
        self.assertTrue(summary['complete'])
        [container] = summary['containers']
        self.assertTrue([row for row in container['opened'] if row['path'].endswith('stddef.h')][0]['openedForWriting'])

    def test_incomplete_summary_exits_nonzero(self):
        rows = self.trace()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'trace.jsonl')
            for retained, expected in ((rows, 0), ([row for row in rows if row['kind'] != 'exec'], 1)):
                path.write_text(''.join(json.dumps(row) + '\n' for row in retained))
                with mock.patch('sys.stdout'):
                    self.assertEqual(m.main(['summarize', str(path)]), expected)

    def test_replaced_path_is_two_entries(self):
        rows = self.trace()
        opens = [row for row in rows if row['kind'] == 'open' and row['path'].endswith('stddef.h')]
        later = dict(opens[0], file={'dev': DEV, 'ino': 512}, content={'bytes': 10, 'sha256': '6' * 64})
        rows = rows[:-1] + [later, dict(rows[-1], kernelCounts=dict(rows[-1]['kernelCounts'],
                                                                    opens=rows[-1]['kernelCounts']['opens'] + 1))]
        [container] = m.summarize(rows)['containers']
        versions = [row for row in container['opened'] if row['path'].endswith('stddef.h')]
        self.assertEqual([row['content']['sha256'] for row in versions], ['5' * 64, '6' * 64])

    def test_read_trace_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'trace.jsonl')
            path.write_text(json.dumps({'kind': 'header', 'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE}) + '\n')
            self.assertEqual(len(m.read_trace(path)), 1)
            for header in ({'kind': 'header', 'schemaVersion': 2, 'profile': m.PROFILE},
                           {'kind': 'header', 'schemaVersion': 1, 'profile': 'other'}, {'kind': 'open'}):
                path.write_text(json.dumps(header) + '\n')
                with self.assertRaises(m.Refused):
                    m.read_trace(path)


class ProgramAgreement(unittest.TestCase):
    """The reader's expectations match the bpftrace program it attaches."""

    def setUp(self):
        self.text = (DIRECTORY / 'consumer-trace.bt').read_text()

    def test_scope_constants(self):
        self.assertIn('0x%x' % m.OVERLAY_SUPER_MAGIC, self.text)
        self.assertIn('strncmp($p, "%s", %d) == 0' % (m.PATH_PREFIX, len(m.PATH_PREFIX)), self.text)
        self.assertEqual(int(re.search(r'max_strlen = (\d+);', self.text).group(1)), m.PRINTED_PATH_LIMIT + 1)
        self.assertIn('path($file->f_path, %d)' % (m.PRINTED_PATH_LIMIT + 1), self.text)

    def test_probe_count(self):
        probes = re.findall(r'(?m)^(BEGIN|END|tracepoint:\S+|fexit:\S+)$', self.text)
        self.assertEqual(len(probes), m.PROBES)

    def test_printf_shapes_parse(self):
        formats = re.findall(r'printf\("([^"]*)"', self.text)
        # %u carries devices and the access mode, %d the pid and exec flag.
        samples = {'%llu': '7341', '%d': '1', '%u': '0', '%lu': '9001', '%s': '/usr/x'}
        for fmt in formats:
            line = re.sub(r'%(llu|lu|u|d|s)', lambda match: samples[match.group(0)], fmt).replace('\\n', '\n')
            if line.startswith('C '):
                line = line.replace('/usr/x', CGROUP_PATH)
            m.parse_line(line)


class WorkflowAtHead(unittest.TestCase):
    """The workflow bytes are accepted only through a hash chain from the run head to the file."""
    PATH = '.github/workflows/consumer-trace-x.yml'
    BODY = b'name: trace 5309\n'

    def test_the_chain_from_the_head_yields_the_file(self):
        head, objects = synthetic_objects(self.PATH, self.BODY)
        self.assertEqual(m.workflow_at_head(head, self.PATH, objects), self.BODY)

    def test_an_executable_workflow_file_is_still_a_regular_file(self):
        head, objects = synthetic_objects(self.PATH, self.BODY, mode=b'100755')
        self.assertEqual(m.workflow_at_head(head, self.PATH, objects), self.BODY)

    def test_broken_chains_are_refused(self):
        head, objects = synthetic_objects(self.PATH, self.BODY)
        other, _ = synthetic_objects(self.PATH, b'name: other 5309\n')
        tampered = copy.deepcopy(objects)
        tampered[-1]['base64'] = base64.b64encode(b'name: trace 5310\n').decode()
        relabelled = copy.deepcopy(objects)
        relabelled[-1]['oid'] = hashlib.sha1(b'blob 17\x00name: trace 5310\n').hexdigest()
        extra = copy.deepcopy(objects)
        extra[2]['note'] = 'x'
        cases = {'another head': (other, self.PATH, objects, 'is not the commit'),
                 'abbreviated head': (head[:12], self.PATH, objects, 'not a full commit ID'),
                 'changed bytes': (head, self.PATH, tampered, 'does not hash to'),
                 'relabelled blob': (head, self.PATH, relabelled, 'is not the blob'),
                 'missing blob': (head, self.PATH, objects[:-1], 'do not run from the commit'),
                 'extra object': (head, self.PATH, objects + objects[-1:], 'do not run from the commit'),
                 'extra field': (head, self.PATH, extra, 'is not the tree'),
                 'other path': (head, '.github/workflows/consumer-trace-y.yml', objects, 'no single entry named consumer-trace-y.yml'),
                 'no objects': (head, self.PATH, None, 'do not run from the commit')}
        for name, (given_head, path, given, message) in cases.items():
            with self.assertRaisesRegex(m.Refused, message, msg=name):
                m.workflow_at_head(given_head, path, given)

    def test_a_link_or_a_file_in_place_of_a_directory_is_refused(self):
        head, objects = synthetic_objects(self.PATH, self.BODY, mode=b'120000')
        with self.assertRaisesRegex(m.Refused, 'consumer-trace-x.yml is not a regular file'):
            m.workflow_at_head(head, self.PATH, objects)
        head, objects = synthetic_objects(self.PATH, self.BODY, directory_mode=b'100644')
        with self.assertRaisesRegex(m.Refused, 'is not a directory'):
            m.workflow_at_head(head, self.PATH, objects)


class Bind(unittest.TestCase):
    """The public observation is derived again from the raw artifact, not copied from it."""
    WORKFLOW = b'name: trace 4127\non: push\n'

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.repository = Path(cls.folder.name)
        cls.head = commit(cls.repository, {'.github/workflows/consumer-trace-x.yml': cls.WORKFLOW, 'README': b'synthetic\n'})
        # The repository moves on after the run; binding still reads the run's own head.
        cls.later = commit(cls.repository, {'.github/workflows/consumer-trace-x.yml': b'name: trace 9001\non: push\n'})

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def rows(self):
        hashes = {m.CONTROL['interpreter']: {'bytes': 215000, 'sha256': LOADER_SHA},
                  m.CONTROL['library']: {'bytes': 1926232, 'sha256': LIBC_SHA}}
        rec, sink = recorder(hashes)
        rec.docker_event(json.dumps({'Action': 'start', 'Actor': {'ID': ID, 'Attributes': {'name': 'control-137'}}}))
        cat = (DEV, 301)
        feed(rec, [o_line(m.CONTROL['executed'], opener=(DEV, 5), file=cat, executed=1),
                   o_line(m.CONTROL['interpreter'], opener=(DEV, 5), file=(DEV, 302), executed=1),
                   x_line(m.CONTROL['executed'], exe=cat),
                   o_line(m.CONTROL['library'], opener=cat, file=(DEV, 303)),
                   o_line(m.CONTROL['data'], opener=cat, file=(DEV, 304))])
        sink(rec.footer(0, True))
        return [{'kind': 'header', 'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE}] + sink.rows

    def write(self, directory, rows, summary=None, footer=None, control=None, attempt=1, created='2026-12-04T04:11:20Z', head=None):
        head = head or self.head
        root = Path(directory, 'artifact')
        (root / 'consumer-trace').mkdir(parents=True)
        (root / 'consumer-trace/trace.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))
        (root / 'consumer-trace/footer.json').write_text(json.dumps(footer or rows[-1]))
        (root / 'consumer-trace/control.json').write_text(json.dumps(control or m.check_control(rows, ID, LOADER_SHA, LIBC_SHA)))
        (root / 'consumer-trace-summary.json').write_text(json.dumps(summary or m.summarize(rows)))
        record = {'consumers': [{'executedEntryPoints': [{'loadedLibraries': [
            {'path': m.CONTROL['interpreter'], 'sha256': LOADER_SHA}, {'path': m.CONTROL['library'], 'sha256': LIBC_SHA}]}]}]}
        Path(directory, 'record.json').write_text(json.dumps(record))
        step = {'name': 'Set up job', 'conclusion': 'success', 'startedAt': '2026-12-04T03:48:18Z', 'completedAt': '2026-12-04T03:48:19Z', 'number': 1}
        run = {'databaseId': 137, 'url': 'https://example.invalid/runs/137', 'attempt': attempt, 'event': 'push', 'headSha': head,
               'headBranch': 'pr/consumer-trace/x-1', 'workflowName': 'trace', 'status': 'completed', 'conclusion': 'success',
               'jobs': [{'name': 'trace-job', 'databaseId': 2741, 'conclusion': 'success', 'startedAt': '2026-12-04T03:48:18Z',
                         'completedAt': '2026-12-04T04:11:22Z', 'steps': [step]}]}
        Path(directory, 'run.json').write_text(json.dumps(run))
        Path(directory, 'workflow.yml').write_bytes(self.WORKFLOW)
        Path(directory, 'artifacts.json').write_text('{}')
        with zipfile.ZipFile(Path(directory, 'artifact.zip'), 'w') as archive:
            for name in m.ARTIFACT_FILES:
                archive.write(root / name, name)
        digest = 'sha256:' + m.file_identity(Path(directory, 'artifact.zip'))['sha256']
        Path(directory, 'artifacts.json').write_text(json.dumps({'artifacts': [
            {'id': 2741, 'name': 'consumer-trace-x-137-%d' % attempt, 'digest': digest, 'created_at': created,
             'workflow_run': {'id': 137, 'head_sha': head}},
            {'id': 2742, 'name': 'original-x-137-%d' % attempt, 'digest': 'sha256:' + '0' * 64, 'created_at': created,
             'workflow_run': {'id': 137, 'head_sha': head}}]}))
        return type('A', (), {'consumer': 'go-c-root-bootstrap', 'artifact': str(root), 'artifact_zip': str(Path(directory, 'artifact.zip')),
                              'artifact_name': 'consumer-trace-x-137-%d' % attempt, 'artifacts_json': str(Path(directory, 'artifacts.json')),
                              'run': str(Path(directory, 'run.json')), 'job': 'trace-job',
                              'record': str(Path(directory, 'record.json')), 'workflow_path': '.github/workflows/consumer-trace-x.yml',
                              'workflow_at_head': str(Path(directory, 'workflow.yml')), 'repository': str(self.repository),
                              'output': str(Path(directory, 'observation.json'))})()

    def test_the_workflow_digest_is_that_of_the_file_at_the_run_head(self):
        with tempfile.TemporaryDirectory() as directory:
            run = m.bind(self.write(directory, self.rows()))['run']
        self.assertEqual(run['workflowFileSha256AtRun'], hashlib.sha256(self.WORKFLOW).hexdigest())
        self.assertEqual(m.workflow_at_head(self.head, run['workflowFile'], run['workflowFileObjectsAtRun']), self.WORKFLOW)
        self.assertEqual([row['type'] for row in run['workflowFileObjectsAtRun']], ['commit', 'tree', 'tree', 'tree', 'blob'])
        self.assertEqual(run['workflowFileObjectsAtRun'][0]['oid'], self.head)

    def test_a_workflow_file_other_than_the_one_at_the_run_head_is_refused(self):
        later = m.workflow_at_head(self.later, '.github/workflows/consumer-trace-x.yml',
                                   m.workflow_objects(self.repository, self.later, '.github/workflows/consumer-trace-x.yml'))
        for body in (later, self.WORKFLOW + b'# 7\n'):
            with tempfile.TemporaryDirectory() as directory:
                arguments = self.write(directory, self.rows())
                Path(arguments.workflow_at_head).write_bytes(body)
                with self.assertRaisesRegex(m.Refused, 'not .github/workflows/consumer-trace-x.yml at the run head ' + self.head, msg=body):
                    m.bind(arguments)

    def test_a_run_head_the_repository_does_not_hold_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(m.Refused, 'holds no commit ' + '9' * 40):
                m.bind(self.write(directory, self.rows(), head='9' * 40))

    def test_a_workflow_the_run_head_does_not_hold_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            arguments = self.write(directory, self.rows())
            arguments.workflow_path, arguments.artifact_name = '.github/workflows/consumer-trace-z.yml', 'consumer-trace-z-137-1'
            listing = json.loads(Path(arguments.artifacts_json).read_text())
            listing['artifacts'][0]['name'] = arguments.artifact_name
            Path(arguments.artifacts_json).write_text(json.dumps(listing))
            with self.assertRaisesRegex(m.Refused, 'no single entry named consumer-trace-z.yml'):
                m.bind(arguments)

    def test_observation_is_derived_from_the_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = self.rows()
            observation = m.bind(self.write(directory, rows))
            self.assertTrue(observation['complete'])
            self.assertEqual(observation['summary'], m.summarize(rows))
            self.assertEqual(observation['run']['runId'], 137)
            self.assertEqual(observation['trace']['sha256'], m.file_identity(Path(directory, 'artifact/consumer-trace/trace.jsonl'))['sha256'])
            self.assertEqual(observation['trace']['rows'], len(rows))
            self.assertEqual(json.loads(Path(directory, 'observation.json').read_text()), observation)

    def test_tampered_artifact_is_refused(self):
        rows = self.rows()
        summary = m.summarize(rows)
        summary['containers'][0]['opened'].pop()
        footer = dict(rows[-1], counts=dict(rows[-1]['counts'], opens=3))
        control = dict(m.check_control(rows, ID, LOADER_SHA, LIBC_SHA), interpreterSha256='0' * 64)
        for name, change, message in (('summary', {'summary': summary}, 'uploaded summary differs'),
                                      ('footer', {'footer': footer}, 'footer.json differs'),
                                      ('control', {'control': control}, 'control.json differs')):
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(m.Refused, message, msg=name):
                    m.bind(self.write(directory, rows, **change))

    def test_archive_of_another_run_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            arguments = self.write(directory, self.rows())
            with zipfile.ZipFile(arguments.artifact_zip, 'w') as archive:
                for name in m.ARTIFACT_FILES:
                    body = Path(arguments.artifact, name).read_bytes()
                    archive.writestr(name, body + b' ' if name.endswith('trace.jsonl') else body)
            with self.assertRaisesRegex(m.Refused, 'does not hold the bytes of consumer-trace/trace.jsonl'):
                m.bind(arguments)

    def test_artifact_must_be_the_one_github_recorded_for_the_run(self):
        for change, message in (({'digest': 'sha256:' + '1' * 64}, 'not the one GitHub recorded'),
                                ({'workflow_run': {'id': 138, 'head_sha': 'f' * 40}}, 'belongs to another run or head'),
                                ({'workflow_run': {'id': 137, 'head_sha': 'e' * 40}}, 'belongs to another run or head'),
                                ({'name': 'consumer-trace-y'}, 'no single artifact named consumer-trace-x-137-1')):
            with tempfile.TemporaryDirectory() as directory:
                arguments = self.write(directory, self.rows())
                listing = json.loads(Path(arguments.artifacts_json).read_text())
                listing['artifacts'][0].update(change)
                Path(arguments.artifacts_json).write_text(json.dumps(listing))
                with self.assertRaisesRegex(m.Refused, message, msg=str(change)):
                    m.bind(arguments)

    def test_an_artifact_of_another_attempt_of_the_same_run_is_refused(self):
        # A rerun keeps the run ID and head; only the attempt tells attempt 1's upload from attempt 2's job.
        with tempfile.TemporaryDirectory() as directory:
            arguments = self.write(directory, self.rows(), attempt=2, created='2026-12-04T05:30:07Z')
            run = json.loads(Path(arguments.run).read_text())
            run['jobs'][0].update(startedAt='2026-12-04T05:02:41Z', completedAt='2026-12-04T05:30:11Z')
            Path(arguments.run).write_text(json.dumps(run))
            listing = json.loads(Path(arguments.artifacts_json).read_text())
            listing['artifacts'][0]['name'] = arguments.artifact_name = 'consumer-trace-x-137-1'
            Path(arguments.artifacts_json).write_text(json.dumps(listing))
            with self.assertRaisesRegex(m.Refused, 'not the one the workflow uploads for run 137 attempt 2'):
                m.bind(arguments)

    def test_an_upload_outside_this_attempts_job_is_refused(self):
        for created in ('2026-12-04T03:48:17Z', '2026-12-04T04:11:23Z', '2026-12-04T04:11:20+00:00', '2026-12-04 04:11:20'):
            with tempfile.TemporaryDirectory() as directory:
                arguments = self.write(directory, self.rows(), created=created)
                message = 'not uploaded during this attempt' if created.endswith('Z') else 'not a UTC GitHub timestamp'
                with self.assertRaisesRegex(m.Refused, message, msg=created):
                    m.bind(arguments)

    def test_an_upload_at_either_edge_of_its_attempts_job_is_bound_to_that_attempt(self):
        for attempt, created in ((1, '2026-12-04T03:48:18Z'), (1, '2026-12-04T04:11:22Z'), (2, '2026-12-04T04:00:41Z')):
            with tempfile.TemporaryDirectory() as directory:
                observation = m.bind(self.write(directory, self.rows(), attempt=attempt, created=created))
                self.assertEqual((observation['run']['runAttempt'], observation['artifact']['name']),
                                 (attempt, 'consumer-trace-x-137-%d' % attempt), msg=created)

    def test_the_workflow_must_be_a_consumer_trace_workflow(self):
        for path in ('.github/workflows/x.yml', 'consumer-trace-x.yml', '.github/workflows/sub/consumer-trace-x.yml'):
            with tempfile.TemporaryDirectory() as directory:
                arguments = self.write(directory, self.rows())
                arguments.workflow_path = path
                with self.assertRaisesRegex(m.Refused, 'not a consumer-trace workflow', msg=path):
                    m.bind(arguments)

    def test_missing_artifact_file_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            arguments = self.write(directory, self.rows())
            Path(arguments.artifact, 'consumer-trace/control.json').unlink()
            with self.assertRaisesRegex(m.Refused, 'artifact lacks consumer-trace/control.json'):
                m.bind(arguments)

    def test_writes_are_listed_by_inode_with_their_program(self):
        rec, sink = recorder()
        dpkg, cc1 = (DEV, 9), (DEV, 10)
        feed(rec, [o_line('/usr/bin/dpkg', opener=(DEV, 5), file=dpkg, executed=1),
                   o_line('/usr/lib32/libgcc_s.so.1.dpkg-new', opener=dpkg, file=(DEV, 701), access=1),
                   o_line('/usr/lib32/libgcc_s.so.1', opener=cc1, file=(DEV, 701)),
                   o_line('/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h', opener=cc1, file=(DEV, 702), access=2)])
        rows = [{'kind': 'header'}] + sink.rows
        self.assertEqual(m.writes(rows), [
            {'container': ID, 'file': {'dev': DEV, 'ino': 701}, 'path': '/usr/lib32/libgcc_s.so.1.dpkg-new', 'access': 'write', 'opener': '/usr/bin/dpkg'},
            {'container': ID, 'file': {'dev': DEV, 'ino': 702}, 'path': '/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h',
             'access': 'read-write', 'opener': 'unresolved:%d:10' % DEV}])

    def test_failed_run_is_not_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            arguments = self.write(directory, self.rows())
            run = json.loads(Path(arguments.run).read_text())
            Path(arguments.run).write_text(json.dumps(dict(run, conclusion='failure')))
            self.assertFalse(m.bind(arguments)['complete'])


class Stop(unittest.TestCase):
    def run_stop(self, directory, start_ticks):
        kills = []
        with mock.patch.object(m, 'process_start', lambda pid: start_ticks), \
                mock.patch.object(m.os, 'kill', lambda pid, sig: kills.append(pid)), \
                mock.patch.dict(m.LIMITS, {'stopSeconds': 0}), mock.patch('sys.stdout'):
            try:
                code = m.stop_observer(type('A', (), {'output': directory})())
            except m.Refused:
                code = 'refused'
        return code, kills

    def test_identity_before_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'observer.pid').write_text(json.dumps({'pid': 4242, 'startTicks': 137}))
            self.assertEqual(self.run_stop(directory, 138), ('refused', []))
            self.assertEqual(self.run_stop(directory, 137), ('refused', [4242]))
            Path(directory, 'footer.json').write_text(json.dumps({'complete': True, 'incompleteReasons': []}))
            self.assertEqual(self.run_stop(directory, 137), (0, []))


class ControlImage(unittest.TestCase):
    def test_image_must_be_the_record_image(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'ready.json').write_text('{}')
            record = Path(directory, 'record.json')
            record.write_text(json.dumps({'image': {'reference': 'docker.io/coqorg/coq@sha256:' + '1' * 64},
                                          'consumers': []}))
            arguments = type('A', (), {'output': directory, 'record': str(record),
                                       'image': 'docker.io/coqorg/coq@sha256:' + '2' * 64})()
            with mock.patch.object(m.subprocess, 'Popen', side_effect=AssertionError('docker started')):
                with self.assertRaisesRegex(m.Refused, 'pinned image'):
                    m.control(arguments)


class OperatorTrust(unittest.TestCase):
    def test_operator_steps_refuse_without_trust(self):
        for command in ('start', 'stop'):
            with mock.patch('sys.stderr'):
                self.assertEqual(m.main([command, '--output', '/nonexistent-137']), 2)
        with mock.patch('sys.stderr'):
            self.assertEqual(m.main(['control', '--output', '/x', '--image', 'i', '--record', 'r']), 2)



class OriginalU14Intake(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('original_glibc_trace', DIRECTORY / 'consumer-trace-original-build.py')
        self.intake = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.intake)
        self.control = '09' * 32
        self.build = '37' * 32
        self.name = 'checktrail-producer-79d1173a-b788-45e8-a114-05deca47cfa4'

    def test_bind_replays_only_same_repository_and_attempt_and_retains_native_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            repository = folder / 'repo'
            repository.mkdir()
            fixture = Bind()
            fixture.repository = repository
            source = DIRECTORY.parent.parent
            fixture.WORKFLOW = (source / self.intake.WORKFLOW).read_bytes()
            self.assertIn('228e80a3aa149ab475402246d4a36517c0670bcc02a2f75f08a5cf0f790897ba',
                          self.intake.POLICY['U14_OBSERVER_FILES']['observer'][1])
            tools = {path: (source / path).read_bytes() for path in self.intake.OBSERVER_FILES.values()}
            signed = json.loads((source / self.intake.RECORD).read_text())
            loader, library = m.control_pins(signed)
            pins = mock.patch.multiple(sys.modules[__name__], LOADER_SHA=loader, LIBC_SHA=library)
            pins.start()
            self.addCleanup(pins.stop)
            control_record = {'consumers':[{'executedEntryPoints':[{'loadedLibraries':[
                {'path':m.CONTROL['interpreter'],'sha256':LOADER_SHA}, {'path':m.CONTROL['library'],'sha256':LIBC_SHA}]}]}]}
            catalog_path = 'scripts/producer-qualification/c-producer-profiles.v1.json'
            package = {'package':'lib32gcc-12-dev','version':'12.2.0-14+deb12u1','architecture':'amd64','sourceDeclaration':'gcc-12'}
            catalog = {'profiles':{'glibc':{'files':[package]}}}
            head = commit(repository, {self.intake.WORKFLOW: fixture.WORKFLOW,
                self.intake.RECORD:json.dumps(control_record).encode(),catalog_path:json.dumps(catalog).encode(), **tools})
            rows = fixture.rows()
            rows[0]['host'] = {name: dict(self.intake.REPLAY['pin'](tools[path]), path=path)
                               for name, path in self.intake.OBSERVER_FILES.items()}
            rows[-1:-1] = [{'kind':'container','action':'start','containerId':self.build,'name':self.name},
                           {'kind':'cgroup','cgroup':7142,'path':'/system.slice/docker-%s.scope' % self.build,
                            'containerId':self.build}]
            rows[-1]['counts']['dockerEvents'] += 1
            rows[-1]['counts']['cgroups'] += 1
            rows[-1]['kernelCounts']['scopes'] += 1
            original = fixture.write(folder, rows, attempt=4, head=head)
            arguments = argparse.Namespace(**{key:getattr(original,key) for key in (
                'artifact','artifact_zip','artifacts_json','run','record','workflow_at_head','repository','output')})
            arguments.artifact_name = 'consumer-trace-glibc-u14-137-4'
            arguments.original_artifact_zip = folder / 'original.zip'
            arguments.run_api = folder / 'run-api.json'
            run = json.loads(Path(arguments.run).read_text())
            run.update(event='workflow_dispatch',headBranch='main',workflowName='u14 GLIBC consumer exec and open trace')
            run['jobs'][0]['name'] = self.intake.JOB
            steps = run['jobs'][0]['steps']
            phases = ['Provision the qualified GLIBC Docker Engine', self.intake.CALIBRATION, self.intake.NATIVE, 'Restore the stock Docker Engine']
            steps.extend(dict(steps[0], name=name) for name in phases)
            Path(arguments.run).write_text(json.dumps(run))
            owner = {'id':1379231839,'full_name':'stsepelin/checktrail'}
            raw_run = {'id':137,'run_attempt':4,'head_sha':head,'head_branch':'main','event':'workflow_dispatch',
                       'path':self.intake.WORKFLOW,'repository':owner,'head_repository':owner,
                       'status':'completed','conclusion':'success'}
            receipt = b'synthetic receipt 137'
            inventory = b'lib32gcc-12-dev\t12.2.0-14+deb12u1\tamd64\n'
            inner_path = folder / 'inner.zip'
            with zipfile.ZipFile(inner_path, 'w') as archive:
                archive.writestr('result/receipt.json', receipt)
                archive.writestr('result/work/installed-build-package-identities.txt', inventory)
            inner = inner_path.read_bytes()
            with zipfile.ZipFile(arguments.original_artifact_zip, 'w') as archive:
                archive.writestr(self.intake.ORIGINAL_MEMBER, inner)
            listing_path = Path(arguments.artifacts_json)
            listing = json.loads(listing_path.read_text())
            trace, build = listing['artifacts']
            with zipfile.ZipFile(arguments.artifact_zip,'a') as archive:
                archive.writestr('consumer-trace/control.cid', ID)
            trace_pin = self.intake.file_identity(arguments.artifact_zip)
            trace.update(name=arguments.artifact_name,digest='sha256:'+trace_pin['sha256'],size_in_bytes=trace_pin['bytes'])
            build_pin = self.intake.file_identity(arguments.original_artifact_zip)
            build.update(name='original-glibc-137-4',size_in_bytes=build_pin['bytes'],digest='sha256:' + build_pin['sha256'])
            for item in (trace,build):
                item['workflow_run'].update(head_branch='main',repository_id=1379231839,head_repository_id=1379231839)
            listing_path.write_text(json.dumps(listing))
            replayed = {'state':'retained-original-glibc-observation-replayed','originalCommandExitCode':0,
                        'traceJoin':{'head':head,'samples':[{'id':self.build,'name':self.name,'nativeStarted':True}],
                                     **{key:self.intake.REPLAY['pin'](key.encode())
                                        for key in ('startup','receipt','installedPackageIdentities')}}}

            replayed['traceJoin']['receipt'] = self.intake.REPLAY['pin'](receipt)
            replayed['traceJoin']['installedPackageIdentities'] = self.intake.REPLAY['pin'](inventory)

            def replay(path, repo, profile, *, trace_join):
                self.assertEqual((path.read_bytes(),Path(repo),profile,trace_join),(inner,repository,'glibc',True))
                return replayed

            with mock.patch.dict(self.intake.REPLAY, replay=mock.Mock(side_effect=replay)):
                for patch, reason in (({'head_repository':dict(owner,id=109)},'another repository'),
                                      ({'run_attempt':3},'differs from the u14 trace attempt')):
                    arguments.run_api.write_text(json.dumps(dict(raw_run,**patch)))
                    with self.subTest(patch=patch), self.assertRaisesRegex(self.intake.TRACE['Refused'],reason):
                        self.intake.bind(arguments)
                    self.assertFalse(Path(arguments.output).exists())
                self.intake.REPLAY['replay'].assert_not_called()
                arguments.run_api.write_text(json.dumps(raw_run))
                # Drop, skip or transpose each required phase while preserving all the others.
                prefix, required = steps[:-4], steps[-4:]
                changes = [required[:i] + required[i + 1:] for i in range(4)]
                changes += [required[:i] + [dict(required[i], conclusion='skipped')] + required[i + 1:] for i in range(4)]
                changes += [[required[0], required[2], required[1], required[3]]]
                for changed in changes:
                    altered = prefix + changed
                    broken = dict(run,jobs=[dict(run['jobs'][0],steps=altered)])
                    Path(arguments.run).write_text(json.dumps(broken))
                    with self.assertRaisesRegex(self.intake.TRACE['Refused'],'successful calibration'):
                        self.intake.bind(arguments)
                Path(arguments.run).write_text(json.dumps(run))
                self.intake.REPLAY['replay'].assert_not_called()
                # Re-seal the modified ZIP so digest verification alone would accept it.
                archive_path = Path(arguments.artifact_zip)
                pristine = archive_path.read_bytes()
                valid_listing = listing_path.read_bytes()
                with zipfile.ZipFile(archive_path) as archive:
                    contents = {name: archive.read(name) for name in archive.namelist()}
                raw_name = 'consumer-trace/trace.jsonl'
                footer_name = 'consumer-trace/footer.json'
                ctrl_name = 'consumer-trace/control.json'
                raw_lines = contents[raw_name].splitlines()
                lost = json.loads(raw_lines[-1])
                lost['counts']['lostEvents'] = 1
                lost_footer = json.dumps(lost).encode()
                corrupt = {raw_name:b'\n'.join([*raw_lines[:-1], lost_footer]) + b'\n', footer_name:lost_footer}
                # Rehashing the fixture's transport and repeating the forged footer in
                # both members cannot turn the old uploaded summary into a valid one.
                for changes, reason in (
                        (corrupt, 'uploaded summary differs'),
                        ({footer_name:json.dumps(dict(json.loads(contents[footer_name]),complete=1)).encode()}, 'footer.json differs'),
                        ({'consumer-trace/control.cid':self.build.encode()}, 'control container ID'),
                        ({ctrl_name:None}, 'Missing, duplicate or oversized'),
                        ({ctrl_name:json.dumps(dict(json.loads(contents[ctrl_name]),executed='/bin/true')).encode()},
                         'control.json differs')):
                    with zipfile.ZipFile(archive_path, 'w') as archive:
                        for name, raw in {**contents, **changes}.items():
                            if raw is not None:
                                archive.writestr(name, raw)
                    pin = self.intake.file_identity(archive_path)
                    trace.update(digest='sha256:' + pin['sha256'], size_in_bytes=pin['bytes'])
                    listing_path.write_text(json.dumps(listing))
                    with self.subTest(members=list(changes), reason=reason), self.assertRaisesRegex(self.intake.TRACE['Refused'], reason):
                        self.intake.bind(arguments)
                    self.intake.REPLAY['replay'].assert_not_called()
                archive_path.write_bytes(pristine)
                listing_path.write_bytes(valid_listing)
                replayed['traceJoin']['head'] = '09' * 20
                with self.assertRaisesRegex(self.intake.TRACE['Refused'],'belongs to another Git head'):
                    self.intake.bind(arguments)
                self.assertFalse(Path(arguments.output).exists())
                replayed['traceJoin']['head'] = head
                bound = self.intake.bind(arguments)
                self.assertEqual(self.intake.bind(arguments,private_receipt=True),(bound,receipt))
                (folder / 'trace.zip').symlink_to(arguments.artifact_zip)
                self.assertEqual(self.intake.replay_bundle(folder, repository), (bound,receipt))
            self.assertEqual(bound,json.loads(Path(arguments.output).read_text()))
            self.assertEqual(bound['originalBuild']['container'],{'id':self.build,'name':self.name})
            self.assertEqual(bound['originalBuild']['receipt'],replayed['traceJoin']['receipt'])
            self.assertEqual(bound['originalBuild']['artifact']['id'],2742)

    def test_installed_transaction_checks_version_architecture_and_unique_identity(self):
        row = {'package':'gcc-12','version':'12.2.0-14+deb12u1','architecture':'amd64','sourceDeclaration':'gcc-12'}
        profile = {'files':[row]}
        present = b'gcc-12\t12.2.0-14+deb12u1\tamd64\n'
        self.assertEqual(self.intake.installed_transaction(present,profile), ['gcc-12'])
        for raw, reason in ((present.replace(b'u1', b'u2'), 'differs'), (present.replace(b'amd64', b'i386'), 'differs'),
                            (present.replace(b'gcc-12', b'cpp-12'), 'differs'), (present * 2, 'Repeated')):
            with self.subTest(raw=raw), self.assertRaisesRegex(self.intake.TRACE['Refused'], reason):
                self.intake.installed_transaction(raw,profile)

    def test_artifact_attempt_head_digest_and_ownership_are_exact(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / 'original.zip'
            archive.write_bytes(b'synthetic archive 7134')
            pin = self.intake.file_identity(archive)
            run = {'runId': 7134, 'runAttempt': 4, 'headSha':'31' * 20, 'headBranch':'main',
                   'jobStartedAt': '2026-12-07T11:01:00Z', 'jobCompletedAt': '2026-12-07T12:23:00Z'}
            owner = {'id':7134,'head_sha':run['headSha'],'head_branch':'main',
                     'repository_id':1379231839,'head_repository_id':1379231839}
            item = {'name': 'original-glibc-7134-4', 'id': 9174, 'digest': 'sha256:' + pin['sha256'],
                    'size_in_bytes': pin['bytes'], 'workflow_run': owner,
                    'created_at':'2026-12-07T12:20:00Z'}
            self.assertEqual(self.intake.original_artifact(archive,[item],run)['id'], 9174)
            for change, reason in (({'name':'original-glibc-7134-1'}, 'one original build artifact'),
                                   ({'size_in_bytes': pin['bytes'] + 1}, 'bytes differ'),
                                   ({'digest':'sha256:' + '98' * 32}, 'bytes differ'),
                                   ({'workflow_run':dict(owner, head_sha='79' * 20)}, 'another run or head'),
                                   ({'workflow_run':dict(owner, head_repository_id=109)}, 'another repository or branch'),
                                   ({'created_at':'2026-12-07T11:00:59Z'}, 'outside the trace job')):
                with self.subTest(change=change), self.assertRaisesRegex(self.intake.TRACE['Refused'],reason):
                    self.intake.original_artifact(archive,[dict(item,**change)],run)

    def test_single_inner_archive_extraction_refuses_foreign_members(self):
        with tempfile.TemporaryDirectory() as temporary:
            outer = Path(temporary) / 'original.zip'
            inner = Path(temporary) / 'inner.zip'
            contents = b'opaque native archive 7134'
            with zipfile.ZipFile(outer, 'w') as archive:
                archive.writestr('glibc-evidence.zip',contents)
            self.intake.extract_original(outer,inner)
            self.assertEqual(inner.read_bytes(),contents)
            inner.unlink()
            with zipfile.ZipFile(outer, 'w') as archive:
                archive.writestr('glibc-evidence.zip',contents)
                archive.writestr('another-glibc-evidence.zip',contents)
            with self.assertRaisesRegex(self.intake.TRACE['Refused'], 'single inner original build archive'):
                self.intake.extract_original(outer,inner)
            self.assertFalse(inner.exists())

    def test_build_container_binding_refuses_setup_and_calibration_owners(self):
        samples = [{'id':None,'name':self.name,'nativeStarted':False},
                   {'id':self.build,'name':self.name,'nativeStarted':True},
                   {'id':None,'name':self.name,'nativeStarted':True}]
        containers = [{'container': self.build, 'name':self.name, 'cgroups':[7142]},
                      {'container':self.control, 'name':'synthetic-control', 'cgroups':[1831]}]
        self.assertEqual(self.intake.build_container(samples,containers,self.control),{'id':self.build,'name':self.name})
        for changed_samples, changed_containers, reason in (
                (samples[:1],containers,'no unique native container'),
                (samples+[{'id':self.control,'name':self.name,'nativeStarted':True}],containers,'no unique native container'),
                ([{'id':self.control,'name':self.name,'nativeStarted':True}],containers,'calibration container'),
                (samples,containers[1:],'no matching traced name and cgroup')):
            with self.subTest(reason=reason), self.assertRaisesRegex(self.intake.TRACE['Refused'],reason):
                self.intake.build_container(changed_samples,changed_containers,self.control)

    def test_only_the_replayed_original_container_counts_as_u14_consumption(self):
        spec = importlib.util.spec_from_file_location('gcc12_u14_trace', DIRECTORY / 'gcc12-attestation.py')
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        carrier = verifier.TRACE_CARRIERS[verifier.U14_CONSUMER]
        consumer = next(row for row in verifier.CONSUMERS if row['id'] == verifier.U14_CONSUMER)
        workflow = b'name: synthetic glibc carrier 7314\n'
        tools = {key: (path, ('synthetic ' + key + ' 7314\n').encode())
                 for key, (path, _) in verifier.U14_OBSERVER_FILES.items()}
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary)
            head = commit(repository, {carrier['workflowFile']:workflow, **{path:body for path,body in tools.values()}})
            tool_pins = {key: dict(verifier.identity(body), path=path) for key,(path,body) in tools.items()}
            identities = {key: dict(tool_pins[key],gitObjects=m.workflow_objects(repository,head,path))
                          for key,(path,_) in tools.items()}
            object_path = '/usr/lib/gcc/x86_64-linux-gnu/12/cc1'
            checked = {'path':object_path,'file':{'dev':59,'ino':21793},'content':{'bytes':37,'sha256':'4f' * 32},
                       'exec':True,'openers':[]}
            packages = [{'package':'cpp-12','installedInImage':True,'memberFiles':[{'path':object_path,'bytes':37,'sha256':'4f' * 32}]}]
            compiled = {'container':self.build,'name':self.name,'cgroups':[7142],
                        'executed':[{'path':object_path,'invoked':[object_path],'nameTruncated':False}],'opened':[checked]}
            setup = dict(compiled,container='41' * 32,name='setup',cgroups=[1807])
            original = {'sourceHead':head,'replayState':'retained-original-glibc-observation-replayed', 'originalCommandExitCode':0,
                        'artifact':{'id':9470,'name':'original-glibc-7134-1','recordedCreatedAt':'2026-12-07T12:20:00Z',
                                    'githubDigest':'sha256:' + '4a' * 32,'sha256':'4a' * 32,'bytes':1793},
                        'observerFiles':identities,'container':{'id':self.build,'name':self.name},
                        'installedGccTransaction':sorted(verifier.GLIBC_TRANSACTION_GCC12)}
            original.update({key:{'bytes':373,'sha256':'41' * 32} for key in ('innerArchive','startup','receipt','installedPackageIdentities')})
            receipt = {'schemaVersion':3,'profile':'original-debian-glibc-2.36-9+deb12u14-build-v1',
                       'sourceVersion':'2.36-9+deb12u14','state':'original-command-completed-qualification-incomplete',
                       'buildExecuted':True,'originalExecutionInvoked':True,
                       'originalBuild':{'schemaVersion':1,'command':['dpkg-buildpackage','-b','-us','-uc','--jobs=4'],
                                        'invoked':True,'exitCode':0,'wrapperExitCode':0},
                       'installedPackageIdentities':original['installedPackageIdentities'],
                       'quiescentResourceSamples':[{'id':self.build,'name':self.name,'nativeStarted':True}]}
            retained = json.dumps(receipt).encode()
            original['receipt'] = verifier.identity(retained)
            observation = {'repository':self.intake.CHECKTRAIL_REPOSITORY,'consumer':verifier.U14_CONSUMER,'profile':verifier.TRACE_OBSERVATION_PROFILE,'complete':True,
                           'control':{'container':self.control,'executed':'/usr/bin/cat','data':{'path':'/usr/lib/os-release'},
                                      'interpreterSha256':'593bb1d5355658e645f36e6b1f49832691b24e177209765914e4cce51499dbb4',
                                      'librarySha256':'bff8750fe719e6000791b88b11747dce8772c37118d0b2348044b70819d13835'},'header':{'host':tool_pins},'originalBuild':original,
                           'artifact':{'id':9740},'writes':[],'footer':Summarize().trace()[-1],
                           'summary':{'complete':True,'incompleteReasons':[],'containers':[setup,compiled]},
                           'run':{'runId':7134,'runAttempt':1,'runUrl':'synthetic','headSha':head,'headBranch':'main',
                                  'event':'workflow_dispatch','conclusion':'success','jobConclusion':'success','jobName':carrier['job'],
                                  'jobStartedAt':'2026-12-07T11:01:00Z','jobCompletedAt':'2026-12-07T12:23:00Z',
                                  'workflowFile':carrier['workflowFile'],'workflowName':carrier['workflowName'],
                                  'workflowFileSha256AtRun':verifier.sha256(workflow),'workflowFileObjectsAtRun':m.workflow_objects(repository,head,carrier['workflowFile']),
                                  'steps':[{'name':name,'conclusion':'success'} for name in (self.intake.CALIBRATION,carrier['nativeStep'])]}}
            with mock.patch.object(verifier, 'U14_WORKFLOW_SHA256',verifier.sha256(workflow)), mock.patch.object(
                    verifier,'U14_OBSERVER_FILES',{key:(path,(verifier.sha256(body),)) for key,(path,body) in tools.items()}):
                def inspect(value, proof=retained, **options):
                    checked_proof = (value, proof) if proof is not None else None
                    return verifier.traced_consumer_row(consumer, 'synthetic.json', json.dumps(value).encode(), packages, checked_proof, **options)
                self.assertIs(inspect(observation)['containerTraceComplete'],True)
                self.assertFalse(inspect(observation, None, public_only=True)['complete'])
                writer = {'container':self.build,'opener':verifier.DPKG,'file':{'dev':59,'ino':777},'access':'write',
                          'path':'/usr/lib32/libgcc_s.so.1.dpkg-new'}
                observation['writes'] = [writer, dict(writer,container=setup['container'])]
                current = inspect(observation)
                self.assertEqual(current['packageManagerWrites'], [writer])
                self.assertFalse(current['commandPhaseAttributed'])
                self.assertFalse(current['complete'])
                self.assertEqual(current['resolves'], [])
                self.assertEqual([x['physicalPath'] for x in current['tracedFiles']], [object_path])
                self.assertEqual(verifier.traced_not_opened({'installedInImage': True,'package':'unused'}, [current], [consumer]), [])
                different = copy.deepcopy(observation)
                different['control']['container'] = '0f' * 32
                with self.assertRaisesRegex(verifier.Refused, 'replay of the retained attempt'):
                    verifier.traced_consumer_row(consumer,'synthetic.json',json.dumps(different).encode(),packages,(observation, retained))
                overlap = copy.deepcopy(observation)
                overlap['summary']['containers'][0]['cgroups'] = [7142]
                with self.assertRaisesRegex(verifier.Refused,'cgroup identity is ambiguous'):
                    inspect(overlap)
                foreign_package_manifest = copy.deepcopy(observation)
                foreign_package_manifest['originalBuild']['installedPackageIdentities']['sha256'] = '09' * 32
                with self.assertRaisesRegex(verifier.Refused,'package manifest differs from the original build receipt'):
                    inspect(foreign_package_manifest)
                with self.assertRaisesRegex(verifier.Refused,'both original archives'):
                    inspect(observation, None)
                with self.assertRaisesRegex(verifier.Refused,'retained digest-checked original build receipt'):
                    inspect(observation, retained + b' ')
                different = copy.deepcopy(observation)
                different['originalBuild']['container']['id'] = setup['container']
                with self.assertRaisesRegex(verifier.Refused,'differs from the native receipt owner'):
                    inspect(different)
                invalid = copy.deepcopy(receipt)
                invalid['originalBuild']['exitCode'] = False
                invalid_proof = json.dumps(invalid).encode()
                different['originalBuild']['receipt'] = verifier.identity(invalid_proof)
                with self.assertRaisesRegex(verifier.Refused,'successful original build'):
                    inspect(different, invalid_proof)
                missing = copy.deepcopy(observation)
                missing.pop('originalBuild')
                with self.assertRaisesRegex(verifier.Refused,'no replayed original build'):
                    inspect(missing)
                replaced = copy.deepcopy(observation)
                replaced['header']['host']['program']['sha256'] = '09' * 32
                with self.assertRaisesRegex(verifier.Refused,'differs from the reviewed trace observer source'):
                    inspect(replaced)
                preflight_only = copy.deepcopy(observation)
                preflight_only['summary']['containers'][-1].update(executed=[],opened=[])
                row = inspect(preflight_only)
                self.assertIs(row['complete'],False)
                self.assertEqual(row['tracedFiles'],[])
                self.assertFalse(row['containerTraceComplete'])
                self.assertEqual(row['resolves'], [])
                for changed in ({'path':'/usr/bin/irrelevant'}, {'content':{'unavailable':'gone'}},
                                {'content':{'bytes':37,'sha256':'91' * 32}}, {'content':{'bytes':38,'sha256':'4f' * 32}},
                                {'pathTruncated':True}):
                    other = copy.deepcopy(observation)
                    other['summary']['containers'][-1].update(opened=[dict(checked, **changed)],executed=[])
                    with self.subTest(member=changed):
                        result = inspect(other)
                        self.assertFalse(result['containerTraceComplete'])
                        self.assertEqual(result['resolves'], [])
                bad = copy.deepcopy(observation)
                bad['footer']['counts']['lostEvents'] = 1
                with self.assertRaisesRegex(verifier.Refused,'lostEvents'):
                    inspect(bad,None,public_only=True)

if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], '-v'] if os.environ.get('VERBOSE') else [sys.argv[0]])
