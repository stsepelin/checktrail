"""Synthetic controls for the GCC 12 publisher-attestation verifier and record check.

Every archive, stanza, keyring and image layer here is built in memory, except
that the CommittedRecord cases read the committed record and the repository
records it is bound to. No network, container, compiler or project code runs.
The first argument names the directory holding gcc12-attestation.py and the
committed record, so a changed copy can be tested.
"""
import base64
import copy
import gzip
import hashlib
import importlib.util
import io
import json
import re
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest import mock

DIRECTORY = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('gcc12_attestation', DIRECTORY / 'gcc12-attestation.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

VERSION = m.SOURCE_VERSION


def synthetic_objects(path, body, mode=b'100644'):
    """A commit holding BODY at PATH, built here without git: its ID and the raw objects from it to the blob."""
    def oid(kind, raw):
        return hashlib.sha1(kind.encode() + b' %d\x00' % len(raw) + raw).hexdigest()
    chain, child, entry_mode = [('blob', body)], oid('blob', body), mode
    for name in reversed(path.split('/')):
        tree = b'100644 a-sibling\x00' + bytes.fromhex(oid('blob', b'sibling')) + entry_mode + b' ' + name.encode() + b'\x00' + bytes.fromhex(child)
        chain.insert(0, ('tree', tree))
        child, entry_mode = oid('tree', tree), b'40000'
    head = b'tree ' + child.encode() + b'\nauthor S <s@example.invalid> 1 +0000\ncommitter S <s@example.invalid> 1 +0000\n\nsynthetic\n'
    chain.insert(0, ('commit', head))
    return oid('commit', head), [{'type': kind, 'oid': oid(kind, raw), 'base64': base64.b64encode(raw).decode()} for kind, raw in chain]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tar_bytes(entries, compression):
    """entries: path -> bytes (file) or ('symlink', target)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:' + compression if compression else 'w') as archive:
        for path, value in entries.items():
            info = tarfile.TarInfo(path)
            if value == 'dir':
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
            elif isinstance(value, tuple):
                info.type, info.linkname = tarfile.SYMTYPE, value[1]
                archive.addfile(info)
            else:
                info.size, info.mode = len(value), 0o644
                archive.addfile(info, io.BytesIO(value))
    return buffer.getvalue()


def ar_bytes(members):
    out = [b'!<arch>\n']
    for name, body in members:
        out.append(('%-16s%-12s%-6s%-6s%-8s%-10d`\n' % (name, 0, 0, 0, '100644', len(body))).encode('ascii'))
        out.append(body + (b'\n' if len(body) % 2 else b''))
    return b''.join(out)


def make_deb(package, version, architecture, data_entries):
    control = ('Package: %s\nVersion: %s\nArchitecture: %s\nMaintainer: Synthetic <synthetic@example.invalid>\nDescription: synthetic\n' % (package, version, architecture)).encode()
    return ar_bytes([('debian-binary', b'2.0\n'), ('control.tar.xz', tar_bytes({'./control': control}, 'xz')),
                     ('data.tar.xz', tar_bytes(data_entries, 'xz'))])


def stanza_for(raw, package, version, architecture='amd64', source='gcc-12', size=None, digest=None):
    filename = 'pool/main/g/%s/%s_%s_%s.deb' % (source, package, version, architecture)
    return ('Package: %s\nSource: %s\nVersion: %s\nArchitecture: %s\nMulti-Arch: same\nFilename: %s\nSize: %d\nSHA256: %s\nSection: devel'
            % (package, source, version, architecture, filename, len(raw) if size is None else size, digest or sha(raw)))


def release_text(codename='bookworm', suite='oldstable', rows=()):
    lines = ['Origin: Debian', 'Label: Debian', 'Suite: ' + suite, 'Version: 12.15', 'Codename: ' + codename,
             'Date: ' + m.IN_RELEASE['date'], 'SHA256:'] + [' %s %d %s' % row for row in rows]
    return '\n'.join(lines) + '\n'


def gpgv_status(pairs, bad=False):
    lines = []
    for signing, primary in pairs.items():
        lines.append('[GNUPG:] NEWSIG')
        if bad:
            lines.append('[GNUPG:] BADSIG %s Synthetic' % signing[-16:])
        else:
            lines.append('[GNUPG:] VALIDSIG %s 2026-07-11 1783765031 0 4 0 1 8 01 %s' % (signing, primary))
    return '\n'.join(lines) + '\n'


def key_packet(tag, seed):
    body = bytes([4]) + struct.pack('>I', seed) + bytes([1]) + b'\x00\x08' + bytes([seed & 0xFF])
    return bytes([0x80 | (tag << 2) | 0, len(body)]) + body, hashlib.sha1(b'\x99' + struct.pack('>H', len(body)) + body).hexdigest().upper()


def uid_packet(text):
    raw = text.encode()
    return bytes([0x80 | (13 << 2) | 0, len(raw)]) + raw


def image_layer(entries):
    return tar_bytes({path.lstrip('/'): value for path, value in entries.items()}, '')


def view_of(*layers):
    view = m.ImageView()
    for index, entries in enumerate(layers):
        view.apply_layer(index, image_layer(entries), lambda path: False)
    return view


GCC12 = {'package': 'gcc-12', 'source': 'gcc-12', 'version': VERSION}
DEFAULTS = {'package': 'gcc', 'architecture': 'amd64', 'source': 'gcc-defaults',
            'version': '4:12.2.0-3', 'sourceVersion': '1.203'}
LIBC = {'package': 'libc6', 'source': 'glibc', 'version': '2.36-9+deb12u13'}
DRIVER = b'synthetic driver'
LIBC_BODY = b'synthetic libc'
IMAGE_PACKAGES = ('gcc-12', 'gcc-12-base', 'libgcc-s1')


LOADER_BODY = b'synthetic loader'
ORIG = 'gcc-12_12.2.0.orig.tar.gz'
GCC_COMPONENT = 'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz'
NEWLIB_COMPONENT = 'gcc-12-12.2.0/newlib-4.1.0.tar.xz'
NOTICE_BODIES = {(GCC_COMPONENT, 'gcc-12.2.0/' + name): ('synthetic %s text\n' % name).encode() for name in m.UPSTREAM_REQUIRED_NOTICES + m.COMPONENT_REQUIRED_NOTICES}
NOTICE_BODIES[(NEWLIB_COMPONENT, 'newlib-4.1.0/COPYING.NEWLIB')] = b'synthetic newlib notice\n'
COMPONENT_SHA = {GCC_COMPONENT: '4' * 64, NEWLIB_COMPONENT: '5' * 64}
PATH_FILTER_TEXT = 'path-exclude /usr/share/doc/*\npath-include /usr/share/doc/*/copyright\npath-exclude /usr/share/lintian/overrides/*\n'


def synthetic_manifest():
    """Written out independently of the verifier's own listing helper."""
    manifest = {}
    for component in (GCC_COMPONENT, NEWLIB_COMPONENT):
        members = sorted(member for (c, member) in NOTICE_BODIES if c == component)
        listing = ''.join('%s  %d  %s\n' % (sha(NOTICE_BODIES[(component, member)]), len(NOTICE_BODIES[(component, member)]), member) for member in members)
        manifest[component] = {'nestedArchiveSha256': COMPONENT_SHA[component], 'listingSha256': sha(listing.encode()), 'members': tuple(members)}
    return manifest


def filter_pins(text=PATH_FILTER_TEXT):
    return (dict(path='/etc/dpkg/dpkg.cfg.d/synthetic', **m.identity(text.encode())),)


def check(record, consumers=None, image_packages=IMAGE_PACKAGES, transaction_packages=(), path_filter_files=None):
    # Synthetic archives pin their own listings; the committed record is checked against the real pins.
    listings = {row['package']: m.member_listing_sha256(row.get('memberFiles')) for row in record.get('packages', [])}
    return m.check_record(record, CONSUMERS if consumers is None else consumers, image_packages, transaction_packages, notice_manifest=synthetic_manifest(),
                          path_filter_files=filter_pins() if path_filter_files is None else path_filter_files, member_listings=listings)
CONSUMERS = [{'id': 'synthetic-consumer', 'entryPoints': ['/usr/bin/gcc'], 'candidateEntryPoints': ['/usr/bin/cc'],
              'unresolved': [('headers-read', 'No retained header list.')]}]

GCC_HOPS = [{'path': '/usr/bin/gcc', 'physicalPath': '/usr/bin/gcc', 'linkname': 'gcc-12', 'owner': DEFAULTS},
            {'path': '/usr/bin/gcc-12', 'physicalPath': '/usr/bin/gcc-12', 'linkname': 'x86_64-linux-gnu-gcc-12', 'owner': GCC12}]


def loaded_libraries():
    return [{'name': m.PROGRAM_INTERPRETER, 'requestedPath': m.PROGRAM_INTERPRETER, 'path': '/usr/lib64/ld-linux-x86-64.so.2', 'owner': LIBC,
             'bytes': len(LOADER_BODY), 'sha256': sha(LOADER_BODY),
             'symlinkHops': [{'path': '/lib64', 'physicalPath': '/lib64', 'linkname': 'usr/lib64', 'owner': None}]},
            {'name': 'libc.so.6', 'requestedPath': '/lib/x86_64-linux-gnu/libc.so.6', 'path': '/usr/lib/x86_64-linux-gnu/libc.so.6', 'owner': LIBC,
             'bytes': len(LIBC_BODY), 'sha256': sha(LIBC_BODY),
             'symlinkHops': [{'path': '/lib', 'physicalPath': '/lib', 'linkname': 'usr/lib', 'owner': None}]}]


def entry_point():
    return {'invocation': '/usr/bin/gcc', 'resolvedPath': '/usr/bin/x86_64-linux-gnu-gcc-12', 'owner': GCC12, 'bytes': len(DRIVER), 'sha256': sha(DRIVER),
            'symlinkHops': copy.deepcopy(GCC_HOPS), 'loadedLibraries': loaded_libraries()}


def candidate_entry_point():
    """``cc`` reaches the driver through absolute alternatives links before the relative gcc links."""
    entry = dict(entry_point(), invocation='/usr/bin/cc')
    entry['symlinkHops'] = [{'path': '/usr/bin/cc', 'physicalPath': '/usr/bin/cc', 'linkname': '/etc/alternatives/cc', 'owner': None},
                            {'path': '/etc/alternatives/cc', 'physicalPath': '/etc/alternatives/cc', 'linkname': '/usr/bin/gcc', 'owner': None}] + entry['symlinkHops']
    return entry


def package_row(name, role, installed=True):
    raw = make_deb(name, VERSION, 'amd64', {'./usr/share/doc/gcc-12-base/copyright': b'Synthetic copyright\n'})
    stanza = stanza_for(raw, name, VERSION)
    filename = m.fields(stanza)['Filename']
    row = {'package': name, 'version': VERSION, 'architecture': 'amd64', 'source': 'gcc-12', 'role': role, 'filename': filename,
           'url': m.ARCHIVE_ROOT + filename, 'acquiredFrom': m.ARCHIVE_ROOT + filename, 'bytes': len(raw), 'sha256': sha(raw), 'signedIndex': m.INDEXES[0],
           'stanza': stanza, 'stanzaSha256': m.stanza_sha256(stanza), 'controlMatchesStanza': True, 'consumedFiles': [], 'consumerEdges': [],
           'installedInImage': installed, 'tracedNotOpenedBy': [],
           'memberFiles': [{'path': '/usr/share/doc/gcc-12-base/copyright', 'bytes': 20, 'sha256': sha(b'Synthetic copyright\n')}],
           'notice': {'archivePackage': 'gcc-12-base', 'linkChain': ([] if name == 'gcc-12-base' else [{'archive': name, 'member': '/usr/share/doc/' + name, 'type': 'symlink', 'linkname': 'gcc-12-base'}]) +
                      [{'archive': 'gcc-12-base', 'member': '/usr/share/doc/gcc-12-base/copyright', 'type': 'file', 'bytes': 20, 'sha256': sha(b'Synthetic copyright\n')}]}}
    if installed:
        row['imageComparison'] = {'regularFiles': 1, 'symlinks': 1, 'absentByDpkgPathExclude': [], 'allPresentByteIdenticalAndTargetsMatch': True}
    return row


def all_verified():
    return dict({name: {'state': 'verified'} for name in m.REQUIREMENTS},
                a02DependencyClosed={'state': 'verified', 'evidence': dict(m.A02_CLOSED_EVIDENCE)})


def close(record):
    record['unresolvedInputs'] = []
    record['requirements'] = all_verified()
    record['packages'] = [row for row in record['packages'] if not row['role'].endswith('consumption-unresolved')]
    record['a04Closed'] = record['classificationAttained'] = True
    return record


def valid_record():
    """A record that passes check_record, built from synthetic archives."""
    packages = []
    for name, role, consumed in (('gcc-12', 'selected', True), ('gcc-12-base', 'notice-link-target', False), ('libgcc-s1', 'installed-consumption-unresolved', False)):
        row = package_row(name, role)
        if consumed:
            body = DRIVER
            row['consumedFiles'] = [{'path': '/usr/bin/x86_64-linux-gnu-gcc-12', 'physicalPath': '/usr/bin/x86_64-linux-gnu-gcc-12', 'type': 'file', 'bytes': len(body),
                                     'imageSha256': sha(body), 'debMemberSha256': sha(body), 'byteIdentical': True, 'consumers': ['synthetic-consumer'], 'use': ['executed']},
                                    {'path': '/usr/bin/gcc-12', 'physicalPath': '/usr/bin/gcc-12', 'type': 'symlink', 'linkname': 'x86_64-linux-gnu-gcc-12', 'targetMatches': True,
                                     'consumers': ['synthetic-consumer'], 'use': ['symlink-on-executed-path']}]
            row['consumerEdges'] = ['synthetic-consumer']
            row['memberFiles'] = sorted(row['memberFiles'] + [{'path': '/usr/bin/x86_64-linux-gnu-gcc-12', 'bytes': len(body), 'sha256': sha(body)}],
                                        key=lambda member: member['path'])
        packages.append(row)
    # Near misses kept in the valid record: a fetch served by the pinned
    # snapshot, and an absence that the recorded path-exclude rules explain.
    packages[1]['acquiredFrom'] = m.SNAPSHOT_ARCHIVE_ROOT + packages[1]['filename']
    packages[2]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/share/lintian/overrides/libgcc-s1']
    dsc = b'synthetic descriptor'
    debian = b'synthetic debian tarball'
    orig = b'synthetic orig tarball'
    names = {'dsc': 'gcc-12_%s.dsc' % VERSION, 'debian': 'gcc-12_%s.debian.tar.xz' % VERSION, 'orig': ORIG}
    sources_stanza = ('Package: gcc-12\nVersion: %s\nDirectory: pool/main/g/gcc-12\nChecksums-Sha256:\n %s %d %s\n %s %d %s\n %s %d %s'
                      % (VERSION, sha(dsc), len(dsc), names['dsc'], sha(orig), len(orig), names['orig'], sha(debian), len(debian), names['debian']))
    signatures = [{'signingFingerprint': k, 'primaryFingerprint': v} for k, v in sorted(m.EXPECTED_SIGNATURES.items())]
    indexes = []
    for path in m.INDEXES:
        canonical, compressed = {'bytes': 100, 'sha256': 'a' * 64}, {'bytes': 10, 'sha256': 'b' * 64}
        relative = 'dists/bookworm/' + path.rsplit('/', 1)[0] + '/by-hash/SHA256/' + 'b' * 64
        root = m.SNAPSHOT_ARCHIVE_ROOT if path == m.INDEXES[1] else m.ARCHIVE_ROOT
        indexes.append({'path': path, 'compressed': dict(compressed, path=path + '.xz', url=m.ARCHIVE_ROOT + relative, acquiredFrom=root + relative),
                        'canonical': dict(canonical, path=path),
                        'inReleaseLines': [m.line_for('a' * 64, 100, path), m.line_for('b' * 64, 10, path + '.xz')], 'boundInInRelease': True})
    record = {
        'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE, 'classification': 'publisher-attested', 'classificationAttained': False,
        'sourceBuildClaimed': False, 'reproductionClaimed': False, 'historicalByteEqualityClaimed': False,
        'image': {'reference': m.IMAGE, 'manifestSha256': m.IMAGE_MANIFEST_SHA256, 'configSha256': m.IMAGE_CONFIG_SHA256,
                  'layers': [{'digest': 'sha256:' + '1' * 64, 'bytes': 10, 'diffId': 'sha256:' + '2' * 64}],
                  'dpkgStatus': {'path': '/var/lib/dpkg/status', 'bytes': 10, 'sha256': '3' * 64},
                  'dpkgPathFilter': {'files': [dict(path='/etc/dpkg/dpkg.cfg.d/synthetic', text=PATH_FILTER_TEXT, **m.identity(PATH_FILTER_TEXT.encode()))],
                                     'rules': [{'rule': 'path-exclude', 'pattern': '/usr/share/doc/*'}, {'rule': 'path-include', 'pattern': '/usr/share/doc/*/copyright'},
                                               {'rule': 'path-exclude', 'pattern': '/usr/share/lintian/overrides/*'}]}},
        'consumers': [{'id': 'synthetic-consumer', 'executedEntryPoints': [entry_point()],
                       'candidateEntryPoints': [candidate_entry_point()]}],
        'consumerTraces': [],
        'archiveKeyring': dict(m.ARCHIVE_KEYRING, signingKeys=[{'primaryFingerprint': v, 'userIds': [], 'subkeyFingerprints': [k] if k != v else []} for k, v in m.EXPECTED_SIGNATURES.items()]),
        'signedRelease': dict(m.IN_RELEASE, codename='bookworm', suite='oldstable', signatures=signatures, fingerprintsAsserted=True, gpgvExitCode=0,
                              mutationControl={'mutation': 'Origin: Debian -> Origin: Xebian', 'changedExitCode': 1, 'changedBadSignatureReported': True, 'restoredExitCode': 0}),
        'indexes': indexes,
        'packages': packages,
        'source': {'sourcesStanza': sources_stanza, 'sourcesStanzaSha256': m.stanza_sha256(sources_stanza),
                   'dsc': {'name': names['dsc'], 'bytes': len(dsc), 'sha256': sha(dsc), 'url': m.ARCHIVE_ROOT + 'pool/main/g/gcc-12/' + names['dsc'],
                           'acquiredFrom': m.SNAPSHOT_ARCHIVE_ROOT + 'pool/main/g/gcc-12/' + names['dsc']},
                   'archives': [{'name': names[k], 'bytes': len(v), 'sha256': sha(v), 'dscRow': {'bytes': len(v), 'sha256': sha(v)}, 'matchedBeforeRead': True,
                                 'url': m.ARCHIVE_ROOT + 'pool/main/g/gcc-12/' + names[k], 'acquiredFrom': m.ARCHIVE_ROOT + 'pool/main/g/gcc-12/' + names[k]}
                                for k, v in (('debian', debian), ('orig', orig))],
                   'recipe': dict(m.RECIPE_PIN, archive=names['debian'])},
        'sourceNotices': [{'archive': names['debian'], 'member': member, 'bytes': 1, 'sha256': 'c' * 64} for member in m.DEBIAN_NOTICES] +
                         [{'archive': names['orig'], 'nestedArchive': component, 'nestedArchiveSha256': COMPONENT_SHA[component],
                           'member': component + '/' + member, 'bytes': len(body), 'sha256': sha(body)}
                          for (component, member), body in sorted(NOTICE_BODIES.items())],
        'childEdges': [
            {'path': '/lib', 'type': 'symlink', 'linkname': 'usr/lib', 'owner': None, 'producerRecord': None},
            {'path': '/usr/bin/gcc', 'type': 'symlink', 'linkname': 'gcc-12', 'owner': dict(DEFAULTS), 'producerRecord': m.GCC_DEFAULTS_REFERENCE},
            {'path': '/usr/lib/x86_64-linux-gnu/libc.so.6', 'type': 'file', 'bytes': len(LIBC_BODY), 'sha256': sha(LIBC_BODY),
             'owner': dict(LIBC, sourceVersion='2.36-9+deb12u13'), 'producerRecord': m.CHILD_PRODUCER_RECORDS[('glibc', '2.36-9+deb12u13')]},
            {'path': '/lib64', 'type': 'symlink', 'linkname': 'usr/lib64', 'owner': None, 'producerRecord': None},
            {'path': '/usr/lib64/ld-linux-x86-64.so.2', 'type': 'file', 'bytes': len(LOADER_BODY), 'sha256': sha(LOADER_BODY),
             'owner': dict(LIBC, sourceVersion='2.36-9+deb12u13'), 'producerRecord': m.CHILD_PRODUCER_RECORDS[('glibc', '2.36-9+deb12u13')]}],
        'unresolvedInputs': [{'consumer': 'synthetic-consumer', 'input': 'headers-read', 'reason': 'No retained header list.'},
                             {'consumer': 'image', 'input': 'package:libgcc-s1', 'reason': 'No retained record of its use.'}, dict(m.SOURCE_NOTICE_GAP)],
        'publisherAttestations': [],
        'requirements': dict(all_verified(), consumerInventoryResolved={'state': 'not-verified', 'reason': 'unresolved inputs'},
                             completeNoticesOfSelectedPackagesAndSource={'state': 'not-verified', 'reason': 'source notices not reconciled'}),
        'a04Closed': False,
        'gateAComplete': False,
    }
    for edge in record['childEdges']:
        edge.update(producerBinding='synthetic binding', consumers=['synthetic-consumer'], archiveComparison=dict(m.CHILD_ARCHIVE_COMPARISON))
    return record


class Record(unittest.TestCase):
    def refused(self, record, message):
        with self.assertRaisesRegex(m.Refused, message):
            check(record)

    def test_valid_open_record_is_accepted(self):
        self.assertEqual(check(valid_record())['a04Closed'], False)

    def test_closed_record_with_every_requirement_and_no_unresolved_input_is_accepted(self):
        consumers = [dict(CONSUMERS[0], unresolved=[])]
        record = close(valid_record())
        with self.assertRaisesRegex(m.Refused, 'differ from the pinned image'):
            check(record, consumers)
        self.assertEqual(check(record, consumers, ('gcc-12', 'gcc-12-base'))['a04Closed'], True)

    def test_unresolved_input_forces_a04_open(self):
        record = valid_record()
        record['requirements'] = dict(all_verified(),
                                      completeNoticesOfSelectedPackagesAndSource={'state': 'not-verified', 'reason': 'x'})
        record['a04Closed'] = record['classificationAttained'] = True
        self.refused(record, 'Unresolved inputs reported as a resolved inventory')
        record['requirements']['consumerInventoryResolved'] = {'state': 'not-verified', 'reason': 'x'}
        self.refused(record, 'a04Closed must be true only')

    def test_unverified_requirement_forces_a04_open_without_unresolved_inputs(self):
        record = close(valid_record())
        record['requirements']['a02DependencyClosed'] = dict(m.A02_OPEN)
        with self.assertRaisesRegex(m.Refused, 'a04Closed must be true only'):
            check(record, [dict(CONSUMERS[0], unresolved=[])], ('gcc-12', 'gcc-12-base'))

    def test_package_with_unresolved_consumption_must_stay_an_unresolved_input(self):
        record = valid_record()
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row['input'] != 'package:libgcc-s1']
        self.refused(record, 'not an unresolved input: libgcc-s1')

    def test_consumer_gap_must_stay_an_unresolved_input(self):
        record = valid_record()
        record['unresolvedInputs'] = record['unresolvedInputs'][1:]
        self.refused(record, 'Missing unresolved input headers-read')

    def test_dropped_consumer_selection_or_edge_is_refused(self):
        record = valid_record()
        record['consumers'] = []
        self.refused(record, 'Consumer inventory differs')
        record = valid_record()
        record['packages'] = [row for row in record['packages'] if row['role'] != 'selected']
        self.refused(record, 'No selected package')
        record = valid_record()
        record['packages'][0]['consumedFiles'] = record['packages'][0]['consumedFiles'][:1]
        self.refused(record, 'identity differs from its consumed file at /usr/bin/gcc-12')
        record = valid_record()
        extra = dict(record['packages'][0]['consumedFiles'][0], path='/usr/lib/gcc/x86_64-linux-gnu/12/collect2', physicalPath='/usr/lib/gcc/x86_64-linux-gnu/12/collect2')
        record['packages'][0]['consumedFiles'].append(extra)
        self.refused(record, 'Consumed file differs from its recorded archive member: /usr/lib/gcc/x86_64-linux-gnu/12/collect2')
        record['packages'][0]['memberFiles'] = sorted(record['packages'][0]['memberFiles'] + [
            {'path': extra['physicalPath'], 'bytes': extra['bytes'], 'sha256': extra['debMemberSha256']}], key=lambda member: member['path'])
        self.refused(record, 'Consumed gcc-12 files differ')
        record = valid_record()
        record['childEdges'] = record['childEdges'][1:]
        self.refused(record, 'identity differs from its child edge at /lib')
        record = valid_record()
        record['childEdges'].append(dict(record['childEdges'][0], path='/lib32'))
        self.refused(record, 'Child edges differ')

    def test_candidate_entry_point_does_not_establish_consumption(self):
        record = valid_record()
        consumer = record['consumers'][0]
        consumer['executedEntryPoints'], consumer['candidateEntryPoints'] = [], consumer['executedEntryPoints']
        self.refused(record, 'Executed entry points differ')
        consumers = [dict(CONSUMERS[0], entryPoints=[], candidateEntryPoints=['/usr/bin/gcc'])]
        with self.assertRaisesRegex(m.Refused, 'Consumed gcc-12 files differ'):
            check(record, consumers)

    def test_reproduction_or_historical_equality_claim_is_refused(self):
        for claim in ('reproductionClaimed', 'historicalByteEqualityClaimed'):
            record = valid_record()
            record[claim] = True
            self.refused(record, 'cannot claim ' + claim)

    def test_classification_is_attained_only_with_closure(self):
        record = valid_record()
        record['classificationAttained'] = True
        self.refused(record, 'attained only when A04 closes')

    def test_missing_or_other_image_identity_is_refused(self):
        record = valid_record()
        record['image'] = {}
        self.refused(record, 'Image identity differs')
        record = valid_record()
        record['image']['layers'] = []
        self.refused(record, 'Image layer identities are missing')

    def test_failed_original_verification_or_missing_subkey_is_refused(self):
        record = valid_record()
        record['signedRelease']['gpgvExitCode'] = 1
        self.refused(record, 'Original InRelease verification did not succeed')
        record = valid_record()
        for key in record['archiveKeyring']['signingKeys']:
            key['subkeyFingerprints'] = []
        self.refused(record, 'not a subkey of its primary')

    def test_index_url_must_name_its_own_hash(self):
        record = valid_record()
        record['indexes'][0]['compressed']['url'] = record['indexes'][1]['compressed']['url']
        self.refused(record, 'by its hash')

    def test_entry_point_identity_must_match_its_file_or_edge(self):
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['sha256'] = 'f' * 64
        self.refused(record, 'identity differs from its consumed file at /usr/bin/x86_64-linux-gnu-gcc-12')
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['symlinkHops'][0]['linkname'] = 'gcc-13'
        self.refused(record, 'two targets for the symlink /usr/bin/gcc')
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['symlinkHops'][0]['owner'] = dict(DEFAULTS, package='gcc-other')
        self.refused(record, 'identity differs from its child edge at /usr/bin/gcc')
        record = valid_record()
        record['childEdges'][2]['owner'] = dict(LIBC, package='libc6-other', sourceVersion='2.36-9+deb12u13')
        self.refused(record, 'identity differs from its child edge at /usr/lib/x86_64-linux-gnu/libc.so.6')

    def test_dropped_installed_package_is_refused(self):
        record = valid_record()
        record['packages'] = [row for row in record['packages'] if row['package'] != 'libgcc-s1']
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row['input'] != 'package:libgcc-s1']
        self.refused(record, 'differ from the pinned image and consumer transaction inventory')

    def test_contradicted_package_outcome_is_refused(self):
        record = valid_record()
        record['packages'][0]['controlMatchesStanza'] = False
        self.refused(record, 'control file does not match')
        record = valid_record()
        record['packages'][0]['imageComparison']['allPresentByteIdenticalAndTargetsMatch'] = False
        self.refused(record, 'lacks a complete image comparison')
        record = valid_record()
        record['packages'][2]['role'] = 'notice-link-target'
        self.refused(record, 'Package role differs from its evidence: libgcc-s1')

    def test_child_edge_reference_and_comparison_claim_must_match(self):
        record = valid_record()
        record['childEdges'][2]['producerRecord'] = None
        self.refused(record, 'producer record differs from the expected binding')
        record = valid_record()
        record['childEdges'][1]['archiveComparison'] = dict(m.CHILD_ARCHIVE_COMPARISON, performed=True)
        self.refused(record, 'claims an archive comparison')

    def test_consumer_references_must_match_the_fixed_list(self):
        consumers = [dict(CONSUMERS[0], records=['docs/x.json'], sourceBuiltInputs=[])]
        record = valid_record()
        record['consumers'][0].update(records=[], sourceBuiltInputs=[])
        with self.assertRaisesRegex(m.Refused, 'Consumer records differs from the fixed consumer list'):
            check(record, consumers)
        record['consumers'][0]['records'] = ['docs/x.json']
        check(record, consumers)

    def test_component_notice_and_its_gap_must_be_retained(self):
        record = valid_record()
        record['sourceNotices'] = [row for row in record['sourceNotices'] if not row['member'].endswith('libffi/LICENSE')]
        self.refused(record, 'Missing upstream notice libffi/LICENSE')
        record = valid_record()
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row != m.SOURCE_NOTICE_GAP]
        self.refused(record, 'Source notice reconciliation gap is not retained')

    def test_index_lines_are_derived_from_the_pinned_in_release(self):
        record = valid_record()
        rows = ''.join(' %s %d %s\n' % (row['canonical']['sha256'], row['canonical']['bytes'], row['path']) +
                       ' %s %d %s\n' % (row['compressed']['sha256'], row['compressed']['bytes'], row['path'] + '.xz') for row in record['indexes'])
        body = release_text().replace('SHA256:\n', 'SHA256:\n' + rows)
        raw = ('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n' + body + '\n-----BEGIN PGP SIGNATURE-----\nsynthetic\n').encode()
        pinned = mock.patch.object(m, 'IN_RELEASE', dict(m.IN_RELEASE, bytes=len(raw), sha256=sha(raw)))
        with pinned:
            self.assertTrue(m.check_against_in_release(record, raw))
        # The record alone cannot tell a consistently changed binding from the real one.
        record['indexes'][0]['canonical']['sha256'] = 'f' * 64
        record['indexes'][0]['inReleaseLines'][0] = m.line_for('f' * 64, 100, 'main/binary-amd64/Packages')
        check(record)
        with pinned:
            with self.assertRaisesRegex(m.Refused, 'not bound by the signed InRelease'):
                m.check_against_in_release(record, raw)
            with self.assertRaisesRegex(m.Refused, 'InRelease differs from its pin'):
                m.check_against_in_release(record, raw + b'\n')

    def test_notice_chains_must_agree_with_the_target_notice(self):
        record = valid_record()
        record['packages'][0]['notice']['linkChain'][-1]['sha256'] = 'f' * 64
        self.refused(record, 'Notice chains disagree')
        record = valid_record()
        record['packages'][0]['notice']['linkChain'] = record['packages'][0]['notice']['linkChain'][1:]
        self.refused(record, 'does not start at its own archive')

    def test_changed_stanza_size_or_sha256_is_refused(self):
        record = valid_record()
        record['packages'][0]['bytes'] += 1
        self.refused(record, 'size differs from its signed stanza')
        record = valid_record()
        record['packages'][0]['sha256'] = 'e' * 64
        self.refused(record, 'SHA-256 differs from its signed stanza')
        record = valid_record()
        record['packages'][0]['stanza'] = record['packages'][0]['stanza'].replace('Section: devel', 'Section: libs')
        self.refused(record, 'Stanza hash differs')

    def test_version_without_security_suffix_is_refused(self):
        record = valid_record()
        row = record['packages'][0]
        row['stanza'] = row['stanza'].replace('Version: ' + VERSION, 'Version: 12.2.0-14')
        row['stanzaSha256'] = m.stanza_sha256(row['stanza'])
        row['version'] = '12.2.0-14'
        self.refused(record, 'gcc-12 binary is not version')

    def test_bookworm_updates_release_and_index_are_refused(self):
        record = valid_record()
        record['signedRelease']['codename'] = 'bookworm-updates'
        self.refused(record, 'not the bookworm release')
        record = valid_record()
        record['indexes'][0]['compressed']['url'] = record['indexes'][0]['compressed']['url'].replace('/bookworm/', '/bookworm-updates/')
        self.refused(record, 'not taken from the bookworm main distribution')

    def test_developer_keyring_identity_is_refused(self):
        record = valid_record()
        record['archiveKeyring']['sha256'] = m.DEVELOPER_KEYRING_SHA256
        self.refused(record, 'Developer keyring is not the archive keyring')

    def test_other_keyring_identity_is_refused(self):
        record = valid_record()
        record['archiveKeyring']['bytes'] += 1
        self.refused(record, 'Archive keyring identity differs')

    def test_unexpected_fingerprint_is_refused(self):
        record = valid_record()
        record['signedRelease']['signatures'][0]['primaryFingerprint'] = 'F' * 40
        self.refused(record, 'fingerprints differ from the expected set')
        record = valid_record()
        record['signedRelease']['signatures'].append({'signingFingerprint': 'E' * 40, 'primaryFingerprint': 'E' * 40})
        self.refused(record, 'fingerprints differ from the expected set')

    def test_fingerprints_recorded_but_not_asserted_are_refused(self):
        record = valid_record()
        record['signedRelease']['fingerprintsAsserted'] = False
        self.refused(record, 'recorded but not asserted')

    def test_accepted_signature_mutation_is_refused(self):
        record = valid_record()
        record['signedRelease']['mutationControl']['changedExitCode'] = 0
        self.refused(record, r'Changed InRelease \(Origin: Xebian\) was accepted')

    def test_consumed_file_mismatch_claimed_identical_is_refused(self):
        record = valid_record()
        record['packages'][0]['consumedFiles'][0]['imageSha256'] = 'f' * 64
        self.refused(record, 'byte-match outcome contradicts its hashes')

    def test_consumed_file_mismatch_reported_as_verified_is_refused(self):
        record = valid_record()
        item = record['packages'][0]['consumedFiles'][0]
        item['imageSha256'], item['byteIdentical'] = 'f' * 64, False
        record['consumers'][0]['executedEntryPoints'][0]['sha256'] = 'f' * 64
        record['consumers'][0]['candidateEntryPoints'][0]['sha256'] = 'f' * 64
        self.refused(record, 'Byte mismatch reported as verified')

    def test_tarball_not_matching_descriptor_is_refused(self):
        record = valid_record()
        record['source']['archives'][0]['sha256'] = '0' * 64
        self.refused(record, 'differs from the authenticated descriptor')

    def test_gcc12_file_recorded_as_child_edge_is_refused(self):
        record = valid_record()
        record['childEdges'][0]['owner'] = {'package': 'gcc-12', 'source': 'gcc-12'}
        self.refused(record, 'recorded as a child edge')

    def test_missing_runtime_exception_notice_is_refused(self):
        record = valid_record()
        record['sourceNotices'] = [row for row in record['sourceNotices'] if not row['member'].endswith('COPYING.RUNTIME')]
        self.refused(record, 'Missing upstream notice COPYING.RUNTIME')

    def test_nonempty_publisher_attestations_or_source_build_claim_is_refused(self):
        record = valid_record()
        record['sourceBuildClaimed'] = True
        self.refused(record, 'cannot claim a source build')


class Signatures(unittest.TestCase):
    def test_expected_signatures_in_any_order_are_accepted(self):
        pairs = dict(reversed(list(m.EXPECTED_SIGNATURES.items())))
        self.assertEqual(len(m.assert_signatures(m.parse_gpgv_status(gpgv_status(pairs), 0))), 3)

    def test_bad_signature_status_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'bad or unverifiable signature'):
            m.parse_gpgv_status(gpgv_status(m.EXPECTED_SIGNATURES, bad=True), 0)
        with self.assertRaisesRegex(m.Refused, 'gpgv refused'):
            m.parse_gpgv_status(gpgv_status(m.EXPECTED_SIGNATURES), 1)

    def test_unexpected_or_missing_fingerprint_is_refused(self):
        pairs = dict(m.EXPECTED_SIGNATURES)
        pairs['A' * 40] = 'A' * 40
        with self.assertRaisesRegex(m.Refused, 'differ from the expected set'):
            m.assert_signatures(m.parse_gpgv_status(gpgv_status(pairs), 0))
        pairs = dict(m.EXPECTED_SIGNATURES)
        pairs.popitem()
        with self.assertRaisesRegex(m.Refused, 'differ from the expected set'):
            m.assert_signatures(m.parse_gpgv_status(gpgv_status(pairs), 0))

    def test_signing_key_under_another_primary_is_refused(self):
        primary, primary_fp = key_packet(6, 1)
        sub, sub_fp = key_packet(14, 2)
        other, other_fp = key_packet(6, 3)
        keys = m.openpgp_keys(primary + uid_packet('Synthetic One') + sub + other + uid_packet('Synthetic Two'))
        self.assertEqual([k['primaryFingerprint'] for k in keys], [primary_fp, other_fp])
        self.assertEqual(keys[0]['subkeyFingerprints'], [sub_fp])
        m.assert_keyring_relations(keys, [{'signingFingerprint': sub_fp, 'primaryFingerprint': primary_fp}])
        with self.assertRaisesRegex(m.Refused, 'not a subkey of its primary'):
            m.assert_keyring_relations(keys, [{'signingFingerprint': sub_fp, 'primaryFingerprint': other_fp}])

    def test_signature_mutation_control_must_fail_and_restore(self):
        bad = '[GNUPG:] NEWSIG\n[GNUPG:] BADSIG 6ED0E7B82643E131 Synthetic\n'
        self.assertTrue(m.assert_mutation_control(1, bad, 0)['changedBadSignatureReported'])
        with self.assertRaisesRegex(m.Refused, r'Origin: Xebian\) was accepted'):
            m.assert_mutation_control(0, '', 0)
        with self.assertRaisesRegex(m.Refused, 'not accepted again'):
            m.assert_mutation_control(1, bad, 1)

    def test_container_failure_is_not_a_signature_refusal(self):
        with self.assertRaisesRegex(m.Refused, 'not refused by gpgv for a bad signature'):
            m.assert_mutation_control(125, 'docker: Error response from daemon\n', 0)
        with self.assertRaisesRegex(m.Refused, 'not refused by gpgv for a bad signature'):
            m.assert_mutation_control(2, '[GNUPG:] NODATA 1\n', 0)

    def test_archive_keyring_bytes_must_match_the_image_pin(self):
        with self.assertRaisesRegex(m.Refused, 'Archive keyring identity differs'):
            m.assert_archive_keyring(b'synthetic keyring')
        with mock.patch.object(m, 'DEVELOPER_KEYRING_SHA256', sha(b'synthetic developer keyring')):
            with self.assertRaisesRegex(m.Refused, 'Developer keyring is not the archive keyring'):
                m.assert_archive_keyring(b'synthetic developer keyring')


class Release(unittest.TestCase):
    rows = (('a' * 64, 100, 'main/binary-amd64/Packages'), ('b' * 64, 10, 'main/binary-amd64/Packages.xz'),
            ('c' * 64, 200, 'main/source/Sources'), ('d' * 64, 20, 'main/source/Sources.xz'))

    def test_bookworm_release_binds_both_indexes(self):
        release = m.parse_release(release_text(rows=self.rows), m.IN_RELEASE['date'])
        row = m.index_binding(release, 'main/source/Sources', {'bytes': 20, 'sha256': 'd' * 64}, {'bytes': 200, 'sha256': 'c' * 64})
        self.assertTrue(row['boundInInRelease'])
        self.assertEqual(m.parse_release(release_text(suite='stable', rows=self.rows))['codename'], 'bookworm')

    def test_bookworm_updates_release_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'codename is not bookworm'):
            m.parse_release(release_text(codename='bookworm-updates', suite='oldstable-updates', rows=self.rows))

    def test_index_not_bound_by_the_release_is_refused(self):
        release = m.parse_release(release_text(rows=self.rows))
        with self.assertRaisesRegex(m.Refused, 'not bound by the signed InRelease'):
            m.index_binding(release, 'main/source/Sources', {'bytes': 21, 'sha256': 'd' * 64}, {'bytes': 200, 'sha256': 'c' * 64})
        with self.assertRaisesRegex(m.Refused, 'not bound by the signed InRelease'):
            m.index_binding(release, 'main/source/Sources', {'bytes': 20, 'sha256': 'd' * 64}, {'bytes': 200, 'sha256': 'e' * 64})


class Archives(unittest.TestCase):
    def setUp(self):
        self.raw = make_deb('gcc-12', VERSION, 'amd64', {'./usr/bin/x86_64-linux-gnu-gcc-12': b'synthetic driver', './usr/bin/gcc-12': ('symlink', 'x86_64-linux-gnu-gcc-12')})

    def test_archive_matching_its_stanza_is_accepted(self):
        data, members = m.verify_binary_against_stanza(stanza_for(self.raw, 'gcc-12', VERSION), self.raw, 'gcc-12', VERSION, 'amd64')
        self.assertEqual(members['/usr/bin/gcc-12'], {'type': 'symlink', 'linkname': 'x86_64-linux-gnu-gcc-12'})

    def test_changed_stanza_size_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'size differs from its signed stanza'):
            m.verify_binary_against_stanza(stanza_for(self.raw, 'gcc-12', VERSION, size=len(self.raw) + 1), self.raw, 'gcc-12', VERSION, 'amd64')

    def test_changed_stanza_sha256_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'SHA-256 differs from its signed stanza'):
            m.verify_binary_against_stanza(stanza_for(self.raw, 'gcc-12', VERSION, digest='0' * 64), self.raw, 'gcc-12', VERSION, 'amd64')

    def test_gcc12_version_without_security_suffix_is_refused(self):
        raw = make_deb('gcc-12', '12.2.0-14', 'amd64', {'./usr/bin/x86_64-linux-gnu-gcc-12': b'synthetic driver'})
        with self.assertRaisesRegex(m.Refused, 'gcc-12 binary is not version'):
            m.verify_binary_against_stanza(stanza_for(raw, 'gcc-12', '12.2.0-14'), raw, 'gcc-12', '12.2.0-14', 'amd64')
        with self.assertRaisesRegex(m.Refused, 'Expected exactly one signed stanza'):
            m.select_stanza(stanza_for(raw, 'gcc-12', '12.2.0-14') + '\n', 'gcc-12', VERSION, 'amd64')

    def test_other_source_package_keeps_its_own_version(self):
        raw = make_deb('gcc', '4:12.2.0-3', 'amd64', {'./usr/bin/gcc': ('symlink', 'gcc-12')})
        data, _ = m.verify_binary_against_stanza(stanza_for(raw, 'gcc', '4:12.2.0-3', source='gcc-defaults'), raw, 'gcc', '4:12.2.0-3', 'amd64')
        self.assertEqual(data['Version'], '4:12.2.0-3')

    def test_control_file_differing_from_stanza_is_refused(self):
        raw = make_deb('gcc-12', VERSION, 'i386', {'./usr/bin/x86_64-linux-gnu-gcc-12': b'synthetic driver'})
        with self.assertRaisesRegex(m.Refused, 'control Architecture differs'):
            m.verify_binary_against_stanza(stanza_for(raw, 'gcc-12', VERSION), raw, 'gcc-12', VERSION, 'amd64')

    def test_doc_link_notice_is_read_from_the_authenticated_target(self):
        target = m.read_deb(make_deb('gcc-12-base', VERSION, 'amd64', {'./usr/share/doc/gcc-12-base/copyright': b'Synthetic notice\n'}))[1]
        linked = m.read_deb(make_deb('libgcc-s1', VERSION, 'amd64', {'./usr/share/doc/libgcc-s1': ('symlink', 'gcc-12-base')}))[1]
        notice = m.package_notice('libgcc-s1', {'libgcc-s1': {'members': linked}, 'gcc-12-base': {'members': target}})
        self.assertEqual(notice['archivePackage'], 'gcc-12-base')
        self.assertEqual(notice['linkChain'][-1]['sha256'], sha(b'Synthetic notice\n'))
        with self.assertRaisesRegex(m.Refused, 'gcc-12-base is not authenticated'):
            m.package_notice('libgcc-s1', {'libgcc-s1': {'members': linked}})


class Source(unittest.TestCase):
    def archives(self):
        debian = tar_bytes({'debian/copyright': b'Synthetic copyright\n', 'debian/copyright.in': b'Synthetic template\n', 'debian/rules': b'#!/usr/bin/make -f\n'}, 'xz')
        inner = tar_bytes({'gcc-12.2.0/COPYING.RUNTIME': b'Synthetic runtime exception\n', 'gcc-12.2.0/COPYING3': b'Synthetic GPL\n',
                           'gcc-12.2.0/gcc/LICENSE.component': b'component notice\n', 'gcc-12.2.0/gcc/README': b'not a notice\n'}, 'xz')
        orig = tar_bytes({'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz': inner}, 'gz')
        files = {'gcc-12_%s.debian.tar.xz' % VERSION: debian, 'gcc-12_12.2.0.orig.tar.gz': orig}
        rows = {name: {'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()}
        pin = {'member': 'debian/rules', 'bytes': len(b'#!/usr/bin/make -f\n'), 'sha256': sha(b'#!/usr/bin/make -f\n')}
        return files, rows, pin

    def test_matching_archives_yield_notices_and_recipe(self):
        files, rows, pin = self.archives()
        archives, notices, recipe = m.source_evidence(rows, files.__getitem__, {name: 'https://example.invalid/' + name for name in files}, pin)
        members = sorted(row['member'] for row in notices)
        self.assertEqual(members, ['debian/copyright', 'debian/copyright.in', 'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz/gcc-12.2.0/COPYING.RUNTIME',
                                   'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz/gcc-12.2.0/COPYING3',
                                   'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz/gcc-12.2.0/gcc/LICENSE.component'])
        self.assertEqual(recipe['sha256'], pin['sha256'])

    def test_tarball_not_matching_descriptor_is_refused_before_any_read(self):
        files, rows, pin = self.archives()
        changed = dict(files)
        changed['gcc-12_12.2.0.orig.tar.gz'] = files['gcc-12_12.2.0.orig.tar.gz'] + b'\0'
        with mock.patch.object(m, 'tar_members', wraps=m.tar_members) as reader, mock.patch.object(m, 'upstream_notices', wraps=m.upstream_notices) as upstream:
            with self.assertRaisesRegex(m.Refused, 'orig.tar.gz differs from the authenticated descriptor'):
                m.source_evidence(rows, changed.__getitem__, {name: 'u' for name in files}, pin)
            # The debian tarball sorts first and is authentic; the orig tarball is never opened.
            self.assertEqual(upstream.call_count, 0)
            self.assertEqual([call.args[1] for call in reader.call_args_list], ['xz'])

    def test_descriptor_rows_are_read_from_the_signed_body(self):
        body = ('Format: 3.0 (quilt)\nSource: gcc-12\nVersion: %s\nChecksums-Sha256:\n %s 3 x.tar.xz\n' % (VERSION, 'a' * 64))
        raw = ('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n' + body + '\n-----BEGIN PGP SIGNATURE-----\nsynthetic\n-----END PGP SIGNATURE-----\n').encode()
        self.assertEqual(m.dsc_rows(raw), {'x.tar.xz': {'bytes': 3, 'sha256': 'a' * 64}})
        with self.assertRaisesRegex(m.Refused, 'different source or version'):
            m.dsc_rows(raw.replace(VERSION.encode(), b'12.2.0-14'))


class Image(unittest.TestCase):
    driver = b'synthetic driver'

    def members(self):
        return m.read_deb(make_deb('gcc-12', VERSION, 'amd64', {'./usr': 'dir', './usr/bin': 'dir', './usr/share': 'dir', './usr/share/doc': 'dir',
                                                                './usr/share/doc/gcc-12-base': 'dir',
                                                                './usr/bin/x86_64-linux-gnu-gcc-12': self.driver,
                                                                './usr/bin/gcc-12': ('symlink', 'x86_64-linux-gnu-gcc-12'),
                                                                './usr/share/doc/gcc-12-base/README': b'doc'}))[1]

    def test_identical_file_and_symlink_are_accepted(self):
        view = view_of({'/usr/bin/x86_64-linux-gnu-gcc-12': self.driver, '/usr/bin/gcc-12': ('symlink', 'x86_64-linux-gnu-gcc-12')})
        self.assertTrue(m.compare_installed_file(view, '/usr/bin/x86_64-linux-gnu-gcc-12', self.members())['byteIdentical'])
        self.assertTrue(m.compare_installed_file(view, '/usr/bin/gcc-12', self.members())['targetMatches'])

    def test_consumed_file_replaced_in_a_later_layer_is_refused(self):
        view = view_of({'/usr/bin/x86_64-linux-gnu-gcc-12': self.driver}, {'/usr/bin/x86_64-linux-gnu-gcc-12': b'replaced driver!'})
        with self.assertRaisesRegex(m.Refused, 'differs from its authenticated archive member'):
            m.compare_installed_file(view, '/usr/bin/x86_64-linux-gnu-gcc-12', self.members())

    def test_symlink_with_another_target_is_refused(self):
        view = view_of({'/usr/bin/gcc-12': ('symlink', '/usr/local/bin/gcc')})
        with self.assertRaisesRegex(m.Refused, 'symlink /usr/bin/gcc-12 differs'):
            m.compare_installed_file(view, '/usr/bin/gcc-12', self.members())

    def test_archive_and_dpkg_list_must_reconcile(self):
        members = self.members()
        listed = ['/.', '/usr', '/usr/bin', '/usr/bin/x86_64-linux-gnu-gcc-12', '/usr/bin/gcc-12', '/usr/share', '/usr/share/doc',
                  '/usr/share/doc/gcc-12-base', '/usr/share/doc/gcc-12-base/README']
        view = view_of({'/usr/bin/x86_64-linux-gnu-gcc-12': self.driver, '/usr/bin/gcc-12': ('symlink', 'x86_64-linux-gnu-gcc-12'),
                        '/usr/share/doc/gcc-12-base/README': b'doc'})
        self.assertEqual(len(m.reconcile_installed(view, listed, members, None)), 3)
        with self.assertRaisesRegex(m.Refused, 'Archive members missing from the dpkg list'):
            m.reconcile_installed(view, [path for path in listed if path != '/usr/bin/gcc-12'], members, None)
        with self.assertRaisesRegex(m.Refused, 'Listed path is not a member'):
            m.reconcile_installed(view, listed + ['/usr/bin/extra'], members, None)

    def test_whited_out_file_is_absent_and_refused_unless_path_excluded(self):
        view = view_of({'/usr/bin/x86_64-linux-gnu-gcc-12': self.driver, '/usr/share/doc/gcc-12-base/README': b'doc'},
                       {'/usr/bin/.wh.x86_64-linux-gnu-gcc-12': b'', '/usr/share/doc/gcc-12-base/.wh.README': b''})
        with self.assertRaisesRegex(m.Refused, 'absent from the image'):
            m.compare_installed_file(view, '/usr/bin/x86_64-linux-gnu-gcc-12', self.members())
        excluded, _ = m.dpkg_path_filter(['path-exclude /usr/share/doc/*\npath-include /usr/share/doc/*/copyright\n'])
        self.assertTrue(m.compare_installed_file(view, '/usr/share/doc/gcc-12-base/README', self.members(), excluded)['absentByDpkgPathExclude'])
        with self.assertRaisesRegex(m.Refused, 'absent from the image'):
            m.compare_installed_file(view, '/usr/bin/x86_64-linux-gnu-gcc-12', self.members(), excluded)

    def test_directory_relisted_in_a_later_layer_keeps_earlier_files(self):
        view = view_of({'/var/lib/dpkg/info/gcc-12.list': b'/usr/bin/gcc-12\n'}, {'/var/lib/dpkg/info/other.list': b'/x\n'})
        self.assertIn('/var/lib/dpkg/info/gcc-12.list', view.entries)
        view = view_of({'/var/lib/dpkg/info/gcc-12.list': b'/usr/bin/gcc-12\n'}, {'/var/lib/dpkg/info/.wh..wh..opq': b''})
        self.assertNotIn('/var/lib/dpkg/info/gcc-12.list', view.entries)

    def test_resolution_follows_merged_usr_and_alternatives_links(self):
        view = view_of({'/lib': ('symlink', 'usr/lib'), '/usr/bin/cc': ('symlink', '/etc/alternatives/cc'),
                        '/etc/alternatives/cc': ('symlink', '/usr/bin/gcc'), '/usr/bin/gcc': ('symlink', 'gcc-12'),
                        '/usr/bin/gcc-12': ('symlink', 'x86_64-linux-gnu-gcc-12'), '/usr/bin/x86_64-linux-gnu-gcc-12': self.driver,
                        '/usr/lib/x86_64-linux-gnu/libc.so.6': b'synthetic libc'})
        physical, hops = view.resolve('/usr/bin/cc')
        self.assertEqual(physical, '/usr/bin/x86_64-linux-gnu-gcc-12')
        self.assertEqual([hop['path'] for hop in hops], ['/usr/bin/cc', '/etc/alternatives/cc', '/usr/bin/gcc', '/usr/bin/gcc-12'])
        self.assertEqual(view.resolve_parent('/lib/x86_64-linux-gnu/libc.so.6'), '/usr/lib/x86_64-linux-gnu/libc.so.6')

    def test_image_export_with_changed_layer_is_refused(self):
        layer = gzip.compress(image_layer({'/etc/hostname': b'synthetic\n'}))
        config = json.dumps({'architecture': 'amd64', 'os': 'linux', 'rootfs': {'diff_ids': ['sha256:' + sha(gzip.decompress(layer))]}}).encode()
        manifest = json.dumps({'config': {'digest': 'sha256:' + sha(config)}, 'layers': [{'mediaType': 'application/vnd.docker.image.rootfs.diff.tar.gzip', 'size': len(layer), 'digest': 'sha256:' + sha(layer)}]}).encode()
        blobs = {sha(config): config, sha(manifest): manifest, sha(layer): layer}
        index = json.dumps({'manifests': [{'digest': 'sha256:' + sha(manifest)}]}).encode()
        with mock.patch.object(m, 'IMAGE_MANIFEST_SHA256', sha(manifest)), mock.patch.object(m, 'IMAGE_CONFIG_SHA256', sha(config)), \
                tempfile.TemporaryDirectory() as spool:
            layers = m.verify_image_export(blobs.__getitem__, lambda digest: io.BytesIO(blobs[digest]), index, spool)[1]
            self.assertEqual(Path(layers[0]['path']).read_bytes(), gzip.decompress(layer))
            changed = dict(blobs)
            changed[sha(layer)] = layer + b'\0'
            with tempfile.TemporaryDirectory() as other, self.assertRaisesRegex(m.Refused, 'layer blob differs'):
                m.verify_image_export(changed.__getitem__, lambda digest: io.BytesIO(changed[digest]), index, other)
            wrong = json.dumps({'architecture': 'amd64', 'os': 'linux', 'rootfs': {'diff_ids': ['sha256:' + '0' * 64]}}).encode()
            wrong_manifest = json.dumps({'config': {'digest': 'sha256:' + sha(wrong)}, 'layers': json.loads(manifest)['layers']}).encode()
            mismatched = {sha(wrong): wrong, sha(wrong_manifest): wrong_manifest, sha(layer): layer}
            wrong_index = json.dumps({'manifests': [{'digest': 'sha256:' + sha(wrong_manifest)}]}).encode()
            with mock.patch.object(m, 'IMAGE_MANIFEST_SHA256', sha(wrong_manifest)), mock.patch.object(m, 'IMAGE_CONFIG_SHA256', sha(wrong)), \
                    tempfile.TemporaryDirectory() as other, self.assertRaisesRegex(m.Refused, 'diff ID differs from the config'):
                m.verify_image_export(mismatched.__getitem__, lambda digest: io.BytesIO(mismatched[digest]), wrong_index, other)


class Operator(unittest.TestCase):
    def test_operator_steps_need_explicit_trust(self):
        with tempfile.TemporaryDirectory() as directory:
            x = str(Path(directory) / 'missing' / 'x')
            with mock.patch.object(m.subprocess, 'run') as run, mock.patch.object(m.urllib.request, 'urlopen') as urlopen, \
                    mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
                self.assertEqual(m.main(['verify', '--image-archive', x, '--downloads', x, '--scratch', x, '--record', x, '--repository', x]), 2)
                self.assertEqual(m.main(['acquire', '--image-archive', x, '--output', x]), 2)
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(run.call_count + urlopen.call_count, 0)
        self.assertIn('need --operator-trust-execution', stderr.getvalue())


def restanza(row, old, new):
    require_one = row['stanza'].count(old)
    assert require_one == 1, old
    row['stanza'] = row['stanza'].replace(old, new)
    row['stanzaSha256'] = m.stanza_sha256(row['stanza'])


def transaction_record():
    """A consumer whose package transaction installs one gcc-12 package outside the image."""
    record = valid_record()
    row = package_row('lib32gcc-s1', 'consumer-transaction-consumption-unresolved', installed=False)
    row['consumerEdges'] = ['synthetic-consumer']
    record['packages'].append(row)
    record['consumers'][0]['transactionPackages'] = ['lib32gcc-s1']
    record['unresolvedInputs'].append({'consumer': 'synthetic-consumer', 'input': 'package:lib32gcc-s1', 'reason': 'Transaction member, use not retained.'})
    return record, [dict(CONSUMERS[0], transactionPackages=['lib32gcc-s1'])]


class Hardening(unittest.TestCase):
    def refused(self, record, message, **arguments):
        with self.assertRaisesRegex(m.Refused, message):
            check(record, **arguments)

    def test_symlink_chain_must_reach_the_file_it_claims(self):
        record = valid_record()
        entry = record['consumers'][0]['candidateEntryPoints'][0]
        entry['symlinkHops'] = entry['symlinkHops'][2:]
        self.refused(record, 'Symlink chain of /usr/bin/cc for synthetic-consumer has hops its resolution never reaches')
        record = valid_record()
        entry = record['consumers'][0]['executedEntryPoints'][0]
        entry['resolvedPath'] = '/usr/bin/x86_64-linux-gnu-g++-12'
        self.refused(record, 'does not reach its resolved path /usr/bin/x86_64-linux-gnu-g\\+\\+-12')
        # libc claimed at its unresolved alias, with the edges moved to match:
        # only the /lib link the candidate chain still records exposes it.
        record = valid_record()
        library = record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries'][1]
        library['symlinkHops'], library['path'] = [], '/lib/x86_64-linux-gnu/libc.so.6'
        record['childEdges'] = [edge for edge in record['childEdges'] if edge['path'] != '/lib']
        next(edge for edge in record['childEdges'] if edge['path'].endswith('libc.so.6'))['path'] = '/lib/x86_64-linux-gnu/libc.so.6'
        self.refused(record, 'passes over the recorded symlink /lib$')
        # A consistent chain through a link outside the system directories,
        # recorded as its own child edge, is still not a loader lookup.
        record = valid_record()
        library = record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries'][1]
        library['requestedPath'] = '/opt/synthetic/libc.so.6'
        library['symlinkHops'] = [{'path': '/opt/synthetic', 'physicalPath': '/opt/synthetic', 'linkname': '/usr/lib/x86_64-linux-gnu', 'owner': None}]
        record['childEdges'] = [edge for edge in record['childEdges'] if edge['path'] != '/lib']
        record['childEdges'].append(dict(record['childEdges'][0], path='/opt/synthetic', type='symlink', linkname='/usr/lib/x86_64-linux-gnu', owner=None,
                                         producerRecord=None, bytes=None, sha256=None))
        for key in ('bytes', 'sha256'):
            del record['childEdges'][-1][key]
        self.refused(record, 'libc.so.6 was not looked up in a system library directory')

    def test_library_found_in_a_later_system_directory_is_accepted(self):
        record = valid_record()
        for entry in record['consumers'][0]['executedEntryPoints'] + record['consumers'][0]['candidateEntryPoints']:
            library = entry['loadedLibraries'][1]
            library['requestedPath'], library['symlinkHops'] = '/usr/lib/x86_64-linux-gnu/libc.so.6', []
        record['childEdges'] = [edge for edge in record['childEdges'] if edge['path'] != '/lib']
        self.assertFalse(check(record)['a04Closed'])

    def test_executed_driver_needs_loader_and_libc_evidence(self):
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries'] = []
        self.refused(record, 'lacks loader closure evidence for /lib64/ld-linux-x86-64.so.2')
        record = valid_record()
        del record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries'][1]
        self.refused(record, 'lacks loader closure evidence for libc.so.6')
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries'][1]['owner'] = dict(LIBC, source='musl')
        self.refused(record, 'Loaded libc.so.6 for /usr/bin/gcc is not owned by a glibc package')
        record = valid_record()
        loaded = record['consumers'][0]['executedEntryPoints'][0]['loadedLibraries']
        loaded.append(copy.deepcopy(loaded[1]))
        self.refused(record, 'Library libc.so.6 is loaded twice')

    def test_loader_closure_in_another_order_is_accepted(self):
        record = valid_record()
        for entry in record['consumers'][0]['executedEntryPoints'] + record['consumers'][0]['candidateEntryPoints']:
            entry['loadedLibraries'].reverse()
        self.assertFalse(check(record)['a04Closed'])
        record['consumers'][0]['candidateEntryPoints'][0]['loadedLibraries'].reverse()
        self.refused(record, 'Observations of /usr/bin/x86_64-linux-gnu-gcc-12 disagree')

    def test_notices_reported_verified_with_an_open_gap_are_refused(self):
        record = valid_record()
        record['requirements']['completeNoticesOfSelectedPackagesAndSource'] = {'state': 'verified'}
        self.refused(record, 'Notices are reported verified while a notice reconciliation gap')
        record = valid_record()
        record['requirements']['completeNoticesOfSelectedPackagesAndSource'] = {'state': 'verified'}
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row != m.SOURCE_NOTICE_GAP]
        self.refused(record, 'or an unresolved package selection is open')

    def test_notice_inventory_is_bound_to_each_component_manifest(self):
        record = valid_record()
        record['sourceNotices'] = [row for row in record['sourceNotices'] if row.get('nestedArchive') != NEWLIB_COMPONENT]
        self.refused(record, 'Notices of gcc-12-12.2.0/newlib-4.1.0.tar.xz differ from its pinned manifest')
        record = valid_record()
        next(row for row in record['sourceNotices'] if row['member'].endswith('COPYING.NEWLIB'))['bytes'] = 137
        self.refused(record, 'Notice bytes of gcc-12-12.2.0/newlib-4.1.0.tar.xz differ')
        record = valid_record()
        next(row for row in record['sourceNotices'] if row.get('nestedArchive') == NEWLIB_COMPONENT)['nestedArchiveSha256'] = '6' * 64
        self.refused(record, 'Component tarball differs from its pin: gcc-12-12.2.0/newlib-4.1.0.tar.xz')
        record = valid_record()
        record['sourceNotices'].append(dict(record['sourceNotices'][-1], nestedArchive='gcc-12-12.2.0/gm2-20220506.tar.xz',
                                            member='gcc-12-12.2.0/gm2-20220506.tar.xz/gm2/gcc/m2/COPYING3'))
        self.refused(record, 'outside the pinned component manifest')

    def test_notice_rows_in_another_order_are_accepted(self):
        record = valid_record()
        record['sourceNotices'].reverse()
        self.assertFalse(check(record)['a04Closed'])

    def test_every_package_row_names_the_selected_source_version_and_architecture(self):
        record = valid_record()
        row = record['packages'][2]
        restanza(row, 'Architecture: amd64', 'Architecture: i386')
        row['architecture'] = 'i386'
        self.refused(record, 'Package row is not a gcc-12 12.2.0-14\\+deb12u1 amd64 binary: libgcc-s1')
        record = valid_record()
        row = record['packages'][2]
        restanza(row, 'Source: gcc-12', 'Source: gcc-13')
        restanza(row, 'Version: ' + VERSION, 'Version: 13.1.0-6')
        row.update(source='gcc-13', version='13.1.0-6')
        self.refused(record, 'Package row is not a gcc-12 12.2.0-14\\+deb12u1 amd64 binary: libgcc-s1')
        record = valid_record()
        restanza(record['packages'][2], 'Source: gcc-12', 'Source: gcc-12 (12.2.0-14)')
        self.refused(record, 'Stanza names another source version for libgcc-s1')

    def test_stanza_naming_the_same_source_version_is_accepted(self):
        record = valid_record()
        restanza(record['packages'][2], 'Source: gcc-12', 'Source: gcc-12 (%s)' % VERSION)
        self.assertFalse(check(record)['a04Closed'])

    def test_transaction_packages_reconcile_with_consumer_edges(self):
        record, consumers = transaction_record()
        self.assertFalse(check(record, consumers, transaction_packages=('lib32gcc-s1',))['a04Closed'])
        record, consumers = transaction_record()
        record['packages'][-1]['consumerEdges'] = []
        self.refused(record, 'Consumer edges of lib32gcc-s1 differ', consumers=consumers, transaction_packages=('lib32gcc-s1',))
        record, consumers = transaction_record()
        record['consumers'][0]['transactionPackages'] = []
        self.refused(record, 'Consumer transaction packages differ from the fixed consumer list', consumers=consumers, transaction_packages=('lib32gcc-s1',))
        record, consumers = transaction_record()
        consumers = [dict(consumers[0], transactionPackages=['lib32gcc-s1', 'lib32synthetic1'])]
        record['consumers'][0]['transactionPackages'] = ['lib32gcc-s1', 'lib32synthetic1']
        self.refused(record, 'Consumer transactions differ from the pinned transaction inventory', consumers=consumers, transaction_packages=('lib32gcc-s1',))
        record, consumers = transaction_record()
        record['consumers'][0]['transactionPackages'] = []
        self.refused(record, 'Consumer transactions differ from the pinned transaction inventory', consumers=[CONSUMERS[0]], transaction_packages=('lib32gcc-s1',))
        record, consumers = transaction_record()
        record['unresolvedInputs'][-1]['consumer'] = 'image'
        self.refused(record, 'Unresolved input for lib32gcc-s1 names other consumers', consumers=consumers, transaction_packages=('lib32gcc-s1',))
        record = valid_record()
        record['packages'][0]['consumerEdges'] = []
        self.refused(record, 'Consumer edges of gcc-12 differ')

    def test_claimed_absence_must_follow_the_recorded_path_filter(self):
        record = valid_record()
        record['packages'][2]['imageComparison']['absentByDpkgPathExclude'].append('/usr/share/doc/gcc-12-base/copyright')
        self.refused(record, 'Claimed absence of libgcc-s1 is not a recorded dpkg path-exclude: /usr/share/doc/gcc-12-base/copyright')
        record = valid_record()
        record['packages'][0]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/bin/x86_64-linux-gnu-gcc-ar-12']
        self.refused(record, 'not a recorded dpkg path-exclude: /usr/bin/x86_64-linux-gnu-gcc-ar-12')
        record = valid_record()
        record['image']['dpkgPathFilter']['rules'].append({'rule': 'path-exclude', 'pattern': '/usr/bin/*'})
        self.refused(record, 'rules differ from the recorded configuration')
        record = valid_record()
        changed = PATH_FILTER_TEXT + 'path-exclude /usr/bin/*\n'
        record['image']['dpkgPathFilter']['files'][0]['text'] = changed
        record['image']['dpkgPathFilter']['rules'] = m.dpkg_path_filter([changed])[1]
        self.refused(record, 'text differs from its file identity')
        record = valid_record()
        record['image']['dpkgPathFilter'] = {'files': [dict(path='/etc/dpkg/dpkg.cfg.d/synthetic', text=changed, **m.identity(changed.encode()))],
                                             'rules': m.dpkg_path_filter([changed])[1]}
        record['packages'][0]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/bin/x86_64-linux-gnu-gcc-ar-12']
        self.refused(record, 'dpkg path filter files differ from the pinned image configuration')
        self.assertFalse(check(record, path_filter_files=filter_pins(changed))['a04Closed'])
        record = valid_record()
        text = PATH_FILTER_TEXT + 'path-exclude /usr/bin/*\n'
        record['image']['dpkgPathFilter'] = {'files': [dict(path='/etc/dpkg/dpkg.cfg.d/synthetic', text=text, **m.identity(text.encode()))],
                                             'rules': m.dpkg_path_filter([text])[1]}
        record['packages'][0]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/bin/x86_64-linux-gnu-gcc-12']
        record['packages'][0]['consumedFiles'][0]['path'] = '/usr/bin/x86_64-linux-gnu-gcc-12'
        self.refused(record, 'A consumed file of gcc-12 is claimed absent: /usr/bin/x86_64-linux-gnu-gcc-12', path_filter_files=filter_pins(text))

    def test_library_owner_must_match_its_child_edge_owner(self):
        record = valid_record()
        for entry in record['consumers'][0]['executedEntryPoints'] + record['consumers'][0]['candidateEntryPoints']:
            entry['loadedLibraries'][1]['owner'] = dict(LIBC, version='2.36-9+deb12u99')
        self.refused(record, 'identity differs from its child edge at /usr/lib/x86_64-linux-gnu/libc.so.6')
        record = valid_record()
        record['consumers'][0]['executedEntryPoints'][0]['symlinkHops'][1]['owner'] = dict(GCC12, version='12.2.0-14')
        self.refused(record, 'identity differs from its consumed file at /usr/bin/gcc-12')

    def test_one_installed_package_has_one_source_identity(self):
        record = valid_record()
        edge = next(edge for edge in record['childEdges'] if edge['path'] == '/usr/lib/x86_64-linux-gnu/libc.so.6')
        edge['owner'] = dict(edge['owner'], sourceVersion='2.36-9+deb12u99')
        edge['producerRecord'] = None
        self.refused(record, 'Child edges give the installed package libc6 2.36-9\\+deb12u13 two source identities')

    def test_claimed_absence_must_be_a_canonical_path(self):
        record = valid_record()
        record['packages'][0]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/share/doc/../../bin/x86_64-linux-gnu-gcc-12']
        self.refused(record, 'Claimed absence of gcc-12 is not a canonical absolute path')
        record = valid_record()
        record['packages'][2]['imageComparison']['absentByDpkgPathExclude'] = ['/usr/share/lintian/overrides//libgcc-s1']
        self.refused(record, 'Claimed absence of libgcc-s1 is not a canonical absolute path')

    def test_notice_hash_must_be_a_string(self):
        record = valid_record()
        next(row for row in record['sourceNotices'] if row['member'] == 'debian/copyright.in')['sha256'] = int('1' * 64)
        self.refused(record, 'Source notice without a byte identity: debian/copyright.in')

    def test_unresolved_package_rows_are_unique_and_known(self):
        record = valid_record()
        record['unresolvedInputs'].insert(0, {'consumer': 'synthetic-consumer', 'input': 'package:libgcc-s1', 'reason': 'A second, contradicting row.'})
        self.refused(record, 'Package has more than one unresolved input: libgcc-s1')
        record = valid_record()
        record['unresolvedInputs'].append({'consumer': 'image', 'input': 'package:libsynthetic9', 'reason': 'Not in the record.'})
        self.refused(record, 'Unresolved input names a package outside the record: libsynthetic9')

    def test_every_source_notice_row_carries_a_byte_identity(self):
        record = valid_record()
        row = next(row for row in record['sourceNotices'] if row['member'] == 'debian/copyright')
        del row['bytes'], row['sha256']
        self.refused(record, 'Source notice without a byte identity: debian/copyright')
        record = valid_record()
        next(row for row in record['sourceNotices'] if row['member'].endswith('COPYING.NEWLIB'))['bytes'] = 24.5
        self.refused(record, 'Source notice without a byte identity: .*COPYING.NEWLIB')
        record = valid_record()
        next(row for row in record['sourceNotices'] if row['member'] == 'debian/copyright')['sha256'] = 'E' * 64
        self.refused(record, 'Source notice without a byte identity: debian/copyright')

    def test_acquisition_source_must_be_the_archive_or_its_pinned_snapshot(self):
        record = valid_record()
        record['packages'][0]['acquiredFrom'] = 'https://mirror.example.invalid/debian/' + record['packages'][0]['filename']
        self.refused(record, 'gcc-12 was acquired from neither the archive nor its pinned snapshot')
        record = valid_record()
        record['source']['archives'][1]['acquiredFrom'] = 'https://snapshot.debian.org/archive/debian/20260101T000000Z/pool/main/g/gcc-12/' + ORIG
        self.refused(record, 'orig.tar.gz was acquired from neither')
        record = valid_record()
        record['source']['dsc']['url'] = record['source']['dsc']['acquiredFrom']
        self.refused(record, 'dsc is not named by its archive pool path')
        record = valid_record()
        record['indexes'][0]['compressed']['acquiredFrom'] = record['indexes'][1]['compressed']['acquiredFrom']
        self.refused(record, 'main/binary-amd64/Packages was acquired from neither')


class Served(object):
    def __init__(self, body, declared=None):
        self.body = body
        self.headers = {'Content-Length': str(len(body) if declared is None else declared)}

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        return False

    def read(self, size):
        return self.body[:size]


class Fallback(unittest.TestCase):
    relative = 'pool/main/g/gcc-12/gcc-12_%s_amd64.deb' % VERSION
    body = b'synthetic archive bytes 137.75'

    def fetch(self, responses):
        calls = []

        def urlopen(request, timeout):
            calls.append(request.full_url)
            value = responses.get(request.full_url, urllib.error.URLError('synthetic: no route'))
            if isinstance(value, Exception):
                raise value
            return Served(value)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(m.urllib.request, 'urlopen', urlopen):
            target = Path(directory) / 'archive.deb'
            try:
                data, url = m.fetch_pinned(self.relative, target, 1024, m.identity(self.body))
                return data, url, calls, target.read_bytes()
            except m.Refused as error:
                return error, None, calls, target.exists()

    def test_unavailable_archive_falls_back_to_the_pinned_snapshot(self):
        primary, snapshot = m.ARCHIVE_ROOT + self.relative, m.SNAPSHOT_ARCHIVE_ROOT + self.relative
        data, url, calls, written = self.fetch({primary: urllib.error.HTTPError(primary, 404, 'Not Found', {}, None), snapshot: self.body})
        self.assertEqual((data, url, calls, written), (self.body, snapshot, [primary, snapshot], self.body))

    def test_available_archive_is_used_without_the_snapshot(self):
        primary = m.ARCHIVE_ROOT + self.relative
        data, url, calls, written = self.fetch({primary: self.body})
        self.assertEqual((url, calls, written), (primary, [primary], self.body))

    def test_changed_bytes_are_refused_not_replaced_by_the_snapshot(self):
        primary, snapshot = m.ARCHIVE_ROOT + self.relative, m.SNAPSHOT_ARCHIVE_ROOT + self.relative
        error, _, calls, written = self.fetch({primary: self.body + b'!', snapshot: self.body})
        self.assertRegex(str(error), 'differs from its signed pin')
        self.assertEqual((calls, written), ([primary], False))

    def test_connection_lost_during_the_read_falls_back_to_the_snapshot(self):
        primary, snapshot = m.ARCHIVE_ROOT + self.relative, m.SNAPSHOT_ARCHIVE_ROOT + self.relative

        class Reset(Served):
            def read(self, size):
                raise ConnectionResetError('synthetic reset')
        calls = []

        def urlopen(request, timeout):
            calls.append(request.full_url)
            return Reset(b'') if request.full_url == primary else Served(self.body)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(m.urllib.request, 'urlopen', urlopen):
            data, url = m.fetch_pinned(self.relative, Path(directory) / 'archive.deb', 1024, m.identity(self.body))
        self.assertEqual((data, url, calls), (self.body, snapshot, [primary, snapshot]))

    def test_body_shorter_than_declared_falls_back_to_the_snapshot(self):
        primary, snapshot = m.ARCHIVE_ROOT + self.relative, m.SNAPSHOT_ARCHIVE_ROOT + self.relative
        calls = []

        def urlopen(request, timeout):
            calls.append(request.full_url)
            return Served(self.body[:9], declared=len(self.body)) if request.full_url == primary else Served(self.body)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(m.urllib.request, 'urlopen', urlopen):
            data, url = m.fetch_pinned(self.relative, Path(directory) / 'archive.deb', 1024, m.identity(self.body))
        self.assertEqual((data, url, calls), (self.body, snapshot, [primary, snapshot]))

    def test_download_over_its_limit_is_refused_not_retried(self):
        primary = m.ARCHIVE_ROOT + self.relative
        error, _, calls, written = self.fetch({primary: self.body * 64, m.SNAPSHOT_ARCHIVE_ROOT + self.relative: self.body})
        self.assertRegex(str(error), 'Download exceeds its limit')
        self.assertEqual((calls, written), ([primary], False))

    def test_both_unavailable_is_refused(self):
        error, _, calls, written = self.fetch({})
        self.assertIsInstance(error, m.Refused)
        self.assertRegex(str(error), 'Neither the archive nor its snapshot served')
        self.assertEqual((len(calls), written), (2, False))

    def test_unsafe_relative_path_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'Unsafe archive path'):
            m.archive_urls('pool/../../etc/passwd')


class Whiteouts(unittest.TestCase):
    def test_same_layer_whiteout_hides_only_lower_entries_in_either_order(self):
        for upper in ({'/usr/bin/tool': b'upper tool 137', '/usr/bin/.wh.tool': b''}, {'/usr/bin/.wh.tool': b'', '/usr/bin/tool': b'upper tool 137'}):
            view = view_of({'/usr/bin/tool': b'lower tool', '/usr/bin/other': b'lower other'}, upper)
            self.assertEqual(view.entries['/usr/bin/tool']['sha256'], sha(b'upper tool 137'))
            self.assertEqual(view.entries['/usr/bin/tool']['layer'], 1)
            self.assertIn('/usr/bin/other', view.entries)

    def test_opaque_directory_keeps_same_layer_children_in_either_order(self):
        for upper in ({'/opt/kit/new': b'new 137', '/opt/kit/.wh..wh..opq': b''}, {'/opt/kit/.wh..wh..opq': b'', '/opt/kit/new': b'new 137'}):
            view = view_of({'/opt/kit/old': b'old', '/opt/other': b'kept'}, upper)
            self.assertNotIn('/opt/kit/old', view.entries)
            self.assertEqual(view.entries['/opt/kit/new']['sha256'], sha(b'new 137'))
            self.assertIn('/opt/other', view.entries)

    def test_whiteout_in_a_later_layer_still_hides_the_file(self):
        view = view_of({'/usr/bin/tool': b'lower tool'}, {'/usr/bin/tool': b'middle tool'}, {'/usr/bin/.wh.tool': b''})
        self.assertNotIn('/usr/bin/tool', view.entries)


class References(unittest.TestCase):
    pins = {'docs/synthetic-producer.json': {('sourcePackage',): 'glibc', ('sourceVersion',): '2.36-9+deb12u13', ('stages', 0, 'image'): m.IMAGE},
            'docs/synthetic-catalog.json#profiles.glibc': {('profiles', 'glibc', 'sourceVersion'): '2.36-9+deb12u14'}}

    def write(self, root, name, document):
        (Path(root) / 'docs').mkdir(exist_ok=True)
        (Path(root) / name).write_text(json.dumps(document))

    def test_referenced_record_must_keep_its_identity_fields(self):
        document = {'sourcePackage': 'glibc', 'sourceVersion': '2.36-9+deb12u13', 'stages': [{'image': m.IMAGE}], 'observedAt': '2026-11-17'}
        with tempfile.TemporaryDirectory() as root:
            self.write(root, 'docs/synthetic-producer.json', document)
            m.check_referenced_record(root, 'docs/synthetic-producer.json', self.pins)
            self.write(root, 'docs/synthetic-producer.json', dict(document, observedAt='2026-12-01', notes='unrelated change'))
            m.check_referenced_record(root, 'docs/synthetic-producer.json', self.pins)
            self.write(root, 'docs/synthetic-producer.json', dict(document, sourceVersion='2.36-9+deb12u99'))
            with self.assertRaisesRegex(m.Refused, 'differs from its identity at sourceVersion'):
                m.check_referenced_record(root, 'docs/synthetic-producer.json', self.pins)
            self.write(root, 'docs/synthetic-producer.json', dict(document, stages=[]))
            with self.assertRaisesRegex(m.Refused, 'differs from its identity at stages.0.image'):
                m.check_referenced_record(root, 'docs/synthetic-producer.json', self.pins)
            with self.assertRaisesRegex(m.Refused, 'has no pinned identity'):
                m.check_referenced_record(root, 'docs/other.json', self.pins)

    def test_fragment_reference_needs_its_member(self):
        with tempfile.TemporaryDirectory() as root:
            self.write(root, 'docs/synthetic-catalog.json', {'profiles': {'glibc': {'sourceVersion': '2.36-9+deb12u14'}}})
            m.check_referenced_record(root, 'docs/synthetic-catalog.json#profiles.glibc', self.pins)
            self.write(root, 'docs/synthetic-catalog.json', {'profiles': {'glibc-u13': {'sourceVersion': '2.36-9+deb12u14'}}})
            with self.assertRaisesRegex(m.Refused, 'lacks docs/synthetic-catalog.json#profiles.glibc'):
                m.check_referenced_record(root, 'docs/synthetic-catalog.json#profiles.glibc', self.pins)

    def test_child_producer_record_names_the_owning_source_and_version(self):
        owner = {'source': 'binutils', 'sourceVersion': '2.40-2'}
        m.check_producer_names({'selectedProfile': 'original-debian-binutils-2.40-2-build-v1'}, owner, 'x')
        with self.assertRaisesRegex(m.Refused, 'selects another profile'):
            m.check_producer_names({'selectedProfile': 'original-debian-binutils-2.41-1-build-v1'}, owner, 'x')
        with self.assertRaisesRegex(m.Refused, 'names another source or version'):
            m.check_producer_names({'sourcePackage': 'binutils', 'sourceVersion': '2.40-3'}, owner, 'x')
        with self.assertRaisesRegex(m.Refused, 'names no source and version'):
            m.check_producer_names({'observedAt': '2026-11-16'}, owner, 'x')


LEDGER = """# Plan

## 3. Ordered work ledger

| ID  | Work and initial state | Dependencies |
| --- | ---------------------- | ------------ |
| A01 | Publish the plan. **Closed** (#210). | None |
| A02 | Reconcile producer facets. %s | A01 |
| A04 | Close GCC 12. **Open.** | A02 |

## 4. Producer coverage checklist

| Task | Scope | State |
| ---- | ----- | ----- |
| A02  | Plan revisions | Granted 2026-12-03 **Closed** |
"""


class A02Ledger(unittest.TestCase):
    """A04's A02 dependency is read from the A02 row of the plan's ordered work ledger only."""

    def test_closed_ledger_row_is_verified_with_its_evidence(self):
        self.assertEqual(m.a02_requirement(LEDGER % '**Closed** (2026-12-03): record checked.'),
                         {'state': 'verified', 'evidence': {'document': 'docs/GATE-A-CLOSURE-PLAN.md', 'ledgerRow': 'A02', 'state': 'Closed'}})

    def test_open_row_that_says_when_it_closes_stays_open(self):
        self.assertEqual(m.a02_requirement(LEDGER % '**Evidence retained**. Closes after a completeness pass finds no omissions.'), m.A02_OPEN)

    def test_closed_marks_outside_the_a02_ledger_row_do_not_close_it(self):
        # The A01 row and the A02 row of another table both carry **Closed**.
        self.assertEqual(m.a02_requirement(LEDGER % '**Open.**'), m.A02_OPEN)

    def test_ledger_without_a_single_a02_row_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'no single A02 row'):
            m.a02_requirement((LEDGER % '**Closed**').replace('| A02 | Reconcile', '| A2 | Reconcile'))
        with self.assertRaisesRegex(m.Refused, 'no ordered work ledger'):
            m.a02_requirement((LEDGER % '**Closed**').replace('## 3. Ordered work ledger', '## 3. Work'))

    def test_record_a02_state_must_be_one_of_the_two_ledger_states(self):
        record = valid_record()
        record['requirements']['a02DependencyClosed'] = {'state': 'verified'}
        with self.assertRaisesRegex(m.Refused, 'A02 dependency differs from both closure plan ledger states'):
            check(record)
        record['requirements']['a02DependencyClosed'] = {'state': 'verified', 'evidence': dict(m.A02_CLOSED_EVIDENCE, ledgerRow='A03')}
        with self.assertRaisesRegex(m.Refused, 'A02 dependency differs from both closure plan ledger states'):
            check(record)


RECORD_PATH = DIRECTORY / 'gcc12-publisher-attestation.v1.json'
REPOSITORY = DIRECTORY.parents[1]


class TraceConsumption(unittest.TestCase):
    """Mapping a traced run's opens to authenticated gcc-12 members, on synthetic data."""

    CC1 = '/usr/lib/gcc/x86_64-linux-gnu/12/cc1'
    STDDEF = '/usr/lib/gcc/x86_64-linux-gnu/12/include/stddef.h'
    LIB32 = '/usr/lib32/libgcc_s.so.1'

    def index(self):
        return {self.CC1: ('cpp-12', self.CC1, {'bytes': 1370, 'sha256': 'c1' * 32}),
                self.STDDEF: ('libgcc-12-dev', self.STDDEF, {'bytes': 137, 'sha256': '5d' * 32}),
                self.LIB32: ('lib32gcc-s1', '/lib32/libgcc_s.so.1', {'bytes': 2741, 'sha256': '32' * 32})}

    def opened(self, path, sha, size, exec_=False, openers=('/usr/bin/x86_64-linux-gnu-gcc-12',), **extra):
        row = {'path': path, 'file': {'dev': 59, 'ino': 137}, 'access': ['read'], 'exec': exec_, 'openers': list(openers),
               'content': {'bytes': size, 'sha256': sha} if sha else {'unavailable': 'no live process in the container'},
               'pathTruncated': False, 'openedForWriting': False}
        row.update(extra)
        return row

    def observation(self, build_opened, control_opened=(), written=()):
        return {'control': {'container': 'c' * 64}, 'writes': list(written), 'summary': {'complete': True, 'containers': [
            {'container': 'c' * 64, 'opened': list(control_opened), 'executed': []},
            {'container': 'b' * 64, 'opened': list(build_opened),
             'executed': [{'path': self.CC1, 'invoked': ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1'], 'nameTruncated': False},
                          {'path': '/usr/bin/make', 'invoked': ['make'], 'nameTruncated': False}]}]}}

    def test_matching_opens_become_traced_files(self):
        files, executions, problems, children = m.trace_consumption(self.observation([
            self.opened(self.CC1, 'c1' * 32, 1370, exec_=True),
            self.opened(self.STDDEF, '5d' * 32, 137, openers=(self.CC1,)),
            self.opened('/usr/include/stdio.h', 'aa' * 32, 99)]), self.index())
        self.assertEqual(problems, [])
        self.assertEqual([(row['physicalPath'], row['package'], row['exec'], row['observedSha256']) for row in files],
                         [(self.CC1, 'cpp-12', True, 'c1' * 32), (self.STDDEF, 'libgcc-12-dev', False, '5d' * 32)])
        self.assertEqual(executions, [{'path': self.CC1, 'package': 'cpp-12', 'invoked': ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1']}])

    def test_files_of_other_packages_count_only_when_a_gcc12_program_opened_them(self):
        _, _, _, children = m.trace_consumption(self.observation([
            self.opened('/usr/include/stdio.h', 'aa' * 32, 99, openers=(self.CC1, '/usr/bin/sed')),
            self.opened('/usr/bin/x86_64-linux-gnu-as', 'bb' * 32, 98, exec_=True, openers=('/usr/bin/x86_64-linux-gnu-gcc-12',)),
            self.opened('/usr/include/x86_64-linux-gnu', None, None, openers=(self.CC1,), content={'unavailable': 'traced path is not a regular file'}),
            self.opened('/usr/lib/x86_64-linux-gnu/crt1.o', 'cc' * 32, 97, openers=('/usr/bin/x86_64-linux-gnu-ld.bfd',))]), self.index())
        # The driver is not in this synthetic index, so only cc1 counts as a GCC 12 program here.
        self.assertEqual(children, [{'path': '/usr/include/stdio.h', 'exec': False, 'openers': [self.CC1], 'observedBytes': 99, 'observedSha256': 'aa' * 32}])

    def test_programs_the_toolchain_executed_are_followed(self):
        collect2 = '/usr/lib/gcc/x86_64-linux-gnu/12/collect2'
        index = dict(self.index(), **{collect2: ('gcc-12', collect2, {'bytes': 1, 'sha256': '0c' * 32})})
        ld = '/usr/bin/x86_64-linux-gnu-ld.bfd'
        _, _, _, children = m.trace_consumption(self.observation([
            self.opened(collect2, '0c' * 32, 1, exec_=True, openers=('/usr/bin/x86_64-linux-gnu-gcc-12',)),
            self.opened(ld, 'dd' * 32, 7, exec_=True, openers=(collect2,)),
            self.opened('/usr/lib/x86_64-linux-gnu/Scrt1.o', 'ee' * 32, 8, openers=(ld,)),
            self.opened('/usr/lib/x86_64-linux-gnu/crt1.o', 'ef' * 32, 9, openers=('/usr/bin/make',))]), index)
        self.assertEqual([(row['path'], row['openers']) for row in children],
                         [(ld, [collect2]), ('/usr/lib/x86_64-linux-gnu/Scrt1.o', [ld])])

    def test_unhashed_or_differing_observations_have_no_identity(self):
        _, _, _, children = m.trace_consumption(self.observation([
            self.opened('/usr/include/stdio.h', 'aa' * 32, 99, openers=(self.CC1,)),
            dict(self.opened('/usr/include/stdio.h', None, None, openers=(self.CC1,)), file={'dev': 59, 'ino': 999})]), self.index())
        self.assertEqual((children[0]['observedBytes'], children[0]['observedSha256']), (None, None))

    def test_a_child_opened_for_writing_in_its_container_has_no_established_bytes(self):
        # cc1 read stdio.h once, matching the image; a write to the same inode means a later read was never hashed.
        stdio = '/usr/include/stdio.h'
        def write(path, opener, access='write'):
            return {'container': 'b' * 64, 'file': {'dev': 59, 'ino': 137}, 'path': path, 'access': access, 'opener': opener}
        for name, written in (('written by another program', [write(stdio, '/usr/bin/sed')]),
                              ('opened read-write by the reader itself', [write(stdio, self.CC1, access='read-write')]),
                              ('written by dpkg through the path itself', [write(stdio, m.DPKG)]),
                              ('installed and then written again', [write(stdio + '.dpkg-new', m.DPKG), write(stdio, '/usr/bin/sed')])):
            _, _, problems, children = m.trace_consumption(self.observation(
                [self.opened(stdio, 'aa' * 32, 99, openers=(self.CC1,))], written=written), self.index())
            self.assertEqual([(row['path'], row['observedBytes'], row['observedSha256']) for row in children], [(stdio, None, None)], name)
            self.assertEqual(problems, [], name)

    def test_a_child_installed_by_dpkg_or_written_elsewhere_keeps_its_bytes(self):
        stdio = '/usr/include/stdio.h'
        for name, written in (('dpkg extracting it', [{'container': 'b' * 64, 'file': {'dev': 59, 'ino': 137}, 'path': stdio + '.dpkg-new', 'access': 'write', 'opener': m.DPKG}]),
                              ('another inode at the same path', [{'container': 'b' * 64, 'file': {'dev': 59, 'ino': 138}, 'path': stdio, 'access': 'write', 'opener': '/usr/bin/sed'}]),
                              ('the control container', [{'container': 'c' * 64, 'file': {'dev': 59, 'ino': 137}, 'path': stdio, 'access': 'write', 'opener': '/usr/bin/sed'}])):
            _, _, _, children = m.trace_consumption(self.observation(
                [self.opened(stdio, 'aa' * 32, 99, openers=(self.CC1,))], written=written), self.index())
            self.assertEqual([(row['observedBytes'], row['observedSha256']) for row in children], [(99, 'aa' * 32)], name)

    def test_written_flag_without_write_evidence_is_a_problem(self):
        _, _, problems, _ = m.trace_consumption(self.observation([self.opened(self.STDDEF, '5d' * 32, 137, openedForWriting=True)]), self.index())
        self.assertEqual(problems, [{'path': self.STDDEF, 'reason': 'the summary marks this inode written but the observation lists no write'}])

    def test_control_container_is_not_consumption(self):
        files, _, _, _ = m.trace_consumption(self.observation([], control_opened=[self.opened(self.STDDEF, '5d' * 32, 137)]), self.index())
        self.assertEqual(files, [])

    def test_listed_path_is_kept_for_merged_usr_members(self):
        files, _, problems, _ = m.trace_consumption(self.observation([self.opened(self.LIB32, '32' * 32, 2741)]), self.index())
        self.assertEqual((files[0]['listedPath'], problems), ('/lib32/libgcc_s.so.1', []))

    def test_unverifiable_opens_are_problems(self):
        cases = {
            'traced bytes differ': self.opened(self.STDDEF, '00' * 32, 137),
            'size differs': self.opened(self.STDDEF, '5d' * 32, 138),
            'not hashed': self.opened(self.STDDEF, None, None),
            'may be truncated': self.opened(self.STDDEF, '5d' * 32, 137, pathTruncated=True),
        }
        def write(path, opener, access='write', container='b' * 64, ino=137):
            return {'container': container, 'file': {'dev': 59, 'ino': ino}, 'path': path, 'access': access, 'opener': opener}
        stale = [write(self.STDDEF, '/usr/bin/sed')]
        for name, row in cases.items():
            files, _, problems, _ = m.trace_consumption(self.observation([row]), self.index())
            self.assertEqual(len(problems), 1, name)
            self.assertEqual(problems[0]['path'], self.STDDEF, name)
            self.assertEqual(len(files), 1, name)
        for name, written in (('written by another program', stale),
                              ('written by dpkg through the member path itself', [write(self.STDDEF, m.DPKG)]),
                              ('opened read-write by dpkg', [write(self.STDDEF + '.dpkg-new', m.DPKG, access='read-write')]),
                              ('installed and then written again', [write(self.STDDEF + '.dpkg-new', m.DPKG), write(self.STDDEF, '/usr/bin/sed')])):
            files, _, problems, _ = m.trace_consumption(self.observation([self.opened(self.STDDEF, '5d' * 32, 137)], written=written), self.index())
            self.assertEqual(len(problems), 1, name)
            self.assertEqual(problems[0]['path'], self.STDDEF, name)
            self.assertEqual(len(files), 1, name)

    def test_dpkg_installation_and_writes_to_other_inodes_are_not_problems(self):
        for written in ([{'container': 'b' * 64, 'file': {'dev': 59, 'ino': 137}, 'path': self.STDDEF + '.dpkg-new', 'access': 'write', 'opener': m.DPKG}],
                        [{'container': 'b' * 64, 'file': {'dev': 59, 'ino': 138}, 'path': self.STDDEF, 'access': 'write', 'opener': '/usr/bin/sed'}],
                        [{'container': 'c' * 64, 'file': {'dev': 59, 'ino': 137}, 'path': self.STDDEF, 'access': 'write', 'opener': '/usr/bin/sed'}]):
            _, _, problems, _ = m.trace_consumption(self.observation([self.opened(self.STDDEF, '5d' * 32, 137)], written=written), self.index())
            self.assertEqual(problems, [])

    def test_two_observed_versions_have_no_single_digest(self):
        files, _, problems, _ = m.trace_consumption(self.observation([
            self.opened(self.STDDEF, '5d' * 32, 137), dict(self.opened(self.STDDEF, '00' * 32, 137), file={'dev': 59, 'ino': 512})]), self.index())
        self.assertIsNone(files[0]['observedSha256'])
        self.assertEqual(len(problems), 1)

    WORKFLOW = b'name: Go C-root consumer exec and open trace 2741\n'

    def carrier_observation(self, steps_ok=True, workflow=None, job=None, executed=True, at_head=None, recorded=None):
        carrier = m.TRACE_CARRIERS['go-c-root-bootstrap']
        head, objects = synthetic_objects(workflow or carrier['workflowFile'], at_head or self.WORKFLOW)
        observation = self.observation([self.opened(self.CC1, 'c1' * 32, 1370, exec_=True)])
        if not executed:
            observation['summary']['containers'][1]['executed'] = []
        observation.update(profile=m.TRACE_OBSERVATION_PROFILE, consumer='go-c-root-bootstrap', complete=True,
                           footer={'complete': True, 'incompleteReasons': []}, run={
            'runId': 137, 'runUrl': 'u', 'runAttempt': 1, 'headSha': head, 'conclusion': 'success',
            'workflowFile': workflow or carrier['workflowFile'], 'jobName': job or carrier['job'], 'workflowName': carrier['workflowName'],
            'workflowFileSha256AtRun': m.sha256(recorded or at_head or self.WORKFLOW), 'workflowFileObjectsAtRun': objects,
            'steps': [{'name': carrier['nativeStep'], 'conclusion': 'success' if steps_ok else 'failure'}]})
        return json.dumps(observation).encode()

    def test_trace_counts_only_from_its_own_carrier_with_a_successful_recipe(self):
        consumer = next(row for row in m.CONSUMERS if row['id'] == 'go-c-root-bootstrap')
        packages = [{'package': 'cpp-12', 'installedInImage': True, 'memberFiles': [{'path': self.CC1, 'bytes': 1370, 'sha256': 'c1' * 32}]}]
        row = m.traced_consumer_row(consumer, 'docs/measurements/x/observation.json', self.carrier_observation(), packages)
        self.assertEqual((row['complete'], row['resolves']), (True, ['headers-read', 'linked-objects', 'driver-subprograms']))
        for changes in ({'workflow': '.github/workflows/consumer-trace-calibration.yml'}, {'job': 'consumer-trace-calibration'}):
            with self.assertRaisesRegex(m.Refused, 'was not taken by its own carrier'):
                m.traced_consumer_row(consumer, 'x', self.carrier_observation(**changes), packages)
        for changes in ({'steps_ok': False}, {'executed': False}):
            row = m.traced_consumer_row(consumer, 'x', self.carrier_observation(**changes), packages)
            self.assertEqual((row['complete'], row['resolves']), (False, []), changes)
        for change in ({'footer': {'complete': False, 'incompleteReasons': ['lostEvents: 1']}}, {'footer': {'complete': True, 'incompleteReasons': ['x']}},
                       {'run': 'failure'}):
            observation = json.loads(self.carrier_observation())
            if 'run' in change:
                observation['run']['conclusion'] = change['run']
            else:
                observation.update(change)
            row = m.traced_consumer_row(consumer, 'x', json.dumps(observation).encode(), packages)
            self.assertEqual((row['complete'], row['resolves']), (False, []), change)

    def test_the_recorded_workflow_digest_must_be_the_file_at_the_run_head(self):
        consumer = next(row for row in m.CONSUMERS if row['id'] == 'go-c-root-bootstrap')
        packages = [{'package': 'cpp-12', 'installedInImage': True, 'memberFiles': [{'path': self.CC1, 'bytes': 1370, 'sha256': 'c1' * 32}]}]
        # The digest of the file as it is now, or of any other copy, is not the one the run's head held.
        with self.assertRaisesRegex(m.Refused, 'workflow digest other than that of .github/workflows/consumer-trace-go-bootstrap.yml at its run head'):
            m.traced_consumer_row(consumer, 'x', self.carrier_observation(recorded=self.WORKFLOW + b'# edited later\n'), packages)
        observation = json.loads(self.carrier_observation())
        other_head, _ = synthetic_objects(m.TRACE_CARRIERS['go-c-root-bootstrap']['workflowFile'], b'name: another head\n')
        for name, change, message in (('another head', {'headSha': other_head}, 'is not the commit'),
                                      ('no objects', {'workflowFileObjectsAtRun': None}, 'do not run from the commit'),
                                      ('changed blob', {'workflowFileObjectsAtRun': observation['run']['workflowFileObjectsAtRun'][:-1] + [
                                          dict(observation['run']['workflowFileObjectsAtRun'][-1], base64=base64.b64encode(b'x').decode())]},
                                       'does not hash to')):
            changed = copy.deepcopy(observation)
            changed['run'].update(change)
            if change.get('workflowFileObjectsAtRun', 0) is None:
                del changed['run']['workflowFileObjectsAtRun']
            with self.assertRaisesRegex(m.Refused, message, msg=name):
                m.traced_consumer_row(consumer, 'x', json.dumps(changed).encode(), packages)
        # A different workflow body is fine when it is the one at the run head and the recorded digest is its own.
        row = m.traced_consumer_row(consumer, 'x', self.carrier_observation(at_head=b'name: retitled 2742\n'), packages)
        self.assertEqual(row['complete'], True)

    def test_invocation_through_an_unrecorded_name_stays_open(self):
        consumer = next(row for row in m.CONSUMERS if row['id'] == 'go-c-root-bootstrap')
        packages = [{'package': 'cpp-12', 'installedInImage': True, 'memberFiles': [{'path': self.CC1, 'bytes': 1370, 'sha256': 'c1' * 32}]}]
        observation = json.loads(self.carrier_observation())
        observation['summary']['containers'][1]['executed'][0]['invoked'] = [self.CC1, '/usr/bin/cc', '/usr/bin/gcc']
        row = m.traced_consumer_row(consumer, 'x', json.dumps(observation).encode(), packages)
        self.assertEqual(row['unrecordedInvocations'], ['/usr/bin/cc'])

    def test_consumer_index_is_the_consumer_filesystem(self):
        packages = [{'package': 'cpp-12', 'installedInImage': True, 'memberFiles': [{'path': self.CC1, 'bytes': 1, 'sha256': 'c1' * 32}]},
                    {'package': 'lib32gcc-s1', 'installedInImage': False,
                     'memberFiles': [{'path': self.LIB32, 'listedPath': '/lib32/libgcc_s.so.1', 'bytes': 2, 'sha256': '32' * 32}]}]
        self.assertEqual(sorted(m.consumer_index(packages, [])), [self.CC1])
        self.assertEqual(sorted(m.consumer_index(packages, ['lib32gcc-s1'])), [self.CC1, self.LIB32])
        packages[1]['memberFiles'][0]['path'] = self.CC1
        with self.assertRaisesRegex(m.Refused, 'Two packages own'):
            m.consumer_index(packages, ['lib32gcc-s1'])

    def test_traced_exclusion_needs_a_complete_trace_of_a_consumer_holding_the_package(self):
        consumers = [{'id': 'a', 'transactionPackages': []}, {'id': 'b', 'transactionPackages': ['lib32gcc-s1']}]
        image = {'package': 'cpp-12', 'installedInImage': True}
        multilib = {'package': 'lib32gcc-s1', 'installedInImage': False}
        traces = [{'consumer': 'a', 'complete': True, 'tracedFiles': []},
                  {'consumer': 'b', 'complete': True, 'tracedFiles': [{'package': 'cpp-12'}]}]
        self.assertEqual(m.traced_not_opened(image, traces, consumers), ['a'])
        self.assertEqual(m.traced_not_opened(multilib, traces, consumers), ['b'])
        traces[1]['complete'] = False
        self.assertEqual(m.traced_not_opened(multilib, traces, consumers), [])


class CommittedRecord(unittest.TestCase):
    """Tampered copies of the committed record, checked against the real pins and repository records."""

    def setUp(self):
        self.record = json.loads(RECORD_PATH.read_text())
        self.record['verifier'] = dict(m.identity((REPOSITORY / m.VERIFIER_PATH).read_bytes()), path=m.VERIFIER_PATH)
        for edge in self.record['childEdges']:
            if edge['path'] in ('/usr/bin/gcc', '/usr/bin/g++'):
                edge.update(producerRecord=m.GCC_DEFAULTS_REFERENCE,
                            producerBinding='same signed source and version as the exact selected wrapper attestation')

    def outcome(self, record, root=REPOSITORY):
        m.check_record(record)
        return m.cross_check(record, root)

    def refused(self, record, message, root=REPOSITORY):
        with self.assertRaisesRegex(m.Refused, message):
            self.outcome(record, root)

    def consumer(self, record, name):
        return next(row for row in record['consumers'] if row['id'] == name)

    def traced(self):
        traces = [trace for trace in self.record['consumerTraces'] if trace['tracedFiles']]
        self.assertTrue(traces, 'the committed record binds no traced consumption')
        return traces[0]

    def package(self, name):
        return next(row for row in self.record['packages'] if row['package'] == name)

    def traced_only(self, trace):
        """A traced, not executed file no entry point reaches, in a package with another
        such file, so dropping it changes no entry point, execution or package role."""
        reached = set()
        for row in self.record['consumers']:
            for entry in row['executedEntryPoints']:
                reached.add(entry['resolvedPath'])
                reached.update(library['path'] for library in entry['loadedLibraries'])
        loose = [item for item in trace['tracedFiles'] if item['physicalPath'] not in reached and not item['exec']]
        return next(item for item in loose if sum(1 for other in loose if other['package'] == item['package']) > 1)

    def test_traced_file_must_stay_a_consumed_file(self):
        item = self.traced_only(self.traced())
        row = self.package(item['package'])
        row['consumedFiles'] = [entry for entry in row['consumedFiles'] if entry['physicalPath'] != item['physicalPath']]
        self.refused(self.record, 'Consumed gcc-12 files differ from the consumer entry points that reach them')

    def test_traced_file_must_match_its_member(self):
        self.traced()['tracedFiles'][0]['sha256'] = '0' * 64
        self.refused(self.record, 'Traced file differs from its recorded archive member')

    def test_traced_bytes_mismatch_needs_a_problem(self):
        self.traced()['tracedFiles'][0]['observedSha256'] = '0' * 64
        self.refused(self.record, 'Traced bytes differ from the member without a recorded problem')

    def test_trace_with_problems_resolves_nothing(self):
        trace = self.traced()
        trace['problems'] = [{'path': trace['tracedFiles'][0]['physicalPath'], 'reason': 'traced file was not hashed: gone'}]
        self.refused(self.record, 'resolves inputs its completeness and problems do not support')

    def test_incomplete_trace_resolves_nothing(self):
        self.traced()['complete'] = False
        self.refused(self.record, 'resolves inputs its completeness and problems do not support')

    def test_resolved_input_cannot_also_be_open(self):
        trace = self.traced()
        self.record['unresolvedInputs'].insert(0, {'consumer': trace['consumer'], 'input': trace['resolves'][0], 'reason': 'still open'})
        self.refused(self.record, 'is both unresolved and resolved by a trace')

    def test_traced_exclusion_must_follow_the_traces(self):
        row = next(row for row in self.record['packages'] if row['tracedNotOpenedBy'])
        row['tracedNotOpenedBy'] = []
        self.refused(self.record, 'Traced exclusion evidence differs from the traces for ' + re.escape(row['package']))

    def test_traced_consumption_must_follow_its_observation(self):
        # A consistent removal passes every data-only check; only deriving the
        # consumption again from the bound observation notices it.
        trace = self.traced()
        dropped = self.traced_only(trace)
        trace['tracedFiles'].remove(dropped)
        row = self.package(dropped['package'])
        for entry in row['consumedFiles']:
            if entry['physicalPath'] == dropped['physicalPath']:
                entry['consumers'].remove(trace['consumer'])
        row['consumedFiles'] = [entry for entry in row['consumedFiles'] if entry['consumers']]
        row['consumerEdges'] = sorted({consumer for entry in row['consumedFiles'] for consumer in entry['consumers']})
        m.check_record(self.record)
        self.refused(self.record, 'Traced consumption of %s differs from its observation' % re.escape(trace['consumer']))

    def test_complete_trace_needs_its_native_step_and_a_gcc12_execution(self):
        trace = self.traced()
        trace['nativeStepSucceeded'] = False
        self.refused(self.record, 'complete without a successful native step and a GCC 12 execution')
        self.setUp()
        trace = self.traced()
        trace['tracedExecutions'] = []
        self.refused(self.record, 'complete without a successful native step and a GCC 12 execution')

    def test_dropped_member_file_is_refused_by_its_pinned_listing(self):
        item = self.traced_only(self.traced())
        row = self.package(item['package'])
        row['memberFiles'] = [member for member in row['memberFiles'] if member['path'] != item['physicalPath']]
        self.refused(self.record, 'Member files of %s differ from the listing derived from its authenticated archive' % re.escape(item['package']))

    def test_traced_use_kind_must_follow_the_trace(self):
        item = self.traced_only(self.traced())
        consumed = next(entry for entry in self.package(item['package'])['consumedFiles'] if entry['physicalPath'] == item['physicalPath'])
        consumed['use'] = ['traced-executed']
        self.refused(self.record, 'Traced use of %s differs from the traces' % re.escape(item['physicalPath']))

    def test_file_a_gcc12_program_opened_needs_its_child_edge(self):
        trace = self.traced()
        self.assertTrue(trace['childFiles'])
        path = next(child['path'] for child in trace['childFiles'] if child['exec'])
        self.record['childEdges'] = [edge for edge in self.record['childEdges'] if edge['path'] != path]
        self.refused(self.record, 'File a GCC 12 program opened has no child edge: ' + re.escape(path))

    def child_with_edge(self):
        trace = self.traced()
        child = next(child for child in trace['childFiles'] if child['observedSha256'])
        edge = next(edge for edge in self.record['childEdges'] if edge['path'] == child['path'])
        return trace, child, edge

    def test_child_edge_bytes_must_match_what_the_toolchain_opened(self):
        _, child, edge = self.child_with_edge()
        edge['sha256'] = '0' * 64
        self.refused(self.record, 'Traced bytes of %s differ from its child edge without an unresolved input' % re.escape(child['path']))

    def test_child_edge_keeps_every_traced_opener(self):
        _, child, edge = self.child_with_edge()
        edge['via'] = [via for via in edge['via'] if via not in child['openers']]
        self.refused(self.record, 'Child edge omits a traced opener of ' + re.escape(child['path']))

    def test_unrecorded_invocation_stays_an_unresolved_input(self):
        trace = self.traced()
        self.assertTrue(trace['unrecordedInvocations'])
        self.record['unresolvedInputs'] = [row for row in self.record['unresolvedInputs'] if not row['input'].startswith('traced-invocation:')]
        self.refused(self.record, 'Unrecorded invocation is not an unresolved input')

    def test_trace_problem_blocks_byte_verification(self):
        trace = self.traced()
        path = trace['tracedFiles'][0]['physicalPath']
        trace['problems'] = [{'path': path, 'reason': 'traced bytes differ from the authenticated member'}]
        self.record['unresolvedInputs'] += [{'consumer': trace['consumer'], 'input': key, 'reason': 'reopened'} for key in trace['resolves']]
        self.record['unresolvedInputs'].append({'consumer': trace['consumer'], 'input': 'traced-content:' + path, 'reason': 'x'})
        trace['resolves'] = []
        self.assertEqual(self.record['requirements']['consumedFilesByteIdenticalAndSymlinksResolved']['state'], 'verified')
        self.refused(self.record, 'Byte mismatch reported as verified')

    def test_trace_that_does_not_count_selects_nothing(self):
        trace = self.traced()
        trace['complete'] = False
        self.record['unresolvedInputs'] += [{'consumer': trace['consumer'], 'input': key, 'reason': 'reopened'} for key in trace['resolves']]
        trace['resolves'] = []
        for row in self.record['packages']:
            row['tracedNotOpenedBy'] = [consumer for consumer in row['tracedNotOpenedBy'] if consumer != trace['consumer']]
        # Its files are still recorded as traced uses of consumed files, which it no longer supports.
        self.refused(self.record, 'Traced use of .* differs from the traces')

    def test_changed_observation_is_refused(self):
        trace = self.traced()

        def drop_one_open(document):
            container = next(row for row in document['summary']['containers'] if row['opened'])
            container['opened'].pop()
        self.changed_repository(trace['observation']['path'], drop_one_open, 'Trace observation differs from its record pin')

    def test_committed_record_and_reordered_pins_are_accepted(self):
        historical = json.loads(RECORD_PATH.read_text())
        self.assertTrue(self.outcome(historical))
        historical['observedAt'] = '2026-12-04T22:53:55+00:00'
        self.refused(historical, 'Child edge producer record differs from the expected binding')
        self.assertTrue(self.outcome(self.record))
        self.record['nodeProfilePinsReused'].reverse()
        self.assertTrue(self.outcome(self.record))

    def test_historical_attestation_needs_the_repository_verifier(self):
        historical = json.loads(RECORD_PATH.read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / m.VERIFIER_PATH
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed checkout 137')
            self.refused(historical, 'Running verifier differs from the repository copy', root)

    def test_swapped_gcc_and_gxx_resolutions_are_refused(self):
        first, second = self.consumer(self.record, 'node-22.16.0-original-build')['executedEntryPoints']
        for key in ('resolvedPath', 'bytes', 'sha256', 'owner'):
            first[key], second[key] = second[key], first[key]
        self.refused(self.record, 'Symlink chain of /usr/bin/gcc for node-22.16.0-original-build does not reach its resolved path /usr/bin/x86_64-linux-gnu-g\\+\\+-12')

    def test_empty_loader_closure_with_its_edges_dropped_is_refused(self):
        drivers = {entry['resolvedPath'] for row in self.record['consumers'] for entry in row['executedEntryPoints']}
        for row in self.record['consumers']:
            for entry in row['executedEntryPoints'] + row['candidateEntryPoints']:
                if entry['resolvedPath'] in drivers:
                    entry['loadedLibraries'] = []
        self.record['childEdges'] = [edge for edge in self.record['childEdges'] if edge['kind'] == 'symlink-on-executed-path']
        self.refused(self.record, 'lacks loader closure evidence for /lib64/ld-linux-x86-64.so.2')

    def changed_repository(self, name, change, message):
        """A copy of every repository record the check reads, with one of them changed."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            references = {m.VERIFIER_PATH, m.PLAN_PATH, 'scripts/producer-qualification/c-producer-profiles.v1.json', 'scripts/producer-qualification/node-original.v1.json',
                          'scripts/producer-qualification/binutils.v1.json', 'scripts/producer-qualification/binutils-image-identity.v1.json'}
            references |= {name.split('#', 1)[0] for row in self.record['consumers'] for name in row['records']}
            references |= {item['producerRecord'].split('#', 1)[0] for row in self.record['consumers'] for item in row['sourceBuiltInputs']}
            references |= {trace['observation']['path'] for trace in self.record['consumerTraces']}
            references |= {edge['producerRecord'] for edge in self.record['childEdges'] if edge['producerRecord']}
            for reference in references:
                (root / reference).parent.mkdir(parents=True, exist_ok=True)
                (root / reference).write_bytes((REPOSITORY / reference).read_bytes())
            self.assertTrue(self.outcome(self.record, root))
            document = json.loads((root / name).read_text())
            change(document)
            (root / name).write_text(json.dumps(document))
            self.refused(self.record, message, root)

    def test_record_a02_state_must_match_the_repository_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            references = {m.VERIFIER_PATH, m.PLAN_PATH, 'scripts/producer-qualification/c-producer-profiles.v1.json', 'scripts/producer-qualification/node-original.v1.json',
                          'scripts/producer-qualification/binutils.v1.json', 'scripts/producer-qualification/binutils-image-identity.v1.json'}
            references |= {name.split('#', 1)[0] for row in self.record['consumers'] for name in row['records']}
            references |= {item['producerRecord'].split('#', 1)[0] for row in self.record['consumers'] for item in row['sourceBuiltInputs']}
            references |= {trace['observation']['path'] for trace in self.record['consumerTraces']}
            references |= {edge['producerRecord'] for edge in self.record['childEdges'] if edge['producerRecord']}
            for reference in references:
                (root / reference).parent.mkdir(parents=True, exist_ok=True)
                (root / reference).write_bytes((REPOSITORY / reference).read_bytes())
            self.assertTrue(self.outcome(self.record, root))
            plan = (root / m.PLAN_PATH).read_text()
            row = next(line for line in plan.split('\n') if line.startswith('| A02 ') and 'Reconcile' in line)
            state = m.a02_requirement(plan)['state']
            changed = row.replace('**Closed**', '**Evidence retained**') if state == 'verified' else row.replace('**Evidence retained**', '**Closed**')
            self.assertNotEqual(changed, row)
            (root / m.PLAN_PATH).write_text(plan.replace(row, changed))
            self.refused(self.record, 'A02 dependency differs from the closure plan ledger', root)

    def test_changed_identity_of_a_referenced_record_is_refused(self):
        self.changed_repository('docs/measurements/glibc-u13-original-producer-2026-11-17.json', lambda document: document.update(sourceVersion='2.36-9+deb12u99'),
                                'glibc-u13-original-producer-2026-11-17.json differs from its identity at sourceVersion')

    def test_catalog_naming_another_image_is_refused(self):
        self.changed_repository('scripts/producer-qualification/c-producer-profiles.v1.json', lambda document: document.update(image='docker.io/library/debian:bookworm'),
                                'c-producer-profiles.v1.json#profiles.glibc differs from its identity at image')

    def test_duplicate_transaction_pin_is_refused(self):
        def duplicate(document):
            files = document['profiles']['glibc-u13']['files']
            row = next(row for row in files if row.get('package') == 'lib32asan8')
            files.insert(0, dict(row, sha256='137' + '0' * 61))
        self.changed_repository('scripts/producer-qualification/c-producer-profiles.v1.json', duplicate, 'Profile glibc-u13 pins lib32asan8 more than once')

    def test_libc_edge_with_another_source_version_is_refused(self):
        edge = next(edge for edge in self.record['childEdges'] if edge['path'] == '/usr/lib/x86_64-linux-gnu/libc.so.6')
        edge['owner'] = dict(edge['owner'], sourceVersion='2.36-9+deb12u99')
        edge['producerRecord'], edge['producerBinding'] = None, 'no producer record for this source and version in the repository'
        self.refused(self.record, 'Child edges give the installed package libc6 2.36-9\\+deb12u13 two source identities')

    def test_later_library_directory_when_an_earlier_one_resolves_is_refused(self):
        driver = '/usr/bin/x86_64-linux-gnu-gcc-12'
        for row in self.record['consumers']:
            for entry in row['executedEntryPoints'] + row['candidateEntryPoints']:
                if entry['resolvedPath'] == driver:
                    library = next(library for library in entry['loadedLibraries'] if library['name'] == 'libc.so.6')
                    library['requestedPath'], library['symlinkHops'] = '/usr/lib/x86_64-linux-gnu/libc.so.6', []
        # The loader's own chain still records /lib, so the earlier lookup resolves.
        self.refused(self.record, 'Loaded library libc.so.6 of /usr/bin/gcc for node-22.16.0-original-build is found in /lib/x86_64-linux-gnu before /usr/lib/x86_64-linux-gnu')

    def test_disagreeing_candidate_observations_are_refused(self):
        entry = next(entry for entry in self.consumer(self.record, 'node-22.16.0-original-build')['candidateEntryPoints']
                     if entry['invocation'] == '/usr/lib/gcc/x86_64-linux-gnu/12/cc1')
        entry['owner'], entry['loadedLibraries'] = None, []
        self.refused(self.record, 'Observations of /usr/lib/gcc/x86_64-linux-gnu/12/cc1 disagree')

    def test_changed_node_default_lookups_are_refused(self):
        self.changed_repository('scripts/producer-qualification/node-original.v1.json', lambda document: document.update(compilerDefaultLookups=[{'name': 'gcc', 'role': 'tool-gcc'}]),
                                'node-original.v1.json differs from its identity at compilerDefaultLookups')

    def test_emptied_source_built_compiler_fragment_is_refused(self):
        self.changed_repository('docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json',
                                lambda document: document.update(ocamlCompilerSourceBuildFollowUp={}),
                                '#ocamlCompilerSourceBuildFollowUp differs from its identity at ocamlCompilerSourceBuildFollowUp.frozenBuildRecipe')

    def test_transaction_dropped_from_one_glibc_profile_is_refused(self):
        def drop(document):
            files = document['profiles']['glibc-u13']['files']
            files[:] = [row for row in files if row.get('package') != 'lib32asan8']
        self.changed_repository('scripts/producer-qualification/c-producer-profiles.v1.json', drop,
                                'Transaction packages of glibc-2.36-9\\+deb12u13-debian-build differ from its profile glibc-u13')

    def test_changed_transaction_pin_in_one_glibc_profile_is_refused(self):
        def change(document):
            next(row for row in document['profiles']['glibc-u13']['files'] if row.get('package') == 'lib32asan8')['sha256'] = '137' + '0' * 61
        self.changed_repository('scripts/producer-qualification/c-producer-profiles.v1.json', change,
                                'lib32asan8 differs from the transaction pin of profile glibc-u13')

    def test_fresh_records_bind_both_exact_gcc_defaults_wrappers(self):
        wrappers = [edge for edge in self.record['childEdges'] if edge['path'] in ('/usr/bin/gcc', '/usr/bin/g++')]
        self.assertEqual(len(wrappers), 2)
        self.assertTrue(self.outcome(self.record, REPOSITORY))
        for edge in wrappers:
            edge['producerRecord'] = None
        self.record['verifier'] = dict(m.identity((REPOSITORY / m.VERIFIER_PATH).read_bytes()), path=m.VERIFIER_PATH)
        # Even with the old timestamp, changes cannot inherit the exact snapshot exception.
        self.refused(self.record, 'Child edge producer record differs from the expected binding')
        for edge in wrappers:
            owner = dict(edge['owner'])
            del owner['architecture']
            with self.assertRaisesRegex(m.Refused, 'Gcc-defaults selected wrapper identity differs'):
                m.child_producer_reference(dict(edge, owner=owner))
            self.assertIsNone(m.child_producer_reference(dict(edge, path='/usr/bin/cc')))
            edge.update(m.child_edge_row(edge))
            self.assertEqual(edge['producerRecord'], m.GCC_DEFAULTS_REFERENCE)
        self.assertTrue(self.outcome(self.record, REPOSITORY))
        def change(document):
            del document['noticeChains']
        self.changed_repository(m.GCC_DEFAULTS_REFERENCE, change, 'Gcc-defaults wrapper and notice evidence differs from its pin')

    def test_fresh_record_cannot_reclassify_a_selected_wrapper_as_gcc12(self):
        path = '/usr/bin/g++'
        self.assertTrue(self.outcome(self.record))
        edge = next(edge for edge in self.record['childEdges'] if edge['path'] == path)
        self.record['childEdges'].remove(edge)
        package = next(row for row in self.record['packages'] if row['package'] == 'g++-12')
        owner = {key: package[key] for key in ('package', 'source', 'version')}
        package['consumedFiles'].append({'path':path,'physicalPath':path,'type':'symlink','linkname':edge['linkname'],
                                         'targetMatches':True,'consumers':edge['consumers'],'use':['symlink-on-executed-path']})
        package['consumedFiles'].sort(key=lambda row: row['path'])
        package['consumerEdges'] = sorted(set(package['consumerEdges']) | set(edge['consumers']))
        for consumer in self.record['consumers']:
            for entry in consumer['executedEntryPoints'] + consumer['candidateEntryPoints']:
                for hop in entry['symlinkHops']:
                    if hop['physicalPath'] == path:
                        hop['owner'] = owner
        self.refused(self.record, 'Child edges must contain both selected GCC wrapper paths exactly once')

    def test_historical_attestation_needs_the_repository_verifier(self):
        historical = json.loads(RECORD_PATH.read_text())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / m.VERIFIER_PATH
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed checkout 137')
            self.refused(historical, 'Running verifier differs from the repository copy', root)

    def test_child_edge_bound_to_a_record_of_another_producer_is_refused(self):
        other = 'docs/measurements/binutils-original-producer-2026-11-16.json'
        source_identity = ('glibc', '2.36-9+deb12u13')
        for edge in self.record['childEdges']:
            owner = edge['owner'] or {}
            if (owner.get('source'), owner.get('sourceVersion')) == source_identity:
                edge['producerRecord'] = other
        with mock.patch.dict(m.CHILD_PRODUCER_RECORDS, {source_identity: other}):
            self.refused(self.record, 'Child producer record docs/measurements/binutils-original-producer-2026-11-16.json selects another profile')

    def test_dropped_newlib_and_gm2_notices_are_refused(self):
        self.record['sourceNotices'] = [row for row in self.record['sourceNotices'] if 'newlib' not in row.get('nestedArchive', '') and 'gm2' not in row.get('nestedArchive', '')]
        self.refused(self.record, 'Notices of gcc-12-12.2.0/gm2-20220506.tar.xz differ from its pinned manifest')

    def test_notices_reported_verified_with_their_gap_open_are_refused(self):
        self.record['requirements']['completeNoticesOfSelectedPackagesAndSource'] = {'state': 'verified'}
        self.refused(self.record, 'Notices are reported verified')

    def test_row_from_another_source_is_refused(self):
        row = next(row for row in self.record['packages'] if row['package'] == 'libatomic1')
        restanza(row, 'Source: gcc-12', 'Source: gcc-13')
        restanza(row, 'Version: ' + VERSION, 'Version: 13.1.0-6')
        row.update(source='gcc-13', version='13.1.0-6')
        self.refused(self.record, 'Package row is not a gcc-12 12.2.0-14\\+deb12u1 amd64 binary: libatomic1')

    def test_changed_transaction_edges_are_refused(self):
        next(row for row in self.record['packages'] if row['package'] == 'lib32asan8')['consumerEdges'] = ['node-22.16.0-original-build']
        self.refused(self.record, 'Consumer edges of lib32asan8 differ')

    def test_transaction_moved_off_one_consumer_is_refused(self):
        moved = self.consumer(self.record, 'glibc-2.36-9+deb12u14-debian-build')
        kept = 'glibc-2.36-9+deb12u13-debian-build'
        names = set(moved['transactionPackages'])
        moved['transactionPackages'] = []
        for row in self.record['packages']:
            if row['package'] in names:
                row['consumerEdges'] = [kept]
        for row in self.record['unresolvedInputs']:
            if row['input'][len('package:'):] in names:
                row['consumer'] = kept
        self.refused(self.record, 'Consumer transaction packages differ from the fixed consumer list for glibc-2.36-9\\+deb12u14-debian-build')

    def test_assembler_and_linker_candidates_are_compared_with_the_node_pins(self):
        for row in self.record['consumers']:
            for entry in row['candidateEntryPoints']:
                if entry['invocation'] == '/usr/bin/as':
                    entry['sha256'] = '137' + '0' * 61
        self.refused(self.record, 'tool-as pin differs from the image file evidence')

    def test_absence_outside_the_path_filter_is_refused(self):
        row = next(row for row in self.record['packages'] if row['package'] == 'gcc-12')
        row['imageComparison']['absentByDpkgPathExclude'].append('/usr/bin/x86_64-linux-gnu-gcc-ar-12')
        self.refused(self.record, 'not a recorded dpkg path-exclude: /usr/bin/x86_64-linux-gnu-gcc-ar-12')


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + sys.argv[2:], verbosity=1)
