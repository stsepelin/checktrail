"""Synthetic controls for the Temurin consumed-binary publisher-signature verifier and record check.

Every record, archive, layer and repository here is built in memory or in a
temporary directory. No network, gpgv, java or project code runs. The first
argument names the directory holding temurin-attestation.py (and the helper
module it loads), so a changed copy can be tested.
"""
import copy
import gzip
import hashlib
import importlib.util
import inspect
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest

DIRECTORY = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location('temurin_attestation', DIRECTORY / 'temurin-attestation.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

PRIMARY = m.KEY['primaryFingerprint']
SUBKEY = m.KEY['subkeyFingerprints'][0]
OTHER = '0123456789ABCDEF0123456789ABCDEF01234567'
SIGNED_AT = '2026-07-22T07:17:24Z'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def validsig(signer=PRIMARY, primary=PRIMARY, created=SIGNED_AT):
    return {'result': 'VALIDSIG', 'exitCode': 0, 'signingFingerprint': signer, 'primaryFingerprint': primary, 'createdAt': created}


def badsig():
    return {'result': 'BADSIG', 'exitCode': 1, 'keyId': PRIMARY[-16:]}


def signature(digest='7c' * 32, signer=PRIMARY):
    return {'bytes': 310, 'sha256': digest, 'releaseAssetDigest': 'sha256:' + digest, 'fingerprintAsserted': True,
            'facts': {'armored': False, 'createdAt': SIGNED_AT, 'issuerKeyId': signer[-16:], 'issuerFingerprint': signer,
                      'hashAlgorithm': 10, 'publicKeyAlgorithm': 1, 'signatureType': 0},
            'gpgv': validsig(signer)}


def archive_row(archive_id):
    spec = m.ARCHIVES[archive_id]
    source = m.SOURCE_RECORDS[spec['row']]
    row = {
        'id': archive_id, 'row': spec['row'], 'role': spec['role'], 'release': spec['release'],
        'releasePublishedAt': m.RELEASES[spec['release']]['publishedAt'], 'name': spec['name'], 'url': m.asset_url(archive_id, spec['name']),
        'bytes': spec['bytes'], 'sha256': spec['sha256'], 'releaseAssetDigest': 'sha256:' + spec['sha256'],
        'checksumFile': {'sha256': spec['sha256'], 'matches': True, 'signed': False},
        'publisherMetadata': {'name': spec['name'] + '.json', 'bytes': 31362, 'sha256': '2c' * 32, 'releaseAssetDigest': 'sha256:' + '2c' * 32, 'signed': False},
        'summary': copy.deepcopy(SUMMARY),
        'root': spec['root'],
        'releaseFile': {'bytes': 1605, 'sha256': '8d' * 32, 'fields': {'BUILD_SOURCE': 'git:' + m.RECIPE['commit'],
                                                                          'SOURCE': '.:git:' + source['commit'][:12]}},
        'signature': dict(signature(), url=m.asset_url(archive_id, spec['name']) + '.sig',
                          mutationControl={'changed': badsig(), 'restored': validsig()}),
        'sbom': {'name': spec['sbom'], 'recordedNotRequired': True, 'file': {'bytes': 171853, 'sha256': '89' * 32},
                 'signature': signature('0d' * 32)},
        'publisherSignatureVerified': True,
    }
    return row


def notices(archive_id):
    rows = [{'member': name, 'bytes': 1605 if name == 'release' else 2400, 'sha256': '8d' * 32 if name == 'release' else sha(name.encode())}
            for name in m.REQUIRED_NOTICES[archive_id]]
    if 'jdk25' in archive_id:
        rows.append({'member': 'legal/java.desktop/LICENSE', 'symlink': '../java.base/LICENSE'})
    rows.sort(key=lambda row: row['member'])
    return {'archive': archive_id, 'members': rows, 'legalMembers': sum(1 for row in rows if row['member'].startswith('legal/'))}


def variant(platform):
    spec = m.IMAGE_PLATFORMS[platform]
    return {'platform': platform, 'manifest': spec['manifest'], 'config': CONFIGS[platform], 'archive': spec['archive'],
            'layers': copy.deepcopy(LAYERS[platform]),
            'imageRoot': '/opt/java/openjdk', 'javaVersionEnv': 'jdk-25.0.4+7', 'archiveMembersCompared': 126, 'identical': 125,
            'differing': [], 'absentFromImage': ['lib/src.zip'], 'imageOnly': [], 'recipeNamesArchive': True, 'recipeRemovalObserved': True,
            'recipeRemoved': ['lib/src.zip'], 'viewSha256': '1c' * 32}


# Synthetic inventories and layer chains; the verifier's pins are replaced by theirs, as the
# real pins describe downloaded bytes these controls never read.
SUMMARY = {'entries': 137, 'byType': {'directory': 11, 'file': 113, 'symlink': 13}, 'manifestSha256': '5d' * 32}
LAYERS = {platform: [{'digest': 'sha256:%064x' % (1370 + index), 'bytes': 1370 + index, 'diffId': 'sha256:%064x' % (2740 + index)}
                     for index in range(count)] for platform, count in (('amd64', 3), ('arm64', 2))}
CONFIGS = {'amd64': 'sha256:' + '3e' * 32, 'arm64': 'sha256:' + '4f' * 32}
for _platform, _spec in m.IMAGE_PLATFORMS.items():
    _spec.update(config=CONFIGS[_platform], layers=len(LAYERS[_platform]), layerChainSha256=m.canonical_digest(LAYERS[_platform]))
for _archive in m.ARCHIVES:
    m.ARCHIVES[_archive]['summary'] = copy.deepcopy(SUMMARY)
    _rows = notices(_archive)['members']
    m.ARCHIVES[_archive]['notices'] = {'count': len(_rows), 'sha256': m.canonical_digest(_rows)}
INDEX_RAW = b'{"manifests":[{"digest":"sha256:%064x"}],"schemaVersion":2}' % 1370


def record():
    value = {
        'schemaVersion': m.SCHEMA_VERSION, 'profile': m.PROFILE, 'verifier': {'path': m.VERIFIER_PATH, 'bytes': 1, 'sha256': '0' * 64},
        'helper': {'path': m.HELPER_PATH, 'bytes': 1, 'sha256': '0' * 64}, 'verifiedAt': '2026-12-03T10:15:00Z',
        'classification': 'source-built', 'classificationReason': m.CLASSIFICATION_REASON, 'consumedBinaryJoin': 'publisher-signature',
        'publisherAttestedClassificationClaimed': False, 'newSourceBuildClaimed': False, 'reproductionClaimed': False,
        'historicalByteEqualityClaimed': False, 'gateAComplete': False,
        'operatorExecution': {'programsRun': ['gpgv'], 'gpgv': 'gpgv (GnuPG) 2.4.9', 'javaOrProjectCodeExecuted': False,
                              'describedAsSandboxed': False, 'archivesExtractedToDisk': False},
        'key': {'url': m.KEY['url'], 'file': dict(m.KEY_FILE), 'primaryFingerprint': PRIMARY, 'subkeyFingerprints': [SUBKEY],
                'keys': [{'primaryFingerprint': PRIMARY, 'subkeyFingerprints': [SUBKEY], 'userIds': [], 'createdAt': '2021-11-16T14:16:20Z'}],
                'fingerprintAsserted': True,
                'crossSources': [{'url': url, 'file': {'bytes': 1301, 'sha256': '4e' * 32}, 'primaryFingerprints': [PRIMARY],
                                  'subkeyFingerprints': [SUBKEY], 'usedAsKeyring': False} for url in m.KEY_CROSS_SOURCES]},
        'archives': [archive_row(archive_id) for archive_id in sorted(m.ARCHIVES)],
        'source': [{'row': name, 'release': s['release'], 'repository': s['sourceRepository'], 'tag': s['tag'], 'commit': s['commit'],
                    'recipe': dict(m.RECIPE), 'record': {'path': s['path'], 'bytes': 1, 'sha256': '0' * 64}}
                   for name, s in sorted(m.SOURCE_RECORDS.items())],
        'pins': [{'name': name, 'path': s['path'], 'archive': s['archive'], 'pins': s['count'], 'matched': s['count'], 'missing': [],
                  'differing': [], 'pinsSha256': '6a' * 32} for name, s in sorted(m.PIN_SETS.items())],
        'notices': [notices(archive_id) for archive_id in sorted(m.ARCHIVES)],
        'image': {'repository': m.IMAGE_REPOSITORY, 'index': m.IMAGE_INDEX, 'indexFile': {'bytes': 2371, 'sha256': m.IMAGE_INDEX[7:]}, 'dockerfiles': ['scripts/synthetic-tools.Dockerfile'],
                  'variants': [variant(platform) for platform in sorted(m.IMAGE_PLATFORMS)]},
        'privateReceipts': [{'file': name, 'bytes': 4959 + index, 'sha256': '%02x' % (0x9f - index) * 32} for index, name in enumerate(m.PRIVATE_RECEIPTS)],
        'remainingRowObligations': list(m.REMAINING_ROW_OBLIGATIONS),
    }
    m.finish(value)
    return value


def archive_of(value, archive_id):
    return [row for row in value['archives'] if row['id'] == archive_id][0]


def variant_of(value, platform):
    return [row for row in value['image']['variants'] if row['platform'] == platform][0]


class RecordChecks(unittest.TestCase):
    def refused(self, value, pattern):
        with self.assertRaisesRegex(m.Refused, pattern):
            m.check_record(value)

    def test_valid_synthetic_record_joins_the_consumed_binaries(self):
        summary = m.check_record(record())
        self.assertTrue(summary['consumedBinaryEdgesJoined'])
        self.assertEqual(summary['archivesSigned'], 3)
        self.assertEqual(summary['unresolved'], 0)

    def test_signing_subkey_is_a_valid_near_miss(self):
        value = record()
        row = archive_of(value, 'jdk8-aarch64-linux')
        row['signature'] = dict(row['signature'], **signature(signer=SUBKEY))
        row['signature']['gpgv'] = validsig(signer=SUBKEY)
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_publisher_attested_classification_is_refused(self):
        value = record()
        value['publisherAttestedClassificationClaimed'] = True
        self.refused(value, 'section 2a eligibility')
        value = record()
        value['classification'] = 'publisher-attested'
        self.refused(value, 'source-built classification')

    def test_gate_a_and_build_overclaims_are_refused(self):
        for claim in ('gateAComplete', 'newSourceBuildClaimed', 'reproductionClaimed', 'historicalByteEqualityClaimed'):
            value = record()
            value[claim] = True
            self.refused(value, 'cannot claim ' + claim)

    def test_other_join_route_is_refused(self):
        value = record()
        value['consumedBinaryJoin'] = 'byte-equality'
        self.refused(value, 'another route')

    def test_project_code_execution_is_refused(self):
        value = record()
        value['operatorExecution']['javaOrProjectCodeExecuted'] = True
        self.refused(value, 'more than gpgv')
        value = record()
        value['operatorExecution']['programsRun'] = ['gpgv', 'java']
        self.refused(value, 'more than gpgv')

    def test_wrong_key_fingerprint_is_refused(self):
        value = record()
        value['key']['primaryFingerprint'] = OTHER
        self.refused(value, 'Key fingerprints differ')
        value = record()
        value['key']['keys'].append({'primaryFingerprint': OTHER, 'subkeyFingerprints': []})
        self.refused(value, 'another primary key')
        value = record()
        value['key']['file']['sha256'] = '13' * 32
        self.refused(value, 'Key source differs')

    def test_unasserted_fingerprint_is_refused(self):
        value = record()
        value['key']['fingerprintAsserted'] = False
        self.refused(value, 'recorded but not asserted')

    def test_cross_source_naming_another_key_is_refused(self):
        value = record()
        value['key']['crossSources'][1]['primaryFingerprints'] = [OTHER]
        self.refused(value, 'cross-check source names another key')
        value = record()
        value['key']['crossSources'][0]['usedAsKeyring'] = True
        self.refused(value, 'cross-check source names another key')

    def test_signature_by_another_key_is_refused(self):
        value = record()
        row = archive_of(value, 'jdk25-x64-alpine')
        row['signature']['gpgv'] = validsig(signer=OTHER, primary=OTHER)
        row['signature']['facts'].update(issuerKeyId=OTHER[-16:], issuerFingerprint=OTHER)
        row['publisherSignatureVerified'] = False
        m.finish(value)
        self.refused(value, 'does not name the pinned publisher key')

    def test_pinned_subkey_under_another_primary_is_refused(self):
        value = record()
        row = archive_of(value, 'jdk25-aarch64-alpine')
        row['signature'] = dict(row['signature'], **signature(signer=SUBKEY))
        row['signature']['gpgv'] = validsig(signer=SUBKEY, primary=OTHER)
        self.refused(value, 'does not name the pinned publisher key')

    def test_unpinned_subkey_of_pinned_primary_is_refused(self):
        value = record()
        row = archive_of(value, 'jdk25-x64-alpine')
        row['signature'] = dict(row['signature'], **signature(signer=OTHER))
        row['signature']['gpgv'] = validsig(signer=OTHER, primary=PRIMARY)
        self.refused(value, 'does not name the pinned publisher key')

    def test_self_consistent_sbom_signer_outside_the_pinned_key_is_refused(self):
        value = record()
        sbom = archive_of(value, 'jdk8-aarch64-linux')['sbom']
        sbom['signature'] = signature('0d' * 32, signer=OTHER)
        sbom['signature']['gpgv'] = validsig(signer=OTHER, primary=OTHER)
        self.refused(value, 'SBOM: a valid signature does not name the pinned publisher key')

    def test_unverified_sbom_stays_optional(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['sbom']['signature']['gpgv'] = {'result': 'ERRSIG', 'exitCode': 2, 'keyId': OTHER[-16:]}
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_badsig_and_errsig_are_not_verifications(self):
        for status in (badsig(), {'result': 'ERRSIG', 'exitCode': 2, 'keyId': PRIMARY[-16:]}):
            value = record()
            row = archive_of(value, 'jdk8-aarch64-linux')
            row['signature']['gpgv'] = status
            row['publisherSignatureVerified'] = False
            m.finish(value)
            self.assertFalse(m.check_record(value)['consumedBinaryEdgesJoined'])
            self.assertEqual(value['unresolvedInputs'], [{'id': 'signature:jdk8-aarch64-linux', 'reason': 'Check failed; see the matching evidence row.'}])

    def test_badsig_with_exit_zero_is_refused(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['signature']['gpgv'] = dict(badsig(), exitCode=0)
        self.refused(value, 'cannot have gpgv exit 0')

    def test_validsig_with_nonzero_exit_is_refused(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['signature']['gpgv']['exitCode'] = 2
        self.refused(value, 'needs gpgv exit 0')

    def test_issuer_mismatch_is_refused(self):
        value = record()
        archive_of(value, 'jdk25-aarch64-alpine')['signature']['facts']['issuerKeyId'] = OTHER[-16:]
        self.refused(value, 'issuer differs from the verifying key')
        value = record()
        archive_of(value, 'jdk25-aarch64-alpine')['signature']['facts']['issuerFingerprint'] = OTHER
        self.refused(value, 'issuer fingerprint differs')

    def test_signature_time_disagreement_is_refused(self):
        value = record()
        archive_of(value, 'jdk25-aarch64-alpine')['signature']['gpgv']['createdAt'] = '2026-07-23T00:00:00Z'
        self.refused(value, 'disagree on the signature time')

    def test_signature_asset_digest_mismatch_is_refused(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['signature']['releaseAssetDigest'] = 'sha256:' + '1f' * 32
        self.refused(value, 'differs from its release asset digest')

    def test_mutation_control_that_still_verifies_is_refused(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['signature']['mutationControl']['changed'] = validsig()
        self.refused(value, 'signature state differs from its gpgv evidence')

    def test_size_and_hash_tamper_is_unresolved(self):
        for field, tampered in (('bytes', 102617392), ('sha256', '58' * 32)):
            value = record()
            row = archive_of(value, 'jdk8-aarch64-linux')
            row[field] = tampered
            row['checksumFile']['matches'] = row['checksumFile']['sha256'] == row['sha256']
            self.refused(value, 'Requirement consumedArchivesPinnedBySizeAndSha256 state differs')
            m.finish(value)
            self.assertFalse(m.check_record(value)['consumedBinaryEdgesJoined'])
            self.assertIn('archive:jdk8-aarch64-linux', [item['id'] for item in value['unresolvedInputs']])

    def test_archive_url_change_is_refused(self):
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['url'] = 'https://example.invalid/jdk.tar.gz'
        self.refused(value, 'identity differs')

    def test_inconsistent_checksum_comparison_is_refused(self):
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['checksumFile']['sha256'] = '99' * 32
        self.refused(value, 'checksum comparison is inconsistent')

    def test_signed_metadata_claim_is_refused(self):
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['publisherMetadata']['signed'] = True
        self.refused(value, 'carries no signature')

    def test_missing_image_file_is_unresolved(self):
        value = record()
        row = variant_of(value, 'arm64')
        row['absentFromImage'] = ['lib/src.zip', 'bin/jwebserver']
        row['identical'] -= 1
        self.refused(value, 'Requirement consumedFilesMatchSignedArchives state differs')
        m.finish(value)
        self.assertIn('image:arm64', [item['id'] for item in value['unresolvedInputs']])
        self.assertFalse(value['consumedBinaryEdgesJoined'])

    def test_extra_image_file_is_unresolved(self):
        value = record()
        variant_of(value, 'amd64')['imageOnly'] = ['lib/security/cacerts.extra']
        self.refused(value, 'Requirement consumedFilesMatchSignedArchives state differs')
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['image:amd64'])

    def test_differing_image_file_is_unresolved(self):
        value = record()
        row = variant_of(value, 'amd64')
        row['differing'] = ['lib/modules']
        row['identical'] -= 1
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['image:amd64'])

    def test_removal_without_recipe_statement_is_unresolved(self):
        value = record()
        variant_of(value, 'arm64')['recipeRemovalObserved'] = False
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['image:arm64'])

    def test_image_recipe_naming_another_archive_is_unresolved(self):
        value = record()
        variant_of(value, 'arm64')['recipeNamesArchive'] = False
        self.refused(value, 'Requirement consumedFilesMatchSignedArchives state differs')
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['image:arm64'])

    def test_comparison_counts_must_cover_the_archive(self):
        value = record()
        variant_of(value, 'arm64')['archiveMembersCompared'] = 125
        self.refused(value, 'comparison counts are inconsistent')
        value = record()
        variant_of(value, 'arm64')['archiveMembersCompared'] = 127
        variant_of(value, 'arm64')['identical'] = 126
        self.refused(value, 'does not cover every archive member')

    def test_archive_inventory_must_equal_its_pin(self):
        value = record()
        archive_of(value, 'jdk25-aarch64-alpine')['summary']['byType']['file'] = 114
        archive_of(value, 'jdk25-aarch64-alpine')['summary']['entries'] = 138
        self.refused(value, 'inventory differs from its pin')

    def test_empty_layer_list_is_refused(self):
        value = record()
        variant_of(value, 'amd64')['layers'] = []
        self.refused(value, 'layer list is empty or truncated')

    def test_truncated_layer_list_is_refused(self):
        value = record()
        variant_of(value, 'amd64')['layers'] = variant_of(value, 'amd64')['layers'][:2]
        self.refused(value, 'layer list is empty or truncated')

    def test_reordered_or_changed_layers_are_refused(self):
        value = record()
        variant_of(value, 'amd64')['layers'].reverse()
        self.refused(value, 'layer chain differs from its pinned manifest and config')
        value = record()
        variant_of(value, 'arm64')['layers'][1]['diffId'] = 'sha256:' + '9a' * 32
        self.refused(value, 'layer chain differs from its pinned manifest and config')

    def test_malformed_layer_row_is_refused(self):
        value = record()
        variant_of(value, 'arm64')['layers'][0]['bytes'] = 0
        self.refused(value, 'layer row is malformed')

    def test_changed_config_is_refused(self):
        value = record()
        variant_of(value, 'arm64')['config'] = CONFIGS['amd64']
        self.refused(value, 'config differs from its pin')

    def test_layer_rows_with_reordered_keys_are_a_valid_near_miss(self):
        value = record()
        variant_of(value, 'amd64')['layers'] = [dict(reversed(list(layer.items()))) for layer in LAYERS['amd64']]
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_index_bytes_must_match_the_pinned_digest(self):
        value = record()
        value['image']['indexFile']['sha256'] = '54' * 32
        self.refused(value, 'Image index bytes differ')

    def test_truncated_notice_inventory_is_refused(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk25-x64-alpine'][0]
        rows['members'] = [row for row in rows['members'] if row['member'] in m.REQUIRED_NOTICES['jdk25-x64-alpine']]
        rows['legalMembers'] = sum(1 for row in rows['members'] if row['member'].startswith('legal/'))
        self.refused(value, 'differs from the complete pinned inventory')

    def test_changed_notice_identity_or_link_target_is_refused(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk8-aarch64-linux'][0]
        [row for row in rows['members'] if row['member'] == 'LICENSE'][0]['sha256'] = '4c' * 32
        self.refused(value, 'differs from the complete pinned inventory')
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk25-aarch64-alpine'][0]
        [row for row in rows['members'] if 'symlink' in row][0]['symlink'] = '../java.sql/LICENSE'
        self.refused(value, 'differs from the complete pinned inventory')

    def test_malformed_notice_rows_are_refused(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk8-aarch64-linux'][0]
        del [row for row in rows['members'] if row['member'] == 'NOTICE'][0]['sha256']
        self.refused(value, 'notice file row is malformed')
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk25-aarch64-alpine'][0]
        [row for row in rows['members'] if 'symlink' in row][0]['symlink'] = '/etc/LICENSE'
        self.refused(value, 'notice link row is malformed')

    def test_notice_rows_with_reordered_keys_are_a_valid_near_miss(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk8-aarch64-linux'][0]
        rows['members'] = [dict(reversed(list(row.items()))) for row in rows['members']]
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_image_naming_another_release_is_refused(self):
        value = record()
        variant_of(value, 'amd64')['javaVersionEnv'] = 'jdk-25.0.3+9'
        self.refused(value, 'another JDK release')

    def test_pin_mismatch_is_unresolved(self):
        value = record()
        row = [row for row in value['pins'] if row['name'] == 'jdk25-toolchain'][0]
        row['matched'] = 3
        row['differing'] = ['lib/modules']
        self.refused(value, 'Requirement consumedFilesMatchSignedArchives state differs')
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['pins:jdk25-toolchain'])

    def test_pin_counts_must_add_up(self):
        value = record()
        [row for row in value['pins'] if row['name'] == 'jdk8-scala-asm-compiler'][0]['matched'] = 5
        self.refused(value, 'pin outcome counts are inconsistent')

    def test_source_release_drift_is_unresolved(self):
        value = record()
        archive_of(value, 'jdk8-aarch64-linux')['releaseFile']['fields']['SOURCE'] = '.:git:aaaaaaaaaaaa+'
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['source'])
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['releaseFile']['fields']['BUILD_SOURCE'] = 'git:' + 'b' * 40
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['source'])

    def test_jdk8_publisher_dirty_suffix_is_a_valid_near_miss(self):
        value = record()
        fields = archive_of(value, 'jdk8-aarch64-linux')['releaseFile']['fields']
        fields['SOURCE'] = fields['SOURCE'] + '+'
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_missing_required_notice_is_unresolved(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk8-aarch64-linux'][0]
        rows['members'] = [row for row in rows['members'] if row['member'] != 'THIRD_PARTY_README']
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['notices'])

    def test_required_notice_as_symlink_only_is_unresolved(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk25-x64-alpine'][0]
        rows['members'] = [{'member': 'legal/java.base/LICENSE', 'symlink': '../java.desktop/LICENSE'} if row['member'] == 'legal/java.base/LICENSE' else row
                           for row in rows['members']]
        m.finish(value)
        self.assertEqual([item['id'] for item in value['unresolvedInputs']], ['notices'])

    def test_notice_inventory_must_hold_only_notices(self):
        value = record()
        rows = [row for row in value['notices'] if row['archive'] == 'jdk8-aarch64-linux'][0]
        rows['members'].append({'member': 'lib/tools.jar', 'bytes': 1, 'sha256': '00' * 32})
        self.refused(value, 'not a sorted notice set')

    def test_release_file_must_match_its_notice_row(self):
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['releaseFile']['sha256'] = 'e4' * 32
        self.refused(value, 'release file differs from the notice inventory')

    def test_closure_flag_with_unresolved_inputs_is_refused(self):
        value = record()
        variant_of(value, 'amd64')['imageOnly'] = ['bin/extra']
        m.finish(value)
        value['consumedBinaryEdgesJoined'] = True
        self.refused(value, 'consumedBinaryEdgesJoined must be true only')

    def test_unresolved_list_must_equal_failed_checks(self):
        value = record()
        value['unresolvedInputs'] = [{'id': 'notices', 'reason': 'invented'}]
        value['consumedBinaryEdgesJoined'] = False
        self.refused(value, 'Unresolved inputs differ from the failed checks')
        value = record()
        variant_of(value, 'amd64')['imageOnly'] = ['bin/extra']
        m.finish(value)
        value['unresolvedInputs'].append(dict(value['unresolvedInputs'][0]))
        self.refused(value, 'Unresolved inputs differ')

    def test_requirement_state_must_follow_evidence(self):
        value = record()
        value['requirements']['noticeInventoryRecorded'] = {'state': 'not-verified', 'reason': 'synthetic'}
        self.refused(value, 'Requirement noticeInventoryRecorded state differs')

    def test_remaining_row_obligations_cannot_be_dropped(self):
        value = record()
        value['remainingRowObligations'] = value['remainingRowObligations'][:1]
        self.refused(value, 'Remaining row obligations differ')

    def test_unbound_private_receipts_are_refused(self):
        value = record()
        value['privateReceipts'] = []
        self.refused(value, 'Private receipts are not bound')
        value = record()
        value['privateReceipts'][0]['sha256'] = 'not-a-digest'
        self.refused(value, 'Private receipt without an identity')

    def test_each_private_receipt_is_bound_exactly_once(self):
        value = record()
        value['privateReceipts'] = value['privateReceipts'][:1]
        self.refused(value, 'exactly one identity for each file')
        value = record()
        value['privateReceipts'].append(dict(value['privateReceipts'][0]))
        self.refused(value, 'exactly one identity for each file')
        value = record()
        value['privateReceipts'][3]['file'] = 'other-log.json'
        self.refused(value, 'exactly one identity for each file')

    def test_private_receipt_sizes_and_digests_are_not_pinned(self):
        value = record()
        value['privateReceipts'][2].update(bytes=234228, sha256='3d' * 32)
        self.assertTrue(m.check_record(value)['consumedBinaryEdgesJoined'])

    def test_sbom_must_stay_optional(self):
        value = record()
        archive_of(value, 'jdk25-x64-alpine')['sbom']['recordedNotRequired'] = False
        self.refused(value, 'SBOM differs')


# --------------------------------------------------------- data helpers

def tar_gz(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w:gz', format=tarfile.PAX_FORMAT) as archive:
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


class DataHelpers(unittest.TestCase):
    def test_notice_inventory_covers_files_and_symlinks_at_any_depth(self):
        entries = {'LICENSE': {'type': 'file', 'bytes': 19274, 'sha256': '4b' * 32}, 'jre/THIRD_PARTY_README': {'type': 'file', 'bytes': 9, 'sha256': '6e' * 32},
                   'legal/java.sql/LICENSE': {'type': 'symlink', 'linkname': '../java.base/LICENSE'}, 'legal': {'type': 'directory'},
                   'bin/java': {'type': 'file', 'bytes': 12672, 'sha256': 'bf' * 32}, 'release': {'type': 'file', 'bytes': 486, 'sha256': 'd0' * 32}}
        names = [row['member'] for row in m.notice_inventory(entries)]
        self.assertEqual(names, ['LICENSE', 'jre/THIRD_PARTY_README', 'legal/java.sql/LICENSE', 'release'])

    def test_notice_inventory_refuses_a_hardlinked_notice(self):
        with self.assertRaisesRegex(m.Refused, 'unexpected type'):
            m.notice_inventory({'NOTICE': {'type': 'hardlink', 'linkname': 'LICENSE'}})

    def test_compare_view_reports_missing_extra_and_differing(self):
        entries = {'bin/java': {'type': 'file', 'bytes': 12672, 'sha256': 'bf' * 32}, 'lib/src.zip': {'type': 'file', 'bytes': 9, 'sha256': '11' * 32},
                   'lib/modules': {'type': 'file', 'bytes': 145699541, 'sha256': '8e' * 32}, 'legal': {'type': 'directory'},
                   'legal/x/LICENSE': {'type': 'symlink', 'linkname': '../y/LICENSE'}}
        view = {'bin/java': {'type': 'file', 'bytes': 12672, 'sha256': 'bf' * 32}, 'lib/modules': {'type': 'file', 'bytes': 145699541, 'sha256': '8f' * 32},
                'legal/x/LICENSE': {'type': 'symlink', 'linkname': '../y/LICENSE'}, 'lib/extra.so': {'type': 'file', 'bytes': 1, 'sha256': '22' * 32}}
        result = m.compare_view(view, entries)
        self.assertEqual(result['identical'], 2)
        self.assertEqual(result['differing'], ['lib/modules'])
        self.assertEqual(result['absentFromImage'], ['lib/src.zip'])
        self.assertEqual(result['imageOnly'], ['lib/extra.so'])
        self.assertEqual(result['archiveMembersCompared'], 4)

    def test_match_pins_checks_size_when_pinned(self):
        entries = {'bin/java': {'type': 'file', 'bytes': 12672, 'sha256': 'bf' * 32}}
        self.assertEqual(m.match_pins({'bin/java': {'bytes': 12672, 'sha256': 'bf' * 32}}, entries)['matched'], 1)
        self.assertEqual(m.match_pins({'bin/java': {'bytes': 12673, 'sha256': 'bf' * 32}}, entries)['differing'], ['bin/java'])
        self.assertEqual(m.match_pins({'bin/java': {'sha256': 'bf' * 32}}, entries)['matched'], 1)
        self.assertEqual(m.match_pins({'bin/javac': {'sha256': 'bf' * 32}}, entries)['missing'], ['bin/javac'])

    def test_release_fields_keep_only_identity_keys(self):
        raw = b'JAVA_VERSION="25.0.4"\nOS_ARCH="aarch64"\nSOURCE=".:git:a2ce02c38bc9"\nMODULES="java.base java.sql"\n'
        self.assertEqual(m.release_fields(raw), {'JAVA_VERSION': '25.0.4', 'OS_ARCH': 'aarch64', 'SOURCE': '.:git:a2ce02c38bc9'})

    def test_layer_application_strips_root_and_applies_whiteouts(self):
        with tempfile.TemporaryDirectory() as folder:
            lower = Path(folder) / 'lower.tar.gz'
            upper = Path(folder) / 'upper.tar.gz'
            lower.write_bytes(gzip.compress(tarfile_bytes({'opt/java/openjdk/bin/java': b'java-137', 'opt/java/openjdk/lib/src.zip': b'src', 'etc/x': b'x'})))
            upper.write_bytes(gzip.compress(tarfile_bytes({'opt/java/openjdk/lib/.wh.src.zip': b''})))
            view = {}
            m.H.apply_layer(view, lower, root=m.IMAGE_ROOT)
            self.assertEqual(sorted(view), ['bin/java', 'lib/src.zip'])
            m.H.apply_layer(view, upper, root=m.IMAGE_ROOT)
            self.assertNotIn('lib/src.zip', view)
            self.assertEqual(view['bin/java']['sha256'], sha(b'java-137'))

    def test_index_is_parsed_only_after_its_digest_matches(self):
        digest = 'sha256:' + sha(INDEX_RAW)
        self.assertEqual(m.checked_index(INDEX_RAW, digest)['schemaVersion'], 2)
        changed = INDEX_RAW.replace(b'"schemaVersion":2', b'"schemaVersion":3')
        with self.assertRaisesRegex(m.Refused, 'Image index differs from its digest'):
            m.checked_index(changed, digest)

    def test_execution_provenance_requires_the_selected_repository_copies(self):
        with tempfile.TemporaryDirectory() as folder:
            ran, selected = Path(folder) / 'ran', Path(folder) / 'selected'
            for root in (ran, selected):
                target = root / 'scripts/producer-qualification'
                target.mkdir(parents=True)
                for name in ('temurin-attestation.py', 'dotnet-sdk10-attestation.py'):
                    (target / name).write_bytes((DIRECTORY / name).read_bytes())
            verifier, helper = ran / m.VERIFIER_PATH, ran / m.HELPER_PATH
            identities = m.execution_provenance(selected, verifier, helper)
            self.assertEqual(identities[0]['sha256'], m.file_identity(verifier)['sha256'])
            changed = selected / m.VERIFIER_PATH
            changed.write_bytes(changed.read_bytes() + b'\n# selected checkout differs\n')
            with self.assertRaisesRegex(m.Refused, 'running verifier differs'):
                m.execution_provenance(selected, verifier, helper)
            changed.write_bytes(verifier.read_bytes())
            helper_copy = selected / m.HELPER_PATH
            helper_copy.write_bytes(helper_copy.read_bytes() + b'\n# selected helper differs\n')
            with self.assertRaisesRegex(m.Refused, 'loaded helper differs'):
                m.execution_provenance(selected, verifier, helper)

    def test_verify_refuses_another_checkout_before_any_work(self):
        with tempfile.TemporaryDirectory() as folder:
            selected = Path(folder) / 'selected'
            target = selected / 'scripts/producer-qualification'
            target.mkdir(parents=True)
            for name in ('temurin-attestation.py', 'dotnet-sdk10-attestation.py'):
                (target / name).write_bytes((DIRECTORY / name).read_bytes())
            (target / 'temurin-attestation.py').write_bytes((DIRECTORY / 'temurin-attestation.py').read_bytes() + b'\n# other checkout\n')
            scratch = Path(folder) / 'scratch'

            class Arguments(object):
                downloads, repository, record, private = folder, str(selected), str(Path(folder) / 'record.json'), str(Path(folder) / 'private')
            Arguments.scratch = str(scratch)
            with self.assertRaisesRegex(m.Refused, 'running verifier differs'):
                m.verify(Arguments())
            self.assertFalse(scratch.exists())

    def test_operator_steps_refuse_without_trust(self):
        with tempfile.TemporaryDirectory() as folder:
            target = str(Path(folder) / 'never-created')
            self.assertEqual(m.main(['acquire', '--output', target]), 2)
            self.assertFalse(Path(target).exists())
            self.assertEqual(m.main(['verify', '--downloads', folder, '--scratch', target, '--record', target, '--repository', folder,
                                     '--private', target]), 2)
            self.assertFalse(Path(target).exists())


def tarfile_bytes(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode='w', format=tarfile.PAX_FORMAT) as archive:
        for path, value in entries.items():
            info = tarfile.TarInfo(path)
            info.size, info.mode = len(value), 0o644
            archive.addfile(info, io.BytesIO(value))
    return buffer.getvalue()


# ------------------------------------------------------- repository binding

JDK8_ARCHIVE = m.ARCHIVES['jdk8-aarch64-linux']


def synthetic_repository(folder, value):
    root = Path(folder)
    for path in (m.VERIFIER_PATH, m.HELPER_PATH):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes((DIRECTORY / Path(path).name).read_bytes())
    value['verifier'], value['helper'] = m.running_verifier(root)
    for name, spec in m.SOURCE_RECORDS.items():
        body = {'originalSource': {'tag': spec['tag'], 'commit': spec['commit']},
                'originalRecipe': {'commit': m.RECIPE['commit'], 'repository': m.RECIPE['repository'],
                                   'originalPublisherBuildMetadataSHA256': archive_of(value, 'jdk25-aarch64-alpine')['publisherMetadata']['sha256']}}
        path = root / spec['path']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body))
        [row for row in value['source'] if row['row'] == name][0]['record'] = dict(m.file_identity(path), path=spec['path'])
    pins = {'bin/java': 'bf' * 32, 'bin/javac': '1c' * 32, 'lib/tools.jar': 'b9' * 32, 'jre/lib/rt.jar': '3c' * 32,
            'jre/lib/aarch64/server/libjvm.so': '0a' * 32, 'release': 'd0' * 32}
    scala = {'selectedSdkFiles': pins, 'compilerArchiveSha256': JDK8_ARCHIVE['sha256'], 'compilerArchiveBytes': JDK8_ARCHIVE['bytes'],
             'compilerArchiveUrl': m.asset_url('jdk8-aarch64-linux', JDK8_ARCHIVE['name'])}
    for path in m.JDK8_REFERENCES:
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.endswith('.txt'):
            target.write_text(JDK8_ARCHIVE['sha256'] + '  ' + JDK8_ARCHIVE['name'] + '\n')
        elif 'scala-asm' in path:
            target.write_text(json.dumps(scala))
        else:
            target.write_text(json.dumps({'archive': {'bytes': JDK8_ARCHIVE['bytes'], 'sha256': JDK8_ARCHIVE['sha256'],
                                                      'url': m.asset_url('jdk8-aarch64-linux', JDK8_ARCHIVE['name'])}}))
    ts = 'export const jvmToolchainPins = [\n' + ''.join('  {\n    path: "%s",\n    bytes: %d,\n    sha256: "%s",\n  },\n' % (p, 12672 + i, '%02x' % (i + 1) * 32)
                                                    for i, p in enumerate(('bin/java', 'bin/javac', 'bin/jar', 'lib/modules'))) + '] as const;\n'
    (root / 'src').mkdir(exist_ok=True)
    (root / 'src/jvm-toolchain-pins.ts').write_text(ts)
    (root / 'scripts/synthetic-tools.Dockerfile').write_text('FROM %s@%s AS jdk\nFROM docker.io/library/node@sha256:%s\nCOPY --from=jdk /opt/java/openjdk /opt/java/openjdk\n'
                                                             % (m.IMAGE_REPOSITORY, m.IMAGE_INDEX, 'c6' * 32))
    (root / 'scripts/unrelated-tools.Dockerfile').write_text('FROM docker.io/library/node@sha256:%s\n' % ('c6' * 32))
    sets = m.repository_pin_sets(root)
    for row in value['pins']:
        row['pinsSha256'] = m.canonical_digest(sets[row['name']])
    return root


class RepositoryBinding(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.value = record()
        self.root = synthetic_repository(self.folder.name, self.value)

    def tearDown(self):
        self.folder.cleanup()

    def test_synthetic_repository_cross_checks(self):
        self.assertTrue(m.cross_check(self.value, self.root))

    def test_record_is_written_only_when_both_checks_accept_it(self):
        target = self.root / 'written.json'
        m.write_record(self.value, target, self.root)
        self.assertTrue(m.check_record(json.loads(target.read_text()))['consumedBinaryEdgesJoined'])
        refused = record()
        synthetic_repository(self.folder.name, refused)
        refused['key']['crossSources'][0]['primaryFingerprints'] = [OTHER]
        other = self.root / 'refused.json'
        with self.assertRaisesRegex(m.Refused, 'cross-check source names another key'):
            m.write_record(refused, other, self.root)
        self.assertFalse(other.exists())
        stale = record()
        synthetic_repository(self.folder.name, stale)
        [row for row in stale['pins'] if row['name'] == 'jdk25-toolchain'][0]['pinsSha256'] = '6b' * 32
        with self.assertRaisesRegex(m.Refused, 'pins differ from the repository source'):
            m.write_record(stale, other, self.root)
        self.assertFalse(other.exists())

    def test_verify_writes_only_checked_records(self):
        # verify needs real downloads, so its source is read: the record file is opened only by write_record.
        source = inspect.getsource(m.verify)
        self.assertIn('return write_record(record, arguments.record, root)', source)
        self.assertNotIn("open(arguments.record", source)

    def test_changed_verifier_is_refused(self):
        path = self.root / m.VERIFIER_PATH
        path.write_bytes(path.read_bytes() + b'\n# changed\n')
        with self.assertRaisesRegex(m.Refused, 'different verifier revision'):
            m.cross_check(self.value, self.root)

    def test_changed_helper_is_refused(self):
        path = self.root / m.HELPER_PATH
        path.write_bytes(path.read_bytes() + b'\n# changed\n')
        with self.assertRaisesRegex(m.Refused, 'different helper revision'):
            m.cross_check(self.value, self.root)

    def test_changed_source_record_is_refused(self):
        path = self.root / m.SOURCE_RECORDS['J7']['path']
        path.write_text(path.read_text() + ' ')
        with self.assertRaisesRegex(m.Refused, 'J7 source record bytes differ'):
            m.cross_check(self.value, self.root)

    def test_build_record_naming_another_tag_is_refused(self):
        path = self.root / m.SOURCE_RECORDS['J8']['path']
        body = json.loads(path.read_text())
        body['originalSource']['tag'] = 'jdk-25.0.3+9_adopt'
        path.write_text(json.dumps(body))
        [row for row in self.value['source'] if row['row'] == 'J8'][0]['record'] = dict(m.file_identity(path), path=m.SOURCE_RECORDS['J8']['path'])
        with self.assertRaisesRegex(m.Refused, 'J8 source release differs'):
            m.cross_check(self.value, self.root)

    def test_other_publisher_metadata_is_refused(self):
        archive_of(self.value, 'jdk25-aarch64-alpine')['publisherMetadata']['sha256'] = '3a' * 32
        with self.assertRaisesRegex(m.Refused, 'other publisher build metadata'):
            m.cross_check(self.value, self.root)

    def test_jdk8_reference_to_another_archive_is_refused(self):
        path = self.root / m.JDK8_REFERENCES[2]
        path.write_text(path.read_text().replace(JDK8_ARCHIVE['sha256'], '58' * 32))
        with self.assertRaisesRegex(m.Refused, 'does not name the consumed JDK 8 archive'):
            m.cross_check(self.value, self.root)

    def test_changed_repository_pin_is_refused(self):
        path = self.root / 'src/jvm-toolchain-pins.ts'
        path.write_text(path.read_text().replace('bytes: 12672', 'bytes: 12673'))
        with self.assertRaisesRegex(m.Refused, 'jdk25-toolchain pins differ'):
            m.cross_check(self.value, self.root)

    def test_new_image_consumer_must_be_listed(self):
        (self.root / 'scripts/late-tools.Dockerfile').write_text((self.root / 'scripts/synthetic-tools.Dockerfile').read_text())
        with self.assertRaisesRegex(m.Refused, 'differ from the listed consumers'):
            m.cross_check(self.value, self.root)

    def test_consumer_copying_another_path_is_refused(self):
        path = self.root / 'scripts/synthetic-tools.Dockerfile'
        path.write_text(path.read_text().replace('COPY --from=jdk /opt/java/openjdk', 'COPY --from=jdk /opt/java/other'))
        with self.assertRaisesRegex(m.Refused, 'does not copy the JDK'):
            m.cross_check(self.value, self.root)


if __name__ == '__main__':
    unittest.main(argv=[sys.argv[0]], verbosity=1)
