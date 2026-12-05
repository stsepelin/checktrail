"""Refusal and near-miss cases for the A10 SDK 11 selection record, on copies of the committed record.

Arguments: the producer-qualification directory, the committed record, the repository root.
"""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

DIRECTORY, RECORD, ROOT = (Path(value) for value in sys.argv[1:4])
del sys.argv[1:4]
_spec = importlib.util.spec_from_file_location('selection', DIRECTORY / 'fantomas-sdk11-selection.py')
selection = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(selection)
BASE = json.loads(RECORD.read_text())


def without_summary(record):
    changed = copy.deepcopy(record)
    changed.pop('summary', None)
    return changed


class Record(unittest.TestCase):
    def refuses(self, change, message):
        record = without_summary(BASE)
        change(record)
        with self.assertRaisesRegex(selection.Refused, message):
            selection.check_record(record)

    def test_the_committed_record_holds(self):
        summary = selection.check_record(BASE)
        self.assertEqual(summary['cmsVerifiedListings'], ['releases.json', 'release.json'])
        self.assertFalse(summary['a10Closed'])

    def test_near_miss_transport_redirect_and_key_order_do_not_matter(self):
        record = without_summary(BASE)
        record['archive']['transport']['effectiveUrl'] = 'https://mirror.example/other'
        record['metadata'] = dict(reversed(list(record['metadata'].items())))
        selection.check_record(record)

    def test_a_tampered_summary_is_refused(self):
        record = copy.deepcopy(BASE)
        record['summary']['a10Closed'] = True
        with self.assertRaisesRegex(selection.Refused, 'summary'):
            selection.check_record(record)

    def test_overclaims_are_refused(self):
        for key in selection.CLAIMS:
            with self.subTest(key):
                self.refuses(lambda r, key=key: r['claims'].__setitem__(key, True), 'non-claims')

    def test_a_source_build_selection_is_refused(self):
        self.refuses(lambda r: r['selection'].__setitem__('selected', 'source-built'), 'publisher archive')
        self.refuses(lambda r: r['selection'].__setitem__('carrierRunner', 'ubuntu-26.04'), 'publisher archive')
        self.refuses(lambda r: r['selection']['sourceBuiltAlternative'].__setitem__('standsInForPublisherBinary', True),
                     'cannot stand in')
        self.refuses(lambda r: r['selection']['sourceBuiltAlternative'].__setitem__('commit', '0' * 40), 'retained VMR build')

    def test_archive_pin_drift_is_refused(self):
        for key, value in (('sha256', '0' * 64), ('sha512', '0' * 128), ('bytes', 333079504), ('rid', 'linux-x64')):
            with self.subTest(key):
                self.refuses(lambda r, key=key, value=value: r['archive'].__setitem__(key, value), 'Archive ' + key)
        self.refuses(lambda r: r['archive']['summary'].__setitem__('sdkDirectories', ['11.0.100']), 'another SDK')
        self.refuses(lambda r: r['archive']['summary']['rootNotices'].pop(), 'notices are incomplete')

    def test_an_unverified_cms_route_is_refused(self):
        def bad(r):
            r['metadata']['release.json']['cms']['openssl']['result'] = 'BAD_SIGNATURE'
        self.refuses(bad, 'claims a CMS verification')

        def signer(r):
            r['metadata']['releases.json']['cms']['openssl']['signerCertificateSha256'] = 'f' * 64
        self.refuses(signer, 'claims a CMS verification')

        def control(r):
            r['metadata']['releases.json']['cms']['controls']['smimePurpose']['result'] = 'VERIFIED'
        self.refuses(control, 'claims a CMS verification')

        def expired(r):
            r['metadata']['release.json']['cms']['verifiedBeforeExpiration'] = False
        self.refuses(expired, 'claims a CMS verification')

        def control_exit(r):
            r['metadata']['release.json']['cms']['controls']['changedContent']['exitCode'] = 0
        self.refuses(control_exit, 'claims a CMS verification')

        def chain(r):
            r['metadata']['release.json']['cms']['certificateChainVerified'] = False
        self.refuses(chain, 'chain and signature flags disagree')

        def revocation(r):
            r['metadata']['releases.json']['cms']['revocationChecked'] = True
        self.refuses(revocation, 'revocation check')

        def honest(r):
            r['metadata']['release.json']['cms']['openssl']['result'] = 'BAD_SIGNATURE'
            r['metadata']['release.json']['cms']['signatureVerified'] = False
            r['metadata']['release.json']['cms']['certificateChainVerified'] = False
        self.refuses(honest, 'Every listing must verify')

    def test_a_listing_of_another_archive_or_a_missing_listing_is_refused(self):
        self.refuses(lambda r: r['metadata']['release.json'].__setitem__('listedSha512', '0' * 128), 'another SHA-512')
        self.refuses(lambda r: r['metadata'].pop('release.json'), 'Metadata set')

    def test_source_release_guards(self):
        self.refuses(lambda r: r['sourceRelease']['gpgv'].__setitem__('result', 'BADSIG'), 'pinned key')
        self.refuses(lambda r: r['sourceRelease']['gpgv'].__setitem__('signingFingerprint', 'F' * 40), 'pinned key')
        self.refuses(lambda r: r['sourceRelease']['controls']['changedLastByte'].__setitem__('result', 'VALIDSIG'), 'not refused')
        self.refuses(lambda r: r['sourceRelease']['controls']['restored'].__setitem__('result', 'BADSIG'), 'Restored')
        self.refuses(lambda r: r['sourceRelease'].__setitem__('paxCommits', ['e34a38d2ae1fc26406a317517196e55c68ff83ab']), 'another commit')
        self.refuses(lambda r: r['sourceRelease'].__setitem__('tagRefAuthenticated', True), 'not authenticated')
        self.refuses(lambda r: r['sourceRelease'].__setitem__('releaseJsonSourceVersion', '0' * 40), 'release.json')
        self.refuses(lambda r: r['sourceRelease'].__setitem__('tagRefCommit', '0' * 40), 'tag ref names another commit')
        self.refuses(lambda r: r['sourceRelease'].__setitem__('tagRefType', 'tag'), 'tag ref names another commit')

    def test_an_expiration_before_the_verification_contradicts_the_flag(self):
        self.refuses(lambda r: r['metadata']['release.json']['cms'].__setitem__('expiration', '2000-01-01T00:00:00Z'),
                     'expiration flag disagrees')

    def test_near_miss_an_expiration_one_second_after_verification_holds(self):
        record = without_summary(BASE)
        later = BASE['verifiedAt']
        stamp = later[:17] + '%02dZ' % (int(later[17:19]) + 1) if int(later[17:19]) < 59 else None
        self.assertIsNotNone(stamp)
        record['metadata']['release.json']['cms']['expiration'] = stamp
        selection.check_record(record)

    def test_fsharp_core_and_notice_guards(self):
        self.refuses(lambda r: r['fsharpCore']['packageMember'].__setitem__('nuspecRepositoryCommit', '0' * 40), 'member identity')
        self.refuses(lambda r: r['fsharpCore'].__setitem__('sha256', '0' * 64), 'FSharp.Core sha256')
        self.refuses(lambda r: r['notices'][3].__setitem__('byteIdenticalToRetained', False), 'equality claim')
        self.refuses(lambda r: r['notices'][0].__setitem__('sourceCommit', '0' * 40), 'sourceCommit')
        self.refuses(lambda r: r['notices'].pop(), 'Notice set')


class Repository(unittest.TestCase):
    """cross_check against a scratch copy of the files it binds."""

    FILES = (selection.CARRIER_PROFILE_PATH, selection.PINS_PATH, selection.SOURCE_BUILD_RECORD) + tuple(sorted({row['retained'] for row in selection.NOTICES}))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for name in self.FILES:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, self.root / name)

    def tearDown(self):
        self.temporary.cleanup()

    def edit(self, name, old, new):
        path = self.root / name
        text = path.read_text()
        self.assertEqual(text.count(old), 1, old)
        path.write_text(text.replace(old, new))
        self.assertNotEqual(path.read_text(), text)

    def test_the_scratch_copy_holds(self):
        self.assertTrue(selection.cross_check(BASE, self.root)['carrierProfileBound'])

    def test_a_carrier_installing_another_archive_is_refused(self):
        self.edit(selection.CARRIER_PROFILE_PATH, selection.SDK_ARCHIVE['sha256'], '1' * 64)
        with self.assertRaisesRegex(selection.Refused, 'Carrier profile SDK sha256'):
            selection.cross_check(BASE, self.root)

    def test_a_carrier_checking_out_another_commit_is_refused(self):
        self.edit(selection.CARRIER_PROFILE_PATH, selection.FANTOMAS['tree'], '2' * 40)
        with self.assertRaisesRegex(selection.Refused, 'Fantomas identity'):
            selection.cross_check(BASE, self.root)

    def test_a_changed_bundled_fsharp_core_pin_is_refused(self):
        self.edit(selection.PINS_PATH, BASE['fsharpCore']['packageMember']['sha256'], '3' * 64)
        with self.assertRaisesRegex(selection.Refused, 'FSharp.Core.dll differs'):
            selection.cross_check(BASE, self.root)

    def test_a_carrier_comparing_with_another_package_is_refused(self):
        self.edit(selection.CARRIER_PROFILE_PATH, 'cbf317a4583d7547666195fcada160fff695a1a6f4a7062701b01ee75d5d8971', '4' * 64)
        with self.assertRaisesRegex(selection.Refused, 'canonical Fantomas pin'):
            selection.cross_check(BASE, self.root)

    def test_a_retained_build_of_another_commit_is_refused(self):
        self.edit(selection.SOURCE_BUILD_RECORD, '"SDKSourceCommit": "3551975be08744f0418857c5bed8ab1545c5dd47"',
                  '"SDKSourceCommit": "' + '5' * 40 + '"')
        with self.assertRaisesRegex(selection.Refused, 'retained VMR build is not of the signed'):
            selection.cross_check(BASE, self.root)

    def test_a_changed_retained_notice_is_refused(self):
        path = self.root / selection.NOTICES[0]['retained']
        path.write_bytes(path.read_bytes() + b'\n')
        with self.assertRaisesRegex(selection.Refused, 'Retained notice changed'):
            selection.cross_check(BASE, self.root)


if __name__ == '__main__':
    unittest.main()
