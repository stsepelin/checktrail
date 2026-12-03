"""Publisher-signature join of the consumed Temurin 8 and 25 binaries (Gate A A09, rows J7 and J8).

Temurin 8u504-b01 and 25.0.4+7 keep their ``source-built`` classification:
their retained source builds are recorded elsewhere, and no measured budget
exhaustion or operator exception makes them eligible for the plan's
``publisher-attested`` classification. Ruling R-JV2 still requires the binaries
consumers actually used to be joined to their publisher. This module records
that join through Adoptium's detached OpenPGP signatures.

Three subcommands:

* ``check-record RECORD`` is data-only. It re-checks the committed record's
  internal consistency; ``--repository`` also binds it to the repository pins
  and records it reuses.
* ``acquire`` downloads the Adoptium key, the selected archives with their
  signatures, checksum files, publisher metadata and SBOMs, and the pinned
  ``eclipse-temurin`` image index, manifests, configs and layers.
* ``verify`` runs ``gpgv`` on every signature with a fresh home directory and
  reads every archive and image layer as data.

``acquire`` and ``verify`` require ``--operator-trust-execution``. Nothing here
runs ``java`` or any project code; ``gpgv`` is the only program run, and it is
not described as a sandbox.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

SCHEMA_VERSION = 1
PROFILE = 'temurin-consumed-binary-publisher-signature-v1'
VERIFIER_PATH = 'scripts/producer-qualification/temurin-attestation.py'
HELPER_PATH = 'scripts/producer-qualification/dotnet-sdk10-attestation.py'
USER_AGENT = 'temurin-attestation/1'

_spec = importlib.util.spec_from_file_location('dotnet_sdk10_attestation_helpers', Path(__file__).resolve().parent / 'dotnet-sdk10-attestation.py')
H = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(H)

Refused = H.Refused
require = H.require
canonical_digest = H.canonical_digest

KEY = {
    'url': 'https://packages.adoptium.net/artifactory/api/gpg/key/public',
    'primaryFingerprint': '3B04D753C9050D9A5D343F39843C48A565F8F04B',
    'subkeyFingerprints': ['45B0F08FF61F64C1C1F61E173F4A517504A9CD61'],
}
KEY_FILE = {'bytes': 1793, 'sha256': 'a46d5d3ab75c3c86dddf1bfd2957a067a24b1c6b2d2ed2bc69294bf970c5160b'}
# Independent copies whose fingerprints are compared; they are never the keyring.
KEY_CROSS_SOURCES = (
    'https://keys.openpgp.org/vks/v1/by-fingerprint/3B04D753C9050D9A5D343F39843C48A565F8F04B',
    'https://keyserver.ubuntu.com/pks/lookup?op=get&options=mr&search=0x3B04D753C9050D9A5D343F39843C48A565F8F04B',
)

RELEASES = {
    'jdk8u504-b01': {'repository': 'adoptium/temurin8-binaries', 'publishedAt': '2026-08-25T08:14:42Z'},
    'jdk-25.0.4+7': {'repository': 'adoptium/temurin25-binaries', 'publishedAt': '2026-07-27T17:54:20Z'},
}
ARCHIVES = {
    'jdk8-aarch64-linux': {
        'row': 'J7', 'release': 'jdk8u504-b01', 'name': 'OpenJDK8U-jdk_aarch64_linux_hotspot_8u504b01.tar.gz',
        'sbom': 'OpenJDK8U-sbom_aarch64_linux_hotspot_8u504b01.json', 'root': 'jdk8u504-b01/',
        'bytes': 102617391, 'sha256': '57b7ed8af9d48542bb49ff7894448040b17bea0a48b41677d11ecaec6129768d',
        'role': 'compiler of the scala-asm and diff-utils reconstructions',
        'summary': {'entries': 489, 'byType': {'directory': 82, 'file': 405, 'symlink': 2},
                    'manifestSha256': 'd9ee70f03a0340b2b1c3d909670468dbe8be3a9fa02fb16e58db25f65d30583e'},
        'notices': {'count': 8, 'sha256': '2dff29337495a0fec66a87c66fc96e441fa3af76473e40dfaa6779d348e76bea'},
    },
    'jdk25-aarch64-alpine': {
        'row': 'J8', 'release': 'jdk-25.0.4+7', 'name': 'OpenJDK25U-jdk_aarch64_alpine-linux_hotspot_25.0.4_7.tar.gz',
        'sbom': 'OpenJDK25U-sbom_aarch64_alpine-linux_hotspot_25.0.4_7.json', 'root': 'jdk-25.0.4+7/',
        'bytes': 139141228, 'sha256': '3d1c5c7877e320c2cff8154cfca9af948089912b6efc6123bb21726b7055bc62',
        'role': 'JDK of the arm64 eclipse-temurin image variant',
        'summary': {'entries': 482, 'byType': {'directory': 86, 'file': 191, 'symlink': 205},
                    'manifestSha256': 'ff002b7638a64bb1136785436f9a7cb9d97a10d6d64b705b7e23f22b2c66990c'},
        'notices': {'count': 256, 'sha256': 'da589a0b34eae68f78f527fd83c45c466bd2a93640ec82735081a3d5f82d046b'},
    },
    'jdk25-x64-alpine': {
        'row': 'J8', 'release': 'jdk-25.0.4+7', 'name': 'OpenJDK25U-jdk_x64_alpine-linux_hotspot_25.0.4_7.tar.gz',
        'sbom': 'OpenJDK25U-sbom_x64_alpine-linux_hotspot_25.0.4_7.json', 'root': 'jdk-25.0.4+7/',
        'bytes': 140331098, 'sha256': 'c6f3e9f975c130169283363bf0ef2fc55f45c36eacc909141ffa7189cd7bdcb7',
        'role': 'JDK of the amd64 eclipse-temurin image variant',
        'summary': {'entries': 483, 'byType': {'directory': 86, 'file': 192, 'symlink': 205},
                    'manifestSha256': '10ad8729a2f06483676d7c786ed9dcbe92b3ab9dbc23555f2fcba6bea80414ac'},
        'notices': {'count': 256, 'sha256': '47fff5c504fad5d65180e53d63d0abbb9e2dbcddb3d1837ffb9e7c8dec1fb066'},
    },
}

SOURCE_RECORDS = {
    'J7': {'path': 'docs/measurements/temurin8-original-producer-2026-11-17.json', 'release': 'jdk8u504-b01',
           'sourceRepository': 'https://github.com/adoptium/jdk8u.git', 'tag': 'jdk8u504-b01_adopt',
           'commit': '1358e1b273e29392787e6feb32732304befaf1da'},
    'J8': {'path': 'docs/measurements/temurin25-original-producer-2026-11-17.json', 'release': 'jdk-25.0.4+7',
           'sourceRepository': 'https://github.com/adoptium/jdk25u.git', 'tag': 'jdk-25.0.4+7_adopt',
           'commit': 'a2ce02c38bc995274bb0599ce507849c1f8eccac'},
}
RECIPE = {'repository': 'https://github.com/adoptium/temurin-build.git', 'commit': 'e6ba7dec3d07654074559310376a3ae89da5f4ac'}

IMAGE_REPOSITORY = 'docker.io/library/eclipse-temurin'
REGISTRY = 'https://registry-1.docker.io/v2/library/eclipse-temurin/'
TOKEN_URL = 'https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/eclipse-temurin:pull'
IMAGE_INDEX = 'sha256:541729c21f9308a68cebbe5a0627e4cd465dfe8980fc03bac0b2feaee57daafd'
IMAGE_PLATFORMS = {
    'amd64': {'manifest': 'sha256:bdc24637366981ba82fc079777d683151ceff444f5eb37b4598bdb2a8051e6ae', 'archive': 'jdk25-x64-alpine',
              'config': 'sha256:16c00f1e63f58c319388247132af12f08d903da754e78647d5aa81400b5042a5', 'layers': 5,
              'layerChainSha256': '1c9191e04a6dfcd714167da4095ad69f9faf170e0eb7c5f6da9ea9eeb146fe12'},
    'arm64': {'manifest': 'sha256:683dab10d3ee670e9899e4f9bfa5bd88cf2b8e2e899b774e79a4b6d3e7399fc9', 'archive': 'jdk25-aarch64-alpine',
              'config': 'sha256:248eca6fc1a36c9c4e313908525ab65ca49b54a567476e0330209a9eaaa360ec', 'layers': 5,
              'layerChainSha256': '44b6be7e44633b7aa0802c2e557c6ccfe54bf49fff4ad0fb01fc878500a08114'},
}
IMAGE_ROOT = 'opt/java/openjdk/'
# The image recipe deletes this member after extracting the signed archive.
RECIPE_REMOVED = ('lib/src.zip',)
RECIPE_REMOVAL_TEXT = 'rm -f /tmp/openjdk.tar.gz ${JAVA_HOME}/lib/src.zip'
MANIFEST_ACCEPT = ', '.join(('application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json',
                             'application/vnd.oci.image.manifest.v1+json', 'application/vnd.docker.distribution.manifest.v2+json'))

# Repository pins of files consumers read from a consumed archive.
PIN_SETS = {
    'jdk8-scala-asm-compiler': {'path': 'docs/measurements/artifact-identities-2026-10-21/scala-asm-independent-class-build.json',
                                'json': 'selectedSdkFiles', 'archive': 'jdk8-aarch64-linux', 'count': 6},
    'jdk25-toolchain': {'path': 'src/jvm-toolchain-pins.ts', 'array': 'jvmToolchainPins', 'archive': 'jdk25-aarch64-alpine', 'count': 4},
}
# Records that name the consumed JDK 8 archive by URL, size or SHA-256.
JDK8_REFERENCES = (
    'docs/measurements/artifact-identities-2026-10-21/scala-asm-independent-class-build.json',
    'docs/measurements/artifact-identities-2026-10-21/scala-asm-inputs/jdk8-release.sha256.txt',
    'docs/measurements/diff-utils-original-producer-2026-11-16.json',
)

NOTICE_NAME = re.compile(r'^(LICEN[CS]E|COPYING|NOTICE|ASSEMBLY_EXCEPTION|THIRD_PARTY_README|ADDITIONAL_LICENSE_INFO)([._-].*)?$', re.I)

# Notice files each archive must hold as regular files; the inventory records every notice entry.
REQUIRED_NOTICES = {
    'jdk8-aarch64-linux': ('ASSEMBLY_EXCEPTION', 'LICENSE', 'NOTICE', 'THIRD_PARTY_README', 'release'),
    'jdk25-aarch64-alpine': ('NOTICE', 'legal/java.base/ASSEMBLY_EXCEPTION', 'legal/java.base/LICENSE', 'release'),
    'jdk25-x64-alpine': ('NOTICE', 'legal/java.base/ASSEMBLY_EXCEPTION', 'legal/java.base/LICENSE', 'release'),
}

# Private receipts verify writes; the record binds exactly one identity for each.
PRIVATE_RECEIPTS = ('gpgv-status.json', 'image-views.json', 'archive-entries.json', 'acquisition.json')

LIMITS = {'metadata': 8 * 1024**2, 'archive': 512 * 1024**2, 'layer': 512 * 1024**2, 'statusOutput': 64 * 1024}

REQUIREMENTS = (
    'consumedArchivesPinnedBySizeAndSha256',
    'publisherSignatureOverConsumedArchivesWithPinnedKey',
    'consumedFilesMatchSignedArchives',
    'sourceReleaseAndRecipeReference',
    'noticeInventoryRecorded',
)
# Obligations of rows J7 and J8 that this record does not address; they stay open.
REMAINING_ROW_OBLIGATIONS = (
    'Reconcile each archive notice inventory with the corresponding source release notices.',
    'Join the child edges of each source build (boot JDKs, compilers, generator JDKs, external JARs).',
    'R-JV1: the JDK that produced the published Scala and scala-asm artifacts is not established by this record.',
)
CLASSIFICATION_REASON = ('Plan section 2a admits the publisher-attested classification only after a measured budget exhaustion or an explicit '
                         'operator exception. Neither exists for Temurin 8u504-b01 or 25.0.4+7, and both keep retained source-built facets. '
                         'Ruling R-JV2 still requires the consumed publisher binaries to be joined by publisher signature or byte equality; '
                         'this record supplies the publisher-signature join only.')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def identity(data):
    return {'bytes': len(data), 'sha256': sha256(data)}


def file_identity(path):
    digest, size = hashlib.sha256(), 0
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
            size += len(chunk)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def asset_url(archive_id, name):
    spec = ARCHIVES[archive_id]
    release = RELEASES[spec['release']]
    return 'https://github.com/%s/releases/download/%s/%s' % (release['repository'], urllib.parse.quote(spec['release']), name)


def release_api(release):
    return 'https://api.github.com/repos/%s/releases/tags/%s' % (RELEASES[release]['repository'], urllib.parse.quote(release))


def is_notice(member):
    """The root ``release`` file, everything under ``legal/``, and notice-named files at any depth."""
    return member == 'release' or member.startswith('legal/') or NOTICE_NAME.match(member.rsplit('/', 1)[-1]) is not None


def notice_inventory(entries):
    """Every notice entry of an archive: regular files by identity, symbolic links by target."""
    rows = []
    for name, row in sorted(entries.items()):
        if row['type'] == 'directory' or not is_notice(name):
            continue
        require(row['type'] in ('file', 'symlink'), 'Notice entry of an unexpected type: ' + name)
        rows.append({'member': name, 'bytes': row['bytes'], 'sha256': row['sha256']} if row['type'] == 'file'
                    else {'member': name, 'symlink': row['linkname']})
    return rows


# ---------------------------------------------------------------- acquire

def download(url, target, limit, headers=None):
    request = urllib.request.Request(url, headers=dict({'User-Agent': USER_AGENT}, **(headers or {})))
    try:
        response = urllib.request.urlopen(request, timeout=600)
    except urllib.error.HTTPError as error:
        require(error.code == 404, 'Unexpected HTTP status %d for %s' % (error.code, url))
        return {'url': url, 'httpStatus': 404}
    digest, size = hashlib.sha256(), 0
    with response, open(target, 'xb') as handle:
        for chunk in iter(lambda: response.read(1024 * 1024), b''):
            size += len(chunk)
            require(size <= limit, 'Download exceeds its limit: ' + url)
            digest.update(chunk)
            handle.write(chunk)
        return {'url': url, 'httpStatus': response.status, 'effectiveUrl': H.stable_url(response.geturl()), 'file': Path(target).name,
                'bytes': size, 'sha256': digest.hexdigest()}


def acquire(arguments):
    root = Path(arguments.output)
    root.mkdir(mode=0o700)
    rows = {}

    def get(key, url, name, limit, headers=None):
        rows[key] = download(url, root / name, limit, headers)
        require(rows[key]['httpStatus'] == 200, 'Missing publisher input: ' + url)
        return rows[key]

    get('key', KEY['url'], 'adoptium-key.asc', LIMITS['metadata'])
    for index, url in enumerate(KEY_CROSS_SOURCES):
        get('keyCrossSource:%d' % index, url, 'key-cross-source-%d.asc' % index, LIMITS['metadata'])
    for release in sorted(RELEASES):
        get('release:' + release, release_api(release), 'release-' + release + '.json', LIMITS['metadata'],
            {'Accept': 'application/vnd.github+json'})
    for archive_id, spec in sorted(ARCHIVES.items()):
        get('archive:' + archive_id, asset_url(archive_id, spec['name']), spec['name'], LIMITS['archive'])
        for suffix in ('.sig', '.sha256.txt', '.json'):
            get('archive%s:%s' % (suffix, archive_id), asset_url(archive_id, spec['name'] + suffix), spec['name'] + suffix, LIMITS['metadata'])
        get('sbom:' + archive_id, asset_url(archive_id, spec['sbom']), spec['sbom'], LIMITS['metadata'])
        get('sbom.sig:' + archive_id, asset_url(archive_id, spec['sbom'] + '.sig'), spec['sbom'] + '.sig', LIMITS['metadata'])
    token = json.loads(urllib.request.urlopen(urllib.request.Request(TOKEN_URL, headers={'User-Agent': USER_AGENT}), timeout=60).read())['token']
    auth = {'Authorization': 'Bearer ' + token}
    index = get('imageIndex', REGISTRY + 'manifests/' + IMAGE_INDEX, 'image-index.json', LIMITS['metadata'], dict(auth, Accept=MANIFEST_ACCEPT))
    require(index['sha256'] == IMAGE_INDEX[7:], 'Image index differs from its digest')
    for platform, spec in sorted(IMAGE_PLATFORMS.items()):
        manifest = get('imageManifest:' + platform, REGISTRY + 'manifests/' + spec['manifest'], 'image-manifest-' + platform + '.json',
                       LIMITS['metadata'], dict(auth, Accept=MANIFEST_ACCEPT))
        require(manifest['sha256'] == spec['manifest'][7:], 'Image manifest differs from its digest: ' + platform)
        value = json.loads((root / manifest['file']).read_text())
        get('imageConfig:' + platform, REGISTRY + 'blobs/' + value['config']['digest'], 'image-config-' + platform + '.json', LIMITS['metadata'], auth)
        for layer in value['layers']:
            get('imageLayer:' + layer['digest'], REGISTRY + 'blobs/' + layer['digest'], 'image-layer-' + layer['digest'][7:] + '.tar.gz',
                LIMITS['layer'], auth)
    with open(root / 'acquisition.json', 'x') as handle:
        json.dump({'acquiredAt': now(), 'downloads': rows}, handle, indent=2, sort_keys=True)
        handle.write('\n')


# ----------------------------------------------------------------- verify

def gpgv_version():
    result = subprocess.run(['gpgv', '--version'], capture_output=True, timeout=60)
    require(result.returncode == 0, 'gpgv is not available')
    return result.stdout.decode('utf-8', 'replace').splitlines()[0]


def run_gpgv(home, keyring, signature, data, receipts, label):
    result = subprocess.run(['gpgv', '--homedir', str(home), '--keyring', str(keyring), '--status-fd', '1', str(signature), str(data)],
                            capture_output=True, timeout=1800)
    require(len(result.stdout) + len(result.stderr) <= LIMITS['statusOutput'], 'gpgv output exceeds its limit')
    receipts[label] = {'status': result.stdout.decode('utf-8', 'replace'), 'exitCode': result.returncode}
    return H.parse_gpgv_status(result.stdout.decode('utf-8', 'replace'), result.returncode)


def signature_row(home, keyring, signature, data, asset, receipts, label, control_scratch=None):
    raw = Path(signature).read_bytes()
    facts = H.signature_facts(raw)
    row = dict(identity(raw), releaseAssetDigest=asset['digest'], facts=facts,
               gpgv=run_gpgv(home, keyring, signature, data, receipts, label))
    require(row['gpgv']['result'] != 'VALIDSIG' or row['gpgv']['signingFingerprint'] in KEY['subkeyFingerprints'] + [KEY['primaryFingerprint']],
            label + ': signed by a key outside the pinned key')
    row['fingerprintAsserted'] = True
    if control_scratch is not None:
        changed = Path(control_scratch) / ('changed-' + Path(data).name)
        shutil.copyfile(data, changed)
        with open(changed, 'r+b') as handle:
            handle.seek(-1, os.SEEK_END)
            last = handle.read(1)
            handle.seek(-1, os.SEEK_END)
            handle.write(bytes([last[0] ^ 0x01]))
        row['mutationControl'] = {'changed': run_gpgv(home, keyring, signature, changed, receipts, label + ':changed'),
                                  'restored': run_gpgv(home, keyring, signature, data, receipts, label + ':restored')}
        changed.unlink()
    return row


def release_fields(raw):
    fields = {}
    for line in raw.decode('utf-8', 'replace').splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            fields[key.strip()] = value.strip().strip('"')
    return {key: fields[key] for key in ('JAVA_VERSION', 'FULL_VERSION', 'IMPLEMENTOR', 'IMPLEMENTOR_VERSION', 'OS_NAME', 'OS_ARCH',
                                          'BUILD_SOURCE', 'BUILD_SOURCE_REPO', 'SOURCE', 'LIBC') if key in fields}


def compare_view(view, entries):
    """Archive members (root stripped) against the image's JDK view."""
    identical, differing, absent = 0, [], []
    for name, row in sorted(entries.items()):
        if row['type'] == 'directory':
            continue
        expected = {'type': 'file', 'bytes': row['bytes'], 'sha256': row['sha256']} if row['type'] == 'file' else {'type': row['type'], 'linkname': row['linkname']}
        found = view.get(name)
        if found is None:
            absent.append(name)
        elif found == expected:
            identical += 1
        else:
            differing.append(name)
    image_only = sorted(name for name, row in view.items() if row['type'] != 'directory' and name not in entries)
    return {'archiveMembersCompared': identical + len(differing) + len(absent), 'identical': identical, 'differing': differing,
            'absentFromImage': absent, 'imageOnly': image_only}


def match_pins(pins, entries):
    missing = sorted(path for path in pins if path not in entries)
    differing = sorted(path for path, pin in pins.items() if path in entries and
                       (entries[path].get('sha256') != pin['sha256'] or ('bytes' in pin and entries[path].get('bytes') != pin['bytes'])))
    return {'pins': len(pins), 'matched': len(pins) - len(missing) - len(differing), 'missing': missing, 'differing': differing}


def repository_pin_sets(root):
    root = Path(root)
    sets = {}
    for name, spec in PIN_SETS.items():
        if 'json' in spec:
            value = json.loads((root / spec['path']).read_text())[spec['json']]
            sets[name] = {path: {'sha256': digest} for path, digest in sorted(value.items())}
        else:
            text = (root / spec['path']).read_text()
            body = text.split('export const ' + spec['array'], 1)[1].split('] as const', 1)[0]
            rows = re.findall(r'path:\s*"([^"]+)",\s*bytes:\s*(\d+),\s*sha256:\s*"([0-9a-f]{64})"', body)
            sets[name] = {path: {'bytes': int(size), 'sha256': digest} for path, size, digest in rows}
        require(len(sets[name]) == spec['count'], name + ' pin count differs')
    return sets


def running_verifier(repository):
    root = Path(repository)
    return dict(file_identity(root / VERIFIER_PATH), path=VERIFIER_PATH), dict(file_identity(root / HELPER_PATH), path=HELPER_PATH)


def execution_provenance(repository, verifier_file=None, helper_file=None):
    """Identities of the verifier and helper that actually ran, which must equal the selected repository's copies."""
    ran = (dict(file_identity(verifier_file or __file__), path=VERIFIER_PATH), dict(file_identity(helper_file or H.__file__), path=HELPER_PATH))
    selected = running_verifier(repository)
    require(ran[0] == selected[0], 'The running verifier differs from the selected repository copy')
    require(ran[1] == selected[1], 'The loaded helper differs from the selected repository copy')
    return ran


def checked_index(raw, digest=IMAGE_INDEX):
    """The image index, parsed only after its raw bytes match the pinned digest."""
    require(sha256(raw) == digest[7:], 'Image index differs from its digest')
    return json.loads(raw)


def check_layers(row, spec, label):
    """The ordered layer chain of a variant must be complete and equal to its pinned manifest and config evidence."""
    layers = row.get('layers')
    require(isinstance(layers, list) and len(layers) == spec['layers'] > 0, label + ' layer list is empty or truncated')
    for layer in layers:
        require(sorted(layer) == ['bytes', 'diffId', 'digest'] and re.fullmatch(r'sha256:[0-9a-f]{64}', str(layer['digest']))
                and re.fullmatch(r'sha256:[0-9a-f]{64}', str(layer['diffId'])) and isinstance(layer['bytes'], int) and layer['bytes'] > 0,
                label + ' layer row is malformed')
    require(row['config'] == spec['config'], label + ' config differs from its pin')
    require(canonical_digest(layers) == spec['layerChainSha256'], label + ' layer chain differs from its pinned manifest and config')


def check_notice_entries(row, spec, label):
    """The complete notice inventory must equal the pinned inventory derived from the full archive entry list."""
    for item in row['members']:
        if 'symlink' in item:
            require(sorted(item) == ['member', 'symlink'] and isinstance(item['symlink'], str) and item['symlink'] and not item['symlink'].startswith('/'),
                    label + ' notice link row is malformed')
        else:
            require(sorted(item) == ['bytes', 'member', 'sha256'] and isinstance(item['bytes'], int) and item['bytes'] > 0
                    and re.fullmatch(r'[0-9a-f]{64}', str(item['sha256'])), label + ' notice file row is malformed')
    require(len(row['members']) == spec['notices']['count'] and canonical_digest(row['members']) == spec['notices']['sha256'],
            label + ' notice inventory differs from the complete pinned inventory')


def verify(arguments):
    downloads, scratch, root = Path(arguments.downloads), Path(arguments.scratch), Path(arguments.repository)
    verifier, helper = execution_provenance(root)
    scratch.mkdir(mode=0o700)
    acquisition = json.loads((downloads / 'acquisition.json').read_text())['downloads']
    receipts = {}
    home = scratch / 'gnupg'
    home.mkdir(mode=0o700)
    key_raw = (downloads / 'adoptium-key.asc').read_bytes()
    keyring = scratch / 'adoptium.gpg'
    keyring.write_bytes(H.dearmor(key_raw.decode('ascii')))
    keys = H.openpgp_keys(keyring.read_bytes())
    key = {'url': KEY['url'], 'file': identity(key_raw), 'keys': keys, 'primaryFingerprint': keys[0]['primaryFingerprint'],
           'subkeyFingerprints': keys[0]['subkeyFingerprints'], 'crossSources': []}
    require(key['file'] == KEY_FILE, 'Adoptium key file differs from its pin')
    require([row['primaryFingerprint'] for row in keys] == [KEY['primaryFingerprint']] and key['subkeyFingerprints'] == KEY['subkeyFingerprints'],
            'Adoptium key fingerprints differ from their pins')
    key['fingerprintAsserted'] = True
    for index, url in enumerate(KEY_CROSS_SOURCES):
        raw = (downloads / ('key-cross-source-%d.asc' % index)).read_bytes()
        found = H.openpgp_keys(H.dearmor(raw.decode('ascii')))
        key['crossSources'].append({'url': url, 'file': identity(raw), 'primaryFingerprints': [row['primaryFingerprint'] for row in found],
                                    'subkeyFingerprints': [fp for row in found for fp in row['subkeyFingerprints']], 'usedAsKeyring': False})
    tool = gpgv_version()
    releases = {}
    for release in RELEASES:
        value = json.loads((downloads / ('release-' + release + '.json')).read_text())
        releases[release] = {'tag': value['tag_name'], 'publishedAt': value['published_at'],
                             'assets': {row['name']: {'bytes': row['size'], 'digest': row.get('digest')} for row in value['assets']}}
    archives, entries_by_id, notice_rows = [], {}, {}
    for archive_id, spec in sorted(ARCHIVES.items()):
        assets = releases[spec['release']]['assets']
        path = downloads / spec['name']
        found = file_identity(path)
        checksum = (downloads / (spec['name'] + '.sha256.txt')).read_text().split()
        metadata = file_identity(downloads / (spec['name'] + '.json'))
        pax, entries, kept = H.tar_entries(path, prefix=spec['root'], keep=lambda name: name == 'release', limit=1024**2)
        entries_by_id[archive_id] = entries
        release_raw = kept.get('release', b'')
        require(H.entry_summary(entries) == spec['summary'], archive_id + ' inventory differs from its pin')
        notice_rows[archive_id] = notice_inventory(entries)
        require(len(notice_rows[archive_id]) == spec['notices']['count'] and canonical_digest(notice_rows[archive_id]) == spec['notices']['sha256'],
                archive_id + ' notice inventory differs from its pin')
        row = {
            'id': archive_id, 'row': spec['row'], 'role': spec['role'], 'release': spec['release'],
            'releasePublishedAt': releases[spec['release']]['publishedAt'], 'name': spec['name'], 'url': asset_url(archive_id, spec['name']),
            'bytes': found['bytes'], 'sha256': found['sha256'], 'releaseAssetDigest': assets[spec['name']]['digest'],
            'checksumFile': {'sha256': checksum[0], 'matches': checksum[0] == found['sha256'], 'signed': False},
            'publisherMetadata': dict(metadata, name=spec['name'] + '.json', releaseAssetDigest=assets[spec['name'] + '.json']['digest'], signed=False),
            'summary': H.entry_summary(entries), 'root': spec['root'],
            'releaseFile': dict(identity(release_raw), fields=release_fields(release_raw)),
            'signature': signature_row(home, keyring, downloads / (spec['name'] + '.sig'), path, assets[spec['name'] + '.sig'], receipts,
                                       archive_id, control_scratch=scratch),
            'sbom': {'name': spec['sbom'], 'recordedNotRequired': True,
                     'file': dict(file_identity(downloads / spec['sbom']), releaseAssetDigest=assets[spec['sbom']]['digest']),
                     'signature': signature_row(home, keyring, downloads / (spec['sbom'] + '.sig'), downloads / spec['sbom'],
                                                assets[spec['sbom'] + '.sig'], receipts, archive_id + ':sbom')},
        }
        row['signature']['url'] = row['url'] + '.sig'
        row['publisherSignatureVerified'] = pinned_validsig(row['signature']['gpgv']) and row['signature']['mutationControl']['changed']['result'] == 'BADSIG' \
            and pinned_validsig(row['signature']['mutationControl']['restored'])
        archives.append(row)
    pin_sets = repository_pin_sets(root)
    pins = []
    for name, spec in sorted(PIN_SETS.items()):
        outcome = match_pins(pin_sets[name], entries_by_id[spec['archive']])
        pins.append(dict(outcome, name=name, path=spec['path'], archive=spec['archive'], pinsSha256=canonical_digest(pin_sets[name])))
    dockerfiles = sorted('scripts/' + path.name for path in (root / 'scripts').glob('*.Dockerfile') if IMAGE_INDEX in path.read_text())
    index_raw = (downloads / 'image-index.json').read_bytes()
    index = checked_index(index_raw)
    variants, listing = [], {}
    for platform, spec in sorted(IMAGE_PLATFORMS.items()):
        named = [row for row in index['manifests'] if row['digest'] == spec['manifest']]
        require(len(named) == 1 and named[0]['platform']['architecture'] == platform and named[0]['platform']['os'] == 'linux',
                platform + ' manifest is not the index entry for its platform')
        manifest_raw = (downloads / ('image-manifest-' + platform + '.json')).read_bytes()
        require(sha256(manifest_raw) == spec['manifest'][7:], platform + ' manifest differs from its digest')
        manifest = json.loads(manifest_raw)
        config_raw = (downloads / ('image-config-' + platform + '.json')).read_bytes()
        require(sha256(config_raw) == manifest['config']['digest'][7:] and manifest['config']['digest'] == spec['config'],
                platform + ' config differs from its digest or pin')
        config = json.loads(config_raw)
        diff_ids = config['rootfs']['diff_ids']
        require(len(diff_ids) == len(manifest['layers']), platform + ' layer and diff_id counts differ')
        view, layers = {}, []
        for layer, diff_id in zip(manifest['layers'], diff_ids):
            blob = downloads / ('image-layer-' + layer['digest'][7:] + '.tar.gz')
            require(file_identity(blob) == {'bytes': layer['size'], 'sha256': layer['digest'][7:]}, platform + ' layer differs from its digest')
            require(H.apply_layer(view, blob, root=IMAGE_ROOT) == diff_id, platform + ' layer differs from its config diff_id')
            layers.append({'digest': layer['digest'], 'bytes': layer['size'], 'diffId': diff_id})
        history = ' '.join(row.get('created_by', '') for row in config.get('history', []))
        env = dict(item.split('=', 1) for item in config['config'].get('Env', []))
        comparison = compare_view(view, entries_by_id[spec['archive']])
        listing[platform] = sorted([name, row] for name, row in view.items())
        require(len(layers) == spec['layers'] and canonical_digest(layers) == spec['layerChainSha256'], platform + ' layer chain differs from its pin')
        archive = ARCHIVES[spec['archive']]
        variants.append(dict(comparison, platform=platform, manifest=spec['manifest'], config=manifest['config']['digest'], layers=layers,
                             archive=spec['archive'], imageRoot='/' + IMAGE_ROOT.rstrip('/'), javaVersionEnv=env.get('JAVA_VERSION'),
                             recipeNamesArchive=asset_url(spec['archive'], archive['name']) in history and archive['sha256'] in history,
                             recipeRemovalObserved=RECIPE_REMOVAL_TEXT in history, recipeRemoved=list(RECIPE_REMOVED),
                             viewSha256=canonical_digest(listing[platform])))
    private = Path(arguments.private)
    private.mkdir(mode=0o700, exist_ok=True)
    bound = []
    for name, value in zip(PRIVATE_RECEIPTS, (receipts, listing,
                                              {key: sorted([n, r] for n, r in value.items()) for key, value in entries_by_id.items()},
                                              acquisition)):
        raw = (json.dumps(value, indent=1, sort_keys=True) + '\n').encode()
        (private / name).write_bytes(raw)
        bound.append(dict(identity(raw), file=name))
    source = []
    for row_id, spec in sorted(SOURCE_RECORDS.items()):
        source.append(dict(row=row_id, release=spec['release'], repository=spec['sourceRepository'], tag=spec['tag'], commit=spec['commit'],
                           recipe=dict(RECIPE), record=dict(file_identity(root / spec['path']), path=spec['path'])))
    record = {
        'schemaVersion': SCHEMA_VERSION, 'profile': PROFILE, 'verifier': verifier, 'helper': helper, 'verifiedAt': now(),
        'classification': 'source-built', 'classificationReason': CLASSIFICATION_REASON, 'consumedBinaryJoin': 'publisher-signature',
        'publisherAttestedClassificationClaimed': False, 'newSourceBuildClaimed': False, 'reproductionClaimed': False,
        'historicalByteEqualityClaimed': False, 'gateAComplete': False,
        'operatorExecution': {'programsRun': ['gpgv'], 'gpgv': tool, 'javaOrProjectCodeExecuted': False, 'describedAsSandboxed': False,
                              'archivesExtractedToDisk': False},
        'key': key, 'archives': archives, 'source': source, 'pins': pins,
        'notices': [{'archive': archive_id, 'members': rows, 'legalMembers': sum(1 for row in rows if row['member'].startswith('legal/'))}
                    for archive_id, rows in sorted(notice_rows.items())],
        'image': {'repository': IMAGE_REPOSITORY, 'index': IMAGE_INDEX, 'indexFile': identity(index_raw), 'dockerfiles': dockerfiles, 'variants': variants},
        'privateReceipts': bound, 'remainingRowObligations': list(REMAINING_ROW_OBLIGATIONS),
    }
    return write_record(record, arguments.record, root)


def write_record(record, path, root):
    """Derive the verdict, then write the record only if both record checks accept it."""
    finish(record)
    check_record(record)
    cross_check(record, root)
    with open(path, 'x') as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write('\n')
    return record


def archive_pinned(row):
    return (row['bytes'] == ARCHIVES[row['id']]['bytes'] and row['sha256'] == ARCHIVES[row['id']]['sha256']
            and row['releaseAssetDigest'] == 'sha256:' + row['sha256'])


def image_matches(row):
    """Every archive member is in the image with the same bytes, except what the image recipe states it removes."""
    return (not row['differing'] and not row['imageOnly'] and row['absentFromImage'] == list(RECIPE_REMOVED) and row['recipeRemovalObserved']
            and row['recipeNamesArchive'])


def source_matches(record):
    sources = {row['row']: row for row in record['source']}
    recorded = all(row['recipe'] == RECIPE and row['tag'] == SOURCE_RECORDS[name]['tag'] and row['commit'] == SOURCE_RECORDS[name]['commit']
                   for name, row in sources.items())
    # The signed archive's own release file must name the recipe commit and its source commit.
    return recorded and all(row['releaseFile']['fields'].get('BUILD_SOURCE') == 'git:' + RECIPE['commit']
                            and row['releaseFile']['fields'].get('SOURCE', '').startswith('.:git:' + SOURCE_RECORDS[row['row']]['commit'][:12])
                            for row in record['archives'])


def notices_present(row):
    return set(REQUIRED_NOTICES[row['archive']]) <= {m['member'] for m in row['members'] if 'sha256' in m}


def evaluate(record):
    """The failed checks, and the requirement states derived from exactly those checks."""
    failed = set()
    failed.update('signature:' + row['id'] for row in record['archives'] if not row['publisherSignatureVerified'])
    failed.update('archive:' + row['id'] for row in record['archives'] if not archive_pinned(row))
    failed.update('pins:' + row['name'] for row in record['pins'] if row['matched'] != row['pins'])
    failed.update('image:' + row['platform'] for row in record['image']['variants'] if not image_matches(row))
    if not source_matches(record):
        failed.add('source')
    if not all(notices_present(row) for row in record['notices']):
        failed.add('notices')
    prefixes = {'consumedArchivesPinnedBySizeAndSha256': ('archive:',), 'publisherSignatureOverConsumedArchivesWithPinnedKey': ('signature:',),
                'consumedFilesMatchSignedArchives': ('pins:', 'image:'), 'sourceReleaseAndRecipeReference': ('source',),
                'noticeInventoryRecorded': ('notices',)}
    states = {name: not any(item.startswith(prefix) for item in failed for prefix in prefix_list) for name, prefix_list in prefixes.items()}
    return states, failed


def finish(record):
    states, failed = evaluate(record)
    record['requirements'] = {name: ({'state': 'verified'} if states[name] else {'state': 'not-verified', 'reason': 'Evidence check failed.'})
                              for name in REQUIREMENTS}
    record['unresolvedInputs'] = [{'id': item, 'reason': 'Check failed; see the matching evidence row.'} for item in sorted(failed)]
    record['consumedBinaryEdgesJoined'] = not failed and all(states.values())


# ----------------------------------------------------------- check-record

def check_gpgv_row(row, label):
    require(row.get('result') in H.GPGV_RESULTS, label + ': unknown gpgv result')
    if row['result'] == 'VALIDSIG':
        require(row.get('exitCode') == 0, label + ': a valid signature needs gpgv exit 0')
    else:
        require(isinstance(row.get('exitCode'), int) and row['exitCode'] != 0, label + ': a bad or unverifiable signature cannot have gpgv exit 0')


def pinned_validsig(row):
    return (row.get('result') == 'VALIDSIG' and row.get('exitCode') == 0
            and row.get('primaryFingerprint') == KEY['primaryFingerprint']
            and row.get('signingFingerprint') in KEY['subkeyFingerprints'] + [KEY['primaryFingerprint']])


def check_signature(row, label):
    check_gpgv_row(row['gpgv'], label)
    require(row['releaseAssetDigest'] == 'sha256:' + row['sha256'], label + ': signature differs from its release asset digest')
    require(row['fingerprintAsserted'] is True, label + ': signer fingerprint was recorded but not asserted')
    if row['gpgv']['result'] == 'VALIDSIG':
        require(pinned_validsig(row['gpgv']), label + ': a valid signature does not name the pinned publisher key')
        facts = row['facts']
        require(facts['issuerKeyId'] == row['gpgv']['signingFingerprint'][-16:], label + ': signature issuer differs from the verifying key')
        require(facts.get('issuerFingerprint', row['gpgv']['signingFingerprint']) == row['gpgv']['signingFingerprint'],
                label + ': signature issuer fingerprint differs from the verifying key')
        require(row['gpgv'].get('createdAt') == facts['createdAt'], label + ': gpgv and the signature packet disagree on the signature time')


def check_record(record):
    """Structural, data-only re-check of a committed evidence record."""
    require(record.get('schemaVersion') == SCHEMA_VERSION and record.get('profile') == PROFILE, 'Unknown record schema or profile')
    require(record.get('classification') == 'source-built' and record.get('classificationReason') == CLASSIFICATION_REASON,
            'Temurin 8 and 25 keep their source-built classification')
    require(record.get('consumedBinaryJoin') == 'publisher-signature', 'Record joins the consumed binaries by another route')
    require(record.get('publisherAttestedClassificationClaimed') is False, 'No section 2a eligibility exists for a publisher-attested classification')
    for claim in ('newSourceBuildClaimed', 'reproductionClaimed', 'historicalByteEqualityClaimed', 'gateAComplete'):
        require(record.get(claim) is False, 'This record cannot claim ' + claim)
    execution = record['operatorExecution']
    require(execution['programsRun'] == ['gpgv'] and execution['javaOrProjectCodeExecuted'] is False and execution['describedAsSandboxed'] is False
            and execution['archivesExtractedToDisk'] is False, 'Operator execution claims more than gpgv')

    key = record['key']
    require(key['url'] == KEY['url'] and key['file'] == KEY_FILE, 'Key source differs from its pin')
    require(key['primaryFingerprint'] == KEY['primaryFingerprint'] and key['subkeyFingerprints'] == KEY['subkeyFingerprints'],
            'Key fingerprints differ from their pins')
    require([row['primaryFingerprint'] for row in key['keys']] == [KEY['primaryFingerprint']], 'Key block holds another primary key')
    require(key['fingerprintAsserted'] is True, 'Key fingerprint was recorded but not asserted')
    require([row['url'] for row in key['crossSources']] == list(KEY_CROSS_SOURCES), 'Key cross-check sources differ')
    for row in key['crossSources']:
        require(row['usedAsKeyring'] is False and row['primaryFingerprints'] == [KEY['primaryFingerprint']]
                and row['subkeyFingerprints'] == KEY['subkeyFingerprints'], 'A key cross-check source names another key')

    archives = {row['id']: row for row in record['archives']}
    require(sorted(archives) == sorted(ARCHIVES) and len(archives) == len(record['archives']), 'Archive set differs')
    for archive_id, row in archives.items():
        spec = ARCHIVES[archive_id]
        require(row['row'] == spec['row'] and row['release'] == spec['release'] and row['name'] == spec['name']
                and row['url'] == asset_url(archive_id, spec['name']) and row['root'] == spec['root'], archive_id + ' identity differs')
        require(row['releasePublishedAt'] == RELEASES[spec['release']]['publishedAt'], archive_id + ' release date differs')
        require(row['checksumFile']['matches'] is (row['checksumFile']['sha256'] == row['sha256']) and row['checksumFile']['signed'] is False,
                archive_id + ' checksum comparison is inconsistent')
        require(row['publisherMetadata']['signed'] is False, archive_id + ' publisher metadata carries no signature')
        signature = row['signature']
        require(signature['url'] == row['url'] + '.sig', archive_id + ' signature URL differs')
        check_signature(signature, archive_id)
        control = signature['mutationControl']
        check_gpgv_row(control['changed'], archive_id + ' changed')
        check_gpgv_row(control['restored'], archive_id + ' restored')
        verified = (pinned_validsig(signature['gpgv']) and control['changed']['result'] == 'BADSIG' and pinned_validsig(control['restored']))
        require(row['publisherSignatureVerified'] is verified, archive_id + ' signature state differs from its gpgv evidence')
        sbom = row['sbom']
        require(sbom['name'] == spec['sbom'] and sbom['recordedNotRequired'] is True, archive_id + ' SBOM differs')
        check_signature(sbom['signature'], archive_id + ' SBOM')
        require(row['summary'] == spec['summary'], archive_id + ' inventory differs from its pin')
        require(row['releaseFile']['bytes'] > 0, archive_id + ' release file is missing')

    notices = {row['archive']: row for row in record['notices']}
    require(sorted(notices) == sorted(ARCHIVES), 'Notice archives differ')
    for archive_id, row in notices.items():
        members = [item['member'] for item in row['members']]
        require(members == sorted(set(members)) and all(is_notice(name) for name in members), archive_id + ' notice inventory is not a sorted notice set')
        require(row['legalMembers'] == sum(1 for name in members if name.startswith('legal/')), archive_id + ' legal member count differs')
        check_notice_entries(row, ARCHIVES[archive_id], archive_id)
        release = [item for item in row['members'] if item['member'] == 'release']
        require(release and {k: release[0][k] for k in ('bytes', 'sha256')} == {k: archives[archive_id]['releaseFile'][k] for k in ('bytes', 'sha256')},
                archive_id + ' release file differs from the notice inventory')

    sources = {row['row']: row for row in record['source']}
    require(sorted(sources) == sorted(SOURCE_RECORDS) and len(sources) == len(record['source']), 'Source rows differ')
    for row_id, row in sources.items():
        spec = SOURCE_RECORDS[row_id]
        require(row['record']['path'] == spec['path'] and row['repository'] == spec['sourceRepository'] and row['release'] == spec['release'],
                row_id + ' source record differs')

    pins = {row['name']: row for row in record['pins']}
    require(sorted(pins) == sorted(PIN_SETS) and len(pins) == len(record['pins']), 'Pin set list differs')
    for name, row in pins.items():
        spec = PIN_SETS[name]
        require(row['pins'] == spec['count'] and row['path'] == spec['path'] and row['archive'] == spec['archive'], name + ' pin count or source differs')
        require(row['matched'] + len(row['missing']) + len(row['differing']) == row['pins'], name + ' pin outcome counts are inconsistent')

    image = record['image']
    require(image['repository'] == IMAGE_REPOSITORY and image['index'] == IMAGE_INDEX and image['dockerfiles'], 'Image index or consumer list differs')
    require(image.get('indexFile', {}).get('sha256') == IMAGE_INDEX[7:], 'Image index bytes differ from the pinned digest')
    variants = {row['platform']: row for row in image['variants']}
    require(sorted(variants) == sorted(IMAGE_PLATFORMS) and len(variants) == len(image['variants']), 'Image variant set differs')
    for platform, row in variants.items():
        spec = IMAGE_PLATFORMS[platform]
        require(row['manifest'] == spec['manifest'] and row['archive'] == spec['archive'] and row['imageRoot'] == '/' + IMAGE_ROOT.rstrip('/'),
                platform + ' variant differs from its pin')
        check_layers(row, spec, platform)
        require(row['identical'] + len(row['differing']) + len(row['absentFromImage']) == row['archiveMembersCompared'], platform + ' comparison counts are inconsistent')
        counts = archives[spec['archive']]['summary']['byType']
        require(row['archiveMembersCompared'] == sum(value for kind, value in counts.items() if kind != 'directory'),
                platform + ' comparison does not cover every archive member')
        require(row['identical'] > 0 and row['recipeRemoved'] == list(RECIPE_REMOVED), platform + ' comparison matched nothing or names other removals')
        require(row['javaVersionEnv'] == archives[spec['archive']]['release'], platform + ' image names another JDK release')

    require(isinstance(record.get('privateReceipts'), list) and record['privateReceipts'], 'Private receipts are not bound')
    require([row.get('file') for row in record['privateReceipts']] == list(PRIVATE_RECEIPTS),
            'Private receipts must bind exactly one identity for each file verify writes')
    for row in record['privateReceipts']:
        require(re.fullmatch(r'[0-9a-f]{64}', row.get('sha256', '')) and row.get('bytes', 0) > 0 and row.get('file'), 'Private receipt without an identity')
    require(record.get('remainingRowObligations') == list(REMAINING_ROW_OBLIGATIONS), 'Remaining row obligations differ')

    states, failed = evaluate(record)
    requirements = record['requirements']
    require(sorted(requirements) == sorted(REQUIREMENTS), 'Requirement set differs')
    for name, value in requirements.items():
        require(value['state'] in ('verified', 'not-verified') and (value['state'] == 'verified' or value.get('reason')),
                'Requirement %s lacks a state or reason' % name)
        require((value['state'] == 'verified') is states[name], 'Requirement %s state differs from its evidence' % name)
    recorded = [row.get('id') for row in record['unresolvedInputs']]
    for row in record['unresolvedInputs']:
        require(row.get('id') and row.get('reason'), 'Unresolved input without id and reason')
    require(len(recorded) == len(set(recorded)) and set(recorded) == failed, 'Unresolved inputs differ from the failed checks')
    joined = not record['unresolvedInputs'] and all(value['state'] == 'verified' for value in requirements.values())
    require(isinstance(record.get('consumedBinaryEdgesJoined'), bool), 'consumedBinaryEdgesJoined must be a boolean')
    require(record['consumedBinaryEdgesJoined'] is joined, 'consumedBinaryEdgesJoined must be true only with every requirement verified and no unresolved input')
    return {'consumedBinaryEdgesJoined': joined, 'unresolved': len(recorded), 'archivesSigned': sum(1 for row in archives.values() if row['publisherSignatureVerified']),
            'verifiedRequirements': sorted(name for name, value in requirements.items() if value['state'] == 'verified')}


def find_member(value, path):
    for key in path:
        value = value[key]
    return value


def cross_check(record, root):
    """Bind the record to the repository records and pins it reuses, and refuse a stale verifier."""
    root = Path(root)
    verifier, helper = running_verifier(root)
    require(record['verifier'] == verifier, 'Record was produced by a different verifier revision')
    require(record['helper'] == helper, 'Record was produced with a different helper revision')
    for row in record['source']:
        spec = SOURCE_RECORDS[row['row']]
        require(row['record'] == dict(file_identity(root / spec['path']), path=spec['path']), row['row'] + ' source record bytes differ')
        value = json.loads((root / spec['path']).read_text())
        require(value['originalSource']['tag'] == row['tag'] and value['originalSource']['commit'] == row['commit'],
                row['row'] + ' source release differs from its build record')
        require(value['originalRecipe']['commit'] == row['recipe']['commit'] and value['originalRecipe']['repository'] == row['recipe']['repository'],
                row['row'] + ' recipe differs from its build record')
    j8 = json.loads((root / SOURCE_RECORDS['J8']['path']).read_text())
    arm64 = [row for row in record['archives'] if row['id'] == 'jdk25-aarch64-alpine'][0]
    require(j8['originalRecipe']['originalPublisherBuildMetadataSHA256'] == arm64['publisherMetadata']['sha256'],
            'J8 build record names other publisher build metadata')
    jdk8 = [row for row in record['archives'] if row['id'] == 'jdk8-aarch64-linux'][0]
    for path in JDK8_REFERENCES:
        text = (root / path).read_text()
        require(jdk8['sha256'] in text and (jdk8['name'] in text), path + ' does not name the consumed JDK 8 archive')
        if path.endswith('.json'):
            require(str(jdk8['bytes']) in text, path + ' names another JDK 8 archive size')
    sets = repository_pin_sets(root)
    for row in record['pins']:
        require(row['pinsSha256'] == canonical_digest(sets[row['name']]), row['name'] + ' pins differ from the repository source')
    users = sorted('scripts/' + path.name for path in (root / 'scripts').glob('*.Dockerfile') if IMAGE_INDEX in path.read_text())
    require(users == record['image']['dockerfiles'], 'Dockerfiles using the pinned image index differ from the listed consumers')
    for path in users:
        text = (root / path).read_text()
        require(re.search(r'^FROM ' + re.escape(IMAGE_REPOSITORY + '@' + IMAGE_INDEX) + r'\s+AS\s+jdk\s*$', text, re.M) is not None
                and 'COPY --from=jdk /opt/java/openjdk /opt/java/openjdk' in text, path + ' does not copy the JDK from the pinned image index')
    return True


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check-record')
    check.add_argument('record')
    check.add_argument('--repository')
    for name in ('acquire', 'verify'):
        command = commands.add_parser(name)
        command.add_argument('--operator-trust-execution', action='store_true')
    commands.choices['acquire'].add_argument('--output', required=True)
    for option in ('--downloads', '--scratch', '--record', '--repository', '--private'):
        commands.choices['verify'].add_argument(option, required=True)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == 'check-record':
            record = json.loads(Path(arguments.record).read_text())
            summary = check_record(record)
            if arguments.repository:
                summary['repositoryCrossCheck'] = cross_check(record, arguments.repository)
            print(json.dumps(summary, sort_keys=True))
            return 0
        if not arguments.operator_trust_execution:
            raise Refused('acquire and verify need --operator-trust-execution; project data and tool arguments cannot grant it')
        if arguments.command == 'acquire':
            acquire(arguments)
        else:
            record = verify(arguments)
            print(json.dumps({'consumedBinaryEdgesJoined': record['consumedBinaryEdgesJoined'], 'unresolved': len(record['unresolvedInputs'])}))
        return 0
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
