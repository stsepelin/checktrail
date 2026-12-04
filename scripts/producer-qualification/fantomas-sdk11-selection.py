""".NET SDK 11 selection and input evidence for Gate A work package A10 (Fantomas 8.0.7).

Three subcommands:

* ``check-record RECORD`` is data-only. It re-checks the committed record's
  internal consistency and, with ``--repository``, binds it to the carrier
  profile and the pins and notices it reuses. It runs in ordinary validation.
* ``acquire`` downloads the SDK 11 release metadata and its CMS signatures, the
  selected SDK archive, the signed ``dotnet/dotnet`` source release, the
  FSharp.Core 10.1.203 package and the original notice bodies.
* ``verify`` checks the CMS signatures with ``openssl cms`` and the source
  release with ``gpgv``, through the A05 verifier's own routines, and reads
  every archive as data.

``acquire`` and ``verify`` require ``--operator-trust-execution``. Nothing here
runs ``dotnet``, a build script or project code; ``openssl`` and ``gpgv`` are
the only programs run, and they are not described as a sandbox.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('dotnet_sdk10_attestation', HERE / 'dotnet-sdk10-attestation.py')
A05 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A05)
Refused = A05.Refused
require = A05.require
sha256 = A05.sha256

SCHEMA_VERSION = 1
PROFILE = 'fantomas-sdk11-selection-v1'
VERIFIER_PATH = 'scripts/producer-qualification/fantomas-sdk11-selection.py'
A05_VERIFIER_PATH = 'scripts/producer-qualification/dotnet-sdk10-attestation.py'
CARRIER_PROFILE_PATH = '.github/fantomas-producer/profile.json'
USER_AGENT = 'fantomas-sdk11-selection/1'

FANTOMAS = {
    'repository': 'fsprojects/fantomas',
    'commit': '13099e465c1c85da6e84451e7eed34c8f0934044',
    'tree': 'e81937005d449e6ee078268458aeb99c76fafbdc',
    'globalJson': {'version': '11.0.100-rc.1.26425.128', 'rollForward': 'latestMinor'},
    'releaseRunner': 'windows-latest',
}
SDK_VERSION = '11.0.100-rc.1.26425.128'
RUNTIME_VERSION = '11.0.0-rc.1.26425.128'
RELEASE_VERSION = '11.0.0-rc.1'
SDK_ARCHIVE = {
    'rid': 'win-x64',
    'name': 'dotnet-sdk-11.0.100-rc.1.26425.128-win-x64.zip',
    'url': 'https://builds.dotnet.microsoft.com/dotnet/Sdk/11.0.100-rc.1.26425.128/dotnet-sdk-11.0.100-rc.1.26425.128-win-x64.zip',
    'bytes': 333079505,
    'sha256': '0354c2bea15868c95d14e52b527c192e42f95353e7ccc2691dd37314725be36a',
    'sha512': ('c3eed164874adc524c36345f74b0d865520f44278c1e429daea5b54b94d38bb8'
               'f386b75daeb689a0d6bf85ea07f7959c8999ebc5e1e95f2c1665054689823c2f'),
}
METADATA_ROOT = 'https://builds.dotnet.microsoft.com/dotnet/release-metadata/'
METADATA = (
    ('releases.json', METADATA_ROOT + '11.0/releases.json'),
    ('release.json', METADATA_ROOT + '11.0/' + RELEASE_VERSION + '/release.json'),
)
SOURCE_TAG = 'v' + SDK_VERSION
SOURCE_COMMIT = '3551975be08744f0418857c5bed8ab1545c5dd47'
SOURCE_ARCHIVE_URL = 'https://github.com/dotnet/dotnet/archive/refs/tags/' + SOURCE_TAG + '.tar.gz'
SOURCE_SIGNATURE_URL = 'https://github.com/dotnet/dotnet/releases/download/%s/dotnet-%s.tar.gz.sig' % (SOURCE_TAG, SDK_VERSION)
SOURCE_RELEASE_JSON_URL = 'https://github.com/dotnet/dotnet/releases/download/%s/release.json' % SOURCE_TAG
GITHUB_RELEASE_API = 'https://api.github.com/repos/dotnet/dotnet/releases/tags/' + SOURCE_TAG
GITHUB_TAG_REF_API = 'https://api.github.com/repos/dotnet/dotnet/git/ref/tags/' + SOURCE_TAG
SOURCE_BUILD_RECORD = 'docs/measurements/dotnet-sdk11-original-producer-2026-11-16.json'

FSHARP_CORE = {
    'id': 'FSharp.Core',
    'version': '10.1.203',
    'url': 'https://api.nuget.org/v3-flatcontainer/fsharp.core/10.1.203/fsharp.core.10.1.203.nupkg',
    'bytes': 3058847,
    'sha256': 'b8ecba5c6b8713aad28c8f3c2b98a633aeeffa877ae389ea429b99650202fcd5',
    'member': 'lib/netstandard2.1/FSharp.Core.dll',
    'repositoryCommit': 'c23858a6d860abe3ca94f9ac630c3e61b2625664',
}
PINS_PATH = 'src/fsharp-format-pins.ts'
RETAINED = 'docs/measurements/artifact-identities-2026-10-21/'
# Original notice bodies: each is fetched at its pinned commit and must equal the
# retained copy the repository already holds.
NOTICES = (
    {'id': 'fantomas-license', 'component': 'Fantomas 8.0.7', 'sourceRepository': 'fsprojects/fantomas',
     'sourceCommit': FANTOMAS['commit'], 'sourceMember': 'LICENSE.md', 'retained': RETAINED + 'fantomas-LICENSE.txt'},
    {'id': 'fcs-license', 'component': 'Fantomas.FCS (dotnet/fsharp)', 'sourceRepository': 'dotnet/fsharp',
     'sourceCommit': '5e9647f158fe282462aba57ed83ada910a91b90e', 'sourceMember': 'License.txt',
     'retained': RETAINED + 'fantomas-fcs-upstream-LICENSE.txt'},
    {'id': 'fcs-third-party-notices', 'component': 'Fantomas.FCS (dotnet/fsharp)', 'sourceRepository': 'dotnet/fsharp',
     'sourceCommit': '5e9647f158fe282462aba57ed83ada910a91b90e', 'sourceMember': 'setup/resources/ThirdPartyNotices.txt',
     'retained': RETAINED + 'fantomas-fcs-upstream-ThirdPartyNotices.txt'},
    {'id': 'fsharp-core-license', 'component': 'FSharp.Core 10.1.203', 'sourceRepository': 'dotnet/dotnet',
     'sourceCommit': FSHARP_CORE['repositoryCommit'], 'sourceMember': 'src/fsharp/License.txt',
     'retained': RETAINED + 'fantomas-fcs-upstream-LICENSE.txt'},
    {'id': 'fsharp-core-third-party-notices', 'component': 'FSharp.Core 10.1.203', 'sourceRepository': 'dotnet/dotnet',
     'sourceCommit': FSHARP_CORE['repositoryCommit'], 'sourceMember': 'src/fsharp/setup/resources/ThirdPartyNotices.txt',
     'retained': RETAINED + 'fantomas-fcs-upstream-ThirdPartyNotices.txt'},
)
SDK_ARCHIVE_NOTICES = ('LICENSE.txt', 'ThirdPartyNotices.txt')
LIMITS = {'metadata': 8 * 1024**2, 'archive': 640 * 1024**2, 'notice': 4 * 1024**2, 'entries': 20000}
CLAIMS = {
    'sourceBuildClaimed': False,
    'historicalByteEqualityClaimed': False,
    'sourceBuiltSdkStandsInForPublisherBinary': False,
    'publisherSdkActuallyUsedByFantomasObserved': False,
    'a10Closed': False,
    'gateAComplete': False,
}


def raw_url(repository, commit, member):
    return 'https://raw.githubusercontent.com/%s/%s/%s' % (repository, commit, member)


def git_blob_sha1(raw):
    return hashlib.sha1(b'blob %d\0' % len(raw) + raw).hexdigest()


# ------------------------------------------------------------ pure readers

def listed_sha512(name, raw):
    """SHA-512 values a release metadata file lists for the selected archive."""
    value = json.loads(raw)
    releases = value.get('releases') if name == 'releases.json' else [value.get('release') or {}]
    found = []
    for release in releases or []:
        if release.get('release-version') != RELEASE_VERSION:
            continue
        for sdk in [release.get('sdk') or {}] + list(release.get('sdks') or []):
            if sdk.get('version') != SDK_VERSION:
                continue
            require(sdk.get('runtime-version') == RUNTIME_VERSION, name + ' pairs the SDK with another runtime')
            for row in sdk.get('files', []):
                if row.get('rid') == SDK_ARCHIVE['rid'] and row.get('url') == SDK_ARCHIVE['url']:
                    found.append(row.get('hash'))
    require(found, name + ' does not list the selected archive')
    require(len(set(found)) == 1, name + ' lists the selected archive with conflicting hashes')
    return found[0]


def zip_summary(path):
    """Entry count, the SDK directory and the root notices of the SDK zip, read as data."""
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        require(0 < len(infos) <= LIMITS['entries'], 'SDK archive entry count outside its bound')
        names = []
        for info in infos:
            name = info.filename
            raw = info.orig_filename
            require(not raw.startswith(('/', '\\')) and ':' not in raw and '\\' not in raw, 'SDK archive entry has an absolute or drive path')
            require('..' not in name.split('/'), 'SDK archive entry escapes its root')
            names.append(name)
        require(len(set(names)) == len(names), 'SDK archive has duplicate entries')
        files = [info for info in infos if not info.is_dir()]
        sdk_dirs = sorted({name.split('/')[1] for name in names if name.startswith('sdk/') and name.count('/') >= 2})
        require(sdk_dirs == [SDK_VERSION], 'SDK archive holds other than the selected SDK: %s' % sdk_dirs)
        manifest = hashlib.sha256()
        for info in sorted(files, key=lambda item: item.filename):
            manifest.update(('%s\0%d\0%08x\n' % (info.filename, info.file_size, info.CRC)).encode('utf-8'))
        notices = []
        for member in SDK_ARCHIVE_NOTICES:
            info = archive.getinfo(member)
            require(info.file_size <= LIMITS['notice'], member + ' exceeds its bound')
            body = archive.read(member)
            notices.append({'member': member, 'bytes': len(body), 'sha256': sha256(body)})
        return {'entries': len(infos), 'files': len(files), 'sdkDirectories': sdk_dirs,
                'crcManifestSha256': manifest.hexdigest(), 'rootNotices': notices}


def nupkg_member(path, member):
    with zipfile.ZipFile(path) as archive:
        nuspec = [name for name in archive.namelist() if name.endswith('.nuspec') and '/' not in name]
        require(len(nuspec) == 1, 'Package has other than one root nuspec')
        text = archive.read(nuspec[0]).decode('utf-8-sig')
        body = archive.read(member)
        signed = '.signature.p7s' in archive.namelist()
    repository = re.search(r'<repository [^>]*commit="([0-9a-f]{40})"', text)
    license_expression = re.search(r'<license type="expression">([^<]+)</license>', text)
    version = re.search(r'<version>([^<]+)</version>', text)
    return {'member': member, 'bytes': len(body), 'sha256': sha256(body),
            'nuspecVersion': version.group(1) if version else None,
            'nuspecRepositoryCommit': repository.group(1) if repository else None,
            'licenseExpression': license_expression.group(1) if license_expression else None,
            'repositorySignaturePresent': signed, 'licenseFilePresent': '<license type="file">' in text}


def array_pins(text, name):
    return A05.array_pins(text, name)


# ------------------------------------------------------------ acquisition

def acquire(arguments):
    root = Path(arguments.output)
    root.mkdir(mode=0o700)
    rows = {}

    def get(key, url, name, limit, accept=None):
        rows[key] = A05.download(url, root / name, limit, accept)
        return rows[key]

    get('releaseKey', A05.RELEASE_KEY['url'], 'release-key.asc', LIMITS['metadata'])
    get('cmsTrustRoot', A05.CMS_TRUST_ROOT['url'], 'cms-trust-root.crt', LIMITS['metadata'])
    for name, url in METADATA:
        get('metadata:' + name, url, 'metadata-' + name, LIMITS['metadata'])
        cms = A05.cms_reference(name, (root / ('metadata-' + name)).read_bytes())
        require(cms is not None, name + ' names no CMS signature')
        get('metadataCms:' + name, url.rsplit('/', 1)[0] + '/' + cms['file'], 'metadata-' + name + '.p7s', LIMITS['metadata'])
    get('sdkArchive', SDK_ARCHIVE['url'], SDK_ARCHIVE['name'], LIMITS['archive'])
    get('githubRelease', GITHUB_RELEASE_API, 'github-release.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('githubTagRef', GITHUB_TAG_REF_API, 'github-tag-ref.json', LIMITS['metadata'], 'application/vnd.github+json')
    get('sourceSignature', SOURCE_SIGNATURE_URL, 'dotnet-%s.tar.gz.sig' % SDK_VERSION, LIMITS['metadata'])
    get('sourceReleaseJson', SOURCE_RELEASE_JSON_URL, 'source-release.json', LIMITS['metadata'])
    get('sourceArchive', SOURCE_ARCHIVE_URL, 'dotnet-%s.tar.gz' % SDK_VERSION, LIMITS['archive'])
    get('fsharpCore', FSHARP_CORE['url'], 'fsharp.core.%s.nupkg' % FSHARP_CORE['version'], LIMITS['archive'])
    for notice in NOTICES:
        get('notice:' + notice['id'], raw_url(notice['sourceRepository'], notice['sourceCommit'], notice['sourceMember']),
            'notice-' + notice['id'], LIMITS['notice'])
    with open(root / 'acquisition.json', 'x') as handle:
        json.dump({'acquiredAt': A05.now(), 'downloads': rows}, handle, indent=2, sort_keys=True)
        handle.write('\n')


# ------------------------------------------------------------ verification

def verify(arguments):
    downloads = Path(arguments.downloads).resolve()
    scratch = Path(arguments.scratch).resolve()
    repository = Path(arguments.repository).resolve()
    scratch.mkdir(mode=0o700)
    rows = json.loads((downloads / 'acquisition.json').read_text())['downloads']

    def body_path(key):
        row = rows[key]
        require(row.get('httpStatus') == 200 and row.get('file'), key + ' was not downloaded')
        path = downloads / row['file']
        require(A05.file_identity(path) == {'bytes': row['bytes'], 'sha256': row['sha256']}, key + ' changed after acquisition')
        return path

    def transport(key):
        row = rows[key]
        return {k: row[k] for k in ('url', 'httpStatus', 'effectiveUrl', 'bytes', 'sha256') if k in row}

    running = Path(os.path.realpath(__file__)).read_bytes()
    require(running == (repository / VERIFIER_PATH).read_bytes(), 'Running verifier differs from the repository copy')
    require((HERE / 'dotnet-sdk10-attestation.py').read_bytes() == (repository / A05_VERIFIER_PATH).read_bytes(),
            'Imported A05 verifier differs from the repository copy')
    openssl = arguments.openssl
    openssl_v = A05.openssl_version(openssl)
    root_raw = body_path('cmsTrustRoot').read_bytes()
    require(len(root_raw) == A05.CMS_TRUST_ROOT['bytes'] and sha256(root_raw) == A05.CMS_TRUST_ROOT['certificateSha256'],
            'CMS trust root differs from its pin')
    anchor = scratch / 'cms-trust-root.pem'
    anchor.write_text(A05.pem_of(root_raw))
    verified_at = A05.now()

    # Binary half: the publisher's CMS-signed release metadata lists the archive's SHA-512.
    metadata = {}
    for name, url in METADATA:
        content = body_path('metadata:' + name)
        raw = content.read_bytes()
        cms = A05.cms_reference(name, raw)
        require(cms is not None, name + ' names no CMS signature')
        signature = body_path('metadataCms:' + name)
        evidence = A05.cms_evidence(openssl, scratch, name, signature, content, anchor)
        expiration = A05.metadata_expiration(cms['expiration'])
        metadata[name] = {
            'url': url, 'transport': transport('metadata:' + name),
            'cms': {'file': cms['file'], 'expiration': expiration, 'transport': transport('metadataCms:' + name),
                    'structure': A05.cms_structure(signature.read_bytes()), **evidence,
                    'verifiedBeforeExpiration': verified_at < expiration},
            'listedSha512': listed_sha512(name, raw),
        }
    archive = body_path('sdkArchive')
    archive_identity = A05.file_identity(archive)
    archive_sha512 = A05.sha512_of(archive)
    require(archive_identity == {'bytes': SDK_ARCHIVE['bytes'], 'sha256': SDK_ARCHIVE['sha256']}, 'SDK archive differs from its pin')
    require(archive_sha512 == SDK_ARCHIVE['sha512'], 'SDK archive SHA-512 differs from its pin')

    # Source half: the signed dotnet/dotnet source release names the commit the local VMR build used.
    armored = body_path('releaseKey').read_bytes()
    require(A05.identity(armored) == A05.RELEASE_KEY_FILE, 'Release key file differs from its pin')
    key_packets = A05.dearmor(armored.decode('ascii'))
    require([row['primaryFingerprint'] for row in A05.openpgp_keys(key_packets)] == [A05.RELEASE_KEY['primaryFingerprint']],
            'Release key fingerprint differs from its pin')
    home = scratch / 'gnupg'
    home.mkdir(mode=0o700)
    keyring = scratch / 'release-key.gpg'
    keyring.write_bytes(key_packets)
    gpgv_v = A05.gpgv_version()
    release = json.loads(body_path('githubRelease').read_text())
    tag_ref = json.loads(body_path('githubTagRef').read_text())
    source_release = json.loads(body_path('sourceReleaseJson').read_text())
    signature_path = body_path('sourceSignature')
    signature_raw = signature_path.read_bytes()
    assets = {row['name']: row for row in release['assets']}
    require((assets.get('dotnet-%s.tar.gz.sig' % SDK_VERSION) or {}).get('digest') == 'sha256:' + sha256(signature_raw),
            'Source signature differs from the release asset digest')
    require((assets.get('release.json') or {}).get('digest') == 'sha256:' + rows['sourceReleaseJson']['sha256'],
            'Source release.json differs from the release asset digest')
    source_archive = body_path('sourceArchive')
    signed = A05.run_gpgv(home, keyring, signature_path, source_archive)
    changed = scratch / 'source-archive-changed.tar.gz'
    shutil.copyfile(source_archive, changed)
    with open(changed, 'r+b') as handle:
        handle.seek(-1, os.SEEK_END)
        last = handle.read(1)
        handle.seek(-1, os.SEEK_END)
        handle.write(bytes([last[0] ^ 0x01]))
    changed_result = A05.run_gpgv(home, keyring, signature_path, changed)
    changed.unlink()
    restored = A05.run_gpgv(home, keyring, signature_path, source_archive)
    pax, _, _ = A05.tar_entries(source_archive, prefix='dotnet-%s/' % SDK_VERSION, keep=lambda name: False)
    pax_commits = [pax['comment']] if pax.get('comment') else []

    # FSharp.Core 10.1.203: the package member the Fantomas package bundles.
    fsharp_core_path = body_path('fsharpCore')
    require(A05.file_identity(fsharp_core_path) == {'bytes': FSHARP_CORE['bytes'], 'sha256': FSHARP_CORE['sha256']},
            'FSharp.Core package differs from its pin')
    fsharp_core = nupkg_member(fsharp_core_path, FSHARP_CORE['member'])

    notices = []
    for notice in NOTICES:
        body = body_path('notice:' + notice['id']).read_bytes()
        retained = (repository / notice['retained']).read_bytes()
        notices.append({**notice, 'bytes': len(body), 'sha256': sha256(body), 'gitBlobSha1': git_blob_sha1(body),
                        'transport': transport('notice:' + notice['id']),
                        'retainedSha256': sha256(retained), 'byteIdenticalToRetained': body == retained})

    record = {
        'schemaVersion': SCHEMA_VERSION,
        'profile': PROFILE,
        'verifierPath': VERIFIER_PATH,
        'reusedVerifierPath': A05_VERIFIER_PATH,
        'verifiedAt': verified_at,
        'tools': {'openssl': openssl_v, 'gpgv': gpgv_v},
        'fantomas': FANTOMAS,
        'selection': {
            'selected': 'publisher-archive',
            'sdkVersion': SDK_VERSION,
            'runtimeVersion': RUNTIME_VERSION,
            'rid': SDK_ARCHIVE['rid'],
            'carrierRunner': 'windows-2025',
            'carrierProfile': CARRIER_PROFILE_PATH,
            'reasons': [
                'Fantomas global.json declares exactly this SDK, and its release workflow installs it with actions/setup-dotnet '
                'on windows-latest, which downloads the publisher archive for that version.',
                'The declared producer SDK is that publisher binary; which SDK the publisher\'s release job actually resolved is '
                'unobserved. The local VMR build is a different binary (11.0.100-dev, linux-arm64) and does not stand in for '
                'the publisher binary under the conservative ruling (R-JV2, R-NT7).',
                'The publisher binary is verifiable: two CMS-signed metadata files list its SHA-512.',
            ],
            'sourceBuiltAlternative': {'record': SOURCE_BUILD_RECORD, 'sdkVersion': '11.0.100-dev', 'rid': 'linux-arm64',
                                       'commit': SOURCE_COMMIT, 'standsInForPublisherBinary': False},
            'rollForwardNote': 'rollForward latestMinor would accept a later 11.0 SDK; the carrier installs only the selected '
                               'SDK into an isolated root, so no other SDK is resolvable.',
        },
        'archive': {**{k: SDK_ARCHIVE[k] for k in ('rid', 'name', 'url', 'bytes', 'sha256', 'sha512')},
                    'transport': transport('sdkArchive'), 'summary': zip_summary(archive)},
        'metadata': metadata,
        'sourceRelease': {
            'tag': SOURCE_TAG, 'commit': SOURCE_COMMIT,
            'githubReleasePublishedAt': release.get('published_at'),
            'tagRefCommit': tag_ref['object']['sha'], 'tagRefType': tag_ref['object']['type'], 'tagRefAuthenticated': False,
            'releaseJsonSourceVersion': source_release.get('sourceVersion'),
            'releaseJsonSdkVersion': source_release.get('sdkVersion'),
            'archive': transport('sourceArchive'),
            'signature': {**transport('sourceSignature'), 'facts': A05.signature_facts(signature_raw)},
            'gpgv': signed, 'controls': {'changedLastByte': changed_result, 'restored': restored},
            'paxCommits': pax_commits,
            'releaseKeyPrimaryFingerprint': A05.RELEASE_KEY['primaryFingerprint'],
        },
        'fsharpCore': {**{k: FSHARP_CORE[k] for k in ('id', 'version', 'url', 'bytes', 'sha256', 'repositoryCommit')},
                       'packageMember': fsharp_core},
        'notices': notices,
        'claims': dict(CLAIMS),
    }
    summary = check_record(record)
    record['summary'] = summary
    check_record(record)
    with open(arguments.record, 'x') as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write('\n')
    return record


# ------------------------------------------------------------ data-only checks

def instant(text):
    found = re.fullmatch(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z', text or '')
    require(found is not None, 'Timestamp is not a UTC instant: %r' % text)
    return found.group(1)


def check_record(record):
    """Consistency of the record alone. Any overclaim, unverified route or pin drift refuses."""
    require(record.get('schemaVersion') == SCHEMA_VERSION and record.get('profile') == PROFILE, 'Unexpected record profile')
    require(record.get('claims') == CLAIMS, 'Record claims differ from the fixed non-claims')
    require(record.get('fantomas') == FANTOMAS, 'Fantomas identity differs from its pin')
    selection = record['selection']
    require(selection['selected'] == 'publisher-archive' and selection['sdkVersion'] == SDK_VERSION
            and selection['rid'] == SDK_ARCHIVE['rid'] and selection['carrierRunner'] == 'windows-2025',
            'Selection differs from the publisher archive on the release runner')
    require(selection['sdkVersion'] == FANTOMAS['globalJson']['version'], 'Selection is not the version Fantomas declares')
    alternative = selection['sourceBuiltAlternative']
    require(alternative['standsInForPublisherBinary'] is False, 'A source build cannot stand in')
    require(alternative['record'] == SOURCE_BUILD_RECORD and alternative['commit'] == SOURCE_COMMIT,
            'The source-built alternative is not the retained VMR build of the signed commit')
    archive = record['archive']
    for key in ('rid', 'name', 'url', 'bytes', 'sha256', 'sha512'):
        require(archive.get(key) == SDK_ARCHIVE[key], 'Archive ' + key + ' differs from its pin')
    require(archive['transport'].get('bytes') == SDK_ARCHIVE['bytes'] and archive['transport'].get('sha256') == SDK_ARCHIVE['sha256'],
            'Archive transport differs from its pin')
    require(archive['summary']['sdkDirectories'] == [SDK_VERSION], 'Archive holds another SDK')
    require(sorted(row['member'] for row in archive['summary']['rootNotices']) == sorted(SDK_ARCHIVE_NOTICES),
            'Archive root notices are incomplete')
    metadata = record['metadata']
    require(sorted(metadata) == sorted(name for name, _ in METADATA), 'Metadata set differs')
    cms_verified = []
    for name, url in METADATA:
        row = metadata[name]
        require(row['url'] == url and row['transport'].get('httpStatus') == 200, name + ' transport differs')
        cms = row['cms']
        openssl = cms.get('openssl') or {}
        controls = cms.get('controls') or {}
        good = (openssl.get('result') == 'VERIFIED' and openssl.get('exitCode') == 0
                and openssl.get('signerCertificateSha256') == A05.CMS_SIGNER['certificateSha256']
                and cms.get('trustRootCertificateSha256') == A05.CMS_TRUST_ROOT['certificateSha256']
                and cms.get('purpose') == A05.CMS_PURPOSE
                and all((controls.get(key) or {}).get('result') == expected and (controls.get(key) or {}).get('exitCode') not in (0, None)
                        for key, expected in A05.CMS_CONTROLS.items())
                and cms.get('verifiedBeforeExpiration') is True and cms.get('signatureVerified') is True)
        require(cms.get('signatureVerified') is good, name + ' claims a CMS verification its fields do not support')
        require(cms.get('certificateChainVerified') is cms.get('signatureVerified'), name + ' chain and signature flags disagree')
        require(cms.get('revocationChecked') is False, name + ' claims a revocation check that was not performed')
        require(cms.get('structure', {}).get('timestampVerified') is False, name + ' claims a timestamp check that was not performed')
        require(re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', cms.get('expiration') or '') is not None, name + ' expiration malformed')
        require(cms.get('verifiedBeforeExpiration') is (instant(record['verifiedAt']) < instant(cms['expiration'])),
                name + ' expiration flag disagrees with the recorded verification time')
        require(cms['transport'].get('httpStatus') == 200, name + ' signature was not served')
        if good:
            cms_verified.append(name)
        require(row['listedSha512'] == SDK_ARCHIVE['sha512'], name + ' lists another SHA-512 for the archive')
    require(len(cms_verified) == len(METADATA), 'Every listing must verify through CMS: %s' % cms_verified)
    source = record['sourceRelease']
    require(source['tag'] == SOURCE_TAG and source['commit'] == SOURCE_COMMIT, 'Source release identity differs')
    gpgv = source['gpgv']
    require(gpgv.get('result') == 'VALIDSIG' and gpgv.get('exitCode') == 0
            and gpgv.get('signingFingerprint') == gpgv.get('primaryFingerprint') == A05.RELEASE_KEY['primaryFingerprint'],
            'Source release is not signed by the pinned key')
    require(source['controls']['changedLastByte'].get('result') == 'BADSIG' and source['controls']['changedLastByte'].get('exitCode') != 0,
            'Changed source archive was not refused')
    require(source['controls']['restored'].get('result') == 'VALIDSIG', 'Restored source archive does not verify')
    require(source['paxCommits'] == [SOURCE_COMMIT], 'Signed archive names another commit')
    require(source['tagRefAuthenticated'] is False, 'The tag ref is not authenticated')
    require(source['tagRefType'] == 'commit' and source['tagRefCommit'] == SOURCE_COMMIT, 'The observed tag ref names another commit')
    require(source['releaseJsonSourceVersion'] == SOURCE_COMMIT and source['releaseJsonSdkVersion'] == SDK_VERSION,
            'Source release.json names another commit or SDK')
    require(source['signature']['facts']['createdAt'] == gpgv.get('createdAt'), 'Signature time disagrees with gpgv')
    core = record['fsharpCore']
    for key in ('id', 'version', 'url', 'bytes', 'sha256', 'repositoryCommit'):
        require(core.get(key) == FSHARP_CORE[key], 'FSharp.Core ' + key + ' differs from its pin')
    member = core['packageMember']
    require(member['member'] == FSHARP_CORE['member'] and member['nuspecVersion'] == FSHARP_CORE['version']
            and member['nuspecRepositoryCommit'] == FSHARP_CORE['repositoryCommit'], 'FSharp.Core package member identity differs')
    notices = record['notices']
    require([row['id'] for row in notices] == [row['id'] for row in NOTICES], 'Notice set differs')
    for row, pin in zip(notices, NOTICES):
        for key in ('component', 'sourceRepository', 'sourceCommit', 'sourceMember', 'retained'):
            require(row[key] == pin[key], 'Notice ' + pin['id'] + ' ' + key + ' differs')
        require(row['transport'].get('httpStatus') == 200 and row['transport'].get('sha256') == row['sha256'], 'Notice transport differs')
        require(row['byteIdenticalToRetained'] is (row['sha256'] == row['retainedSha256']), 'Notice equality claim differs from its hashes')
    summary = {
        'publisherArchiveCmsVerified': True,
        'cmsVerifiedListings': cms_verified,
        'sourceReleaseSignedCommit': SOURCE_COMMIT,
        'fsharpCoreMemberSha256': member['sha256'],
        'noticesByteIdenticalToRetained': [row['id'] for row in notices if row['byteIdenticalToRetained']],
        'noticesDifferingFromRetained': [row['id'] for row in notices if not row['byteIdenticalToRetained']],
        'a10Closed': False,
    }
    if 'summary' in record:
        require(record['summary'] == summary, 'Record summary differs from its fields')
    return summary


def cross_check(record, root):
    """Bind the record to the carrier profile, the formatter pins and the retained notices."""
    root = Path(root)
    profile = json.loads((root / CARRIER_PROFILE_PATH).read_text())
    sdk = profile['sdk']
    for key in ('version', 'rid', 'url', 'bytes', 'sha256', 'sha512'):
        expected = SDK_VERSION if key == 'version' else SDK_ARCHIVE[key]
        require(sdk.get(key) == expected, 'Carrier profile SDK ' + key + ' differs from the verified archive')
    require(sdk.get('selectionRecord') == 'scripts/producer-qualification/fantomas-sdk11-selection.v1.json',
            'Carrier profile does not name this record')
    require(profile['fantomas']['commit'] == FANTOMAS['commit'] and profile['fantomas']['tree'] == FANTOMAS['tree'],
            'Carrier profile Fantomas identity differs')
    require(profile['fsharpCorePackage'] == {k: FSHARP_CORE[k] for k in ('id', 'version', 'bytes', 'sha256')},
            'Carrier profile FSharp.Core package differs')
    build = json.loads((root / SOURCE_BUILD_RECORD).read_text())
    require(build['claims']['SDKSourceCommit'] == record['selection']['sourceBuiltAlternative']['commit'] == SOURCE_COMMIT,
            'The retained VMR build is not of the signed source commit')
    pins = (root / PINS_PATH).read_text()
    found = re.search(r'export const fantomasPackagePin = \{\s*url: "([^"]+)",\s*version: "([^"]+)",\s*bytes: (\d+),'
                      r'\s*sha256: "([0-9a-f]{64})",?\s*\} as const;', pins)
    require(found is not None, 'Fantomas package pin not found')
    published = profile['publishedPackage']
    require((published['url'], published['version'], published['bytes'], published['sha256'])
            == (found.group(1), found.group(2), int(found.group(3)), found.group(4)),
            'Carrier comparison package differs from the canonical Fantomas pin')
    core_pins = [row for row in array_pins(pins, 'fsharpFormatterPins') if row['member'] == 'FSharp.Core.dll']
    require(len(core_pins) == 1, 'FSharp.Core.dll pin not found once')
    member = record['fsharpCore']['packageMember']
    require({'bytes': member['bytes'], 'sha256': member['sha256']} == {'bytes': core_pins[0]['bytes'], 'sha256': core_pins[0]['sha256']},
            'Bundled FSharp.Core.dll differs from the FSharp.Core 10.1.203 package member')
    for row in record['notices']:
        retained = (root / row['retained']).read_bytes()
        require(sha256(retained) == row['retainedSha256'], 'Retained notice changed: ' + row['retained'])
    return {'carrierProfileBound': True, 'bundledFSharpCoreIsPackageMember': True, 'retainedNoticesUnchanged': True,
            'sourceBuildIsSignedCommit': True}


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
            print(json.dumps(record['summary'], sort_keys=True))
        return 0
    except Refused as error:
        print('refused: ' + str(error), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
