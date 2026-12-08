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
import copy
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
# Fields the tag-archive and commit-archive comparison covers for each entry.
ARCHIVE_COMPARED_FIELDS = ('path', 'type', 'mode', 'bytes', 'sha256', 'linkname')

# The 10.0.4xx source release holds only the SDK-band repositories. Its shared
# components (runtime, host, ASP.NET Core, Windows Desktop) are the 10.0.12
# packages built from the 10.0.1xx source release of the same .NET release,
# which the signed 10.0.401 archive names by commit in the SDK's dependency
# manifest. That release is signed by the same key.
SHARED_TAG = 'v10.0.112'
SHARED_COMMIT = '95017c711e6afc1085133d440e42b4bd78155701'
SHARED_RELEASE_PUBLISHED_AT = '2026-09-09T13:06:10Z'
SHARED_TAG_ARCHIVE_URL = 'https://github.com/dotnet/dotnet/archive/refs/tags/v10.0.112.tar.gz'
SHARED_TAG_SIGNATURE_ASSET = 'dotnet-10.0.112.tar.gz.sig'
SHARED_TAG_SIGNATURE_URL = 'https://github.com/dotnet/dotnet/releases/download/v10.0.112/' + SHARED_TAG_SIGNATURE_ASSET
SHARED_TAG_ARCHIVE = {'bytes': 487631268, 'sha256': '0107a6a9aca7635fcb66a90dd22269e42640797ce2ba0731c8669ba59f4e310d'}
SHARED_RELEASE_API = 'https://api.github.com/repos/dotnet/dotnet/releases/tags/v10.0.112'
SHARED_TAG_REF_API = 'https://api.github.com/repos/dotnet/dotnet/git/ref/tags/v10.0.112'
# The member of the signed 10.0.401 archive that names the shared-component commit.
SHARED_BINDING_MEMBER = 'src/sdk/eng/Version.Details.xml'
SHARED_BINDING_FILE = {'bytes': 32336, 'sha256': '0a342a9ff7ef6754c86d1b76ea5ce0f38d52f97ddee004019f2526a3d428ef6c'}
SHARED_BINDING_DEPENDENCIES = ('Microsoft.NETCore.App.Ref', 'Microsoft.AspNetCore.App.Ref', 'Microsoft.WindowsDesktop.App.Ref',
                               'Microsoft.NET.Sdk.WindowsDesktop')
# The rows of the pinned manifest for those dependencies, as published.
SHARED_BINDING_URI = 'https://dev.azure.com/dnceng/internal/_git/dotnet-dotnet'
SHARED_BINDING_ROWS = tuple({'name': name, 'version': version, 'uri': SHARED_BINDING_URI, 'sha': '95017c711e6afc1085133d440e42b4bd78155701'}
                            for name, version in (('Microsoft.NETCore.App.Ref', '10.0.12'), ('Microsoft.AspNetCore.App.Ref', '10.0.12'),
                                                  ('Microsoft.WindowsDesktop.App.Ref', '10.0.12'),
                                                  ('Microsoft.NET.Sdk.WindowsDesktop', '10.0.12-servicing.26422.108')))
DEPENDENCY = re.compile(r'<Dependency\s+Name="([^"]+)"\s+Version="([^"]+)"\s*>\s*<Uri>([^<]*)</Uri>\s*<Sha>([0-9a-f]{40})</Sha>')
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
RECORD_PATH = 'scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json'
# A05 closure depends on A02. Its state is the A02 row of the closure plan's
# ordered work ledger; a closed A02 counts for this producer only when the A02
# reconciliation record holds this producer's row and that row cites this record.
PLAN_PATH = 'docs/GATE-A-CLOSURE-PLAN.md'
A02_RECORD_PATH = 'docs/GATE-A-A02-RECONCILIATION.md'
A02_PRODUCER_ROW = 'N8'
A02_PRODUCER = 'SDK 10.0.401'
A02_CLOSED_EVIDENCE = {'document': PLAN_PATH, 'ledgerRow': 'A02', 'state': 'Closed',
                       'reconciliation': {'document': A02_RECORD_PATH, 'row': A02_PRODUCER_ROW, 'producer': A02_PRODUCER, 'cites': RECORD_PATH}}
A02_OPEN = {'state': 'not-verified', 'reason': 'The closure plan makes A05 closure depend on A02, which is open.'}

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
    'fsharp-nuget-verifier-policy': {'path': 'src/fsharp-format-release-signature.ts', 'owner': 'fsharpNugetPolicy', 'block': 'verifierPins', 'count': 3},
}

ARCHIVE_NOTICES = ('LICENSE.txt', 'ThirdPartyNotices.txt')
# Archive notices whose producing build step is known: the shared source
# release member the build ships under that name, the build file that ships
# it and the statement there that does. Such a notice is reconciled only
# with its own source member.
NOTICE_ORIGINS = (
    {'archiveMember': 'ThirdPartyNotices.txt', 'sourceMember': 'src/runtime/src/installer/pkg/THIRD-PARTY-NOTICES.TXT',
     'producedBy': 'src/runtime/src/installer/pkg/sfx/installers/dotnet-host.proj',
     'statement': '<FilesToPublish Include="$(InstallerProjectRoot)pkg\\THIRD-PARTY-NOTICES.TXT" Destination="$(OutputPath)ThirdPartyNotices.txt" />',
     'project': None},
    {'archiveMember': 'sdk/10.0.401/Sdks/Microsoft.NET.Sdk.WindowsDesktop/THIRD-PARTY-NOTICES.TXT', 'sourceMember': 'src/wpf/THIRD-PARTY-NOTICES.TXT',
     'producedBy': 'src/wpf/packaging/Directory.Build.props',
     'statement': ('<PackagingContent Condition="Exists(\'$(RepoRoot)THIRD-PARTY-NOTICES.TXT\') And '
                   '$(MSBuildProjectName.Contains(\'.ArchNeutral\'))" Include="$(RepoRoot)THIRD-PARTY-NOTICES.TXT" SubFolder="root" />'),
     'project': 'src/wpf/packaging/Microsoft.NET.Sdk.WindowsDesktop/Microsoft.NET.Sdk.WindowsDesktop.ArchNeutral.csproj'},
)
# The publisher's regenerator of the runtime installer TPN. It appends, by
# header name, sections of the listed repositories' notice files fetched from
# their main branches, and keeps every section already in the file.
TPN_REGENERATOR = {
    'member': 'src/runtime/eng/regenerate-third-party-notices.proj',
    'output': 'src/runtime/src/installer/pkg/THIRD-PARTY-NOTICES.TXT',
    'statement': '<TpnFile>$(InstallerProjectRoot)pkg\\THIRD-PARTY-NOTICES.TXT</TpnFile>',
    'repositories': ('dotnet/runtime', 'dotnet/aspnetcore', 'dotnet/installer', 'dotnet/roslyn-analyzers', 'dotnet/templating',
                     'dotnet/winforms', 'dotnet/wpf'),
}
TPN_REPOSITORY = re.compile(r'<TpnRepo Include="([^"]+)" />')
HEADING_WORDING = re.compile(r'^(License notice for |License for |Third party notice for )', re.I)
# Where each regenerator repository's notice file is in the shared source
# release; dotnet/installer and dotnet/roslyn-analyzers are not part of it.
TPN_INPUTS = (('dotnet/runtime', 'src/runtime/THIRD-PARTY-NOTICES.TXT'), ('dotnet/aspnetcore', 'src/aspnetcore/THIRD-PARTY-NOTICES.txt'),
              ('dotnet/installer', None), ('dotnet/roslyn-analyzers', None), ('dotnet/templating', 'src/templating/THIRD-PARTY-NOTICES.txt'),
              ('dotnet/winforms', 'src/winforms/THIRD-PARTY-NOTICES.TXT'), ('dotnet/wpf', 'src/wpf/THIRD-PARTY-NOTICES.TXT'))
SHARED_GENERATION_MEMBERS = tuple(sorted({row['producedBy'] for row in NOTICE_ORIGINS} | {TPN_REGENERATOR['member']}))
SECTION_MATCHES = ('identical-section', 'body-contained')
# Every notice-named member of each selected archive; both archives hold the same set.
ARCHIVE_NOTICE_MEMBERS = ARCHIVE_NOTICES + tuple('sdk/10.0.401/Sdks/' + name for name in (
    'Microsoft.Build.Tasks.Git/LICENSE.txt', 'Microsoft.NET.Sdk.WindowsDesktop/LICENSE.TXT',
    'Microsoft.NET.Sdk.WindowsDesktop/THIRD-PARTY-NOTICES.TXT', 'Microsoft.SourceLink.AzureRepos.Git/LICENSE.txt',
    'Microsoft.SourceLink.Bitbucket.Git/LICENSE.txt', 'Microsoft.SourceLink.Common/LICENSE.txt',
    'Microsoft.SourceLink.GitHub/LICENSE.txt', 'Microsoft.SourceLink.GitLab/LICENSE.txt'))
NOTICE_RELATIONS = ('byte-identical', 'text-identical-after-line-ending-normalisation', 'sections', 'unmatched', 'unread')
SOURCE_ROOT_NOTICES = ('LICENSE.TXT', 'THIRD-PARTY-NOTICES.txt')
NOTICE_NAME = re.compile(r'^(LICEN[CS]E|COPYING|NOTICE|THIRD-?PARTY-?NOTICES?|PATENTS)([._-].*)?$', re.I)
# A numbered TPN section header, as TpnSectionHeader.NumberListPrefix matches it.
NUMBERED_HEADER = re.compile(r'^[0-9]+\.\t(?P<name>.*)$')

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
NOTICES_ROUTE = ('Every notice-named member of both archives is byte-identical, or identical after line-ending conversion, to a notice '
                 'file of the signed v10.0.401 or v10.0.112 source release; each notice whose producing build step is known is identical '
                 'to the file that step ships.')
NOTICES_SECTION_ROUTE = ('Every notice-named member of both archives is identical to, or reconciled section by section with, the notice files '
                         'of the signed v10.0.401 or v10.0.112 source release; each notice whose producing build step is known is identical '
                         'to the file that step ships.')
ORIGIN_RELATIONS = ('byte-identical', 'identical-after-line-ending-conversion')
# canonical_digest of each release's complete notice inventory, as verify records it.
SOURCE_INVENTORY_SHA256 = {'v10.0.401': 'de1a039dfa7008f064f8c466fa3ab5fa1ce1065e4d2e8b597e0f06943106b500',
                           'v10.0.112': '7f11c851874d76f33403a21826255627f110939dac634f1595889e5d7074961d'}
# canonical_digest of the provenance rows and heading-only lines verify derives
# for a generated notice, by the notice's SHA-256.
INPUT_SECTIONS_SHA256 = {'2dc8f8c5a39401e928b5784ab564eb8b3ceb99ead3df8f260e0cab7e0bbecc7a': {
    'inputSections': '3a504e93c4719ac30babb1ae43870100e7f84700ef523000b69e07b2957ad1b2',
    'headingOnlyLines': '888624044773856d494d81d5885795a0168b168d90b09264bdc7019909913399'}}
THIRD_PARTY_NOTICE_NAME = re.compile(r'^THIRD-?PARTY-?NOTICES?([._-].*)?$', re.I)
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


def is_separator_line(line):
    return len(line) > 2 and set(line) <= set('-=')


def tpn_headers(lines):
    """Section headers as the publisher's TPN regenerator (TpnSectionHeader.ParseAll) finds them.

    An underlined header is the run of non-blank lines above a separator line
    that has a blank line below it. A separated header is the run of lines
    below a separator line that has blank lines above and below it. A numbered
    header is a lone "N.<tab>name" line between blank lines. A separator or
    numbered line on the first line or the last two lines is never a header.
    """
    headers = []
    for index in range(1, len(lines) - 2):
        above, line, below = lines[index - 1].strip(), lines[index].strip(), lines[index + 1].strip()
        if is_separator_line(line) and not below:
            if not above:
                names = []
                for value in lines[index + 2:]:
                    if not value.strip():
                        break
                    names.append(value.strip())
                if any(is_separator_line(name) for name in names):
                    require(not any(is_separator_line(name) for name in names[:-1]), 'Separator line inside a notice section name')
                else:
                    headers.append({'name': '\n'.join(names), 'start': index, 'length': 2 + len(names)})
            else:
                names = []
                for value in reversed(lines[:index]):
                    if not value.strip():
                        break
                    names.insert(0, value.strip())
                headers.append({'name': '\n'.join(names), 'start': index - len(names), 'length': len(names) + 1})
        numbered = NUMBERED_HEADER.match(lines[index])
        if numbered and not lines[index - 1].strip() and not lines[index + 1].strip():
            headers.append({'name': numbered.group('name'), 'start': index, 'length': 1})
    return headers


def notice_sections(raw):
    """Split a third-party notice file into sections with the publisher's TPN grammar.

    Each section is its header name and its content: the lines up to the next
    header, without separator lines and trailing blank lines, as
    TpnDocument.Parse reads them. Text before the first header is a section of
    its own when it has body text. A file the grammar cannot parse, or with no
    header, has no sections.
    """
    lines = normalise_text(raw)[:-1].split('\n')
    try:
        headers = tpn_headers(lines)
    except Refused:
        return []
    if not headers:
        return []
    parts = [('(preamble)', 0, lines[:headers[0]['start']])]
    for index, header in enumerate(headers):
        end = headers[index + 1]['start'] if index + 1 < len(headers) else len(lines)
        parts.append((header['name'].replace('\n', ' '), header['start'], lines[header['start'] + header['length'] + 1:end]))
    result = []
    for position, (title, start, content) in enumerate(parts):
        content = [line for line in content if not is_separator_line(line)]
        while content and not content[-1].strip():
            content.pop()
        if position == 0 and not body_lines('\n'.join(content)):
            continue
        result.append({'title': title, 'line': start + 1, 'body': '\n'.join(content), 'text': title + '\n' + '\n'.join(content) + '\n'})
    return result


def reconcile_notice(member, raw, source_notices):
    """Relate one archive notice to the source release's notice files."""
    digest = sha256(raw)
    exact = sorted(path for path, body in source_notices.items() if sha256(body) == digest)
    if exact:
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'byte-identical', 'sourceMembers': exact}
    converted = lf_bytes(raw)
    same = sorted(path for path, body in source_notices.items() if lf_bytes(body) == converted)
    if same:
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'text-identical-after-line-ending-normalisation',
                'lfSha256': sha256(converted), 'sourceMembers': same}
    sections = notice_sections(raw) if is_third_party_notice(member) else []
    if sections:
        identical, bodies = {}, {}
        for path, body in sorted(source_notices.items()):
            for section in notice_sections(body):
                identical.setdefault(sha256(section['text'].encode('utf-8')), path)
            bodies[path] = '\n' + '\n'.join(body_lines(normalise_text(body))) + '\n'
        rows, unmatched, kinds = [], [], {'identical-section': 0, 'body-contained': 0}
        for section in sections:
            digest_text = sha256(section['text'].encode('utf-8'))
            lines = body_lines(section['body'])
            # A section without body text never matches, on either path.
            found, kind = (identical.get(digest_text) if lines else None), 'identical-section'
            if found is None and lines:
                needle = '\n' + '\n'.join(lines) + '\n'
                found = next((path for path, text in sorted(bodies.items()) if needle in text), None)
                kind = 'body-contained'
            rows.append({'title': section['title'], 'line': section['line'], 'sha256': digest_text, 'sourceMember': found, 'match': kind if found else None})
            if found is None:
                unmatched.append(section['title'])
            else:
                kinds[kind] += 1
        return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'sections',
                'sections': len(rows), 'sectionsMatched': len(rows) - len(unmatched), 'matchedBy': kinds, 'unmatchedSections': unmatched,
                'sectionsSha256': canonical_digest(rows), 'sectionRows': rows}
    return {'member': member, 'bytes': len(raw), 'sha256': digest, 'relation': 'unmatched', 'sourceMembers': []}


def input_sections(raw, inputs):
    """Each section of a generated notice, related to the generator's input notice files.

    Rows are provenance only: the regenerator keeps a section's text from the
    time it was first imported, so a section need not appear in an input as
    it is today. Reconciliation of the notice itself does not depend on them.
    """
    identical, bodies = {}, {}
    for path, body in sorted(inputs.items()):
        for section in notice_sections(body):
            identical.setdefault(sha256(section['text'].encode('utf-8')), path)
        bodies[path] = '\n' + '\n'.join(body_lines(normalise_text(body))) + '\n'
    rows = []
    for section in notice_sections(raw):
        lines = body_lines(section['body'])
        digest_text = sha256(section['text'].encode('utf-8'))
        found, kind = (identical.get(digest_text) if lines else None), 'identical-section'
        if found is None and lines:
            needle = '\n' + '\n'.join(lines) + '\n'
            found = next((path for path, text in sorted(bodies.items()) if needle in text), None)
            kind = 'body-contained'
        rows.append({'title': section['title'], 'line': section['line'], 'bodyLines': len(lines), 'sha256': digest_text,
                     'inputMember': found, 'match': kind if found else None})
    return rows


def heading_only_lines(raw):
    """Lines worded as a notice heading that the TPN grammar does not read as a header.

    Each is reported with the section whose content it ends up in, so a heading
    with no text of its own is shown where it is, not dropped.
    """
    lines = normalise_text(raw)[:-1].split('\n')
    try:
        headers = tpn_headers(lines)
    except Refused:
        return []
    covered = {index for header in headers for index in range(header['start'], header['start'] + header['length'])}
    rows = []
    for index, line in enumerate(lines):
        if HEADING_WORDING.match(line.strip()) and index not in covered:
            owner = [header for header in headers if header['start'] < index]
            rows.append({'line': index + 1, 'text': line.strip(),
                         'withinSection': owner[-1]['name'].replace('\n', ' ') if owner else '(preamble)'})
    return rows


def collapse(text):
    return ' '.join(text.split())


def shared_binding(raw):
    """The shared-component dependencies the signed SDK-band source names, with their commit."""
    text = raw.decode('utf-8', 'replace')
    found = [match.groups() for match in DEPENDENCY.finditer(text)]
    rows = []
    for name in SHARED_BINDING_DEPENDENCIES:
        named = [row for row in found if row[0] == name]
        require(len(named) == 1, 'The SDK dependency manifest does not name %s exactly once' % name)
        rows.append({'name': name, 'version': named[0][1], 'uri': named[0][2], 'sha': named[0][3]})
    return dict(identity(raw), member=SHARED_BINDING_MEMBER, dependencies=rows)


def shared_binding_holds(binding):
    return (binding.get('member') == SHARED_BINDING_MEMBER and {k: binding.get(k) for k in ('bytes', 'sha256')} == SHARED_BINDING_FILE
            and binding.get('dependencies') == list(SHARED_BINDING_ROWS)
            and all(row['sha'] == SHARED_COMMIT for row in SHARED_BINDING_ROWS))


def notice_origins(kept, entries):
    """The build statement that ships each origin notice, as found in the shared source release."""
    rows = []
    for origin in NOTICE_ORIGINS:
        build = kept.get(origin['producedBy'])
        row = {'archiveMember': origin['archiveMember'], 'sourceMember': SHARED_TAG + ':' + origin['sourceMember'],
               'producedBy': dict(identity(build), member=origin['producedBy']) if build is not None else {'member': origin['producedBy']},
               'statement': origin['statement'],
               'statementFound': build is not None and collapse(origin['statement']) in collapse(build.decode('utf-8', 'replace'))}
        if origin['project'] is not None:
            row['project'] = origin['project']
            row['projectPresent'] = (entries.get(origin['project']) or {}).get('type') == 'file'
        rows.append(row)
    return rows


def regenerator_evidence(kept):
    raw = kept.get(TPN_REGENERATOR['member'])
    require(raw is not None, 'The shared source release lacks the notice regenerator')
    text = raw.decode('utf-8', 'replace')
    return dict(identity(raw), member=TPN_REGENERATOR['member'], statement=TPN_REGENERATOR['statement'],
                statementFound=collapse(TPN_REGENERATOR['statement']) in collapse(text), repositories=TPN_REPOSITORY.findall(text))


def lf_bytes(raw):
    """The bytes with CRLF and CR line endings changed to LF, and nothing else changed."""
    return raw.replace(b'\r\n', b'\n').replace(b'\r', b'\n')


def notice_file_identity(raw):
    return {'bytes': len(raw), 'sha256': sha256(raw), 'lfSha256': sha256(lf_bytes(raw)), 'normalisedSha256': sha256(normalise_text(raw).encode('utf-8'))}


def origin_comparison(raw, source):
    """The archive notice against its origin file alone; only line endings may differ."""
    if source is None:
        return 'missing'
    if raw == source:
        return 'byte-identical'
    return 'identical-after-line-ending-conversion' if lf_bytes(raw) == lf_bytes(source) else 'different'


def origin_evidence_holds(origin):
    """The build statement was found and, when it applies only to one project, that project is present."""
    return origin.get('statementFound') is True and (origin.get('project') is None or origin.get('projectPresent') is True)


def origin_satisfied(row, origin, inventory=None):
    """A notice with a known origin is reconciled only by identity with that source member."""
    compared = row.get('origin') or {}
    if not (origin_evidence_holds(origin) and compared.get('sourceMember') == origin['sourceMember'] and compared.get('relation') in ORIGIN_RELATIONS):
        return False
    if inventory is None:
        return True
    source = inventory.get(origin['sourceMember'])
    key = 'sha256' if compared['relation'] == 'byte-identical' else 'lfSha256'
    return source is not None and row.get(key) is not None and source.get(key) == row.get(key)


def notice_closed(row, origins, inventory=None):
    origin = origins.get(row['member'])
    return notice_reconciled(row) and (origin is None or origin_satisfied(row, origin, inventory))


def source_inventory(notices):
    """Every recorded source notice file, by "tag:path"."""
    return {source['tag'] + ':' + path: value for source in notices.get('sources', []) for path, value in (source.get('files') or {}).items()}


def notices_route(notices):
    whole = all(row['relation'] in ('byte-identical', 'text-identical-after-line-ending-normalisation')
                for archive in notices['archives'] for row in archive['members'])
    return NOTICES_ROUTE if whole else NOTICES_SECTION_ROUTE


def body_lines(text):
    """Lines of a notice with whitespace runs collapsed and separator rules and blank lines dropped."""
    result = []
    for line in text.split('\n'):
        line = ' '.join(line.split())
        if line and not set(line) <= set('-=_*'):
            result.append(line)
    return result


def is_third_party_notice(member):
    return THIRD_PARTY_NOTICE_NAME.match(member.rsplit('/', 1)[-1]) is not None


def notice_reconciled(row):
    """Whole-file identity, or, for a third-party notice file only, every section matched."""
    return row['relation'] in ('byte-identical', 'text-identical-after-line-ending-normalisation') or (
        row['relation'] == 'sections' and is_third_party_notice(row['member']) and row['sections'] > 0 and not row['unmatchedSections']
        and row['sectionsMatched'] == row['sections'])


# ------------------------------------------------------------ pin sets

PIN_OBJECT = re.compile(r'\{\s*file:\s*"([^"]+)",\s*bytes:\s*(\d+),\s*sha256:\s*"([0-9a-f]{64})",?\s*\}')


def array_pins(text, name, head=None, tail='] as const;'):
    """Every entry of an exported pin array; anything the parser does not consume is refused."""
    head = head or 'export const ' + name + ' = ['
    require(text.count(head) == 1, 'Pin array %s is missing or repeated' % name)
    start = text.index(head) + len(head)
    require(tail in text[start:], 'Pin array %s is not closed' % name)
    end = text.index(tail, start)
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


def code_tokens(text):
    """(offset, character) of the TypeScript text outside comments and string literals."""
    index, quote = 0, None
    while index < len(text):
        char = text[index]
        if quote:
            if char == '\\':
                index += 2
                continue
            if char == quote:
                quote = None
            index += 1
            continue
        if text.startswith('//', index):
            index = text.find('\n', index)
            index = len(text) if index < 0 else index
            continue
        if text.startswith('/*', index):
            close = text.find('*/', index + 2)
            require(close >= 0, 'Unclosed comment in a pin source')
            index = close + 2
            continue
        if char in '"\'`':
            quote = char
        yield index, char
        index += 1


def object_property_pins(text, owner, name):
    """The literal array of one direct property of an exported object, read as data.

    The property must appear once among the object's direct properties, outside
    comments, with an array literal as its value; the object may not spread
    another value into itself.
    """
    head = 'export const ' + owner + ' = {'
    require(text.count(head) == 1, 'Pin array %s is missing or repeated' % name)
    start = text.index(head) + len(head)
    depth, properties, spreads, end = 1, [], 0, None
    tokens = [(offset, char) for offset, char in code_tokens(text) if offset >= start]
    for position, (offset, char) in enumerate(tokens):
        if char in '{[(':
            depth += 1
        elif char in '}])':
            depth -= 1
            if depth == 0:
                end = offset
                break
        elif depth == 1 and text.startswith('...', offset):
            spreads += 1
        elif depth == 1 and text.startswith(name, offset) and not (text[offset - 1].isalnum() or text[offset - 1] in '_$.'):
            after = text[offset + len(name):].lstrip(' \t')
            if after.startswith(':'):
                properties.append(offset)
    require(end is not None, 'Pin source object %s is not closed' % owner)
    require(len(properties) == 1, 'Pin array %s is missing or repeated' % name)
    require(spreads == 0, 'Pin source object %s spreads another value' % owner)
    value = text[properties[0] + len(name):].lstrip(' \t')[1:].lstrip()
    require(value.startswith('['), 'Pin array %s is not a literal array' % name)
    return array_pins(text[properties[0]:end], name, head=name + ':' + text[properties[0] + len(name) + 1:].split('[', 1)[0] + '[', tail=']')


def repository_pin_sets(root):
    root = Path(root)
    result = {}
    for name, spec in PIN_SETS.items():
        text = (root / spec['path']).read_text()
        if 'array' in spec:
            pins = array_pins(text, spec['array'])
        elif 'block' in spec:
            pins = object_property_pins(text, spec['owner'], spec['block'])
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
    get('sharedRelease', SHARED_RELEASE_API, 'github-release-shared.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('sharedTagRef', SHARED_TAG_REF_API, 'github-tag-ref-shared.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('sharedTagSignature', SHARED_TAG_SIGNATURE_URL, SHARED_TAG_SIGNATURE_ASSET, LIMITS['metadata'])
    get('sharedTagArchive', SHARED_TAG_ARCHIVE_URL, 'dotnet-%s.tar.gz' % SHARED_TAG[1:], LIMITS['archive'])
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


def signed_tag_archive(home, keyring, scratch, release, signature_path, archive_path, asset_name, label):
    """gpgv over a GitHub tag archive with the release's detached signature, and a one-byte mutation control."""
    signature_raw = signature_path.read_bytes()
    assets = {row['name']: row for row in release['assets']}
    signature_asset = assets.get(asset_name) or {}
    require(signature_asset.get('digest') == 'sha256:' + sha256(signature_raw), label + ' signature differs from the release asset digest')
    result = run_gpgv(home, keyring, signature_path, archive_path)
    require(result['result'] == 'VALIDSIG', label + ' signature does not verify')
    require(result['signingFingerprint'] == result['primaryFingerprint'] == RELEASE_KEY['primaryFingerprint'], label + ' was signed by another key')
    require(result['createdAt'] == signature_facts(signature_raw)['createdAt'], 'gpgv and the signature packet disagree on the signature time')
    changed = scratch / 'tag-archive-changed.tar.gz'
    shutil.copyfile(archive_path, changed)
    with open(changed, 'r+b') as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))
    changed_result = run_gpgv(home, keyring, signature_path, changed)
    changed.unlink()
    restored_result = run_gpgv(home, keyring, signature_path, archive_path)
    return signature_raw, signature_asset, result, changed_result, restored_result


def running_verifier(repository):
    """Identity of the executing verifier, which must equal the repository copy the record names."""
    running = Path(os.path.realpath(__file__)).read_bytes()
    require(running == (Path(repository) / VERIFIER_PATH).read_bytes(), 'Running verifier differs from the repository copy')
    return identity(running)


def rendered_lines(text):
    """Markdown lines as rendered: HTML comments and fenced blocks removed.

    A closing fence carries nothing after its run; an unterminated comment or
    fence is refused rather than read.
    """
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    require('<!--' not in text, 'Unterminated HTML comment')
    lines, fenced = [], None
    for line in text.split('\n'):
        if fenced is None:
            fence = re.match(r'\s{0,3}(`{3,}|~{3,})', line)
            if fence:
                fenced = fence.group(1)
            else:
                lines.append(line)
            continue
        fence = re.fullmatch(r'\s{0,3}(`{3,}|~{3,})\s*', line)
        if fence and fence.group(1)[0] == fenced[0] and len(fence.group(1)) >= len(fenced):
            fenced = None
    require(fenced is None, 'Unterminated fenced block')
    return lines


def ledger_closed(plan_text, row_id):
    """Whether the closure plan's ordered work ledger lists row_id as closed.

    Only the row of section 3 counts, since the same ID appears in other tables
    of the plan. Its state is the first bold span of its work cell, so an open
    row that says when it will be **Closed** stays open.
    """
    lines = rendered_lines(plan_text)
    starts = [index for index, line in enumerate(lines) if line.strip() == '## 3. Ordered work ledger']
    require(len(starts) == 1, 'The closure plan has no single ordered work ledger')
    ledger = []
    for line in lines[starts[0] + 1:]:
        if line.startswith('## '):
            break
        ledger.append(line)
    rows = [line for line in ledger if re.match(r'\|\s*%s\s*\|' % re.escape(row_id), line)]
    require(len(rows) == 1, 'The ordered work ledger has no single %s row' % row_id)
    state = re.search(r'\*\*(.+?)\*\*', re.sub(r'`+[^`]*`+', '', rows[0].split('|')[2]))
    require(state is not None, 'The %s ledger row states no state' % row_id)
    return state.group(1) == 'Closed'


def a02_requirement(plan_text, reconciliation_text):
    """A05's A02 dependency as the closure plan ledger and the A02 reconciliation record state it."""
    if not ledger_closed(plan_text, 'A02'):
        return dict(A02_OPEN)
    rows = [line for line in rendered_lines(reconciliation_text) if re.match(r'\|\s*%s\s*\|' % A02_PRODUCER_ROW, line)]
    spellings = (RECORD_PATH, 'PQ/' + Path(RECORD_PATH).name)
    cited = [line for line in rows if line.split('|')[2].strip() == A02_PRODUCER
             and any(span in spellings for span in re.findall(r'`([^`]+)`', line))]
    require(len(rows) == 1 and len(cited) == 1,
            'A02 is closed, but its reconciliation record has no single %s row for %s citing %s' % (A02_PRODUCER_ROW, A02_PRODUCER, RECORD_PATH))
    return {'state': 'verified', 'evidence': copy.deepcopy(A02_CLOSED_EVIDENCE)}


def repository_a02_requirement(root):
    root = Path(root)
    return a02_requirement((root / PLAN_PATH).read_text(), (root / A02_RECORD_PATH).read_text())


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
    tag_archive = body_path('tagArchive')
    signature_raw, signature_asset, tag_result, changed_result, restored_result = signed_tag_archive(
        home, keyring, scratch, release, signature_path, tag_archive, TAG_SIGNATURE_ASSET, 'Tag archive')
    tag_pax, tag_entries, tag_kept = tar_entries(tag_archive, prefix='dotnet-%s/' % SDK_VERSION,
                                                 keep=lambda name: is_notice_name(name) or name in RECIPE_MEMBERS or name == SHARED_BINDING_MEMBER)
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

    # The shared-component source release, bound to the signed SDK-band source by commit.
    require(SHARED_BINDING_MEMBER in tag_kept, 'The signed source archive lacks the SDK dependency manifest')
    binding = shared_binding(tag_kept[SHARED_BINDING_MEMBER])
    require(shared_binding_holds(binding), 'The signed SDK dependency manifest does not name the pinned shared-component commit')
    shared_release = json.loads(body_path('sharedRelease').read_text())
    shared_ref = json.loads(body_path('sharedTagRef').read_text())
    require(shared_release['tag_name'] == SHARED_TAG and shared_release['published_at'] == SHARED_RELEASE_PUBLISHED_AT,
            'Shared-component GitHub release differs from its pin')
    require(shared_ref['object']['sha'] == SHARED_COMMIT and shared_ref['object']['type'] == 'commit', 'Shared-component tag does not name the pinned commit')
    shared_signature_path = body_path('sharedTagSignature')
    shared_archive = body_path('sharedTagArchive')
    require({k: rows['sharedTagArchive'][k] for k in ('bytes', 'sha256')} == SHARED_TAG_ARCHIVE, 'Shared-component tag archive differs from its pin')
    shared_signature_raw, shared_asset, shared_result, shared_changed, shared_restored = signed_tag_archive(
        home, keyring, scratch, shared_release, shared_signature_path, shared_archive, SHARED_TAG_SIGNATURE_ASSET, 'Shared-component tag archive')
    shared_pax, shared_entries, shared_kept = tar_entries(shared_archive, prefix='dotnet-%s/' % SHARED_TAG[1:],
                                                          keep=lambda name: is_notice_name(name) or name in SHARED_GENERATION_MEMBERS)
    require(shared_pax.get('comment') == SHARED_COMMIT, 'Shared-component tag archive does not carry the pinned commit')
    shared_notices = {name: body for name, body in shared_kept.items() if is_notice_name(name)}
    require(sorted(shared_notices) == sorted(name for name, entry in shared_entries.items() if is_notice_name(name) and entry['type'] == 'file'),
            'A shared-component source notice file was too large to read')
    shared_source = {
        'tag': SHARED_TAG, 'commit': SHARED_COMMIT,
        'role': 'Source of the 10.0.12 shared components (runtime, host, ASP.NET Core, Windows Desktop) of the same .NET release.',
        'githubRelease': {'url': SHARED_RELEASE_API, 'name': shared_release['name'], 'publishedAt': shared_release['published_at'],
                          'assets': [{'name': row['name'], 'bytes': row['size'], 'digest': row.get('digest')}
                                     for row in sorted(shared_release['assets'], key=lambda row: row['name'])]},
        'tagRef': {'url': SHARED_TAG_REF_API, 'objectType': shared_ref['object']['type'], 'objectSha': shared_ref['object']['sha'], 'authenticated': False},
        'tagArchive': dict(transport('sharedTagArchive'), paxGlobalComment=shared_pax.get('comment'), summary=entry_summary(shared_entries)),
        'signature': dict(transport('sharedTagSignature'), releaseAssetDigest=shared_asset['digest'], facts=signature_facts(shared_signature_raw),
                          gpgv=shared_result, fingerprintAsserted=True,
                          mutationControl={'mutation': 'last byte of the tag archive XOR 0x01', 'changed': shared_changed, 'restored': shared_restored}),
        'binding': dict(binding, meaning='The signed 10.0.401 source names this commit as the source of the shared components it takes; '
                                         'the signed tag archive of this release carries the same commit.'),
    }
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
        'archiveEquality': {'compared': list(ARCHIVE_COMPARED_FIELDS),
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

    # Notices: every notice-named member of each archive against the notice
    # files of both signed source releases, named "tag:path".
    all_notices = {TAG + ':' + name: body for name, body in source_notices.items()}
    all_notices.update({SHARED_TAG + ':' + name: body for name, body in shared_notices.items()})
    inputs = [{'repository': repository, 'sourceMember': None} if path is None else
              dict(identity(shared_notices[path]), repository=repository, sourceMember=SHARED_TAG + ':' + path) if path in shared_notices else
              {'repository': repository, 'sourceMember': SHARED_TAG + ':' + path, 'missing': True}
              for repository, path in TPN_INPUTS]
    input_bodies = {row['sourceMember']: all_notices[row['sourceMember']] for row in inputs if row['sourceMember'] in all_notices}
    regenerated = SHARED_TAG + ':' + TPN_REGENERATOR['output']
    notices = {'sources': [{'tag': tag, 'commit': commit, 'noticeFiles': len(files),
                            'noticeFilesSha256': canonical_digest(sorted([name, sha256(body)] for name, body in files.items())),
                            'files': {name: notice_file_identity(body) for name, body in sorted(files.items())}}
                           for tag, commit, files in ((TAG, COMMIT, source_notices), (SHARED_TAG, SHARED_COMMIT, shared_notices))],
               'sourceRootNotices': [dict(identity(source_notices[name]), member=name) for name in SOURCE_ROOT_NOTICES if name in source_notices],
               'origins': notice_origins(shared_kept, shared_entries),
               'regenerator': dict(regenerator_evidence(shared_kept), output=regenerated),
               'generatorInputs': inputs,
               'archives': []}
    origins = {row['archiveMember']: row for row in notices['origins']}
    for rid in SDK_ARCHIVES:
        rows_for_archive = []
        for name, body in sorted(archive_notices[rid].items()):
            if body is None:
                rows_for_archive.append(dict({k: archive_entries[rid][name][k] for k in ('bytes', 'sha256')}, member=name, relation='unread'))
                continue
            row = reconcile_notice(name, body, all_notices)
            row['lfSha256'] = sha256(lf_bytes(body))
            if name in origins:
                row['origin'] = {'sourceMember': origins[name]['sourceMember'],
                                 'relation': origin_comparison(body, all_notices.get(origins[name]['sourceMember']))}
            if name in origins and origins[name]['sourceMember'] == regenerated:
                row['inputSections'] = input_sections(body, input_bodies)
                row['headingOnlyLines'] = heading_only_lines(body)
            rows_for_archive.append(row)
        notices['archives'].append({'rid': rid, 'members': rows_for_archive})

    record = assemble(source, binary, components, notices, keys, version, acquisition['acquiredAt'], repository, shared_source)
    check_record(record)
    cross_check(record, repository)
    with open(arguments.record, 'x') as handle:
        json.dump(record, handle, indent=2, sort_keys=False)
        handle.write('\n')
    return record


def assemble(source, binary, components, notices, keys, gpgv, observed_at, repository, shared_source):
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
    origins = {row['archiveMember']: row for row in notices['origins']}
    inventory = source_inventory(notices)
    for archive in notices['archives']:
        for row in archive['members']:
            if not notice_closed(row, origins, inventory):
                notices_ok = False
                unresolved.append({'id': 'notice:%s:%s' % (archive['rid'], row['member']), 'reason': notice_gap_reason(row, origins.get(row['member']))})
    requirements['completeNoticesReconciledWithSource'] = {'state': 'verified', 'route': notices_route(notices)} if notices_ok else {
        'state': 'not-verified', 'reason': 'Some archive notices are not reconciled with the notices of the signed source releases.'}
    requirements['a02DependencyClosed'] = repository_a02_requirement(repository)
    if requirements['a02DependencyClosed']['state'] != 'verified':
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
        'sharedSource': shared_source,
        'binary': binary,
        'components': components,
        'notices': notices,
        'unresolvedInputs': unresolved,
        'publisherAttestations': [],
        'requirements': requirements,
        'a05Closed': closed,
        'gateAComplete': False,
    }


def notice_gap_reason(row, origin=None):
    if notice_reconciled(row) and origin is not None:
        if (row.get('origin') or {}).get('relation') in ORIGIN_RELATIONS and not origin_evidence_holds(origin):
            return ('The notice is identical to %s, but the build step that ships it under this name was not found in %s.'
                    % (origin['sourceMember'], origin['producedBy']['member']))
        return 'The notice is not identical to %s, the file the publisher\'s build ships under its name.' % origin['sourceMember']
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
    require(equality.get('compared') == list(ARCHIVE_COMPARED_FIELDS), 'Archive comparison covers other fields than path, type, mode, size, digest and link target')
    listed = len(equality['onlyInTagArchive']) + len(equality['onlyInCommitArchive']) + len(equality['differing'])
    require(equality['differences'] >= listed, 'Archive difference count is smaller than the listed differences')
    check_shared_source(record.get('sharedSource'))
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
    require([(row.get('tag'), row.get('commit')) for row in notices.get('sources', [])] == [(TAG, COMMIT), (SHARED_TAG, SHARED_COMMIT)]
            and all(isinstance(row.get('noticeFiles'), int) and row['noticeFiles'] > 0 for row in notices['sources']),
            'Notice source releases differ from the signed source releases')
    origins = check_notice_origins(notices)
    inventory = check_source_inventory(notices)
    expected_unresolved = set()
    unresolved_ids = {row.get('id') for row in record['unresolvedInputs']}
    notices_ok = True
    for archive in notices['archives']:
        members = [row['member'] for row in archive['members']]
        require(sorted(members) == sorted(ARCHIVE_NOTICE_MEMBERS), archive['rid'] + ' archive notice inventory differs')
        for row in archive['members']:
            require(row['relation'] in NOTICE_RELATIONS, 'Unknown notice relation')
            for member in row.get('sourceMembers', []):
                require(member.split(':', 1)[0] in (TAG, SHARED_TAG) and ':' in member, 'Notice source member outside the signed source releases: ' + member)
                require(member in inventory, 'Notice source member is not in the recorded source notice files: ' + member)
                if row['relation'] == 'byte-identical':
                    require({k: inventory[member][k] for k in ('bytes', 'sha256')} == {k: row.get(k) for k in ('bytes', 'sha256')},
                            'Byte-identical notice differs from its recorded source member: ' + member)
                elif row['relation'] == 'text-identical-after-line-ending-normalisation':
                    require(inventory[member]['lfSha256'] == row.get('lfSha256'),
                            'Line-ending-converted notice differs from its recorded source member: ' + member)
            if row['relation'] in ('byte-identical', 'text-identical-after-line-ending-normalisation'):
                require(row['sourceMembers'], 'Reconciled notice without a source member')
            if row['relation'] == 'sections':
                require(is_third_party_notice(row['member']), 'A standalone notice is reconciled only as a whole file: ' + row['member'])
                check_section_rows(row)
                for item in row['sectionRows']:
                    require(item['sourceMember'] is None or item['sourceMember'] in inventory,
                            'Notice section source member is not in the recorded source notice files: ' + str(item['sourceMember']))
            origin = origins.get(row['member'])
            if origin is not None and row['relation'] != 'unread':
                require((row.get('origin') or {}).get('sourceMember') == origin['sourceMember']
                        and row['origin'].get('relation') in ORIGIN_RELATIONS + ('different', 'missing'), 'Notice origin comparison is missing: ' + row['member'])
                if origin['sourceMember'] == notices['regenerator']['output']:
                    require(isinstance(row.get('inputSections'), list) and row['inputSections'] and isinstance(row.get('headingOnlyLines'), list),
                            'Generated notice lacks its section provenance rows: ' + row['member'])
            if 'inputSections' in row:
                check_input_sections(row, notices)
            if not notice_closed(row, origins, inventory):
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
    if notices_ok:
        require(requirements['completeNoticesReconciledWithSource'].get('route') == notices_route(notices),
                'Notice route differs from the matches recorded')
    if not verified:
        require('binary-publisher-signature' in unresolved_ids, 'Blocked binary half is not an unresolved input')
    # Without the repository, the A02 state can only be one of the two the
    # ledger yields; cross_check compares it with the ledger itself.
    require(requirements['a02DependencyClosed'] in ({'state': 'verified', 'evidence': A02_CLOSED_EVIDENCE}, A02_OPEN),
            'A02 dependency differs from both closure plan ledger states')
    # The unresolved list is the operator's work list: exactly the failed checks, once each.
    if requirements['a02DependencyClosed']['state'] != 'verified':
        require('a02' in unresolved_ids, 'Open A02 dependency is not an unresolved input')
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


def check_shared_source(shared):
    """The shared-component source release: signed by the pinned key, carrying and bound to its pinned commit."""
    require(isinstance(shared, dict), 'Shared-component source release is missing')
    require(shared.get('tag') == SHARED_TAG and shared.get('commit') == SHARED_COMMIT, 'Shared-component source release identity differs from its pin')
    require(shared['tagRef']['objectSha'] == SHARED_COMMIT and shared['tagRef']['objectType'] == 'commit', 'Shared-component tag does not name the pinned commit')
    require(shared['githubRelease']['publishedAt'] == SHARED_RELEASE_PUBLISHED_AT, 'Shared-component release date differs from its pin')
    archive = shared['tagArchive']
    require(archive.get('url') == SHARED_TAG_ARCHIVE_URL and archive.get('httpStatus') == 200
            and {k: archive.get(k) for k in ('bytes', 'sha256')} == SHARED_TAG_ARCHIVE, 'Shared-component tag archive identity differs from its pin')
    require(archive.get('paxGlobalComment') == SHARED_COMMIT, 'Shared-component tag archive does not carry the pinned commit')
    signature = shared['signature']
    assets = [row for row in shared['githubRelease']['assets'] if row['name'] == SHARED_TAG_SIGNATURE_ASSET]
    require(signature.get('url') == SHARED_TAG_SIGNATURE_URL and signature.get('httpStatus') == 200 and len(assets) == 1
            and assets[0]['bytes'] == signature['bytes'] and assets[0]['digest'] == 'sha256:' + signature['sha256']
            and signature.get('releaseAssetDigest') == 'sha256:' + signature['sha256'], 'Shared-component signature differs from its release asset')
    check_gpgv_row(signature['gpgv'], 'shared-component tag archive')
    require(pinned_validsig(signature['gpgv']), 'Shared-component tag archive signature is not a valid signature by the pinned key')
    require(signature['gpgv'].get('createdAt') == signature['facts']['createdAt'], 'gpgv and the signature packet disagree on the signature time')
    require(signature['facts']['issuerKeyId'] == RELEASE_KEY['primaryFingerprint'][-16:] and signature.get('fingerprintAsserted') is True,
            'Shared-component signature issuer is not the pinned key')
    control = signature['mutationControl']
    check_gpgv_row(control['changed'], 'changed shared-component tag archive')
    require(control['changed']['result'] == 'BADSIG' and control['changed']['exitCode'] == 1, 'Changed shared-component tag archive was not refused for a bad signature')
    require(pinned_validsig(control['restored']), 'Unchanged shared-component tag archive did not verify again after the control')
    require(shared_binding_holds(shared.get('binding') or {}), 'The signed SDK dependency manifest does not bind the shared-component commit')


def check_source_inventory(notices):
    """The retained source notice inventory: complete for its digest and count, with identities of the expected shape."""
    digest = re.compile(r'[0-9a-f]{64}')
    for source in notices['sources']:
        files = source.get('files')
        require(isinstance(files, dict) and len(files) == source['noticeFiles']
                and canonical_digest(sorted([name, value.get('sha256')] for name, value in files.items())) == source['noticeFilesSha256'],
                'Source notice inventory of %s differs from its count or digest' % source.get('tag'))
        for name, value in files.items():
            require(is_notice_name(name) and isinstance(value.get('bytes'), int)
                    and all(digest.fullmatch(str(value.get(key))) is not None for key in ('sha256', 'lfSha256', 'normalisedSha256')),
                    'Source notice inventory row is malformed: ' + name)
        require(canonical_digest(files) == SOURCE_INVENTORY_SHA256.get(source.get('tag')),
                'Source notice inventory of %s differs from its pin' % source.get('tag'))
    return source_inventory(notices)


def check_notice_origins(notices):
    """Origin rows are the pinned build steps; returns them by archive member."""
    origins = notices.get('origins')
    require(isinstance(origins, list) and [(row.get('archiveMember'), row.get('sourceMember'), (row.get('producedBy') or {}).get('member'),
                                            row.get('statement'), row.get('project')) for row in origins]
            == [(row['archiveMember'], SHARED_TAG + ':' + row['sourceMember'], row['producedBy'], row['statement'], row['project']) for row in NOTICE_ORIGINS],
            'Notice origins differ from the pinned build steps')
    for row in origins:
        require(isinstance(row.get('statementFound'), bool) and isinstance(row.get('projectPresent', False), bool), 'Notice origin outcome is not a boolean')
        require(not row['statementFound'] or re.fullmatch(r'[0-9a-f]{64}', str(row['producedBy'].get('sha256'))) is not None,
                'Notice origin statement found in a build file that was not read')
        require(('projectPresent' in row) is (row.get('project') is not None), 'Notice origin project outcome does not match its project')
    regenerator = notices.get('regenerator') or {}
    require(regenerator.get('member') == TPN_REGENERATOR['member'] and regenerator.get('output') == SHARED_TAG + ':' + TPN_REGENERATOR['output']
            and regenerator.get('statement') == TPN_REGENERATOR['statement'], 'Notice regenerator differs from its pin')
    require(regenerator.get('statementFound') is True and regenerator.get('repositories') == list(TPN_REGENERATOR['repositories']),
            'Notice regenerator was not observed as pinned')
    inputs = notices.get('generatorInputs')
    require(isinstance(inputs, list) and [(row.get('repository'), row.get('sourceMember')) for row in inputs]
            == [(name, None if path is None else SHARED_TAG + ':' + path) for name, path in TPN_INPUTS], 'Notice regenerator inputs differ from their pins')
    files = source_inventory(notices)
    for row in inputs:
        if row['sourceMember'] is None:
            continue
        present = row['sourceMember'] in files
        require(bool(row.get('missing')) is not present, 'Notice regenerator input presence differs from the source notice inventory: ' + row['sourceMember'])
        if present:
            require({k: row.get(k) for k in ('bytes', 'sha256')} == {k: files[row['sourceMember']][k] for k in ('bytes', 'sha256')},
                    'Notice regenerator input differs from its recorded source notice file: ' + row['sourceMember'])
    return {row['archiveMember']: row for row in origins}


def check_section_rows(row):
    """Section reconciliation counts and digest are re-derived from the retained rows."""
    rows = row.get('sectionRows')
    require(isinstance(rows, list) and len(rows) == row['sections'], 'Notice section rows are not retained')
    for item in rows:
        require((item.get('match') is None) is (item.get('sourceMember') is None) and item.get('match') in SECTION_MATCHES + (None,),
                'Notice section row has an inconsistent match')
        require(item['sourceMember'] is None or item['sourceMember'].split(':', 1)[0] in (TAG, SHARED_TAG),
                'Notice source member outside the signed source releases: ' + str(item['sourceMember']))
    kinds = {kind: sum(1 for item in rows if item['match'] == kind) for kind in SECTION_MATCHES}
    require(row['sectionsMatched'] == sum(kinds.values()) and row['matchedBy'] == kinds
            and row['unmatchedSections'] == [item['title'] for item in rows if item['match'] is None]
            and row['sectionsSha256'] == canonical_digest(rows), 'Notice section counts are inconsistent')


def check_input_sections(row, notices):
    """Provenance rows name only recorded regenerator inputs, and an empty section never matches."""
    names = {item['sourceMember'] for item in notices['generatorInputs'] if item['sourceMember'] and not item.get('missing')}
    for item in row['inputSections']:
        require((item.get('match') is None) is (item.get('inputMember') is None) and item.get('match') in SECTION_MATCHES + (None,)
                and (item['inputMember'] is None or item['inputMember'] in names), 'Notice section provenance row is inconsistent')
        require(item.get('bodyLines', 0) > 0 or item['match'] is None, 'A notice section without body text is matched')
    for item in row.get('headingOnlyLines', []):
        require(isinstance(item.get('line'), int) and not isinstance(item['line'], bool) and item['line'] > 0
                and HEADING_WORDING.match(str(item.get('text'))) is not None and isinstance(item.get('withinSection'), str),
                'Heading-only notice line is malformed')
    pins = INPUT_SECTIONS_SHA256.get(row.get('sha256'))
    require(pins is not None and canonical_digest(row['inputSections']) == pins['inputSections']
            and canonical_digest(row.get('headingOnlyLines')) == pins['headingOnlyLines'], 'Notice section provenance rows differ from their pin')


def cross_check(record, root):
    """Bind the record to the repository records it reuses, and refuse a stale verifier."""
    root = Path(root)
    verifier = (root / VERIFIER_PATH).read_bytes()
    require(record['verifier'] == dict(identity(verifier), path=VERIFIER_PATH), 'Record was produced by a different verifier revision')
    require(record['requirements']['a02DependencyClosed'] == repository_a02_requirement(root), 'A02 dependency differs from the closure plan ledger')
    require(record['a05Closed'] is True or not ledger_closed((root / PLAN_PATH).read_text(), 'A05'),
            'The closure plan ledger lists A05 as closed, but this record does not close it')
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
        sections = [{'title': row['title'], 'line': row['line'], 'bodyLines': len(body_lines(row['body'])), 'sha256': sha256(row['text'].encode('utf-8'))}
                    for row in notice_sections(stored)]
        for archive_row in (row for item in record['notices']['archives'] for row in item['members'] if row['member'] == name and 'inputSections' in row):
            require(archive_row['sha256'] == retained['sha256'], name + ' section rows belong to another file than the retained copy')
            require([{k: row[k] for k in ('title', 'line', 'bodyLines', 'sha256')} for row in archive_row['inputSections']] == sections
                    and archive_row['headingOnlyLines'] == heading_only_lines(stored), name + ' section rows differ from the retained copy')
    pin_sets = repository_pin_sets(root)
    by_member = lambda row: row['member']
    require(sorted(pin_sets['fsharp-nuget-verifier-policy'], key=by_member) == sorted(pin_sets['nuget-verifier-and-trust-roots'], key=by_member),
            'The live F# NuGet verifier policy pins differ from the retained verifier and trust-root pins')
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
