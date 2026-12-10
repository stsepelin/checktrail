"""GCC 12 publisher-attestation evidence for Gate A work package A04.

Three subcommands:

* ``check-record RECORD`` is data-only. It re-checks the committed evidence
  record's internal consistency and runs in ordinary validation.
* ``acquire`` downloads public Debian metadata, archives and source files.
* ``verify`` runs the pinned image's own ``gpgv`` (network none, read-only
  root and inputs) and then reads every archive, tarball and exported image
  layer as data.

``acquire`` and ``verify`` require ``--operator-trust-execution``. Nothing in
this module installs a package, runs a maintainer script, or executes GCC or
project code; ``gpgv`` from the pinned image is the only program run inside
a container, and that container is not described as a sandbox.
"""
import argparse
import base64
import datetime
import fnmatch
import gzip
import hashlib
import http.client
import io
import json
import lzma
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import struct
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request

SCHEMA_VERSION = 1
PROFILE = 'debian-gcc-12-12.2.0-14+deb12u1-publisher-attestation-v1'
SOURCE_PACKAGE = 'gcc-12'
SOURCE_VERSION = '12.2.0-14+deb12u1'
ARCHITECTURE = 'amd64'
CODENAME = 'bookworm'
ARCHIVE_ROOT = 'https://deb.debian.org/debian/'
IMAGE = 'docker.io/coqorg/coq@sha256:1f69b9224f068d408e6be7a3f536f67395d00c3497b97bdb99ee2d2c4c91954c'
IMAGE_MANIFEST_SHA256 = '1f69b9224f068d408e6be7a3f536f67395d00c3497b97bdb99ee2d2c4c91954c'
IMAGE_CONFIG_SHA256 = '1800d215751b3f9113556efafa95267fc7641ee6bddbcaf29f692773fbc6cbf3'

# The bookworm InRelease already pinned by binutils.v1.json and the shared
# C producer catalog; its date is part of that pin.
IN_RELEASE = {
    'url': 'https://deb.debian.org/debian/dists/bookworm/InRelease',
    'snapshotFileUrl': 'https://snapshot.debian.org/file/736a99b8b096598d48c438eb356bd074fecfbf23',
    'bytes': 151075,
    'sha256': '77737fa4b34f2693e982cc9ee35736816c35a7778fc2d326cc1bbf5b301fe1aa',
    'date': 'Sat, 11 Jul 2026 10:16:37 UTC',
}
INDEXES = ('main/binary-amd64/Packages', 'main/source/Sources')
# The snapshot in which the pinned InRelease was first seen. It still serves
# the indexes and pool files that release names after deb.debian.org drops
# them; every byte fetched from either root is checked against the same pin.
SNAPSHOT_ARCHIVE_ROOT = 'https://snapshot.debian.org/archive/debian/20260711T103542Z/'

# The archive keyring as shipped in the pinned image, recorded by
# binutils-apt-index-preparation.v1.json.
ARCHIVE_KEYRING = {
    'path': '/usr/share/keyrings/debian-archive-keyring.gpg',
    'bytes': 55918,
    'sha256': '506b815cbb32d9b6066b4a2aa524071e071761e7e7f68c3ac74f3061ba852017',
}
# debian-keyring.gpg (developer keys) verifies .dsc uploads, never the archive.
DEVELOPER_KEYRING_SHA256 = '115140a66a82e8aff366b5f322e1b2ff0aea610b88b02474e1a27dcd600aabe5'

# Exact signatures expected on this InRelease: signing key -> primary key.
# The signing fingerprints match the earlier independent observation in
# binutils-apt-index-preparation.v1.json; the primary fingerprints are the
# bookworm and trixie archive keys and the bookworm stable release key.
EXPECTED_SIGNATURES = {
    '4CB50190207B4758A3F73A796ED0E7B82643E131': 'B8B80B5B623EAB6AD8775C45B7C5D7D6350947F8',
    'B8E5F13176D2A7A75220028078DBA3BC47EF2265': '04B54C3CDCA79751B16BC6B5225629DF75B188BD',
    '4D64FEC119C2029067D6E791F8D2585B8783D481': '4D64FEC119C2029067D6E791F8D2585B8783D481',
}

# debian/rules of the selected source, pinned in c-producer-profiles.v1.json.
RECIPE_PIN = {'member': 'debian/rules', 'bytes': 2950, 'sha256': 'e99bd407df7ea7d0b26428416c048c482a30e55aa581781f842292b7182fdaf9'}
UPSTREAM_REQUIRED_NOTICES = ('COPYING.RUNTIME', 'COPYING3')
# Component notices known to be in the pinned GCC tree; their absence means
# the notice enumeration stopped short.
COMPONENT_REQUIRED_NOTICES = ('libsanitizer/LICENSE.TXT', 'libffi/LICENSE', 'libstdc++-v3/include/pstl/LICENSE.txt')
NOTICE_NAME = re.compile(r'^(COPYING|COPYRIGHT|LICEN[CS]E|NOTICE)', re.I)


def is_notice_file(path):
    """A file named as a notice anywhere in an upstream tree."""
    return NOTICE_NAME.match(path.rsplit('/', 1)[-1]) is not None
DEBIAN_NOTICES = ('debian/copyright', 'debian/copyright.in')
ORIG_ARCHIVE = 'gcc-12_12.2.0.orig.tar.gz'

# Every notice-named file of each upstream component tarball nested in the
# orig archive. ``listingSha256`` covers ``<sha256>  <bytes>  <member>`` lines
# sorted by member, so a dropped, added or changed notice fails the check.
COMPONENT_NOTICE_MANIFEST = {
    'gcc-12-12.2.0/gcc-12.2.0-dfsg.tar.xz': {
        'nestedArchiveSha256': '50c63ff82919323c25fbbb4a9eae259edc974118a0fb30c905190cb782ec11c2',
        'listingSha256': '6804f9fd7d13183654510b5ea1214bbbdc21f4297680f69c090560dfb1680882',
        'members': (
            'gcc-12.2.0/COPYING', 'gcc-12.2.0/COPYING.LIB', 'gcc-12.2.0/COPYING.RUNTIME', 'gcc-12.2.0/COPYING3', 'gcc-12.2.0/COPYING3.LIB',
            'gcc-12.2.0/gcc/COPYING', 'gcc-12.2.0/gcc/COPYING.LIB', 'gcc-12.2.0/gcc/COPYING3', 'gcc-12.2.0/gcc/COPYING3.LIB',
            'gcc-12.2.0/gcc/ada/doc/share/copyright.tex', 'gcc-12.2.0/gcc/go/gofrontend/LICENSE', 'gcc-12.2.0/gcc/testsuite/gcc.dg/params/LICENSE',
            'gcc-12.2.0/gcc/testsuite/gcc.dg/vect/tsvc/license.txt', 'gcc-12.2.0/include/COPYING', 'gcc-12.2.0/include/COPYING3',
            'gcc-12.2.0/libcody/LICENSE', 'gcc-12.2.0/libffi/LICENSE', 'gcc-12.2.0/libffi/LICENSE-BUILDTOOLS', 'gcc-12.2.0/libgo/LICENSE',
            'gcc-12.2.0/libgo/go/golang.org/x/mod/LICENSE', 'gcc-12.2.0/libgo/go/golang.org/x/sync/LICENSE',
            'gcc-12.2.0/libgo/go/golang.org/x/tools/LICENSE', 'gcc-12.2.0/libgo/go/golang.org/x/xerrors/LICENSE',
            'gcc-12.2.0/libiberty/COPYING.LIB', 'gcc-12.2.0/libiberty/copying-lib.texi', 'gcc-12.2.0/libphobos/libdruntime/LICENSE.txt',
            'gcc-12.2.0/libphobos/src/LICENSE_1_0.txt', 'gcc-12.2.0/libquadmath/COPYING.LIB', 'gcc-12.2.0/libsanitizer/LICENSE.TXT',
            'gcc-12.2.0/libstdc++-v3/doc/html/manual/license.html', 'gcc-12.2.0/libstdc++-v3/include/pstl/LICENSE.txt',
            'gcc-12.2.0/zlib/contrib/dotzlib/LICENSE_1_0.txt',
        ),
    },
    'gcc-12-12.2.0/gm2-20220506.tar.xz': {
        'nestedArchiveSha256': 'd184441d2cad952f2cf3a8fa18174cedfa154133274dd5f8025a0fe55a68c1df',
        'listingSha256': '6154b3f5109bce3da938acefd45f73c395bebadb1db2a30ec1a8d621ebfc2de0',
        'members': (
            'gm2/gcc/m2/COPYING.FDL', 'gm2/gcc/m2/COPYING.RUNTIME', 'gm2/gcc/m2/COPYING3', 'gm2/gcc/m2/COPYING3.LIB',
            'gm2/gcc/m2/images/LICENSE.IMG', 'gm2/gcc/m2/www/tools/texi2tr/html/license.tpl',
        ),
    },
    'gcc-12-12.2.0/newlib-4.1.0.tar.xz': {
        'nestedArchiveSha256': '0dc9b1ff82a16da39500f36e931fb85e30c5aeaa0467531209737043655eae9a',
        'listingSha256': '6e4ee7d23a3706009e00fc533c15d1716214395789ad2c2f3520abbfe1c47c1c',
        'members': (
            'newlib-4.1.0/COPYING', 'newlib-4.1.0/COPYING.LIB', 'newlib-4.1.0/COPYING.LIBGLOSS', 'newlib-4.1.0/COPYING.NEWLIB',
            'newlib-4.1.0/COPYING3', 'newlib-4.1.0/COPYING3.LIB', 'newlib-4.1.0/include/COPYING', 'newlib-4.1.0/include/COPYING3',
            'newlib-4.1.0/newlib/libc/posix/COPYRIGHT', 'newlib-4.1.0/newlib/libc/sys/linux/linuxthreads/LICENSE',
        ),
    },
}

# gcc-12 binary packages installed by the glibc and glibc-u13 consumers'
# pinned build-dep transaction (c-producer-profiles.v1.json); not in the image.
GLIBC_TRANSACTION_GCC12 = (
    'g++-12-multilib', 'gcc-12-multilib', 'lib32asan8', 'lib32atomic1', 'lib32gcc-12-dev', 'lib32gcc-s1',
    'lib32gomp1', 'lib32itm1', 'lib32quadmath0', 'lib32stdc++-12-dev', 'lib32stdc++6', 'lib32ubsan1',
    'libx32asan8', 'libx32atomic1', 'libx32gcc-12-dev', 'libx32gcc-s1', 'libx32gomp1', 'libx32itm1',
    'libx32quadmath0', 'libx32stdc++-12-dev', 'libx32stdc++6', 'libx32ubsan1',
)

# gcc-12 binary packages installed in the pinned image, from its dpkg status.
IMAGE_GCC12_PACKAGES = (
    'cpp-12', 'g++-12', 'gcc-12', 'gcc-12-base', 'libasan8', 'libatomic1', 'libcc1-0', 'libgcc-12-dev', 'libgcc-s1',
    'libgomp1', 'libitm1', 'liblsan0', 'libquadmath0', 'libstdc++-12-dev', 'libstdc++6', 'libtsan2', 'libubsan1',
)

# Child edges bind to an existing producer record only by source and version;
# byte equality between that build and the image file is not claimed.
CHILD_PRODUCER_RECORDS = {
    ('glibc', '2.36-9+deb12u13'): 'docs/measurements/glibc-u13-original-producer-2026-11-17.json',
    ('binutils', '2.40-2'): 'docs/measurements/binutils-original-producer-2026-11-16.json',
}

# Identity fields each referenced consumer or producer record must still
# carry: a reference that keeps its file but changes what it describes is
# refused. Keys are field paths; integers index lists.
REFERENCED_RECORD_IDENTITIES = {
    'scripts/producer-qualification/node-original.v1.json': {
        ('profile',): 'fresh-original-node2216-official-source-archive-build', ('image',): IMAGE,
        ('compilerEnvironment', 'CC'): 'unset', ('compilerEnvironment', 'CXX'): 'unset',
        ('compilerDefaultLookups',): [{'name': 'gcc', 'role': 'tool-gcc'}, {'name': 'g++', 'role': 'tool-gxx'}]},
    'scripts/producer-qualification/go-bootstrap.v1.json': {
        ('profile',): 'original-go-c-root-source-chain-v1', ('profiles', 0, 'id'): 'supported-c-bootstrap',
        ('profiles', 0, 'image'): IMAGE, ('profiles', 0, 'environment', 'CC'): 'gcc'},
    'docs/measurements/artifact-identities-2026-10-21/provider-c-root-sdk-and-generator-replays.json': {
        ('compilerStages', 0, 'id'): 'supported-c-bootstrap', ('compilerStages', 0, 'image'): IMAGE},
    'scripts/producer-qualification/binutils.v1.json': {
        ('profile',): 'original-debian-binutils-2.40-2-build-v1', ('image',): IMAGE,
        ('sourcePackage', 'package'): 'binutils', ('sourcePackage', 'version'): '2.40-2'},
    'docs/measurements/binutils-original-producer-2026-11-16.json': {
        ('selectedProfile',): 'original-debian-binutils-2.40-2-build-v1'},
    'scripts/producer-qualification/c-producer-profiles.v1.json#profiles.glibc': {
        ('profiles', 'glibc', 'profile'): 'original-debian-glibc-2.36-9+deb12u14-build-v1',
        ('profiles', 'glibc', 'sourcePackage'): 'glibc', ('profiles', 'glibc', 'sourceVersion'): '2.36-9+deb12u14', ('image',): IMAGE},
    'scripts/producer-qualification/c-producer-profiles.v1.json#profiles.glibc-u13': {
        ('profiles', 'glibc-u13', 'profile'): 'original-debian-glibc-2.36-9+deb12u13-build-v1',
        ('profiles', 'glibc-u13', 'sourcePackage'): 'glibc', ('profiles', 'glibc-u13', 'sourceVersion'): '2.36-9+deb12u13', ('image',): IMAGE},
    'docs/measurements/glibc-u13-original-producer-2026-11-17.json': {
        ('selectedProfile',): 'original-debian-glibc-2.36-9+deb12u13-build-v1', ('sourcePackage',): 'glibc',
        ('sourceVersion',): '2.36-9+deb12u13', ('observedImage', 'manifestDigest'): 'sha256:' + IMAGE_MANIFEST_SHA256,
        ('observedImage', 'configDigest'): 'sha256:' + IMAGE_CONFIG_SHA256},
    'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json': {
        ('supportingOcamlLibrarySourceBuildFollowUp', 'pinnedImagePackageSourceMetadata', 'image'): IMAGE},
    'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json#ocamlCompilerSourceBuildFollowUp': {
        ('ocamlCompilerSourceBuildFollowUp', 'frozenBuildRecipe', 'selectedImage'): IMAGE,
        ('ocamlCompilerSourceBuildFollowUp', 'frozenBuildRecipe', 'sourceArchiveSha256'): '83683ddad54bd23773591a9f757e702fa5cfa2ea1b124d8fe75a73729e592bfe',
        ('ocamlCompilerSourceBuildFollowUp', 'nativeBuildObservation', 'state'): 'completed',
        ('ocamlCompilerSourceBuildFollowUp', 'nativeBuildObservation', 'recipeSha256'): 'aa2d05b200d6252c332a190f37982fa950a71aabbd6bbfb5f92b89994f1aa7bd'},
    'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json#supportingOcamlLibrarySourceBuildFollowUp': {
        ('supportingOcamlLibrarySourceBuildFollowUp', 'frozenMainLibrarySourceBuildRecipe', 'image'): IMAGE,
        ('supportingOcamlLibrarySourceBuildFollowUp', 'frozenMainLibrarySourceBuildRecipe', 'driverSha256'): 'cfc3754f46f8fb2e8eef3b1694582f293b1f601116bfa48e24abef98a95c1b85',
        ('supportingOcamlLibrarySourceBuildFollowUp', 'originalGmpSourceAcquisition', 'sourcePackage'): 'gmp',
        ('supportingOcamlLibrarySourceBuildFollowUp', 'originalGmpSourceAcquisition', 'sourceVersion'): '2:6.2.1+dfsg1-1.1'},
    'scripts/producer-qualification/web-runtime-acquisition.v1.json': {
        ('baseImage',): IMAGE, ('sourceCommit',): '10eb5ac119eec9cb4267a8e035066473983f5f3a'},
    'docs/measurements/web-runtime-original-builds-2026-11-16.json': {
        ('upstreamSourceCommit',): '10eb5ac119eec9cb4267a8e035066473983f5f3a'},
}
# Every executed driver is dynamically linked: its closure must name the
# loader and libc, or the child edges for them could be dropped unnoticed.
PROGRAM_INTERPRETER = '/lib64/ld-linux-x86-64.so.2'
REQUIRED_LOADED = (PROGRAM_INTERPRETER, 'libc.so.6')
LOADER_SOURCE = 'glibc'
# The pinned image's dpkg configuration, in dpkg's reading order. Claimed
# absences are explained only by rules read from text with these identities.
DPKG_PATH_FILTER_FILES = (
    {'path': '/etc/dpkg/dpkg.cfg.d/docker', 'bytes': 3753, 'sha256': '48815b77988c5a60794a3dc78f17e5daee9876947ced4ccd423003511351295a'},
    {'path': '/etc/dpkg/dpkg.cfg.d/docker-apt-speedup', 'bytes': 259, 'sha256': 'ab3af717d57cbbea36555833dc1ae031fa46750b879199ec579ee00be9aa0124'},
)
# Node profile tool pins compared with the image files this record resolved.
NODE_PIN_ROLES = ('tool-gcc', 'tool-gxx', 'tool-cc1', 'tool-cc1plus', 'tool-collect2', 'tool-as', 'tool-ld', 'tool-loader')
VERIFIER_PATH = 'scripts/producer-qualification/gcc12-attestation.py'
PLAN_PATH = 'docs/GATE-A-CLOSURE-PLAN.md'
A02_CLOSED_EVIDENCE = {'document': PLAN_PATH, 'ledgerRow': 'A02', 'state': 'Closed'}
A02_OPEN = {'state': 'not-verified', 'reason': 'The closure plan makes A04 closure depend on A02, which its ordered work ledger lists as open.'}
CHILD_ARCHIVE_COMPARISON = {'performed': False, 'obligationOf': 'child producer',
                            'reason': 'A file from another source package is not attested under A04; its archive comparison belongs to its own producer.'}

LIMITS = {
    'index': 128 * 1024**2,
    'archive': 128 * 1024**2,
    'member': 256 * 1024**2,
    'members': 400000,
    'notice': 4 * 1024**2,
    'statusOutput': 1024**2,
}
LIBRARY_DIRECTORIES = ('/lib/x86_64-linux-gnu', '/usr/lib/x86_64-linux-gnu', '/lib64', '/lib', '/usr/lib')


class Refused(Exception):
    """A pinned identity, binding or consistency rule did not hold."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def identity(data):
    return {'bytes': len(data), 'sha256': sha256(data)}


# ---------------------------------------------------------------- deb822 data

def stanzas(text):
    """Split a deb822 document into raw stanzas without trailing newlines."""
    return [part.strip('\n') for part in re.split(r'\n\s*\n', text) if part.strip('\n')]


def fields(stanza):
    result, key = {}, None
    for line in stanza.split('\n'):
        if line.startswith((' ', '\t')):
            require(key is not None, 'Continuation line before any field')
            result[key] += '\n' + line
            continue
        match = re.match(r'^([A-Za-z0-9][A-Za-z0-9-]*):(.*)$', line)
        require(match is not None, 'Malformed deb822 field line')
        key = match.group(1)
        require(key not in result, 'Repeated deb822 field ' + key)
        result[key] = match.group(2).strip()
    return result


def stanza_sha256(stanza):
    """Hash convention of the existing packageRecordSha256 pins."""
    return sha256((stanza + '\n').encode('utf-8'))


def checksum_rows(value):
    rows = {}
    for line in value.split('\n'):
        if not line.strip():
            continue
        digest, size, name = line.split()
        require(re.fullmatch(r'[0-9a-f]{64}', digest) is not None, 'Malformed SHA-256 row')
        require(name not in rows and '/' not in name, 'Repeated or nested checksum row')
        rows[name] = {'bytes': int(size), 'sha256': digest}
    return rows


def source_name(value):
    """``Source: gcc-12`` or ``Source: gcc-12 (12.2.0-14+deb12u1)``."""
    match = re.fullmatch(r'(\S+)(?: \((\S+)\))?', value)
    require(match is not None, 'Malformed Source field')
    return match.group(1), match.group(2)


# ----------------------------------------------------------- signed release

def parse_release(clear_text, expected_date=None):
    """Authenticated InRelease cleartext -> codename and SHA-256 bindings."""
    head = stanzas(clear_text)
    require(len(head) == 1, 'InRelease cleartext is not one stanza')
    data = fields(head[0])
    require(data.get('Origin') == 'Debian' and data.get('Label') == 'Debian', 'InRelease origin is not Debian')
    require(data.get('Codename') == CODENAME, 'InRelease codename is not bookworm')
    require(data.get('Suite') in ('stable', 'oldstable'), 'InRelease suite is not the bookworm release suite')
    if expected_date is not None:
        require(data.get('Date') == expected_date, 'InRelease date differs from its pin')
    rows = {}
    for line in data.get('SHA256', '').split('\n'):
        if not line.strip():
            continue
        digest, size, name = line.split()
        require(name not in rows, 'Repeated InRelease SHA256 row')
        rows[name] = {'bytes': int(size), 'sha256': digest}
    return {'origin': data['Origin'], 'label': data['Label'], 'suite': data['Suite'], 'codename': data['Codename'],
            'version': data.get('Version'), 'date': data['Date'], 'sha256Rows': rows}


def index_binding(release, path, compressed, canonical):
    """Both the .xz body and its decompressed payload are bound in one InRelease."""
    rows = release['sha256Rows']
    require(rows.get(path + '.xz') == compressed, path + '.xz is not bound by the signed InRelease')
    require(rows.get(path) == canonical, path + ' is not bound by the signed InRelease')
    return {
        'path': path,
        'compressed': dict(compressed, path=path + '.xz'),
        'canonical': dict(canonical, path=path),
        'inReleaseLines': [line_for(rows[path]['sha256'], rows[path]['bytes'], path),
                           line_for(rows[path + '.xz']['sha256'], rows[path + '.xz']['bytes'], path + '.xz')],
        'boundInInRelease': True,
    }


def index_relative(path, digest):
    return 'dists/bookworm/' + path.rsplit('/', 1)[0] + '/by-hash/SHA256/' + digest


def index_url(path, digest):
    return ARCHIVE_ROOT + index_relative(path, digest)


def archive_urls(relative):
    """Where a file of the pinned release may be fetched from, in order: the archive, then its snapshot."""
    require(relative and not relative.startswith('/') and '..' not in relative.split('/'), 'Unsafe archive path ' + relative)
    return (ARCHIVE_ROOT + relative, SNAPSHOT_ARCHIVE_ROOT + relative)


def line_for(digest, size, name):
    return '%s %d %s' % (digest, size, name)


def parse_gpgv_status(status, returncode):
    """VALIDSIG lines -> {signing: primary}; anything but exit 0 refuses."""
    require(returncode == 0, 'gpgv refused the InRelease signature')
    found = {}
    for line in status.splitlines():
        parts = line.split()
        if parts[:2] == ['[GNUPG:]', 'BADSIG'] or parts[:2] == ['[GNUPG:]', 'ERRSIG']:
            raise Refused('gpgv reported a bad or unverifiable signature')
        if parts[:2] == ['[GNUPG:]', 'VALIDSIG']:
            require(len(parts) >= 12, 'Malformed VALIDSIG line')
            require(parts[2] not in found, 'Repeated signing fingerprint')
            found[parts[2]] = parts[11]
    return found


def assert_signatures(found):
    require(found == EXPECTED_SIGNATURES, 'InRelease signing or primary fingerprints differ from the expected set')
    return [{'signingFingerprint': key, 'primaryFingerprint': found[key]} for key in sorted(found)]


def assert_mutation_control(changed_exit_code, changed_status, restored_exit_code):
    """The changed copy must be refused by gpgv for a bad signature, not by a failed container."""
    require(changed_exit_code != 0, 'Changed InRelease (Origin: Xebian) was accepted')
    bad = any(line.split()[:2] == ['[GNUPG:]', 'BADSIG'] for line in changed_status.splitlines())
    require(changed_exit_code == 1 and bad, 'Changed InRelease was not refused by gpgv for a bad signature')
    require(restored_exit_code == 0, 'Unchanged InRelease was not accepted again after the control')
    return {'mutation': 'Origin: Debian -> Origin: Xebian', 'changedExitCode': changed_exit_code, 'changedBadSignatureReported': True,
            'restoredExitCode': restored_exit_code}


def assert_archive_keyring(raw):
    actual = identity(raw)
    require(actual['sha256'] != DEVELOPER_KEYRING_SHA256, 'Developer keyring is not the archive keyring')
    require(actual == {'bytes': ARCHIVE_KEYRING['bytes'], 'sha256': ARCHIVE_KEYRING['sha256']}, 'Archive keyring identity differs from the image pin')
    return actual


def openpgp_keys(raw):
    """Primary keys, subkeys and user IDs of a binary keyring, parsed as data."""
    keys, position = [], 0
    while position < len(raw):
        tag_byte = raw[position]
        require(tag_byte & 0x80, 'Malformed OpenPGP packet')
        if tag_byte & 0x40:
            tag, position = tag_byte & 0x3F, position + 1
            first = raw[position]
            if first < 192:
                length, position = first, position + 1
            elif first < 224:
                length, position = ((first - 192) << 8) + raw[position + 1] + 192, position + 2
            elif first == 255:
                length, position = struct.unpack('>I', raw[position + 1:position + 5])[0], position + 5
            else:
                raise Refused('Partial OpenPGP packet lengths are not expected in a keyring')
        else:
            tag, kind, position = (tag_byte >> 2) & 0x0F, tag_byte & 3, position + 1
            size = {0: 1, 1: 2, 2: 4}.get(kind)
            require(size is not None, 'Indeterminate OpenPGP packet length')
            length = int.from_bytes(raw[position:position + size], 'big')
            position += size
        body = raw[position:position + length]
        require(len(body) == length, 'Truncated OpenPGP packet')
        position += length
        if tag in (6, 14):
            require(body[0] == 4, 'Only version 4 keys are expected')
            fingerprint = hashlib.sha1(b'\x99' + struct.pack('>H', len(body)) + body).hexdigest().upper()
            if tag == 6:
                keys.append({'primaryFingerprint': fingerprint, 'userIds': [], 'subkeyFingerprints': []})
            else:
                require(keys, 'Subkey before primary key')
                keys[-1]['subkeyFingerprints'].append(fingerprint)
        elif tag == 13:
            require(keys, 'User ID before primary key')
            keys[-1]['userIds'].append(body.decode('utf-8', 'replace'))
    return keys


def assert_keyring_relations(keys, signatures):
    by_primary = {row['primaryFingerprint']: row for row in keys}
    for row in signatures:
        key = by_primary.get(row['primaryFingerprint'])
        require(key is not None, 'Primary key is not in the archive keyring')
        require(row['signingFingerprint'] == row['primaryFingerprint'] or row['signingFingerprint'] in key['subkeyFingerprints'],
                'Signing key is not a subkey of its primary in the archive keyring')
    return [dict(by_primary[row['primaryFingerprint']]) for row in signatures]


# --------------------------------------------------------- archive formats

def bounded_decompress(raw, opener, limit):
    with opener(io.BytesIO(raw)) as handle:
        data = handle.read(limit + 1)
    require(len(data) <= limit, 'Expanded data exceeds its limit')
    return data


def ar_members(raw):
    require(raw.startswith(b'!<arch>\n'), 'Not an ar archive')
    position, members = 8, {}
    while position < len(raw):
        header = raw[position:position + 60]
        require(len(header) == 60 and header[-2:] == b'`\n', 'Malformed ar header')
        name = header[:16].decode('ascii').strip().rstrip('/')
        size = int(header[48:58].decode('ascii').strip())
        position += 60
        require(name and name not in members and '/' not in name and 0 <= size <= len(raw) - position, 'Malformed ar member')
        members[name] = raw[position:position + size]
        position += size + (size % 2)
    return members


def tar_members(raw, compression, keep=None, limit=None):
    """Tar archive -> {path: row}; regular bodies kept only when ``keep(path)``."""
    limit = limit or LIMITS['member']
    rows, count = {}, 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:' + compression) as archive:
        for member in archive:
            count += 1
            require(count <= LIMITS['members'], 'Too many tar members')
            path = normalize(member.name)
            if path is None:
                continue
            if member.isdir():
                rows[path] = {'type': 'directory'}
            elif member.issym():
                rows[path] = {'type': 'symlink', 'linkname': member.linkname}
            elif member.islnk():
                target = rows.get(normalize(member.linkname))
                require(target is not None and target['type'] == 'file', 'Hard link to a missing member')
                rows[path] = dict(target)
            elif member.isfile():
                require(member.size <= limit, 'Tar member exceeds its limit')
                handle = archive.extractfile(member)
                body = handle.read(member.size + 1)
                require(len(body) == member.size, 'Truncated tar member')
                row = {'type': 'file', 'bytes': member.size, 'sha256': sha256(body), 'mode': member.mode & 0o7777}
                if keep is not None and keep(path):
                    row['body'] = body
                rows[path] = row
            else:
                rows[path] = {'type': 'other'}
    return rows


def normalize(name):
    while name.startswith('./'):
        name = name[2:]
    name = name.rstrip('/')
    if name in ('', '.'):
        return None
    parts = PurePosixPath(name).parts
    require(not PurePosixPath(name).is_absolute() and '..' not in parts, 'Unsafe archive path')
    return '/' + '/'.join(parts)


def read_deb(raw, keep=None):
    members = ar_members(raw)
    require(members.get('debian-binary') == b'2.0\n', 'Unexpected .deb format version')
    control_name = [name for name in members if name.startswith('control.tar')]
    data_name = [name for name in members if name.startswith('data.tar')]
    require(len(control_name) == 1 and len(data_name) == 1, 'A .deb needs one control and one data tar')
    compression = {'.xz': 'xz', '.gz': 'gz'}
    control = tar_members(members[control_name[0]], compression[control_name[0][len('control.tar'):]], keep=lambda path: path == '/control')
    data = tar_members(members[data_name[0]], compression[data_name[0][len('data.tar'):]], keep=keep)
    require('/control' in control and 'body' in control['/control'], 'A .deb without a control file')
    return fields(control['/control']['body'].decode('utf-8').strip('\n')), data


# ------------------------------------------------------ signed stanza checks

def select_stanza(index_text, package, version, architecture=None, kind='Package'):
    found = []
    for stanza in stanzas(index_text):
        data = fields(stanza)
        if data.get(kind) == package and data.get('Version') == version and (architecture is None or data.get('Architecture') == architecture):
            found.append(stanza)
    require(len(found) == 1, 'Expected exactly one signed stanza for %s %s' % (package, version))
    return found[0]


def verify_binary_against_stanza(stanza, raw, package, version, architecture):
    """A .deb is attested only when its bytes and control match its signed stanza."""
    data = fields(stanza)
    require(data.get('Package') == package, 'Signed stanza names a different package')
    require(data.get('Version') == version, 'Signed stanza names a different version')
    require(data.get('Architecture') == architecture, 'Signed stanza names a different architecture')
    source, _ = source_name(data.get('Source', package))
    if source == SOURCE_PACKAGE:
        require(version == SOURCE_VERSION, 'gcc-12 binary is not version ' + SOURCE_VERSION)
    require(re.fullmatch(r'pool/main/[^/]+/[^/]+/[^/]+\.deb', data.get('Filename', '')) is not None, 'Signed stanza Filename is not a main pool path')
    require(int(data['Size']) == len(raw), 'Archive size differs from its signed stanza')
    require(data['SHA256'] == sha256(raw), 'Archive SHA-256 differs from its signed stanza')
    control, members = read_deb(raw)
    for key in ('Package', 'Version', 'Architecture'):
        require(control.get(key) == data[key], 'Archive control %s differs from its signed stanza' % key)
    return data, members


def source_files(stanza):
    data = fields(stanza)
    require(data.get('Package') == SOURCE_PACKAGE and data.get('Version') == SOURCE_VERSION, 'Sources stanza is not gcc-12 ' + SOURCE_VERSION)
    require(data.get('Directory') == 'pool/main/g/gcc-12', 'Unexpected source directory')
    rows = checksum_rows(data['Checksums-Sha256'])
    return data, rows


def dsc_rows(raw):
    """Checksums of an archive-authenticated .dsc; its own developer signature is not relied on."""
    text = raw.decode('utf-8')
    match = re.search(r'-----BEGIN PGP SIGNED MESSAGE-----\n(?:Hash: [^\n]+\n)*\n(.*?)\n-----BEGIN PGP SIGNATURE-----', text, re.S)
    require(match is not None, 'Descriptor is not a cleartext-signed document')
    data = fields(match.group(1).strip('\n'))
    require(data.get('Source') == SOURCE_PACKAGE and data.get('Version') == SOURCE_VERSION, 'Descriptor names a different source or version')
    return checksum_rows(data['Checksums-Sha256'])


def authenticate_source_archive(name, raw, rows):
    """Tarball bytes are returned only after they match the authenticated .dsc."""
    require(name in rows, name + ' is not listed by the authenticated descriptor')
    require(identity(raw) == rows[name], name + ' differs from the authenticated descriptor')
    return raw


# ------------------------------------------------------------ image as data

class ImageView(object):
    """Merged filesystem of exported image layers, read as data."""

    def __init__(self):
        self.entries = {}

    def apply_layer(self, layer_index, source, keep):
        """``source`` is a spooled layer tar path, or tar bytes for synthetic layers.

        Whiteouts and opaque markers hide only entries of lower layers (OCI
        image spec), wherever they sit in the layer tar: every one of them is
        applied before any entry of this layer is added.
        """
        opened = tarfile.open(fileobj=io.BytesIO(source), mode='r:') if isinstance(source, bytes) else tarfile.open(source, mode='r:')
        with opened as archive:
            additions = []
            for member in archive:
                path = normalize(member.name)
                if path is None:
                    continue
                parent, base = posix_split(path)
                if base == '.wh..wh..opq':
                    self._remove_below(parent, layer_index)
                elif base.startswith('.wh.'):
                    self._remove(posix_join(parent, base[4:]), layer_index)
                else:
                    additions.append((path, member))
            for path, member in additions:
                previous = self.entries.get(path)
                if previous is not None and previous['type'] == 'directory' and not member.isdir():
                    self._remove_below(path, layer_index)
                if member.isdir():
                    row = {'type': 'directory'}
                elif member.issym():
                    row = {'type': 'symlink', 'linkname': member.linkname}
                elif member.islnk():
                    target = self.entries.get(normalize(member.linkname))
                    require(target is not None and target['type'] == 'file', 'Image hard link to a missing file')
                    row = dict(target)
                elif member.isfile():
                    handle = archive.extractfile(member)
                    digest, size, kept = hashlib.sha256(), 0, [] if keep(path) else None
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        digest.update(chunk)
                        if kept is not None:
                            kept.append(chunk)
                    require(size == member.size, 'Truncated image layer member')
                    row = {'type': 'file', 'bytes': size, 'sha256': digest.hexdigest(), 'mode': member.mode & 0o7777}
                    if kept is not None:
                        row['body'] = b''.join(kept)
                else:
                    row = {'type': 'other'}
                row['layer'] = layer_index
                self.entries[path] = row

    def _remove(self, path, layer_index):
        self.entries.pop(path, None)
        self._remove_below(path, layer_index)

    def _remove_below(self, path, layer_index):
        prefix = path.rstrip('/') + '/'
        for key in [key for key, row in self.entries.items() if key.startswith(prefix) and row['layer'] < layer_index]:
            del self.entries[key]

    def resolve(self, path, follow_final=True):
        """Physical path plus every symlink hop, without consulting a host filesystem."""
        hops, parts, current, budget = [], [part for part in path.split('/') if part], '', 40
        while parts:
            part = parts.pop(0)
            candidate = current + '/' + part
            row = self.entries.get(candidate)
            if row is not None and row['type'] == 'symlink' and (parts or follow_final):
                budget -= 1
                require(budget >= 0, 'Symlink loop in image')
                hops.append({'path': candidate, 'linkname': row['linkname']})
                target = row['linkname']
                base = '' if target.startswith('/') else current
                parts = [part for part in target.split('/') if part] + parts
                current = base
                if target.startswith('/'):
                    current = ''
                continue
            if part == '..':
                current = current.rsplit('/', 1)[0]
                continue
            if part == '.':
                continue
            current = candidate
        return current or '/', hops

    def resolve_parent(self, path):
        parent, base = posix_split(path)
        physical, _ = self.resolve(parent)
        return posix_join(physical, base)


def posix_split(path):
    parent, _, base = path.rpartition('/')
    return parent or '/', base


def posix_join(parent, base):
    return parent.rstrip('/') + '/' + base


def stream_identity_of(handle, sink=None):
    digest, size = hashlib.sha256(), 0
    while True:
        chunk = handle.read(4 * 1024 * 1024)
        if not chunk:
            return {'bytes': size, 'sha256': digest.hexdigest()}
        size += len(chunk)
        digest.update(chunk)
        if sink is not None:
            sink.write(chunk)


def verify_image_export(open_blob, open_stream, index_raw, spool):
    """OCI export -> verified layer tars spooled in order, checking every digest without holding layers in memory."""
    index = json.loads(index_raw)
    digests = [row['digest'] for row in index['manifests']]
    require(digests == ['sha256:' + IMAGE_MANIFEST_SHA256], 'Image export is not the pinned manifest')
    manifest_raw = open_blob(IMAGE_MANIFEST_SHA256)
    require(sha256(manifest_raw) == IMAGE_MANIFEST_SHA256, 'Image manifest bytes differ from the pinned digest')
    manifest = json.loads(manifest_raw)
    require(manifest['config']['digest'] == 'sha256:' + IMAGE_CONFIG_SHA256, 'Image config digest differs')
    config_raw = open_blob(IMAGE_CONFIG_SHA256)
    require(sha256(config_raw) == IMAGE_CONFIG_SHA256, 'Image config bytes differ from the pinned digest')
    config = json.loads(config_raw)
    require(config['architecture'] == 'amd64' and config['os'] == 'linux', 'Image is not linux/amd64')
    diff_ids = config['rootfs']['diff_ids']
    require(len(diff_ids) == len(manifest['layers']), 'Image layer count differs from its config')
    layers = []
    for index, (row, diff_id) in enumerate(zip(manifest['layers'], diff_ids)):
        digest = row['digest'].split(':', 1)[1]
        require(row['mediaType'].endswith('tar.gzip'), 'Unexpected image layer media type')
        require(stream_identity_of(open_stream(digest)) == {'bytes': row['size'], 'sha256': digest}, 'Image layer blob differs from the manifest')
        target = Path(spool) / ('layer-%d.tar' % index)
        with open(target, 'xb') as sink:
            expanded = stream_identity_of(gzip.GzipFile(fileobj=open_stream(digest), mode='rb'), sink)
        require('sha256:' + expanded['sha256'] == diff_id, 'Image layer diff ID differs from the config')
        layers.append({'digest': row['digest'], 'bytes': row['size'], 'diffId': diff_id, 'path': str(target)})
    return {'manifestSha256': IMAGE_MANIFEST_SHA256, 'configSha256': IMAGE_CONFIG_SHA256}, layers


def dpkg_installed(status_text):
    """Installed packages from /var/lib/dpkg/status, parsed as data."""
    result = {}
    for stanza in stanzas(status_text):
        data = fields(stanza)
        if data.get('Status') != 'install ok installed':
            continue
        source, source_version = source_name(data.get('Source', data['Package']))
        key = (data['Package'], data['Architecture'])
        require(key not in result, 'Package installed twice')
        result[key] = {'package': data['Package'], 'architecture': data['Architecture'], 'version': data['Version'],
                       'source': source, 'sourceVersion': source_version or data['Version'], 'multiArch': data.get('Multi-Arch')}
    return result


def list_file_name(row):
    if row['multiArch'] == 'same':
        return '/var/lib/dpkg/info/%s:%s.list' % (row['package'], row['architecture'])
    return '/var/lib/dpkg/info/%s.list' % row['package']


def owners_by_physical_path(view, installed, lists):
    """Physical path -> owning (package, architecture) from dpkg lists."""
    owners = {}
    for key, row in installed.items():
        for path in lists[key]:
            if path == '/.':
                continue
            physical = view.resolve_parent(path)
            entry = view.entries.get(physical)
            # A listed directory, including a merged-usr alias such as /lib, is shared, not owned.
            target = view.entries.get(view.resolve(path)[0])
            if (entry is not None and entry['type'] == 'directory') or (target is not None and target['type'] == 'directory'):
                continue
            owners.setdefault(physical, []).append({'package': row['package'], 'architecture': row['architecture'], 'listedPath': path})
    return owners


def reconcile_installed(view, listed_paths, members, excluded):
    """Every archive file or link is listed and compared; every listed non-directory is an archive member."""
    listed = set(path for path in listed_paths if path != '/.')
    archive = set(path for path, row in members.items() if row['type'] in ('file', 'symlink'))
    require(not archive - listed, 'Archive members missing from the dpkg list: ' + ', '.join(sorted(archive - listed)[:5]))
    for path in sorted(listed - archive):
        require(path in members and members[path]['type'] == 'directory', 'Listed path is not a member of its authenticated archive: ' + path)
    return [compare_installed_file(view, path, members, excluded) for path in sorted(archive)]


def dpkg_path_filter(config_texts):
    """path-exclude/path-include rules from dpkg.cfg.d, parsed as data; the last match wins."""
    rules = []
    for text in config_texts:
        for line in text.split('\n'):
            match = re.match(r'^(path-exclude|path-include)\s+(\S+)\s*$', line)
            if match:
                rules.append((match.group(1) == 'path-exclude', match.group(2)))

    def excluded(path):
        result = False
        for exclude, pattern in rules:
            if fnmatch.fnmatchcase(path, pattern):
                result = exclude
        return result
    return excluded, [{'rule': 'path-exclude' if exclude else 'path-include', 'pattern': pattern} for exclude, pattern in rules]


def compare_installed_file(view, listed_path, deb_members, excluded=None):
    """One package file in the image against its member in the authenticated .deb."""
    physical = view.resolve_parent(listed_path)
    image_row = view.entries.get(physical)
    member = deb_members.get(listed_path)
    require(member is not None, 'Installed path %s is not a member of its authenticated archive' % listed_path)
    if image_row is None and excluded is not None and excluded(listed_path):
        return {'path': listed_path, 'type': member['type'], 'absentByDpkgPathExclude': True}
    require(image_row is not None, 'Installed path %s is absent from the image' % listed_path)
    if member['type'] == 'symlink':
        require(image_row['type'] == 'symlink' and image_row['linkname'] == member['linkname'],
                'Image symlink %s differs from its authenticated archive member' % listed_path)
        return {'path': listed_path, 'physicalPath': physical, 'type': 'symlink', 'linkname': member['linkname'], 'targetMatches': True}
    require(member['type'] == 'file', 'Unexpected archive member type for ' + listed_path)
    require(image_row['type'] == 'file', 'Image path %s is not a regular file' % listed_path)
    require(image_row['bytes'] == member['bytes'] and image_row['sha256'] == member['sha256'],
            'Image file %s differs from its authenticated archive member' % listed_path)
    return {'path': listed_path, 'physicalPath': physical, 'type': 'file', 'bytes': member['bytes'], 'imageSha256': image_row['sha256'],
            'debMemberSha256': member['sha256'], 'byteIdentical': True}


def traced_transaction_file(view, listed_path, deb_members, observed):
    """A consumer-transaction member a trace observed in the consumer's container."""
    member = deb_members.get(listed_path)
    require(member is not None and member['type'] == 'file', 'Traced path %s is not a file member of its authenticated archive' % listed_path)
    digest = sorted(observed)[0] if len(observed) == 1 else None
    return {'path': listed_path, 'physicalPath': view.resolve_parent(listed_path), 'type': 'file', 'bytes': member['bytes'],
            'observedSha256': digest, 'debMemberSha256': member['sha256'], 'byteIdentical': digest == member['sha256'],
            'observedBy': 'consumer trace'}


# ---------------------------------------------------------------- ELF data

def elf_dynamic(raw):
    """PT_INTERP, DT_NEEDED, DT_RUNPATH/DT_RPATH of an ELF64 little-endian file."""
    require(raw[:4] == b'\x7fELF' and raw[4] == 2 and raw[5] == 1, 'Not an ELF64 little-endian file')
    phoff, = struct.unpack_from('<Q', raw, 0x20)
    phentsize, phnum = struct.unpack_from('<HH', raw, 0x36)
    loads, dynamic, interp = [], None, None
    for index in range(phnum):
        kind, _, offset, vaddr, _, filesz, _, _ = struct.unpack_from('<IIQQQQQQ', raw, phoff + index * phentsize)
        if kind == 1:
            loads.append((vaddr, offset, filesz))
        elif kind == 2:
            dynamic = (offset, filesz)
        elif kind == 3:
            interp = raw[offset:offset + filesz].rstrip(b'\0').decode('ascii')
    if dynamic is None:
        return {'interpreter': interp, 'needed': [], 'runpath': []}
    entries, strtab = [], None
    for position in range(dynamic[0], dynamic[0] + dynamic[1], 16):
        tag, value = struct.unpack_from('<qQ', raw, position)
        if tag == 0:
            break
        entries.append((tag, value))
        if tag == 5:
            strtab = value
    require(strtab is not None, 'Dynamic section without a string table')
    base = None
    for vaddr, offset, filesz in loads:
        if vaddr <= strtab < vaddr + filesz:
            base = offset + strtab - vaddr
    require(base is not None, 'String table outside loadable segments')

    def string(offset):
        end = raw.index(b'\0', base + offset)
        return raw[base + offset:end].decode('ascii')
    return {'interpreter': interp, 'needed': [string(v) for t, v in entries if t == 1],
            'runpath': [string(v) for t, v in entries if t in (15, 29)]}


# ------------------------------------------------------ consumer inventory

# Each consumer is a retained record that pins the image and runs its
# compiler. ``entryPoints`` are only those the recipe or a retained record
# names; everything else a consumer read or linked is listed as unresolved.
CONSUMERS = [
    {
        'id': 'node-22.16.0-original-build',
        'records': ['scripts/producer-qualification/node-original.v1.json'],
        'filesystem': 'pinned image only; the recipe installs no packages',
        'runRetained': False,
        'basis': 'the recipe builds with the default gcc and g++ lookups (compilerDefaultLookups, CC and CXX unset); the run is not retained, so only the drivers the recipe invokes count as executed. The profile tools[] pins of cc1, cc1plus, collect2, as and ld are a hash inventory, not an observed execution, and stay candidates',
        'entryPoints': ['/usr/bin/gcc', '/usr/bin/g++'],
        'candidateEntryPoints': ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1', '/usr/lib/gcc/x86_64-linux-gnu/12/cc1plus',
                                 '/usr/lib/gcc/x86_64-linux-gnu/12/collect2', '/usr/bin/as', '/usr/bin/ld'],
        'profilePins': 'scripts/producer-qualification/node-original.v1.json#tools',
        'unresolved': [
            ('headers-read', 'No retained record lists the GCC headers read (no depfile, -H or file-access log); the Node run itself is not retained in the repository.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected (crtbegin/crtend, libgcc, libgcc_s, libstdc++).'),
            ('driver-subprograms', 'Which programs and plugins the drivers ran (cc1, cc1plus, collect2, as, ld, lto-wrapper, liblto_plugin.so) is not observed; the profile only hashes some of them.'),
        ],
    },
    {
        'id': 'go-c-root-bootstrap',
        'records': ['scripts/producer-qualification/go-bootstrap.v1.json',
                    'docs/measurements/artifact-identities-2026-10-21/provider-c-root-sdk-and-generator-replays.json'],
        'filesystem': 'pinned image only; the recipe installs no packages',
        'runRetained': True,
        'basis': 'stage supported-c-bootstrap sets CC=gcc for make.bash, which invokes the driver; the worker imageTools list of cc1, collect2, as and ld is an inventory, not an observed execution, and stays a candidate',
        'entryPoints': ['/usr/bin/gcc'],
        'candidateEntryPoints': ['/usr/lib/gcc/x86_64-linux-gnu/12/cc1', '/usr/lib/gcc/x86_64-linux-gnu/12/collect2', '/usr/bin/as', '/usr/bin/ld'],
        'unresolved': [
            ('headers-read', 'No retained record lists the GCC headers read; stage logs are retained only as hashes.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected.'),
            ('driver-subprograms', 'Which programs the driver ran (cc1, collect2, as, ld, lto-wrapper, liblto_plugin.so) is not observed; the worker only inventories some of them.'),
        ],
    },
    {
        'id': 'binutils-2.40-2-debian-build',
        'records': ['scripts/producer-qualification/binutils.v1.json', 'docs/measurements/binutils-original-producer-2026-11-16.json'],
        'filesystem': 'pinned image plus the binutils build-dep transaction (no native gcc-12 12.2.0-14+deb12u1 packages in it)',
        'runRetained': True,
        'basis': 'dpkg-buildpackage; debian/rules and upstream configure choose the compiler, and the recipe names none',
        'entryPoints': [],
        'unresolved': [
            ('executed-compiler', 'The recipe names no compiler; which driver debian/rules and configure selected is not in any retained record (the build log is retained only as a hash).'),
            ('headers-read', 'No retained record lists the GCC headers read.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected.'),
            ('transaction-file-set', 'The installed build-package list is retained only as a hash, so the consumer filesystem cannot be reconstructed file by file here.'),
        ],
    },
    {
        'id': 'glibc-2.36-9+deb12u14-debian-build',
        'records': ['scripts/producer-qualification/c-producer-profiles.v1.json#profiles.glibc'],
        'filesystem': 'pinned image plus the glibc build-dep transaction, which installs 22 gcc-12 12.2.0-14+deb12u1 multilib packages',
        'runRetained': False,
        'basis': 'dpkg-buildpackage; debian/rules chooses the compiler and multilib flags, and the recipe names none',
        'entryPoints': [],
        'transactionPackages': list(GLIBC_TRANSACTION_GCC12),
        'unresolved': [
            ('executed-compiler', 'The recipe names no compiler and no run of this profile is retained.'),
            ('headers-read', 'No retained record lists the GCC headers read.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected, including any from the 22 multilib packages.'),
        ],
    },
    {
        'id': 'glibc-2.36-9+deb12u13-debian-build',
        'records': ['scripts/producer-qualification/c-producer-profiles.v1.json#profiles.glibc-u13', 'docs/measurements/glibc-u13-original-producer-2026-11-17.json'],
        'filesystem': 'pinned image plus the glibc build-dep transaction, which installs 22 gcc-12 12.2.0-14+deb12u1 multilib packages',
        'runRetained': True,
        'basis': 'dpkg-buildpackage; debian/rules chooses the compiler and multilib flags, and the recipe names none',
        'entryPoints': [],
        'transactionPackages': list(GLIBC_TRANSACTION_GCC12),
        'unresolved': [
            ('executed-compiler', 'The recipe names no compiler; the build log is retained only as a hash.'),
            ('headers-read', 'No retained record lists the GCC headers read.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected, including any from the 22 multilib packages.'),
            ('transaction-file-set', 'The installed build-package manifest is retained only as a hash (originalManifestSha256).'),
        ],
    },
    {
        'id': 'ocaml-fiat-follow-up',
        'records': ['docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json'],
        'filesystem': 'pinned image plus source-built trees under /work; no packages installed',
        'runRetained': True,
        'basis': 'the supporting-library preflight runs gcc --version; OCaml, GMP and the libraries are configured with the image default compiler',
        'entryPoints': ['/usr/bin/gcc'],
        'sourceBuiltInputs': [
            {'path': '/work/install/bin/ocamlc', 'producerRecord': 'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json#ocamlCompilerSourceBuildFollowUp'},
            {'path': '/work/install/bin/ocamlopt', 'producerRecord': 'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json#ocamlCompilerSourceBuildFollowUp'},
            {'path': '/work/gmp-install/lib', 'producerRecord': 'docs/measurements/artifact-identities-2026-10-21/provider-fiat-wrapper-source-rebuilds.json#supportingOcamlLibrarySourceBuildFollowUp'},
        ],
        'unresolved': [
            ('compile-and-link-tools', 'Which compiler programs configure and make ran beyond the gcc --version preflight is not recorded; phase logs are retained only as hashes.'),
            ('headers-read', 'No retained record lists the GCC headers read.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected.'),
        ],
    },
    {
        'id': 'web-tree-sitter-host-cargo-xtask',
        'records': ['scripts/producer-qualification/web-runtime-acquisition.v1.json', 'docs/measurements/web-runtime-original-builds-2026-11-16.json'],
        'filesystem': 'pinned image plus a COPY overlay confined to /usr/local (web-runtime-prepare.py)',
        'runRetained': True,
        'basis': 'the A04 selection rule states that the host cargo xtask build links a native executable with the image cc; no retained record observed the linker, so /usr/bin/cc is a candidate only',
        'entryPoints': [],
        'candidateEntryPoints': ['/usr/bin/cc'],
        'unresolved': [
            ('linker-selection', 'No retained record names the linker or C compiler cargo used, or whether build scripts invoked the cc crate.'),
            ('overlay-contents', 'The /usr/local overlay is retained only as a copy-manifest hash, so absence of a shadowing /usr/local/bin/cc is not established from retained data.'),
            ('headers-read', 'No retained record lists the GCC headers read.'),
            ('linked-objects', 'No retained record lists the startup objects and libraries the linker selected.'),
        ],
    },
]


# ----------------------------------------------------------- record checks

# Consumer inputs a complete trace of the consumer's own original run resolves.
# The installed transaction manifest is not among them: a trace sees opened
# files, not every installed one.
TRACE_RESOLVES = ('headers-read', 'linked-objects', 'driver-subprograms', 'executed-compiler',
                  'compile-and-link-tools', 'linker-selection')
# The carrier that runs each consumer's original recipe under the observer.
TRACE_CARRIERS = {
    'glibc-2.36-9+deb12u14-debian-build': {'workflowFile': '.github/workflows/consumer-trace-glibc-u14.yml', 'job': 'glibc-u14-consumer-trace',
                                           'workflowName': 'u14 GLIBC consumer exec and open trace',
                                           'nativeStep': 'Observe the original four-hour GLIBC profile and physical outputs'},
    'go-c-root-bootstrap': {'workflowFile': '.github/workflows/consumer-trace-go-bootstrap.yml', 'job': 'go-bootstrap-consumer-trace',
                            'workflowName': 'Go C-root consumer exec and open trace',
                            'nativeStep': 'Observe the closed original source chain within its startup window'},
    'glibc-2.36-9+deb12u13-debian-build': {'workflowFile': '.github/workflows/consumer-trace-glibc-u13.yml', 'job': 'glibc-u13-consumer-trace',
                                           'workflowName': 'u13 GLIBC consumer exec and open trace',
                                           'nativeStep': 'Observe the original four-hour GLIBC profile and physical outputs'},
}
# sha256 of each package's member-file listing (member_listing_sha256), derived
# from the authenticated archives by `verify --print-member-listings`. Traced
# opens are mapped through these listings, so a record cannot drop a member.
MEMBER_LISTING_SHA256 = {
    'cpp-12': '05a1aa30a909da498677e6f115a7ad74c0bfb996d293f59ee1a87589c1915c69',
    'g++-12': '790a7cbe586ba109e5128c1afec78a47ed79b48258f806661396c9adba4d96ef',
    'g++-12-multilib': '4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945',
    'gcc-12': '3fed91455c4c0032ed859356b5702c74110243b21f1c39a7471ba62b4f811c5e',
    'gcc-12-base': '95ba1936f1491b8f3a410eccee5650341b77c0df12f5f757639f09ffba62919d',
    'gcc-12-multilib': '4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945',
    'lib32asan8': '6f886484851c2ec16161c6cde2e2bf1904d2684664cdfab31589c8e4c82f230f',
    'lib32atomic1': '627fb1fe550c308d931aaca718197e2d415fba677c779b80cb87c72b3d3e2189',
    'lib32gcc-12-dev': '2078d144b056da1a9570bddc009ae8411865fb405714c68f41e7d0da5b316f9a',
    'lib32gcc-s1': 'a1b88d421181a628af12159173429a588c72bb47ea71e5b5ac1611a099e20f4d',
    'lib32gomp1': '5b01aff1a42c8e34f456f7aad869e2ba9f955694102f11d02a720c507215a4ea',
    'lib32itm1': '3b89ede9cba450b8aa19b94af58b69e395bb2c68a9f550dc73e4f7dca8e4596b',
    'lib32quadmath0': '2cfa1f7aa450f721e6a3c020031d6db7155710af7dabd573e93a044aa41444fc',
    'lib32stdc++-12-dev': '9c58a1b6e4ae3c69c2c11382784c591caac0581dddd679300a7eb3d1a5d199d0',
    'lib32stdc++6': '0f9ac9b7f74b212ee5f7b383d975d3052fae5821a93a0ff5c8bede69a42bcf3d',
    'lib32ubsan1': '629b7705ece5373bc6930731bc5a8dc4b9d4360464e575f5d22cf4244084ba7d',
    'libasan8': '7959d07eb7828812786257cd5c745aa5bf9b155712578b7d2837e9527b0553ca',
    'libatomic1': '3fcf1bf2b499a95115dfee8ec28f399966c5ad82cff60cf95d5a26284f08a430',
    'libcc1-0': '2846dd0ebed53c9f9043f3bad73efe797c3b301cab2c23d053d3981d561e73e9',
    'libgcc-12-dev': 'ba1b22693a123330494e79cd2a34e11b8262b3720ee1f45ac7e6638e291b1728',
    'libgcc-s1': 'd90528d7c113b808bb86c1637998b0894cae9716058df3967e9c4546c8f5d964',
    'libgomp1': 'fc5ea8aa8c2c9c63dd0bd45b5cc01e7bc8691707e22539e13521137253d182ae',
    'libitm1': 'f575b42a889c1e5b987da185322caf6cb4c3eca6981aa2b15e44856d4a0615fb',
    'liblsan0': '87fd7f962c0574e0b3522c6be02491411e096a5c4c14a6e2460b65fac04ac6b9',
    'libquadmath0': '63da264165b79aab0f884b2dca8fd529221e4ff438ceb48a34470a8c35270d5c',
    'libstdc++-12-dev': '0d55e0912e4587006f5a84e5a4798710c52cee0183a764b700772623d436b333',
    'libstdc++6': '9e4789a73c5752b5f4689a6636b41b1ca93d9f4338bcfe203b5726c0c98bc0e6',
    'libtsan2': 'e3c5e51abc2a23bdb2607e2f0b1d286a50890990f0368cbfaf2039a2477ae6f6',
    'libubsan1': '4c4b06cdbb66a0c97fe50d76442be1a278e59cdbad8f83eab4d6a27cd7d31eb9',
    'libx32asan8': '5df177ed2f008bb880b4635e97c8c19008901ccc86339832d902adeeff0a943e',
    'libx32atomic1': '7a3b5b5e69ff7fb2ac5ea99104d7cbcea67ae82bc7814a163e9c8311555bc86b',
    'libx32gcc-12-dev': 'ddc483b2e3f6c2a7ff8cd26f9b04b6e6f38bbdb5d7bb4a112f5def3b1bf75f24',
    'libx32gcc-s1': '57100499754c11f6fe87955e25cbd9aa4ab7be1b49bb0db569c82d7c117c6959',
    'libx32gomp1': '285b9b99d0acb6e837aff3627135344dbe297be6193d8b5165e82ff3b7b0d50d',
    'libx32itm1': '9eb951780b449e049cf6b87cbb279f934e86458299dfb6cbc0f1f2e5c6c11961',
    'libx32quadmath0': '46916f2f65313f5e92ff32134a097b461b214d9cd0f0cebb40791391c20021a3',
    'libx32stdc++-12-dev': 'b7d1d583f1a3ad9597a4443a9ae410576d3f8f52235395146b1ef6586da2e5d9',
    'libx32stdc++6': '36aafefa048d4e788dee49e0131e885f3005453e69b024a17b4f866af34fc87e',
    'libx32ubsan1': 'b70179fb100fded96297e21f65b8e540ba77ebbb2df69927e328f684661a7642',
}


def member_listing_sha256(rows):
    return sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode('utf-8'))


# dpkg extracts a package file to PATH.dpkg-new and renames it into place; that
# write installs the member and is the only write a traced member may have.
DPKG = '/usr/bin/dpkg'
TRACE_OBSERVATION_PROFILE = 'consumer-trace-observation-v1'
PACKAGE_GAP_REASON = ('Installed in a consumer filesystem and authenticated here, but not every consumer whose filesystem holds it '
                      'has a trace showing whether it opened the package\'s files.')


def toolchain_programs(container, index):
    """GCC 12 programs and every program they executed, transitively, in one container.

    This follows the driver to as, and collect2 to ld, so the startup objects
    and libraries ld opened count as linker inputs."""
    programs = set(index)
    changed = True
    while changed:
        changed = False
        for entry in container['opened']:
            if entry['exec'] and entry['path'] not in programs and programs.intersection(entry['openers']):
                programs.add(entry['path'])
                changed = True
    return programs


def installs(write, path):
    """dpkg extracting PATH's own inode as PATH.dpkg-new: the one write a traced file may have."""
    return write['opener'] == DPKG and write['access'] == 'write' and write['path'] == path + '.dpkg-new'


def observed_identity(entries):
    """(bytes, sha256) when every observation of a path hashed the same bytes, else None."""
    seen = {(entry['content']['bytes'], entry['content']['sha256']) if 'sha256' in (entry.get('content') or {}) else None for entry in entries}
    return seen.pop() if len(seen) == 1 else None


def trace_consumption(observation, index, build_container=None):
    """gcc-12 member files a traced consumer run opened or executed, and the
    files of other packages the toolchain opened or executed.

    ``index`` maps a physical path in the consumer's filesystem to its package,
    listed path and authenticated member identity. An independently bound
    build container limits consideration to that container. Legacy observations
    cover all containers except calibration. A trace row is a permitted open,
    so this can only over-include."""
    control = observation['control']['container']
    written = {}
    for row in observation['writes']:
        written.setdefault((row['container'], row['file']['dev'], row['file']['ino']), []).append(row)
    files, executions, problems, children = {}, {}, [], {}
    for container in observation['summary']['containers']:
        if container['container'] == control or (build_container is not None and container['container'] != build_container):
            continue
        toolchain = toolchain_programs(container, index)
        for entry in container['opened']:
            content = entry.get('content') or {}
            writes = written.get((container['container'], entry['file']['dev'], entry['file']['ino']), [])
            if entry.get('openedForWriting') and not writes:
                problems.append({'path': entry['path'], 'reason': 'the summary marks this inode written but the observation lists no write'})
            hit = index.get(entry['path'])
            if hit is None:
                openers = sorted(opener for opener in entry['openers'] if opener in toolchain)
                if openers and content.get('unavailable') != 'traced path is not a regular file':
                    child = children.setdefault(entry['path'], {'path': entry['path'], 'exec': False, 'openers': set(), 'entries': []})
                    child['exec'] = child['exec'] or entry['exec']
                    child['openers'].update(openers)
                    child['entries'].append(entry)
                    # The trace hashes an inode when a program first opens it, so bytes read after
                    # a write are not hashed: a child written in the container has no established bytes.
                    child['written'] = child.get('written', False) or any(not installs(write, entry['path']) for write in writes)
                continue
            package, listed, member = hit
            row = files.setdefault(entry['path'], {'physicalPath': entry['path'], 'package': package, 'listedPath': listed,
                                                   'bytes': member['bytes'], 'sha256': member['sha256'], 'exec': False,
                                                   'openers': set(), 'entries': []})
            row['exec'] = row['exec'] or entry['exec']
            row['openers'].update(entry['openers'])
            row['entries'].append(entry)
            if (content.get('bytes'), content.get('sha256')) != (member['bytes'], member['sha256']):
                problems.append({'path': entry['path'], 'reason': ('traced bytes differ from the authenticated member' if 'sha256' in content
                                                                   else 'traced file was not hashed: %s' % content.get('unavailable'))})
            for write in writes:
                if not installs(write, entry['path']):
                    problems.append({'path': entry['path'], 'reason': 'the consumer opened this inode for writing other than by dpkg installing it'})
            if entry.get('pathTruncated'):
                problems.append({'path': entry['path'], 'reason': 'traced path may be truncated'})
        for entry in container['executed']:
            hit = index.get(entry['path'])
            if hit is not None:
                row = executions.setdefault(entry['path'], {'path': entry['path'], 'package': hit[0], 'invoked': set()})
                row['invoked'].update(entry['invoked'])
    traced = []
    for path, row in sorted(files.items()):
        identity_ = observed_identity(row.pop('entries'))
        row['observedSha256'] = identity_[1] if identity_ else None
        row['openers'] = sorted(row['openers'])
        traced.append(row)
    unique = []
    for problem in sorted(problems, key=lambda item: (item['path'], item['reason'])):
        if problem not in unique:
            unique.append(problem)
    child_files = []
    for path, row in sorted(children.items()):
        identity_ = None if row.pop('written', False) else observed_identity(row.pop('entries'))
        row.pop('entries', None)
        child_files.append(dict(row, openers=sorted(row['openers']), observedBytes=identity_ and identity_[0],
                                observedSha256=identity_ and identity_[1]))
    return traced, [dict(row, invoked=sorted(row['invoked'])) for _, row in sorted(executions.items())], unique, child_files


def consumer_index(packages, transaction):
    """Physical path -> (package, listed path, member) for one consumer's filesystem."""
    index = {}
    for row in packages:
        if row['installedInImage'] or row['package'] in transaction:
            for member in row['memberFiles']:
                require(member['path'] not in index, 'Two packages own the physical path ' + member['path'])
                index[member['path']] = (row['package'], member.get('listedPath', member['path']),
                                         {'bytes': member['bytes'], 'sha256': member['sha256']})
    return index


def git_object_id(kind, body):
    return hashlib.sha1(kind.encode('ascii') + b' %d\x00' % len(body) + body).hexdigest()


def tree_entry(body, name):
    """The mode and object ID a raw tree object lists for NAME."""
    found, position = [], 0
    while position < len(body):
        space = body.find(b' ', position)
        end = body.find(b'\x00', space + 1)
        require(space > position and end > space and end + 21 <= len(body), 'Malformed tree object')
        if body[space + 1:end] == name.encode('utf-8'):
            found.append((body[position:space].decode('ascii'), body[end + 1:end + 21].hex()))
        position = end + 21
    require(len(found) == 1, 'The tree lists no single entry named ' + name)
    return found[0]


def workflow_at_head(head, path, objects):
    """The bytes of PATH in commit HEAD, proven by the raw objects from that commit to the file's blob.

    consumer-trace.py bind reads these objects from the repository and records
    them. Each must hash to the ID its parent names, starting from HEAD itself, so
    no repository holding that commit is needed to check them."""
    require(type(head) is str and re.fullmatch(r'[0-9a-f]{40}', head) is not None, 'The run head is not a full commit ID')
    names = path.split('/')
    require(type(objects) is list and len(objects) == len(names) + 2, 'The workflow objects do not run from the commit to the file')
    kind, oid = 'commit', head
    for index, row in enumerate(objects):
        require(type(row) is dict and set(row) == {'type', 'oid', 'base64'} and (row['type'], row['oid']) == (kind, oid),
                'Workflow object %d is not the %s %s' % (index, kind, oid))
        body = base64.b64decode(row['base64'], validate=True)
        require(git_object_id(kind, body) == oid, 'Workflow object %d does not hash to %s' % (index, oid))
        if kind == 'commit':
            match = re.match(rb'tree ([0-9a-f]{40})\n', body)
            require(match is not None, 'The run head names no tree')
            kind, oid = 'tree', match.group(1).decode('ascii')
        elif kind == 'tree':
            last = index == len(names)
            mode, oid = tree_entry(body, names[index - 1])
            require(mode in ('100644', '100755') if last else mode == '40000',
                    '%s is not a %s at the run head' % (names[index - 1], 'regular file' if last else 'directory'))
            kind = 'blob' if last else 'tree'
        else:
            return body
    require(False, 'The workflow objects end before the file')


HISTORICAL_ATTESTATION_SHA256 = 'cc78ec81834f96aafdf5e314a637b671429a3f564a85aab82ad2223146250b78'
U14_CONSUMER = 'glibc-2.36-9+deb12u14-debian-build'
U14_WORKFLOW_SHA256 = '3dd6d9b74370fada8b791ab6085645ec8355ef67a5c32e01bbcb47b8c82b744d'  # original ea901cb1 capture
U14_PROVISIONED_WORKFLOW_SHA256 = '0fbb7efe7ad1f907fff518f095ed075101172c1a4b796c09b9077c0214b8c48c'
U14_OBSERVER_FILES = {
    'observer': ('scripts/producer-qualification/consumer-trace.py', (
        '228e80a3aa149ab475402246d4a36517c0670bcc02a2f75f08a5cf0f790897ba',  # ea901cb1 capture
        'd58e64b069c232c2629eff30bdf803de6279525bc8853dd6784984ba0aab3bbe',  # same capture with stricter offline summary
    )),
    'program': ('scripts/producer-qualification/consumer-trace.bt', ('d995ccf364a18e487ad65bd73ce402fb174611f51872cd783b3dc58bba6125f8',)),
}


def successful_u14_steps(run):
    phases = ('Calibrate the observer with a control container from the pinned image',
              TRACE_CARRIERS[U14_CONSUMER]['nativeStep'])
    if run['workflowFileSha256AtRun'] == U14_PROVISIONED_WORKFLOW_SHA256:
        phases = ('Provision the qualified GLIBC Docker Engine', *phases, 'Restore the stock Docker Engine')
    return [(step['name'], step['conclusion']) for step in run['steps'] if step['name'] in phases] == [
        (phase, 'success') for phase in phases]


def pinned_u14_control(control):
    return (control.get('executed') == '/usr/bin/cat' and control.get('data', {}).get('path') == '/usr/lib/os-release' and
            control.get('interpreterSha256') == '593bb1d5355658e645f36e6b1f49832691b24e177209765914e4cce51499dbb4' and
            control.get('librarySha256') == 'bff8750fe719e6000791b88b11747dce8772c37118d0b2348044b70819d13835')


def unique_native_groups(native, containers):
    groups = native['cgroups']
    return (bool(groups) and all(type(group) is int and group > 0 for group in groups) and
            len(set(groups)) == len(groups) and not any(set(groups).intersection(row['cgroups'])
            for row in containers if row['container'] != native['container']))


def replay_u14_bundle(directory, repository):
    if directory is None:
        return None
    intake = runpy.run_path(str(Path(__file__).with_name('consumer-trace-original-build.py')))
    try:
        return intake['replay_bundle'](directory, repository)
    except (ValueError, RuntimeError, KeyError, TypeError, OSError, subprocess.SubprocessError,
            intake['TRACE']['Refused'], intake['zipfile'].BadZipFile) as error:
        raise Refused('u14 intake refused: ' + str(error)) from error


def u14_build_container(observation, original_receipt, *, public_only=False):
    run = observation['run']
    require(run['workflowFileSha256AtRun'] in (U14_WORKFLOW_SHA256, U14_PROVISIONED_WORKFLOW_SHA256) and
            (run.get('event') == 'workflow_dispatch' or
             (run.get('event') == 'push' and re.fullmatch(r'pr/consumer-trace/glibc-u14-[^/]*', run['headBranch']))) and
            run.get('jobConclusion') == 'success' and
            observation.get('repository') == {'id': 1379231839, 'fullName': 'stsepelin/checktrail'},
            'u14 trace did not run the reviewed Checktrail workflow')
    require(successful_u14_steps(run) and pinned_u14_control(observation['control']),
            'u14 trace lacks successful pinned calibration before the native build')
    # Public replay can check internal counter consistency. Private replay also
    # reconciles those counters with the retained raw events before reaching here.
    reader = runpy.run_path(str(Path(__file__).with_name('consumer-trace.py')))
    reasons = reader['footer_problems'](observation['footer'])
    require(not reasons, 'u14 trace footer is incomplete: ' + ', '.join(reasons))
    build = observation.get('originalBuild')
    require(type(build) is dict and build.get('sourceHead') == run['headSha'] and
            build.get('replayState') == 'retained-original-glibc-observation-replayed' and
            type(build.get('originalCommandExitCode')) is int and build['originalCommandExitCode'] == 0,
            'u14 trace has no replayed original build from its exact head')
    for key in ('innerArchive', 'startup', 'receipt', 'installedPackageIdentities'):
        pin = build.get(key)
        require(type(pin) is dict and set(pin) == {'bytes', 'sha256'} and type(pin['bytes']) is int and
                pin['bytes'] > 0 and type(pin['sha256']) is str and re.fullmatch(r'[0-9a-f]{64}', pin['sha256']),
                'u14 original build has no physical %s identity' % key)
    require(build.get('installedGccTransaction') == sorted(GLIBC_TRANSACTION_GCC12),
            'u14 original build transaction differs from its pinned GCC package set')
    original = build['artifact']
    require(type(original.get('id')) is int and original['id'] > 0 and original['id'] != observation['artifact']['id'] and
            original['name'] == 'original-glibc-%d-%d' % (run['runId'], run['runAttempt']) and
            type(original.get('bytes')) is int and original['bytes'] > 0 and
            re.fullmatch(r'sha256:[0-9a-f]{64}', original.get('githubDigest', '')) and
            original['githubDigest'] == 'sha256:' + original['sha256'],
            'u14 original build artifact identity differs from its trace attempt')
    def timestamp(value):
        require(type(value) is str and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value),
                'u14 original build has a non-UTC upload or job timestamp')
        return datetime.datetime.fromisoformat(value[:-1] + '+00:00')

    require(timestamp(run['jobStartedAt']) <= timestamp(original['recordedCreatedAt']) <= timestamp(run['jobCompletedAt']),
            'u14 original build upload is outside its trace job')
    for key, (path, approved_digests) in U14_OBSERVER_FILES.items():
        proved = build['observerFiles'][key]
        proved_bytes = workflow_at_head(run['headSha'], path, proved.get('gitObjects'))
        pin = dict(identity(proved_bytes), path=path)
        require(pin == {key: value for key, value in proved.items() if key != 'gitObjects'} and
                pin == observation['header']['host'].get(key) and pin['sha256'] in approved_digests,
                'u14 %s differs from the reviewed trace observer source' % key)
    container = build['container']
    container_id, name = container.get('id'), container.get('name')
    require(type(container_id) is str and re.fullmatch(r'[0-9a-f]{64}', container_id) and
            container_id != observation['control']['container'] and type(name) is str and
            re.fullmatch(r'checktrail-producer-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', name),
            'u14 original build container has an invalid identity')
    if not public_only or original_receipt is not None:
        require(original_receipt is not None, 'u14 trace needs both original archives and attempt metadata')
        replayed, receipt = original_receipt
        require(json.dumps(replayed, sort_keys=True) == json.dumps(observation, sort_keys=True),
                'u14 observation differs from the replay of the retained attempt')
        check_u14_original_receipt(build, receipt)
    observed = [row for row in observation['summary']['containers'] if row['container'] == container_id]
    require(len(observed) == 1 and observed[0]['name'] == name and observed[0]['cgroups'],
            'u14 trace does not cover the original build container')
    require(unique_native_groups(observed[0], observation['summary']['containers']), 'u14 native cgroup identity is ambiguous')
    return container_id


def check_u14_original_receipt(build, original_receipt):
    require(type(original_receipt) is bytes and identity(original_receipt) == build['receipt'],
            'u14 trace needs the retained digest-checked original build receipt')
    receipt = json.loads(original_receipt)
    command = receipt.get('originalBuild') if type(receipt) is dict else None
    require(type(command) is dict and type(command.get('schemaVersion')) is int and
            type(command.get('exitCode')) is int and type(command.get('wrapperExitCode')) is int and
            command.get('invoked') is True, 'u14 original receipt did not record the successful original build')
    require(type(receipt.get('schemaVersion')) is int and receipt['schemaVersion'] == 3 and
            receipt.get('profile') == 'original-debian-glibc-2.36-9+deb12u14-build-v1' and
            receipt.get('sourceVersion') == '2.36-9+deb12u14' and
            receipt.get('state') == 'original-command-completed-qualification-incomplete' and
            receipt.get('buildExecuted') is True and receipt.get('originalExecutionInvoked') is True and
            receipt.get('originalBuild') == {'schemaVersion': 1, 'command': ['dpkg-buildpackage', '-b', '-us', '-uc', '--jobs=4'],
                                           'invoked': True, 'exitCode': 0, 'wrapperExitCode': 0},
            'u14 original receipt did not record the successful original build')
    require(receipt.get('installedPackageIdentities') == build['installedPackageIdentities'],
            'u14 trace package manifest differs from the original build receipt')
    samples = receipt.get('quiescentResourceSamples')
    require(type(samples) is list and all(type(row) is dict and type(row.get('nativeStarted')) is bool and
                                         type(row.get('name')) is str and (row.get('id') is None or type(row['id']) is str)
                                         for row in samples),
            'u14 original receipt lacks typed quiescent build samples')
    owners = {(row['id'], row['name']) for row in samples if row['nativeStarted'] and row.get('id') is not None}
    require(len(owners) == 1, 'u14 original receipt lacks a unique native build container')
    require(build['container'] == dict(zip(('id', 'name'), next(iter(owners)))),
            'u14 trace container differs from the native receipt owner')


def traced_consumer_row(consumer, relative, raw, packages, original_receipt=None, *, public_only=False):
    observation = json.loads(raw)
    require(observation.get('profile') == TRACE_OBSERVATION_PROFILE and observation.get('consumer') == consumer['id'],
            'Trace observation is not a %s observation of %s' % (TRACE_OBSERVATION_PROFILE, consumer['id']))
    run = observation['run']
    carrier = TRACE_CARRIERS.get(consumer['id'])
    require(carrier is not None and run['workflowFile'] == carrier['workflowFile'] and run['jobName'] == carrier['job']
            and run['workflowName'] == carrier['workflowName'],
            'Trace of %s was not taken by its own carrier' % consumer['id'])
    # The carrier's workflow is the file at the run's exact head, not a copy named after it.
    require(sha256(workflow_at_head(run['headSha'], run['workflowFile'], run.get('workflowFileObjectsAtRun'))) == run['workflowFileSha256AtRun'],
            'Trace of %s records a workflow digest other than that of %s at its run head' % (consumer['id'], run['workflowFile']))
    build_container = u14_build_container(observation, original_receipt, public_only=public_only) if consumer['id'] == U14_CONSUMER else None
    files, executions, problems, child_files = trace_consumption(
        observation, consumer_index(packages, consumer.get('transactionPackages', [])), build_container)
    native = [step for step in run['steps'] if step['name'] == carrier['nativeStep']]
    native_ok = len(native) == 1 and native[0]['conclusion'] == 'success'
    # Evidence that the recipe ran: a GCC 12 program executed outside the control container.
    footer = observation['footer']
    complete = (observation['complete'] is True and observation['summary']['complete'] is True and not observation['summary'].get('incompleteReasons')
                and footer.get('complete') is True and not footer.get('incompleteReasons') and run['conclusion'] == 'success'
                and native_ok and bool(executions))
    # An invoked name other than the executed path went through symlinks the
    # trace does not show; unless an entry point records that chain, it stays open.
    invocations = sorted({name for row in executions for name in row['invoked']
                          if name != row['path'] and name not in consumer['entryPoints']})
    keys = [key for key, _ in consumer['unresolved'] if key in TRACE_RESOLVES]
    scope = {}
    if build_container is not None:
        require(native_ok and footer.get('complete') is True and not footer.get('incompleteReasons') and
                observation['complete'] is True and observation['summary']['complete'] is True and
                not observation['summary'].get('incompleteReasons'), 'u14 observer or native run is incomplete')
        # This observer folds events across the whole container lifetime. apt's
        # maintainer scripts can invoke the same tools as dpkg-buildpackage.
        scope = {'nativeContainer': observation['originalBuild']['container'],
                 'containerTraceComplete': bool(files) and not problems,
                 'commandPhaseAttributed': False, 'unresolvedContainerInvocations': invocations,
                 'packageManagerWrites': [row for row in observation['writes']
                                          if row['container'] == build_container and row['opener'] == DPKG],
                 'installedGccTransaction': observation['originalBuild']['installedGccTransaction']}
        complete = False
        invocations = []
    return {**scope, 'consumer': consumer['id'], 'observation': dict(identity(raw), path=relative),
            'run': {key: run[key] for key in ('runId', 'runUrl', 'runAttempt', 'headSha', 'workflowFile', 'jobName', 'conclusion')},
            'nativeStepSucceeded': native_ok, 'complete': complete, 'controlContainer': observation['control']['container'],
            'tracedFiles': files, 'tracedExecutions': executions, 'childFiles': child_files, 'problems': problems,
            'unrecordedInvocations': invocations, 'resolves': keys if complete and not problems else []}


def traced_not_opened(package, traces, consumers):
    """Complete traces of consumers whose filesystem holds PACKAGE that opened none of its files."""
    by_id = {row['id']: row for row in consumers}
    result = []
    for trace in traces:
        consumer = by_id[trace['consumer']]
        holds = package['installedInImage'] or package['package'] in consumer.get('transactionPackages', [])
        if trace['complete'] and holds and not any(row['package'] == package['package'] for row in trace['tracedFiles']):
            result.append(trace['consumer'])
    return sorted(result)


SOURCE_NOTICE_GAP = {'consumer': 'source', 'input': 'source-notice-reconciliation',
                     'reason': 'Notice files in the source are enumerated by name; license text embedded in source file headers is not reconciled against them or against debian/copyright.'}

REQUIREMENTS = (
    'indexesBoundInSameSignedInRelease',
    'inReleaseVerifiedWithArchiveKeyringAndAssertedFingerprints',
    'selectedArchivesAndDescriptorMatchSignedStanzas',
    'consumedFilesByteIdenticalAndSymlinksResolved',
    'sourceArchivesMatchDescriptorBeforeRead',
    'completeNoticesOfSelectedPackagesAndSource',
    'consumerInventoryResolved',
    'a02DependencyClosed',
)


def a02_requirement(plan_text):
    """A04's A02 dependency as the closure plan's ordered work ledger states it.

    Only the A02 row of section 3 counts, and only its bold Closed state: the
    same ID appears in other tables of the plan, and an open row can say when
    it closes.
    """
    start = plan_text.find('\n## 3. Ordered work ledger')
    require(start >= 0, 'The closure plan has no ordered work ledger')
    end = plan_text.find('\n## ', start + 1)
    ledger = plan_text[start:end if end >= 0 else len(plan_text)]
    rows = [line for line in ledger.split('\n') if re.match(r'\|\s*A02\s*\|', line)]
    require(len(rows) == 1, 'The ordered work ledger has no single A02 row')
    work = rows[0].split('|')[2]
    if '**Closed**' in work:
        return {'state': 'verified', 'evidence': dict(A02_CLOSED_EVIDENCE)}
    return dict(A02_OPEN)


def check_record(record, consumers=None, image_packages=IMAGE_GCC12_PACKAGES, transaction_packages=GLIBC_TRANSACTION_GCC12,
                 notice_manifest=None, path_filter_files=DPKG_PATH_FILTER_FILES, member_listings=None):
    """Structural, data-only re-check of a committed evidence record."""
    consumers = CONSUMERS if consumers is None else consumers
    notice_manifest = COMPONENT_NOTICE_MANIFEST if notice_manifest is None else notice_manifest
    require(record.get('schemaVersion') == SCHEMA_VERSION and record.get('profile') == PROFILE, 'Unknown record schema or profile')
    require(record.get('classification') == 'publisher-attested', 'Record classification is not publisher-attested')
    require(record.get('sourceBuildClaimed') is False, 'A publisher-attested record cannot claim a source build')
    require(record.get('gateAComplete') is False, 'This record cannot complete Gate A')
    require(record.get('publisherAttestations') == [], 'Unexpected publisher attestation entries')
    for claim in ('reproductionClaimed', 'historicalByteEqualityClaimed'):
        require(record.get(claim) is False, 'A publisher-attested record cannot claim ' + claim)
    require(record.get('classificationAttained') is record.get('a04Closed'), 'Publisher attestation is attained only when A04 closes')

    image = record.get('image') or {}
    require(image.get('reference') == IMAGE and image.get('manifestSha256') == IMAGE_MANIFEST_SHA256 and image.get('configSha256') == IMAGE_CONFIG_SHA256,
            'Image identity differs from its pin')
    digest = re.compile(r'sha256:[0-9a-f]{64}')
    require(image.get('layers') and all(digest.fullmatch(row.get('digest', '')) and digest.fullmatch(row.get('diffId', '')) and row.get('bytes', 0) > 0
                                        for row in image['layers']), 'Image layer identities are missing')
    status = image.get('dpkgStatus') or {}
    require(status.get('path') == '/var/lib/dpkg/status' and status.get('bytes', 0) > 0 and re.fullmatch(r'[0-9a-f]{64}', status.get('sha256', '')) is not None,
            'Image dpkg status identity is missing')
    excluded = check_path_filter(image.get('dpkgPathFilter') or {}, path_filter_files)

    keyring = record['archiveKeyring']
    require(keyring['sha256'] != DEVELOPER_KEYRING_SHA256, 'Developer keyring is not the archive keyring')
    require({k: keyring[k] for k in ('path', 'bytes', 'sha256')} == ARCHIVE_KEYRING, 'Archive keyring identity differs from the image pin')

    release = record['signedRelease']
    require(release['codename'] == CODENAME and '/dists/%s/' % CODENAME in release['url'], 'Signed release is not the bookworm release')
    require({k: release[k] for k in ('url', 'snapshotFileUrl', 'bytes', 'sha256', 'date')} == IN_RELEASE, 'Signed release identity differs from its pin')
    found = {row['signingFingerprint']: row['primaryFingerprint'] for row in release['signatures']}
    require(len(found) == len(release['signatures']) and found == EXPECTED_SIGNATURES, 'InRelease signing or primary fingerprints differ from the expected set')
    require(release['fingerprintsAsserted'] is True, 'Fingerprints were recorded but not asserted')
    control = release['mutationControl']
    assert_mutation_control(control['changedExitCode'], '[GNUPG:] BADSIG' if control.get('changedBadSignatureReported') is True else '',
                            control['restoredExitCode'])
    require(release.get('gpgvExitCode') == 0, 'Original InRelease verification did not succeed')
    assert_keyring_relations(keyring['signingKeys'], release['signatures'])
    primaries = {row['primaryFingerprint'] for row in keyring['signingKeys']}
    require(primaries == set(EXPECTED_SIGNATURES.values()), 'Archive keyring key identities differ from the signatures')

    indexes = record['indexes']
    require([row['path'] for row in indexes] == list(INDEXES), 'Indexes must be exactly the bookworm main Packages and Sources')
    for row in indexes:
        require(row['boundInInRelease'] is True, row['path'] + ' is not bound by the signed InRelease')
        require(row['compressed']['path'] == row['path'] + '.xz' and row['canonical']['path'] == row['path'], 'Index path mismatch')
        require(row['inReleaseLines'] == [line_for(row['canonical']['sha256'], row['canonical']['bytes'], row['path']),
                                          line_for(row['compressed']['sha256'], row['compressed']['bytes'], row['path'] + '.xz')],
                'Index pins differ from the signed InRelease lines')
        require(row['compressed']['url'] == index_url(row['path'], row['compressed']['sha256']), 'Index was not taken from the bookworm main distribution by its hash')
        require(row['compressed'].get('acquiredFrom') in archive_urls(index_relative(row['path'], row['compressed']['sha256'])),
                row['path'] + ' was acquired from neither the archive nor its pinned snapshot')

    member_listings = MEMBER_LISTING_SHA256 if member_listings is None else member_listings
    packages = {}
    for row in record['packages']:
        key = (row['package'], row['architecture'])
        require(key not in packages, 'Package listed twice')
        packages[key] = row
        check_package_row(row)
        require(member_listing_sha256(row.get('memberFiles')) == member_listings.get(row['package']),
                'Member files of %s differ from the listing derived from its authenticated archive' % row['package'])

    unresolved = record['unresolvedInputs']
    unresolved_inputs = {row.get('input') for row in unresolved}
    selected = [row for row in record['packages'] if row['role'] == 'selected']
    require(selected, 'No selected package')
    installed_set, transaction_set = set(image_packages), set(transaction_packages)
    require({row['package'] for row in record['packages']} == installed_set | transaction_set | {'gcc-12-base'},
            'Package rows differ from the pinned image and consumer transaction inventory')
    consumed_ok = True
    for row in record['packages']:
        name = row['package']
        require(row['controlMatchesStanza'] is True, 'Archive control file does not match its signed stanza: ' + name)
        require(row['installedInImage'] is (name in installed_set), 'Installed state differs from the pinned image inventory: ' + name)
        if name in installed_set:
            comparison = row.get('imageComparison') or {}
            require(comparison.get('allPresentByteIdenticalAndTargetsMatch') is True and comparison.get('regularFiles', 0) + comparison.get('symlinks', 0) > 0,
                    'Installed package lacks a complete image comparison: ' + name)
            consumed_paths = {item['path'] for item in row['consumedFiles']}
            for path in comparison.get('absentByDpkgPathExclude', []):
                require(isinstance(path, str) and path.startswith('/') and all(part not in ('', '.', '..') for part in path.split('/')[1:]),
                        'Claimed absence of %s is not a canonical absolute path: %s' % (name, path))
                require(excluded(path), 'Claimed absence of %s is not a recorded dpkg path-exclude: %s' % (name, path))
                require(path not in consumed_paths, 'A consumed file of %s is claimed absent: %s' % (name, path))
        else:
            require('imageComparison' not in row, 'Package outside the image claims an image comparison: ' + name)
        expected_role = ('selected' if row['consumedFiles'] else 'notice-link-target' if name == 'gcc-12-base'
                         else 'installed-consumption-unresolved' if name in installed_set else 'consumer-transaction-consumption-unresolved')
        require(row['role'] == expected_role, 'Package role differs from its evidence: ' + name)
        require((row['role'] == 'selected') == bool(row['consumedFiles']), 'Package role and consumed files disagree for ' + name)
        if row['role'].endswith('consumption-unresolved'):
            require('package:' + name in unresolved_inputs, 'Package with unresolved consumption is not an unresolved input: ' + name)
        for item in row['consumedFiles']:
            consumed_ok = check_consumed_file(item) and consumed_ok
            require(item['consumers'], 'Consumed file without a consumer edge')

    check_notice_chains(record['packages'], packages)

    binary_sources = {}
    for edge in record['childEdges']:
        owner = edge['owner']
        if owner is not None:
            source = (owner['source'], owner.get('sourceVersion'))
            require(binary_sources.setdefault((owner['package'], owner.get('architecture'), owner.get('version')), source) == source,
                    'Child edges give the installed package %s %s two source identities' % (owner['package'], owner.get('version')))
    for edge in record['childEdges']:
        owner = edge['owner']
        require(owner is None or owner['source'] != SOURCE_PACKAGE, 'A gcc-12 file is recorded as a child edge instead of being attested')
        require('producerRecord' in edge and edge.get('producerBinding'), 'Child edge without a producer binding')
        expected = None if owner is None else CHILD_PRODUCER_RECORDS.get((owner.get('source'), owner.get('sourceVersion')))
        require(edge['producerRecord'] == expected, 'Child edge producer record differs from the expected binding: ' + edge['path'])
        require(edge.get('archiveComparison') == CHILD_ARCHIVE_COMPARISON, 'Child edge claims an archive comparison A04 did not perform: ' + edge['path'])
        require(edge['consumers'], 'Child edge without a consumer')

    source = record['source']
    data, rows = source_files(source['sourcesStanza'])
    require(stanza_sha256(source['sourcesStanza']) == source['sourcesStanzaSha256'], 'Sources stanza hash differs')
    require(rows[source['dsc']['name']] == {'bytes': source['dsc']['bytes'], 'sha256': source['dsc']['sha256']}, 'Descriptor differs from its signed Sources stanza')
    for archive in source['archives']:
        pin = {'bytes': archive['bytes'], 'sha256': archive['sha256']}
        require(archive['dscRow'] == pin, archive['name'] + ' differs from the authenticated descriptor')
        require(rows.get(archive['name']) == pin, archive['name'] + ' differs from the signed Sources stanza')
        require(archive['matchedBeforeRead'] is True, archive['name'] + ' was read before it was authenticated')
    require(sorted(archive['name'] for archive in source['archives']) == sorted(name for name in rows if name != source['dsc']['name']),
            'Not every source archive listed by the descriptor is authenticated')
    require(source['recipe'] == dict(RECIPE_PIN, archive=SOURCE_PACKAGE + '_' + SOURCE_VERSION + '.debian.tar.xz'), 'Recipe reference differs from its pin')
    for archive in [source['dsc']] + source['archives']:
        relative = data['Directory'] + '/' + archive['name']
        require(archive.get('url') == ARCHIVE_ROOT + relative, archive['name'] + ' is not named by its archive pool path')
        require(archive.get('acquiredFrom') in archive_urls(relative), archive['name'] + ' was acquired from neither the archive nor its pinned snapshot')

    notice_members = {(row['archive'], row['member']) for row in record['sourceNotices']}
    for member in DEBIAN_NOTICES:
        require((SOURCE_PACKAGE + '_' + SOURCE_VERSION + '.debian.tar.xz', member) in notice_members, 'Missing source notice ' + member)
    for member in UPSTREAM_REQUIRED_NOTICES + COMPONENT_REQUIRED_NOTICES:
        require(any(m.endswith('-dfsg.tar.xz/gcc-12.2.0/' + member) for a, m in notice_members if a.endswith('.orig.tar.gz')), 'Missing upstream notice ' + member)
    check_source_notices(record['sourceNotices'], notice_manifest)
    notices_state = record['requirements']['completeNoticesOfSelectedPackagesAndSource']['state']
    notice_gaps = [row for row in record['unresolvedInputs'] if row.get('input') == SOURCE_NOTICE_GAP['input'] or str(row.get('input')).startswith('package:')]
    if notices_state != 'verified':
        require(any(row == SOURCE_NOTICE_GAP for row in record['unresolvedInputs']), 'Source notice reconciliation gap is not retained')
    require(notices_state != 'verified' or not notice_gaps,
            'Notices are reported verified while a notice reconciliation gap or an unresolved package selection is open')

    for row in unresolved:
        require(row.get('consumer') and row.get('input') and row.get('reason'), 'Unresolved input without consumer, input and reason')
    check_inventory(record, consumers, unresolved, transaction_packages)
    requirements = record['requirements']
    require(sorted(requirements) == sorted(REQUIREMENTS), 'Requirement set differs')
    for name, value in requirements.items():
        require(value['state'] in ('verified', 'not-verified') and (value['state'] == 'verified' or value.get('reason')), 'Requirement %s lacks a state or reason' % name)
    a02 = requirements['a02DependencyClosed']
    require(a02 in ({'state': 'verified', 'evidence': A02_CLOSED_EVIDENCE}, A02_OPEN), 'A02 dependency differs from both closure plan ledger states')
    if not consumed_ok or any(trace['problems'] for trace in record.get('consumerTraces', [])):
        require(requirements['consumedFilesByteIdenticalAndSymlinksResolved']['state'] == 'not-verified', 'Byte mismatch reported as verified')
    if unresolved:
        require(requirements['consumerInventoryResolved']['state'] == 'not-verified', 'Unresolved inputs reported as a resolved inventory')
    closable = not unresolved and all(value['state'] == 'verified' for value in requirements.values())
    require(isinstance(record.get('a04Closed'), bool), 'a04Closed must be a boolean')
    require(record['a04Closed'] is closable, 'a04Closed must be true only with every requirement verified and no unresolved input')
    return {'packages': len(record['packages']), 'selected': len(selected), 'unresolved': len(unresolved), 'a04Closed': record['a04Closed']}


def check_notice_chains(rows, packages):
    """Each chain starts at its own archive, follows doc links, and ends at the target's own notice."""
    terminals = {}
    for row in rows:
        chain = row['notice']['linkChain']
        target = row['notice']['archivePackage']
        require(chain and chain[0]['archive'] == row['package'], 'Notice chain does not start at its own archive: ' + row['package'])
        for link, following in zip(chain, chain[1:]):
            require(link['type'] == 'symlink' and following['archive'] == link['linkname'].strip('/'), 'Notice link chain is broken for ' + row['package'])
        end = chain[-1]
        require(end['type'] == 'file' and end['archive'] == target and end['member'] == '/usr/share/doc/%s/copyright' % target
                and re.fullmatch(r'[0-9a-f]{64}', end['sha256']) is not None, 'Notice chain does not end at its target copyright')
        require((target, row['architecture']) in packages, 'Notice link target archive is not authenticated in this record')
        require(len(packages[(target, row['architecture'])]['notice']['linkChain']) == 1, 'Notice link target has no notice of its own')
        terminals.setdefault((target, end['member']), set()).add((end['bytes'], end['sha256']))
    for (target, member), values in terminals.items():
        require(len(values) == 1, 'Notice chains disagree about ' + member)


def replay_links(start, hops, known_links, label):
    """Resolve ``start`` using only recorded symlinks and return the physical path.

    Each recorded hop must be met in order where resolution reaches it, every
    hop must be used, and no symlink recorded anywhere else in the record may
    be passed over. This binds a symlink chain to the file it claims to reach.
    """
    parts, current, pending, budget = [part for part in start.split('/') if part], '', list(hops), 40
    while parts:
        part = parts.pop(0)
        if part == '.':
            continue
        if part == '..':
            current = current.rsplit('/', 1)[0]
            continue
        candidate = current + '/' + part
        if pending and pending[0]['path'] == candidate:
            hop = pending.pop(0)
            require(known_links.get(candidate) == hop['linkname'], 'Symlink chain of %s disagrees with the record at %s' % (label, candidate))
            budget -= 1
            require(budget >= 0, 'Symlink loop in the chain of ' + label)
            parts = [piece for piece in hop['linkname'].split('/') if piece] + parts
            current = '' if hop['linkname'].startswith('/') else current
            continue
        require(candidate not in known_links, 'Symlink chain of %s passes over the recorded symlink %s' % (label, candidate))
        current = candidate
    require(not pending, 'Symlink chain of %s has hops its resolution never reaches' % label)
    return current or '/'


def recorded_links(record):
    """Every symlink the record states, by physical path; two different targets for one path are refused."""
    links = {}

    def note(path, linkname):
        require(links.setdefault(path, linkname) == linkname, 'Record states two targets for the symlink ' + path)
    for package in record['packages']:
        for item in package['consumedFiles']:
            if item['type'] == 'symlink':
                note(item['physicalPath'], item['linkname'])
    for edge in record['childEdges']:
        if edge['type'] == 'symlink':
            note(edge['path'], edge.get('linkname'))
    for consumer in record['consumers']:
        for entry in consumer['executedEntryPoints'] + consumer.get('candidateEntryPoints', []):
            for hop in entry['symlinkHops'] + [hop for library in entry['loadedLibraries'] for hop in library['symlinkHops']]:
                require(hop['path'] == hop['physicalPath'], 'Symlink hop is not a physical path: ' + hop['path'])
                note(hop['path'], hop['linkname'])
    return links


def follow_links(path, links):
    """Where ``path`` leads through the symlinks the record states, following every one it meets."""
    parts, current, budget = [part for part in path.split('/') if part], '', 40
    while parts:
        part = parts.pop(0)
        if part == '.':
            continue
        if part == '..':
            current = current.rsplit('/', 1)[0]
            continue
        candidate = current + '/' + part
        if candidate in links:
            budget -= 1
            require(budget >= 0, 'Symlink loop at ' + path)
            parts = [piece for piece in links[candidate].split('/') if piece] + parts
            current = '' if links[candidate].startswith('/') else current
            continue
        current = candidate
    return current or '/'


def recorded_files(record):
    """Every regular file the record states is present in the image."""
    files = {item['physicalPath'] for package in record['packages'] for item in package['consumedFiles'] if item['type'] == 'file'}
    files |= {edge['path'] for edge in record['childEdges'] if edge['type'] == 'file'}
    for consumer in record['consumers']:
        for entry in consumer['executedEntryPoints'] + consumer.get('candidateEntryPoints', []):
            files.add(entry['resolvedPath'])
            files |= {library['path'] for library in entry['loadedLibraries']}
    return files


def check_entry_chain(entry, links, consumer, files=frozenset()):
    """The entry point and each loaded library resolve through their own recorded hops to their recorded files."""
    label = '%s for %s' % (entry['invocation'], consumer)
    require(replay_links(entry['invocation'], entry['symlinkHops'], links, label) == entry['resolvedPath'],
            'Symlink chain of %s does not reach its resolved path %s' % (label, entry['resolvedPath']))
    for library in entry['loadedLibraries']:
        requested = library.get('requestedPath')
        if library['name'].startswith('/'):
            require(requested == library['name'], 'Loaded interpreter %s was not looked up at its own path' % library['name'])
        else:
            require(requested is not None and posix_split(requested) in [(directory, library['name']) for directory in LIBRARY_DIRECTORIES],
                    'Loaded library %s was not looked up in a system library directory' % library['name'])
            for directory in LIBRARY_DIRECTORIES[:LIBRARY_DIRECTORIES.index(posix_split(requested)[0])]:
                require(follow_links(posix_join(directory, library['name']), links) not in files,
                        'Loaded library %s of %s is found in %s before %s' % (library['name'], label, directory, posix_split(requested)[0]))
        require(replay_links(requested, library['symlinkHops'], links, library['name'] + ' of ' + label) == library['path'],
                'Symlink chain of %s does not reach its loaded path %s' % (library['name'], library['path']))


def check_required_loaded(entry, consumer):
    """A dynamically linked driver cannot have an empty or partial loader closure."""
    by_name = {}
    for library in entry['loadedLibraries']:
        require(library['name'] not in by_name, 'Library %s is loaded twice for %s' % (library['name'], entry['invocation']))
        by_name[library['name']] = library
    for name in REQUIRED_LOADED:
        library = by_name.get(name)
        require(library is not None, 'Executed %s for %s lacks loader closure evidence for %s' % (entry['invocation'], consumer, name))
        require(library['owner'] is not None and library['owner']['source'] == LOADER_SOURCE,
                'Loaded %s for %s is not owned by a %s package' % (name, entry['invocation'], LOADER_SOURCE))


def check_inventory(record, consumers, unresolved, transaction_packages=GLIBC_TRANSACTION_GCC12):
    """Consumers, entry points, consumed files and child edges reconcile in both directions."""
    rows = record['consumers']
    require([row['id'] for row in rows] == [row['id'] for row in consumers], 'Consumer inventory differs from the fixed consumer list')
    reasons = {(row['consumer'], row['input']) for row in unresolved}
    attested, children = set(), set()
    files, edges_by_path = {}, {}
    links = recorded_links(record)
    present = recorded_files(record)
    observations = {}
    members = {}
    for package in record['packages']:
        listed = package.get('memberFiles')
        require(isinstance(listed, list) and listed == sorted(listed, key=lambda member: member['path']),
                'Package member files are not recorded: ' + package['package'])
        for member in listed:
            require(set(member) <= {'path', 'listedPath', 'bytes', 'sha256'} and member.get('listedPath') != member['path'], 'Malformed member file row')
            members[(package['package'], member.get('listedPath', member['path']))] = member
        for item in package['consumedFiles']:
            shape = ({'type': 'symlink', 'linkname': item['linkname']} if item['type'] == 'symlink'
                     else {'type': 'file', 'bytes': item['bytes'], 'sha256': item.get('imageSha256', item.get('observedSha256'))})
            files[item['physicalPath']] = {'shape': shape, 'owner': {key: package[key] for key in ('package', 'source', 'version')}}
            if item['type'] == 'file':
                member = members.get((package['package'], item['path']))
                require(member is not None and member['path'] == item['physicalPath'] and
                        (member['bytes'], member['sha256']) == (item['bytes'], item['debMemberSha256']),
                        'Consumed file differs from its recorded archive member: ' + item['path'])
            if not package['installedInImage']:
                require(item['type'] == 'file' and 'observedSha256' in item, 'A transaction package file is consumed without a trace observation')
    for edge in record['childEdges']:
        shape = ({'type': 'symlink', 'linkname': edge.get('linkname')} if edge['type'] == 'symlink'
                 else {'type': edge['type'], 'bytes': edge.get('bytes'), 'sha256': edge.get('sha256')})
        edges_by_path[edge['path']] = {'shape': shape, 'owner': edge['owner'] and {key: edge['owner'].get(key) for key in ('package', 'source', 'version')}}
    traces = record.get('consumerTraces')
    require(isinstance(traces, list), 'Consumer traces are not recorded')
    by_id = {row['id']: row for row in consumers}
    resolved, traced_pairs = set(), set()
    for trace in traces:
        require(trace['consumer'] in by_id and [t['consumer'] for t in traces].count(trace['consumer']) == 1,
                'Consumer trace names an unknown or repeated consumer: ' + str(trace.get('consumer')))
        if trace['consumer'] == U14_CONSUMER:
            require(trace['complete'] is False and trace.get('commandPhaseAttributed') is False,
                    'Whole-container u14 observations cannot establish command-phase consumption')
            require(trace.get('containerTraceComplete') is (bool(trace['tracedFiles']) and not trace['problems']),
                    'u14 container member evidence differs from its observed authenticated files')
        expected_keys = [key for key, _ in by_id[trace['consumer']]['unresolved'] if key in TRACE_RESOLVES]
        require(trace['resolves'] == (expected_keys if trace['complete'] is True and not trace['problems'] else []),
                'Trace of %s resolves inputs its completeness and problems do not support' % trace['consumer'])
        resolved.update((trace['consumer'], key) for key in trace['resolves'])
        for problem in trace['problems']:
            require(('traced-content:' + problem['path']) in {row['input'] for row in unresolved if row['consumer'] == trace['consumer']},
                    'Traced content problem is not an unresolved input: ' + problem['path'])
        for item in trace['tracedFiles']:
            member = members.get((item['package'], item['listedPath']))
            require(member is not None and member['path'] == item['physicalPath'] and (member['bytes'], member['sha256']) == (item['bytes'], item['sha256']),
                    'Traced file differs from its recorded archive member: ' + item['physicalPath'])
            if item['observedSha256'] != item['sha256']:
                require(any(problem['path'] == item['physicalPath'] for problem in trace['problems']),
                        'Traced bytes differ from the member without a recorded problem: ' + item['physicalPath'])
            if trace['complete'] is True:
                traced_pairs.add((item['physicalPath'], trace['consumer']))
        open_inputs = {row['input'] for row in unresolved if row['consumer'] == trace['consumer']}
        for name in trace['unrecordedInvocations']:
            require('traced-invocation:' + name in open_inputs, 'Unrecorded invocation is not an unresolved input: ' + name)
        for item in trace['tracedExecutions']:
            require(any(row['physicalPath'] == item['path'] and row['exec'] for row in trace['tracedFiles']),
                    'Traced execution without its executed file: ' + item['path'])
        require(trace['complete'] is False or (trace['nativeStepSucceeded'] is True and trace['tracedExecutions']),
                'Trace of %s is complete without a successful native step and a GCC 12 execution' % trace['consumer'])
    attested.update(traced_pairs)
    traced_use = {}
    for trace in traces:
        if trace['complete'] is not True:
            continue
        for item in trace['tracedFiles']:
            traced_use.setdefault(item['physicalPath'], set()).add('traced-executed' if item['exec'] else 'traced-opened')
    for package in record['packages']:
        for item in package['consumedFiles']:
            require({use for use in item['use'] if use.startswith('traced-')} == traced_use.get(item['physicalPath'], set()),
                    'Traced use of %s differs from the traces' % item['physicalPath'])
    for package in record['packages']:
        require(package.get('tracedNotOpenedBy') == traced_not_opened(package, traces, consumers),
                'Traced exclusion evidence differs from the traces for ' + package['package'])
    transactions = {}
    for row, expected in zip(rows, consumers):
        require([entry['invocation'] for entry in row['executedEntryPoints']] == list(expected['entryPoints']), 'Executed entry points differ for ' + row['id'])
        require([entry['invocation'] for entry in row.get('candidateEntryPoints', [])] == list(expected.get('candidateEntryPoints', [])),
                'Candidate entry points differ for ' + row['id'])
        require(row.get('transactionPackages', []) == list(expected.get('transactionPackages', [])),
                'Consumer transaction packages differ from the fixed consumer list for ' + row['id'])
        for name in row.get('transactionPackages', []):
            transactions.setdefault(name, []).append(row['id'])
        for key, _ in expected['unresolved']:
            if (row['id'], key) in resolved:
                require((row['id'], key) not in reasons, 'Input %s for %s is both unresolved and resolved by a trace' % (key, row['id']))
            else:
                require((row['id'], key) in reasons, 'Missing unresolved input %s for %s' % (key, row['id']))
        for key in ('records', 'sourceBuiltInputs'):
            if key in expected:
                require(row.get(key) == expected[key], 'Consumer %s differs from the fixed consumer list for %s' % (key, row['id']))
        for entry in row['executedEntryPoints'] + row.get('candidateEntryPoints', []):
            check_entry_chain(entry, links, row['id'], present)
            observations.setdefault(entry['resolvedPath'], []).append((entry, row['id']))
        for entry in row['executedEntryPoints']:
            check_required_loaded(entry, row['id'])
            items = [(hop['physicalPath'], hop['owner'], {'type': 'symlink', 'linkname': hop['linkname']}) for hop in entry['symlinkHops']]
            items.append((entry['resolvedPath'], entry['owner'], {'type': 'file', 'bytes': entry['bytes'], 'sha256': entry['sha256']}))
            for library in entry['loadedLibraries']:
                items += [(hop['physicalPath'], hop['owner'], {'type': 'symlink', 'linkname': hop['linkname']}) for hop in library['symlinkHops']]
                items.append((library['path'], library['owner'], {'type': 'file', 'bytes': library['bytes'], 'sha256': library['sha256']}))
            for path, owner, shape in items:
                attested_file = owner is not None and owner['source'] == SOURCE_PACKAGE
                (attested if attested_file else children).add((path, row['id']))
                found = files.get(path) if attested_file else edges_by_path.get(path)
                require(found is not None and found['shape'] == shape and found['owner'] == (owner and {key: owner.get(key) for key in ('package', 'source', 'version')}),
                        'Entry point identity differs from its %s at %s' % ('consumed file' if attested_file else 'child edge', path))
    # Files of other packages a GCC 12 program opened in a traced run, after the entry-point checks.
    via_by_path = {edge['path']: set(edge.get('via', [])) for edge in record['childEdges']}
    for trace in traces:
        if trace['complete'] is not True:
            continue
        open_inputs = {row['input'] for row in unresolved if row['consumer'] == trace['consumer']}
        for child in trace['childFiles']:
            edge = edges_by_path.get(child['path'])
            require(edge is not None, 'File a GCC 12 program opened has no child edge: ' + child['path'])
            require(set(child['openers']) <= via_by_path[child['path']], 'Child edge omits a traced opener of ' + child['path'])
            if edge['owner'] is None:
                require('traced-owner:' + child['path'] in open_inputs, 'Unowned file a GCC 12 program opened is not an unresolved input: ' + child['path'])
            elif (child['observedBytes'], child['observedSha256']) != (edge['shape'].get('bytes'), edge['shape'].get('sha256')):
                require('traced-child-content:' + child['path'] in open_inputs,
                        'Traced bytes of %s differ from its child edge without an unresolved input' % child['path'])
            children.add((child['path'], trace['consumer']))
    consumed = {(item['physicalPath'], consumer) for package in record['packages'] for item in package['consumedFiles'] for consumer in item['consumers']}
    require(consumed == attested, 'Consumed gcc-12 files differ from the consumer entry points that reach them')
    edges = {(edge['path'], consumer) for edge in record['childEdges'] for consumer in edge['consumers']}
    require(edges == children, 'Child edges differ from the consumer entry points that reach them')
    require(set(transactions) == set(transaction_packages), 'Consumer transactions differ from the pinned transaction inventory')
    package_inputs = {}
    for row in unresolved:
        if row['input'].startswith('package:'):
            name = row['input'][len('package:'):]
            require(name not in package_inputs, 'Package has more than one unresolved input: ' + name)
            package_inputs[name] = row['consumer']
    require(set(package_inputs) <= {package['package'] for package in record['packages']},
            'Unresolved input names a package outside the record: ' + ', '.join(sorted(set(package_inputs) - {package['package'] for package in record['packages']})))
    for package in record['packages']:
        if package['role'] == 'consumer-transaction-consumption-unresolved':
            expected_edges = sorted(transactions.get(package['package'], []))
            require(expected_edges, 'Transaction package without a consumer that installs it: ' + package['package'])
        else:
            expected_edges = sorted({consumer for item in package['consumedFiles'] for consumer in item['consumers']})
        require(package['consumerEdges'] == expected_edges, 'Consumer edges of %s differ from its consumed files and transactions' % package['package'])
        if package['package'] in package_inputs:
            require(package_inputs[package['package']] == (', '.join(expected_edges) or 'image'),
                    'Unresolved input for %s names other consumers than its edges' % package['package'])
    # Every observation of one executable, executed or candidate, states the same evidence.
    for path, seen in sorted(observations.items()):
        first = json.dumps([seen[0][0][key] for key in ('bytes', 'sha256', 'owner', 'loadedLibraries')], sort_keys=True)
        for entry, consumer in seen[1:]:
            require(json.dumps([entry[key] for key in ('bytes', 'sha256', 'owner', 'loadedLibraries')], sort_keys=True) == first,
                    'Observations of %s disagree about its identity, owner or loader closure (%s for %s)' % (path, entry['invocation'], consumer))


def check_package_row(row):
    data = fields(row['stanza'])
    require(stanza_sha256(row['stanza']) == row['stanzaSha256'], 'Stanza hash differs for ' + row['package'])
    require(data.get('Package') == row['package'] and data.get('Version') == row['version'] and data.get('Architecture') == row['architecture'],
            'Stanza identity differs for ' + row['package'])
    require(data.get('Filename') == row['filename'] and row['url'] == ARCHIVE_ROOT + row['filename'], 'Stanza filename differs for ' + row['package'])
    require(int(data['Size']) == row['bytes'], 'Archive size differs from its signed stanza for ' + row['package'])
    require(data['SHA256'] == row['sha256'], 'Archive SHA-256 differs from its signed stanza for ' + row['package'])
    source, _ = source_name(data.get('Source', row['package']))
    require(source == row['source'], 'Stanza source differs for ' + row['package'])
    if source == SOURCE_PACKAGE:
        require(row['version'] == SOURCE_VERSION, 'gcc-12 binary is not version ' + SOURCE_VERSION)
    require(row['signedIndex'] == INDEXES[0], 'Package is not bound by the bookworm main Packages index')
    require((row['source'], row['version'], row['architecture']) == (SOURCE_PACKAGE, SOURCE_VERSION, ARCHITECTURE),
            'Package row is not a %s %s %s binary: %s' % (SOURCE_PACKAGE, SOURCE_VERSION, ARCHITECTURE, row['package']))
    _, source_version = source_name(data.get('Source', row['package']))
    require(source_version in (None, SOURCE_VERSION), 'Stanza names another source version for ' + row['package'])
    require(row.get('acquiredFrom') in archive_urls(row['filename']), row['package'] + ' was acquired from neither the archive nor its pinned snapshot')


def check_path_filter(recorded, pinned_files):
    """Rules re-derived from the recorded dpkg configuration texts; returns the exclusion predicate."""
    files = recorded.get('files')
    require(files, 'Image dpkg path filter configuration is not recorded')
    require([{key: row.get(key) for key in ('path', 'bytes', 'sha256')} for row in files] == list(pinned_files),
            'dpkg path filter files differ from the pinned image configuration')
    for row in files:
        require(row['path'].startswith('/etc/dpkg/dpkg.cfg.d/') and '/' not in row['path'][len('/etc/dpkg/dpkg.cfg.d/'):],
                'dpkg path filter file is outside dpkg.cfg.d: ' + row['path'])
        require(isinstance(row.get('text'), str) and identity(row['text'].encode('utf-8')) == {'bytes': row['bytes'], 'sha256': row['sha256']},
                'dpkg path filter text differs from its file identity: ' + row['path'])
    require([row['path'] for row in files] == sorted({row['path'] for row in files}), 'dpkg path filter files are not in dpkg order')
    excluded, rules = dpkg_path_filter([row['text'] for row in files])
    require(recorded.get('rules') == rules, 'dpkg path filter rules differ from the recorded configuration')
    return excluded


def notice_listing_sha256(rows, prefix):
    return sha256(''.join('%s  %d  %s\n' % (row['sha256'], row['bytes'], row['member'][len(prefix):])
                          for row in sorted(rows, key=lambda row: row['member'])).encode('utf-8'))


def check_source_notices(rows, manifest):
    """The debian notices plus exactly the pinned notices of each upstream component tarball."""
    debian = SOURCE_PACKAGE + '_' + SOURCE_VERSION + '.debian.tar.xz'
    groups = {}
    for row in rows:
        require(type(row.get('bytes')) is int and row['bytes'] >= 0 and isinstance(row.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', row['sha256']) is not None,
                'Source notice without a byte identity: ' + str(row.get('member')))
        if row['archive'] == debian:
            require('nestedArchive' not in row and row['member'] in DEBIAN_NOTICES, 'Unexpected debian notice row ' + row['member'])
            continue
        require(row['archive'] == ORIG_ARCHIVE and row.get('nestedArchive') in manifest,
                'Source notice outside the pinned component manifest: ' + row['member'])
        groups.setdefault(row['nestedArchive'], []).append(row)
    require(sorted(row['member'] for row in rows if row['archive'] == debian) == sorted(DEBIAN_NOTICES), 'Debian notices differ from the expected set')
    for component, expected in sorted(manifest.items()):
        found = groups.get(component, [])
        prefix = component + '/'
        require(all(row['member'].startswith(prefix) for row in found), 'Notice member outside its component ' + component)
        require(sorted(row['member'][len(prefix):] for row in found) == sorted(expected['members']),
                'Notices of %s differ from its pinned manifest' % component)
        require({row['nestedArchiveSha256'] for row in found} == {expected['nestedArchiveSha256']}, 'Component tarball differs from its pin: ' + component)
        require(notice_listing_sha256(found, prefix) == expected['listingSha256'], 'Notice bytes of %s differ from its pinned manifest' % component)


def check_consumed_file(item):
    if item['type'] == 'symlink':
        return item['targetMatches'] is True
    require(('imageSha256' in item) != ('observedSha256' in item), 'Consumed file needs exactly one of an image or a traced identity')
    if 'observedSha256' in item:
        require(item.get('observedBy') == 'consumer trace', 'Observed consumed file is not attributed to a consumer trace')
    identical = item.get('imageSha256', item.get('observedSha256')) == item['debMemberSha256']
    require(item['byteIdentical'] is identical, 'Consumed file byte-match outcome contradicts its hashes')
    return identical


# --------------------------------------------------------- operator steps

def download(url, limit):
    request = urllib.request.Request(url, headers={'User-Agent': 'gcc12-attestation/1'})
    with urllib.request.urlopen(request, timeout=300) as response:
        data = response.read(limit + 1)
        declared = response.headers.get('Content-Length')
    require(len(data) <= limit, 'Download exceeds its limit: ' + url)
    if declared is not None and declared.isdigit() and len(data) < int(declared):
        # The connection closed before the declared body arrived: a failed transfer, not changed bytes.
        raise http.client.IncompleteRead(data, int(declared) - len(data))
    return data


def fetch(url, target, limit):
    data = download(url, limit)
    with open(target, 'xb') as handle:
        handle.write(data)
    return data


def fetch_pinned(relative, target, limit, pin):
    """First of the archive and its pinned snapshot that serves ``relative``; returns its bytes and the requested URL.

    Only a failed transfer moves on to the snapshot. Bytes that differ from
    the pin are refused, not replaced by another copy. Redirects are followed
    (snapshot.debian.org answers with one), so the URL returned is the one
    requested, not necessarily the one that served the bytes.
    """
    failures = []
    for url in archive_urls(relative):
        try:
            data = download(url, limit)
        except (OSError, http.client.HTTPException) as error:
            failures.append('%s (%s)' % (url, getattr(error, 'code', None) or getattr(error, 'reason', None) or error))
            continue
        require(identity(data) == pin, '%s from %s differs from its signed pin' % (relative, url))
        with open(target, 'xb') as handle:
            handle.write(data)
        return data, url
    raise Refused('Neither the archive nor its snapshot served %s: %s' % (relative, '; '.join(failures)))


def image_layers(image_archive, spool):
    archive = tarfile.open(image_archive, mode='r:')

    def open_stream(digest):
        return archive.extractfile(archive.getmember('blobs/sha256/' + digest))

    def open_blob(digest):
        return open_stream(digest).read(LIMITS['notice'])
    return verify_image_export(open_blob, open_stream, archive.extractfile('index.json').read(), spool)


def build_view(layers, keep):
    view = ImageView()
    for index, layer in enumerate(layers):
        view.apply_layer(index, layer['path'], keep)
    return view


def keep_image_body(path):
    return (path in ('/var/lib/dpkg/status', '/var/lib/dpkg/diversions', ARCHIVE_KEYRING['path'])
            or path.startswith('/etc/dpkg/dpkg.cfg.d/')
            or (path.startswith('/var/lib/dpkg/info/') and path.endswith('.list'))
            or path.startswith('/var/lib/dpkg/alternatives/'))


def image_inventory(image_archive, spool):
    meta, layers = image_layers(image_archive, spool)
    view = build_view(layers, keep_image_body)
    status = view.entries['/var/lib/dpkg/status']
    installed = dpkg_installed(status['body'].decode('utf-8'))
    lists = {}
    for key, row in installed.items():
        entry = view.entries.get(list_file_name(row))
        require(entry is not None and entry['type'] == 'file', 'Missing dpkg list for ' + row['package'])
        lists[key] = [line for line in entry['body'].decode('utf-8').split('\n') if line]
    meta['layers'] = [{k: layer[k] for k in ('digest', 'bytes', 'diffId')} for layer in layers]
    meta['dpkgStatus'] = {'path': '/var/lib/dpkg/status', 'bytes': status['bytes'], 'sha256': status['sha256']}
    return meta, layers, view, installed, lists


def acquire(arguments):
    root = Path(arguments.output)
    root.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as spool:
        meta, layers, view, installed, lists = image_inventory(arguments.image_archive, spool)
    in_release = fetch(IN_RELEASE['snapshotFileUrl'], root / 'InRelease', 1024**2)
    require(identity(in_release) == {'bytes': IN_RELEASE['bytes'], 'sha256': IN_RELEASE['sha256']}, 'InRelease differs from its pin')
    # Transport only: the unauthenticated cleartext selects the by-hash URLs;
    # verify re-checks every binding against gpgv's authenticated output.
    text = in_release.decode('utf-8').split('\n\n', 1)[1].split('\n-----BEGIN PGP SIGNATURE-----', 1)[0]
    release = parse_release(text, IN_RELEASE['date'])
    manifest = {'indexes': {}, 'archives': {}, 'source': {}}
    for path in INDEXES:
        pin = release['sha256Rows'][path + '.xz']
        _, url = fetch_pinned(index_relative(path, pin['sha256']), root / (path.replace('/', '_') + '.xz'), LIMITS['index'], pin)
        manifest['indexes'][path] = url
    packages_text = lzma.decompress((root / 'main_binary-amd64_Packages.xz').read_bytes()).decode('utf-8')
    sources_text = lzma.decompress((root / 'main_source_Sources.xz').read_bytes()).decode('utf-8')
    wanted = sorted({row['package'] for row in installed.values() if row['source'] == SOURCE_PACKAGE} | set(GLIBC_TRANSACTION_GCC12) | {'gcc-12-base'})
    (root / 'archives').mkdir()
    for package in wanted:
        stanza = select_stanza(packages_text, package, SOURCE_VERSION, ARCHITECTURE)
        data = fields(stanza)
        _, url = fetch_pinned(data['Filename'], root / 'archives' / data['Filename'].rsplit('/', 1)[1], LIMITS['archive'],
                              {'bytes': int(data['Size']), 'sha256': data['SHA256']})
        manifest['archives'][package] = url
    source_stanza = select_stanza(sources_text, SOURCE_PACKAGE, SOURCE_VERSION, kind='Package')
    data, rows = source_files(source_stanza)
    (root / 'source').mkdir()
    for name, pin in sorted(rows.items()):
        _, url = fetch_pinned(data['Directory'] + '/' + name, root / 'source' / name, LIMITS['archive'], pin)
        manifest['source'][name] = url
    with open(root / 'acquisition.json', 'x') as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write('\n')


def run_gpgv(input_directory, name, scratch, label):
    """The pinned image's gpgv with its archive keyring; network none, read-only."""
    input_directory = Path(input_directory).resolve()
    output = (scratch / ('gpgv-' + label)).resolve()
    output.mkdir(mode=0o777)
    os.chmod(output, 0o777)
    command = ['docker', 'run', '--rm', '--pull=never', '--platform', 'linux/amd64', '--network', 'none', '--read-only',
               '--tmpfs', '/tmp:rw,size=16m', '--cpus', '1', '--memory', '512m', '--pids-limit', '64',
               '-v', str(input_directory) + ':/inputs:ro', '-v', str(output) + ':/output',
               '--entrypoint', '/usr/bin/gpgv', IMAGE,
               '--homedir', '/tmp', '--keyring', ARCHIVE_KEYRING['path'], '--status-fd', '1', '--output', '/output/clear', '/inputs/' + name]
    result = subprocess.run(command, capture_output=True, timeout=120)
    require(len(result.stdout) + len(result.stderr) <= LIMITS['statusOutput'], 'gpgv output exceeds its limit')
    clear = output / 'clear'
    return result.returncode, result.stdout.decode('utf-8', 'replace'), clear.read_bytes() if clear.is_file() else None


def verify(arguments):
    downloads = Path(arguments.downloads)
    scratch = Path(arguments.scratch)
    scratch.mkdir(mode=0o700)
    acquisition = json.loads((downloads / 'acquisition.json').read_text())

    # Image as data: layers spooled to scratch, dpkg database, archive keyring.
    (scratch / 'layers').mkdir()
    meta, layers, view, installed, lists = image_inventory(arguments.image_archive, scratch / 'layers')
    require({row['package'] for row in installed.values() if row['source'] == SOURCE_PACKAGE} == set(IMAGE_GCC12_PACKAGES),
            'Installed gcc-12 packages differ from the pinned image inventory')
    keyring_raw = view.entries[ARCHIVE_KEYRING['path']]['body']
    assert_archive_keyring(keyring_raw)
    keys = openpgp_keys(keyring_raw)

    # Signed release with the image's gpgv, plus the signature-mutation control.
    in_release = (downloads / 'InRelease').read_bytes()
    require(identity(in_release) == {'bytes': IN_RELEASE['bytes'], 'sha256': IN_RELEASE['sha256']}, 'InRelease differs from its pin')
    inputs = scratch / 'release-inputs'
    inputs.mkdir()
    (inputs / 'InRelease').write_bytes(in_release)
    require(b'Origin: Debian' in in_release, 'InRelease lacks the mutation anchor')
    (inputs / 'InRelease.changed').write_bytes(in_release.replace(b'Origin: Debian', b'Origin: Xebian', 1))
    code, status, clear = run_gpgv(inputs, 'InRelease', scratch, 'original')
    signatures = assert_signatures(parse_gpgv_status(status, code))
    signing_keys = assert_keyring_relations(keys, signatures)
    changed_code, changed_status, _ = run_gpgv(inputs, 'InRelease.changed', scratch, 'changed')
    restored_code, _, restored = run_gpgv(inputs, 'InRelease', scratch, 'restored')
    control = assert_mutation_control(changed_code, changed_status, restored_code)
    require(restored == clear, 'Restored verification produced different cleartext')
    release = parse_release(clear.decode('utf-8'), IN_RELEASE['date'])

    # Indexes bound by hash in that same InRelease.
    index_rows, texts = [], {}
    for path in INDEXES:
        compressed = (downloads / (path.replace('/', '_') + '.xz')).read_bytes()
        canonical = bounded_decompress(compressed, lzma.open, LIMITS['index'])
        row = index_binding(release, path, identity(compressed), identity(canonical))
        require(acquisition['indexes'][path] in archive_urls(index_relative(path, row['compressed']['sha256'])), path + ' was acquired from another URL')
        row['compressed']['url'] = index_url(path, row['compressed']['sha256'])
        row['compressed']['acquiredFrom'] = acquisition['indexes'][path]
        index_rows.append(row)
        texts[path] = canonical.decode('utf-8')

    # Consumer inventory against the image filesystem.
    owners = owners_by_physical_path(view, installed, lists)
    config_paths = sorted(path for path, row in view.entries.items() if path.startswith('/etc/dpkg/dpkg.cfg.d/') and row['type'] == 'file')
    excluded, path_rules = dpkg_path_filter([view.entries[path]['body'].decode('utf-8') for path in config_paths])
    meta['dpkgPathFilter'] = {'files': [{'path': path, 'bytes': view.entries[path]['bytes'], 'sha256': view.entries[path]['sha256'],
                                         'text': view.entries[path]['body'].decode('utf-8')} for path in config_paths],
                              'rules': path_rules}
    consumers, consumed, child_edges, elf_cache = [], {}, {}, {}

    def owner_of(physical):
        rows = owners.get(physical, [])
        require(len(rows) <= 1, 'Path owned by more than one package: ' + physical)
        if not rows:
            return None
        row = installed[(rows[0]['package'], rows[0]['architecture'])]
        return dict(rows[0], version=row['version'], source=row['source'], sourceVersion=row['sourceVersion'])

    def note_path(physical, consumer, via, kind):
        owner = owner_of(physical)
        entry = view.entries.get(physical)
        if owner is not None and owner['source'] == SOURCE_PACKAGE:
            consumed.setdefault((owner['package'], owner['architecture'], owner['listedPath']), {'consumers': set(), 'kinds': set()})
            consumed[(owner['package'], owner['architecture'], owner['listedPath'])]['consumers'].add(consumer)
            consumed[(owner['package'], owner['architecture'], owner['listedPath'])]['kinds'].add(kind)
        else:
            key = physical
            edge = child_edges.setdefault(key, {'path': physical, 'type': entry['type'] if entry else 'absent', 'kind': kind,
                                                 'owner': None if owner is None else {k: owner[k] for k in ('package', 'architecture', 'version', 'source', 'sourceVersion')},
                                                 'consumers': set(), 'via': set()})
            if entry is not None and entry['type'] == 'file':
                edge.update(bytes=entry['bytes'], sha256=entry['sha256'])
            if entry is not None and entry['type'] == 'symlink':
                edge['linkname'] = entry['linkname']
            registration = view.entries.get('/var/lib/dpkg/alternatives/' + physical.rsplit('/', 1)[1])
            if owner is None and registration is not None and registration['type'] == 'file':
                edge['alternativesRegistration'] = {'path': '/var/lib/dpkg/alternatives/' + physical.rsplit('/', 1)[1], 'bytes': registration['bytes'],
                                                    'sha256': registration['sha256'], 'text': registration['body'].decode('utf-8')}
            edge['consumers'].add(consumer)
            edge['via'].add(via)
        return owner

    def brief(owner):
        return owner and {k: owner[k] for k in ('package', 'source', 'version')}

    def hops_of(hops, consumer, via, kind, register):
        chain = []
        for hop in hops:
            hop_physical = view.resolve_parent(hop['path'])
            owner = note_path(hop_physical, consumer, via, kind) if register else owner_of(hop_physical)
            chain.append({'path': hop['path'], 'physicalPath': hop_physical, 'linkname': hop['linkname'], 'owner': brief(owner)})
        return chain

    def walk_executable(invocation, consumer, register=True):
        """Resolve an entry point; only a recipe- or record-named one registers consumption."""
        physical, hops = view.resolve(invocation)
        chain = hops_of(hops, consumer, invocation, 'symlink-on-executed-path', register)
        entry = view.entries.get(physical)
        require(entry is not None and entry['type'] == 'file', 'Executed path does not resolve to a regular file: ' + invocation)
        owner = note_path(physical, consumer, invocation, 'executed') if register else owner_of(physical)
        libraries = load_closure(physical, consumer, register)
        return {'invocation': invocation, 'symlinkHops': chain, 'resolvedPath': physical, 'bytes': entry['bytes'], 'sha256': entry['sha256'],
                'owner': brief(owner), 'loadedLibraries': libraries}

    def load_closure(physical, consumer, register):
        found, queue, order = set(), [physical], []
        while queue:
            current = queue.pop(0)
            dynamic = elf_cache.get(current)
            if dynamic is None:
                dynamic = elf_dynamic(read_image_file(layers, view, current))
                elf_cache[current] = dynamic
            requests = [(dynamic['interpreter'], [dynamic['interpreter']])] if dynamic['interpreter'] else []
            requests += [(name, [posix_join(directory, name) for directory in dynamic['runpath'] + list(LIBRARY_DIRECTORIES)]) for name in dynamic['needed']]
            for name, candidates in requests:
                path, hops, requested = None, [], None
                for candidate in candidates:
                    resolved, candidate_hops = view.resolve(candidate)
                    if resolved in view.entries and view.entries[resolved]['type'] == 'file':
                        path, hops, requested = resolved, candidate_hops, candidate
                        break
                require(path is not None, 'Unresolvable dependency %s of %s' % (name, current))
                if path in found:
                    continue
                found.add(path)
                chain = hops_of(hops, consumer, current, 'symlink-on-loaded-path', register)
                owner = note_path(path, consumer, current, 'loaded') if register else owner_of(path)
                order.append({'name': name, 'requestedPath': requested, 'path': path, 'bytes': view.entries[path]['bytes'],
                              'sha256': view.entries[path]['sha256'], 'symlinkHops': chain, 'owner': brief(owner)})
                if name != dynamic['interpreter']:
                    queue.append(path)
        return order

    for row in CONSUMERS:
        entries = [walk_executable(invocation, row['id']) for invocation in row['entryPoints']]
        item = {k: row[k] for k in ('id', 'records', 'filesystem', 'runRetained', 'basis')}
        item['executedEntryPoints'] = entries
        item['candidateEntryPoints'] = [walk_executable(invocation, row['id'], register=False) for invocation in row.get('candidateEntryPoints', [])]
        item['sourceBuiltInputs'] = row.get('sourceBuiltInputs', [])
        item['transactionPackages'] = row.get('transactionPackages', [])
        consumers.append(item)
    shadow = [path for path in ('/usr/local/bin/cc', '/usr/local/bin/gcc', '/usr/local/bin/g++', '/usr/local/sbin/cc') if path in view.entries]
    require(not shadow, 'Image has a /usr/local compiler entry that shadows /usr/bin: ' + ', '.join(shadow))

    # Node profile pins reused: resolved drivers and compiler programs.
    node_pins = json.loads((Path(arguments.repository) / 'scripts/producer-qualification/node-original.v1.json').read_text())['tools']
    node_matches = []
    for pin in node_pins:
        if pin['role'] in NODE_PIN_ROLES:
            physical, _ = view.resolve(pin['invocation'])
            entry = view.entries[physical]
            require(physical == pin['canonicalPath'] and entry['bytes'] == pin['bytes'] and entry['sha256'] == pin['sha256'],
                    'Image file differs from the Node profile pin ' + pin['role'])
            node_matches.append({'role': pin['role'], 'canonicalPath': physical, 'bytes': pin['bytes'], 'sha256': pin['sha256'], 'imageMatchesPin': True})

    image_gcc = {row['package'] for row in installed.values() if row['source'] == SOURCE_PACKAGE}
    for row in installed.values():
        if row['source'] == SOURCE_PACKAGE:
            require(row['version'] == SOURCE_VERSION and row['architecture'] == ARCHITECTURE, 'Image gcc-12 package has another version: ' + row['package'])

    # Every archive is authenticated before selection, so the files a traced
    # consumer opened can be mapped to authenticated members.
    archives, authenticated = {}, {}
    for name in sorted(image_gcc | set(GLIBC_TRANSACTION_GCC12) | {'gcc-12-base'}):
        stanza = select_stanza(texts[INDEXES[0]], name, SOURCE_VERSION, ARCHITECTURE)
        filename = fields(stanza)['Filename']
        raw = (downloads / 'archives' / filename.rsplit('/', 1)[1]).read_bytes()
        data, members = verify_binary_against_stanza(stanza, raw, name, SOURCE_VERSION, ARCHITECTURE)
        archives[name] = {'raw': raw, 'members': members}
        require(acquisition['archives'][name] in archive_urls(filename), name + ' was acquired from another URL')
        member_files = []
        for listed, member in sorted(members.items()):
            if member['type'] == 'file':
                physical = view.resolve_parent(listed)
                row = {'path': physical, 'bytes': member['bytes'], 'sha256': member['sha256']}
                if physical != listed:
                    row['listedPath'] = listed
                member_files.append(row)
        authenticated[name] = {'stanza': stanza, 'filename': filename, 'raw': raw, 'members': members,
                               'memberFiles': sorted(member_files, key=lambda row: row['path'])}
    listings = {name: member_listing_sha256(value['memberFiles']) for name, value in sorted(authenticated.items())}
    if arguments.print_member_listings:
        print(json.dumps(listings, indent=4, sort_keys=True))
        return None
    require(listings == MEMBER_LISTING_SHA256, 'Member listings differ from the pinned MEMBER_LISTING_SHA256')
    shells = [{'package': name, 'installedInImage': name in image_gcc, 'memberFiles': value['memberFiles']}
              for name, value in sorted(authenticated.items())]
    traces = []
    original_receipt = replay_u14_bundle(arguments.u14_intake, arguments.u14_source or arguments.repository)
    for spec in arguments.consumer_trace:
        consumer_id, _, relative = spec.partition('=')
        matches = [row for row in CONSUMERS if row['id'] == consumer_id]
        require(len(matches) == 1 and relative and consumer_id not in [row['consumer'] for row in traces],
                'A consumer trace names an unknown or repeated consumer: ' + consumer_id)
        trace = traced_consumer_row(matches[0], relative, (Path(arguments.repository) / relative).read_bytes(), shells, original_receipt)
        traces.append(trace)
        if consumer_id == U14_CONSUMER:
            next(row for row in consumers if row['id'] == consumer_id)['runRetained'] = True
    for trace in traces:
        if not trace['complete']:
            # A trace that does not count stays in the record as a diagnostic only.
            continue
        for child in trace['childFiles']:
            for opener in child['openers']:
                note_path(child['path'], trace['consumer'], opener, 'traced-executed' if child['exec'] else 'traced-opened')
        for item in trace['tracedFiles']:
            use = consumed.setdefault((item['package'], ARCHITECTURE, item['listedPath']), {'consumers': set(), 'kinds': set()})
            use['consumers'].add(trace['consumer'])
            use['kinds'].add('traced-executed' if item['exec'] else 'traced-opened')
            use.setdefault('observedSha256', set()).add(item['observedSha256'])

    # Packages: selected (own a consumed file), notice link targets,
    # installed but unconsumed-so-far, and consumer transaction members.
    selected_names = {key[0] for key in consumed}
    roles = {}
    for name in sorted(image_gcc | set(GLIBC_TRANSACTION_GCC12) | {'gcc-12-base'}):
        if name in selected_names:
            roles[name] = 'selected'
        elif name == 'gcc-12-base':
            roles[name] = 'notice-link-target'
        elif name in image_gcc:
            roles[name] = 'installed-consumption-unresolved'
        else:
            roles[name] = 'consumer-transaction-consumption-unresolved'
    package_rows = []
    for name, role in roles.items():
        stanza, filename, raw, members = (authenticated[name][key] for key in ('stanza', 'filename', 'raw', 'members'))
        row = {'package': name, 'version': SOURCE_VERSION, 'architecture': ARCHITECTURE, 'source': SOURCE_PACKAGE, 'role': role,
               'filename': filename, 'url': ARCHIVE_ROOT + filename, 'acquiredFrom': acquisition['archives'][name], 'bytes': len(raw), 'sha256': sha256(raw),
               'signedIndex': INDEXES[0], 'stanza': stanza, 'stanzaSha256': stanza_sha256(stanza), 'controlMatchesStanza': True,
               'installedInImage': name in image_gcc}
        if name in image_gcc:
            key = (name, ARCHITECTURE)
            compared = reconcile_installed(view, lists[key], members, excluded)
            present = [c for c in compared if not c.get('absentByDpkgPathExclude')]
            row['imageComparison'] = {'regularFiles': sum(1 for c in present if c['type'] == 'file'),
                                      'symlinks': sum(1 for c in present if c['type'] == 'symlink'),
                                      'absentByDpkgPathExclude': sorted(c['path'] for c in compared if c.get('absentByDpkgPathExclude')),
                                      'allPresentByteIdenticalAndTargetsMatch': True}
        row['memberFiles'] = authenticated[name]['memberFiles']
        row['consumedFiles'] = []
        for (package, architecture, listed), use in sorted(consumed.items()):
            if package == name:
                if name in image_gcc:
                    item = compare_installed_file(view, listed, members)
                else:
                    item = traced_transaction_file(view, listed, members, use.get('observedSha256', set()))
                item['consumers'] = sorted(use['consumers'])
                item['use'] = sorted(use['kinds'])
                row['consumedFiles'].append(item)
        row['consumerEdges'] = sorted({c for item in row['consumedFiles'] for c in item['consumers']})
        if role == 'consumer-transaction-consumption-unresolved':
            row['consumerEdges'] = sorted(c['id'] for c in CONSUMERS if name in c.get('transactionPackages', []))
        row['tracedNotOpenedBy'] = traced_not_opened(row, traces, CONSUMERS)
        package_rows.append(row)

    # Notices of each archive, following doc directory links into the
    # authenticated link-target archive.
    for row in package_rows:
        row['notice'] = package_notice(row['package'], archives)

    # Source: descriptor through the signed Sources stanza, then tarballs
    # through the descriptor, then notices and the recipe.
    source_stanza = select_stanza(texts[INDEXES[1]], SOURCE_PACKAGE, SOURCE_VERSION, kind='Package')
    data, rows = source_files(source_stanza)
    dsc_name = SOURCE_PACKAGE + '_' + SOURCE_VERSION + '.dsc'
    dsc_raw = (downloads / 'source' / dsc_name).read_bytes()
    require(identity(dsc_raw) == rows[dsc_name], 'Descriptor differs from its signed Sources stanza')
    descriptor_rows = dsc_rows(dsc_raw)
    require({k: v for k, v in rows.items() if k != dsc_name} == descriptor_rows, 'Descriptor and Sources stanza list different archives')
    source_archives, source_notices, recipe = source_evidence(descriptor_rows, lambda name: (downloads / 'source' / name).read_bytes(), acquisition['source'])
    for archive in source_archives:
        relative = data['Directory'] + '/' + archive['name']
        require(archive['url'] in archive_urls(relative), archive['name'] + ' was acquired from another URL')
        archive['acquiredFrom'], archive['url'] = archive['url'], ARCHIVE_ROOT + relative
    require(acquisition['source'][dsc_name] in archive_urls(data['Directory'] + '/' + dsc_name), dsc_name + ' was acquired from another URL')

    resolved = {(trace['consumer'], key) for trace in traces for key in trace['resolves']}
    unresolved = [{'consumer': row['id'], 'input': key, 'reason': reason} for row in CONSUMERS for key, reason in row['unresolved']
                  if (row['id'], key) not in resolved]
    for trace in traces:
        unresolved += [{'consumer': trace['consumer'], 'input': 'traced-content:' + problem['path'], 'reason': problem['reason']}
                       for problem in trace['problems']]
        if not trace['complete']:
            continue
        for child in trace['childFiles']:
            edge = child_edges[child['path']]
            if edge['owner'] is None:
                unresolved.append({'consumer': trace['consumer'], 'input': 'traced-owner:' + child['path'],
                                   'reason': 'The toolchain opened this file, which the image package database does not own; the consumer transaction installed it.'})
            elif (child['observedBytes'], child['observedSha256']) != (edge.get('bytes'), edge.get('sha256')):
                unresolved.append({'consumer': trace['consumer'], 'input': 'traced-child-content:' + child['path'],
                                   'reason': ('The bytes the toolchain opened were not hashed to the image file of its owner, '
                                              'or the file was also opened for writing in that container.')})
        unresolved += [{'consumer': trace['consumer'], 'input': 'traced-invocation:' + name,
                        'reason': 'A GCC 12 program was invoked by this name; the symlink chain from it to the executed file is not recorded.'}
                       for name in trace['unrecordedInvocations']]
    unresolved.append(dict(SOURCE_NOTICE_GAP))
    for row in package_rows:
        if row['role'].endswith('consumption-unresolved'):
            unresolved.append({'consumer': ', '.join(row['consumerEdges']) or 'image', 'input': 'package:' + row['package'],
                               'reason': PACKAGE_GAP_REASON})
    requirements = {
        'indexesBoundInSameSignedInRelease': {'state': 'verified'},
        'inReleaseVerifiedWithArchiveKeyringAndAssertedFingerprints': {'state': 'verified'},
        'selectedArchivesAndDescriptorMatchSignedStanzas': {'state': 'verified'},
        'consumedFilesByteIdenticalAndSymlinksResolved': (
            {'state': 'verified', 'scope': 'gcc-12-owned files reached by recipe-invoked entry points or opened in a traced consumer run; child-edge files are compared by their own producers, not here.'}
            if all(item['targetMatches'] if item['type'] == 'symlink' else item['byteIdentical'] for row in package_rows for item in row['consumedFiles'])
            and not any(trace['problems'] for trace in traces)
            else {'state': 'not-verified', 'reason': 'A consumed file does not match its authenticated archive member.'}),
        'sourceArchivesMatchDescriptorBeforeRead': {'state': 'verified'},
        'completeNoticesOfSelectedPackagesAndSource': {'state': 'not-verified', 'reason': 'Package notices are extracted for every archive authenticated here, but the selected package set is incomplete, and source notices are enumerated by file name only, not reconciled with license headers inside source files.'},
        'consumerInventoryResolved': {'state': 'not-verified', 'reason': 'Consumers without a complete trace of their original run have no retained record of the headers read, the objects linked or, for some, the executed compiler.'},
        'a02DependencyClosed': a02_requirement((Path(arguments.repository) / PLAN_PATH).read_text()),
    }
    record = {
        'schemaVersion': SCHEMA_VERSION,
        'profile': PROFILE,
        'scope': 'Publisher attestation of Debian bookworm GCC 12 binary packages and their source for Gate A A04. Not a source build, reproduction or historical byte equality.',
        'classification': 'publisher-attested',
        'classificationMeaning': 'The producer is on the publisher-attested path; the attestation is attained only when classificationAttained (equal to a04Closed) is true.',
        'classificationAttained': False,
        'sourceBuildClaimed': False,
        'reproductionClaimed': False,
        'historicalByteEqualityClaimed': False,
        'observedAt': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
        'verifier': dict(running_verifier(arguments.repository), path=VERIFIER_PATH),
        'selectionRule': {'document': 'docs/GATE-A-CLOSURE-PLAN.md', 'paragraph': 'GCC 12 selection for A04', 'pullRequest': 223, 'mergedAtObservation': False},
        'operatorExecution': {
            'trust': 'explicit --operator-trust-execution CLI step',
            'programsRunInContainer': ['/usr/bin/gpgv'],
            'image': IMAGE, 'network': 'none', 'rootFilesystemReadonly': True, 'inputsReadonly': True,
            'gccOrProjectCodeExecuted': False, 'packagesInstalled': False, 'maintainerScriptsRun': False,
            'imageRunToDeriveOwnership': False, 'describedAsSandboxed': False,
        },
        'archiveKeyring': dict(ARCHIVE_KEYRING, source='pinned image layer data', signingKeys=signing_keys),
        'developerKeyringUsed': False,
        'signedRelease': dict(IN_RELEASE, origin=release['origin'], label=release['label'], suite=release['suite'], codename=release['codename'],
                              version=release['version'], signatures=signatures, fingerprintsAsserted=True, gpgvExitCode=code, mutationControl=control),
        'indexes': index_rows,
        'image': dict(meta, reference=IMAGE),
        'nodeProfilePinsReused': node_matches,
        'packages': package_rows,
        'source': {'package': SOURCE_PACKAGE, 'version': SOURCE_VERSION, 'signedIndex': INDEXES[1], 'sourcesStanza': source_stanza,
                   'sourcesStanzaSha256': stanza_sha256(source_stanza), 'directory': data['Directory'],
                   'dsc': {'name': dsc_name, 'bytes': len(dsc_raw), 'sha256': sha256(dsc_raw), 'url': ARCHIVE_ROOT + data['Directory'] + '/' + dsc_name,
                           'acquiredFrom': acquisition['source'][dsc_name],
                           'authenticatedBy': 'signed Sources stanza', 'developerSignatureRelied': False},
                   'archives': source_archives, 'recipe': recipe},
        'sourceNotices': source_notices,
        'consumers': consumers,
        'consumerTraces': traces,
        'childEdges': [child_edge_row(edge) for _, edge in sorted(child_edges.items())],
        'unresolvedInputs': unresolved,
        'publisherAttestations': [],
        'requirements': requirements,
        'a04Closed': False,
        'gateAComplete': False,
    }
    record['a04Closed'] = not unresolved and all(v['state'] == 'verified' for v in requirements.values())
    record['classificationAttained'] = record['a04Closed']
    check_record(record)
    cross_check(record, arguments.repository, original_receipt)
    output = Path(arguments.record)
    with open(output, 'x') as handle:
        json.dump(record, handle, indent=2)
        handle.write('\n')
    return record


def running_verifier(repository):
    """Identity of the executing verifier, which must equal the repository copy it reports."""
    running = Path(os.path.realpath(__file__)).read_bytes()
    require(running == (Path(repository) / VERIFIER_PATH).read_bytes(), 'Running verifier differs from the repository copy')
    return identity(running)


def child_edge_row(edge):
    row = dict(edge, consumers=sorted(edge['consumers']), via=sorted(edge['via']))
    row['archiveComparison'] = CHILD_ARCHIVE_COMPARISON
    owner = edge['owner']
    if owner is None:
        row['producerRecord'] = None
        row['producerBinding'] = ('not in the image; installed by the consumer transaction, whose package database is not retained here' if edge['type'] == 'absent'
                                  else 'not owned by any package; dpkg alternatives registration recorded where present')
    else:
        row['producerRecord'] = CHILD_PRODUCER_RECORDS.get((owner['source'], owner['sourceVersion']))
        row['producerBinding'] = ('same source and version as that producer record; byte equality with its output is not claimed'
                                  if row['producerRecord'] else 'no producer record for this source and version in the repository')
    return row


def check_against_in_release(record, raw):
    """Derive both index bindings from the hash-pinned InRelease instead of trusting the record's copy."""
    require(identity(raw) == {'bytes': IN_RELEASE['bytes'], 'sha256': IN_RELEASE['sha256']}, 'InRelease differs from its pin')
    text = raw.decode('utf-8').split('\n\n', 1)[1].split('\n-----BEGIN PGP SIGNATURE-----', 1)[0]
    release = parse_release(text, IN_RELEASE['date'])
    for row in record['indexes']:
        expected = index_binding(release, row['path'], {k: row['compressed'][k] for k in ('bytes', 'sha256')}, {k: row['canonical'][k] for k in ('bytes', 'sha256')})
        require(row['inReleaseLines'] == expected['inReleaseLines'], row['path'] + ' lines differ from the pinned InRelease')
    return True


def cross_check(record, root, original_receipt=None, *, public_only=False):
    """Bind the record to the repository records it reuses, and refuse a stale verifier."""
    root = Path(root)
    verifier = running_verifier(root)
    historical = sha256(json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')) == HISTORICAL_ATTESTATION_SHA256
    require(record['verifier'] == dict(verifier, path=VERIFIER_PATH) or historical,
            'Record was produced by a different verifier revision')
    require(record['requirements']['a02DependencyClosed'] == a02_requirement((root / PLAN_PATH).read_text()),
            'A02 dependency differs from the closure plan ledger')
    by_id = {row['id']: row for row in CONSUMERS}
    for trace in record['consumerTraces']:
        relative = trace['observation']['path']
        require(relative.startswith('docs/measurements/') and '..' not in relative.split('/'), 'Trace observation outside docs/measurements: ' + relative)
        raw = (root / relative).read_bytes()
        require(identity(raw) == {key: trace['observation'][key] for key in ('bytes', 'sha256')}, 'Trace observation differs from its record pin: ' + relative)
        require(traced_consumer_row(by_id[trace['consumer']], relative, raw, record['packages'], original_receipt,
                                   public_only=public_only) == trace,
                'Traced consumption of %s differs from its observation' % trace['consumer'])
    catalog = json.loads((root / 'scripts/producer-qualification/c-producer-profiles.v1.json').read_text())
    pins = {row['file']: row for row in catalog['commonInputs']}
    in_release = pins['apt-lists/deb.debian.org_debian_dists_bookworm_InRelease']
    require({'bytes': in_release['bytes'], 'sha256': in_release['sha256']} == {'bytes': IN_RELEASE['bytes'], 'sha256': IN_RELEASE['sha256']}, 'InRelease pin differs from the C producer catalog')
    profile = catalog['profiles']['gcc-12']
    by_name = {row['file'].rsplit('/', 1)[1]: row for row in profile['files']}
    for archive in [record['source']['dsc']] + record['source']['archives']:
        pin = by_name[archive['name']]
        require((pin['bytes'], pin['sha256']) == (archive['bytes'], archive['sha256']), archive['name'] + ' differs from the C producer catalog')
    rules = [row for row in profile['originalProducerRules'] if row['member'] == 'debian/rules']
    require(len(rules) == 1 and (rules[0]['bytes'], rules[0]['sha256']) == (record['source']['recipe']['bytes'], record['source']['recipe']['sha256']), 'Recipe differs from the C producer catalog')
    captured = {row['member']: row for row in profile['capturedOriginalNotices']}
    for notice in record['sourceNotices']:
        if notice['member'] in captured:
            require((captured[notice['member']]['bytes'], captured[notice['member']]['sha256']) == (notice['bytes'], notice['sha256']), notice['member'] + ' differs from the captured notice')
    check_transaction_pins(record, catalog)
    tools = {pin['role']: pin for pin in json.loads((root / 'scripts/producer-qualification/node-original.v1.json').read_text())['tools']}
    check_node_pins(record, tools)
    retained = [row for row in json.loads((root / 'scripts/producer-qualification/binutils.v1.json').read_text())['inputOrigins']['aptIndexes']
                if row['inReleaseUrl'] == IN_RELEASE['url']]
    require(len(retained) == 1, 'No retained bookworm Packages binding')
    packages_index = record['indexes'][0]
    require({k: packages_index['canonical'][k] for k in ('bytes', 'sha256')} == retained[0]['canonicalPackagesPayload']
            and {k: packages_index['compressed'][k] for k in ('bytes', 'sha256')} == {k: retained[0]['downloadedPackagesXz'][k] for k in ('bytes', 'sha256')},
            'Packages index differs from the independently retained bookworm binding')
    notices = {(row['archive'], row['member']) for row in record['sourceNotices']}
    for row in profile['capturedOriginalNotices']:
        require((row['archive'], row['member']) in notices, 'Captured source notice is missing: ' + row['member'])
    identity_record = json.loads((root / 'scripts/producer-qualification/binutils-image-identity.v1.json').read_text())
    manifest_raw = base64.b64decode(identity_record['manifest']['base64'])
    config_raw = base64.b64decode(identity_record['config']['base64'])
    require(sha256(manifest_raw) == IMAGE_MANIFEST_SHA256 and sha256(config_raw) == IMAGE_CONFIG_SHA256, 'Retained image manifest or config bytes differ from their pins')
    manifest = json.loads(manifest_raw)
    diff_ids = json.loads(config_raw)['rootfs']['diff_ids']
    require([(row['digest'], row['size']) for row in manifest['layers']] == [(row['digest'], row['bytes']) for row in record['image']['layers']],
            'Image layers differ from the pinned manifest')
    require(diff_ids == [row['diffId'] for row in record['image']['layers']], 'Image layer diff IDs differ from the pinned config')
    for edge in record['childEdges']:
        if edge['producerRecord']:
            document = check_referenced_record(root, edge['producerRecord'])
            check_producer_names(document, edge['owner'], edge['producerRecord'])
    for consumer, expected in zip(record['consumers'], CONSUMERS):
        require(consumer['records'] == expected['records'] and consumer['sourceBuiltInputs'] == expected.get('sourceBuiltInputs', []),
                'Consumer references differ from the fixed consumer list for ' + consumer['id'])
        for name in consumer['records']:
            check_referenced_record(root, name)
        for item in consumer['sourceBuiltInputs']:
            check_referenced_record(root, item['producerRecord'])
    return True


def field_at(document, path):
    """Value at a field path (keys and list indexes), or a sentinel when any step is missing."""
    for step in path:
        if isinstance(step, int):
            if not isinstance(document, list) or not -len(document) <= step < len(document):
                return MISSING
        elif not isinstance(document, dict) or step not in document:
            return MISSING
        document = document[step]
    return document


MISSING = object()


def check_referenced_record(root, reference, identities=None):
    """A referenced record exists and still carries the identity fields it is referenced for."""
    identities = REFERENCED_RECORD_IDENTITIES if identities is None else identities
    require(reference in identities, 'Referenced record has no pinned identity: ' + reference)
    path, _, fragment = reference.partition('#')
    target = Path(root) / path
    require(target.is_file(), 'Missing referenced record ' + reference)
    document = json.loads(target.read_text())
    if fragment:
        require(field_at(document, tuple(fragment.split('.'))) is not MISSING, 'Referenced record lacks ' + reference)
    for field, expected in identities[reference].items():
        require(field_at(document, field) == expected, 'Referenced record %s differs from its identity at %s' % (reference, '.'.join(map(str, field))))
    return document


def check_transaction_pins(record, catalog):
    """Each transaction consumer's own C producer profile pins exactly its gcc-12 packages, as recorded."""
    rows = {row['package']: row for row in record['packages']}
    prefix = 'scripts/producer-qualification/c-producer-profiles.v1.json#profiles.'
    for consumer in record['consumers']:
        if not consumer.get('transactionPackages'):
            continue
        profiles = [name[len(prefix):] for name in consumer['records'] if name.startswith(prefix)]
        require(len(profiles) == 1, 'Transaction consumer is not bound to one C producer profile: ' + consumer['id'])
        pins = {}
        for row in catalog['profiles'][profiles[0]]['files']:
            if row.get('version') == SOURCE_VERSION and row.get('architecture') == ARCHITECTURE:
                require(row['package'] not in pins, 'Profile %s pins %s more than once' % (profiles[0], row['package']))
                pins[row['package']] = row
        require(sorted(pins) == sorted(consumer['transactionPackages']),
                'Transaction packages of %s differ from its profile %s' % (consumer['id'], profiles[0]))
        for name, pin in sorted(pins.items()):
            row = rows.get(name)
            require(row is not None and (pin['bytes'], pin['sha256'], pin['packageRecordSha256']) == (row['bytes'], row['sha256'], row['stanzaSha256']),
                    '%s differs from the transaction pin of profile %s' % (name, profiles[0]))


def check_producer_names(document, owner, reference):
    """A child producer record names the source and version of the package that owns the edge."""
    named = False
    if 'sourcePackage' in document or 'sourceVersion' in document:
        require((document.get('sourcePackage'), document.get('sourceVersion')) == (owner['source'], owner['sourceVersion']),
                'Child producer record %s names another source or version' % reference)
        named = True
    if 'selectedProfile' in document:
        require(document['selectedProfile'] == 'original-debian-%s-%s-build-v1' % (owner['source'], owner['sourceVersion']),
                'Child producer record %s selects another profile' % reference)
        named = True
    require(named, 'Child producer record %s names no source and version' % reference)


def check_node_pins(record, tools):
    """Every Node tool pin this record resolves is compared with the image file it resolved, in both places."""
    require(sorted(row['role'] for row in record['nodeProfilePinsReused']) == sorted(NODE_PIN_ROLES), 'Node profile pins are not all reused')
    observed, resolved_by = {}, {}

    def note(path, size, digest):
        observed.setdefault(path, (size, digest))
        require(observed[path] == (size, digest), 'Image file identity differs between entries at ' + path)
    for package in record['packages']:
        for item in package['consumedFiles']:
            if item['type'] == 'file' and 'imageSha256' in item:
                note(item['physicalPath'], item['bytes'], item['imageSha256'])
    for consumer in record['consumers']:
        for entry in consumer['executedEntryPoints'] + consumer['candidateEntryPoints']:
            note(entry['resolvedPath'], entry['bytes'], entry['sha256'])
            resolved_by.setdefault(entry['invocation'], set()).add(entry['resolvedPath'])
            for library in entry['loadedLibraries']:
                note(library['path'], library['bytes'], library['sha256'])
                resolved_by.setdefault(library['requestedPath'], set()).add(library['path'])
    for row in record['nodeProfilePinsReused']:
        pin = tools[row['role']]
        require((pin['canonicalPath'], pin['bytes'], pin['sha256']) == (row['canonicalPath'], row['bytes'], row['sha256']), row['role'] + ' differs from the Node profile pin')
        require(observed.get(pin['canonicalPath']) == (pin['bytes'], pin['sha256']), row['role'] + ' pin differs from the image file evidence')
        require(resolved_by.get(pin['invocation'], {pin['canonicalPath']}) == {pin['canonicalPath']},
                row['role'] + ' invocation resolves to another file than the Node profile pin')
        require(pin['invocation'] in resolved_by, row['role'] + ' pin is not reached by any entry point or loaded library in the record')


def read_image_file(layers, view, physical):
    entry = view.entries[physical]
    require(entry['type'] == 'file', 'Not a regular image file: ' + physical)
    with tarfile.open(layers[entry['layer']]['path'], mode='r:') as archive:
        for member in archive:
            if normalize(member.name) == physical and member.isfile():
                body = archive.extractfile(member).read()
                require(sha256(body) == entry['sha256'], 'Image file changed between reads')
                return body
            if normalize(member.name) == physical and member.islnk():
                return read_image_file_from_layer(layers[entry['layer']]['path'], normalize(member.linkname), entry)
    raise Refused('Image file not found in its layer: ' + physical)


def read_image_file_from_layer(tar_path, path, entry):
    with tarfile.open(tar_path, mode='r:') as archive:
        for member in archive:
            if normalize(member.name) == path and member.isfile():
                body = archive.extractfile(member).read()
                require(sha256(body) == entry['sha256'], 'Image file changed between reads')
                return body
    raise Refused('Hard link target missing: ' + path)


def source_evidence(descriptor_rows, read_archive, urls, recipe_pin=RECIPE_PIN):
    """Each archive is matched to the authenticated .dsc before any member is read."""
    archives, notices, recipe = [], [], None
    for name in sorted(descriptor_rows):
        raw = authenticate_source_archive(name, read_archive(name), descriptor_rows)
        archives.append({'name': name, 'bytes': len(raw), 'sha256': sha256(raw), 'url': urls[name],
                         'dscRow': descriptor_rows[name], 'matchedBeforeRead': True})
        if name.endswith('.debian.tar.xz'):
            members = tar_members(raw, 'xz')
            for member in DEBIAN_NOTICES:
                row = members.get('/' + member)
                require(row is not None and row['type'] == 'file', 'Missing source notice ' + member)
                notices.append({'archive': name, 'member': member, 'bytes': row['bytes'], 'sha256': row['sha256']})
            rules = members.get('/' + recipe_pin['member'])
            require(rules is not None and (rules['bytes'], rules['sha256']) == (recipe_pin['bytes'], recipe_pin['sha256']), 'debian/rules differs from its pin')
            recipe = dict(recipe_pin, archive=name)
        elif name.endswith('.orig.tar.gz'):
            notices.extend(upstream_notices(name, raw))
    require(recipe is not None, 'No debian tarball in the descriptor')
    return archives, notices, recipe


def package_notice(package, archives, budget=8):
    """copyright of an authenticated archive, following doc directory links."""
    chain, current, directory = [], package, '/usr/share/doc/' + package
    while True:
        budget -= 1
        require(budget >= 0, 'Notice link chain too long')
        members = archives.get(current)
        require(members is not None, 'Notice link target archive %s is not authenticated' % current)
        members = members['members']
        row = members.get(directory)
        if row is not None and row['type'] == 'symlink':
            target = row['linkname']
            require('/' not in target.strip('/'), 'Unexpected doc link target ' + target)
            chain.append({'archive': current, 'member': directory, 'type': 'symlink', 'linkname': target})
            current, directory = target.strip('/'), '/usr/share/doc/' + target.strip('/')
            continue
        copyright = members.get(directory + '/copyright')
        require(copyright is not None and copyright['type'] == 'file', 'No copyright in authenticated archive ' + current)
        chain.append({'archive': current, 'member': directory + '/copyright', 'type': 'file', 'bytes': copyright['bytes'], 'sha256': copyright['sha256']})
        return {'archivePackage': current, 'linkChain': chain}


def upstream_notices(name, raw):
    """Upstream COPYING* files from the orig tarball, including a nested upstream tarball."""
    found = []
    outer = tar_members(raw, 'gz', keep=lambda path: path.endswith(('.tar.xz', '.tar.gz', '.tar.bz2')))
    direct = {path: row for path, row in outer.items() if row['type'] == 'file' and is_notice_file(path)}
    for path, row in sorted(direct.items()):
        found.append({'archive': name, 'member': path.lstrip('/'), 'bytes': row['bytes'], 'sha256': row['sha256']})
    nested = [(path, row) for path, row in outer.items() if row['type'] == 'file' and 'body' in row and path.endswith(('.tar.xz', '.tar.gz', '.tar.bz2'))]
    for path, row in sorted(nested):
        compression = {'.xz': 'xz', '.gz': 'gz', '.bz2': 'bz2'}[path[path.rindex('.'):]]
        inner = tar_members(row['body'], compression, keep=None)
        for member, data in sorted(inner.items()):
            if data['type'] == 'file' and is_notice_file(member):
                found.append({'archive': name, 'nestedArchive': path.lstrip('/'), 'nestedArchiveSha256': row['sha256'],
                              'member': path.lstrip('/') + '/' + member.lstrip('/'), 'bytes': data['bytes'], 'sha256': data['sha256']})
    return found


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check-record')
    check.add_argument('record')
    check.add_argument('--repository')
    check.add_argument('--in-release', help='hash-pinned bookworm InRelease to derive both index bindings from')
    for name in ('acquire', 'verify'):
        command = commands.add_parser(name)
        command.add_argument('--operator-trust-execution', action='store_true')
        command.add_argument('--image-archive', required=True)
    commands.choices['acquire'].add_argument('--output', required=True)
    commands.choices['verify'].add_argument('--downloads', required=True)
    commands.choices['verify'].add_argument('--scratch', required=True)
    commands.choices['verify'].add_argument('--record', required=True)
    commands.choices['verify'].add_argument('--repository', required=True)
    commands.choices['verify'].add_argument('--print-member-listings', action='store_true',
                                            help='print the member-listing pins derived from the authenticated archives and stop')
    commands.choices['verify'].add_argument('--consumer-trace', action='append', default=[],
                                            help='CONSUMER_ID=REPOSITORY_RELATIVE_OBSERVATION from the documented trace intake')
    for name in ('check-record', 'verify'):
        commands.choices[name].add_argument('--u14-intake',
                                            help='directory with both u14 archives and same-attempt GitHub metadata')
        commands.choices[name].add_argument('--u14-source',
                                            help='clean checkout at the original run head for private native replay')
    arguments = parser.parse_args(argv)
    try:
        if arguments.command in ('verify', 'check-record'):
            require(arguments.u14_source is None or arguments.u14_intake is not None, '--u14-source requires --u14-intake')
        if arguments.command == 'check-record':
            require(arguments.repository or arguments.u14_intake is None,
                    '--u14-intake requires --repository')
            record = json.loads(Path(arguments.record).read_text())
            summary = check_record(record)
            if arguments.repository:
                has_u14 = any(trace['consumer'] == U14_CONSUMER for trace in record['consumerTraces'])
                require(has_u14 or arguments.u14_intake is None,
                        '--u14-intake requires a u14 trace in the record')
                receipt = replay_u14_bundle(arguments.u14_intake, arguments.u14_source or arguments.repository)
                summary['repositoryCrossCheck'] = cross_check(record, arguments.repository, receipt, public_only=receipt is None)
                summary['u14OriginalReceiptCheck'] = ('verified' if receipt is not None else 'unavailable') if has_u14 else 'not-applicable'
            if arguments.in_release:
                summary['inReleaseCheck'] = check_against_in_release(record, Path(arguments.in_release).read_bytes())
            print(json.dumps(summary, sort_keys=True))
            return 0
        if not arguments.operator_trust_execution:
            raise Refused('acquire and verify need --operator-trust-execution; project data and tool arguments cannot grant it')
        if arguments.command == 'acquire':
            acquire(arguments)
        else:
            record = verify(arguments)
            if record is None:
                return 0
            print(json.dumps({'a04Closed': record['a04Closed'], 'packages': len(record['packages']), 'unresolved': len(record['unresolvedInputs'])}))
        return 0
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
