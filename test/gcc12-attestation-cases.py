"""Synthetic controls for the GCC 12 publisher-attestation verifier and record check.

Every archive, stanza, keyring and image layer here is built in memory. No
network, container, compiler or project code runs. The first argument names
the directory holding gcc12-attestation.py, so a changed copy can be tested.
"""
import copy
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

DIRECTORY = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('gcc12_attestation', DIRECTORY / 'gcc12-attestation.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

VERSION = m.SOURCE_VERSION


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
DEFAULTS = {'package': 'gcc', 'source': 'gcc-defaults', 'version': '4:12.2.0-3'}
LIBC = {'package': 'libc6', 'source': 'glibc', 'version': '2.36-9+deb12u13'}
DRIVER = b'synthetic driver'
LIBC_BODY = b'synthetic libc'
IMAGE_PACKAGES = ('gcc-12', 'gcc-12-base', 'libgcc-s1')


def check(record, consumers=None):
    return m.check_record(record, CONSUMERS if consumers is None else consumers, IMAGE_PACKAGES, ())
CONSUMERS = [{'id': 'synthetic-consumer', 'entryPoints': ['/usr/bin/gcc'], 'candidateEntryPoints': ['/usr/bin/cc'],
              'unresolved': [('headers-read', 'No retained header list.')]}]


def entry_point():
    return {'invocation': '/usr/bin/gcc', 'resolvedPath': '/usr/bin/x86_64-linux-gnu-gcc-12', 'owner': GCC12, 'bytes': len(DRIVER), 'sha256': sha(DRIVER),
            'symlinkHops': [{'path': '/usr/bin/gcc', 'physicalPath': '/usr/bin/gcc', 'linkname': 'gcc-12', 'owner': DEFAULTS},
                            {'path': '/usr/bin/gcc-12', 'physicalPath': '/usr/bin/gcc-12', 'linkname': 'x86_64-linux-gnu-gcc-12', 'owner': GCC12}],
            'loadedLibraries': [{'name': 'libc.so.6', 'path': '/usr/lib/x86_64-linux-gnu/libc.so.6', 'owner': LIBC, 'bytes': len(LIBC_BODY), 'sha256': sha(LIBC_BODY),
                                 'symlinkHops': [{'path': '/lib', 'physicalPath': '/lib', 'linkname': 'usr/lib', 'owner': None}]}]}


def close(record):
    record['unresolvedInputs'] = []
    record['requirements'] = {name: {'state': 'verified'} for name in m.REQUIREMENTS}
    record['packages'] = [row for row in record['packages'] if not row['role'].endswith('consumption-unresolved')]
    record['a04Closed'] = record['classificationAttained'] = True
    return record


def valid_record():
    """A record that passes check_record, built from synthetic archives."""
    packages = []
    for name, role, consumed in (('gcc-12', 'selected', True), ('gcc-12-base', 'notice-link-target', False), ('libgcc-s1', 'installed-consumption-unresolved', False)):
        raw = make_deb(name, VERSION, 'amd64', {'./usr/share/doc/gcc-12-base/copyright': b'Synthetic copyright\n'})
        stanza = stanza_for(raw, name, VERSION)
        filename = m.fields(stanza)['Filename']
        row = {'package': name, 'version': VERSION, 'architecture': 'amd64', 'source': 'gcc-12', 'role': role, 'filename': filename,
               'url': m.ARCHIVE_ROOT + filename, 'bytes': len(raw), 'sha256': sha(raw), 'signedIndex': m.INDEXES[0], 'stanza': stanza,
               'stanzaSha256': m.stanza_sha256(stanza), 'controlMatchesStanza': True, 'consumedFiles': [], 'consumerEdges': [], 'installedInImage': True,
               'imageComparison': {'regularFiles': 1, 'symlinks': 1, 'absentByDpkgPathExclude': [], 'allPresentByteIdenticalAndTargetsMatch': True},
               'notice': {'archivePackage': 'gcc-12-base', 'linkChain': ([] if name == 'gcc-12-base' else [{'archive': name, 'member': '/usr/share/doc/' + name, 'type': 'symlink', 'linkname': 'gcc-12-base'}]) +
                          [{'archive': 'gcc-12-base', 'member': '/usr/share/doc/gcc-12-base/copyright', 'type': 'file', 'bytes': 20, 'sha256': sha(b'Synthetic copyright\n')}]}}
        if consumed:
            body = DRIVER
            row['consumedFiles'] = [{'path': '/usr/bin/x86_64-linux-gnu-gcc-12', 'physicalPath': '/usr/bin/x86_64-linux-gnu-gcc-12', 'type': 'file', 'bytes': len(body),
                                     'imageSha256': sha(body), 'debMemberSha256': sha(body), 'byteIdentical': True, 'consumers': ['synthetic-consumer'], 'use': ['executed']},
                                    {'path': '/usr/bin/gcc-12', 'physicalPath': '/usr/bin/gcc-12', 'type': 'symlink', 'linkname': 'x86_64-linux-gnu-gcc-12', 'targetMatches': True,
                                     'consumers': ['synthetic-consumer'], 'use': ['symlink-on-executed-path']}]
            row['consumerEdges'] = ['synthetic-consumer']
        packages.append(row)
    dsc = b'synthetic descriptor'
    debian = b'synthetic debian tarball'
    orig = b'synthetic orig tarball'
    names = {'dsc': 'gcc-12_%s.dsc' % VERSION, 'debian': 'gcc-12_%s.debian.tar.xz' % VERSION, 'orig': 'gcc-12_12.2.0.orig.tar.gz'}
    sources_stanza = ('Package: gcc-12\nVersion: %s\nDirectory: pool/main/g/gcc-12\nChecksums-Sha256:\n %s %d %s\n %s %d %s\n %s %d %s'
                      % (VERSION, sha(dsc), len(dsc), names['dsc'], sha(orig), len(orig), names['orig'], sha(debian), len(debian), names['debian']))
    signatures = [{'signingFingerprint': k, 'primaryFingerprint': v} for k, v in sorted(m.EXPECTED_SIGNATURES.items())]
    indexes = []
    for path in m.INDEXES:
        canonical, compressed = {'bytes': 100, 'sha256': 'a' * 64}, {'bytes': 10, 'sha256': 'b' * 64}
        indexes.append({'path': path, 'compressed': dict(compressed, path=path + '.xz', url=m.ARCHIVE_ROOT + 'dists/bookworm/' + path.rsplit('/', 1)[0] + '/by-hash/SHA256/' + 'b' * 64),
                        'canonical': dict(canonical, path=path),
                        'inReleaseLines': [m.line_for('a' * 64, 100, path), m.line_for('b' * 64, 10, path + '.xz')], 'boundInInRelease': True})
    record = {
        'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE, 'classification': 'publisher-attested', 'classificationAttained': False,
        'sourceBuildClaimed': False, 'reproductionClaimed': False, 'historicalByteEqualityClaimed': False,
        'image': {'reference': m.IMAGE, 'manifestSha256': m.IMAGE_MANIFEST_SHA256, 'configSha256': m.IMAGE_CONFIG_SHA256,
                  'layers': [{'digest': 'sha256:' + '1' * 64, 'bytes': 10, 'diffId': 'sha256:' + '2' * 64}],
                  'dpkgStatus': {'path': '/var/lib/dpkg/status', 'bytes': 10, 'sha256': '3' * 64}},
        'consumers': [{'id': 'synthetic-consumer', 'executedEntryPoints': [entry_point()],
                       'candidateEntryPoints': [dict(entry_point(), invocation='/usr/bin/cc')]}],
        'archiveKeyring': dict(m.ARCHIVE_KEYRING, signingKeys=[{'primaryFingerprint': v, 'userIds': [], 'subkeyFingerprints': [k] if k != v else []} for k, v in m.EXPECTED_SIGNATURES.items()]),
        'signedRelease': dict(m.IN_RELEASE, codename='bookworm', suite='oldstable', signatures=signatures, fingerprintsAsserted=True, gpgvExitCode=0,
                              mutationControl={'mutation': 'Origin: Debian -> Origin: Xebian', 'changedExitCode': 1, 'changedBadSignatureReported': True, 'restoredExitCode': 0}),
        'indexes': indexes,
        'packages': packages,
        'source': {'sourcesStanza': sources_stanza, 'sourcesStanzaSha256': m.stanza_sha256(sources_stanza),
                   'dsc': {'name': names['dsc'], 'bytes': len(dsc), 'sha256': sha(dsc)},
                   'archives': [{'name': names[k], 'bytes': len(v), 'sha256': sha(v), 'dscRow': {'bytes': len(v), 'sha256': sha(v)}, 'matchedBeforeRead': True}
                                for k, v in (('debian', debian), ('orig', orig))],
                   'recipe': dict(m.RECIPE_PIN, archive=names['debian'])},
        'sourceNotices': [{'archive': names['debian'], 'member': member, 'bytes': 1, 'sha256': 'c' * 64} for member in m.DEBIAN_NOTICES] +
                         [{'archive': names['orig'], 'member': 'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz/gcc-12.2.0/' + n, 'bytes': 1, 'sha256': 'd' * 64}
                          for n in m.UPSTREAM_REQUIRED_NOTICES + m.COMPONENT_REQUIRED_NOTICES],
        'childEdges': [
            {'path': '/lib', 'type': 'symlink', 'linkname': 'usr/lib', 'owner': None, 'producerRecord': None},
            {'path': '/usr/bin/gcc', 'type': 'symlink', 'linkname': 'gcc-12', 'owner': dict(DEFAULTS, sourceVersion='1.203'), 'producerRecord': None},
            {'path': '/usr/lib/x86_64-linux-gnu/libc.so.6', 'type': 'file', 'bytes': len(LIBC_BODY), 'sha256': sha(LIBC_BODY),
             'owner': dict(LIBC, sourceVersion='2.36-9+deb12u13'), 'producerRecord': m.CHILD_PRODUCER_RECORDS[('glibc', '2.36-9+deb12u13')]}],
        'unresolvedInputs': [{'consumer': 'synthetic-consumer', 'input': 'headers-read', 'reason': 'No retained header list.'},
                             {'consumer': 'image', 'input': 'package:libgcc-s1', 'reason': 'No retained record of its use.'}, dict(m.SOURCE_NOTICE_GAP)],
        'publisherAttestations': [],
        'requirements': dict({name: {'state': 'verified'} for name in m.REQUIREMENTS}, consumerInventoryResolved={'state': 'not-verified', 'reason': 'unresolved inputs'},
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
        self.assertEqual(m.check_record(record, consumers, ('gcc-12', 'gcc-12-base'), ())['a04Closed'], True)

    def test_unresolved_input_forces_a04_open(self):
        record = valid_record()
        record['requirements'] = {name: {'state': 'verified'} for name in m.REQUIREMENTS}
        record['a04Closed'] = record['classificationAttained'] = True
        self.refused(record, 'Unresolved inputs reported as a resolved inventory')
        record['requirements']['consumerInventoryResolved'] = {'state': 'not-verified', 'reason': 'x'}
        self.refused(record, 'a04Closed must be true only')

    def test_unverified_requirement_forces_a04_open_without_unresolved_inputs(self):
        record = close(valid_record())
        record['requirements']['a02DependencyClosed'] = {'state': 'not-verified', 'reason': 'A02 open'}
        with self.assertRaisesRegex(m.Refused, 'a04Closed must be true only'):
            m.check_record(record, [dict(CONSUMERS[0], unresolved=[])], ('gcc-12', 'gcc-12-base'), ())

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


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + sys.argv[2:], verbosity=1)
