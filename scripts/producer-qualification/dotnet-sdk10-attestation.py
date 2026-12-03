""".NET SDK 10.0.401 publisher-attestation evidence for Gate A work package A05.

Three subcommands:

* ``check-record RECORD`` is data-only. It re-checks the committed evidence
  record's internal consistency and runs in ordinary validation without
  network access. ``--repository`` also binds it to the pins it reuses.
* ``acquire`` downloads the publisher's release key, the ``dotnet/dotnet``
  source archives and signature, the SDK archives, the release metadata and
  its signatures, and the pinned SDK image layers.
* ``verify`` runs ``gpgv`` on the OpenPGP signatures and ``openssl cms`` on
  the CMS signatures of the release metadata, against a pinned trust root
  only, and reads every archive and image layer as data.

``acquire`` and ``verify`` require ``--operator-trust-execution``. Nothing in
this module runs ``dotnet``, a build script or any project code, and nothing
is extracted to disk; ``gpgv`` and ``openssl`` are the only programs run, and
they are not described as a sandbox.
"""
import argparse
import base64
import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request

SCHEMA_VERSION = 1
PROFILE = 'dotnet-sdk-10.0.401-publisher-attestation-v1'
VERIFIER_PATH = 'scripts/producer-qualification/dotnet-sdk10-attestation.py'
SDK_VERSION = '10.0.401'
RUNTIME_VERSION = '10.0.12'
USER_AGENT = 'dotnet-sdk10-attestation/1'

RELEASE_KEY = {
    'url': 'https://dot.net/release-key-2023',
    'primaryFingerprint': 'A30E1CAFB4BBD279FEC7E47CFDBF53C24DB4872E',
}
RELEASE_KEY_FILE = {'bytes': 1662, 'sha256': '17aebc401e7999dd0642fa06d23780eba15bd916ebb118454f34db5c85f7194a'}

TAG = 'v10.0.401'
COMMIT = 'e34a38d2ae1fc26406a317517196e55c68ff83ab'
RELEASE_PUBLISHED_AT = '2026-09-08T22:10:59Z'
TAG_ARCHIVE_URL = 'https://github.com/dotnet/dotnet/archive/refs/tags/v10.0.401.tar.gz'
TAG_SIGNATURE_URL = 'https://github.com/dotnet/dotnet/releases/download/v10.0.401/dotnet-10.0.401.tar.gz.sig'
TAG_SIGNATURE_ASSET = 'dotnet-10.0.401.tar.gz.sig'
TAG_ARCHIVE = {'bytes': 292630695, 'sha256': '3119efad4a965c5b9bf87fc795da50176cff73047b396981710b3f1aefb7d6af'}
COMMIT_ARCHIVE = {
    'url': 'https://codeload.github.com/dotnet/dotnet/tar.gz/' + COMMIT,
    'bytes': 292872198,
    'sha256': 'a0fdca947841662ac25d07c1bf523a3456518e0de328b10c5c4e9cc929a3a010',
}
SOURCE_PROFILE_PATH = 'scripts/producer-sdk10/profile.json'
RECIPE_MEMBERS = ('build.sh', 'eng/pipelines/official.yml')
RECIPE_PINS = [
    {'bytes': 14265, 'sha256': '181ff980f932fa5bb012a37eee766deb89a0f9e4970f7fdbd4858b43ea42196f', 'member': 'build.sh'},
    {'bytes': 10209, 'sha256': '9a349631b2ed5a587b0fe83dcb606df3e945fa8efb80e71b14e79775192bb1bf', 'member': 'eng/pipelines/official.yml'},
]

SDK_BASE_URL = 'https://builds.dotnet.microsoft.com/dotnet/Sdk/10.0.401/'
SDK_ARCHIVES = {
    'linux-musl-arm64': {
        'bytes': 232549940,
        'sha256': '830d3b4b022453b09b9ecdf59b004e6b032a8a4394b275d47dec175e37030782',
        'sha512': '01ea3f0b673ef1745140754f91a500ecfd37f2342d778995ff4c7df9c9d415211c724c0d02ed73da3bcf858e9074fbadbf6f07f0067b58072bca1cabb31aa88b',
        'summary': {'entries': 5630, 'byType': {'directory': 723, 'file': 4907},
                    'manifestSha256': '96ef44cecbbed00575ffb32c0cb3e1fc174f39d6f6567f847742552177d3dc62'},
    },
    'linux-musl-x64': {
        'bytes': 240124697,
        'sha256': '17db2731521b0d1bda9a26656433edf6c586f7520e2c171089013dba09833e0f',
        'sha512': '7f51b39f92066b6955fdf63764c799bfa6f7d63683893af8972706cbd8bcff5db95b784c06f0bd4a4cd439e22d17c75fd8f51da99246c46a316b3e9cc081c7a1',
        'summary': {'entries': 5630, 'byType': {'directory': 723, 'file': 4907},
                    'manifestSha256': '00debe4be2e04ffbf9d552da4aa6fcd5e0c2d2febdb9541532655b709402b71a'},
    },
}
SDK_ROLES = {'linux-musl-arm64': 'selected-arm64', 'linux-musl-x64': 'selected-amd64'}
ARM64_COMPARISON_RECORD = 'docs/measurements/artifact-identities-2026-10-21/fantomas.json'

METADATA_ROOT = 'https://builds.dotnet.microsoft.com/dotnet/release-metadata/'
METADATA = (
    ('releases-index.json', METADATA_ROOT + 'releases-index.json'),
    ('releases.json', METADATA_ROOT + '10.0/releases.json'),
    ('release.json', METADATA_ROOT + '10.0/10.0.12/release.json'),
    ('checksums', 'https://builds.dotnet.microsoft.com/dotnet/checksums/10.0.12-sha.txt'),
    ('github-release-asset-release.json', 'https://github.com/dotnet/dotnet/releases/download/v10.0.401/release.json'),
)
# Metadata that lists SDK archive hashes, and the blocked snapshot BINARY_BLOCK_REASON describes.
LISTING_FORMATS = ('releases.json', 'release.json', 'checksums')
# Re-encodings tried for each BADSIG metadata file as served (it has LF endings, no BOM, no trailing newline).
BADSIG_VARIANTS = ('bom-added', 'lf-to-crlf', 'trailing-newline-added')
BLOCKED_SNAPSHOT = {'releases-index.json': 'BADSIG', 'releases.json': 'BADSIG', 'release.json': 'missing', 'checksums': 'missing',
                    'github-release-asset-release.json': 'missing'}
UPSTREAM_ISSUE = 'https://github.com/dotnet/core/issues/10730'
UPSTREAM_ISSUE_API = 'https://api.github.com/repos/dotnet/core/issues/10730'
GITHUB_RELEASE_API = 'https://api.github.com/repos/dotnet/dotnet/releases/tags/v10.0.401'
GITHUB_TAG_REF_API = 'https://api.github.com/repos/dotnet/dotnet/git/ref/tags/v10.0.401'

IMAGE_REPOSITORY = 'mcr.microsoft.com/dotnet/sdk'
IMAGE_INDEX = 'sha256:3cc3bbbbf93d82104892f42aa9106b6be4d120346dea0649643a97c801525256'
IMAGE_PLATFORMS = {
    'amd64': {'manifest': 'sha256:ea518e19d4d18c75ced1cad3ffebbb4bed5a5e4f4db97ca191e9809eca2fe1be', 'rid': 'linux-musl-x64',
              'config': 'sha256:0f01d796bbd3d321faed7330e382ef2527b87dbd8b0f653e52a51f7e9f15f880',
              'layerChainSha256': '4d74c8cc3c16c90a03c57337223d72ddc27d0a1a01a2059f0cf35c51e2b0eab7'},
    'arm64': {'manifest': 'sha256:f85daf49bd90df713eb0400b5fd0aa8acc9a7a823860029f2612ea558e64da31', 'rid': 'linux-musl-arm64',
              'config': 'sha256:404e62a36aa27189d210f3ef0e1dd844dc3d09835c5e6a747b10c982df21a6bf',
              'layerChainSha256': '0f049f604f3091b00b5bbbe9bdfe5bcc327f10a2ca7b216715c6570261b91a38'},
}
IMAGE_DOTNET_ROOT = 'usr/share/dotnet/'
# Every Dockerfile built on the pinned SDK index; cross_check refuses one that is not listed.
IMAGE_DOCKERFILES = ('scripts/csharp-context-tools.Dockerfile', 'scripts/dotnet-tools.Dockerfile', 'scripts/fsharp-context-tools.Dockerfile',
                     'scripts/fsharp-format-tools.Dockerfile', 'scripts/vb-context-tools.Dockerfile')
# Uses the image only as a build stage for OS files (git), never /usr/share/dotnet.
IMAGE_NON_SDK_DOCKERFILES = ('scripts/ruby-context-tools.Dockerfile',)

# Repository pins of SDK members that consumers read. Each set is re-derived
# from its source file by check-record --repository.
PIN_SETS = {
    'dotnet-formatter-sdk': {'path': 'src/dotnet-formatter-pins.ts', 'array': 'dotnetFormatterSdkPins', 'count': 1219},
    'fsharp-format-sdk': {'path': 'src/fsharp-format-pins.ts', 'array': 'fsharpSdkPins', 'count': 368},
    'fsharp-context-core': {'path': 'scripts/verify-fsharp-context-container.mjs', 'member': 'sdk/10.0.401/FSharp/FSharp.Core.dll', 'count': 1},
    'nuget-verifier-and-trust-roots': {'path': ARM64_COMPARISON_RECORD, 'json': 'verifierAndTrustRootFiles', 'count': 3},
}

ARCHIVE_NOTICES = ('LICENSE.txt', 'ThirdPartyNotices.txt')
# Every notice-named member of each selected archive; both archives hold the same set.
ARCHIVE_NOTICE_MEMBERS = ARCHIVE_NOTICES + tuple('sdk/10.0.401/Sdks/' + name for name in (
    'Microsoft.Build.Tasks.Git/LICENSE.txt', 'Microsoft.NET.Sdk.WindowsDesktop/LICENSE.TXT',
    'Microsoft.NET.Sdk.WindowsDesktop/THIRD-PARTY-NOTICES.TXT', 'Microsoft.SourceLink.AzureRepos.Git/LICENSE.txt',
    'Microsoft.SourceLink.Bitbucket.Git/LICENSE.txt', 'Microsoft.SourceLink.Common/LICENSE.txt',
    'Microsoft.SourceLink.GitHub/LICENSE.txt', 'Microsoft.SourceLink.GitLab/LICENSE.txt'))
NOTICE_RELATIONS = ('byte-identical', 'text-identical-after-line-ending-normalisation', 'sections', 'unmatched', 'unread')
SOURCE_ROOT_NOTICES = ('LICENSE.TXT', 'THIRD-PARTY-NOTICES.txt')
NOTICE_NAME = re.compile(r'^(LICEN[CS]E|COPYING|NOTICE|THIRD-?PARTY-?NOTICES?|PATENTS)([._-].*)?$', re.I)
SECTION_START = re.compile(r'^(License notice for |License for |License notice |Copyright notice for )', re.I)

LIMITS = {
    'metadata': 8 * 1024**2,
    'archive': 512 * 1024**2,
    'layer': 512 * 1024**2,
    'notice': 4 * 1024**2,
    'statusOutput': 64 * 1024,
    'listedDifferences': 64,
}

REQUIREMENTS = (
    'selectedArchivesPinnedBySizeAndSha256',
    'publisherSignatureOverSelectedArchivesWithPinnedKey',
    'sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit',
    'buildRecipeReference',
    'consumedSdkMembersMatchSelectedArchives',
    'completeNoticesReconciledWithSource',
    'a02DependencyClosed',
)
BINARY_BLOCK_REASON = ('No verifying OpenPGP signature by the pinned .NET release key covers the SDK archives: the archives '
                       'have no .sig or .asc, the per-release release.json and the checksum file have no .sig, and the '
                       '.sig files of releases-index.json and releases.json, created before the 10.0.401 release, do not '
                       'verify (BADSIG) against the files served.')
CMS_BLOCK_REASON = ('No CMS signature of release metadata that lists the SDK archive hashes verifies with the pinned '
                    'signer certificate under the pinned trust root.')

# The CMS route: detached signatures named by the release metadata, verified
# by openssl against this root only (never a system store), with the signer
# certificate pinned and the code-signing purpose required.
CMS_TRUST_ROOT = {
    'url': 'https://cacerts.digicert.com/DigiCertTrustedRootG4.crt',
    'bytes': 1428,
    'certificateSha256': '552f7bdcf1a7af9e6ce672017f4f12abf77240c78e761ac203d1d9d20ac89988',
    'subject': 'C=US, O=DigiCert Inc, OU=www.digicert.com, CN=DigiCert Trusted Root G4',
}
CMS_SIGNER = {
    'certificateSha256': 'da5e0590839dd2ea55ed3895800b2e7a9f44bd0c495506be18a0b9ca6d7cbe81',
    'subject': 'C=US, ST=Washington, L=Redmond, O=Microsoft Corporation, OU=.NET Release, CN=Microsoft Corporation',
}
CMS_PURPOSE = 'codesign'
CMS_RESULTS = ('VERIFIED', 'BAD_SIGNATURE', 'UNTRUSTED', 'WRONG_PURPOSE')
CMS_CONTROLS = {'changedContent': 'BAD_SIGNATURE', 'embeddedCertificatesAsAnchor': 'UNTRUSTED', 'smimePurpose': 'WRONG_PURPOSE'}


class Refused(Exception):
    """A pinned identity, binding or consistency rule did not hold."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def identity(data):
    return {'bytes': len(data), 'sha256': sha256(data)}


def canonical_digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8'))


# ------------------------------------------------------------------ OpenPGP

def dearmor(text):
    """Binary packets of an ASCII-armored block, with its CRC-24 checked."""
    lines = text.replace('\r\n', '\n').split('\n')
    require(lines and lines[0].startswith('-----BEGIN PGP '), 'Not an armored OpenPGP block')
    position = 1
    while position < len(lines) and lines[position].strip():
        position += 1
    body, checksum = [], None
    for line in lines[position + 1:]:
        if line.startswith('-----END PGP '):
            break
        if line.startswith('='):
            checksum = line[1:].strip()
            continue
        body.append(line.strip())
    raw = base64.b64decode(''.join(body), validate=True)
    if checksum is not None:
        require(base64.b64decode(checksum) == crc24(raw).to_bytes(3, 'big'), 'Armor checksum differs')
    return raw


def crc24(data):
    crc = 0xB704CE
    for byte in data:
        crc ^= byte << 16
        for _ in range(8):
            crc <<= 1
            if crc & 0x1000000:
                crc ^= 0x1864CFB
    return crc & 0xFFFFFF


def packets(raw):
    position = 0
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
                raise Refused('Partial OpenPGP packet lengths are not expected here')
        else:
            tag, kind, position = (tag_byte >> 2) & 0x0F, tag_byte & 3, position + 1
            size = {0: 1, 1: 2, 2: 4}.get(kind)
            require(size is not None, 'Indeterminate OpenPGP packet length')
            length = int.from_bytes(raw[position:position + size], 'big')
            position += size
        body = raw[position:position + length]
        require(len(body) == length, 'Truncated OpenPGP packet')
        position += length
        yield tag, body


def openpgp_keys(raw):
    """Primary keys, subkeys and user IDs of a key block, parsed as data."""
    keys = []
    for tag, body in packets(raw):
        if tag in (6, 14):
            require(body[0] == 4, 'Only version 4 keys are expected')
            fingerprint = hashlib.sha1(b'\x99' + struct.pack('>H', len(body)) + body).hexdigest().upper()
            if tag == 6:
                created = datetime.datetime.fromtimestamp(struct.unpack('>I', body[1:5])[0], datetime.timezone.utc)
                keys.append({'primaryFingerprint': fingerprint, 'createdAt': created.strftime('%Y-%m-%dT%H:%M:%SZ'),
                             'userIds': [], 'subkeyFingerprints': []})
            else:
                require(keys, 'Subkey before primary key')
                keys[-1]['subkeyFingerprints'].append(fingerprint)
        elif tag == 13:
            require(keys, 'User ID before primary key')
            keys[-1]['userIds'].append(body.decode('utf-8', 'replace'))
    return keys


def subpackets(data):
    position = 0
    while position < len(data):
        first = data[position]
        if first < 192:
            length, position = first, position + 1
        elif first < 255:
            length, position = ((first - 192) << 8) + data[position + 1] + 192, position + 2
        else:
            length, position = struct.unpack('>I', data[position + 1:position + 5])[0], position + 5
        require(length >= 1 and position + length <= len(data), 'Malformed signature subpacket')
        yield data[position] & 0x7F, data[position + 1:position + length]
        position += length


def signature_facts(raw):
    """Creation time and issuer of a detached v4 signature, armored or binary, read as data."""
    armored = raw.startswith(b'-----BEGIN PGP SIGNATURE-----')
    if armored:
        raw = dearmor(raw.decode('ascii'))
    found = [(tag, body) for tag, body in packets(raw)]
    require(len(found) == 1 and found[0][0] == 2, 'Expected exactly one signature packet')
    body = found[0][1]
    require(body[0] == 4, 'Only version 4 signatures are expected')
    hashed_length = struct.unpack('>H', body[4:6])[0]
    hashed = body[6:6 + hashed_length]
    unhashed_length = struct.unpack('>H', body[6 + hashed_length:8 + hashed_length])[0]
    unhashed = body[8 + hashed_length:8 + hashed_length + unhashed_length]
    facts = {'armored': armored, 'signatureType': body[1], 'publicKeyAlgorithm': body[2], 'hashAlgorithm': body[3]}
    # Only the hashed area is covered by the signature; its creation time decides date questions.
    for area, values in (('hashed', subpackets(hashed)), ('unhashed', subpackets(unhashed))):
        for kind, value in values:
            if kind == 2:
                require(area == 'hashed', 'Signature creation time outside the hashed area')
                require('createdAt' not in facts, 'Signature has more than one creation time')
                facts['createdAt'] = epoch_text(struct.unpack('>I', value)[0])
            elif kind == 16:
                require(facts.get('issuerKeyId', value.hex().upper()) == value.hex().upper(), 'Signature names two issuers')
                facts['issuerKeyId'] = value.hex().upper()
            elif kind == 33:
                facts['issuerFingerprint'] = value[1:].hex().upper()
    require('createdAt' in facts and 'issuerKeyId' in facts, 'Signature lacks a creation time or issuer')
    return facts


def epoch_text(seconds):
    return datetime.datetime.fromtimestamp(int(seconds), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_gpgv_status(status, returncode):
    """Classify gpgv's machine-readable status; only VALIDSIG with exit 0 is a verification."""
    lines = [line.split() for line in status.splitlines()]
    valid = [parts for parts in lines if parts[:2] == ['[GNUPG:]', 'VALIDSIG']]
    bad = [parts for parts in lines if parts[:2] == ['[GNUPG:]', 'BADSIG']]
    error = [parts for parts in lines if parts[:2] == ['[GNUPG:]', 'ERRSIG']]
    if returncode == 0 and len(valid) == 1 and not bad and not error:
        parts = valid[0]
        require(len(parts) >= 12, 'Malformed VALIDSIG line')
        require(parts[4].isdigit(), 'Malformed VALIDSIG signature time')
        return {'result': 'VALIDSIG', 'exitCode': 0, 'signingFingerprint': parts[2], 'primaryFingerprint': parts[11], 'createdAt': epoch_text(parts[4])}
    if returncode != 0 and bad and not valid:
        return {'result': 'BADSIG', 'exitCode': returncode, 'keyId': bad[0][2]}
    if returncode != 0 and error and not valid:
        return {'result': 'ERRSIG', 'exitCode': returncode, 'keyId': error[0][2]}
    raise Refused('gpgv status is neither a single valid nor a bad signature')


GPGV_RESULTS = ('VALIDSIG', 'BADSIG', 'ERRSIG')


# ------------------------------------------------- CMS (PKCS#7), as data

CMS_FILE = re.compile(r'^[A-Za-z0-9._-]+\.p7s$')
OID_COMMON_NAME = bytes.fromhex('550403')
OID_SIGNING_TIME = bytes.fromhex('2a864886f70d010905')


def cms_reference(name, raw):
    """The detached CMS signature a release metadata JSON names, if any."""
    if not name.endswith('.json'):
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    signature = value.get('signature') if isinstance(value, dict) else None
    if not isinstance(signature, dict) or not isinstance(signature.get('file'), str):
        return None
    require(CMS_FILE.match(signature['file']) is not None, name + ' names an unexpected signature file')
    return {'file': signature['file'], 'expiration': signature.get('expiration')}


def der_nodes(data, start=0, end=None, depth=0):
    """(tag, value, raw, children) for each DER element in data[start:end]."""
    end = len(data) if end is None else end
    require(depth < 64, 'DER nesting too deep')
    nodes, position = [], start
    while position < end:
        tag = data[position]
        require(tag & 0x1F != 0x1F, 'High tag numbers are not expected')
        length, header = data[position + 1], 2
        if length & 0x80:
            count = length & 0x7F
            require(1 <= count <= 4, 'Unsupported DER length')
            length, header = int.from_bytes(data[position + 2:position + 2 + count], 'big'), 2 + count
        value_start, value_end = position + header, position + header + length
        require(value_end <= end, 'Truncated DER element')
        children = der_nodes(data, value_start, value_end, depth + 1) if tag & 0x20 else []
        nodes.append({'tag': tag, 'value': data[value_start:value_end], 'raw': data[position:value_end], 'children': children})
        position = value_end
    return nodes


def der_walk(nodes):
    for node in nodes:
        yield node
        for child in der_walk(node['children']):
            yield child


def common_names(name_node):
    found = []
    for node in der_walk([name_node]):
        kids = node['children']
        if node['tag'] == 0x30 and len(kids) == 2 and kids[0]['tag'] == 0x06 and kids[0]['value'] == OID_COMMON_NAME:
            found.append(kids[1]['value'].decode('utf-8', 'replace'))
    return found


OID_SIGNED_DATA = bytes.fromhex('2a864886f70d010702')


def utc_time(text):
    if re.fullmatch(r'\d{12}Z', text):
        return '20%s-%s-%sT%s:%s:%sZ' % (text[0:2], text[2:4], text[4:6], text[6:8], text[8:10], text[10:12])
    return text


def metadata_expiration(text):
    """The signed metadata's own expiration, as an ISO UTC instant comparable with verifiedAt."""
    found = re.fullmatch(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(\+00:00|Z)', text or '')
    require(found is not None, 'CMS metadata expiration is not a UTC timestamp')
    return found.group(1) + 'Z'


def cms_structure(raw):
    """Shape of a detached CMS signature, read as data; the signature itself is checked by openssl.

    The outer SignerInfo may carry no signed attributes, in which case the
    signature covers the content digest directly and any ``messageDigest``
    in the file belongs to the RFC 3161 timestamp token, not to the content.
    """
    nodes = der_nodes(raw)
    require(len(nodes) == 1 and nodes[0]['tag'] == 0x30, 'CMS signature is not one ContentInfo')
    info = nodes[0]['children']
    require(len(info) == 2 and info[0]['tag'] == 0x06 and info[0]['value'] == OID_SIGNED_DATA and info[1]['tag'] == 0xA0,
            'CMS signature is not SignedData')
    signed_data = info[1]['children'][0]['children']
    encapsulated = signed_data[2]['children']
    signer_infos = signed_data[-1]
    require(signer_infos['tag'] == 0x31 and len(signer_infos['children']) == 1, 'CMS signature must have exactly one signer')
    signer = signer_infos['children'][0]['children']
    certificates = []
    for block in [node for node in signed_data if node['tag'] == 0xA0]:
        for certificate in block['children']:
            tbs = [child for child in certificate['children'][0]['children'] if child['tag'] == 0x30]
            certificates.append({'sha256': sha256(certificate['raw']), 'issuerCommonNames': common_names(tbs[1]) if len(tbs) > 3 else [],
                                 'subjectCommonNames': common_names(tbs[3]) if len(tbs) > 3 else []})
    timestamp_time = None
    for node in signer:
        if node['tag'] == 0xA1:
            for item in der_walk([node]):
                kids = item['children']
                if (item['tag'] == 0x30 and len(kids) == 2 and kids[0]['tag'] == 0x06 and kids[0]['value'] == OID_SIGNING_TIME
                        and kids[1]['children'] and timestamp_time is None):
                    timestamp_time = utc_time(kids[1]['children'][0]['value'].decode('ascii', 'replace'))
    return {'detached': len(encapsulated) == 1, 'signedAttributesPresent': any(node['tag'] == 0xA0 for node in signer),
            'certificates': certificates, 'timestampSigningTime': timestamp_time, 'timestampVerified': False}


def classify_openssl_cms(returncode, stderr):
    """openssl cms -verify outcome; anything unrecognised refuses rather than passing."""
    if returncode == 0 and 'Verification successful' in stderr:
        return 'VERIFIED'
    if returncode != 0 and ('bad signature' in stderr or 'digest failure' in stderr or 'content verify error' in stderr):
        return 'BAD_SIGNATURE'
    if returncode != 0 and ('unable to get issuer certificate' in stderr or 'unable to get local issuer certificate' in stderr):
        return 'UNTRUSTED'
    if returncode != 0 and 'unsuitable certificate purpose' in stderr:
        return 'WRONG_PURPOSE'
    raise Refused('openssl cms outcome is not recognised: exit %d' % returncode)


def pem_certificates(text):
    return [base64.b64decode(''.join(block.split())) for block in
            re.findall(r'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----', text, re.S)]


def pem_of(der):
    body = base64.b64encode(der).decode('ascii')
    return '-----BEGIN CERTIFICATE-----\n' + '\n'.join(body[i:i + 64] for i in range(0, len(body), 64)) + '\n-----END CERTIFICATE-----\n'


# ------------------------------------------------------------ tar streams

def tar_entries(path, prefix=None, keep=None, limit=LIMITS['notice']):
    """Stream a .tar.gz as data. Returns (pax global headers, entries, kept bodies).

    Entry paths lose their first component when ``prefix`` is given (git
    archives) or a leading ``./`` (SDK archives). ``keep(path)`` selects
    small regular files whose bytes are returned.
    """
    entries, kept = {}, {}
    with tarfile.open(path, mode='r|gz') as archive:
        for member in archive:
            name = member.name
            if prefix is not None:
                require(name == prefix.rstrip('/') or name.startswith(prefix), 'Archive entry outside its prefix: ' + name)
                name = name[len(prefix):] if name.startswith(prefix) else ''
            elif name.startswith('./'):
                name = name[2:]
            if not name or name == '.':
                continue
            name = name.rstrip('/')
            require(name not in entries, 'Archive entry listed twice: ' + name)
            if member.isreg():
                handle = archive.extractfile(member)
                digest, size = hashlib.sha256(), 0
                body = [] if keep is not None and keep(name) and member.size <= limit else None
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    size += len(chunk)
                    if body is not None:
                        body.append(chunk)
                entries[name] = {'type': 'file', 'mode': member.mode & 0o7777, 'bytes': size, 'sha256': digest.hexdigest()}
                if body is not None:
                    kept[name] = b''.join(body)
            elif member.issym():
                entries[name] = {'type': 'symlink', 'mode': member.mode & 0o7777, 'linkname': member.linkname}
            elif member.isdir():
                entries[name] = {'type': 'directory', 'mode': member.mode & 0o7777}
            elif member.islnk():
                entries[name] = {'type': 'hardlink', 'mode': member.mode & 0o7777, 'linkname': member.linkname}
            else:
                raise Refused('Unexpected archive entry type: ' + name)
        pax = dict(archive.pax_headers)
    return pax, entries, kept


def entry_summary(entries):
    counts = {}
    for row in entries.values():
        counts[row['type']] = counts.get(row['type'], 0) + 1
    return {'entries': len(entries), 'byType': dict(sorted(counts.items())),
            'manifestSha256': canonical_digest(sorted([name, row] for name, row in entries.items()))}


def compare_entries(left, right):
    differing = sorted(name for name in set(left) & set(right) if left[name] != right[name])
    return {'onlyInFirst': sorted(set(left) - set(right)), 'onlyInSecond': sorted(set(right) - set(left)), 'differing': differing}


def is_notice_name(path):
    return NOTICE_NAME.match(path.rsplit('/', 1)[-1]) is not None


# --------------------------------------------------------------- notices

def normalise_text(raw):
    text = raw.decode('utf-8', 'replace')
    if text.startswith('﻿'):
        text = text[1:]
    lines = [line.rstrip() for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    while lines and not lines[-1]:
        lines.pop()
    return '\n'.join(lines) + '\n'


def notice_sections(raw):
    """Split a third-party notice file into its per-component sections."""
    sections, current = [], ['(preamble)']
    for line in normalise_text(raw).split('\n'):
        if SECTION_START.match(line):
            sections.append(current)
            current = [line]
        else:
            current.append(line)
    sections.append(current)
    if len(sections) == 1:
        return []
    result = []
    for index, lines in enumerate(sections):
        while lines and (not lines[-1].strip() or set(lines[-1].strip()) <= set('-=_')):
            lines.pop()
        if index == 0 and not body_lines('\n'.join(lines[1:])):
            continue
        result.append({'title': lines[0].strip(), 'text': '\n'.join(lines) + '\n'})
    return result


def reconcile_notice(member, raw, source_notices):
    """Relate one archive notice to the source release's notice files."""
    digest = sha256(raw)
    exact = sorted(path for path, body in source_notices.items() if sha256(body) == digest)
    if exact:
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'byte-identical', 'sourceMembers': exact}
    text = normalise_text(raw)
    same = sorted(path for path, body in source_notices.items() if normalise_text(body) == text)
    if same:
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'text-identical-after-line-ending-normalisation',
                'normalisedSha256': sha256(text.encode('utf-8')), 'sourceMembers': same}
    sections = notice_sections(raw)
    if sections:
        identical, bodies = {}, {}
        for path, body in sorted(source_notices.items()):
            for section in notice_sections(body):
                identical.setdefault(sha256(section['text'].encode('utf-8')), path)
            bodies[path] = '\n' + '\n'.join(body_lines(normalise_text(body))) + '\n'
        rows, unmatched, kinds = [], [], {'identical-section': 0, 'body-contained': 0}
        for section in sections:
            digest_text = sha256(section['text'].encode('utf-8'))
            lines = body_lines(section['text'])[1:]
            # A section without body text never matches, on either path.
            found, kind = (identical.get(digest_text) if lines else None), 'identical-section'
            if found is None and lines:
                needle = '\n' + '\n'.join(lines) + '\n'
                found = next((path for path, text in sorted(bodies.items()) if needle in text), None)
                kind = 'body-contained'
            rows.append({'title': section['title'], 'sha256': digest_text, 'sourceMember': found, 'match': kind if found else None})
            if found is None:
                unmatched.append(section['title'])
            else:
                kinds[kind] += 1
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'sections',
                'sections': len(rows), 'sectionsMatched': len(rows) - len(unmatched), 'matchedBy': kinds, 'unmatchedSections': unmatched,
                'sectionsSha256': canonical_digest(rows)}
    return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'unmatched', 'sourceMembers': []}


def body_lines(text):
    """Lines of a notice with whitespace runs collapsed and separator rules and blank lines dropped."""
    result = []
    for line in text.split('\n'):
        line = ' '.join(line.split())
        if line and not set(line) <= set('-=_*'):
            result.append(line)
    return result


def notice_reconciled(row):
    return row['relation'] in ('byte-identical', 'text-identical-after-line-ending-normalisation') or (
        row['relation'] == 'sections' and row['sections'] > 0 and not row['unmatchedSections'] and row['sectionsMatched'] == row['sections'])


# ------------------------------------------------------------ pin sets

PIN_OBJECT = re.compile(r'\{\s*file:\s*"([^"]+)",\s*bytes:\s*(\d+),\s*sha256:\s*"([0-9a-f]{64})",?\s*\}')


def array_pins(text, name):
    """Every entry of an exported pin array; anything the parser does not consume is refused."""
    head = 'export const ' + name + ' = ['
    require(text.count(head) == 1, 'Pin array %s is missing or repeated' % name)
    start = text.index(head) + len(head)
    end = text.index('] as const;', start)
    body, pins, position = text[start:end], [], 0
    while True:
        while position < len(body) and body[position] in ' \t\r\n,':
            position += 1
        if position == len(body):
            return pins
        found = PIN_OBJECT.match(body, position)
        require(found is not None, 'Pin array %s has an entry the parser does not recognise' % name)
        pins.append({'member': found.group(1), 'bytes': int(found.group(2)), 'sha256': found.group(3)})
        position = found.end()


def repository_pin_sets(root):
    root = Path(root)
    result = {}
    for name, spec in PIN_SETS.items():
        text = (root / spec['path']).read_text()
        if 'array' in spec:
            pins = array_pins(text, spec['array'])
        elif 'json' in spec:
            files = find_key(json.loads(text), spec['json'])
            require(isinstance(files, dict), 'Pin set %s is missing' % name)
            pins = [{'member': path, 'bytes': row['bytes'], 'sha256': row['sha256']} for path, row in sorted(files.items())]
        else:
            found = re.search(r'fsharpCore,\s*\{\s*bytes:\s*(\d+),\s*sha256:\s*"([0-9a-f]{64})",?\s*\}', text)
            require(found is not None, 'F# context core library pin is missing')
            pins = [{'member': spec['member'], 'bytes': int(found.group(1)), 'sha256': found.group(2)}]
        require(len(pins) == spec['count'], 'Pin set %s has %d entries, expected %d' % (name, len(pins), spec['count']))
        require(len({row['member'] for row in pins}) == len(pins), 'Pin set %s lists a member twice' % name)
        result[name] = pins
    return result


def find_key(value, key):
    if isinstance(value, dict):
        if key in value:
            return value[key]
        for item in value.values():
            found = find_key(item, key)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = find_key(item, key)
            if found is not None:
                return found
    return None


def match_pins(pins, entries):
    missing, differing = [], []
    for pin in pins:
        row = entries.get(pin['member'])
        if row is None or row['type'] != 'file':
            missing.append(pin['member'])
        elif (row['bytes'], row['sha256']) != (pin['bytes'], pin['sha256']):
            differing.append(pin['member'])
    return {'pins': len(pins), 'pinsSha256': canonical_digest(pins), 'matched': len(pins) - len(missing) - len(differing),
            'missing': missing, 'differing': differing}


# ------------------------------------------------------------ transport

MANIFEST_ACCEPT = ', '.join(('application/vnd.docker.distribution.manifest.list.v2+json', 'application/vnd.oci.image.index.v1+json',
                             'application/vnd.docker.distribution.manifest.v2+json', 'application/vnd.oci.image.manifest.v1+json'))


def stable_url(url):
    """A redirect location without its query or fragment, which carry short-lived signed grants."""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))


def download(url, target, limit, accept=None):
    """GET url into target (exclusive create). Returns a transport row; 404 is recorded, not raised."""
    headers = {'User-Agent': USER_AGENT}
    if accept:
        headers['Accept'] = accept
    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=600)
    except urllib.error.HTTPError as error:
        require(error.code == 404, 'Unexpected HTTP status %d for %s' % (error.code, url))
        return {'url': url, 'httpStatus': 404}
    digest, size = hashlib.sha256(), 0
    with response, open(target, 'xb') as handle:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            require(size <= limit, 'Download exceeds its limit: ' + url)
            digest.update(chunk)
            handle.write(chunk)
        row = {'url': url, 'httpStatus': response.status, 'effectiveUrl': stable_url(response.geturl()), 'file': Path(target).name,
               'bytes': size, 'sha256': digest.hexdigest()}
        for header in ('Last-Modified', 'ETag'):
            if response.headers.get(header):
                row[header[0].lower() + header[1:].replace('-', '')] = response.headers.get(header)
    return row


def acquire(arguments):
    root = Path(arguments.output)
    root.mkdir(mode=0o700)
    rows = {}

    def get(key, url, name, limit, accept=None):
        rows[key] = download(url, root / name, limit, accept)
        return rows[key]

    get('releaseKey', RELEASE_KEY['url'], 'release-key.asc', LIMITS['metadata'])
    get('githubRelease', GITHUB_RELEASE_API, 'github-release.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('githubTagRef', GITHUB_TAG_REF_API, 'github-tag-ref.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('upstreamIssue', UPSTREAM_ISSUE_API, 'upstream-issue.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('tagSignature', TAG_SIGNATURE_URL, 'dotnet-10.0.401.tar.gz.sig', LIMITS['metadata'])
    get('tagArchive', TAG_ARCHIVE_URL, 'dotnet-10.0.401.tar.gz', LIMITS['archive'])
    get('commitArchive', COMMIT_ARCHIVE['url'], 'dotnet-' + COMMIT + '.tar.gz', LIMITS['archive'])
    for name, url in METADATA:
        get('metadata:' + name, url, 'metadata-' + name, LIMITS['metadata'])
        get('metadataSignature:' + name, url + '.sig', 'metadata-' + name + '.sig', LIMITS['metadata'])
        cms = cms_reference(name, (root / ('metadata-' + name)).read_bytes())
        if cms is not None:
            get('metadataCms:' + name, url.rsplit('/', 1)[0] + '/' + cms['file'], 'metadata-' + name + '.p7s', LIMITS['metadata'])
    for rid in SDK_ARCHIVES:
        name = 'dotnet-sdk-%s-%s.tar.gz' % (SDK_VERSION, rid)
        get('sdk:' + rid, SDK_BASE_URL + name, name, LIMITS['archive'])
        for suffix in ('.sig', '.asc', '.sha512'):
            get('sdk%s:%s' % (suffix, rid), SDK_BASE_URL + name + suffix, name + suffix, LIMITS['metadata'])
    get('cmsTrustRoot', CMS_TRUST_ROOT['url'], 'cms-trust-root.crt', LIMITS['metadata'])
    registry = 'https://mcr.microsoft.com/v2/dotnet/sdk/'
    get('imageIndex', registry + 'manifests/' + IMAGE_INDEX, 'image-index.json', LIMITS['metadata'], MANIFEST_ACCEPT)
    for platform, spec in sorted(IMAGE_PLATFORMS.items()):
        manifest = get('imageManifest:' + platform, registry + 'manifests/' + spec['manifest'], 'image-manifest-' + platform + '.json',
                       LIMITS['metadata'], MANIFEST_ACCEPT)
        require(manifest['sha256'] == spec['manifest'][7:], 'Image manifest differs from its digest: ' + platform)
        value = json.loads((root / manifest['file']).read_text())
        config = value['config']['digest']
        get('imageConfig:' + platform, registry + 'blobs/' + config, 'image-config-' + platform + '.json', LIMITS['metadata'])
        for layer in value['layers']:
            get('imageLayer:' + layer['digest'], registry + 'blobs/' + layer['digest'], 'image-layer-' + layer['digest'][7:] + '.tar.gz',
                LIMITS['layer'])
    with open(root / 'acquisition.json', 'x') as handle:
        json.dump({'acquiredAt': now(), 'downloads': rows}, handle, indent=2, sort_keys=True)
        handle.write('\n')


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')



# ------------------------------------------------------------ image layers

class HashingReader(object):
    def __init__(self, handle, limit):
        self.handle, self.digest, self.size, self.limit = handle, hashlib.sha256(), 0, limit

    def read(self, size=-1):
        data = self.handle.read(size)
        self.digest.update(data)
        self.size += len(data)
        require(self.size <= self.limit, 'Expanded layer exceeds its limit')
        return data

    def drain(self):
        while self.read(1024 * 1024):
            pass
        return self.digest.hexdigest()


def hide(view, target, root, keep_directory=False):
    """Apply a whiteout of image path ``target`` to a view keyed relative to ``root``."""
    if root.startswith(target + '/') or target + '/' == root:
        view.clear()
        return
    if not target.startswith(root):
        return
    relative = target[len(root):]
    for key in [key for key in view if key.startswith(relative + '/') or (key == relative and not keep_directory)]:
        del view[key]


def apply_layer(view, path, root=IMAGE_DOTNET_ROOT, limit=4 * LIMITS['layer']):
    """Apply one gzip layer to a view of ``root``; returns the layer's diff_id.

    Whiteouts hide only entries of lower layers, wherever they stand in this
    layer's tar stream, so they are applied before this layer's own entries.
    """
    added, whiteouts = {}, []
    with open(path, 'rb') as raw, gzip.GzipFile(fileobj=raw) as expanded:
        reader = HashingReader(expanded, limit)
        with tarfile.open(fileobj=reader, mode='r|') as archive:
            for member in archive:
                name = member.name[2:] if member.name.startswith('./') else member.name
                name = name.rstrip('/')
                directory, base = name.rsplit('/', 1) if '/' in name else ('', name)
                if base == '.wh..wh..opq':
                    whiteouts.append((directory, True))
                    continue
                if base.startswith('.wh.'):
                    whiteouts.append(((directory + '/' if directory else '') + base[4:], False))
                    continue
                if not (name + '/').startswith(root):
                    continue
                relative = name[len(root):]
                if not relative:
                    continue
                if member.isreg():
                    handle = archive.extractfile(member)
                    digest, size = hashlib.sha256(), 0
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        digest.update(chunk)
                        size += len(chunk)
                    added[relative] = {'type': 'file', 'bytes': size, 'sha256': digest.hexdigest()}
                elif member.issym():
                    added[relative] = {'type': 'symlink', 'linkname': member.linkname}
                elif member.isdir():
                    added[relative] = {'type': 'directory'}
                elif member.islnk():
                    linked = member.linkname[2:] if member.linkname.startswith('./') else member.linkname
                    key = linked[len(root):] if linked.startswith(root) else None
                    source = added.get(key, view.get(key)) if key is not None else None
                    require(source is not None, 'Hard link to a file outside the view: ' + name)
                    added[relative] = dict(source)
                else:
                    added[relative] = {'type': 'other'}
        diff_id = 'sha256:' + reader.drain()
    for target, opaque in whiteouts:
        hide(view, target, root, keep_directory=opaque)
    view.update(added)
    return diff_id


def compare_image(view, entries):
    """Archive members against the image's /usr/share/dotnet view."""
    identical, differing, absent = 0, [], []
    for name, row in sorted(entries.items()):
        if row['type'] == 'directory':
            continue
        expected = {'type': row['type'], 'bytes': row.get('bytes'), 'sha256': row.get('sha256')} if row['type'] == 'file' else {'type': row['type'], 'linkname': row['linkname']}
        found = view.get(name)
        if found is None:
            absent.append(name)
        elif found == expected:
            identical += 1
        else:
            differing.append(name)
    image_only = sorted(name for name, row in view.items() if row['type'] != 'directory' and name not in entries)
    absent_roots = {}
    for name in absent:
        key = '/'.join(name.split('/')[:2])
        absent_roots[key] = absent_roots.get(key, 0) + 1
    return {'archiveMembersCompared': identical + len(differing) + len(absent), 'identical': identical,
            'differing': differing, 'absentFromImage': len(absent), 'absentFromImageByDirectory': dict(sorted(absent_roots.items())),
            'imageOnly': image_only}


# ---------------------------------------------------------------- verify

def gpgv_version():
    result = subprocess.run(['gpgv', '--version'], capture_output=True, timeout=60)
    require(result.returncode == 0, 'gpgv is not available')
    return result.stdout.decode('utf-8', 'replace').splitlines()[0]


def openssl_version(openssl):
    result = subprocess.run([openssl, 'version'], capture_output=True, timeout=60, env=openssl_environment(None))
    version = result.stdout.decode('utf-8', 'replace').strip()
    found = re.match(r'OpenSSL (\d+)\.(\d+)\.', version)
    require(result.returncode == 0 and found is not None and (int(found.group(1)), int(found.group(2))) >= (3, 2),
            'OpenSSL 3.2 or later (for the codesign purpose) is required, not ' + version)
    return version


def openssl_environment(scratch):
    """No inherited configuration: an empty config file, and only the explicit trust anchor."""
    environment = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}
    if scratch is not None:
        config = Path(scratch) / 'openssl-empty.cnf'
        if not config.exists():
            config.write_text('')
        environment['OPENSSL_CONF'] = str(config)
    return environment


def run_openssl_cms(openssl, scratch, signature, content, anchor, purpose=CMS_PURPOSE, label='verify'):
    """openssl cms -verify over exactly the given bytes, trusting only ``anchor``."""
    signer = Path(scratch) / ('cms-signer-' + label + '.pem')
    chain = Path(scratch) / ('cms-chain-' + label + '.pem')
    for path in (signer, chain):
        if path.exists():
            path.unlink()
    command = [openssl, 'cms', '-verify', '-binary', '-inform', 'DER', '-in', str(signature), '-content', str(content),
               '-CAfile', str(anchor), '-no-CApath', '-no-CAstore', '-purpose', purpose,
               '-signer', str(signer), '-certsout', str(chain), '-out', os.devnull]
    result = subprocess.run(command, capture_output=True, timeout=600, env=openssl_environment(scratch))
    require(len(result.stdout) + len(result.stderr) <= LIMITS['statusOutput'], 'openssl output exceeds its limit')
    outcome = {'result': classify_openssl_cms(result.returncode, result.stderr.decode('utf-8', 'replace')), 'exitCode': result.returncode}
    if outcome['result'] == 'VERIFIED':
        signers = pem_certificates(signer.read_text())
        require(len(signers) == 1, 'openssl reported other than one signer certificate')
        outcome['signerCertificateSha256'] = sha256(signers[0])
        outcome['embeddedCertificateSha256'] = sorted(sha256(der) for der in pem_certificates(chain.read_text()))
    return outcome


def cms_evidence(openssl, scratch, name, signature, content, anchor):
    """Verification plus three controls that must each be refused for their own reason."""
    outcome = run_openssl_cms(openssl, scratch, signature, content, anchor, label=name)
    row = {'openssl': outcome, 'purpose': CMS_PURPOSE, 'trustRootCertificateSha256': CMS_TRUST_ROOT['certificateSha256'],
           'revocationChecked': False}
    changed = Path(scratch) / ('cms-changed-' + name)
    raw = Path(content).read_bytes()
    changed.write_bytes(raw[:-1] + bytes([raw[-1] ^ 0x01]))
    embedded = Path(scratch) / ('cms-embedded-' + name + '.pem')
    embedded.write_text(''.join(pem_of(der) for der in pem_certificates_from_cms(signature)))
    row['controls'] = {
        'changedContent': run_openssl_cms(openssl, scratch, signature, changed, anchor, label=name + '-changed'),
        'embeddedCertificatesAsAnchor': run_openssl_cms(openssl, scratch, signature, content, embedded, label=name + '-embedded'),
        'smimePurpose': run_openssl_cms(openssl, scratch, signature, content, anchor, purpose='smimesign', label=name + '-smime'),
    }
    changed.unlink()
    verified = (outcome['result'] == 'VERIFIED' and outcome['signerCertificateSha256'] == CMS_SIGNER['certificateSha256']
                and all(row['controls'][key]['result'] == expected for key, expected in CMS_CONTROLS.items()))
    row['signatureVerified'] = row['certificateChainVerified'] = verified
    return row


def pem_certificates_from_cms(signature):
    """The certificates the signature itself carries, read as data, for the anchor control."""
    nodes = der_nodes(Path(signature).read_bytes())
    signed_data = nodes[0]['children'][1]['children'][0]['children']
    return [certificate['raw'] for block in signed_data if block['tag'] == 0xA0 for certificate in block['children']]


def run_gpgv(home, keyring, signature, data):
    result = subprocess.run(['gpgv', '--homedir', str(home), '--keyring', str(keyring), '--status-fd', '1', str(signature), str(data)],
                            capture_output=True, timeout=1800)
    require(len(result.stdout) + len(result.stderr) <= LIMITS['statusOutput'], 'gpgv output exceeds its limit')
    return parse_gpgv_status(result.stdout.decode('utf-8', 'replace'), result.returncode)


def text_variants(raw):
    """Encodings a served JSON file could have had when it was signed."""
    variants = {}
    lf = raw.replace(b'\r\n', b'\n')
    variants['crlf-to-lf'] = lf
    variants['lf-to-crlf'] = lf.replace(b'\n', b'\r\n')
    variants['trailing-newline-removed'] = raw.rstrip(b'\r\n')
    variants['trailing-newline-added'] = raw + b'\n'
    variants['bom-added'] = b'\xef\xbb\xbf' + raw
    variants['bom-removed'] = raw[3:] if raw.startswith(b'\xef\xbb\xbf') else raw
    return {name: data for name, data in variants.items() if data != raw}


def file_identity(path):
    digest, size = hashlib.sha256(), 0
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
            size += len(chunk)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def sha512_of(path):
    digest = hashlib.sha512()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def releases_listing(metadata_files):
    """SHA-512 values the (unauthenticated) metadata lists per SDK archive."""
    listed = {}
    releases = json.loads(metadata_files['releases.json'])
    for release in releases.get('releases', []):
        for sdk in [release.get('sdk') or {}] + list(release.get('sdks') or []):
            if sdk.get('version') == SDK_VERSION:
                for row in sdk.get('files', []):
                    if row.get('rid') in SDK_ARCHIVES and row.get('url', '').endswith('.tar.gz'):
                        listed.setdefault('releases.json', {})[row['rid']] = row.get('hash')
    release = json.loads(metadata_files['release.json']).get('release') or {}
    for sdk in [release.get('sdk') or {}] + list(release.get('sdks') or []):
        if sdk.get('version') == SDK_VERSION:
            for row in sdk.get('files', []):
                if row.get('rid') in SDK_ARCHIVES and row.get('url', '').endswith('.tar.gz'):
                    listed.setdefault('release.json', {})[row['rid']] = row.get('hash')
    for line in metadata_files['checksums'].decode('utf-8', 'replace').splitlines():
        parts = line.split()
        for rid in SDK_ARCHIVES:
            if len(parts) == 2 and parts[1] == 'dotnet-sdk-%s-%s.tar.gz' % (SDK_VERSION, rid):
                listed.setdefault('checksums', {})[rid] = parts[0]
    return listed


def running_verifier(repository):
    """Identity of the executing verifier, which must equal the repository copy the record names."""
    running = Path(os.path.realpath(__file__)).read_bytes()
    require(running == (Path(repository) / VERIFIER_PATH).read_bytes(), 'Running verifier differs from the repository copy')
    return identity(running)


def verify(arguments):
    downloads = Path(arguments.downloads).resolve()
    scratch = Path(arguments.scratch).resolve()
    repository = Path(arguments.repository).resolve()
    scratch.mkdir(mode=0o700)
    acquisition = json.loads((downloads / 'acquisition.json').read_text())
    rows = acquisition['downloads']

    def body_path(key):
        row = rows[key]
        require(row.get('httpStatus') == 200 and row.get('file'), key + ' was not downloaded')
        path = downloads / row['file']
        require(file_identity(path) == {'bytes': row['bytes'], 'sha256': row['sha256']}, key + ' changed after acquisition')
        return path

    def transport(key):
        row = dict(rows[key])
        if 'effectiveUrl' in row:
            row['effectiveUrl'] = stable_url(row['effectiveUrl'])
        return {k: row[k] for k in ('url', 'httpStatus', 'effectiveUrl', 'bytes', 'sha256', 'lastModified') if k in row}

    # Release key, parsed as data; gpgv gets a dearmored copy in an empty home.
    armored = body_path('releaseKey').read_bytes()
    require(identity(armored) == RELEASE_KEY_FILE, 'Release key file differs from its pin')
    key_packets = dearmor(armored.decode('ascii'))
    keys = openpgp_keys(key_packets)
    require([row['primaryFingerprint'] for row in keys] == [RELEASE_KEY['primaryFingerprint']], 'Release key fingerprint differs from its pin')
    home = scratch / 'gnupg'
    home.mkdir(mode=0o700)
    keyring = scratch / 'release-key.gpg'
    keyring.write_bytes(key_packets)
    version = gpgv_version()
    running_verifier(repository)
    openssl = arguments.openssl
    openssl_v = openssl_version(openssl)
    root_raw = body_path('cmsTrustRoot').read_bytes()
    require(len(root_raw) == CMS_TRUST_ROOT['bytes'] and sha256(root_raw) == CMS_TRUST_ROOT['certificateSha256'],
            'CMS trust root differs from its pin')
    anchor = scratch / 'cms-trust-root.pem'
    anchor.write_text(pem_of(root_raw))
    verified_at = now()

    # Source half.
    release = json.loads(body_path('githubRelease').read_text())
    tag_ref = json.loads(body_path('githubTagRef').read_text())
    require(release['tag_name'] == TAG and release['published_at'] == RELEASE_PUBLISHED_AT, 'GitHub release differs from its pin')
    require(tag_ref['object']['sha'] == COMMIT and tag_ref['object']['type'] == 'commit', 'Tag does not name the pinned commit')
    signature_path = body_path('tagSignature')
    signature_raw = signature_path.read_bytes()
    assets = {row['name']: row for row in release['assets']}
    signature_asset = assets.get('dotnet-10.0.401.tar.gz.sig') or {}
    require(signature_asset.get('digest') == 'sha256:' + sha256(signature_raw), 'Signature differs from the release asset digest')
    tag_archive = body_path('tagArchive')
    tag_result = run_gpgv(home, keyring, signature_path, tag_archive)
    require(tag_result['result'] == 'VALIDSIG', 'Tag archive signature does not verify')
    require(tag_result['signingFingerprint'] == tag_result['primaryFingerprint'] == RELEASE_KEY['primaryFingerprint'], 'Tag archive was signed by another key')
    require(tag_result['createdAt'] == signature_facts(signature_raw)['createdAt'], 'gpgv and the signature packet disagree on the signature time')
    changed = scratch / 'tag-archive-changed.tar.gz'
    shutil.copyfile(tag_archive, changed)
    with open(changed, 'r+b') as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))
    changed_result = run_gpgv(home, keyring, signature_path, changed)
    changed.unlink()
    restored_result = run_gpgv(home, keyring, signature_path, tag_archive)
    tag_pax, tag_entries, tag_kept = tar_entries(tag_archive, prefix='dotnet-%s/' % SDK_VERSION,
                                                 keep=lambda name: is_notice_name(name) or name in RECIPE_MEMBERS)
    commit_archive = body_path('commitArchive')
    require({'bytes': rows['commitArchive']['bytes'], 'sha256': rows['commitArchive']['sha256']} == {k: COMMIT_ARCHIVE[k] for k in ('bytes', 'sha256')},
            'Commit archive differs from its pin')
    commit_pax, commit_entries, _ = tar_entries(commit_archive, prefix='dotnet-%s/' % COMMIT)
    difference = compare_entries(tag_entries, commit_entries)
    profile_raw = (repository / SOURCE_PROFILE_PATH).read_bytes()
    profile = json.loads(profile_raw)
    source_notices = {name: body for name, body in tag_kept.items() if is_notice_name(name)}
    require(sorted(source_notices) == sorted(name for name, entry in tag_entries.items() if is_notice_name(name) and entry['type'] == 'file'),
            'A source notice file was too large to read')
    source = {
        'tag': TAG, 'commit': COMMIT,
        'githubRelease': {'url': GITHUB_RELEASE_API, 'name': release['name'], 'publishedAt': release['published_at'],
                          'assets': [{'name': row['name'], 'bytes': row['size'], 'digest': row.get('digest')}
                                     for row in sorted(release['assets'], key=lambda row: row['name'])]},
        'tagRef': {'url': GITHUB_TAG_REF_API, 'objectType': tag_ref['object']['type'], 'objectSha': tag_ref['object']['sha'],
                   'authenticated': False},
        'tagArchive': dict(transport('tagArchive'), paxGlobalComment=tag_pax.get('comment'), summary=entry_summary(tag_entries)),
        'signature': dict(transport('tagSignature'), releaseAssetDigest=signature_asset['digest'], facts=signature_facts(signature_raw),
                          gpgv=tag_result, fingerprintAsserted=True,
                          mutationControl={'mutation': 'last byte of the tag archive XOR 0x01', 'changed': changed_result, 'restored': restored_result}),
        'commitArchive': dict(transport('commitArchive'), pinnedBy=SOURCE_PROFILE_PATH, paxGlobalComment=commit_pax.get('comment'),
                              summary=entry_summary(commit_entries)),
        'archiveEquality': {'compared': ['path', 'type', 'mode', 'bytes', 'sha256', 'linkname'],
                            'onlyInTagArchive': difference['onlyInFirst'][:LIMITS['listedDifferences']],
                            'onlyInCommitArchive': difference['onlyInSecond'][:LIMITS['listedDifferences']],
                            'differing': difference['differing'][:LIMITS['listedDifferences']],
                            'differences': sum(len(value) for value in difference.values())},
        'recipe': {'members': [dict(identity(tag_kept[name]), member=name) for name in RECIPE_MEMBERS if name in tag_kept],
                   'operatorProfile': SOURCE_PROFILE_PATH, 'buildArgv': profile['buildArgv'], 'buildArgvSha256': canonical_digest(profile['buildArgv']),
                   'executed': False,
                   'meaning': 'The signed source release and the original build entry point it ships; the repository profile records the build '
                              'command the withdrawn source-build carrier would run. Not run for Gate A.'},
    }

    # Binary half: archives, release metadata and their signatures.
    metadata_files, metadata = {}, []
    for name, url in METADATA:
        path = body_path('metadata:' + name)
        raw = path.read_bytes()
        metadata_files[name] = raw
        row = {'name': name, 'file': transport('metadata:' + name)}
        signature_row = rows['metadataSignature:' + name]
        if signature_row['httpStatus'] == 404:
            row['signature'] = {'url': signature_row['url'], 'httpStatus': 404}
            row['result'] = 'missing'
        else:
            signature_file = body_path('metadataSignature:' + name)
            outcome = run_gpgv(home, keyring, signature_file, path)
            tried = []
            for variant, data in sorted(text_variants(raw).items()):
                variant_path = scratch / ('variant-' + name + '-' + variant)
                variant_path.write_bytes(data)
                tried.append({'variant': variant, 'sha256': sha256(data), 'result': run_gpgv(home, keyring, signature_file, variant_path)['result']})
                variant_path.unlink()
            facts = signature_facts(signature_file.read_bytes())
            row['signature'] = dict(transport('metadataSignature:' + name), facts=facts,
                                    signaturePredatesRelease=facts['createdAt'] < RELEASE_PUBLISHED_AT)
            row['gpgv'] = outcome
            row['result'] = outcome['result']
            row['variantsTried'] = tried
        cms = cms_reference(name, raw)
        if cms is not None:
            cms_row = rows['metadataCms:' + name]
            row['cmsSignature'] = dict(cms, transport=transport('metadataCms:' + name) if cms_row['httpStatus'] == 200 else {'url': cms_row['url'], 'httpStatus': 404})
            if cms_row['httpStatus'] == 200:
                signature_path = body_path('metadataCms:' + name)
                row['cmsSignature'].update(cms_structure(signature_path.read_bytes()))
                row['cmsSignature'].update(cms_evidence(openssl, scratch, name, signature_path, path, anchor))
                if verified_at >= metadata_expiration(cms['expiration']):
                    row['cmsSignature']['signatureVerified'] = row['cmsSignature']['certificateChainVerified'] = False
                    row['cmsSignature']['expiredAtVerification'] = True
            else:
                row['cmsSignature'].update({'signatureVerified': False, 'certificateChainVerified': False})
        metadata.append(row)
    listed = releases_listing(metadata_files)
    archives, archive_entries, archive_notices = [], {}, {}
    for rid in SDK_ARCHIVES:
        path = body_path('sdk:' + rid)
        pin = SDK_ARCHIVES[rid]
        row = dict(transport('sdk:' + rid), rid=rid, role=SDK_ROLES[rid], sha512=sha512_of(path))
        require(row['sha512'] == pin['sha512'], rid + ' archive differs from its SHA-512 pin')
        require((row['bytes'], row['sha256']) == (pin['bytes'], pin['sha256']), rid + ' archive differs from its pin')
        row['signatureProbes'] = [{'url': rows['sdk%s:%s' % (suffix, rid)]['url'], 'httpStatus': rows['sdk%s:%s' % (suffix, rid)]['httpStatus']}
                                  for suffix in ('.sig', '.asc')]
        checksum = rows['sdk.sha512:' + rid]
        row['unsignedChecksumFile'] = {'url': checksum['url'], 'httpStatus': checksum['httpStatus']}
        if checksum['httpStatus'] == 200:
            text = body_path('sdk.sha512:' + rid).read_text().split()
            row['unsignedChecksumFile']['matches'] = bool(text) and text[0].lower() == row['sha512']
        row['listedSha512Matches'] = {name: listed.get(name, {}).get(rid) == row['sha512'] for name in LISTING_FORMATS}
        row['coveredBy'] = sorted(item['name'] for item in metadata if item['name'] in LISTING_FORMATS
                                  and (item.get('cmsSignature') or {}).get('signatureVerified') is True and row['listedSha512Matches'][item['name']])
        row['publisherSignatureVerified'] = bool(row['coveredBy'])
        pax, entries, kept = tar_entries(path, keep=lambda name: is_notice_name(name))
        for name, entry in entries.items():
            if is_notice_name(name) and entry['type'] == 'file' and name not in kept:
                kept[name] = None
        row['summary'] = entry_summary(entries)
        archive_entries[rid] = entries
        archive_notices[rid] = kept
        archives.append(row)
    # This verifier records the blocked snapshot. A signature that now verifies,
    # or a newly published archive signature, needs an extended verifier.
    require(not any(variant['result'] == 'VALIDSIG' for row in metadata for variant in row.get('variantsTried', [])),
            'A re-encoded release metadata copy now verifies; extend this verifier before recording it')
    require({row['name']: row['result'] for row in metadata} == BLOCKED_SNAPSHOT
            and all(row['signature']['signaturePredatesRelease'] for row in metadata if row['result'] == 'BADSIG'),
            'Release metadata signatures differ from the recorded blocked snapshot; extend this verifier before recording them')
    require(all(probe['httpStatus'] == 404 for row in archives for probe in row['signatureProbes']),
            'An archive signature is now published; extend this verifier before recording it')
    issue = json.loads(body_path('upstreamIssue').read_text())
    require(issue['html_url'] == UPSTREAM_ISSUE, 'Upstream issue URL differs')
    verified = all(row['publisherSignatureVerified'] for row in archives)
    binary = {
        'status': 'verified' if verified else 'blocked', 'publisherSignatureVerified': verified,
        'verifiedBy': 'cms-release-metadata' if verified else None,
        'reason': None if verified else CMS_BLOCK_REASON + ' ' + BINARY_BLOCK_REASON,
        'cmsTrust': {'trustRoot': dict(CMS_TRUST_ROOT), 'signer': dict(CMS_SIGNER), 'purpose': CMS_PURPOSE, 'opensslVersion': openssl_v,
                     'systemTrustStoreUsed': False, 'verifiedAt': verified_at,
                     'meaning': 'openssl cms -verify -binary over the exact bytes served, trusting only the pinned root; the signer '
                                'certificate is pinned and must carry the code-signing purpose. Validity is checked at verifiedAt; '
                                'revocation and the RFC 3161 timestamp token are not checked.'},
        'openpgp': {'status': 'blocked', 'reason': BINARY_BLOCK_REASON,
                    'upstreamIssue': {'url': UPSTREAM_ISSUE, 'title': issue['title'], 'state': issue['state'], 'createdAt': issue['created_at'],
                                      'updatedAt': issue['updated_at'], 'observedAt': acquisition['acquiredAt'], 'commentedByThisProject': False}},
        'archives': archives, 'metadata': metadata,
        'unsignedHashesMeaning': 'SHA-512 values listed by unsigned or unverifiable metadata are transport cross-checks only; '
                                 'a hash not covered by a verifying publisher signature is not a publisher attestation.',
    }

    # Consumed SDK members: repository pins against the arm64 archive, and
    # both variants of the pinned image index against their archives.
    pin_sets = repository_pin_sets(repository)
    components = {'archive': 'linux-musl-arm64', 'pinSets': []}
    for name in sorted(pin_sets):
        components['pinSets'].append(dict(match_pins(pin_sets[name], archive_entries['linux-musl-arm64']), name=name, path=PIN_SETS[name]['path']))
    index_raw = body_path('imageIndex').read_bytes()
    require('sha256:' + sha256(index_raw) == IMAGE_INDEX, 'Image index differs from its digest')
    index = json.loads(index_raw)
    images = []
    for platform, spec in sorted(IMAGE_PLATFORMS.items()):
        listed_manifests = [row['digest'] for row in index['manifests'] if row['platform'].get('architecture') == platform and row['platform'].get('os') == 'linux']
        require(listed_manifests == [spec['manifest']], 'Image index does not list the pinned %s manifest' % platform)
        manifest_raw = body_path('imageManifest:' + platform).read_bytes()
        require('sha256:' + sha256(manifest_raw) == spec['manifest'], 'Image manifest differs from its digest in the pinned index')
        manifest = json.loads(manifest_raw)
        config_raw = body_path('imageConfig:' + platform).read_bytes()
        require('sha256:' + sha256(config_raw) == manifest['config']['digest'], 'Image config differs from its digest')
        config = json.loads(config_raw)
        diff_ids = config['rootfs']['diff_ids']
        require(len(diff_ids) == len(manifest['layers']), 'Image layers and diff_ids differ in number')
        view, layers = {}, []
        for layer, diff_id in zip(manifest['layers'], diff_ids):
            key = 'imageLayer:' + layer['digest']
            require(rows[key]['sha256'] == layer['digest'][7:] and rows[key]['bytes'] == layer['size'], 'Image layer differs from its digest')
            require(apply_layer(view, body_path(key)) == diff_id, 'Image layer differs from its diff_id')
            layers.append({'digest': layer['digest'], 'bytes': layer['size'], 'diffId': diff_id})
        environment = sorted(value for value in config['config'].get('Env', []) if value.startswith(('DOTNET_SDK_VERSION=', 'DOTNET_VERSION=', 'ASPNET_VERSION=')))
        comparison = compare_image(view, archive_entries[spec['rid']])
        images.append(dict(comparison, platform=platform, manifest=spec['manifest'], config=manifest['config']['digest'], rid=spec['rid'],
                           layers=layers, environment=environment))
    components['images'] = {'index': IMAGE_INDEX, 'repository': IMAGE_REPOSITORY, 'dockerfiles': list(IMAGE_DOCKERFILES),
                            'nonSdkDockerfiles': list(IMAGE_NON_SDK_DOCKERFILES), 'variants': images}

    # Notices: every notice-named member of each archive against the source release.
    notices = {'sourceNoticeFiles': len(source_notices), 'sourceNoticeFilesSha256': canonical_digest(sorted([name, sha256(body)] for name, body in source_notices.items())),
               'sourceRootNotices': [dict(identity(source_notices[name]), member=name) for name in SOURCE_ROOT_NOTICES if name in source_notices],
               'archives': []}
    for rid in SDK_ARCHIVES:
        rows_for_archive = [reconcile_notice(name, body, source_notices) if body is not None else
                            dict({k: archive_entries[rid][name][k] for k in ('bytes', 'sha256')}, member=name, relation='unread')
                            for name, body in sorted(archive_notices[rid].items())]
        notices['archives'].append({'rid': rid, 'members': rows_for_archive})

    record = assemble(source, binary, components, notices, keys, version, acquisition['acquiredAt'], repository)
    check_record(record)
    cross_check(record, repository)
    with open(arguments.record, 'x') as handle:
        json.dump(record, handle, indent=2, sort_keys=False)
        handle.write('\n')
    return record


def assemble(source, binary, components, notices, keys, gpgv, observed_at, repository):
    unresolved = []
    requirements = {}
    requirements['selectedArchivesPinnedBySizeAndSha256'] = {'state': 'verified'}
    if binary['publisherSignatureVerified']:
        covering = sorted({name for row in binary['archives'] for name in row['coveredBy']})
        requirements['publisherSignatureOverSelectedArchivesWithPinnedKey'] = {
            'state': 'verified', 'route': 'CMS signatures of %s by the pinned .NET Release signer under the pinned DigiCert Trusted Root G4, '
                                          'each listing the SHA-512 of the selected archives it covers.' % ' and '.join(covering)}
    else:
        requirements['publisherSignatureOverSelectedArchivesWithPinnedKey'] = {'state': 'not-verified', 'reason': binary['reason']}
        unresolved.append({'id': 'binary-publisher-signature', 'upstreamIssue': UPSTREAM_ISSUE, 'reason': binary['reason']})
    source_ok = source_equal(source)
    requirements['sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit'] = {'state': 'verified'} if source_ok else {
        'state': 'not-verified', 'reason': 'The signed tag archive and the pinned commit archive differ.'}
    if not source_ok:
        unresolved.append({'id': 'source-archive-equality', 'reason': 'The signed tag archive and the pinned commit archive differ.'})
    recipe_ok = source['recipe']['members'] == RECIPE_PINS
    requirements['buildRecipeReference'] = {'state': 'verified'} if recipe_ok else {
        'state': 'not-verified', 'reason': 'The signed source archive lacks a recipe member.'}
    if not recipe_ok:
        unresolved.append({'id': 'recipe', 'reason': 'The signed source archive lacks a recipe member.'})
    components_ok = True
    for row in components['pinSets']:
        if row['missing'] or row['differing']:
            components_ok = False
            unresolved.append({'id': 'pins:' + row['name'], 'reason': 'Repository pins missing from or differing with the selected archive.'})
    for row in components['images']['variants']:
        if row['differing'] or row['imageOnly'] or row['absentFromImage']:
            components_ok = False
            unresolved.append({'id': 'image:' + row['platform'], 'reason': 'Image files under /usr/share/dotnet differ from or are absent in the %s archive.' % row['rid']})
    requirements['consumedSdkMembersMatchSelectedArchives'] = {'state': 'verified'} if components_ok else {
        'state': 'not-verified', 'reason': 'Some consumed SDK members are not matched to the selected archives.'}
    notices_ok = True
    for archive in notices['archives']:
        for row in archive['members']:
            if not notice_reconciled(row):
                notices_ok = False
                unresolved.append({'id': 'notice:%s:%s' % (archive['rid'], row['member']), 'reason': notice_gap_reason(row)})
    requirements['completeNoticesReconciledWithSource'] = {'state': 'verified'} if notices_ok else {
        'state': 'not-verified', 'reason': 'Some archive notices are not reconciled with the notices of the signed source release.'}
    requirements['a02DependencyClosed'] = {'state': 'not-verified', 'reason': 'The closure plan makes A05 closure depend on A02, which is open.'}
    unresolved.append({'id': 'a02', 'reason': 'A02 is open; A05 closure depends on it.'})
    closed = not unresolved and all(value['state'] == 'verified' for value in requirements.values())
    verifier = Path(os.path.realpath(__file__)).read_bytes()
    return {
        'schemaVersion': SCHEMA_VERSION,
        'profile': PROFILE,
        'scope': 'Publisher attestation of the .NET SDK 10.0.401 archives and their dotnet/dotnet source release for Gate A A05. '
                 'Not a source build, reproduction or historical byte equality.',
        'classification': 'publisher-attested',
        'classificationMeaning': 'The producer is on the publisher-attested path; the attestation is attained only when '
                                 'classificationAttained (equal to a05Closed) is true.',
        'classificationAttained': closed,
        'sourceBuildClaimed': False,
        'reproductionClaimed': False,
        'historicalByteEqualityClaimed': False,
        'observedAt': observed_at,
        'verifier': dict(identity(verifier), path=VERIFIER_PATH),
        'operatorExecution': {'trust': 'explicit --operator-trust-execution CLI step', 'programsRun': ['gpgv', 'openssl'], 'gpgvVersion': gpgv,
                              'gpgvHome': 'new empty directory; keyring is the dearmored release key only',
                              'opensslTrust': 'pinned root as the only CA file; no CA path, no CA store, empty configuration',
                              'dotnetOrProjectCodeExecuted': False, 'buildScriptsRun': False, 'archivesExtractedToDisk': False,
                              'describedAsSandboxed': False},
        'releaseKey': {'url': RELEASE_KEY['url'], 'file': RELEASE_KEY_FILE, 'primaryFingerprint': RELEASE_KEY['primaryFingerprint'],
                       'signingKeyId': RELEASE_KEY['primaryFingerprint'][-16:], 'keys': keys, 'fingerprintAsserted': True},
        'source': source,
        'binary': binary,
        'components': components,
        'notices': notices,
        'unresolvedInputs': unresolved,
        'publisherAttestations': [],
        'requirements': requirements,
        'a05Closed': closed,
        'gateAComplete': False,
    }


def notice_gap_reason(row):
    if row['relation'] == 'unread':
        return 'The notice exceeds the read limit and was not compared.'
    if row['relation'] == 'sections':
        return ('%d of %d notice sections have no identical section, and no contained body text, in the notice files of the signed source release.'
                % (len(row['unmatchedSections']), row['sections']))
    return 'No identical notice text in the source release.'


def source_equal(source):
    return (source['archiveEquality']['differences'] == 0 and source['tagArchive']['summary'] == source['commitArchive']['summary']
            and source['tagArchive']['summary']['entries'] > 0)



# ----------------------------------------------------------- check-record

def check_gpgv_row(row, label):
    require(row.get('result') in GPGV_RESULTS, label + ': unknown gpgv result')
    if row['result'] == 'VALIDSIG':
        require(row.get('exitCode') == 0, label + ': a valid signature needs gpgv exit 0')
    else:
        require(isinstance(row.get('exitCode'), int) and row['exitCode'] != 0, label + ': a bad or unverifiable signature cannot have gpgv exit 0')


def pinned_validsig(row):
    return (row.get('result') == 'VALIDSIG' and row.get('exitCode') == 0
            and row.get('signingFingerprint') == row.get('primaryFingerprint') == RELEASE_KEY['primaryFingerprint'])


def check_record(record):
    """Structural, data-only re-check of a committed evidence record."""
    require(record.get('schemaVersion') == SCHEMA_VERSION and record.get('profile') == PROFILE, 'Unknown record schema or profile')
    require(record.get('classification') == 'publisher-attested', 'Record classification is not publisher-attested')
    require(record.get('sourceBuildClaimed') is False, 'A publisher-attested record cannot claim a source build')
    for claim in ('reproductionClaimed', 'historicalByteEqualityClaimed'):
        require(record.get(claim) is False, 'A publisher-attested record cannot claim ' + claim)
    require(record.get('gateAComplete') is False, 'This record cannot complete Gate A')
    require(record.get('publisherAttestations') == [], 'Unexpected publisher attestation entries')
    execution = record['operatorExecution']
    require(execution['programsRun'] == ['gpgv', 'openssl'] and execution['dotnetOrProjectCodeExecuted'] is False and execution['buildScriptsRun'] is False
            and execution['describedAsSandboxed'] is False, 'Operator execution claims more than gpgv and openssl')

    key = record['releaseKey']
    require(key['url'] == RELEASE_KEY['url'] and key['file'] == RELEASE_KEY_FILE, 'Release key source differs from its pin')
    require(key['primaryFingerprint'] == RELEASE_KEY['primaryFingerprint'], 'Release key fingerprint differs from its pin')
    require(key['signingKeyId'] == RELEASE_KEY['primaryFingerprint'][-16:], 'Signing key id is not the pinned key')
    require([row['primaryFingerprint'] for row in key['keys']] == [RELEASE_KEY['primaryFingerprint']], 'Release key block holds another primary key')
    require(key['fingerprintAsserted'] is True, 'Release key fingerprint was recorded but not asserted')

    source = record['source']
    require(source['tag'] == TAG and source['commit'] == COMMIT, 'Source release identity differs from its pin')
    require(source['tagRef']['objectSha'] == COMMIT and source['tagRef']['objectType'] == 'commit', 'Tag does not name the pinned commit')
    require(source['githubRelease']['publishedAt'] == RELEASE_PUBLISHED_AT, 'Release date differs from its pin')
    require(source['tagArchive']['url'] == TAG_ARCHIVE_URL and source['signature']['url'] == TAG_SIGNATURE_URL, 'Source archive or signature URL differs')
    require(source['tagArchive']['paxGlobalComment'] == COMMIT, 'Signed tag archive does not carry the pinned commit')
    require({k: source['tagArchive'].get(k) for k in ('bytes', 'sha256')} == TAG_ARCHIVE and source['tagArchive'].get('httpStatus') == 200,
            'Signed tag archive identity differs from its pin')
    signature = source['signature']
    assets = [row for row in source['githubRelease']['assets'] if row['name'] == TAG_SIGNATURE_ASSET]
    require(signature.get('httpStatus') == 200 and len(assets) == 1 and assets[0]['bytes'] == signature['bytes']
            and assets[0]['digest'] == 'sha256:' + signature['sha256'], 'Signature differs from its release asset')
    check_gpgv_row(signature['gpgv'], 'tag archive')
    require(pinned_validsig(signature['gpgv']), 'Tag archive signature is not a valid signature by the pinned key')
    require(signature['gpgv'].get('createdAt') == signature['facts']['createdAt'], 'gpgv and the signature packet disagree on the signature time')
    require(signature['fingerprintAsserted'] is True, 'Signature fingerprint was recorded but not asserted')
    require(signature['facts']['issuerKeyId'] == RELEASE_KEY['primaryFingerprint'][-16:], 'Signature issuer is not the pinned key')
    require(signature['releaseAssetDigest'] == 'sha256:' + signature['sha256'], 'Signature differs from its release asset digest')
    control = signature['mutationControl']
    check_gpgv_row(control['changed'], 'changed tag archive')
    require(control['changed']['result'] == 'BADSIG' and control['changed']['exitCode'] == 1, 'Changed tag archive was not refused for a bad signature')
    require(pinned_validsig(control['restored']), 'Unchanged tag archive did not verify again after the control')
    commit = source['commitArchive']
    require({k: commit[k] for k in ('url', 'bytes', 'sha256')} == COMMIT_ARCHIVE, 'Pinned commit archive differs from its pin')
    require(commit['paxGlobalComment'] == COMMIT, 'Commit archive does not carry the pinned commit')
    equality = source['archiveEquality']
    listed = len(equality['onlyInTagArchive']) + len(equality['onlyInCommitArchive']) + len(equality['differing'])
    require(equality['differences'] >= listed, 'Archive difference count is smaller than the listed differences')
    recipe = source['recipe']
    require(recipe['executed'] is False and recipe['buildArgvSha256'] == canonical_digest(recipe['buildArgv']), 'Recipe reference is inconsistent')
    recipe_ok = recipe['members'] == RECIPE_PINS

    binary = record['binary']
    archives = {row['rid']: row for row in binary['archives']}
    require(sorted(archives) == sorted(SDK_ARCHIVES) and len(archives) == len(binary['archives']), 'SDK archive set differs')
    for rid, row in archives.items():
        pin = SDK_ARCHIVES[rid]
        require(row['url'] == SDK_BASE_URL + 'dotnet-sdk-%s-%s.tar.gz' % (SDK_VERSION, rid) and row['role'] == SDK_ROLES[rid], rid + ' archive URL or role differs')
        require(row['sha512'] == pin['sha512'] and (row['bytes'], row['sha256']) == (pin['bytes'], pin['sha256']), rid + ' archive differs from its pin')
        require(row['summary'] == pin['summary'], rid + ' archive inventory differs from its pin')
        require(sorted(row['listedSha512Matches']) == sorted(LISTING_FORMATS), rid + ' listing outcomes differ from the supported formats')
        require([probe['url'] for probe in row['signatureProbes']] == [row['url'] + '.sig', row['url'] + '.asc'], rid + ' signature probes differ')
        for probe in row['signatureProbes']:
            require(probe['httpStatus'] in (200, 404), rid + ' signature probe has no outcome')
            require(probe['httpStatus'] == 404, rid + ' has a published signature this verifier does not evaluate')
    metadata = {row['name']: row for row in binary['metadata']}
    require(sorted(metadata) == sorted(name for name, _ in METADATA) and len(metadata) == len(binary['metadata']), 'Release metadata set differs')
    for name, url in METADATA:
        row = metadata[name]
        require(row['file']['url'] == url and row['signature']['url'] == url + '.sig', name + ' URL differs')
        if row['result'] == 'missing':
            require(row['signature'].get('httpStatus') == 404 and 'gpgv' not in row, name + ': a missing signature cannot have a gpgv outcome')
            continue
        require(row['signature'].get('httpStatus') == 200, name + ': a signature outcome needs a downloaded signature')
        check_gpgv_row(row['gpgv'], name)
        require(row['result'] == row['gpgv']['result'], name + ': result differs from its gpgv outcome')
        facts = row['signature']['facts']
        require(row['signature']['signaturePredatesRelease'] is (facts['createdAt'] < RELEASE_PUBLISHED_AT), name + ': signature date comparison is inconsistent')
        if row['result'] == 'VALIDSIG':
            require(row['gpgv'].get('createdAt') == facts['createdAt'], name + ': gpgv and the signature packet disagree on the signature time')
        if row['result'] == 'BADSIG':
            require(sorted(variant['variant'] for variant in row['variantsTried']) == sorted(BADSIG_VARIANTS), name + ': encoding controls differ from the recorded set')
        for variant in row['variantsTried']:
            require(variant['result'] in GPGV_RESULTS, name + ': variant without a gpgv result')
            require(variant['result'] != 'VALIDSIG', name + ': a re-encoded copy verifies, which this verifier does not evaluate')
    trust = binary['cmsTrust']
    require(trust['trustRoot'] == CMS_TRUST_ROOT and trust['signer'] == CMS_SIGNER and trust['purpose'] == CMS_PURPOSE
            and trust['systemTrustStoreUsed'] is False, 'CMS trust root, signer or purpose differs from its pin')
    cms_verified = set()
    for name, row in metadata.items():
        cms = row.get('cmsSignature')
        if cms is None:
            continue
        require(isinstance(cms.get('signatureVerified'), bool) and cms['certificateChainVerified'] is cms['signatureVerified'],
                name + ': CMS verification flags are inconsistent')
        require(cms.get('revocationChecked', False) is False and cms.get('timestampVerified', False) is False,
                name + ': this verifier checks neither revocation nor the timestamp token')
        if cms['signatureVerified']:
            outcome = cms.get('openssl') or {}
            require(outcome.get('result') == 'VERIFIED' and outcome.get('exitCode') == 0, name + ': CMS signature claimed verified without an openssl verification')
            require(outcome.get('signerCertificateSha256') == CMS_SIGNER['certificateSha256'], name + ': CMS signer differs from the pinned signer')
            require(CMS_SIGNER['certificateSha256'] in outcome.get('embeddedCertificateSha256', []), name + ': CMS signer is not among the signature certificates')
            require(cms['trustRootCertificateSha256'] == CMS_TRUST_ROOT['certificateSha256'] and cms['purpose'] == CMS_PURPOSE,
                    name + ': CMS was verified under another root or purpose')
            transport = cms.get('transport', {})
            digest = re.compile(r'[0-9a-f]{64}')
            require(cms.get('detached') is True and transport.get('httpStatus') == 200 and transport.get('bytes', 0) > 0
                    and digest.fullmatch(str(transport.get('sha256'))) is not None
                    and transport.get('url') == row['file']['url'].rsplit('/', 1)[0] + '/' + str(cms.get('file')),
                    name + ': CMS signature is not a downloaded detached signature named by its metadata')
            require(row['file'].get('httpStatus') == 200 and row['file'].get('bytes', 0) > 0 and digest.fullmatch(str(row['file'].get('sha256'))) is not None,
                    name + ': CMS-signed metadata content was not downloaded')
            require(trust.get('verifiedAt', '') < metadata_expiration(cms.get('expiration')), name + ': CMS-signed metadata had expired when verified')
            for control, expected in CMS_CONTROLS.items():
                found = cms['controls'][control]
                require(found['result'] == expected and isinstance(found['exitCode'], int) and not isinstance(found['exitCode'], bool) and found['exitCode'] != 0,
                        name + ': CMS control %s was not refused as %s' % (control, expected))
            cms_verified.add(name)
        elif 'openssl' in cms:
            require(cms['openssl']['result'] in CMS_RESULTS, name + ': unknown CMS outcome')
    covering = [row for row in metadata.values() if row['result'] == 'VALIDSIG' and pinned_validsig(row['gpgv'])
                and row['signature']['signaturePredatesRelease'] is False]
    openpgp_signed = bool(covering) and all(any(row['listedSha512Matches'].get(item['name']) is True for item in covering) for row in archives.values())
    for row in archives.values():
        expected = sorted(name for name in cms_verified if name in LISTING_FORMATS and row['listedSha512Matches'][name] is True)
        require(row['coveredBy'] == expected, row['rid'] + ' CMS coverage differs from the verified listing signatures')
    cms_signed = all(row['coveredBy'] for row in archives.values())
    verified = binary['publisherSignatureVerified']
    require(isinstance(verified, bool), 'publisherSignatureVerified must be a boolean')
    require(not verified or openpgp_signed or cms_signed,
            'Binary half claims a publisher signature that no verifying signature by the pinned key covers')
    require(binary['verifiedBy'] == (None if not verified else 'cms-release-metadata' if cms_signed else 'openpgp-release-metadata'),
            'Binary half names another verifying route')
    for row in archives.values():
        require(row['publisherSignatureVerified'] is (bool(row['coveredBy']) or openpgp_signed), row['rid'] + ' signature state differs from its coverage')
    require(verified is all(row['publisherSignatureVerified'] for row in archives.values()), 'Binary signature state differs from its archives')
    require(binary['status'] == ('verified' if verified else 'blocked'), 'Binary status differs from its signature evidence')
    openpgp = binary['openpgp']
    require(openpgp['status'] == ('verified' if openpgp_signed else 'blocked'), 'OpenPGP route status differs from its evidence')
    if not openpgp_signed:
        require(openpgp['upstreamIssue']['url'] == UPSTREAM_ISSUE and openpgp['upstreamIssue']['commentedByThisProject'] is False,
                'Blocked OpenPGP route lacks its upstream report')
        require(openpgp['reason'] == BINARY_BLOCK_REASON and {name: row['result'] for name, row in metadata.items()} == BLOCKED_SNAPSHOT
                and all(row['signature']['signaturePredatesRelease'] for row in metadata.values() if row['result'] == 'BADSIG'),
                'Blocked reason differs from the observed signature outcomes')
    if not verified:
        require(binary['reason'] == CMS_BLOCK_REASON + ' ' + BINARY_BLOCK_REASON, 'Blocked reason differs from the observed signature outcomes')

    components = record['components']
    require(components['archive'] == 'linux-musl-arm64', 'Pins are matched against another archive')
    sets = {row['name']: row for row in components['pinSets']}
    require(sorted(sets) == sorted(PIN_SETS) and len(sets) == len(components['pinSets']), 'Pin set list differs')
    components_ok = True
    for name, row in sets.items():
        require(row['pins'] == PIN_SETS[name]['count'] and row['path'] == PIN_SETS[name]['path'], name + ' pin count or source differs')
        require(row['matched'] + len(row['missing']) + len(row['differing']) == row['pins'], name + ' pin outcome counts are inconsistent')
        components_ok = components_ok and row['matched'] == row['pins']
    images = components['images']
    require(images['index'] == IMAGE_INDEX and images['dockerfiles'] == list(IMAGE_DOCKERFILES)
            and images.get('nonSdkDockerfiles') == list(IMAGE_NON_SDK_DOCKERFILES), 'Image index or consumer list differs')
    variants = {row['platform']: row for row in images['variants']}
    require(sorted(variants) == sorted(IMAGE_PLATFORMS) and len(variants) == len(images['variants']), 'Image variant set differs')
    for platform, row in variants.items():
        spec = IMAGE_PLATFORMS[platform]
        require(row['manifest'] == spec['manifest'] and row['rid'] == spec['rid'] and row['config'] == spec['config'], platform + ' variant differs from its pin')
        require(canonical_digest(row['layers']) == spec['layerChainSha256'], platform + ' layer chain differs from its pin')
        require(row['identical'] + len(row['differing']) + row['absentFromImage'] == row['archiveMembersCompared'], platform + ' comparison counts are inconsistent')
        counts = archives[spec['rid']]['summary']['byType']
        require(row['archiveMembersCompared'] == sum(value for kind, value in counts.items() if kind != 'directory'),
                platform + ' comparison does not cover every archive member')
        require(row['identical'] > 0, platform + ' comparison matched nothing')
        components_ok = components_ok and not row['differing'] and not row['imageOnly'] and not row['absentFromImage']

    notices = record['notices']
    require([row['member'] for row in notices['sourceRootNotices']] == list(SOURCE_ROOT_NOTICES), 'Source release root notices are missing')
    require(sorted(row['rid'] for row in notices['archives']) == sorted(SDK_ARCHIVES), 'Notice archives differ')
    expected_unresolved = set()
    unresolved_ids = {row.get('id') for row in record['unresolvedInputs']}
    notices_ok = True
    for archive in notices['archives']:
        members = [row['member'] for row in archive['members']]
        require(sorted(members) == sorted(ARCHIVE_NOTICE_MEMBERS), archive['rid'] + ' archive notice inventory differs')
        for row in archive['members']:
            require(row['relation'] in NOTICE_RELATIONS, 'Unknown notice relation')
            if row['relation'] in ('byte-identical', 'text-identical-after-line-ending-normalisation'):
                require(row['sourceMembers'], 'Reconciled notice without a source member')
            if row['relation'] == 'sections':
                require(row['sectionsMatched'] + len(row['unmatchedSections']) == row['sections'] and sum(row['matchedBy'].values()) == row['sectionsMatched'],
                        'Notice section counts are inconsistent')
            if not notice_reconciled(row):
                notices_ok = False
                expected_unresolved.add('notice:%s:%s' % (archive['rid'], row['member']))
                require('notice:%s:%s' % (archive['rid'], row['member']) in unresolved_ids, 'Unreconciled notice is not an unresolved input: ' + row['member'])

    for row in record['unresolvedInputs']:
        require(row.get('id') and row.get('reason'), 'Unresolved input without id and reason')
    requirements = record['requirements']
    require(sorted(requirements) == sorted(REQUIREMENTS), 'Requirement set differs')
    for name, value in requirements.items():
        require(value['state'] in ('verified', 'not-verified') and (value['state'] == 'verified' or value.get('reason')), 'Requirement %s lacks a state or reason' % name)
    expect = {
        'selectedArchivesPinnedBySizeAndSha256': True,
        'publisherSignatureOverSelectedArchivesWithPinnedKey': verified,
        'sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit': source_equal(source),
        'buildRecipeReference': recipe_ok,
        'consumedSdkMembersMatchSelectedArchives': components_ok,
        'completeNoticesReconciledWithSource': notices_ok,
    }
    for name, ok in expect.items():
        require((requirements[name]['state'] == 'verified') is ok, 'Requirement %s state differs from its evidence' % name)
    if not verified:
        require('binary-publisher-signature' in unresolved_ids, 'Blocked binary half is not an unresolved input')
    # This profile holds no A02 closure evidence, so it cannot report A02 closed.
    require(requirements['a02DependencyClosed']['state'] == 'not-verified', 'A02 closure is not evidenced by this record')
    require('a02' in unresolved_ids, 'Open A02 dependency is not an unresolved input')
    # The unresolved list is the operator's work list: exactly the failed checks, once each.
    expected_unresolved.add('a02')
    if not verified:
        expected_unresolved.add('binary-publisher-signature')
    if not source_equal(source):
        expected_unresolved.add('source-archive-equality')
    if not recipe_ok:
        expected_unresolved.add('recipe')
    expected_unresolved.update('pins:' + name for name, row in sets.items() if row['matched'] != row['pins'])
    expected_unresolved.update('image:' + platform for platform, row in variants.items() if row['differing'] or row['imageOnly'] or row['absentFromImage'])
    recorded = [row['id'] for row in record['unresolvedInputs']]
    require(len(recorded) == len(set(recorded)) and set(recorded) == expected_unresolved, 'Unresolved inputs differ from the failed checks')
    closable = not record['unresolvedInputs'] and all(value['state'] == 'verified' for value in requirements.values())
    require(isinstance(record.get('a05Closed'), bool), 'a05Closed must be a boolean')
    require(record['a05Closed'] is closable, 'a05Closed must be true only with every requirement verified and no unresolved input')
    require(record.get('classificationAttained') is record['a05Closed'], 'Publisher attestation is attained only when A05 closes')
    return {'unresolved': len(record['unresolvedInputs']), 'a05Closed': record['a05Closed'], 'binaryStatus': binary['status'],
            'verifiedRequirements': sorted(name for name, value in requirements.items() if value['state'] == 'verified')}


def cross_check(record, root):
    """Bind the record to the repository records it reuses, and refuse a stale verifier."""
    root = Path(root)
    verifier = (root / VERIFIER_PATH).read_bytes()
    require(record['verifier'] == dict(identity(verifier), path=VERIFIER_PATH), 'Record was produced by a different verifier revision')
    profile = json.loads((root / SOURCE_PROFILE_PATH).read_text())
    require(profile['source']['commit'] == COMMIT and profile['source']['tag'] == TAG, 'Source pins differ from the SDK 10 producer profile')
    require({k: profile['source']['archive'][k] for k in ('url', 'bytes', 'sha256')} == COMMIT_ARCHIVE, 'Commit archive pin differs from the SDK 10 producer profile')
    require(record['source']['recipe']['buildArgvSha256'] == canonical_digest(profile['buildArgv']), 'Recipe argv differs from the SDK 10 producer profile')
    comparison = json.loads((root / ARM64_COMPARISON_RECORD).read_text())
    arm64 = [row for row in find_key(comparison, 'sdkComparisons') if row['rid'] == 'linux-musl-arm64']
    require(len(arm64) == 1 and arm64[0]['acceptedSelectedBytes'] is True, 'Retained arm64 SDK selection is missing')
    pin = SDK_ARCHIVES['linux-musl-arm64']
    require({k: arm64[0][k] for k in ('bytes', 'sha256', 'sha512')} == {k: pin[k] for k in ('bytes', 'sha256', 'sha512')},
            'Selected arm64 archive differs from the retained selection')
    notices = {re.sub(r'^\./', '', row['sourceMember']): row for row in find_key(comparison, 'retainedNoticeInputs')
               if row['source'] == SDK_BASE_URL + 'dotnet-sdk-10.0.401-linux-musl-arm64.tar.gz'}
    archive = [row for row in record['notices']['archives'] if row['rid'] == 'linux-musl-arm64'][0]
    members = {row['member']: row for row in archive['members']}
    for name in ARCHIVE_NOTICES:
        retained = notices[name]
        require((retained['bytes'], retained['sha256']) == (members[name]['bytes'], members[name]['sha256']), name + ' differs from the retained notice input')
        stored = (root / Path(ARM64_COMPARISON_RECORD).parent / retained['file']).read_bytes()
        require(identity(stored) == {'bytes': retained['bytes'], 'sha256': retained['sha256']}, name + ' retained copy differs from its pin')
    pin_sets = repository_pin_sets(root)
    for row in record['components']['pinSets']:
        require(row['pinsSha256'] == canonical_digest(pin_sets[row['name']]), row['name'] + ' pins differ from the repository source')
    users = sorted('scripts/' + path.name for path in (root / 'scripts').glob('*.Dockerfile') if IMAGE_INDEX in path.read_text())
    require(users == sorted(IMAGE_DOCKERFILES + IMAGE_NON_SDK_DOCKERFILES), 'Dockerfiles using the pinned SDK image index differ from the listed consumers')
    for path in IMAGE_DOCKERFILES + IMAGE_NON_SDK_DOCKERFILES:
        text = (root / path).read_text()
        require(re.search(r'^FROM ' + re.escape(IMAGE_REPOSITORY + '@' + IMAGE_INDEX) + r'(\s+AS\s+\S+)?\s*$', text, re.M) is not None,
                path + ' does not use the pinned SDK image index')
    for path in IMAGE_NON_SDK_DOCKERFILES:
        require('/usr/share/dotnet' not in (root / path).read_text(), path + ' copies SDK files but is not listed as an SDK consumer')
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
    commands.choices['verify'].add_argument('--downloads', required=True)
    commands.choices['verify'].add_argument('--scratch', required=True)
    commands.choices['verify'].add_argument('--record', required=True)
    commands.choices['verify'].add_argument('--repository', required=True)
    commands.choices['verify'].add_argument('--openssl', default='openssl', help='OpenSSL 3.2 or later; LibreSSL is refused')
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
            print(json.dumps({'a05Closed': record['a05Closed'], 'unresolved': len(record['unresolvedInputs'])}))
        return 0
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
