"""Synthetic controls for the host-side consumer exec/open trace observer.

Nothing here attaches a probe, starts a container or needs root: bpftrace
output, cgroup trees and container roots are built in temporary directories.
The first argument names the directory holding consumer-trace.py and
consumer-trace.bt, so a changed copy can be tested.
"""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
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
        rec.bpftrace_line(printf(end or 'E %d %d 1\n' % (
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
        self.assertEqual(m.parse_line('E 3 2 1\n'), {'kind': 'end', 'opens': 3, 'execs': 2, 'scopes': 1})

    def test_container_id_near_misses(self):
        for path in ('/system.slice/docker-%s.scope' % ID[:-1], '/system.slice/docker-%s.scope.bak' % ID,
                     '/system.slice/docker-%s.scope' % ID.upper(), '/system.slice/containerd.service'):
            self.assertIsNone(m.container_id(path), path)

    def test_truncation_boundary(self):
        stem = '/usr/' + 'a' * 300
        self.assertTrue(m.parse_line(o_line(stem[:255]))['pathTruncated'])
        self.assertFalse(m.parse_line(o_line(stem[:254]))['pathTruncated'])

    def test_malformed_refused(self):
        for line in ('B', 'B extra\n', 'C x /docker/a\n', 'C 9\n', o_line('/usr/x').replace(' 4242 ', ' 42a2 '),
                     o_line('/usr/x', access=3), o_line('/usr/x', executed=2), o_line('/usrlocal/x'),
                     o_line('/etc/usr/x'), 'X 1 2 3\n', 'E 1 2\n', 'Q 1\n', ''):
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
        feed(rec, lines + [lines[2]], end='E 3 1 1\n')
        footer = rec.footer(0, True)
        self.assertTrue(footer['complete'], footer['incompleteReasons'])
        self.assertEqual(footer['counts']['duplicates'], 1)
        self.assertEqual(sum(1 for row in sink.rows if row['kind'] == 'open'), 3)

    def test_kernel_count_mismatch(self):
        for end in ('E 4 1 1\n', 'E 2 1 1\n', 'E 3 2 1\n', 'E 3 1 2\n'):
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

    def test_hash_once_per_inode(self):
        rec, _ = recorder()
        lines = [o_line('/usr/lib/x86_64-linux-gnu/libc.so.6', opener=(DEV, opener), file=(DEV, 77))
                 for opener in (1, 2, 3)]
        feed(rec, lines)
        self.assertEqual(rec.calls, [(CGROUP, DEV, 77)] * 3)
        self.assertEqual(len(rec.hashes), 1)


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

    def test_non_regular_refused(self):
        status = os.stat(self.root / 'usr/lib/gcc')
        with self.assertRaises((m.Refused, OSError)):
            m.hash_in_root(str(self.root), '/usr/lib/gcc', self.dev, status.st_ino)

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
        self.assertEqual(executed['/usr/bin/x86_64-linux-gnu-gcc-12'], ['/usr/bin/gcc'])
        self.assertEqual(executed['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'], ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'])
        self.assertEqual(executed['unresolved:%d:15' % DEV], ['/work/a.out'])
        header = [row for row in container['read'] if row['path'].endswith('stddef.h')][0]
        self.assertEqual(header['openers'], ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'])
        self.assertEqual(header['content'], {'bytes': 9, 'sha256': '5' * 64})
        self.assertFalse(header['exec'])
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


class OperatorTrust(unittest.TestCase):
    def test_operator_steps_refuse_without_trust(self):
        for command in ('start', 'stop'):
            with mock.patch('sys.stderr'):
                self.assertEqual(m.main([command, '--output', '/nonexistent-137']), 2)
        with mock.patch('sys.stderr'):
            self.assertEqual(m.main(['control', '--output', '/x', '--image', 'i', '--record', 'r']), 2)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0], '-v'] if os.environ.get('VERBOSE') else [sys.argv[0]])
