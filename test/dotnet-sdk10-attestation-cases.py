"""Synthetic controls for the .NET SDK 10.0.401 publisher-attestation verifier and record check.

Every archive, signature packet, key, layer and record here is built in
memory or in a temporary directory. No network, gpgv, dotnet or project code
runs. The first argument names the directory holding dotnet-sdk10-attestation.py,
so a changed copy can be tested.
"""
import base64
import copy
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest

DIRECTORY = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('dotnet_sdk10_attestation', DIRECTORY / 'dotnet-sdk10-attestation.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FPR = m.RELEASE_KEY['primaryFingerprint']
OTHER_FPR = '0123456789ABCDEF0123456789ABCDEF01234567'


def sha(data):
    return hashlib.sha256(data).hexdigest()


SOURCE_SIGNED_AT = '2026-08-24T05:09:02Z'


def validsig(fingerprint=FPR, created=SOURCE_SIGNED_AT):
    return {'result': 'VALIDSIG', 'exitCode': 0, 'signingFingerprint': fingerprint, 'primaryFingerprint': fingerprint, 'createdAt': created}


def badsig():
    return {'result': 'BADSIG', 'exitCode': 1, 'keyId': FPR[-16:]}


def tar_gz(entries, prefix='', pax=None):
    """entries: path -> bytes (file), 'dir', or ('symlink', target)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz', format=tarfile.PAX_FORMAT, pax_headers=pax or {}) as archive:
        for path, value in entries.items():
            info = tarfile.TarInfo(prefix + path)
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


def write(directory, name, data):
    path = Path(directory) / name
    path.write_bytes(data)
    return path


# ----------------------------------------------------------- synthetic record

SUMMARY = {'entries': 137, 'byType': {'directory': 11, 'file': 126}, 'manifestSha256': '5' * 64}
FILES = 4907
# Synthetic layer chains; the verifier's pinned chain digests are replaced by theirs.
LAYERS = {platform: [{'digest': 'sha256:%064x' % (index + 1), 'bytes': 1370 + index, 'diffId': 'sha256:%064x' % (index + 101)}
                     for index in range(count)] for platform, count in (('amd64', 3), ('arm64', 2))}
for platform, layers in LAYERS.items():
    m.IMAGE_PLATFORMS[platform]['layerChainSha256'] = m.canonical_digest(layers)
SIGNATURE_DIGEST = '7' * 64


EXPIRATION = '2027-02-08T16:26:03.6514661+00:00'
VERIFIED_AT = '2026-12-01T11:13:37Z'


def cms_transport(url, name):
    return {'url': url.rsplit('/', 1)[0] + '/' + name + '.20261110162603.p7s', 'httpStatus': 200, 'bytes': 10395, 'sha256': '5' * 64}


def metadata_rows():
    rows = []
    for name, url in m.METADATA:
        row = {'name': name, 'file': {'url': url, 'httpStatus': 200, 'bytes': 4099, 'sha256': '6' * 64}}
        if name in ('releases-index.json', 'releases.json'):
            row['signature'] = {'url': url + '.sig', 'httpStatus': 200, 'bytes': 827, 'sha256': '8' * 64,
                                'facts': {'createdAt': '2026-03-25T10:35:03Z', 'issuerKeyId': FPR[-16:]}, 'signaturePredatesRelease': True}
            row['gpgv'] = badsig()
            row['result'] = 'BADSIG'
            row['variantsTried'] = [{'variant': variant, 'sha256': '9' * 64, 'result': 'BADSIG'} for variant in m.BADSIG_VARIANTS]
        else:
            row['signature'] = {'url': url + '.sig', 'httpStatus': 404}
            row['result'] = 'missing'
        if name.endswith('.json') and not name.startswith('github'):
            row['cmsSignature'] = {'file': name + '.20261110162603.p7s', 'expiration': EXPIRATION, 'transport': cms_transport(url, name), 'detached': True,
                                   'openssl': {'result': 'UNTRUSTED', 'exitCode': 4}, 'signatureVerified': False, 'certificateChainVerified': False}
        rows.append(row)
    return rows


def archive_rows():
    rows = []
    for rid, pin in m.SDK_ARCHIVES.items():
        url = m.SDK_BASE_URL + 'dotnet-sdk-%s-%s.tar.gz' % (m.SDK_VERSION, rid)
        rows.append({'url': url, 'rid': rid, 'role': m.SDK_ROLES[rid], 'bytes': pin['bytes'], 'sha256': pin['sha256'], 'sha512': pin['sha512'],
                     'signatureProbes': [{'url': url + '.sig', 'httpStatus': 404}, {'url': url + '.asc', 'httpStatus': 404}],
                     'listedSha512Matches': {'releases.json': True, 'release.json': True, 'checksums': True}, 'publisherSignatureVerified': False,
                     'coveredBy': [],
                     'summary': copy.deepcopy(pin['summary'])})
    return rows


SHARED_SIGNED_AT = '2026-08-22T15:13:30Z'
SHARED_SIGNATURE_DIGEST = '4' * 64
TPN_ORIGIN = m.SHARED_TAG + ':' + m.NOTICE_ORIGINS[0]['sourceMember']
WINDOWS_DESKTOP_TPN = m.NOTICE_ORIGINS[1]['archiveMember']
WINDOWS_DESKTOP_ORIGIN = m.SHARED_TAG + ':' + m.NOTICE_ORIGINS[1]['sourceMember']


def inventory_row(bytes_, digest):
    return {'bytes': bytes_, 'sha256': digest, 'lfSha256': digest, 'normalisedSha256': digest}


# Source notice files the synthetic rows refer to, by release.
SOURCE_FILES = {
    m.TAG: {'LICENSE.TXT': inventory_row(1115, 'd' * 64), 'THIRD-PARTY-NOTICES.txt': inventory_row(4099, '6' * 64)},
    m.SHARED_TAG: {'LICENSE.TXT': inventory_row(1115, 'd' * 64), 'src/x/THIRD-PARTY-NOTICES.TXT': inventory_row(1370, '7' * 64),
                   m.NOTICE_ORIGINS[0]['sourceMember']: inventory_row(4099, 'b' * 64),
                   m.NOTICE_ORIGINS[1]['sourceMember']: dict(inventory_row(1115, '8' * 64), lfSha256='d' * 64),
                   **{path: inventory_row(1370, 'f' * 64) for _, path in m.TPN_INPUTS if path is not None and path != m.NOTICE_ORIGINS[1]['sourceMember']}},
}


def pin_inventories(sources):
    """Point the verifier's inventory pins at these synthetic inventories."""
    for source in sources:
        source['noticeFilesSha256'] = m.canonical_digest(sorted([name, value['sha256']] for name, value in source['files'].items()))
        source['noticeFiles'] = len(source['files'])
        m.SOURCE_INVENTORY_SHA256[source['tag']] = m.canonical_digest(source['files'])


SYNTHETIC_HEADING_ONLY = [{'line': 36, 'text': 'License notice for synthetic corefx', 'withinSection': 'License notice for Synthetic Alpha'}]


def section_rows():
    return [{'title': '(preamble)', 'line': 1, 'sha256': '1' * 64, 'sourceMember': m.TAG + ':THIRD-PARTY-NOTICES.txt', 'match': 'identical-section'},
            {'title': 'License notice for Synthetic Alpha', 'line': 11, 'sha256': '2' * 64, 'sourceMember': m.SHARED_TAG + ':src/x/THIRD-PARTY-NOTICES.TXT',
             'match': 'body-contained'},
            {'title': 'License notice for Synthetic Widget', 'line': 137, 'sha256': '3' * 64, 'sourceMember': None, 'match': None}]


def sections_row():
    rows = section_rows()
    return {'member': 'ThirdPartyNotices.txt', 'bytes': 4099, 'sha256': 'b' * 64, 'lfSha256': 'b' * 64, 'relation': 'sections',
            'origin': {'sourceMember': TPN_ORIGIN, 'relation': 'different'}, 'sections': 3, 'sectionsMatched': 2,
            'matchedBy': {'identical-section': 1, 'body-contained': 1}, 'unmatchedSections': ['License notice for Synthetic Widget'],
            'sectionsSha256': m.canonical_digest(rows), 'sectionRows': rows, 'inputSections': input_section_rows(), 'headingOnlyLines': copy.deepcopy(SYNTHETIC_HEADING_ONLY)}


def input_section_rows():
    return [{'title': 'License notice for Synthetic Alpha', 'line': 11, 'bodyLines': 7, 'sha256': '2' * 64,
             'inputMember': m.SHARED_TAG + ':' + m.TPN_INPUTS[0][1], 'match': 'identical-section'},
            {'title': 'License notice for Synthetic Gamma', 'line': 37, 'bodyLines': 0, 'sha256': '5' * 64, 'inputMember': None, 'match': None},
            {'title': 'License notice for Synthetic Widget', 'line': 137, 'bodyLines': 5, 'sha256': '3' * 64, 'inputMember': None, 'match': None}]


def tpn_identical_row():
    return {'member': 'ThirdPartyNotices.txt', 'bytes': 4099, 'sha256': 'b' * 64, 'lfSha256': 'b' * 64, 'relation': 'byte-identical',
            'sourceMembers': [TPN_ORIGIN], 'origin': {'sourceMember': TPN_ORIGIN, 'relation': 'byte-identical'}, 'inputSections': input_section_rows(),
            'headingOnlyLines': copy.deepcopy(SYNTHETIC_HEADING_ONLY)}


def notice_members():
    rows = [{'member': 'LICENSE.txt', 'bytes': 1115, 'sha256': 'd' * 64, 'lfSha256': 'd' * 64, 'relation': 'byte-identical',
             'sourceMembers': [m.TAG + ':LICENSE.TXT']},
            sections_row()]
    for name in m.ARCHIVE_NOTICE_MEMBERS[2:]:
        if name == WINDOWS_DESKTOP_TPN:
            rows.append({'member': name, 'bytes': 1137, 'sha256': '9' * 64, 'lfSha256': 'd' * 64, 'normalisedSha256': '8' * 64,
                         'relation': 'text-identical-after-line-ending-normalisation', 'sourceMembers': [WINDOWS_DESKTOP_ORIGIN],
                         'origin': {'sourceMember': WINDOWS_DESKTOP_ORIGIN, 'relation': 'identical-after-line-ending-conversion'}})
        else:
            rows.append({'member': name, 'bytes': 1115, 'sha256': 'd' * 64, 'lfSha256': 'd' * 64, 'relation': 'byte-identical',
                         'sourceMembers': [m.TAG + ':LICENSE.TXT', m.SHARED_TAG + ':LICENSE.TXT']})
    return rows


def notice_origin_rows():
    rows = []
    for origin in m.NOTICE_ORIGINS:
        row = {'archiveMember': origin['archiveMember'], 'sourceMember': m.SHARED_TAG + ':' + origin['sourceMember'],
               'producedBy': {'member': origin['producedBy'], 'bytes': 5838, 'sha256': 'f' * 64}, 'statement': origin['statement'], 'statementFound': True}
        if origin['project'] is not None:
            row.update(project=origin['project'], projectPresent=True)
        rows.append(row)
    return rows


def notices_block():
    return {'sources': [{'tag': tag, 'commit': commit, 'noticeFiles': len(SOURCE_FILES[tag]), 'files': copy.deepcopy(SOURCE_FILES[tag]),
                         'noticeFilesSha256': m.canonical_digest(sorted([name, value['sha256']] for name, value in SOURCE_FILES[tag].items()))}
                        for tag, commit in ((m.TAG, m.COMMIT), (m.SHARED_TAG, m.SHARED_COMMIT))],
            'sourceRootNotices': [{'member': name, 'bytes': 1, 'sha256': 'c' * 64} for name in m.SOURCE_ROOT_NOTICES],
            'origins': notice_origin_rows(),
            'regenerator': {'member': m.TPN_REGENERATOR['member'], 'bytes': 1843, 'sha256': 'f' * 64, 'statement': m.TPN_REGENERATOR['statement'],
                            'statementFound': True, 'repositories': list(m.TPN_REGENERATOR['repositories']),
                            'output': m.SHARED_TAG + ':' + m.TPN_REGENERATOR['output']},
            'generatorInputs': [{'repository': name, 'sourceMember': None} if path is None else
                                dict({k: SOURCE_FILES[m.SHARED_TAG][path][k] for k in ('bytes', 'sha256')}, repository=name, sourceMember=m.SHARED_TAG + ':' + path)
                                for name, path in m.TPN_INPUTS],
            'archives': [{'rid': rid, 'members': notice_members()} for rid in m.SDK_ARCHIVES]}


def shared_source():
    return {'tag': m.SHARED_TAG, 'commit': m.SHARED_COMMIT, 'role': 'synthetic',
            'githubRelease': {'publishedAt': m.SHARED_RELEASE_PUBLISHED_AT,
                              'assets': [{'name': m.SHARED_TAG_SIGNATURE_ASSET, 'bytes': 827, 'digest': 'sha256:' + SHARED_SIGNATURE_DIGEST}]},
            'tagRef': {'objectType': 'commit', 'objectSha': m.SHARED_COMMIT, 'authenticated': False},
            'tagArchive': dict(m.SHARED_TAG_ARCHIVE, url=m.SHARED_TAG_ARCHIVE_URL, httpStatus=200, paxGlobalComment=m.SHARED_COMMIT, summary=dict(SUMMARY)),
            'signature': {'url': m.SHARED_TAG_SIGNATURE_URL, 'httpStatus': 200, 'bytes': 827, 'sha256': SHARED_SIGNATURE_DIGEST,
                          'releaseAssetDigest': 'sha256:' + SHARED_SIGNATURE_DIGEST, 'facts': {'createdAt': SHARED_SIGNED_AT, 'issuerKeyId': FPR[-16:]},
                          'gpgv': validsig(created=SHARED_SIGNED_AT), 'fingerprintAsserted': True,
                          'mutationControl': {'mutation': 'synthetic', 'changed': badsig(), 'restored': validsig(created=SHARED_SIGNED_AT)}},
            'binding': dict(m.SHARED_BINDING_FILE, member=m.SHARED_BINDING_MEMBER, dependencies=copy.deepcopy(list(m.SHARED_BINDING_ROWS)))}


for _tag in SOURCE_FILES:
    m.SOURCE_INVENTORY_SHA256[_tag] = m.canonical_digest(SOURCE_FILES[_tag])
m.INPUT_SECTIONS_SHA256 = {'b' * 64: {'inputSections': m.canonical_digest(input_section_rows()),
                                      'headingOnlyLines': m.canonical_digest(SYNTHETIC_HEADING_ONLY)}}


def valid_record():
    """A record that passes check_record: source verified, binary blocked, notices open."""
    argv = ['./build.sh', '--synthetic-flag']
    record = {
        'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE, 'scope': 'synthetic', 'classification': 'publisher-attested',
        'classificationMeaning': 'synthetic', 'classificationAttained': False, 'sourceBuildClaimed': False, 'reproductionClaimed': False,
        'historicalByteEqualityClaimed': False, 'observedAt': '2026-12-01T00:00:00Z',
        'verifier': {'path': m.VERIFIER_PATH, 'bytes': 1, 'sha256': '0' * 64},
        'operatorExecution': {'trust': 'synthetic', 'programsRun': ['gpgv', 'openssl'], 'dotnetOrProjectCodeExecuted': False, 'buildScriptsRun': False,
                              'archivesExtractedToDisk': False, 'describedAsSandboxed': False},
        'releaseKey': {'url': m.RELEASE_KEY['url'], 'file': dict(m.RELEASE_KEY_FILE), 'primaryFingerprint': FPR, 'signingKeyId': FPR[-16:],
                       'keys': [{'primaryFingerprint': FPR, 'userIds': ['synthetic'], 'subkeyFingerprints': []}], 'fingerprintAsserted': True},
        'source': {
            'tag': m.TAG, 'commit': m.COMMIT,
            'githubRelease': {'publishedAt': m.RELEASE_PUBLISHED_AT,
                              'assets': [{'name': m.TAG_SIGNATURE_ASSET, 'bytes': 827, 'digest': 'sha256:' + SIGNATURE_DIGEST}]},
            'tagRef': {'objectType': 'commit', 'objectSha': m.COMMIT, 'authenticated': False},
            'tagArchive': dict(m.TAG_ARCHIVE, url=m.TAG_ARCHIVE_URL, httpStatus=200, paxGlobalComment=m.COMMIT, summary=dict(SUMMARY)),
            'signature': {'url': m.TAG_SIGNATURE_URL, 'httpStatus': 200, 'bytes': 827, 'sha256': SIGNATURE_DIGEST, 'releaseAssetDigest': 'sha256:' + SIGNATURE_DIGEST,
                          'facts': {'createdAt': SOURCE_SIGNED_AT, 'issuerKeyId': FPR[-16:]}, 'gpgv': validsig(), 'fingerprintAsserted': True,
                          'mutationControl': {'mutation': 'synthetic', 'changed': badsig(), 'restored': validsig()}},
            'commitArchive': dict(m.COMMIT_ARCHIVE, paxGlobalComment=m.COMMIT, summary=dict(SUMMARY)),
            'archiveEquality': {'compared': list(m.ARCHIVE_COMPARED_FIELDS), 'onlyInTagArchive': [], 'onlyInCommitArchive': [], 'differing': [], 'differences': 0},
            'recipe': {'members': [dict(row) for row in m.RECIPE_PINS], 'operatorProfile': m.SOURCE_PROFILE_PATH,
                       'buildArgv': argv, 'buildArgvSha256': m.canonical_digest(argv), 'executed': False},
        },
        'sharedSource': shared_source(),
        'binary': {'status': 'blocked', 'publisherSignatureVerified': False, 'verifiedBy': None,
                   'reason': m.CMS_BLOCK_REASON + ' ' + m.BINARY_BLOCK_REASON,
                   'cmsTrust': {'trustRoot': dict(m.CMS_TRUST_ROOT), 'signer': dict(m.CMS_SIGNER), 'purpose': 'codesign', 'systemTrustStoreUsed': False,
                                'verifiedAt': VERIFIED_AT},
                   'openpgp': {'status': 'blocked', 'reason': m.BINARY_BLOCK_REASON,
                               'upstreamIssue': {'url': m.UPSTREAM_ISSUE, 'state': 'open', 'commentedByThisProject': False}},
                   'archives': archive_rows(), 'metadata': metadata_rows()},
        'components': {'archive': 'linux-musl-arm64',
                       'pinSets': [{'name': name, 'path': value['path'], 'pins': value['count'], 'pinsSha256': '3' * 64, 'matched': value['count'],
                                    'missing': [], 'differing': []} for name, value in sorted(m.PIN_SETS.items())],
                       'images': {'index': m.IMAGE_INDEX, 'repository': m.IMAGE_REPOSITORY, 'dockerfiles': list(m.IMAGE_DOCKERFILES),
                                  'nonSdkDockerfiles': list(m.IMAGE_NON_SDK_DOCKERFILES),
                                  'variants': [{'platform': platform, 'manifest': value['manifest'], 'config': value['config'], 'rid': value['rid'],
                                                'layers': copy.deepcopy(LAYERS[platform]), 'identical': FILES,
                                                'differing': [], 'absentFromImage': 0, 'archiveMembersCompared': FILES, 'imageOnly': []}
                                               for platform, value in sorted(m.IMAGE_PLATFORMS.items())]}},
        'notices': notices_block(),
        'unresolvedInputs': [{'id': 'binary-publisher-signature', 'upstreamIssue': m.UPSTREAM_ISSUE, 'reason': 'synthetic'}]
                            + [{'id': 'notice:%s:ThirdPartyNotices.txt' % rid, 'reason': 'synthetic'} for rid in m.SDK_ARCHIVES]
                            + [{'id': 'a02', 'reason': 'synthetic'}],
        'publisherAttestations': [],
        'requirements': {
            'selectedArchivesPinnedBySizeAndSha256': {'state': 'verified'},
            'publisherSignatureOverSelectedArchivesWithPinnedKey': {'state': 'not-verified', 'reason': 'synthetic'},
            'sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit': {'state': 'verified'},
            'buildRecipeReference': {'state': 'verified'},
            'consumedSdkMembersMatchSelectedArchives': {'state': 'verified'},
            'completeNoticesReconciledWithSource': {'state': 'not-verified', 'reason': 'synthetic'},
            'a02DependencyClosed': dict(m.A02_OPEN),
        },
        'a05Closed': False,
        'gateAComplete': False,
    }
    return record


def sign_metadata(record, created='2026-11-10T16:31:06Z'):
    """A verifying releases.json signature made after the release, listing both archives."""
    row = [row for row in record['binary']['metadata'] if row['name'] == 'releases.json'][0]
    row['gpgv'] = validsig(created=created)
    row['result'] = 'VALIDSIG'
    row['signature']['facts']['createdAt'] = created
    row['signature']['signaturePredatesRelease'] = created < m.RELEASE_PUBLISHED_AT
    return record


def claim_binary(record, route='openpgp-release-metadata'):
    binary = record['binary']
    binary['publisherSignatureVerified'] = True
    binary['status'] = 'verified'
    binary['verifiedBy'] = route
    binary['reason'] = None
    if route == 'openpgp-release-metadata':
        binary['openpgp']['status'] = 'verified'
    for row in binary['archives']:
        row['publisherSignatureVerified'] = True
    record['requirements']['publisherSignatureOverSelectedArchivesWithPinnedKey'] = {'state': 'verified'}
    record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row['id'] != 'binary-publisher-signature']
    return record


SIGNER = m.CMS_SIGNER['certificateSha256']
INTERMEDIATE = '%064x' % 0x137


def verified_cms(name, url):
    return {'file': name + '.20261110162603.p7s', 'expiration': EXPIRATION, 'transport': cms_transport(url, name), 'detached': True,
            'signedAttributesPresent': False, 'timestampVerified': False,
            'openssl': {'result': 'VERIFIED', 'exitCode': 0, 'signerCertificateSha256': SIGNER, 'embeddedCertificateSha256': sorted([SIGNER, INTERMEDIATE])},
            'purpose': 'codesign', 'trustRootCertificateSha256': m.CMS_TRUST_ROOT['certificateSha256'], 'revocationChecked': False,
            'controls': {'changedContent': {'result': 'BAD_SIGNATURE', 'exitCode': 4}, 'embeddedCertificatesAsAnchor': {'result': 'UNTRUSTED', 'exitCode': 4},
                         'smimePurpose': {'result': 'WRONG_PURPOSE', 'exitCode': 4}},
            'signatureVerified': True, 'certificateChainVerified': True}


def cms_verify(record, names=('release.json', 'releases.json')):
    """The observed shape: CMS signatures of the listing metadata verify and cover both archives."""
    for row in record['binary']['metadata']:
        if row['name'] in names:
            row['cmsSignature'] = verified_cms(row['name'], row['file']['url'])
    for row in record['binary']['archives']:
        row['coveredBy'] = sorted(name for name in names if name in m.LISTING_FORMATS and row['listedSha512Matches'][name])
    return claim_binary(record, 'cms-release-metadata')


def resolve(record):
    """Every requirement met except A02, which the ledger lists as open."""
    cms_verify(record)
    for archive in record['notices']['archives']:
        archive['members'][1] = tpn_identical_row()
    record['unresolvedInputs'] = [{'id': 'a02', 'reason': 'synthetic'}]
    record['requirements'] = {name: {'state': 'verified'} for name in m.REQUIREMENTS}
    record['requirements']['completeNoticesReconciledWithSource'] = {'state': 'verified', 'route': m.NOTICES_ROUTE}
    record['requirements']['a02DependencyClosed'] = dict(m.A02_OPEN)
    return record


def close_a02(record):
    """A02 as a closed ledger row yields it; A05 closes when nothing else is open."""
    record['requirements']['a02DependencyClosed'] = {'state': 'verified', 'evidence': copy.deepcopy(m.A02_CLOSED_EVIDENCE)}
    record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row['id'] != 'a02']
    record['a05Closed'] = record['classificationAttained'] = not record['unresolvedInputs'] and all(
        value['state'] == 'verified' for value in record['requirements'].values())
    return record


class RecordControls(unittest.TestCase):
    def refused(self, record, pattern):
        with self.assertRaisesRegex(m.Refused, pattern):
            m.check_record(record)

    def test_valid_blocked_record_is_accepted_and_stays_open(self):
        summary = m.check_record(valid_record())
        self.assertEqual((summary['a05Closed'], summary['binaryStatus'], summary['unresolved']), (False, 'blocked', 4))

    def test_record_resolved_except_a02_stays_open(self):
        summary = m.check_record(resolve(valid_record()))
        self.assertEqual((summary['a05Closed'], summary['binaryStatus'], summary['unresolved']), (False, 'verified', 1))

    def test_record_with_a02_closed_by_the_ledger_closes_a05(self):
        summary = m.check_record(close_a02(resolve(valid_record())))
        self.assertEqual((summary['a05Closed'], summary['binaryStatus'], summary['unresolved']), (True, 'verified', 0))

    def test_closed_a02_alone_does_not_close_a05(self):
        record = close_a02(valid_record())
        self.assertFalse(record['a05Closed'])
        summary = m.check_record(record)
        self.assertEqual((summary['a05Closed'], summary['unresolved']), (False, 3))

    def test_record_claiming_a02_closed_without_the_ledger_evidence(self):
        for evidence in (None, dict(m.A02_CLOSED_EVIDENCE, ledgerRow='A03'),
                         dict(m.A02_CLOSED_EVIDENCE, reconciliation=dict(m.A02_CLOSED_EVIDENCE['reconciliation'], row='N6'))):
            record = close_a02(resolve(valid_record()))
            record['requirements']['a02DependencyClosed'] = {'state': 'verified'} if evidence is None else {'state': 'verified', 'evidence': evidence}
            self.refused(record, 'A02 dependency differs from both closure plan ledger states')

    def test_open_a02_with_another_reason(self):
        record = resolve(valid_record())
        record['requirements']['a02DependencyClosed'] = {'state': 'not-verified', 'reason': 'A02 is fine, really.'}
        self.refused(record, 'A02 dependency differs from both closure plan ledger states')

    def test_closed_a02_still_listed_as_unresolved(self):
        record = close_a02(resolve(valid_record()))
        record['unresolvedInputs'] = [{'id': 'a02', 'reason': 'synthetic'}]
        record['a05Closed'] = record['classificationAttained'] = False
        self.refused(record, 'Unresolved inputs differ from the failed checks')

    def test_closed_a02_with_a05_left_open(self):
        record = close_a02(resolve(valid_record()))
        record['a05Closed'] = record['classificationAttained'] = False
        self.refused(record, 'a05Closed must be true only')

    def test_cms_verified_record_is_accepted_and_stays_open(self):
        summary = m.check_record(cms_verify(valid_record()))
        self.assertEqual((summary['a05Closed'], summary['binaryStatus'], summary['unresolved']), (False, 'verified', 3))

    def test_one_verified_listing_signature_covers_the_archives(self):
        summary = m.check_record(cms_verify(valid_record(), names=('release.json',)))
        self.assertEqual(summary['binaryStatus'], 'verified')

    def test_openpgp_route_verified_beside_failing_cms_is_accepted(self):
        self.assertEqual(m.check_record(claim_binary(sign_metadata(valid_record())))['binaryStatus'], 'verified')

    def cms_row(self, record, name='release.json'):
        return [row for row in record['binary']['metadata'] if row['name'] == name][0]['cmsSignature']

    def test_cms_signed_by_another_signer(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['openssl']['signerCertificateSha256'] = INTERMEDIATE
        self.refused(record, 'release.json: CMS signer differs from the pinned signer')

    def test_cms_signer_not_among_the_signature_certificates(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['openssl']['embeddedCertificateSha256'] = [INTERMEDIATE]
        self.refused(record, 'not among the signature certificates')

    def test_cms_verified_under_another_root(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['trustRootCertificateSha256'] = 'f' * 64
        self.refused(record, 'another root or purpose')

    def test_cms_verified_for_another_purpose(self):
        record = cms_verify(valid_record())
        self.cms_row(record, 'releases.json')['purpose'] = 'any'
        self.refused(record, 'another root or purpose')

    def test_cms_trust_pin_changed(self):
        record = cms_verify(valid_record())
        record['binary']['cmsTrust']['trustRoot']['certificateSha256'] = 'f' * 64
        self.refused(record, 'CMS trust root, signer or purpose differs')

    def test_cms_system_store_used(self):
        record = cms_verify(valid_record())
        record['binary']['cmsTrust']['systemTrustStoreUsed'] = True
        self.refused(record, 'CMS trust root, signer or purpose differs')

    def test_cms_changed_content_accepted(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['controls']['changedContent'] = {'result': 'VERIFIED', 'exitCode': 0}
        self.refused(record, 'control changedContent was not refused')

    def test_cms_embedded_certificates_trusted_as_anchor(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['controls']['embeddedCertificatesAsAnchor'] = {'result': 'VERIFIED', 'exitCode': 0}
        self.refused(record, 'control embeddedCertificatesAsAnchor was not refused')

    def test_cms_purpose_not_enforced(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['controls']['smimePurpose'] = {'result': 'BAD_SIGNATURE', 'exitCode': 4}
        self.refused(record, 'control smimePurpose was not refused')

    def test_cms_claimed_verified_without_openssl_verification(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['openssl'] = {'result': 'BAD_SIGNATURE', 'exitCode': 4}
        self.refused(record, 'without an openssl verification')

    def test_cms_flags_inconsistent(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['certificateChainVerified'] = False
        self.refused(record, 'CMS verification flags are inconsistent')

    def test_cms_not_a_detached_downloaded_signature(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['detached'] = False
        self.refused(record, 'not a downloaded detached signature')

    def test_cms_coverage_claimed_by_an_unverified_signature(self):
        record = cms_verify(valid_record(), names=('release.json',))
        record['binary']['archives'][0]['coveredBy'] = ['release.json', 'releases.json']
        self.refused(record, 'CMS coverage differs from the verified listing signatures')

    def test_cms_signed_index_lists_no_archive(self):
        self.refused(cms_verify(valid_record(), names=('releases-index.json',)), 'no verifying signature by the pinned key covers')

    def test_cms_listing_that_omits_one_archive(self):
        record = valid_record()
        record['binary']['archives'][1]['listedSha512Matches']['release.json'] = False
        self.refused(cms_verify(record, names=('release.json',)), 'no verifying signature by the pinned key covers')

    def test_cms_signed_metadata_not_downloaded(self):
        record = cms_verify(valid_record())
        row = [row for row in record['binary']['metadata'] if row['name'] == 'release.json'][0]
        row['file'] = {'url': row['file']['url'], 'httpStatus': 404}
        self.refused(record, 'CMS-signed metadata content was not downloaded')

    def test_cms_signature_from_another_location(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['transport']['url'] = 'https://example.invalid/release.json.20261110162603.p7s'
        self.refused(record, 'not a downloaded detached signature named by its metadata')

    def test_cms_signature_without_its_identity(self):
        record = cms_verify(valid_record())
        del self.cms_row(record)['transport']['sha256']
        self.refused(record, 'not a downloaded detached signature named by its metadata')

    def test_cms_metadata_expired_when_verified(self):
        record = cms_verify(valid_record())
        record['binary']['cmsTrust']['verifiedAt'] = '2027-02-08T16:26:04Z'
        self.refused(record, 'had expired when verified')

    def test_cms_metadata_verified_one_second_before_expiry_is_accepted(self):
        record = cms_verify(valid_record())
        record['binary']['cmsTrust']['verifiedAt'] = '2027-02-08T16:26:02Z'
        self.assertEqual(m.check_record(record)['binaryStatus'], 'verified')

    def test_cms_control_without_an_exit_code(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['controls']['changedContent']['exitCode'] = None
        self.refused(record, 'control changedContent was not refused')

    def test_cms_revocation_claimed_checked(self):
        record = cms_verify(valid_record())
        self.cms_row(record)['revocationChecked'] = True
        self.refused(record, 'checks neither revocation nor the timestamp token')

    def test_cms_timestamp_claimed_verified(self):
        record = cms_verify(valid_record())
        self.cms_row(record, 'releases.json')['timestampVerified'] = True
        self.refused(record, 'checks neither revocation nor the timestamp token')

    def test_one_archive_covered_keeps_the_binary_half_blocked(self):
        record = valid_record()
        record['binary']['archives'][1]['listedSha512Matches']['release.json'] = False
        for row in record['binary']['metadata']:
            if row['name'] == 'release.json':
                row['cmsSignature'] = verified_cms('release.json', row['file']['url'])
        record['binary']['archives'][0]['coveredBy'] = ['release.json']
        record['binary']['archives'][0]['publisherSignatureVerified'] = True
        self.assertEqual(m.check_record(record)['binaryStatus'], 'blocked')

    def test_blocked_binary_half_while_every_archive_is_covered(self):
        record = cms_verify(valid_record())
        binary = record['binary']
        binary.update(publisherSignatureVerified=False, status='blocked', verifiedBy=None, reason=m.CMS_BLOCK_REASON + ' ' + m.BINARY_BLOCK_REASON)
        record['requirements']['publisherSignatureOverSelectedArchivesWithPinnedKey'] = {'state': 'not-verified', 'reason': 'synthetic'}
        record['unresolvedInputs'].insert(0, {'id': 'binary-publisher-signature', 'reason': 'synthetic'})
        self.refused(record, 'Binary signature state differs from its archives')

    def test_archive_flag_differing_from_its_coverage(self):
        record = cms_verify(valid_record())
        record['binary']['archives'][0]['publisherSignatureVerified'] = False
        self.refused(record, 'signature state differs from its coverage')

    def test_encoding_controls_dropped(self):
        record = valid_record()
        record['binary']['metadata'][0]['variantsTried'] = []
        self.refused(record, 'encoding controls differ from the recorded set')

    def test_archive_pin_requirement_reported_open(self):
        record = valid_record()
        record['requirements']['selectedArchivesPinnedBySizeAndSha256'] = {'state': 'not-verified', 'reason': 'synthetic'}
        self.refused(record, 'selectedArchivesPinnedBySizeAndSha256 state differs')

    def test_unknown_cms_outcome(self):
        record = valid_record()
        self.cms_row(record)['openssl']['result'] = 'MAYBE'
        self.refused(record, 'unknown CMS outcome')

    def test_verified_binary_naming_another_route(self):
        record = cms_verify(valid_record())
        record['binary']['verifiedBy'] = 'openpgp-release-metadata'
        self.refused(record, 'names another verifying route')

    def test_openpgp_route_claimed_verified_while_badsig(self):
        record = cms_verify(valid_record())
        record['binary']['openpgp']['status'] = 'verified'
        self.refused(record, 'OpenPGP route status differs')

    def test_binary_claimed_verified_while_metadata_is_badsig(self):
        self.refused(claim_binary(valid_record()), 'no verifying signature by the pinned key covers')

    def test_binary_claimed_verified_by_a_signature_older_than_the_release(self):
        self.refused(claim_binary(sign_metadata(valid_record(), created='2026-03-25T10:35:03Z')), 'no verifying signature by the pinned key covers')

    def test_binary_claimed_verified_by_metadata_that_does_not_list_the_archive(self):
        record = claim_binary(sign_metadata(valid_record()))
        record['binary']['archives'][1]['listedSha512Matches']['releases.json'] = False
        self.refused(record, 'no verifying signature by the pinned key covers')

    def test_binary_claimed_verified_by_a_signature_from_another_key(self):
        record = claim_binary(sign_metadata(valid_record()))
        record['binary']['metadata'][1]['gpgv'] = validsig(OTHER_FPR, created='2026-11-10T16:31:06Z')
        self.refused(record, 'no verifying signature by the pinned key covers')

    def test_binary_verified_by_a_covering_signature_is_accepted_but_a05_stays_open(self):
        summary = m.check_record(claim_binary(sign_metadata(valid_record())))
        self.assertEqual((summary['binaryStatus'], summary['a05Closed']), ('verified', False))

    def test_verified_binary_with_blocked_status(self):
        record = claim_binary(sign_metadata(valid_record()))
        record['binary']['status'] = 'blocked'
        self.refused(record, 'Binary status differs')

    def test_one_archive_left_unsigned_in_a_verified_binary_half(self):
        record = claim_binary(sign_metadata(valid_record()))
        record['binary']['archives'][0]['publisherSignatureVerified'] = False
        self.refused(record, 'signature state differs from its coverage')

    def test_blocked_binary_without_its_unresolved_input(self):
        record = valid_record()
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if row['id'] != 'binary-publisher-signature']
        self.refused(record, 'Blocked binary half is not an unresolved input')

    def test_blocked_binary_naming_another_upstream_issue(self):
        record = valid_record()
        record['binary']['openpgp']['upstreamIssue']['url'] = 'https://github.com/dotnet/core/issues/10731'
        self.refused(record, 'lacks its upstream report')

    def test_changed_release_key_fingerprint(self):
        record = valid_record()
        record['releaseKey']['primaryFingerprint'] = OTHER_FPR
        self.refused(record, 'Release key fingerprint differs')

    def test_release_key_block_with_another_primary(self):
        record = valid_record()
        record['releaseKey']['keys'][0]['primaryFingerprint'] = OTHER_FPR
        self.refused(record, 'holds another primary key')

    def test_changed_release_key_file(self):
        record = valid_record()
        record['releaseKey']['file']['sha256'] = 'f' * 64
        self.refused(record, 'Release key source differs')

    def test_source_signature_by_another_key(self):
        record = valid_record()
        record['source']['signature']['gpgv'] = validsig(OTHER_FPR)
        self.refused(record, 'not a valid signature by the pinned key')

    def test_source_signature_recorded_but_not_asserted(self):
        record = valid_record()
        record['source']['signature']['fingerprintAsserted'] = False
        self.refused(record, 'recorded but not asserted')

    def test_source_signature_differing_from_its_release_asset(self):
        record = valid_record()
        record['source']['signature']['releaseAssetDigest'] = 'sha256:' + 'e' * 64
        self.refused(record, 'release asset digest')

    def test_changed_archive_accepted_by_the_mutation_control(self):
        record = valid_record()
        record['source']['signature']['mutationControl']['changed'] = validsig()
        self.refused(record, 'Changed tag archive was not refused')

    def test_mutation_control_refused_by_a_failure_other_than_badsig(self):
        record = valid_record()
        record['source']['signature']['mutationControl']['changed'] = {'result': 'ERRSIG', 'exitCode': 2, 'keyId': FPR[-16:]}
        self.refused(record, 'Changed tag archive was not refused')

    def test_restored_archive_not_verifying_again(self):
        record = valid_record()
        record['source']['signature']['mutationControl']['restored'] = badsig()
        self.refused(record, 'did not verify again')

    def test_tag_archive_carrying_another_commit(self):
        record = valid_record()
        record['source']['tagArchive']['paxGlobalComment'] = 'f' * 40
        self.refused(record, 'does not carry the pinned commit')

    def test_tag_resolving_to_another_commit(self):
        record = valid_record()
        record['source']['tagRef']['objectSha'] = 'f' * 40
        self.refused(record, 'Tag does not name the pinned commit')

    def test_tampered_commit_archive_pin(self):
        record = valid_record()
        record['source']['commitArchive']['sha256'] = 'f' * 64
        self.refused(record, 'Pinned commit archive differs')

    def test_differing_source_archives_reported_as_verified(self):
        record = valid_record()
        record['source']['archiveEquality'].update(differing=['src/synthetic.cs'], differences=1)
        self.refused(record, 'sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit state differs')

    def test_differing_source_archives_reported_as_open_is_accepted(self):
        record = valid_record()
        record['source']['archiveEquality'].update(differing=['src/synthetic.cs'], differences=1)
        record['requirements']['sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit'] = {'state': 'not-verified', 'reason': 'synthetic'}
        record['unresolvedInputs'].append({'id': 'source-archive-equality', 'reason': 'synthetic'})
        self.assertFalse(m.check_record(record)['a05Closed'])

    def test_difference_count_below_the_listed_differences(self):
        record = valid_record()
        record['source']['archiveEquality'].update(differing=['src/a.cs', 'src/b.cs'], differences=1)
        record['requirements']['sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit'] = {'state': 'not-verified', 'reason': 'synthetic'}
        self.refused(record, 'difference count is smaller')

    def test_differing_entry_summaries_reported_as_verified(self):
        record = valid_record()
        record['source']['commitArchive']['summary'] = dict(SUMMARY, manifestSha256='4' * 64)
        self.refused(record, 'sourceReleaseSignedWithPinnedKeyAndEqualToPinnedCommit state differs')

    def test_recipe_argv_digest_not_matching_the_argv(self):
        record = valid_record()
        record['source']['recipe']['buildArgv'] = ['./build.sh', '--other']
        self.refused(record, 'Recipe reference is inconsistent')

    def test_recipe_member_missing_reported_as_verified(self):
        record = valid_record()
        record['source']['recipe']['members'] = record['source']['recipe']['members'][:1]
        self.refused(record, 'buildRecipeReference state differs')

    def test_recipe_claimed_executed(self):
        record = valid_record()
        record['source']['recipe']['executed'] = True
        self.refused(record, 'Recipe reference is inconsistent')

    def test_tampered_selected_archive_pin(self):
        record = valid_record()
        record['binary']['archives'][0]['sha256'] = 'f' * 64
        self.refused(record, 'archive differs from its pin')

    def test_tampered_amd64_archive_sha512(self):
        record = valid_record()
        row = [row for row in record['binary']['archives'] if row['rid'] == 'linux-musl-x64'][0]
        row['sha512'] = 'f' * 128
        self.refused(record, 'linux-musl-x64 archive differs from its pin')

    def test_archive_dropped_from_the_selection(self):
        record = valid_record()
        record['binary']['archives'] = record['binary']['archives'][:1]
        self.refused(record, 'SDK archive set differs')

    def test_badsig_recorded_with_exit_zero(self):
        record = valid_record()
        record['binary']['metadata'][0]['gpgv']['exitCode'] = 0
        self.refused(record, 'cannot have gpgv exit 0')

    def test_result_differing_from_its_gpgv_outcome(self):
        record = valid_record()
        record['binary']['metadata'][0]['result'] = 'VALIDSIG'
        self.refused(record, 'result differs from its gpgv outcome')

    def test_missing_signature_with_a_gpgv_outcome(self):
        record = valid_record()
        row = record['binary']['metadata'][2]
        row['gpgv'] = badsig()
        self.refused(record, 'missing signature cannot have a gpgv outcome')

    def test_signature_outcome_without_a_downloaded_signature(self):
        record = valid_record()
        record['binary']['metadata'][0]['signature']['httpStatus'] = 404
        self.refused(record, 'needs a downloaded signature')

    def test_signature_date_comparison_flipped(self):
        record = valid_record()
        record['binary']['metadata'][0]['signature']['signaturePredatesRelease'] = False
        self.refused(record, 'signature date comparison is inconsistent')

    def test_a05_closed_while_gaps_are_open(self):
        record = valid_record()
        record['a05Closed'] = record['classificationAttained'] = True
        self.refused(record, 'a05Closed must be true only')

    def test_classification_attained_without_closure(self):
        record = valid_record()
        record['classificationAttained'] = True
        self.refused(record, 'attained only when A05 closes')

    def test_closed_record_with_one_unresolved_input_left(self):
        record = resolve(valid_record())
        record['a05Closed'] = record['classificationAttained'] = True
        self.refused(record, 'a05Closed must be true only')

    def test_open_a02_without_its_unresolved_input(self):
        record = resolve(valid_record())
        record['unresolvedInputs'] = []
        self.refused(record, 'Open A02 dependency is not an unresolved input')

    def test_published_archive_signature_not_evaluated(self):
        record = valid_record()
        record['binary']['archives'][0]['signatureProbes'][0]['httpStatus'] = 200
        self.refused(record, 'published signature this verifier does not evaluate')

    def test_signature_probe_of_another_url(self):
        record = valid_record()
        record['binary']['archives'][1]['signatureProbes'] = record['binary']['archives'][1]['signatureProbes'][:1]
        self.refused(record, 'signature probes differ')

    def test_source_signature_time_differing_from_gpgv(self):
        record = valid_record()
        record['source']['signature']['gpgv']['createdAt'] = '2026-08-25T05:09:02Z'
        self.refused(record, 'disagree on the signature time')

    def test_metadata_signature_time_differing_from_gpgv(self):
        record = claim_binary(sign_metadata(valid_record()))
        record['binary']['metadata'][1]['gpgv']['createdAt'] = '2026-03-25T10:35:03Z'
        self.refused(record, 'releases.json: gpgv and the signature packet disagree')

    def test_image_config_changed(self):
        record = valid_record()
        record['components']['images']['variants'][1]['config'] = 'sha256:' + 'f' * 64
        self.refused(record, 'variant differs from its pin')

    def test_image_layer_chain_removed(self):
        record = valid_record()
        record['components']['images']['variants'][0]['layers'] = []
        self.refused(record, 'layer chain differs from its pin')

    def test_image_file_moved_to_absent_reported_as_verified(self):
        record = valid_record()
        record['components']['images']['variants'][0].update(identical=FILES - 1, absentFromImage=1)
        self.refused(record, 'consumedSdkMembersMatchSelectedArchives state differs')

    def test_image_comparison_not_covering_the_archive(self):
        record = valid_record()
        record['components']['images']['variants'][0].update(identical=FILES - 1, archiveMembersCompared=FILES - 1)
        self.refused(record, 'does not cover every archive member')

    def test_nested_notice_rows_dropped(self):
        record = valid_record()
        record['notices']['archives'][1]['members'] = record['notices']['archives'][1]['members'][:2]
        self.refused(record, 'archive notice inventory differs')

    def test_unread_notice_requires_an_unresolved_input(self):
        record = valid_record()
        archive = record['notices']['archives'][0]
        archive['members'][2] = {'member': archive['members'][2]['member'], 'bytes': 1115, 'sha256': 'd' * 64, 'relation': 'unread'}
        self.refused(record, 'Unreconciled notice is not an unresolved input')

    def test_recipe_member_identity_removed_reported_as_verified(self):
        record = valid_record()
        for row in record['source']['recipe']['members']:
            row.pop('sha256')
        self.refused(record, 'buildRecipeReference state differs')

    def test_source_build_claimed(self):
        record = valid_record()
        record['sourceBuildClaimed'] = True
        self.refused(record, 'cannot claim a source build')

    def test_reproduction_claimed(self):
        record = valid_record()
        record['reproductionClaimed'] = True
        self.refused(record, 'cannot claim reproductionClaimed')

    def test_gate_a_completion_claimed(self):
        record = valid_record()
        record['gateAComplete'] = True
        self.refused(record, 'cannot complete Gate A')

    def test_publisher_attestation_entries_added(self):
        record = valid_record()
        record['publisherAttestations'] = [{'kind': 'sbom'}]
        self.refused(record, 'Unexpected publisher attestation entries')

    def test_operator_execution_running_dotnet(self):
        record = valid_record()
        record['operatorExecution']['programsRun'] = ['gpgv', 'openssl', 'dotnet']
        self.refused(record, 'claims more than gpgv and openssl')

    def test_operator_execution_described_as_sandboxed(self):
        record = valid_record()
        record['operatorExecution']['describedAsSandboxed'] = True
        self.refused(record, 'claims more than gpgv and openssl')

    def test_notices_reported_reconciled_with_a_section_unmatched(self):
        record = valid_record()
        record['requirements']['completeNoticesReconciledWithSource'] = {'state': 'verified'}
        self.refused(record, 'completeNoticesReconciledWithSource state differs')

    def test_unreconciled_notice_dropped_from_unresolved(self):
        record = valid_record()
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if not row['id'].startswith('notice:linux-musl-x64')]
        self.refused(record, 'Unreconciled notice is not an unresolved input')

    def test_archive_without_its_third_party_notices(self):
        record = valid_record()
        record['notices']['archives'][0]['members'] = [row for row in record['notices']['archives'][0]['members'] if row['member'] != 'ThirdPartyNotices.txt']
        self.refused(record, 'archive notice inventory differs')

    def test_reconciled_notice_without_a_source_member(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['sourceMembers'] = []
        self.refused(record, 'Reconciled notice without a source member')

    def test_section_counts_inconsistent(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['matchedBy']['body-contained'] = 2
        self.refused(record, 'Notice section counts are inconsistent')

    def test_line_ending_normalised_notice_counts_as_reconciled(self):
        record = valid_record()
        for archive in record['notices']['archives']:
            archive['members'][1] = dict(tpn_identical_row(), relation='text-identical-after-line-ending-normalisation', normalisedSha256='b' * 64)
        record['unresolvedInputs'] = [row for row in record['unresolvedInputs'] if not row['id'].startswith('notice:')]
        record['requirements']['completeNoticesReconciledWithSource'] = {'state': 'verified', 'route': m.NOTICES_ROUTE}
        self.assertFalse(m.check_record(record)['a05Closed'])

    def test_source_root_notices_missing(self):
        record = valid_record()
        record['notices']['sourceRootNotices'] = record['notices']['sourceRootNotices'][:1]
        self.refused(record, 'root notices are missing')

    def test_pin_set_count_changed(self):
        record = valid_record()
        record['components']['pinSets'][0].update(pins=1218, matched=1218)
        self.refused(record, 'pin count or source differs')

    def test_pin_set_missing_from_the_record(self):
        record = valid_record()
        record['components']['pinSets'] = record['components']['pinSets'][1:]
        self.refused(record, 'Pin set list differs')

    def test_unmatched_pins_reported_as_verified(self):
        record = valid_record()
        row = record['components']['pinSets'][0]
        row.update(matched=row['pins'] - 1, differing=['sdk/10.0.401/synthetic.dll'])
        self.refused(record, 'consumedSdkMembersMatchSelectedArchives state differs')

    def test_pin_outcome_counts_inconsistent(self):
        record = valid_record()
        record['components']['pinSets'][0]['matched'] = 1
        self.refused(record, 'pin outcome counts are inconsistent')

    def test_image_variant_with_another_manifest(self):
        record = valid_record()
        record['components']['images']['variants'][0]['manifest'] = 'sha256:' + 'f' * 64
        self.refused(record, 'variant differs from its pin')

    def test_image_files_differing_reported_as_verified(self):
        record = valid_record()
        variant = record['components']['images']['variants'][0]
        variant.update(identical=FILES - 1, differing=['sdk/10.0.401/dotnet.dll'])
        self.refused(record, 'consumedSdkMembersMatchSelectedArchives state differs')

    def test_image_only_files_reported_as_verified(self):
        record = valid_record()
        record['components']['images']['variants'][1]['imageOnly'] = ['sdk/10.0.401/extra.dll']
        self.refused(record, 'consumedSdkMembersMatchSelectedArchives state differs')

    def test_image_comparison_that_matched_nothing(self):
        record = valid_record()
        record['components']['images']['variants'][0].update(identical=0, absentFromImage=FILES)
        self.refused(record, 'matched nothing')

    def test_unknown_profile(self):
        record = valid_record()
        record['profile'] = 'dotnet-sdk-10.0.402-publisher-attestation-v1'
        self.refused(record, 'Unknown record schema or profile')

    def test_source_built_classification(self):
        record = valid_record()
        record['classification'] = 'source-built'
        self.refused(record, 'classification is not publisher-attested')

    def test_signing_key_id_of_another_key(self):
        record = valid_record()
        record['releaseKey']['signingKeyId'] = OTHER_FPR[-16:]
        self.refused(record, 'Signing key id is not the pinned key')

    def test_source_signature_issued_by_another_key_id(self):
        record = valid_record()
        record['source']['signature']['facts']['issuerKeyId'] = OTHER_FPR[-16:]
        self.refused(record, 'Signature issuer is not the pinned key')

    def test_validsig_recorded_with_nonzero_exit(self):
        record = valid_record()
        record['source']['signature']['gpgv']['exitCode'] = 1
        self.refused(record, 'a valid signature needs gpgv exit 0')

    def test_unknown_gpgv_result(self):
        record = valid_record()
        record['binary']['metadata'][0]['gpgv']['result'] = 'GOODSIG'
        self.refused(record, 'unknown gpgv result')

    def test_another_tag(self):
        record = valid_record()
        record['source']['tag'] = 'v10.0.402'
        self.refused(record, 'Source release identity differs')

    def test_another_release_date(self):
        record = valid_record()
        record['source']['githubRelease']['publishedAt'] = '2026-03-24T00:00:00Z'
        self.refused(record, 'Release date differs')

    def test_another_tag_archive_url(self):
        record = valid_record()
        record['source']['tagArchive']['url'] = 'https://example.invalid/dotnet-10.0.401.tar.gz'
        self.refused(record, 'Source archive or signature URL differs')

    def test_commit_archive_carrying_another_commit(self):
        record = valid_record()
        record['source']['commitArchive']['paxGlobalComment'] = 'f' * 40
        self.refused(record, 'Commit archive does not carry the pinned commit')

    def test_archive_role_changed(self):
        record = valid_record()
        record['binary']['archives'][0]['role'] = 'comparison-only'
        self.refused(record, 'archive URL or role differs')

    def test_signature_probe_without_an_outcome(self):
        record = valid_record()
        record['binary']['archives'][0]['signatureProbes'][0]['httpStatus'] = 503
        self.refused(record, 'signature probe has no outcome')

    def test_metadata_file_dropped(self):
        record = valid_record()
        record['binary']['metadata'] = record['binary']['metadata'][1:]
        self.refused(record, 'Release metadata set differs')

    def test_metadata_signature_from_another_url(self):
        record = valid_record()
        record['binary']['metadata'][1]['signature']['url'] = 'https://example.invalid/releases.json.sig'
        self.refused(record, 'releases.json URL differs')

    def test_variant_without_a_result(self):
        record = valid_record()
        record['binary']['metadata'][0]['variantsTried'][0]['result'] = 'skipped'
        self.refused(record, 'variant without a gpgv result')

    def test_publisher_signature_flag_not_boolean(self):
        record = valid_record()
        record['binary']['publisherSignatureVerified'] = 'no'
        self.refused(record, 'publisherSignatureVerified must be a boolean')

    def test_pins_matched_against_another_archive(self):
        record = valid_record()
        record['components']['archive'] = 'linux-arm64'
        self.refused(record, 'Pins are matched against another archive')

    def test_image_consumer_list_changed(self):
        record = valid_record()
        record['components']['images']['dockerfiles'] = record['components']['images']['dockerfiles'][1:]
        self.refused(record, 'Image index or consumer list differs')

    def test_image_variant_dropped(self):
        record = valid_record()
        record['components']['images']['variants'] = record['components']['images']['variants'][1:]
        self.refused(record, 'Image variant set differs')

    def test_image_comparison_counts_inconsistent(self):
        record = valid_record()
        record['components']['images']['variants'][0]['archiveMembersCompared'] = FILES + 1
        self.refused(record, 'comparison counts are inconsistent')

    def test_notice_archive_dropped(self):
        record = valid_record()
        record['notices']['archives'] = record['notices']['archives'][1:]
        self.refused(record, 'Notice archives differ')

    def test_unknown_notice_relation(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['relation'] = 'similar'
        self.refused(record, 'Unknown notice relation')

    def test_unresolved_input_without_a_reason(self):
        record = valid_record()
        record['unresolvedInputs'][-1]['reason'] = ''
        self.refused(record, 'Unresolved input without id and reason')

    def test_requirement_added(self):
        record = valid_record()
        record['requirements']['sbomVerified'] = {'state': 'verified'}
        self.refused(record, 'Requirement set differs')

    def test_closure_flag_not_boolean(self):
        record = valid_record()
        record['a05Closed'] = 'false'
        self.refused(record, 'a05Closed must be a boolean')

    def test_tag_archive_identity_removed(self):
        record = valid_record()
        del record['source']['tagArchive']['sha256']
        self.refused(record, 'Signed tag archive identity differs from its pin')

    def test_signature_asset_missing_from_the_release(self):
        record = valid_record()
        record['source']['githubRelease']['assets'] = []
        self.refused(record, 'Signature differs from its release asset')

    def test_signature_asset_of_another_size(self):
        record = valid_record()
        record['source']['githubRelease']['assets'][0]['bytes'] = 828
        self.refused(record, 'Signature differs from its release asset')

    def test_archive_inventory_changed(self):
        record = valid_record()
        record['binary']['archives'][1]['summary']['byType']['file'] = 1
        self.refused(record, 'archive inventory differs from its pin')

    def test_listing_outcome_for_an_unsupported_format(self):
        record = valid_record()
        record['binary']['archives'][0]['listedSha512Matches']['releases-index.json'] = True
        self.refused(record, 'listing outcomes differ from the supported formats')

    def test_binary_claimed_verified_by_a_signed_index_that_lists_no_archive(self):
        record = valid_record()
        row = record['binary']['metadata'][0]
        row.update(gpgv=validsig(created='2026-11-10T16:31:06Z'), result='VALIDSIG')
        row['signature']['facts']['createdAt'] = '2026-11-10T16:31:06Z'
        row['signature']['signaturePredatesRelease'] = False
        for archive in record['binary']['archives']:
            archive['listedSha512Matches']['releases-index.json'] = True
        self.refused(claim_binary(record), 'listing outcomes differ from the supported formats')

    def test_verifying_re_encoded_metadata_copy(self):
        record = valid_record()
        record['binary']['metadata'][1]['variantsTried'][0]['result'] = 'VALIDSIG'
        self.refused(record, 're-encoded copy verifies')

    def test_duplicate_pin_set_row(self):
        record = valid_record()
        row = copy.deepcopy(record['components']['pinSets'][0])
        record['components']['pinSets'].insert(0, dict(row, matched=row['pins'] - 1, differing=['sdk/x.dll']))
        self.refused(record, 'Pin set list differs')

    def test_duplicate_metadata_row(self):
        record = valid_record()
        record['binary']['metadata'].append(copy.deepcopy(record['binary']['metadata'][1]))
        self.refused(record, 'Release metadata set differs')

    def test_duplicate_image_variant(self):
        record = valid_record()
        record['components']['images']['variants'].append(copy.deepcopy(record['components']['images']['variants'][0]))
        self.refused(record, 'Image variant set differs')

    def test_failed_pin_set_without_its_unresolved_input(self):
        record = valid_record()
        row = record['components']['pinSets'][0]
        row.update(matched=row['pins'] - 1, differing=['sdk/10.0.401/synthetic.dll'])
        record['requirements']['consumedSdkMembersMatchSelectedArchives'] = {'state': 'not-verified', 'reason': 'synthetic'}
        self.refused(record, 'Unresolved inputs differ from the failed checks')

    def test_failed_pin_set_with_its_unresolved_input_is_accepted(self):
        record = valid_record()
        row = record['components']['pinSets'][0]
        row.update(matched=row['pins'] - 1, differing=['sdk/10.0.401/synthetic.dll'])
        record['requirements']['consumedSdkMembersMatchSelectedArchives'] = {'state': 'not-verified', 'reason': 'synthetic'}
        record['unresolvedInputs'].append({'id': 'pins:' + row['name'], 'reason': 'synthetic'})
        self.assertFalse(m.check_record(record)['a05Closed'])

    def test_unresolved_input_listed_twice(self):
        record = valid_record()
        record['unresolvedInputs'].append({'id': 'a02', 'reason': 'synthetic'})
        self.refused(record, 'Unresolved inputs differ from the failed checks')

    def test_unresolved_input_without_a_failed_check(self):
        record = valid_record()
        record['unresolvedInputs'].append({'id': 'image:amd64', 'reason': 'synthetic'})
        self.refused(record, 'Unresolved inputs differ from the failed checks')

    def test_blocked_reason_not_matching_the_observations(self):
        record = valid_record()
        row = record['binary']['metadata'][1]
        for key in ('gpgv', 'variantsTried'):
            row.pop(key)
        row.update(result='missing', signature={'url': row['signature']['url'], 'httpStatus': 404})
        self.refused(record, 'Blocked reason differs from the observed signature outcomes')

    def test_blocked_reason_text_changed(self):
        record = valid_record()
        record['binary']['reason'] = 'Signatures are fine.'
        self.refused(record, 'Blocked reason differs from the observed signature outcomes')

    def test_openpgp_reason_text_changed(self):
        record = cms_verify(valid_record())
        record['binary']['openpgp']['reason'] = 'Signatures are fine.'
        self.refused(record, 'Blocked reason differs from the observed signature outcomes')

    def test_requirement_without_a_reason(self):
        record = valid_record()
        record['requirements']['a02DependencyClosed'] = {'state': 'not-verified'}
        self.refused(record, 'lacks a state or reason')


# ------------------------------------------------------------- functions

def subpacket(kind, value):
    return bytes([len(value) + 1, kind]) + value


def signature_packet(created, key_id, hashed_extra=b'', unhashed_extra=b''):
    hashed = subpacket(2, struct.pack('>I', created)) + hashed_extra
    unhashed = subpacket(16, bytes.fromhex(key_id)) + unhashed_extra
    body = bytes([4, 0, 1, 8]) + struct.pack('>H', len(hashed)) + hashed + struct.pack('>H', len(unhashed)) + unhashed + b'\x12\x34' + b'\x00\x08\xff'
    return bytes([0xC0 | 2, len(body)]) + body


def armor(raw, kind='SIGNATURE', checksum=None):
    text = base64.b64encode(raw).decode('ascii')
    crc = base64.b64encode((m.crc24(raw) if checksum is None else checksum).to_bytes(3, 'big')).decode('ascii')
    return '-----BEGIN PGP %s-----\n\n%s\n=%s\n-----END PGP %s-----\n' % (kind, text, crc, kind)


def key_packet(seed):
    body = bytes([4]) + struct.pack('>I', 1695168000) + bytes([1]) + b'\x00\x08' + bytes([seed & 0xFF])
    return bytes([0x80 | (6 << 2) | 0, len(body)]) + body, hashlib.sha1(b'\x99' + struct.pack('>H', len(body)) + body).hexdigest().upper()


class OpenPgpControls(unittest.TestCase):
    def test_gpgv_validsig_with_exit_zero(self):
        status = '[GNUPG:] NEWSIG\n[GNUPG:] VALIDSIG %s 2026-08-24 1787548142 0 4 0 1 8 00 %s\n' % (FPR, FPR)
        self.assertEqual(m.parse_gpgv_status(status, 0), validsig())

    def test_gpgv_badsig_with_exit_one(self):
        self.assertEqual(m.parse_gpgv_status('[GNUPG:] BADSIG %s synthetic\n' % FPR[-16:], 1)['result'], 'BADSIG')

    def test_gpgv_validsig_with_nonzero_exit_is_refused(self):
        status = '[GNUPG:] VALIDSIG %s 2026-08-24 1787548142 0 4 0 1 8 00 %s\n' % (FPR, FPR)
        with self.assertRaisesRegex(m.Refused, 'neither'):
            m.parse_gpgv_status(status, 2)

    def test_gpgv_badsig_with_exit_zero_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'neither'):
            m.parse_gpgv_status('[GNUPG:] BADSIG %s synthetic\n' % FPR[-16:], 0)

    def test_gpgv_two_validsig_lines_are_refused(self):
        line = '[GNUPG:] VALIDSIG %s 2026-08-24 1787548142 0 4 0 1 8 00 %s\n' % (FPR, FPR)
        with self.assertRaisesRegex(m.Refused, 'neither'):
            m.parse_gpgv_status(line + line, 0)

    def test_signature_facts_from_binary_and_armored_packets(self):
        raw = signature_packet(1787548142, '4E8F1A2B3C4D5E6F')
        facts = m.signature_facts(raw)
        self.assertEqual((facts['createdAt'], facts['issuerKeyId'], facts['armored']), ('2026-08-24T05:09:02Z', '4E8F1A2B3C4D5E6F', False))
        self.assertEqual(m.signature_facts(armor(raw).encode('ascii'))['armored'], True)

    def test_armor_with_a_wrong_checksum_is_refused(self):
        raw = signature_packet(1787548142, '4E8F1A2B3C4D5E6F')
        with self.assertRaisesRegex(m.Refused, 'Armor checksum differs'):
            m.signature_facts(armor(raw, checksum=m.crc24(raw) ^ 1).encode('ascii'))

    def test_signature_without_issuer_is_refused(self):
        hashed = subpacket(2, struct.pack('>I', 1787548142))
        body = bytes([4, 0, 1, 8]) + struct.pack('>H', len(hashed)) + hashed + b'\x00\x00' + b'\x12\x34'
        with self.assertRaisesRegex(m.Refused, 'creation time or issuer'):
            m.signature_facts(bytes([0xC0 | 2, len(body)]) + body)

    def test_truncated_packet_is_refused(self):
        raw = signature_packet(1787548142, '4E8F1A2B3C4D5E6F')
        with self.assertRaisesRegex(m.Refused, 'Truncated OpenPGP packet'):
            m.signature_facts(raw[:-3])

    def test_version_3_signature_is_refused(self):
        raw = bytearray(signature_packet(1787548142, '4E8F1A2B3C4D5E6F'))
        raw[2] = 3
        with self.assertRaisesRegex(m.Refused, 'Only version 4 signatures'):
            m.signature_facts(bytes(raw))

    def test_two_signature_packets_are_refused(self):
        raw = signature_packet(1787548142, '4E8F1A2B3C4D5E6F')
        with self.assertRaisesRegex(m.Refused, 'exactly one signature packet'):
            m.signature_facts(raw + raw)

    def test_creation_time_outside_the_hashed_area_is_refused(self):
        raw = signature_packet(1774434903, '4E8F1A2B3C4D5E6F', unhashed_extra=subpacket(2, struct.pack('>I', 1787548142)))
        with self.assertRaisesRegex(m.Refused, 'outside the hashed area'):
            m.signature_facts(raw)

    def test_two_hashed_creation_times_are_refused(self):
        raw = signature_packet(1774434903, '4E8F1A2B3C4D5E6F', hashed_extra=subpacket(2, struct.pack('>I', 1787548142)))
        with self.assertRaisesRegex(m.Refused, 'more than one creation time'):
            m.signature_facts(raw)

    def test_two_issuers_are_refused(self):
        raw = signature_packet(1774434903, '4E8F1A2B3C4D5E6F', unhashed_extra=subpacket(16, bytes.fromhex('0123456789ABCDEF')))
        with self.assertRaisesRegex(m.Refused, 'names two issuers'):
            m.signature_facts(raw)

    def test_unarmored_text_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'Not an armored OpenPGP block'):
            m.dearmor('-----BEGIN SYNTHETIC-----\n')

    def test_key_fingerprint_is_computed_from_the_packet(self):
        packet, fingerprint = key_packet(137)
        uid = b'synthetic@example.invalid'
        keys = m.openpgp_keys(packet + bytes([0x80 | (13 << 2), len(uid)]) + uid)
        self.assertEqual((keys[0]['primaryFingerprint'], keys[0]['userIds']), (fingerprint, ['synthetic@example.invalid']))


class ArchiveControls(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix='checktrail-attestation-')
        self.addCleanup(shutil.rmtree, self.directory)

    def entries(self, name, data, prefix=None, keep=None):
        return m.tar_entries(write(self.directory, name, data), prefix=prefix, keep=keep)

    def test_git_archives_with_equal_trees_compare_equal(self):
        tree = {'': 'dir', 'build.sh': b'#!/bin/sh\necho synthetic\n', 'src': 'dir', 'src/link': ('symlink', '../build.sh')}
        pax_a, left, kept = self.entries('a.tar.gz', tar_gz(tree, 'dotnet-10.0.401/', {'comment': m.COMMIT}), 'dotnet-10.0.401/', lambda name: name == 'build.sh')
        pax_b, right, _ = self.entries('b.tar.gz', tar_gz(tree, 'dotnet-%s/' % m.COMMIT, {'comment': m.COMMIT}), 'dotnet-%s/' % m.COMMIT)
        self.assertEqual((pax_a['comment'], pax_b['comment']), (m.COMMIT, m.COMMIT))
        self.assertEqual(m.compare_entries(left, right), {'onlyInFirst': [], 'onlyInSecond': [], 'differing': []})
        self.assertEqual(m.entry_summary(left), m.entry_summary(right))
        self.assertEqual(kept, {'build.sh': tree['build.sh']})

    def test_one_changed_byte_is_a_difference(self):
        _, left, _ = self.entries('a.tar.gz', tar_gz({'build.sh': b'echo 137\n'}, 'p/'), 'p/')
        _, right, _ = self.entries('b.tar.gz', tar_gz({'build.sh': b'echo 138\n'}, 'q/'), 'q/')
        self.assertEqual(m.compare_entries(left, right)['differing'], ['build.sh'])
        self.assertNotEqual(m.entry_summary(left)['manifestSha256'], m.entry_summary(right)['manifestSha256'])

    def test_entry_outside_the_archive_prefix_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'outside its prefix'):
            self.entries('a.tar.gz', tar_gz({'dotnet-10.0.401/a': b'1', 'other/b': b'2'}), 'dotnet-10.0.401/')

    def test_duplicate_entry_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            for body in (b'first', b'second'):
                info = tarfile.TarInfo('./LICENSE.txt')
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
        with self.assertRaisesRegex(m.Refused, 'listed twice'):
            self.entries('a.tar.gz', buffer.getvalue())

    def test_device_entry_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            info = tarfile.TarInfo('./dev/synthetic')
            info.type = tarfile.FIFOTYPE
            archive.addfile(info)
        with self.assertRaisesRegex(m.Refused, 'Unexpected archive entry type'):
            self.entries('a.tar.gz', buffer.getvalue())

    def test_sdk_archive_paths_lose_their_leading_dot(self):
        _, entries, kept = self.entries('sdk.tar.gz', tar_gz({'./LICENSE.txt': b'MIT 137\n', './sdk/10.0.401/x.dll': b'x'}), keep=m.is_notice_name)
        self.assertEqual(sorted(entries), ['LICENSE.txt', 'sdk/10.0.401/x.dll'])
        self.assertEqual(list(kept), ['LICENSE.txt'])

    def test_notice_names(self):
        for name in ('LICENSE.TXT', 'src/x/License.txt', 'THIRD-PARTY-NOTICES.txt', 'ThirdPartyNotices.txt', 'COPYING', 'NOTICE.md', 'PATENTS.TXT'):
            self.assertTrue(m.is_notice_name(name), name)
        for name in ('src/LicenseHeader.cs', 'licensing.md', 'docs/notices-howto.md', 'LICENSES/'):
            self.assertFalse(m.is_notice_name(name.rstrip('/')), name)


class NoticeControls(unittest.TestCase):
    SOURCE = {'LICENSE.TXT': b'The MIT License (MIT)\n\nCopyright (c) Synthetic 137\n',
              'THIRD-PARTY-NOTICES.txt': (b'Intro\n\nLicense notice for Alpha\n-------------------\n\nAlpha text 137\n\n'
                                          b'License notice for Beta\n----------------------------\n\nBeta line one\nBeta line two\n')}

    def test_byte_identical_notice(self):
        row = m.reconcile_notice('LICENSE.txt', self.SOURCE['LICENSE.TXT'], self.SOURCE)
        self.assertEqual((row['relation'], row['sourceMembers']), ('byte-identical', ['LICENSE.TXT']))
        self.assertTrue(m.notice_reconciled(row))

    def test_crlf_copy_is_text_identical(self):
        row = m.reconcile_notice('LICENSE.TXT', self.SOURCE['LICENSE.TXT'].replace(b'\n', b'\r\n'), self.SOURCE)
        self.assertEqual(row['relation'], 'text-identical-after-line-ending-normalisation')
        self.assertTrue(m.notice_reconciled(row))

    def test_sections_identical_or_contained_are_reconciled(self):
        archive = (b'License notice for Alpha\n-------------------\n\nAlpha text 137\n\n'
                   b'License notice for Beta\n-----\n\nBeta line one\nBeta   line two\n')
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, self.SOURCE)
        self.assertEqual((row['sections'], row['matchedBy'], row['unmatchedSections']), (2, {'identical-section': 1, 'body-contained': 1}, []))
        self.assertTrue(m.notice_reconciled(row))

    def test_a_changed_word_leaves_a_section_unmatched(self):
        archive = b'License notice for Beta\n-----\n\nBeta line one\nBeta line 2\n'
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, self.SOURCE)
        self.assertEqual(row['unmatchedSections'], ['License notice for Beta'])
        self.assertFalse(m.notice_reconciled(row))

    def test_a_title_only_section_is_not_matched_by_its_empty_body(self):
        # An empty notice file in the source would otherwise contain every empty body.
        source = dict(self.SOURCE, **{'src/empty/LICENSE': b'\n'})
        archive = b'Intro\n\nLicense notice for Gamma\n-----\n\nLicense notice for Alpha\n-------------------\n\nAlpha text 137\n'
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, source)
        self.assertEqual(row['unmatchedSections'], ['License notice for Gamma'])
        self.assertFalse(m.notice_reconciled(row))

    def test_preamble_text_missing_from_the_source_is_unmatched(self):
        archive = b'Extra copyright paragraph 137 for the bundle\n\nLicense notice for Alpha\n-------------------\n\nAlpha text 137\n'
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, self.SOURCE)
        self.assertEqual(row['unmatchedSections'], ['(preamble)'])
        self.assertFalse(m.notice_reconciled(row))

    def test_preamble_present_in_the_source_is_matched(self):
        archive = b'Intro\n\nLicense notice for Alpha\n-------------------\n\nAlpha text 137\n'
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, self.SOURCE)
        self.assertEqual((row['sections'], row['unmatchedSections']), (2, []))

    def test_a_title_only_section_is_not_matched_by_an_identical_title_only_section(self):
        source = dict(self.SOURCE, **{'src/x/THIRD-PARTY-NOTICES.TXT': (b'Intro 2\n\nLicense notice for Gamma\n-----\n\n'
                                                                        b'License notice for Delta\n-----\n\nDelta 137\n')})
        archive = b'Intro\n\nLicense notice for Gamma\n-----\n\nLicense notice for Alpha\n-------------------\n\nAlpha text 137\n'
        row = m.reconcile_notice('ThirdPartyNotices.txt', archive, source)
        self.assertEqual(row['unmatchedSections'], ['License notice for Gamma'])

    def test_unrelated_text_is_unmatched(self):
        row = m.reconcile_notice('NOTICE', b'Something else entirely\n', self.SOURCE)
        self.assertEqual(row['relation'], 'unmatched')
        self.assertFalse(m.notice_reconciled(row))



def shared(record):
    return record['sharedSource']


def tpn_rows(record):
    return [row for archive in record['notices']['archives'] for row in archive['members'] if row['member'] == 'ThirdPartyNotices.txt']


class SharedSourceRecordControls(unittest.TestCase):
    """check_record over the shared-component source release, notice origins and retained section rows."""

    def refused(self, record, pattern):
        with self.assertRaisesRegex(m.Refused, pattern):
            m.check_record(record)

    def test_archive_comparison_dropping_a_field(self):
        record = valid_record()
        record['source']['archiveEquality']['compared'] = [field for field in m.ARCHIVE_COMPARED_FIELDS if field != 'mode']
        self.refused(record, 'Archive comparison covers other fields')

    def test_archive_comparison_with_an_extra_field(self):
        record = valid_record()
        record['source']['archiveEquality']['compared'] = list(m.ARCHIVE_COMPARED_FIELDS) + ['mtime']
        self.refused(record, 'Archive comparison covers other fields')

    def test_shared_source_missing(self):
        record = valid_record()
        del record['sharedSource']
        self.refused(record, 'Shared-component source release is missing')

    def test_shared_source_of_another_tag(self):
        record = valid_record()
        shared(record)['tag'] = 'v10.0.113'
        self.refused(record, 'Shared-component source release identity differs')

    def test_shared_tag_ref_naming_another_commit(self):
        record = valid_record()
        shared(record)['tagRef']['objectSha'] = 'f' * 40
        self.refused(record, 'Shared-component tag does not name the pinned commit')

    def test_shared_release_date_changed(self):
        record = valid_record()
        shared(record)['githubRelease']['publishedAt'] = '2026-09-09T13:06:11Z'
        self.refused(record, 'Shared-component release date differs')

    def test_shared_archive_of_other_bytes(self):
        record = valid_record()
        shared(record)['tagArchive']['sha256'] = 'f' * 64
        self.refused(record, 'Shared-component tag archive identity differs')

    def test_shared_archive_carrying_another_commit(self):
        record = valid_record()
        shared(record)['tagArchive']['paxGlobalComment'] = m.COMMIT
        self.refused(record, 'Shared-component tag archive does not carry the pinned commit')

    def test_shared_signature_not_the_release_asset(self):
        record = valid_record()
        shared(record)['githubRelease']['assets'][0]['digest'] = 'sha256:' + 'f' * 64
        self.refused(record, 'Shared-component signature differs from its release asset')

    def test_shared_signature_badsig(self):
        record = valid_record()
        shared(record)['signature']['gpgv'] = badsig()
        self.refused(record, 'Shared-component tag archive signature is not a valid signature by the pinned key')

    def test_shared_signature_by_another_key(self):
        record = valid_record()
        shared(record)['signature']['gpgv'] = validsig(fingerprint=OTHER_FPR, created=SHARED_SIGNED_AT)
        self.refused(record, 'Shared-component tag archive signature is not a valid signature by the pinned key')

    def test_shared_signature_time_differing_from_the_packet(self):
        record = valid_record()
        shared(record)['signature']['facts']['createdAt'] = '2026-08-22T15:13:31Z'
        self.refused(record, 'disagree on the signature time')

    def test_shared_signature_issuer_of_another_key(self):
        record = valid_record()
        shared(record)['signature']['facts']['issuerKeyId'] = OTHER_FPR[-16:]
        self.refused(record, 'Shared-component signature issuer is not the pinned key')

    def test_shared_changed_archive_accepted(self):
        record = valid_record()
        shared(record)['signature']['mutationControl']['changed'] = validsig(created=SHARED_SIGNED_AT)
        self.refused(record, 'Changed shared-component tag archive was not refused')

    def test_shared_archive_not_verifying_again(self):
        record = valid_record()
        shared(record)['signature']['mutationControl']['restored'] = badsig()
        self.refused(record, 'Unchanged shared-component tag archive did not verify again')

    def test_binding_naming_another_commit(self):
        record = valid_record()
        shared(record)['binding']['dependencies'][1]['sha'] = 'f' * 40
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_without_a_dependency(self):
        record = valid_record()
        shared(record)['binding']['dependencies'].pop()
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_of_another_runtime_version(self):
        record = valid_record()
        shared(record)['binding']['dependencies'][0]['version'] = '10.0.11'
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_version_sharing_only_a_prefix(self):
        record = valid_record()
        shared(record)['binding']['dependencies'][0]['version'] = '10.0.120'
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_from_another_manifest_file(self):
        record = valid_record()
        shared(record)['binding']['sha256'] = 'f' * 64
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_with_another_servicing_suffix(self):
        record = valid_record()
        shared(record)['binding']['dependencies'][3]['version'] = '10.0.12-servicing.26422.137'
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_naming_another_uri(self):
        record = valid_record()
        shared(record)['binding']['dependencies'][0]['uri'] = 'https://example.invalid/dotnet-dotnet'
        self.refused(record, 'does not bind the shared-component commit')

    def test_binding_with_the_published_rows_is_accepted(self):
        record = valid_record()
        self.assertEqual([row['version'] for row in shared(record)['binding']['dependencies']], ['10.0.12'] * 3 + ['10.0.12-servicing.26422.108'])
        self.assertFalse(m.check_record(record)['a05Closed'])

    def test_notice_sources_without_the_shared_release(self):
        record = valid_record()
        record['notices']['sources'] = record['notices']['sources'][:1]
        self.refused(record, 'Notice source releases differ')

    def test_origin_naming_another_source_member(self):
        record = valid_record()
        record['notices']['origins'][0]['sourceMember'] = m.SHARED_TAG + ':src/runtime/THIRD-PARTY-NOTICES.TXT'
        self.refused(record, 'Notice origins differ from the pinned build steps')

    def test_origin_dropped(self):
        record = valid_record()
        record['notices']['origins'] = record['notices']['origins'][1:]
        self.refused(record, 'Notice origins differ from the pinned build steps')

    def test_origin_statement_found_in_an_unread_build_file(self):
        record = valid_record()
        del record['notices']['origins'][0]['producedBy']['sha256']
        self.refused(record, 'statement found in a build file that was not read')

    def test_origin_outcome_not_a_boolean(self):
        record = valid_record()
        record['notices']['origins'][1]['projectPresent'] = 'yes'
        self.refused(record, 'Notice origin outcome is not a boolean')

    def test_resolved_notices_with_their_origins_are_accepted(self):
        summary = m.check_record(resolve(valid_record()))
        self.assertEqual((summary['unresolved'], summary['a05Closed']), (1, False))

    def setUp(self):
        self.saved_pins = (dict(m.SOURCE_INVENTORY_SHA256), copy.deepcopy(m.INPUT_SECTIONS_SHA256))

    def tearDown(self):
        m.SOURCE_INVENTORY_SHA256.clear()
        m.SOURCE_INVENTORY_SHA256.update(self.saved_pins[0])
        m.INPUT_SECTIONS_SHA256 = self.saved_pins[1]

    def with_other_identical_file(self, record):
        record['notices']['sources'][0]['files']['THIRD-PARTY-NOTICES.txt'] = inventory_row(4099, 'b' * 64)
        pin_inventories(record['notices']['sources'])
        return record

    def test_notice_identical_to_another_source_file_than_its_origin(self):
        record = self.with_other_identical_file(resolve(valid_record()))
        for row in tpn_rows(record):
            row['sourceMembers'] = [m.TAG + ':THIRD-PARTY-NOTICES.txt']
            row['origin']['relation'] = 'different'
        self.refused(record, 'Unreconciled notice is not an unresolved input: ThirdPartyNotices.txt')

    def test_origin_claimed_identical_while_its_recorded_file_differs(self):
        record = resolve(valid_record())
        record['notices']['sources'][1]['files'][m.NOTICE_ORIGINS[0]['sourceMember']]['sha256'] = 'c' * 64
        pin_inventories(record['notices']['sources'])
        for row in tpn_rows(record):
            row['relation'] = 'text-identical-after-line-ending-normalisation'
            row['sourceMembers'] = [m.TAG + ':THIRD-PARTY-NOTICES.txt']
        record = self.with_other_identical_file(record)
        self.refused(record, 'Unreconciled notice is not an unresolved input: ThirdPartyNotices.txt')

    def test_origin_comparison_missing(self):
        record = resolve(valid_record())
        del tpn_rows(record)[0]['origin']
        self.refused(record, 'Notice origin comparison is missing: ThirdPartyNotices.txt')

    def test_project_outcome_dropped(self):
        record = resolve(valid_record())
        del record['notices']['origins'][1]['projectPresent']
        self.refused(record, 'Notice origin project outcome does not match its project')

    def test_project_outcome_on_an_origin_without_a_project(self):
        record = resolve(valid_record())
        record['notices']['origins'][0]['projectPresent'] = True
        self.refused(record, 'Notice origin project outcome does not match its project')

    def test_regenerator_statement_not_found(self):
        record = valid_record()
        record['notices']['regenerator']['statementFound'] = False
        self.refused(record, 'Notice regenerator was not observed as pinned')

    def test_regenerator_repositories_not_observed(self):
        record = valid_record()
        record['notices']['regenerator']['repositories'] = []
        self.refused(record, 'Notice regenerator was not observed as pinned')

    def test_regenerator_input_of_other_bytes(self):
        record = valid_record()
        record['notices']['generatorInputs'][0]['sha256'] = 'c' * 64
        self.refused(record, 'Notice regenerator input differs from its recorded source notice file')

    def test_source_member_absent_from_the_inventory(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['sourceMembers'] = [m.SHARED_TAG + ':nonexistent.txt']
        self.refused(record, 'not in the recorded source notice files: v10.0.112:nonexistent.txt')

    def test_byte_identical_claim_contradicted_by_sizes(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['bytes'] = 1116
        self.refused(record, 'Byte-identical notice differs from its recorded source member')

    def test_line_ending_claim_contradicted_by_the_inventory(self):
        record = valid_record()
        row = [row for row in record['notices']['archives'][0]['members'] if row['member'] == WINDOWS_DESKTOP_TPN][0]
        row['lfSha256'] = 'c' * 64
        self.refused(record, 'Line-ending-converted notice differs from its recorded source member')

    def test_line_ending_claim_on_a_source_matching_only_after_normalisation(self):
        record = valid_record()
        record['notices']['sources'][0]['files']['LICENSE.TXT']['lfSha256'] = '5' * 64
        pin_inventories(record['notices']['sources'])
        row = [row for row in record['notices']['archives'][0]['members'] if row['member'] == WINDOWS_DESKTOP_TPN][0]
        row['sourceMembers'] = [WINDOWS_DESKTOP_ORIGIN, m.TAG + ':LICENSE.TXT']
        self.refused(record, 'Line-ending-converted notice differs from its recorded source member: v10.0.401:LICENSE.TXT')

    def test_inventory_differing_from_its_pin(self):
        record = valid_record()
        record['notices']['sources'][1]['files']['LICENSE.TXT']['lfSha256'] = '5' * 64
        self.refused(record, 'Source notice inventory of v10.0.112 differs from its pin')

    def test_inventory_from_another_scan_with_its_own_count_and_digest(self):
        record = valid_record()
        source = record['notices']['sources'][0]
        source['files']['LICENSE-2.TXT'] = inventory_row(1115, '5' * 64)
        source['noticeFiles'] = len(source['files'])
        source['noticeFilesSha256'] = m.canonical_digest(sorted([name, value['sha256']] for name, value in source['files'].items()))
        self.refused(record, 'Source notice inventory of v10.0.401 differs from its pin')

    def test_input_marked_missing_while_in_the_inventory(self):
        record = valid_record()
        record['notices']['generatorInputs'][-1]['missing'] = True
        self.refused(record, 'Notice regenerator input presence differs from the source notice inventory')

    def test_input_absent_from_the_inventory_without_its_missing_mark(self):
        record = valid_record()
        del record['notices']['sources'][1]['files'][m.TPN_INPUTS[-1][1]]
        pin_inventories(record['notices']['sources'])
        self.refused(record, 'Notice regenerator input presence differs from the source notice inventory')

    def test_input_attribution_changed(self):
        record = resolve(valid_record())
        tpn_rows(record)[1]['inputSections'][0]['inputMember'] = m.SHARED_TAG + ':' + m.TPN_INPUTS[-1][1]
        self.refused(record, 'Notice section provenance rows differ from their pin')

    def test_heading_only_lines_changed(self):
        record = resolve(valid_record())
        tpn_rows(record)[0]['headingOnlyLines'][0]['line'] = 37
        self.refused(record, 'Notice section provenance rows differ from their pin')

    def test_standalone_license_reconciled_by_sections(self):
        record = resolve(valid_record())
        for archive in record['notices']['archives']:
            archive['members'][0] = dict(sections_row(), member='LICENSE.txt', sectionRows=[dict(section_rows()[0])], sections=1, sectionsMatched=1,
                                         matchedBy={'identical-section': 1, 'body-contained': 0}, unmatchedSections=[])
            del archive['members'][0]['origin']
            archive['members'][0]['sectionsSha256'] = m.canonical_digest(archive['members'][0]['sectionRows'])
        self.refused(record, 'A standalone notice is reconciled only as a whole file: LICENSE.txt')

    def test_standalone_sections_do_not_reconcile_a_notice(self):
        row = {'relation': 'sections', 'sections': 1, 'sectionsMatched': 1, 'unmatchedSections': []}
        self.assertFalse(m.notice_reconciled(dict(row, member='sdk/10.0.401/Sdks/X/LICENSE.txt')))
        self.assertTrue(m.notice_reconciled(dict(row, member='sdk/10.0.401/Sdks/X/THIRD-PARTY-NOTICES.TXT')))

    def test_standalone_license_is_not_split_into_sections(self):
        source = {m.TAG + ':THIRD-PARTY-NOTICES.txt': b'Intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n'}
        row = m.reconcile_notice('LICENSE.txt', b'Intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend 2\n', source)
        self.assertEqual(row['relation'], 'unmatched')
        row = m.reconcile_notice('ThirdPartyNotices.txt', b'Intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend 2\n', source)
        self.assertEqual(row['relation'], 'sections')

    def test_trailing_space_is_not_a_line_ending_difference(self):
        source = {m.TAG + ':LICENSE.TXT': b'MIT 137\n'}
        self.assertEqual(m.reconcile_notice('LICENSE.txt', b'MIT 137 \n', source)['relation'], 'unmatched')
        self.assertEqual(m.reconcile_notice('LICENSE.txt', b'MIT 137\r\n', source)['relation'], 'text-identical-after-line-ending-normalisation')

    def test_section_row_source_absent_from_the_inventory(self):
        record = valid_record()
        row = record['notices']['archives'][0]['members'][1]
        row['sectionRows'][1]['sourceMember'] = m.SHARED_TAG + ':src/y/THIRD-PARTY-NOTICES.TXT'
        row['sectionsSha256'] = m.canonical_digest(row['sectionRows'])
        self.refused(record, 'Notice section source member is not in the recorded source notice files')

    def test_inventory_dropping_a_file(self):
        record = valid_record()
        del record['notices']['sources'][0]['files']['THIRD-PARTY-NOTICES.txt']
        self.refused(record, 'Source notice inventory of v10.0.401 differs from its count or digest')

    def test_inventory_with_a_changed_digest(self):
        record = valid_record()
        record['notices']['sources'][1]['files']['LICENSE.TXT']['sha256'] = 'c' * 64
        self.refused(record, 'Source notice inventory of v10.0.112 differs from its count or digest')

    def test_inventory_row_without_its_normalised_digest(self):
        record = valid_record()
        del record['notices']['sources'][0]['files']['LICENSE.TXT']['normalisedSha256']
        self.refused(record, 'Source notice inventory row is malformed: LICENSE.TXT')

    def test_generated_notice_without_its_provenance_rows(self):
        record = resolve(valid_record())
        del tpn_rows(record)[0]['inputSections']
        self.refused(record, 'Generated notice lacks its section provenance rows')

    def test_generated_notice_with_empty_provenance_rows(self):
        record = resolve(valid_record())
        tpn_rows(record)[1]['inputSections'] = []
        self.refused(record, 'Generated notice lacks its section provenance rows')

    def test_generated_notice_without_its_heading_only_lines(self):
        record = resolve(valid_record())
        del tpn_rows(record)[0]['headingOnlyLines']
        self.refused(record, 'Generated notice lacks its section provenance rows')

    def test_route_claiming_section_matches_for_identities(self):
        record = resolve(valid_record())
        record['requirements']['completeNoticesReconciledWithSource']['route'] = m.NOTICES_SECTION_ROUTE
        self.refused(record, 'Notice route differs from the matches recorded')

    def test_route_derived_from_section_matches(self):
        notices = {'archives': [{'members': [{'relation': 'byte-identical'}, {'relation': 'sections'}]}]}
        self.assertEqual(m.notices_route(notices), m.NOTICES_SECTION_ROUTE)
        notices['archives'][0]['members'][1]['relation'] = 'text-identical-after-line-ending-normalisation'
        self.assertEqual(m.notices_route(notices), m.NOTICES_ROUTE)

    def test_origin_evidence_failure_names_the_build_step(self):
        origin = dict(notice_origin_rows()[0], statementFound=False)
        reason = m.notice_gap_reason({'relation': 'byte-identical', 'origin': {'relation': 'byte-identical'}}, origin)
        self.assertIn('build step that ships it under this name was not found', reason)
        reason = m.notice_gap_reason({'relation': 'byte-identical', 'origin': {'relation': 'different'}}, dict(origin, statementFound=True))
        self.assertIn('is not identical to', reason)

    def test_notice_identical_to_its_origin_and_another_file_is_accepted(self):
        record = resolve(valid_record())
        self.with_other_identical_file(record)
        for row in tpn_rows(record):
            row['sourceMembers'] = [m.TAG + ':THIRD-PARTY-NOTICES.txt', TPN_ORIGIN]
        self.assertEqual(m.check_record(record)['unresolved'], 1)

    def test_notice_origin_statement_not_found(self):
        record = resolve(valid_record())
        record['notices']['origins'][0]['statementFound'] = False
        self.refused(record, 'Unreconciled notice is not an unresolved input: ThirdPartyNotices.txt')

    def test_notice_origin_project_absent(self):
        record = resolve(valid_record())
        record['notices']['origins'][1]['projectPresent'] = False
        self.refused(record, 'Unreconciled notice is not an unresolved input: ' + WINDOWS_DESKTOP_TPN)

    def test_notice_origin_matched_only_section_by_section(self):
        record = resolve(valid_record())
        for archive in record['notices']['archives']:
            row = dict(sections_row(), sourceMembers=[TPN_ORIGIN])
            for item in row['sectionRows']:
                item.update(sourceMember=TPN_ORIGIN, match='identical-section')
            row.update(sectionsMatched=3, matchedBy={'identical-section': 3, 'body-contained': 0}, unmatchedSections=[],
                       sectionsSha256=m.canonical_digest(row['sectionRows']))
            archive['members'][1] = row
        self.refused(record, 'Unreconciled notice is not an unresolved input: ThirdPartyNotices.txt')

    def test_open_origin_notice_is_an_unresolved_input(self):
        record = resolve(valid_record())
        record['notices']['origins'][0]['statementFound'] = False
        record['unresolvedInputs'] += [{'id': 'notice:%s:ThirdPartyNotices.txt' % rid, 'reason': 'synthetic'} for rid in m.SDK_ARCHIVES]
        record['requirements']['completeNoticesReconciledWithSource'] = {'state': 'not-verified', 'reason': 'synthetic'}
        self.assertEqual(m.check_record(record)['unresolved'], 3)

    def test_regenerator_of_another_file(self):
        record = valid_record()
        record['notices']['regenerator']['output'] = m.SHARED_TAG + ':src/runtime/THIRD-PARTY-NOTICES.TXT'
        self.refused(record, 'Notice regenerator differs from its pin')

    def test_regenerator_input_moved(self):
        record = valid_record()
        record['notices']['generatorInputs'][2]['sourceMember'] = m.SHARED_TAG + ':src/sdk/THIRD-PARTY-NOTICES.TXT'
        self.refused(record, 'Notice regenerator inputs differ from their pins')

    def test_unprefixed_source_member(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['sourceMembers'] = ['LICENSE.TXT']
        self.refused(record, 'outside the signed source releases: LICENSE.TXT')

    def test_source_member_of_another_release(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][0]['sourceMembers'] = ['v10.0.113:LICENSE.TXT']
        self.refused(record, 'outside the signed source releases')

    def test_section_rows_not_retained(self):
        record = valid_record()
        del record['notices']['archives'][0]['members'][1]['sectionRows']
        self.refused(record, 'Notice section rows are not retained')

    def test_section_row_dropped(self):
        record = valid_record()
        record['notices']['archives'][1]['members'][1]['sectionRows'].pop()
        self.refused(record, 'Notice section rows are not retained')

    def test_section_row_matched_without_a_source_member(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['sectionRows'][0]['sourceMember'] = None
        self.refused(record, 'Notice section row has an inconsistent match')

    def test_section_row_with_an_unknown_match(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['sectionRows'][0]['match'] = 'similar'
        self.refused(record, 'Notice section row has an inconsistent match')

    def test_section_row_from_another_release(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['sectionRows'][0]['sourceMember'] = 'v9.0.124:THIRD-PARTY-NOTICES.txt'
        self.refused(record, 'outside the signed source releases')

    def test_section_rows_matching_the_unmatched_section(self):
        record = valid_record()
        row = record['notices']['archives'][0]['members'][1]
        row['sectionRows'][2].update(sourceMember=m.TAG + ':THIRD-PARTY-NOTICES.txt', match='identical-section')
        self.refused(record, 'Notice section counts are inconsistent')

    def test_section_rows_differing_from_their_digest(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['sectionRows'][1]['line'] = 12
        self.refused(record, 'Notice section counts are inconsistent')

    def test_unmatched_titles_differing_from_the_rows(self):
        record = valid_record()
        record['notices']['archives'][0]['members'][1]['unmatchedSections'] = ['License notice for Synthetic Other']
        self.refused(record, 'Notice section counts are inconsistent')

    def test_input_section_naming_an_unrecorded_input(self):
        record = resolve(valid_record())
        tpn_rows(record)[0]['inputSections'][0]['inputMember'] = m.SHARED_TAG + ':src/sdk/THIRD-PARTY-NOTICES.TXT'
        self.refused(record, 'Notice section provenance row is inconsistent')

    def test_input_section_naming_an_input_absent_from_the_release(self):
        record = resolve(valid_record())
        record['notices']['generatorInputs'][0]['missing'] = True
        del record['notices']['sources'][1]['files'][m.TPN_INPUTS[0][1]]
        pin_inventories(record['notices']['sources'])
        self.refused(record, 'Notice section provenance row is inconsistent')

    def test_input_section_matched_without_an_input(self):
        record = resolve(valid_record())
        tpn_rows(record)[1]['inputSections'][0]['inputMember'] = None
        self.refused(record, 'Notice section provenance row is inconsistent')

    def test_empty_input_section_matched(self):
        record = resolve(valid_record())
        tpn_rows(record)[0]['inputSections'][1].update(inputMember=m.SHARED_TAG + ':' + m.TPN_INPUTS[0][1], match='identical-section')
        self.refused(record, 'A notice section without body text is matched')

    def test_unmatched_input_sections_leave_a_byte_identical_notice_reconciled(self):
        record = resolve(valid_record())
        for row in tpn_rows(record):
            for item in row['inputSections']:
                item.update(inputMember=None, match=None)
        m.INPUT_SECTIONS_SHA256['b' * 64]['inputSections'] = m.canonical_digest(tpn_rows(record)[0]['inputSections'])
        self.assertEqual(m.check_record(record)['unresolved'], 1)

    def test_heading_only_line_without_a_line_number(self):
        record = resolve(valid_record())
        tpn_rows(record)[0]['headingOnlyLines'][0]['line'] = True
        self.refused(record, 'Heading-only notice line is malformed')

    def test_heading_only_line_not_worded_as_a_heading(self):
        record = resolve(valid_record())
        tpn_rows(record)[0]['headingOnlyLines'][0]['text'] = 'Copyright (c) Synthetic 137'
        self.refused(record, 'Heading-only notice line is malformed')


class TpnGrammarControls(unittest.TestCase):
    """The section grammar of the publisher's TPN regenerator, ported as data rules."""

    def titles(self, text):
        return [(row['title'], row['line'], row['body']) for row in m.notice_sections(text.encode())]

    def test_underlined_header(self):
        self.assertEqual(self.titles('Intro 137\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n'),
                         [('(preamble)', 1, 'Intro 137'), ('License notice for Alpha', 3, 'Alpha 137\n\nend')])

    def test_separated_header(self):
        self.assertEqual(self.titles('Intro 137\n\n-----\n\nThe MIT License (MIT)\n\nBody 137\n\nend\n'),
                         [('(preamble)', 1, 'Intro 137'), ('The MIT License (MIT)', 3, 'Body 137\n\nend')])

    def test_numbered_header(self):
        self.assertEqual(self.titles('Intro 137\n\n1.\tSynthetic Gamma\n\nGamma 137\n\nend\n')[1], ('Synthetic Gamma', 3, 'Gamma 137\n\nend'))

    def test_numbered_line_without_a_tab_is_body(self):
        self.assertEqual(self.titles('Intro 137\n\n1. Synthetic Gamma\n\nGamma 137\n\nend\n'), [])

    def test_two_character_rule_is_not_a_separator(self):
        self.assertEqual(self.titles('Intro 137\n\nLicense notice for Alpha\n--\n\nAlpha 137\n\nend\n'), [])

    def test_separator_without_a_blank_line_below_is_body(self):
        self.assertEqual(self.titles('Intro 137\n\nLicense notice for Alpha\n-----\nAlpha 137\n\nend\n'), [])

    def test_separator_on_the_first_line_starts_no_section(self):
        self.assertEqual(self.titles('-----\n\nName 137\n\nBody 137\n\nend\n'), [])

    def test_heading_without_a_rule_stays_in_the_section_above(self):
        rows = self.titles('Intro\n\nLicense notice for SoftFloat\n-----\n\nhttps://x/137\n\nLicense for SoftFloat\n\nBody 137\n\nend\n')
        self.assertEqual([row[0] for row in rows], ['(preamble)', 'License notice for SoftFloat'])
        self.assertIn('License for SoftFloat', rows[1][2])

    def test_differently_worded_heading_with_a_rule_is_its_own_section(self):
        rows = self.titles('Intro\n\nLicense notice for Xamarin\n-----\n\nX 137\n\nThird party notice for W3C\n-----\n\nW 137\n\nend\n')
        self.assertEqual([row[0] for row in rows], ['(preamble)', 'License notice for Xamarin', 'Third party notice for W3C'])

    def test_separator_lines_are_dropped_from_content(self):
        rows = self.titles('Intro\n\nLicense notice for Alpha\n-----\n\nA 137\n\n=====\nB 137\n\nend\n')
        self.assertEqual(rows[1][2], 'A 137\n\nB 137\n\nend')

    def test_separator_inside_a_separated_name_gives_no_sections(self):
        self.assertEqual(self.titles('Intro\n\n-----\n\nName one\n-----\nName two\n-----\n\nBody 137\n\nend\n'), [])

    def test_heading_with_no_text_before_a_separated_header(self):
        text = ('Intro\n\nLicense notice for Angular\n-----\n\nAngular 137\n\nLicense notice for corefx\n\n-----\n\n'
                'The MIT License (MIT)\n\nCorefx 137\n\nend\n')
        rows = self.titles(text)
        self.assertEqual([row[0] for row in rows], ['(preamble)', 'License notice for Angular', 'The MIT License (MIT)'])
        self.assertTrue(rows[1][2].endswith('License notice for corefx'))
        self.assertEqual(m.heading_only_lines(text.encode()), [{'line': 8, 'text': 'License notice for corefx', 'withinSection': 'License notice for Angular'}])

    def test_header_lines_are_not_heading_only(self):
        self.assertEqual(m.heading_only_lines(b'Intro\n\nLicense notice for Alpha\n-----\n\nA 137\n\nend\n'), [])

    def test_crlf_text_splits_like_lf_text(self):
        text = 'Intro 137\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n'
        self.assertEqual(self.titles(text.replace('\n', '\r\n')), self.titles(text))

    def test_reconciliation_retains_rows_with_lines(self):
        source = {m.TAG + ':THIRD-PARTY-NOTICES.txt': b'Intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n'}
        row = m.reconcile_notice('ThirdPartyNotices.txt', b'Other intro 137\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n', source)
        self.assertEqual([(item['title'], item['line'], item['match']) for item in row['sectionRows']],
                         [('(preamble)', 1, None), ('License notice for Alpha', 3, 'identical-section')])
        self.assertEqual(row['sectionsSha256'], m.canonical_digest(row['sectionRows']))


class ProvenanceControls(unittest.TestCase):
    INPUTS = {m.SHARED_TAG + ':src/runtime/THIRD-PARTY-NOTICES.TXT': b'Runtime intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n',
              m.SHARED_TAG + ':src/wpf/THIRD-PARTY-NOTICES.TXT': b'Wpf intro\n\nLicense notice for Beta\n-----\n\nBeta one\nBeta two 137\n\nend\n'}

    def test_sections_found_in_the_inputs(self):
        generated = (b'Runtime intro\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nend\n\n'
                     b'License notice for Beta\n------\n\nBeta   two 137\n\nend\n')
        rows = m.input_sections(generated, self.INPUTS)
        self.assertEqual([(row['title'], row['match'], row['inputMember']) for row in rows],
                         [('(preamble)', 'identical-section', m.SHARED_TAG + ':src/runtime/THIRD-PARTY-NOTICES.TXT'),
                          ('License notice for Alpha', 'identical-section', m.SHARED_TAG + ':src/runtime/THIRD-PARTY-NOTICES.TXT'),
                          ('License notice for Beta', 'body-contained', m.SHARED_TAG + ':src/wpf/THIRD-PARTY-NOTICES.TXT')])

    def test_a_changed_word_is_not_found(self):
        rows = m.input_sections(b'Runtime intro\n\nLicense notice for Alpha\n-----\n\nAlpha 138\n\nend\n', self.INPUTS)
        self.assertEqual(rows[1]['match'], None)

    def test_an_empty_section_is_not_matched_by_an_empty_input_section(self):
        inputs = dict(self.INPUTS, **{m.SHARED_TAG + ':src/aspnetcore/THIRD-PARTY-NOTICES.txt': b'Intro\n\nLicense notice for Gamma\n-----\n\n-----\n\nX 137\n\nend\n'})
        rows = m.input_sections(b'Intro\n\nLicense notice for Gamma\n-----\n\n-----\n\nX 137\n\nend\n', inputs)
        gamma = [row for row in rows if row['title'] == 'License notice for Gamma'][0]
        self.assertEqual((gamma['bodyLines'], gamma['match']), (0, None))


class SharedSourceVerifyControls(unittest.TestCase):
    """The operator-side helpers for the shared-component source release, with gpgv replaced by data."""

    def setUp(self):
        self.directory = Path(tempfile.mkdtemp())
        self.saved = (m.run_gpgv, m.signature_facts)
        self.signature = write(self.directory, 'tag.sig', b'synthetic signature 137')
        self.archive = write(self.directory, 'tag.tar.gz', b'synthetic archive 137')
        self.release = {'assets': [{'name': 'tag.sig', 'digest': 'sha256:' + sha(b'synthetic signature 137')}]}
        self.outcome = validsig(created=SHARED_SIGNED_AT)
        self.seen = []

        def fake_gpgv(home, keyring, signature, data):
            body = Path(data).read_bytes()
            self.seen.append(body)
            return dict(self.outcome) if body == b'synthetic archive 137' else badsig()
        m.run_gpgv = fake_gpgv
        m.signature_facts = lambda raw: {'createdAt': SHARED_SIGNED_AT, 'issuerKeyId': FPR[-16:]}

    def tearDown(self):
        m.run_gpgv, m.signature_facts = self.saved
        shutil.rmtree(self.directory)

    def run_helper(self):
        return m.signed_tag_archive(None, None, self.directory, self.release, self.signature, self.archive, 'tag.sig', 'Shared-component tag archive')

    def test_valid_signature_with_its_control(self):
        _, _, result, changed, restored = self.run_helper()
        self.assertEqual((result['result'], changed['result'], restored['result']), ('VALIDSIG', 'BADSIG', 'VALIDSIG'))
        self.assertEqual(self.seen[1], b'synthetic archive 136')
        self.assertFalse((self.directory / 'tag-archive-changed.tar.gz').exists())

    def test_signature_other_than_the_release_asset(self):
        self.release['assets'][0]['digest'] = 'sha256:' + 'f' * 64
        with self.assertRaisesRegex(m.Refused, 'Shared-component tag archive signature differs from the release asset digest'):
            self.run_helper()

    def test_bad_signature(self):
        self.outcome = badsig()
        with self.assertRaisesRegex(m.Refused, 'Shared-component tag archive signature does not verify'):
            self.run_helper()

    def test_signature_by_another_key(self):
        self.outcome = validsig(fingerprint=OTHER_FPR, created=SHARED_SIGNED_AT)
        with self.assertRaisesRegex(m.Refused, 'Shared-component tag archive was signed by another key'):
            self.run_helper()

    def test_signature_time_differing_from_the_packet(self):
        self.outcome = validsig(created='2026-08-22T15:13:31Z')
        with self.assertRaisesRegex(m.Refused, 'disagree on the signature time'):
            self.run_helper()


MANIFEST = ('<Dependencies>\n  <ProductDependencies>\n'
            + ''.join('    <Dependency Name="%s" Version="%s">\n      <Uri>%s</Uri>\n'
                      '      <Sha>%s</Sha>\n    </Dependency>\n' % (row['name'], row['version'], row['uri'], row['sha']) for row in m.SHARED_BINDING_ROWS)
            + '    <Dependency Name="Microsoft.Build" Version="18.9.6">\n      <Uri>https://github.com/dotnet/dotnet</Uri>\n'
              '      <Sha>' + 'a' * 40 + '</Sha>\n    </Dependency>\n  </ProductDependencies>\n</Dependencies>\n')


class BindingAndOriginControls(unittest.TestCase):
    def test_manifest_binding_is_parsed(self):
        binding = m.shared_binding(MANIFEST.encode())
        self.assertEqual([(row['name'], row['sha']) for row in binding['dependencies']],
                         [(name, m.SHARED_COMMIT) for name in m.SHARED_BINDING_DEPENDENCIES])
        binding.update(m.SHARED_BINDING_FILE)
        self.assertTrue(m.shared_binding_holds(binding))

    def test_manifest_naming_a_dependency_twice(self):
        text = MANIFEST.replace('Microsoft.Build"', m.SHARED_BINDING_DEPENDENCIES[0] + '"')
        with self.assertRaisesRegex(m.Refused, 'does not name Microsoft.NETCore.App.Ref exactly once'):
            m.shared_binding(text.encode())

    def test_manifest_without_a_dependency(self):
        text = MANIFEST.replace('Microsoft.AspNetCore.App.Ref', 'Microsoft.AspNetCore.App.Other')
        with self.assertRaisesRegex(m.Refused, 'does not name Microsoft.AspNetCore.App.Ref exactly once'):
            m.shared_binding(text.encode())

    def test_manifest_naming_another_commit_does_not_hold(self):
        binding = m.shared_binding(MANIFEST.replace(m.SHARED_COMMIT, m.COMMIT, 1).encode())
        binding.update(m.SHARED_BINDING_FILE)
        self.assertFalse(m.shared_binding_holds(binding))

    def kept(self, statement_text):
        return {origin['producedBy']: statement_text.encode() for origin in m.NOTICE_ORIGINS}

    def test_statement_found_across_line_breaks(self):
        build = '\n'.join('  ' + origin['statement'].replace('" ', '"\n      ') for origin in m.NOTICE_ORIGINS)
        entries = {m.NOTICE_ORIGINS[1]['project']: {'type': 'file'}}
        rows = m.notice_origins(self.kept(build), entries)
        self.assertEqual([(row['statementFound'], row.get('projectPresent')) for row in rows], [(True, None), (True, True)])

    def test_statement_naming_another_destination(self):
        build = '\n'.join(origin['statement'] for origin in m.NOTICE_ORIGINS).replace('$(OutputPath)ThirdPartyNotices.txt', '$(OutputPath)Other.txt')
        rows = m.notice_origins(self.kept(build), {m.NOTICE_ORIGINS[1]['project']: {'type': 'file'}})
        self.assertEqual([row['statementFound'] for row in rows], [False, True])

    def test_origin_project_missing(self):
        build = '\n'.join(origin['statement'] for origin in m.NOTICE_ORIGINS)
        rows = m.notice_origins(self.kept(build), {m.NOTICE_ORIGINS[1]['project']: {'type': 'directory'}})
        self.assertEqual(rows[1]['projectPresent'], False)

    def test_origin_build_file_missing(self):
        rows = m.notice_origins({}, {})
        self.assertEqual([row['statementFound'] for row in rows], [False, False])
        self.assertNotIn('sha256', rows[0]['producedBy'])

    def test_regenerator_lists_its_repositories(self):
        text = ('<Project>\n  <TpnFile>$(InstallerProjectRoot)pkg\\THIRD-PARTY-NOTICES.TXT</TpnFile>\n'
                + ''.join('  <TpnRepo Include="%s" />\n' % name for name in m.TPN_REGENERATOR['repositories']) + '</Project>\n')
        row = m.regenerator_evidence({m.TPN_REGENERATOR['member']: text.encode()})
        self.assertEqual((row['statementFound'], row['repositories']), (True, list(m.TPN_REGENERATOR['repositories'])))

    def test_regenerator_missing(self):
        with self.assertRaisesRegex(m.Refused, 'lacks the notice regenerator'):
            m.regenerator_evidence({})

    def test_origin_needs_identity_not_sections(self):
        origin = {'sourceMember': TPN_ORIGIN, 'statementFound': True, 'project': None}
        inventory = {TPN_ORIGIN: inventory_row(4099, 'b' * 64)}
        row = {'relation': 'byte-identical', 'sha256': 'b' * 64, 'lfSha256': 'b' * 64, 'origin': {'sourceMember': TPN_ORIGIN, 'relation': 'byte-identical'}}
        self.assertTrue(m.origin_satisfied(row, origin, inventory))
        self.assertFalse(m.origin_satisfied(dict(row, origin={'sourceMember': TPN_ORIGIN, 'relation': 'different'}), origin, inventory))
        self.assertFalse(m.origin_satisfied(dict(row, origin={'sourceMember': m.TAG + ':THIRD-PARTY-NOTICES.txt', 'relation': 'byte-identical'}), origin, inventory))
        self.assertFalse(m.origin_satisfied(row, dict(origin, project='x.ArchNeutral.csproj'), inventory))
        self.assertTrue(m.origin_satisfied(row, dict(origin, project='x.ArchNeutral.csproj', projectPresent=True), inventory))
        self.assertFalse(m.origin_satisfied(dict(row, sha256='c' * 64), origin, inventory))

    def test_origin_comparison_changes_only_line_endings(self):
        self.assertEqual(m.origin_comparison(b'alpha 137\r\nbeta\r\n', b'alpha 137\nbeta\n'), 'identical-after-line-ending-conversion')
        self.assertEqual(m.origin_comparison(b'alpha 137\rbeta\r', b'alpha 137\nbeta\n'), 'identical-after-line-ending-conversion')
        self.assertEqual(m.origin_comparison(b'alpha 137 \n', b'alpha 137\n'), 'different')
        self.assertEqual(m.origin_comparison(b'\xef\xbb\xbfalpha 137\n', b'alpha 137\n'), 'different')
        self.assertEqual(m.origin_comparison(b'alpha 137\n\n', b'alpha 137\n'), 'different')
        self.assertEqual(m.origin_comparison(b'alpha 137\n', b'alpha 137\n'), 'byte-identical')
        self.assertEqual(m.origin_comparison(b'alpha 137\n', None), 'missing')

class LayerControls(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix='checktrail-attestation-')
        self.addCleanup(shutil.rmtree, self.directory)

    def layer(self, name, entries):
        raw = tar_gz(entries)
        path = write(self.directory, name, raw)
        return path, 'sha256:' + sha(gzip.decompress(raw))

    def test_layers_apply_whiteouts_and_opaque_directories(self):
        view = {}
        first, first_id = self.layer('1.tar.gz', {'usr/share/dotnet/dotnet': b'host 137', 'usr/share/dotnet/sdk/old.dll': b'old',
                                                  'usr/share/dotnet/packs/a.dll': b'a', 'etc/hostname': b'x'})
        second, _ = self.layer('2.tar.gz', {'usr/share/dotnet/sdk/.wh.old.dll': b'', 'usr/share/dotnet/packs/.wh..wh..opq': b'',
                                            'usr/share/dotnet/packs/b.dll': b'b', 'usr/share/dotnet/sdk/new.dll': b'new'})
        self.assertEqual(m.apply_layer(view, first), first_id)
        m.apply_layer(view, second)
        self.assertEqual(sorted(name for name, row in view.items() if row['type'] == 'file'), ['dotnet', 'packs/b.dll', 'sdk/new.dll'])

    def test_opaque_whiteout_keeps_this_layers_entries_in_either_order(self):
        for order in (('usr/share/dotnet/sdk/new.dll', 'usr/share/dotnet/sdk/.wh..wh..opq'),
                      ('usr/share/dotnet/sdk/.wh..wh..opq', 'usr/share/dotnet/sdk/new.dll')):
            view = {}
            first, _ = self.layer('1.tar.gz', {'usr/share/dotnet/sdk/old.dll': b'old 137'})
            second, _ = self.layer('2.tar.gz', {name: (b'new 137' if name.endswith('new.dll') else b'') for name in order})
            m.apply_layer(view, first)
            m.apply_layer(view, second)
            self.assertEqual(sorted(name for name, row in view.items() if row['type'] == 'file'), ['sdk/new.dll'], order)

    def test_whiteout_of_an_ancestor_clears_the_view(self):
        view = {}
        first, _ = self.layer('1.tar.gz', {'usr/share/dotnet/dotnet': b'host 137'})
        second, _ = self.layer('2.tar.gz', {'usr/.wh.share': b''})
        m.apply_layer(view, first)
        m.apply_layer(view, second)
        self.assertEqual(view, {})

    def test_whiteout_of_a_sibling_prefix_keeps_the_view(self):
        view = {}
        first, _ = self.layer('1.tar.gz', {'usr/share/dotnet/sdk/a.dll': b'a', 'usr/share/dotnet/sdkx/b.dll': b'b'})
        second, _ = self.layer('2.tar.gz', {'usr/share/dotnet/.wh.sdk': b''})
        m.apply_layer(view, first)
        m.apply_layer(view, second)
        self.assertEqual(sorted(name for name, row in view.items() if row['type'] == 'file'), ['sdkx/b.dll'])

    def test_hard_link_out_of_the_view_is_refused(self):
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            info = tarfile.TarInfo('usr/share/dotnet/dotnet')
            info.type, info.linkname = tarfile.LNKTYPE, 'usr/bin/elsewhere'
            archive.addfile(info)
        with self.assertRaisesRegex(m.Refused, 'Hard link to a file outside the view'):
            m.apply_layer({}, write(self.directory, 'l.tar.gz', buffer.getvalue()))

    def test_image_comparison_counts(self):
        entries = {'dotnet': {'type': 'file', 'bytes': 8, 'sha256': sha(b'host 137')}, 'sdk': {'type': 'directory'},
                   'sdk/a.dll': {'type': 'file', 'bytes': 1, 'sha256': sha(b'a')}, 'sdk/gone.dll': {'type': 'file', 'bytes': 1, 'sha256': sha(b'g')}}
        view = {'dotnet': {'type': 'file', 'bytes': 8, 'sha256': sha(b'host 137')}, 'sdk/a.dll': {'type': 'file', 'bytes': 1, 'sha256': sha(b'A')},
                'sdk/extra.dll': {'type': 'file', 'bytes': 1, 'sha256': sha(b'e')}}
        result = m.compare_image(view, entries)
        self.assertEqual((result['identical'], result['differing'], result['absentFromImage'], result['imageOnly']),
                         (1, ['sdk/a.dll'], 1, ['sdk/extra.dll']))


class PinAndMetadataControls(unittest.TestCase):
    def test_pins_matched_missing_and_differing(self):
        entries = {'sdk/a.dll': {'type': 'file', 'bytes': 3, 'sha256': sha(b'137')}, 'sdk/b.dll': {'type': 'file', 'bytes': 3, 'sha256': sha(b'138')}}
        pins = [{'member': 'sdk/a.dll', 'bytes': 3, 'sha256': sha(b'137')}, {'member': 'sdk/b.dll', 'bytes': 3, 'sha256': sha(b'139')},
                {'member': 'sdk/c.dll', 'bytes': 3, 'sha256': sha(b'140')}]
        result = m.match_pins(pins, entries)
        self.assertEqual((result['matched'], result['differing'], result['missing']), (1, ['sdk/b.dll'], ['sdk/c.dll']))

    def test_typescript_pin_arrays_are_parsed(self):
        text = ('export const other = [\n  {\n    file: "x",\n    bytes: 1,\n    sha256: "%s",\n  },\n] as const;\n'
                'export const wanted = [\n  {\n    file: "sdk/a.dll",\n    bytes: 137,\n    sha256: "%s",\n  },\n] as const;\n') % ('1' * 64, '2' * 64)
        self.assertEqual(m.array_pins(text, 'wanted'), [{'member': 'sdk/a.dll', 'bytes': 137, 'sha256': '2' * 64}])

    def test_pin_entry_with_reordered_fields_is_refused(self):
        text = ('export const wanted = [\n  {\n    file: "sdk/a.dll",\n    bytes: 137,\n    sha256: "%s",\n  },\n'
                '  {\n    file: "sdk/b.dll",\n    sha256: "%s",\n    bytes: 138,\n  },\n] as const;\n') % ('2' * 64, '3' * 64)
        with self.assertRaisesRegex(m.Refused, 'does not recognise'):
            m.array_pins(text, 'wanted')

    def test_redirect_query_is_not_retained(self):
        url = 'https://release-assets.example.invalid/github-production-release-asset/137/abc?sp=r&sig=SYNTHETIC&jwt=e30.e30.x#frag'
        self.assertEqual(m.stable_url(url), 'https://release-assets.example.invalid/github-production-release-asset/137/abc')

    def test_text_variants_never_include_the_original(self):
        raw = b'{"a": 137}\n'
        variants = m.text_variants(raw)
        self.assertNotIn(raw, variants.values())
        self.assertIn('lf-to-crlf', variants)

    def test_listed_hashes_are_read_from_each_metadata_shape(self):
        rid = 'linux-musl-arm64'
        files = [{'rid': rid, 'url': m.SDK_BASE_URL + 'dotnet-sdk-10.0.401-%s.tar.gz' % rid, 'hash': 'ab' * 64}]
        metadata = {
            'releases.json': json.dumps({'releases': [{'sdk': {'version': '10.0.401', 'files': files}}]}).encode(),
            'release.json': json.dumps({'release': {'sdks': [{'version': '10.0.401', 'files': files}]}}).encode(),
            'checksums': ('%s  dotnet-sdk-10.0.401-%s.tar.gz\n' % ('cd' * 64, rid)).encode(),
        }
        listed = m.releases_listing(metadata)
        self.assertEqual((listed['releases.json'][rid], listed['release.json'][rid], listed['checksums'][rid]), ('ab' * 64, 'ab' * 64, 'cd' * 64))

    def test_cms_reference_refuses_a_path(self):
        self.assertEqual(m.cms_reference('release.json', b'{"signature": {"file": "release.json.1.p7s"}}')['file'], 'release.json.1.p7s')
        with self.assertRaisesRegex(m.Refused, 'unexpected signature file'):
            m.cms_reference('release.json', b'{"signature": {"file": "../release.json.1.p7s"}}')
        self.assertIsNone(m.cms_reference('checksums', b'{"signature": {"file": "x.p7s"}}'))


def der(tag, content):
    if len(content) < 128:
        return bytes([tag, len(content)]) + content
    size = len(content).to_bytes((len(content).bit_length() + 7) // 8, 'big')
    return bytes([tag, 0x80 | len(size)]) + size + content


def name(common):
    return der(0x30, der(0x31, der(0x30, der(0x06, bytes.fromhex('550403')) + der(0x0C, common.encode()))))


def certificate(issuer, subject):
    tbs = der(0x30, der(0xA0, der(0x02, b'\x02')) + der(0x02, b'\x89') + der(0x30, der(0x06, b'\x2a\x03')) + name(issuer)
              + der(0x30, der(0x17, b'260101000000Z')) + name(subject) + der(0x30, der(0x06, b'\x2a\x04')))
    return der(0x30, tbs + der(0x30, der(0x06, b'\x2a\x03')) + der(0x03, b'\x00\x01'))


def cms(signed_attributes=False, timestamp=b'261110163107Z', signers=1, detached=True):
    """A synthetic SignedData: certificates, one signer, an optional timestamp token in the unsigned attributes."""
    attribute = lambda oid, value: der(0x30, der(0x06, bytes.fromhex(oid)) + der(0x31, value))
    token = der(0xA1, attribute('2a864886f70d010905', der(0x17, timestamp)) + attribute('2a864886f70d010904', der(0x04, b'\x11' * 32)))
    signed = der(0xA0, attribute('2a864886f70d010904', der(0x04, b'\x22' * 32))) if signed_attributes else b''
    signer = der(0x30, der(0x02, b'\x01') + der(0x30, der(0x02, b'\x07')) + der(0x30, der(0x06, b'\x2a\x05')) + signed
                 + der(0x30, der(0x06, b'\x2a\x06')) + der(0x04, b'\x99') + token)
    encapsulated = der(0x30, der(0x06, bytes.fromhex('2a864886f70d010701')) + (b'' if detached else der(0xA0, der(0x04, b'137'))))
    body = der(0x30, der(0x02, b'\x01') + der(0x31, der(0x30, der(0x06, b'\x2a\x05'))) + encapsulated
               + der(0xA0, certificate('Synthetic Root 137', 'Synthetic Signer 137')) + der(0x31, signer * signers))
    return der(0x30, der(0x06, bytes.fromhex('2a864886f70d010702')) + der(0xA0, body))


class CmsControls(unittest.TestCase):
    def test_structure_of_a_signature_without_signed_attributes(self):
        facts = m.cms_structure(cms())
        self.assertEqual((facts['detached'], facts['signedAttributesPresent'], facts['timestampSigningTime'], facts['timestampVerified']),
                         (True, False, '2026-11-10T16:31:07Z', False))
        self.assertEqual((facts['certificates'][0]['issuerCommonNames'], facts['certificates'][0]['subjectCommonNames']),
                         (['Synthetic Root 137'], ['Synthetic Signer 137']))

    def test_structure_reports_signed_attributes_and_encapsulated_content(self):
        facts = m.cms_structure(cms(signed_attributes=True, detached=False))
        self.assertEqual((facts['detached'], facts['signedAttributesPresent']), (False, True))

    def test_two_signers_are_refused(self):
        with self.assertRaisesRegex(m.Refused, 'exactly one signer'):
            m.cms_structure(cms(signers=2))

    def test_not_signed_data_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'is not SignedData'):
            m.cms_structure(der(0x30, der(0x06, bytes.fromhex('2a864886f70d010701')) + der(0xA0, der(0x30, b''))))

    def test_truncated_der_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'Truncated DER element'):
            m.cms_structure(cms()[:-5])

    def test_certificates_carried_by_the_signature_are_read_as_data(self):
        directory = tempfile.mkdtemp(prefix='checktrail-attestation-')
        try:
            path = write(directory, 'x.p7s', cms())
            found = m.pem_certificates_from_cms(path)
        finally:
            shutil.rmtree(directory)
        self.assertEqual(found, [certificate('Synthetic Root 137', 'Synthetic Signer 137')])
        self.assertEqual(m.pem_certificates(m.pem_of(found[0]) + m.pem_of(b'137')), [found[0], b'137'])

    def test_openssl_outcomes_are_classified(self):
        cases = [(0, 'CMS Verification successful\n', 'VERIFIED'),
                 (4, 'CMS Verification failure\nerror:02000068:rsa routines:ossl_rsa_verify:bad signature\n', 'BAD_SIGNATURE'),
                 (4, 'CMS Verification failure\nVerify error: unable to get issuer certificate\n', 'UNTRUSTED'),
                 (4, 'Verify error: unable to get local issuer certificate\n', 'UNTRUSTED'),
                 (4, 'Verify error: unsuitable certificate purpose\n', 'WRONG_PURPOSE')]
        for code, text, expected in cases:
            self.assertEqual(m.classify_openssl_cms(code, text), expected, text)

    def test_success_text_with_a_nonzero_exit_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'not recognised'):
            m.classify_openssl_cms(1, 'CMS Verification successful\n')

    def test_exit_zero_without_success_text_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'not recognised'):
            m.classify_openssl_cms(0, '')

    def test_bad_signature_text_with_exit_zero_is_not_a_failure_or_success(self):
        with self.assertRaisesRegex(m.Refused, 'not recognised'):
            m.classify_openssl_cms(0, 'bad signature\n')


LEDGER = """# Plan

## 3. Ordered work ledger

| ID  | Work and initial state | Dependencies |
| --- | ---------------------- | ------------ |
| A01 | Publish the plan. **Closed** (#137). | None |
| A02 | Reconcile producer facets. %s | A01 |
| A05 | Close SDK 10.0.401. %s | A02 |

## 4. Producer coverage checklist

| Task | Scope | State |
| ---- | ----- | ----- |
| A02  | Plan revisions | Granted 2026-12-03 **Closed** |
| A05  | Notice set | **Closed** |
"""
A02_RECONCILIATION = """# Synthetic A02 record

| ID | Producer | Evidence identity |
| -- | -------- | ----------------- |
| N6 | reference pack 10.0.12 | `AI/synthetic.json` |
| N8 | SDK 10.0.401 | `PQ/dotnet-sdk10-publisher-attestation.v1.json`, checked by `PQ/dotnet-sdk10-attestation.py check-record` |

Prose that names N8 is not a row.
"""


def ledger(a02='**Closed** (2026-12-03): record checked.', a05='**Open.**'):
    return LEDGER % (a02, a05)


class LedgerControls(unittest.TestCase):
    """A05's A02 dependency comes from the A02 row of the plan's ordered work ledger and the A02 record's SDK 10 row."""

    def test_closed_ledger_row_with_the_producer_row_is_verified(self):
        self.assertEqual(m.a02_requirement(ledger(), A02_RECONCILIATION), {'state': 'verified', 'evidence': m.A02_CLOSED_EVIDENCE})
        self.assertEqual(m.A02_CLOSED_EVIDENCE['reconciliation'], {'document': 'docs/GATE-A-A02-RECONCILIATION.md', 'row': 'N8', 'producer': 'SDK 10.0.401',
                                                                   'cites': 'scripts/producer-qualification/dotnet-sdk10-publisher-attestation.v1.json'})

    def test_producer_row_citing_the_record_by_its_full_path_is_verified(self):
        text = A02_RECONCILIATION.replace('`PQ/dotnet-sdk10-publisher-attestation.v1.json`', '`' + m.RECORD_PATH + '`')
        self.assertEqual(m.a02_requirement(ledger(), text)['state'], 'verified')

    def test_open_row_that_says_when_it_closes_stays_open(self):
        self.assertEqual(m.a02_requirement(ledger('**Open.** It becomes **Closed** after a completeness pass.'), A02_RECONCILIATION), m.A02_OPEN)
        self.assertEqual(m.a02_requirement(ledger('**Closed after review**.'), A02_RECONCILIATION), m.A02_OPEN)

    def test_closed_marks_outside_the_a02_ledger_row_do_not_close_it(self):
        # The A01 row and the A02 row of another table both carry **Closed**.
        self.assertEqual(m.a02_requirement(ledger('**Open.**'), A02_RECONCILIATION), m.A02_OPEN)

    def test_open_ledger_row_needs_no_producer_row(self):
        self.assertEqual(m.a02_requirement(ledger('**Open.**'), '# Empty record\n'), m.A02_OPEN)

    def test_ledger_without_a_single_a02_row_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'no single A02 row'):
            m.a02_requirement(ledger().replace('| A02 | Reconcile', '| A2 | Reconcile'), A02_RECONCILIATION)
        with self.assertRaisesRegex(m.Refused, 'no single A02 row'):
            m.a02_requirement(ledger().replace('| A05 | Close', '| A02 | Close'), A02_RECONCILIATION)
        with self.assertRaisesRegex(m.Refused, 'no single ordered work ledger'):
            m.a02_requirement(ledger().replace('## 3. Ordered work ledger', '## 3. Work'), A02_RECONCILIATION)
        with self.assertRaisesRegex(m.Refused, 'no single ordered work ledger'):
            m.a02_requirement(ledger() + '\n## 3. Ordered work ledger\n', A02_RECONCILIATION)
        with self.assertRaisesRegex(m.Refused, 'no single A02 row'):
            m.a02_requirement(ledger().replace('| A02 | Reconcile producer facets. **Closed** (2026-12-03): record checked. | A01 |',
                                               '<!--\n| A02 | Reconcile producer facets. **Closed** (2026-12-03). | A01 |\n-->'), A02_RECONCILIATION)

    def test_commented_fenced_and_archived_ledgers_do_not_close_a02(self):
        closed_row = '| A02 | Reconcile producer facets. **Closed** (2026-12-03). | A01 |'
        open_ledger = ledger('**Open.**')
        variants = (
            open_ledger.replace('| A05 |', '<!-- %s -->\n| A05 |' % closed_row),
            open_ledger.replace('| A05 |', '```markdown\n%s\n```\n| A05 |' % closed_row),
            open_ledger.replace('# Plan\n', '# Plan\n\n## 3. Ordered work ledger (archived)\n\n| ID | Work |\n| -- | ---- |\n%s\n' % closed_row),
        )
        for text in variants:
            self.assertIn(closed_row, text)
            self.assertEqual(m.a02_requirement(text, A02_RECONCILIATION), m.A02_OPEN)

    def test_swapped_producer_rows_do_not_close_a02(self):
        # Both rows cite the record, as N6 does in the A02 record; only the SDK row counts.
        text = A02_RECONCILIATION.replace('`AI/synthetic.json`', '`PQ/dotnet-sdk10-publisher-attestation.v1.json`')
        self.assertEqual(m.a02_requirement(ledger(), text)['state'], 'verified')
        swapped = text.replace('| N6 |', '| NX |').replace('| N8 |', '| N6 |').replace('| NX |', '| N8 |')
        with self.assertRaisesRegex(m.Refused, 'no single N8 row for SDK 10.0.401'):
            m.a02_requirement(ledger(), swapped)

    def test_bold_marker_inside_code_is_not_the_state(self):
        self.assertEqual(m.a02_requirement(ledger('Was `**Closed**` once. **Open.**'), A02_RECONCILIATION), m.A02_OPEN)
        self.assertTrue(m.ledger_closed(ledger(a05='Not `**Open.**`. **Closed** (2026-12-07).'), 'A05'))

    def test_fence_with_an_info_string_does_not_close_the_fence(self):
        closed_row = '| A02 | Reconcile producer facets. **Closed** (2026-12-03). | A01 |'
        text = ledger('**Open.**').replace('| A05 |', '```markdown\n```markdown\n%s\n```\n| A05 |' % closed_row)
        self.assertEqual(m.a02_requirement(text, A02_RECONCILIATION), m.A02_OPEN)

    def test_unterminated_comment_or_fence_is_refused(self):
        with self.assertRaisesRegex(m.Refused, 'Unterminated HTML comment'):
            m.a02_requirement(ledger().replace('| A01 |', '<!-- example\n| A01 |'), A02_RECONCILIATION)
        with self.assertRaisesRegex(m.Refused, 'Unterminated fenced block'):
            m.a02_requirement(ledger() + '\n~~~\nexample\n', A02_RECONCILIATION)

    def test_open_reason_keeps_the_v1_wording(self):
        # The 2026-12-03 v1 record carries this reason and stays valid on its own.
        self.assertEqual(m.A02_OPEN, {'state': 'not-verified', 'reason': 'The closure plan makes A05 closure depend on A02, which is open.'})
        with self.assertRaisesRegex(m.Refused, 'A02 ledger row states no state'):
            m.a02_requirement(ledger('Reconciled.'), A02_RECONCILIATION)

    def test_closed_a02_without_this_producer_row_is_refused(self):
        changes = (
            ('| N8 | SDK', '| N9 | SDK'),
            ('dotnet-sdk10-publisher-attestation.v1.json`,', 'gcc12-publisher-attestation.v1.json`,'),
            ('| N6 | reference pack', '| N8 | reference pack'),
            ('`PQ/dotnet-sdk10-publisher-attestation.v1.json`', '`PQ/dotnet-sdk10-publisher-attestation.v1.json.bak`'),
            ('`PQ/dotnet-sdk10-publisher-attestation.v1.json`', 'PQ/dotnet-sdk10-publisher-attestation.v1.json'),
            ('| N8 | SDK 10.0.401 |', '<!-- | N8 | SDK 10.0.401 | -->\n| N9 | SDK 10.0.401 |'),
            ('| N8 | SDK 10.0.401 |', '| N8 | reference pack 10.0.12 |'),
        )
        for old, new in changes:
            self.assertIn(old, A02_RECONCILIATION)
            with self.assertRaisesRegex(m.Refused, 'no single N8 row for SDK 10.0.401 citing'):
                m.a02_requirement(ledger(), A02_RECONCILIATION.replace(old, new))

    def test_a05_ledger_state(self):
        self.assertFalse(m.ledger_closed(ledger(), 'A05'))
        self.assertTrue(m.ledger_closed(ledger(a05='**Closed** (2026-12-07).'), 'A05'))


class RepositoryControls(unittest.TestCase):
    """cross_check against a synthetic repository holding the reused pins."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='checktrail-attestation-'))
        self.addCleanup(shutil.rmtree, self.root)
        self.record = valid_record()
        self.files = {}
        verifier = (DIRECTORY / 'dotnet-sdk10-attestation.py').read_bytes()
        self.put(m.VERIFIER_PATH, verifier)
        self.record['verifier'] = dict(m.identity(verifier), path=m.VERIFIER_PATH)
        argv = self.record['source']['recipe']['buildArgv']
        self.put(m.SOURCE_PROFILE_PATH, json.dumps({'buildArgv': argv, 'source': {'commit': m.COMMIT, 'tag': m.TAG, 'archive': dict(m.COMMIT_ARCHIVE)}}).encode())
        license_text = b'synthetic license 137\n'
        notices_text = b'Synthetic intro 137\n\nLicense notice for Alpha\n-----\n\nAlpha 137\n\nLicense notice for corefx\n\nend\n'
        for archive in self.record['notices']['archives']:
            for row, body in zip(archive['members'], (license_text, notices_text)):
                row.update(m.identity(body))
            archive['members'][1]['inputSections'] = [
                {'title': row['title'], 'line': row['line'], 'bodyLines': len(m.body_lines(row['body'])), 'sha256': m.sha256(row['text'].encode()),
                 'inputMember': None, 'match': None} for row in m.notice_sections(notices_text)]
            archive['members'][1]['headingOnlyLines'] = m.heading_only_lines(notices_text)
        arm64 = {k: m.SDK_ARCHIVES['linux-musl-arm64'][k] for k in ('bytes', 'sha256', 'sha512')}
        trust = {'sdk/10.0.401/T%d.pem' % index: {'bytes': 100 + index, 'sha256': '%x' % index * 64} for index in range(3)}
        directory = str(Path(m.ARM64_COMPARISON_RECORD).parent)
        self.put(m.ARM64_COMPARISON_RECORD, json.dumps({'x': {
            'sdkComparisons': [dict(arm64, rid='linux-musl-arm64', acceptedSelectedBytes=True)],
            'retainedNoticeInputs': [dict(m.identity(body), file='sdk-' + member, source=m.SDK_BASE_URL + 'dotnet-sdk-10.0.401-linux-musl-arm64.tar.gz',
                                          sourceMember='./' + member) for member, body in (('LICENSE.txt', license_text), ('ThirdPartyNotices.txt', notices_text))],
            'repositorySignatureVerification': {'verifierAndTrustRootFiles': trust}}}).encode())
        self.put(directory + '/sdk-LICENSE.txt', license_text)
        self.put(directory + '/sdk-ThirdPartyNotices.txt', notices_text)
        for set_name, value in m.PIN_SETS.items():
            if 'array' in value:
                rows = ''.join('  {\n    file: "sdk/10.0.401/%s/%d.dll",\n    bytes: %d,\n    sha256: "%064x",\n  },\n' % (set_name, index, index + 1, index)
                               for index in range(value['count']))
                self.put(value['path'], ('export const %s = [\n%s] as const;\n' % (value['array'], rows)).encode())
        self.put(m.PIN_SETS['fsharp-context-core']['path'], b'assert.deepEqual(runtime.fsharpCore, {\n  bytes: 4706600,\n  sha256: "' + b'd' * 64 + b'",\n});\n')
        policy = ''.join('    {\n      file: "%s",\n      bytes: %d,\n      sha256:\n        "%s",\n    },\n' % (member, row['bytes'], row['sha256'])
                         for member, row in reversed(sorted(trust.items())))
        self.put(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'],
                 ('export const fsharpNugetPolicy = {\n  verifierPins: [\n%s  ],\n  arguments: ["nuget", "verify"],\n};\n' % policy).encode())
        for path in m.IMAGE_DOCKERFILES:
            self.put(path, ('FROM docker.io/library/node@sha256:%s AS node\nFROM %s@%s\n' % ('e' * 64, m.IMAGE_REPOSITORY, m.IMAGE_INDEX)).encode())
        for path in m.IMAGE_NON_SDK_DOCKERFILES:
            self.put(path, ('FROM %s@%s AS git\nFROM docker.io/library/ruby@sha256:%s\nCOPY --from=git /usr/bin/git /usr/bin/git\n'
                            % (m.IMAGE_REPOSITORY, m.IMAGE_INDEX, 'e' * 64)).encode())
        pins = m.repository_pin_sets(self.root)
        for row in self.record['components']['pinSets']:
            row['pinsSha256'] = m.canonical_digest(pins[row['name']])
        self.put(m.PLAN_PATH, ledger('**Open.**').encode())
        self.put(m.A02_RECORD_PATH, A02_RECONCILIATION.encode())

    def put(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def edit(self, path, old, new):
        target = self.root / path
        text = target.read_bytes()
        self.assertIn(old, text)
        target.write_bytes(text.replace(old, new, 1))

    def refused(self, pattern):
        with self.assertRaisesRegex(m.Refused, pattern):
            m.cross_check(self.record, self.root)

    def test_synthetic_repository_binds_the_record(self):
        self.assertTrue(m.cross_check(self.record, self.root))

    def close(self, a05='**Open.**'):
        # cross_check binds the record to the repository and leaves the
        # record's own consistency to check_record, so only the flags change.
        self.put(m.PLAN_PATH, ledger(a05=a05).encode())
        close_a02(self.record)
        self.record['a05Closed'] = self.record['classificationAttained'] = True

    def test_ledger_closing_a02_binds_a_closed_record(self):
        self.close()
        self.assertTrue(m.cross_check(self.record, self.root))

    def test_record_closing_a02_while_the_ledger_lists_it_open(self):
        self.close()
        self.put(m.PLAN_PATH, ledger('**Open.**').encode())
        self.refused('A02 dependency differs from the closure plan ledger')

    def test_record_keeping_a02_open_while_the_ledger_lists_it_closed(self):
        self.put(m.PLAN_PATH, ledger().encode())
        self.refused('A02 dependency differs from the closure plan ledger')

    def test_closed_a02_whose_record_lacks_this_producer_row(self):
        self.close()
        self.edit(m.A02_RECORD_PATH, b'| N8 | SDK', b'| N9 | SDK')
        self.refused('no single N8 row for SDK 10.0.401 citing')

    def test_ledger_listing_a05_closed_for_an_open_record(self):
        self.put(m.PLAN_PATH, ledger(a05='**Closed** (2026-12-07).').encode())
        close_a02(self.record)
        self.assertFalse(self.record['a05Closed'])
        self.refused('lists A05 as closed, but this record does not close it')

    def test_ledger_listing_a05_closed_for_a_closed_record(self):
        self.close(a05='**Closed** (2026-12-07).')
        self.assertTrue(m.cross_check(self.record, self.root))

    def test_assembled_record_takes_a02_from_the_repository_ledger(self):
        parts = resolve(valid_record())
        arguments = (parts['source'], parts['binary'], parts['components'], parts['notices'], parts['releaseKey']['keys'], 'gpgv (synthetic) 2.4.9',
                     parts['observedAt'])
        opened = m.assemble(*arguments, self.root, parts['sharedSource'])
        self.assertEqual((opened['a05Closed'], [row['id'] for row in opened['unresolvedInputs']]), (False, ['a02']))
        self.assertEqual(opened['requirements']['a02DependencyClosed'], m.A02_OPEN)
        self.assertFalse(m.check_record(opened)['a05Closed'])
        self.put(m.PLAN_PATH, ledger().encode())
        closed = m.assemble(*arguments, self.root, parts['sharedSource'])
        self.assertEqual((closed['a05Closed'], closed['classificationAttained'], closed['unresolvedInputs']), (True, True, []))
        self.assertEqual(closed['requirements']['a02DependencyClosed'], {'state': 'verified', 'evidence': m.A02_CLOSED_EVIDENCE})
        self.assertTrue(m.check_record(closed)['a05Closed'])

    def test_running_verifier_must_be_the_repository_copy(self):
        self.assertEqual(m.running_verifier(self.root), m.identity((DIRECTORY / 'dotnet-sdk10-attestation.py').read_bytes()))
        self.edit(m.VERIFIER_PATH, b'SCHEMA_VERSION = 1', b'SCHEMA_VERSION = 1  # changed copy')
        with self.assertRaisesRegex(m.Refused, 'Running verifier differs'):
            m.running_verifier(self.root)

    def test_stale_verifier_revision(self):
        self.record['verifier']['sha256'] = 'f' * 64
        self.refused('different verifier revision')

    def test_profile_naming_another_commit(self):
        self.edit(m.SOURCE_PROFILE_PATH, m.COMMIT.encode(), b'f' * 40)
        self.refused('Source pins differ from the SDK 10 producer profile')

    def test_profile_with_another_commit_archive(self):
        self.edit(m.SOURCE_PROFILE_PATH, m.COMMIT_ARCHIVE['sha256'].encode(), b'f' * 64)
        self.refused('Commit archive pin differs')

    def test_profile_with_another_build_argv(self):
        self.edit(m.SOURCE_PROFILE_PATH, b'--synthetic-flag', b'--other-flag')
        self.refused('Recipe argv differs')

    def test_retained_selection_of_another_archive(self):
        self.edit(m.ARM64_COMPARISON_RECORD, m.SDK_ARCHIVES['linux-musl-arm64']['sha256'].encode(), b'f' * 64)
        self.refused('Selected arm64 archive differs from the retained selection')

    def test_retained_notice_copy_changed(self):
        self.put(str(Path(m.ARM64_COMPARISON_RECORD).parent) + '/sdk-LICENSE.txt', b'synthetic license 138\n')
        self.refused('retained copy differs')

    def test_archive_notice_differing_from_the_retained_input(self):
        self.record['notices']['archives'][0]['members'][1]['sha256'] = 'f' * 64
        self.refused('differs from the retained notice input')

    def test_pins_changed_in_the_repository(self):
        path = m.PIN_SETS['dotnet-formatter-sdk']['path']
        self.edit(path, b'bytes: 137,', b'bytes: 1370,')
        self.refused('dotnet-formatter-sdk pins differ from the repository source')

    def test_pin_added_to_a_set(self):
        path = m.PIN_SETS['fsharp-format-sdk']['path']
        self.edit(path, b'] as const;', b'  {\n    file: "sdk/extra.dll",\n    bytes: 1,\n    sha256: "' + b'a' * 64 + b'",\n  },\n] as const;')
        self.refused('has 369 entries, expected 368')

    def test_pin_listed_twice_in_a_set(self):
        path = m.PIN_SETS['dotnet-formatter-sdk']['path']
        self.edit(path, b'dotnet-formatter-sdk/1.dll', b'dotnet-formatter-sdk/0.dll')
        self.refused('lists a member twice')

    def test_trust_root_pins_removed(self):
        self.edit(m.ARM64_COMPARISON_RECORD, b'verifierAndTrustRootFiles', b'otherFiles')
        self.refused('nuget-verifier-and-trust-roots is missing')

    def test_retained_selection_no_longer_accepted(self):
        self.edit(m.ARM64_COMPARISON_RECORD, b'"acceptedSelectedBytes": true', b'"acceptedSelectedBytes": false')
        self.refused('Retained arm64 SDK selection is missing')

    def test_policy_pins_differing_from_the_retained_trust_roots(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'bytes: 101,', b'bytes: 1010,')
        self.refused('live F# NuGet verifier policy pins differ from the retained')

    def test_policy_pins_naming_another_member(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'T0.pem', b'T9.pem')
        self.refused('live F# NuGet verifier policy pins differ from the retained')

    def test_policy_pins_missing(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'verifierPins: [', b'otherPins: [')
        self.refused('Pin array verifierPins is missing')

    def test_policy_pin_block_not_closed(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  ],\n  arguments: ["nuget", "verify"],\n', b'')
        self.refused('Pin source object fsharpNugetPolicy is not closed')

    def test_policy_pin_block_closed_early_by_a_later_list(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  ],\n  arguments', b'  arguments')
        self.refused('Pin source object fsharpNugetPolicy is not closed')

    def test_policy_pins_replaced_by_an_expression_beside_a_commented_array(self):
        path = m.PIN_SETS['fsharp-nuget-verifier-policy']['path']
        self.edit(path, b'  verifierPins: [', b'  verifierPins: selectedPins,\n  /* verifierPins: [')
        self.edit(path, b'  ],\n  arguments', b'  ], */\n  arguments')
        self.refused('Pin array verifierPins is not a literal array')

    def test_policy_pins_only_in_a_block_comment(self):
        path = m.PIN_SETS['fsharp-nuget-verifier-policy']['path']
        self.edit(path, b'  verifierPins: [', b'  /*\n  verifierPins: [')
        self.edit(path, b'  ],\n  arguments', b'  ],\n  */\n  arguments')
        self.refused('Pin array verifierPins is missing or repeated')

    def test_policy_pins_on_a_line_comment(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  verifierPins: [', b'  // verifierPins: [')
        self.refused('Pin array verifierPins is missing or repeated')

    def test_policy_pins_belonging_to_another_object(self):
        path = m.PIN_SETS['fsharp-nuget-verifier-policy']['path']
        self.edit(path, b'export const fsharpNugetPolicy = {\n', b'export const fsharpNugetPolicy = {};\nexport const otherPolicy = {\n')
        self.refused('Pin array verifierPins is missing or repeated')

    def test_policy_pins_moved_to_a_helper_after_the_policy(self):
        path = m.PIN_SETS['fsharp-nuget-verifier-policy']['path']
        self.edit(path, b'  verifierPins: [', b'  verifierPins: selectedPins,\n};\nconst helper = {\n  verifierPins: [')
        self.refused('Pin array verifierPins is not a literal array')

    def test_policy_pins_in_a_nested_object(self):
        path = m.PIN_SETS['fsharp-nuget-verifier-policy']['path']
        self.edit(path, b'  verifierPins: [', b'  nested: { verifierPins: [')
        self.edit(path, b'  ],\n  arguments', b'  ] },\n  arguments')
        self.refused('Pin array verifierPins is missing or repeated')

    def test_policy_pins_overridden_later_in_the_object(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  arguments:', b'  verifierPins: selectedPins,\n  arguments:')
        self.refused('Pin array verifierPins is missing or repeated')

    def test_policy_spreading_another_object(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  arguments:', b'  ...overrides,\n  arguments:')
        self.refused('Pin source object fsharpNugetPolicy spreads another value')

    def test_policy_with_a_closed_comment_before_the_pins_is_accepted(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  verifierPins: [', b'  /* verifierPins: [old] */\n  verifierPins: [')
        self.assertTrue(m.cross_check(self.record, self.root))

    def test_section_rows_differing_from_the_retained_copy(self):
        self.record['notices']['archives'][1]['members'][1]['inputSections'][1]['line'] = 4
        self.refused('ThirdPartyNotices.txt section rows differ from the retained copy')

    def test_heading_only_lines_differing_from_the_retained_copy(self):
        self.record['notices']['archives'][0]['members'][1]['headingOnlyLines'] = []
        self.refused('ThirdPartyNotices.txt section rows differ from the retained copy')

    def test_section_rows_of_another_file(self):
        self.record['notices']['archives'][1]['members'][1]['sha256'] = 'f' * 64
        self.refused('section rows belong to another file than the retained copy')

    def test_retained_section_rows_are_accepted(self):
        self.assertEqual([row['title'] for row in self.record['notices']['archives'][0]['members'][1]['inputSections']],
                         ['(preamble)', 'License notice for Alpha'])
        self.assertEqual(self.record['notices']['archives'][0]['members'][1]['headingOnlyLines'][0]['line'], 8)
        self.assertTrue(m.cross_check(self.record, self.root))

    def test_pin_array_not_closed(self):
        self.edit(m.PIN_SETS['dotnet-formatter-sdk']['path'], b'] as const;', b'];')
        self.refused('Pin array dotnetFormatterSdkPins is not closed')

    def test_policy_pin_added(self):
        self.edit(m.PIN_SETS['fsharp-nuget-verifier-policy']['path'], b'  ],\n',
                  b'    {\n      file: "sdk/extra.pem",\n      bytes: 1,\n      sha256: "' + b'a' * 64 + b'",\n    },\n  ],\n')
        self.refused('fsharp-nuget-verifier-policy has 4 entries, expected 3')

    def test_fsharp_core_pin_removed(self):
        self.put(m.PIN_SETS['fsharp-context-core']['path'], b'// no pin\n')
        self.refused('F# context core library pin is missing')

    def test_unlisted_dockerfile_using_the_image(self):
        self.put('scripts/extra-tools.Dockerfile', ('FROM %s@%s\n' % (m.IMAGE_REPOSITORY, m.IMAGE_INDEX)).encode())
        self.refused('differ from the listed consumers')

    def test_non_sdk_consumer_copying_sdk_files(self):
        path = m.IMAGE_NON_SDK_DOCKERFILES[0]
        self.edit(path, b'COPY --from=git /usr/bin/git /usr/bin/git', b'COPY --from=git /usr/share/dotnet /usr/share/dotnet')
        self.refused('copies SDK files but is not listed as an SDK consumer')

    def test_image_consumer_list_without_the_non_sdk_consumer(self):
        record = self.record
        record['components']['images']['nonSdkDockerfiles'] = []
        with self.assertRaisesRegex(m.Refused, 'Image index or consumer list differs'):
            m.check_record(record)

    def test_unrelated_dockerfile_is_ignored(self):
        self.put('scripts/other-tools.Dockerfile', b'FROM docker.io/library/alpine@sha256:' + b'a' * 64 + b'\n')
        self.assertTrue(m.cross_check(self.record, self.root))

    def test_dockerfile_naming_the_image_outside_its_from_line(self):
        path = m.IMAGE_DOCKERFILES[2]
        self.put(path, ('# formerly %s@%s\nFROM %s@sha256:%s\n' % (m.IMAGE_REPOSITORY, m.IMAGE_INDEX, m.IMAGE_REPOSITORY, 'f' * 64)).encode())
        self.refused('does not use the pinned SDK image index')

    def test_listed_dockerfile_switched_to_another_image(self):
        self.edit(m.IMAGE_DOCKERFILES[2], m.IMAGE_INDEX.encode(), b'sha256:' + b'f' * 64)
        self.refused('differ from the listed consumers')


class CommandControls(unittest.TestCase):
    def test_operator_steps_need_explicit_trust(self):
        stderr = io.StringIO()
        previous, sys.stderr = sys.stderr, stderr
        try:
            code = m.main(['acquire', '--output', '/nonexistent/dotnet-sdk10'])
        finally:
            sys.stderr = previous
        self.assertEqual(code, 2)
        self.assertIn('need --operator-trust-execution', stderr.getvalue())


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]] + sys.argv[2:], verbosity=1)
