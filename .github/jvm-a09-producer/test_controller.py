"""Synthetic controls for the A09 JVM producer controller; no upstream code runs."""
from unittest.mock import patch
import copy, importlib.util, io, json, os, pathlib, signal, subprocess, sys, tarfile, tempfile, time, unittest, uuid

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('a09_controller', HERE / 'controller.py')
C = importlib.util.module_from_spec(spec); spec.loader.exec_module(C)
PROFILES = json.loads((HERE / 'profiles.json').read_text())
FPR = PROFILES['publisherKey']['primaryFingerprint']
SUBKEY = '45B0F08FF61F64C1C1F61E173F4A517504A9CD61'


def status(*rows):
    return '\n'.join('[GNUPG:] ' + r for r in rows) + '\n'


GOOD = status('NEWSIG', 'KEY_CONSIDERED ' + FPR + ' 0', 'SIG_ID x 2025-10-22 1761105211',
              'GOODSIG 843C48A565F8F04B Adoptium', 'VALIDSIG ' + FPR + ' 2025-10-22 1761105211 0 4 0 1 10 00 ' + FPR)


class Profiles(unittest.TestCase):
    def mutated(self, change):
        value = copy.deepcopy(PROFILES); change(value); return value

    def refuses(self, change, message):
        with self.assertRaisesRegex(C.Refusal, message):
            C.validate_profiles(self.mutated(change))

    def test_committed_profiles_are_valid(self):
        self.assertEqual(sorted(C.load_profiles()['producers']), sorted(C.PRODUCERS))

    def test_budget_above_five_hours_is_refused(self):
        self.refuses(lambda v: v['budget'].update(budgetSeconds=18001), 'five hours')

    def test_reserve_that_differs_from_its_steps_is_refused(self):
        self.refuses(lambda v: v['budget'].update(finalizationReserveSeconds=1619), 'reserve must equal')

    def test_reserve_without_teardown_is_refused(self):
        def change(v):
            r = v['budget']['finalizationReserveJustification']; r['finalizeStepSeconds'] += r.pop('observeTeardownSeconds')
        self.refuses(change, 'teardown after a cutoff')

    def test_observe_step_shorter_than_the_window_is_refused(self):
        self.refuses(lambda v: v['budget'].update(observeStepTimeoutMinutes=269), 'cutoff unmeasured')

    def test_kept_log_prefix_above_the_stream_bound_is_refused(self):
        self.refuses(lambda v: v['budget'].update(logKeepBytes=v['budget']['logBytesPerStream'] + 1), 'kept log prefix')

    def test_job_limit_above_budget_is_refused(self):
        self.refuses(lambda v: v['budget'].update(jobTimeoutMinutes=301), 'job limit')

    def test_jdk_without_its_signature_is_refused(self):
        self.refuses(lambda v: v['tools']['temurin-8u472-b08-x64'].update(signatureUrl='https://example.invalid/x.sig'), 'publisher signature')

    def test_tool_without_hash_pin_is_refused(self):
        self.refuses(lambda v: v['tools']['maven-3.9.8'].update(sha256='latest'), 'tool pin')

    def test_unlisted_environment_is_refused(self):
        self.refuses(lambda v: v['producers']['scala']['environment'].update(GITHUB_TOKEN='x'), 'environment allowlist')

    def test_image_by_tag_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['images'][0].update(reference='multiarch/crossbuild:latest'), 'pinned by digest')

    def test_dropped_native_target_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['images'][0]['targets'].pop(), '15 targets')

    def test_stage_reusing_a_missing_copy_is_refused(self):
        self.refuses(lambda v: v['producers']['jline']['stages'][0].update(copy='same'), 'fresh copy')

    def test_carrier_without_deviations_is_refused(self):
        self.refuses(lambda v: v['producers']['scala-asm'].update(deviations=[]), 'deviations')

    def test_output_leaving_the_copy_is_refused(self):
        self.refuses(lambda v: v['producers']['scala-asm']['outputs'][0].update(path='../outside.jar'), 'path boundary')

    def test_unknown_producer_is_refused(self):
        self.refuses(lambda v: v['producers'].update(extra=v['producers']['jline']), 'selected producers')

    def test_container_engine_outside_jline_native_is_refused(self):
        self.refuses(lambda v: v['producers']['scala']['environment'].update(OCI_EXE='docker'), 'jline-native OCI_EXE=docker only')

    def test_jline_native_engine_other_than_docker_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['environment'].update(OCI_EXE='podman'), 'jline-native OCI_EXE=docker only')

    def test_jline_native_without_its_engine_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native'].update(environment={}), 'jline-native OCI_EXE=docker only')

    def test_dockcross_image_without_its_wrapper_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['images'][1].pop('wrapper'), 'runs through its generated wrapper')

    def test_direct_image_with_a_wrapper_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['images'][0].update(wrapper='target/dockcross/x', wrapperSha256='a' * 64), 'only a dockcross image has one')

    def test_unpinned_dockcross_wrapper_is_refused(self):
        self.refuses(lambda v: v['producers']['jline-native']['images'][1].pop('wrapperSha256'), 'reviewed bytes')

    def test_changed_wording_stays_valid(self):
        C.validate_profiles(self.mutated(lambda v: v['producers']['scala'].update(originalRecipe='reworded but same pins')))


class Signatures(unittest.TestCase):
    def test_committed_key_is_the_pinned_primary(self):
        raw = C.dearmor((HERE / PROFILES['publisherKey']['file']).read_text())
        self.assertEqual(C.primary_fingerprint(raw), FPR)

    def test_good_signature_by_pinned_primary_is_accepted(self):
        self.assertEqual(C.parse_gpgv(GOOD, 0, FPR)['primaryFingerprint'], FPR)

    def test_subkey_signature_under_the_pinned_primary_is_accepted(self):
        text = GOOD.replace('VALIDSIG ' + FPR, 'VALIDSIG ' + SUBKEY)
        self.assertEqual(C.parse_gpgv(text, 0, FPR)['validsigFingerprint'], SUBKEY)

    def test_bad_signature_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'BADSIG'):
            C.parse_gpgv(GOOD + status('BADSIG 843C48A565F8F04B Adoptium'), 1, FPR)

    def test_other_primary_is_refused(self):
        other = 'A' * 40
        with self.assertRaisesRegex(C.Refusal, 'pinned publisher key'):
            C.parse_gpgv(GOOD.replace(' 00 ' + FPR, ' 00 ' + other), 0, FPR)

    def test_nonzero_exit_is_refused_even_with_goodsig(self):
        with self.assertRaisesRegex(C.Refusal, 'exit 0'):
            C.parse_gpgv(GOOD, 2, FPR)

    def test_expired_key_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'EXPKEYSIG'):
            C.parse_gpgv(GOOD + status('EXPKEYSIG 843C48A565F8F04B Adoptium'), 0, FPR)

    def test_two_signatures_are_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'exactly one'):
            C.parse_gpgv(GOOD + GOOD, 0, FPR)

    def test_secret_key_packet_is_not_a_public_key(self):
        with self.assertRaisesRegex(C.Refusal, 'first packet is a public key'):
            C.primary_fingerprint(bytes([0x94, 0x09, 0x04]) + b'\0' * 8)


class Budget(unittest.TestCase):
    def test_window_subtracts_preparation_allowance_and_reserve(self):
        w = C.window_seconds(PROFILES['budget'], 1000.0, 1137.75)
        self.assertEqual(w['windowSeconds'], 18000 - 300 - 137.75 - 1620)
        self.assertEqual(w['preparationSeconds'], 137.75)

    def test_exhausted_preparation_leaves_no_window(self):
        with self.assertRaisesRegex(C.Refusal, 'no original-command window'):
            C.window_seconds(PROFILES['budget'], 0.0, 18000 - 300 - 1620)

    def test_clock_moving_backwards_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'backwards'):
            C.window_seconds(PROFILES['budget'], 50.0, 49.0)


def stage(name, exit_code=0, stop=None, required=True, started=True):
    return {'name': name, 'exitCode': exit_code, 'stopReason': stop, 'required': required, 'started': started}


def native_cutoff(target):
    row = dict(stage('target-' + target, exit_code=-15, stop='window-exhausted'),
               argv=['script', '-qefc', 'exec make ' + target, '/dev/null'])
    proof = dict(state='active-at-deadline', argv=['make', target], executable='/usr/bin/make', makePid=12,
                 wrapperPid=11, buildUid=1000, startTicks=10, liveBeforeMonotonic=19.9, deadlineMonotonic=20, liveAfterMonotonic=20.1)
    return dict(row, makeCutoff=proof)


def outputs(present=True, equal=False, size=4127, retained=True):
    return C.classify_outputs([{'path': 'a.jar', 'required': True, 'present': present, 'publisherByteEqual': equal, 'bytes': size, 'retained': retained}])


WINDOW = {'budgetSeconds': 18000, 'windowSeconds': 15943.25}
EXPECTED = ['build']


class Facets(unittest.TestCase):
    def test_completed_build_is_a_source_build_without_publisher_equality(self):
        f = C.facet_outcomes([stage('build')], outputs(equal=False), WINDOW, EXPECTED)
        self.assertTrue(f['sourceBuildFacet']); self.assertFalse(f['measuredBudgetExhaustion'])

    def test_missing_required_output_is_not_a_source_build(self):
        self.assertFalse(C.facet_outcomes([stage('build')], outputs(present=False), WINDOW, EXPECTED)['sourceBuildFacet'])

    def test_failed_required_stage_is_not_a_source_build(self):
        f = C.facet_outcomes([stage('build', exit_code=1)], outputs(), WINDOW, EXPECTED)
        self.assertFalse(f['sourceBuildFacet']); self.assertFalse(f['measuredBudgetExhaustion'])

    def test_window_cutoff_is_measured_exhaustion(self):
        f = C.facet_outcomes([stage('build', exit_code=-15, stop='window-exhausted')], outputs(present=False), WINDOW, EXPECTED)
        self.assertTrue(f['measuredBudgetExhaustion']); self.assertFalse(f['sourceBuildFacet'])

    def test_native_cutoff_needs_the_selected_make_identity_on_both_sides_of_the_deadline(self):
        target = 'linux-arm'
        row = native_cutoff(target)
        proof = row['makeCutoff']
        for record, credit in [(proof, True), ({}, False), (None, False), (dict(proof, argv=None), False),
                               (dict(proof, liveBeforeMonotonic=20), False),
                               (dict(proof, liveAfterMonotonic=19.99), False), (dict(proof, argv=['make', 'win-x86']), False),
                               (dict(proof, executable='/usr/bin/script'), False), (dict(proof, state='exit-time-unconfirmed'), False)]:
            with self.subTest(record=record):
                f = C.facet_outcomes([dict(row, makeCutoff=record)], outputs(False), WINDOW, [row['name']])
                self.assertEqual(f['measuredBudgetExhaustion'], credit)
                self.assertFalse(f['sourceBuildFacet'])

    def test_optional_stage_cutoff_is_not_exhaustion(self):
        f = C.facet_outcomes([stage('build'), stage('tests', exit_code=-15, stop='window-exhausted', required=False)], outputs(), WINDOW, EXPECTED)
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertTrue(f['sourceBuildFacet'])
        self.assertEqual(f['exhaustedOptionalStages'], ['tests'])

    def test_late_observed_exit_is_neither_completion_nor_exhaustion(self):
        f = C.facet_outcomes([stage('build', exit_code=0, stop='late-observation')], outputs(), WINDOW, EXPECTED)
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertFalse(f['sourceBuildFacet'])
        self.assertEqual(f['controllerStoppedStages'], ['build'])

    def test_late_optional_stage_keeps_the_required_build_credit(self):
        rows = [stage('original-release-build'), stage('upstream-ci-tests', exit_code=0, stop='late-observation', required=False)]
        f = C.facet_outcomes(rows, outputs(), WINDOW, ['original-release-build'])
        self.assertTrue(f['sourceBuildFacet']); self.assertTrue(f['originalCommandsCompleted'])
        self.assertEqual((f['inconclusiveOptionalStages'], f['controllerStoppedStages']), (['upstream-ci-tests'], []))
        self.assertFalse(f['measuredBudgetExhaustion'])

    def test_late_required_stage_beside_an_optional_one_credits_nothing(self):
        rows = [stage('original-release-build', exit_code=0, stop='late-observation'), stage('upstream-ci-tests', required=False)]
        f = C.facet_outcomes(rows, outputs(), WINDOW, ['original-release-build'])
        self.assertFalse(f['sourceBuildFacet']); self.assertFalse(f['measuredBudgetExhaustion'])
        self.assertEqual((f['controllerStoppedStages'], f['inconclusiveOptionalStages']), (['original-release-build'], []))

    def test_only_a_running_command_at_the_deadline_is_exhaustion(self):
        self.assertEqual(C.deadline_outcome(True), 'window-exhausted')
        self.assertEqual(C.deadline_outcome(False), 'late-observation')

    def test_log_bound_stop_is_a_controller_stop_not_exhaustion(self):
        f = C.facet_outcomes([stage('build', exit_code=-15, stop='log-bound')], outputs(), WINDOW, EXPECTED)
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertEqual(f['controllerStoppedStages'], ['build'])

    def test_required_stage_that_never_started_is_not_complete(self):
        f = C.facet_outcomes([stage('build'), stage('target-x', exit_code=None, started=False)], outputs(), WINDOW, ['build', 'target-x'])
        self.assertFalse(f['originalCommandsCompleted'])

    def test_no_stage_rows_is_not_complete(self):
        f = C.facet_outcomes([], outputs(), WINDOW, EXPECTED)
        self.assertFalse(f['originalCommandsCompleted']); self.assertEqual(f['missingExpectedStages'], ['build'])

    def test_missing_expected_target_row_is_not_complete(self):
        f = C.facet_outcomes([stage('download-includes')], outputs(), WINDOW, ['download-includes', 'target-linux-x86'])
        self.assertFalse(f['sourceBuildFacet'])

    def test_stage_the_window_kept_from_starting_is_not_exhaustion(self):
        f = C.facet_outcomes([stage('build'), stage('target-x', exit_code=None, stop='window-exhausted', started=False)], outputs(), WINDOW, ['build', 'target-x'])
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertEqual(f['unstartedAtWindowEnd'], ['target-x'])

    def test_expected_stages_cover_every_native_target(self):
        names = C.expected_required(PROFILES['producers']['jline-native'])
        self.assertEqual(len(names), 16); self.assertEqual(names[0], 'download-includes')

    def test_failed_optional_tests_keep_the_source_build(self):
        f = C.facet_outcomes([stage('build'), stage('tests', exit_code=1, required=False)], outputs(), WINDOW, EXPECTED)
        self.assertTrue(f['sourceBuildFacet'])

    def test_unrun_native_targets_keep_the_build_incomplete(self):
        profile = PROFILES['producers']['jline-native']
        rows = C.not_run_targets([t for image in profile['images'] for t in image['targets']], 'JNI header differs from its jdk-11+28 pin')
        self.assertEqual(len(rows), 15)
        f = C.facet_outcomes([stage('download-includes')] + rows, outputs(), WINDOW, C.expected_required(profile))
        self.assertFalse(f['originalCommandsCompleted']); self.assertFalse(f['sourceBuildFacet'])

    def test_empty_required_output_is_not_a_source_build(self):
        self.assertFalse(C.facet_outcomes([stage('build')], outputs(size=0), WINDOW, EXPECTED)['sourceBuildFacet'])

    def test_unretained_required_output_is_not_a_source_build(self):
        self.assertFalse(C.facet_outcomes([stage('build')], outputs(retained=False), WINDOW, EXPECTED)['sourceBuildFacet'])

    def test_byte_different_nonempty_output_keeps_the_source_build(self):
        self.assertTrue(C.facet_outcomes([stage('build')], outputs(equal=False, size=1), WINDOW, EXPECTED)['sourceBuildFacet'])

    def test_unproven_teardown_credits_neither_build_nor_exhaustion(self):
        done = dict(stage('build'), teardownIncomplete=True)
        self.assertFalse(C.facet_outcomes([done], outputs(), WINDOW, EXPECTED)['sourceBuildFacet'])
        cut = dict(stage('build', exit_code=-15, stop='window-exhausted'), teardownIncomplete=True)
        f = C.facet_outcomes([cut], outputs(present=False), WINDOW, EXPECTED)
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertEqual(f['teardownIncompleteStages'], ['build'])

    def test_native_output_needs_its_target_run_after_removal(self):
        o = {'path': 'native/x/libjlinenative.so', 'target': 'linux-x86'}
        self.assertFalse(C.output_creditable(o, None))
        self.assertFalse(C.output_creditable(o, {'started': False, 'prebuiltRemovedBeforeRun': [o['path']]}))
        self.assertFalse(C.output_creditable(o, {'started': True, 'prebuiltRemovedBeforeRun': []}))
        self.assertTrue(C.output_creditable(o, {'started': True, 'prebuiltRemovedBeforeRun': [o['path']]}))
        self.assertTrue(C.output_creditable({'path': 'target/a.jar'}, None))

    def test_controller_refused_target_blocks_a_later_cutoff_from_counting(self):
        rows = [stage('download-includes'), stage('target-linux-x86', exit_code=None, stop='not-run', started=False),
                native_cutoff('freebsd-x86')]
        f = C.facet_outcomes(rows, outputs(present=False), WINDOW, ['download-includes', 'target-linux-x86', 'target-freebsd-x86'])
        self.assertEqual(f['exhaustedStages'], ['target-freebsd-x86'])
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertEqual(f['controllerStoppedStages'], ['target-linux-x86'])

    def test_unrun_target_rows_are_controller_stops(self):
        self.assertEqual({r['stopReason'] for r in C.not_run_targets(['linux-x86', 'win-x86'], 'wrapper would run podman')}, {'not-run'})

    def test_no_facet_claims_publisher_attestation(self):
        f = C.facet_outcomes([stage('build')], outputs(equal=True), WINDOW, EXPECTED)
        self.assertFalse(f['publisherAttestationClaimed']); self.assertFalse(f['gateAComplete'])


class Data(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, body=b'x'):
        p = self.root / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(body); return p

    def test_globs_match_exact_depth_and_prefix_trees(self):
        self.write('jline/target/jline-3.29.0-jdk8.jar'); self.write('jline/target/sub/deep.jar')
        self.write('target/sona-staging/org/x/1/x.jar'); self.write('target/other.txt')
        self.assertEqual(C.match_globs(self.root, ['*/target/*.jar', 'target/sona-staging/**'], 100),
                         ['jline/target/jline-3.29.0-jdk8.jar', 'target/sona-staging/org/x/1/x.jar'])

    def test_globs_do_not_follow_links(self):
        outside = self.write('outside/secret.jar')
        (self.root / 'jline/target').mkdir(parents=True); (self.root / 'jline/target/link.jar').symlink_to(outside)
        self.assertEqual(C.match_globs(self.root, ['*/target/*.jar'], 100), [])

    def test_walk_bound_is_enforced(self):
        for i in range(5):
            self.write('f%d' % i)
        with self.assertRaisesRegex(C.Refusal, 'walk bound'):
            C.match_globs(self.root, ['*'], 4)

    def test_declared_output_is_found_in_place(self):
        self.write('target/a.jar')
        self.assertEqual(C.locate_output(self.root, 'target/a.jar', 100)['path'], 'target/a.jar')

    def test_single_same_named_output_elsewhere_is_found(self):
        self.write('build/staging/a.jar')
        self.assertEqual(C.locate_output(self.root, 'target/a.jar', 100)['path'], 'build/staging/a.jar')

    def test_ambiguous_same_named_outputs_are_not_chosen(self):
        self.write('x/a.jar'); self.write('y/a.jar')
        located = C.locate_output(self.root, 'target/a.jar', 100)
        self.assertIsNone(located['path']); self.assertEqual(located['candidates'], ['x/a.jar', 'y/a.jar'])

    def test_git_directory_is_not_searched(self):
        self.write('.git/objects/a.jar')
        self.assertIsNone(C.locate_output(self.root, 'target/a.jar', 100)['path'])

    def test_output_behind_a_linked_directory_is_refused(self):
        self.write('outside/target/a.jar')
        (self.root / 'copy').mkdir(); (self.root / 'copy/target').symlink_to(self.root / 'outside/target')
        self.assertFalse(C.contained_regular(self.root / 'copy', 'target/a.jar'))
        self.assertIsNone(C.locate_output(self.root / 'copy', 'target/a.jar', 100)['path'])

    def test_output_behind_a_link_inside_the_copy_is_refused(self):
        self.write('copy/real/a.jar')
        (self.root / 'copy/target').symlink_to(self.root / 'copy/real')
        self.assertFalse(C.contained_regular(self.root / 'copy', 'target/a.jar'))
        self.assertTrue(C.contained_regular(self.root / 'copy', 'real/a.jar'))

    def test_exact_output_has_no_same_name_fallback(self):
        self.write('elsewhere/libjlinenative.so')
        self.assertIsNone(C.locate_output(self.root, 'native/x/libjlinenative.so', 100, exact=True)['path'])
        self.assertEqual(C.locate_output(self.root, 'native/x/libjlinenative.so', 100)['path'], 'elsewhere/libjlinenative.so')

    def test_only_the_target_prebuilt_library_is_removed(self):
        profile = PROFILES['producers']['jline-native']
        for o in profile['outputs']:
            self.write(o['path'], b'prebuilt-4127')
        removed = C.remove_prebuilt(self.root, profile, 'linux-x86')
        self.assertEqual(removed, ['native/src/main/resources/org/jline/nativ/Linux/x86/libjlinenative.so'])
        self.assertFalse((self.root / removed[0]).exists())
        self.assertEqual(sum((self.root / o['path']).exists() for o in profile['outputs']), 14)

    def test_cleanup_needs_every_created_image_absent_from_a_listing(self):
        listing = {'dockcross/linux-x86:20240104-6eda627', 'ubuntu:24.04'}
        self.assertEqual(C.present_images(['dockcross/linux-x86:20240104-6eda627', 'mcandre/snek@sha256:' + 'e' * 64], listing), ['dockcross/linux-x86:20240104-6eda627'])
        record = {'workAbsent': True, 'buildUserAbsent': True, 'createdImagesPresent': ['dockcross/linux-x86:20240104-6eda627']}
        self.assertFalse(C.cleanup_complete(record))
        record['createdImagesPresent'] = []
        self.assertTrue(C.cleanup_complete(record))

    def test_junit_totals_keep_failures_and_skips(self):
        body = (b'<testsuite name="T" tests="7" failures="1" errors="1" skipped="2">'
                b'<testcase name="a"><failure/></testcase><testcase name="b"><error/></testcase></testsuite>')
        s = C.junit_summary([('r.xml', body)])
        self.assertEqual((s['tests'], s['passed'], s['failures'], s['errors'], s['skipped']), (7, 3, 1, 1, 2))
        self.assertEqual([c['kind'] for c in s['failingCases']], ['failure', 'error'])

    def test_oversized_report_leaves_the_summary_incomplete(self):
        self.write('a/target/surefire-reports/TEST-a.xml', b'<testsuite tests="1"/>')
        self.write('b/target/surefire-reports/TEST-b.xml', b'<testsuite tests="2"/>' + b' ' * 64)
        budget = {'reportBytes': 32, 'reportTotalBytes': 1024}
        r = C.bounded_reports(self.root, ['a/target/surefire-reports/TEST-a.xml', 'b/target/surefire-reports/TEST-b.xml'], budget)
        self.assertEqual(r['reportsOverBound'], ['b/target/surefire-reports/TEST-b.xml'])
        self.assertFalse(r['summaryComplete']); self.assertEqual(r['summary']['tests'], 1)

    def test_truncated_report_is_listed_without_losing_the_summary(self):
        self.write('a/target/surefire-reports/TEST-a.xml', b'<testsuite tests="3" failures="1"><testcase name="x"><failure/></testcase></testsuite>')
        self.write('b/target/surefire-reports/TEST-b.xml', b'<testsuite tests="4"><testcase name="cut')
        budget = {'reportBytes': 4096, 'reportTotalBytes': 65536}
        r = C.bounded_reports(self.root, ['a/target/surefire-reports/TEST-a.xml', 'b/target/surefire-reports/TEST-b.xml'], budget)
        self.assertEqual(r['reportsUnparsed'], [{'report': 'b/target/surefire-reports/TEST-b.xml', 'error': 'ParseError'}])
        self.assertFalse(r['summaryComplete']); self.assertEqual((r['summary']['tests'], r['summary']['failures']), (3, 1))

    def test_complete_reports_give_a_complete_summary(self):
        self.write('a/target/surefire-reports/TEST-a.xml', b'<testsuite tests="3" skipped="1"/>')
        self.write('b/target/surefire-reports/TEST-b.xml', b'<testsuite tests="4"/>')
        budget = {'reportBytes': 4096, 'reportTotalBytes': 65536}
        r = C.bounded_reports(self.root, ['a/target/surefire-reports/TEST-a.xml', 'b/target/surefire-reports/TEST-b.xml'], budget)
        self.assertEqual((r['reportsUnparsed'], r['summaryComplete'], r['summary']['tests']), ([], True, 7))

    def test_copy_replaced_by_a_link_is_not_read(self):
        self.write('outside/target/a.jar'); (self.root / 'copies').mkdir()
        (self.root / 'copies/build').symlink_to(self.root / 'outside')
        self.assertIsNone(C.copy_root(self.root, 'build'))
        self.assertFalse(C.contained_regular(self.root / 'copies/build', 'target/a.jar'))

    def test_copies_directory_replaced_by_a_link_is_not_read(self):
        self.write('elsewhere/build/target/a.jar')
        (self.root / 'copies').symlink_to(self.root / 'elsewhere')
        self.assertIsNone(C.copy_root(self.root, 'build'))

    def test_real_copy_directory_is_read(self):
        self.write('copies/build/target/a.jar')
        root = C.copy_root(self.root, 'build')
        self.assertEqual(root, self.root / 'copies/build'); self.assertTrue(C.contained_regular(root, 'target/a.jar'))

    def test_junit_with_doctype_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'DTD'):
            C.junit_summary([('r.xml', b'<!DOCTYPE x [<!ENTITY a "b">]><testsuite tests="1"/>')])

    def test_junit_with_more_skips_than_tests_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'inconsistent'):
            C.junit_summary([('r.xml', b'<testsuite tests="1" skipped="2"/>')])

    def test_wrapper_names_its_default_image(self):
        text = '#!/usr/bin/env bash\nDEFAULT_DOCKCROSS_IMAGE=dockcross/linux-x86:20240104-6eda627\n'
        self.assertEqual(C.wrapper_image(text), 'dockcross/linux-x86:20240104-6eda627')

    PODMAN_FIRST = ('if [ -z "$OCI_EXE" ]; then\n    if which podman >/dev/null 2>/dev/null; then\n        OCI_EXE=podman\n'
                    '    elif which docker >/dev/null 2>/dev/null; then\n        OCI_EXE=docker\n    fi\nfi\n')

    def test_wrapper_that_would_choose_podman_is_detected(self):
        both = lambda name: '/usr/bin/' + name
        self.assertEqual(C.wrapper_engine(self.PODMAN_FIRST, {}, both), 'podman')

    def test_target_is_refused_unless_its_wrapper_runs_docker(self):
        self.assertIn('podman', C.engine_blocked('podman'))
        self.assertIsNotNone(C.engine_blocked(None))
        self.assertIsNone(C.engine_blocked('docker'))

    def test_wrapper_honors_docker_selection(self):
        both = lambda name: '/usr/bin/' + name
        self.assertEqual(C.wrapper_engine(self.PODMAN_FIRST, {'OCI_EXE': 'docker'}, both), 'docker')

    def test_docker_first_wrapper_chooses_docker_beside_podman(self):
        text = self.PODMAN_FIRST.replace('podman', 'TMP').replace('docker', 'podman').replace('TMP', 'docker')
        self.assertEqual(C.wrapper_engine(text, {}, lambda name: '/usr/bin/' + name), 'docker')

    def test_wrapper_ignoring_the_selection_still_chooses_podman(self):
        text = self.PODMAN_FIRST.replace('if [ -z "$OCI_EXE" ]; then', 'if true; then')
        self.assertEqual(C.wrapper_engine(text, {'OCI_EXE': 'docker'}, lambda name: '/usr/bin/' + name), 'podman')

    def test_wrapper_without_podman_on_path_chooses_docker(self):
        self.assertEqual(C.wrapper_engine(self.PODMAN_FIRST, {}, lambda name: '/usr/bin/docker' if name == 'docker' else None), 'docker')

    def test_reviewed_wrapper_with_docker_is_run(self):
        body = self.PODMAN_FIRST.encode()
        self.assertIsNone(C.wrapper_blocked(body, C.sha256_bytes(body), {'OCI_EXE': 'docker'}, lambda name: '/usr/bin/' + name))

    def test_wrapper_that_overrides_the_selection_is_refused_by_its_bytes(self):
        reviewed = self.PODMAN_FIRST.encode(); changed = b'OCI_EXE=\n' + reviewed
        self.assertEqual(C.wrapper_engine(changed.decode(), {'OCI_EXE': 'docker'}, lambda name: '/usr/bin/' + name), 'docker')
        self.assertEqual(C.wrapper_blocked(changed, C.sha256_bytes(reviewed), {'OCI_EXE': 'docker'}, lambda name: '/usr/bin/' + name),
                         'wrapper differs from its reviewed bytes')

    def test_reviewed_wrapper_without_the_selection_is_refused(self):
        body = self.PODMAN_FIRST.encode()
        self.assertIn('podman', C.wrapper_blocked(body, C.sha256_bytes(body), {}, lambda name: '/usr/bin/' + name))

    def test_wrapper_with_two_images_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'exactly one'):
            C.wrapper_image('DEFAULT_DOCKCROSS_IMAGE=a/b:1\nDEFAULT_DOCKCROSS_IMAGE=a/c:2\n')

    def test_wrapper_image_with_shell_syntax_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'image name'):
            C.wrapper_image('DEFAULT_DOCKCROSS_IMAGE=$(id)\n')

    def tar_members(self, names):
        rows = []
        for name, kind, link in names:
            info = tarfile.TarInfo(name); info.type = kind; info.linkname = link; rows.append(info)
        return rows

    def test_archive_member_outside_top_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'outside its top'):
            C.check_members(self.tar_members([('jdk/bin/java', tarfile.REGTYPE, ''), ('other/x', tarfile.REGTYPE, '')]), 'jdk')

    def test_archive_parent_reference_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'path boundary'):
            C.check_members(self.tar_members([('jdk/../x', tarfile.REGTYPE, '')]), 'jdk')

    def test_archive_hard_link_outside_top_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'hard link'):
            C.check_members(self.tar_members([('jdk/a', tarfile.LNKTYPE, 'etc/passwd')]), 'jdk')

    def test_archive_device_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'device'):
            C.check_members(self.tar_members([('jdk/dev', tarfile.CHRTYPE, '')]), 'jdk')

    def test_valid_archive_extracts_or_refuses_without_filters(self):
        archive = self.root / 'a.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            body = b'#!/bin/sh\n'; info = tarfile.TarInfo('jdk-x/bin/java'); info.size = len(body); info.mode = 0o755
            tar.addfile(info, io.BytesIO(body))
            link = tarfile.TarInfo('jdk-x/legal'); link.type = tarfile.SYMTYPE; link.linkname = 'bin'; tar.addfile(link)
        if hasattr(tarfile, 'data_filter'):
            root = C.extract(archive, self.root / 'out', 'jdk-x')
            self.assertTrue((pathlib.Path(root) / 'bin/java').is_file())
        else:
            with self.assertRaisesRegex(C.Refusal, 'extraction filters required'):
                C.extract(archive, self.root / 'out', 'jdk-x')


class NativeTargets(unittest.TestCase):
    """Drive native_targets with recorded stand-ins for Docker and the stage runner."""

    WRAPPER = ('#!/usr/bin/env bash\nDEFAULT_DOCKCROSS_IMAGE=dockcross/linux-x86:20240529-0dade71\n'
               'if [ -z "$OCI_EXE" ]; then\n    if which podman >/dev/null 2>/dev/null; then\n        OCI_EXE=podman\n'
               '    elif which docker >/dev/null 2>/dev/null; then\n        OCI_EXE=docker\n    fi\nfi\n')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.work = pathlib.Path(self.tmp.name)
        self.copy = self.work / 'copies' / 'download-includes'; (self.copy / 'native').mkdir(parents=True)
        (self.work / 'bin').mkdir()
        for name in ('podman', 'docker'):
            tool = self.work / 'bin' / name; tool.write_text('#!/bin/sh\nexit 0\n'); tool.chmod(0o755)
        self.invoked = []; self.quick_calls = []; self.generated = self.WRAPPER; self.stops = {}; self.incomplete = set()
        self.real_stage = C.run_stage
        saved = {k: getattr(C, k) for k in ('run_stage', 'quick', 'image_names', 'record_image', 'build_environment')}
        self.addCleanup(lambda: [setattr(C, k, v) for k, v in saved.items()])
        reference = 'dockcross/linux-x86@sha256:' + 'f' * 64
        self.profile = {'environment': {}, 'outputs': [], 'images': [{'variable': 'linux-x86-digest', 'reference': reference,
                        'wrapper': 'target/dockcross/dockcross-linux-x86', 'targets': ['linux-x86'],
                        'wrapperSha256': C.sha256_bytes(self.WRAPPER.encode())},
                       {'variable': 'freebsd-crossbuild-digest', 'reference': 'empterdose/freebsd-cross-build@sha256:' + 'e' * 64,
                        'targets': ['freebsd-x86']}]}
        original = C.build_environment
        C.build_environment = lambda profile, stage, roots, home: dict(original(profile, stage, roots, home), PATH=str(self.work / 'bin'))

        def run_stage(common, marker, name, argv, cwd, env, deadline, logs, budget, groups):
            self.invoked.append((name, env.get('OCI_EXE')))
            if name.startswith('wrapper-'):
                target = cwd / argv[1]
                target.parent.mkdir(parents=True, exist_ok=True); target.write_text(self.generated)
            row = {'name': name, 'argv': argv, 'started': True, 'exitCode': 0, 'stopReason': self.stops.get(name)}
            if name in self.incomplete:
                row['teardownIncomplete'] = True
                self.quick_count_at_stop = len(self.quick_calls)
            return row
        C.run_stage = run_stage

        def quick(argv, **kw):
            self.quick_calls.append(argv)
            named = [a for a in argv if '@sha256:' in a]
            return subprocess.CompletedProcess(argv, 0, ('["' + (named[0] if named else reference) + '"] sha256:4127').encode(), b'')
        C.quick = quick
        C.image_names = lambda: set()
        C.record_image = lambda work, name: None

    def tearDown(self):
        self.tmp.cleanup()

    def run_targets(self, environment):
        self.profile['environment'] = environment
        marker = {'work': str(self.work), 'toolRoots': {}}
        stages = []; copies = {}
        C.native_targets(None, marker, self.profile, self.copy, time.monotonic() + 60, self.work, {}, [], self.work, copies, stages)
        return stages

    def test_selected_make_recipe_uses_checked_wrapper_and_default_image(self):
        image = self.profile['images'][0]
        self.generated += ('config=${DOCKCROSS_CONFIG-"$HOME/.dockcross"}\n'
                           'if [ -f "$config" ]; then . "$config"; fi\n'
                           'printf "%s\\n" "${DOCKCROSS_IMAGE-$DEFAULT_DOCKCROSS_IMAGE}" "$@" > used\n')
        image['wrapperSha256'] = C.sha256_bytes(self.generated.encode())
        native = self.copy / 'native'
        wrapper = image['wrapper']
        # The real prerequisite also depends on a target ("dockcross") that creates no file of that name.
        (native / 'Makefile').write_text(
            'dockcross:\n\t@true\n' + wrapper + ': dockcross\n\t@echo replaced > $@\n'
            'linux-x86: ' + wrapper + '\n\t' + wrapper + ' bash -c original-recipe\n')
        (self.work / '.dockcross').write_text('DOCKCROSS_IMAGE=other/image\n')
        stages = self.run_targets({'OCI_EXE': 'docker'})
        command = next(row['argv'] for row in stages if row.get('target') == 'linux-x86')
        self.assertEqual(command[:2], ['script', '-qefc'])
        self.assertEqual(command[3:], ['/dev/null'])
        (native / wrapper).chmod(0o755)
        subprocess.run(['/bin/sh', '-c', command[2]], cwd=native, env={'HOME': str(self.work), 'PATH': os.defpath},
                       check=True, capture_output=True)
        self.assertEqual((native / wrapper).read_text(), self.generated)
        self.assertEqual((native / 'used').read_text().splitlines(),
                         ['dockcross/linux-x86:20240529-0dade71', 'bash', '-c', 'original-recipe'])
        direct = next(row['argv'] for row in stages if row.get('target') == 'freebsd-x86')
        self.assertEqual(direct, ['script', '-qefc', 'exec make freebsd-x86', '/dev/null'])

    def test_windows_targets_build_private_ducible_objects_and_helper(self):
        self.profile = copy.deepcopy(PROFILES['producers']['jline-native'])
        for image in self.profile['images']:
            if image.get('wrapper'):
                image['wrapperSha256'] = C.sha256_bytes(self.WRAPPER.encode())
        stages = self.run_targets({'OCI_EXE': 'docker'})
        commands = {s['name']: s['argv'] for s in stages if s['started']}
        windows = ['win-x86', 'win-x86_64', 'win-arm64']
        native = self.copy / 'native'
        helper = native / 'target/ducible'
        obj = helper / 'src/part.o'
        binary = helper / 'ducible'
        obj.parent.mkdir(parents=True)
        obj.write_text('earlier')
        binary.write_text('earlier')
        neighbor = native / 'target/ducible-unrelated'
        neighbor.write_text('keep')
        (native / 'Makefile').write_text(
            'linux-x86:\n\t@true\n'
            + ' '.join(windows) + ': target/ducible/ducible\n\tcp $< $@\n'
            'target/ducible/ducible: target/ducible/src/part.o\n\tcp $< $@\n'
            'target/ducible/src/part.o:\n\tmkdir -p $(@D)\n\tprintf %s "$$IMAGE" > $@\n')
        for target in ['linux-x86', *windows]:
            with self.subTest(target=target):
                env = {'IMAGE': target, 'PATH': os.defpath}
                if target in windows:
                    subprocess.run(commands['prepare-ducible-' + target], cwd=native, env=env, check=True, capture_output=True)
                command = commands['target-' + target]
                subprocess.run(['/bin/sh', '-c', command[2]], cwd=native, env=env, check=True, capture_output=True)
                owner = 'earlier' if target == 'linux-x86' else target
                self.assertEqual(obj.read_text(), owner)
                self.assertEqual(binary.read_text(), owner)
                self.assertEqual(neighbor.read_text(), 'keep')
        for target in windows:
            self.assertEqual((native / target).read_text(), target)

    def test_preparation_and_unverified_pty_cutoffs_are_not_measured_exhaustion(self):
        target = 'win-x86_64'
        self.profile['images'][0]['targets'] = [target]
        prepare = 'prepare-ducible-' + target
        recipe = 'target-' + target
        native = self.copy / 'native'
        marker = {'work': str(self.work), 'toolRoots': {}, 'buildUid': os.getuid()}
        fixtures = self.work / 'bin'

        def tool(name, body):
            path = fixtures / name
            path.write_text('#!/bin/sh\n' + body + '\n'); path.chmod(0o755)

        # Execute script's command body on platforms with different PTY utility flags.
        tool('script', 'exec /bin/sh -c "$2"')
        tool('make', 'echo started > make-started; exec /bin/sleep 15')
        log_root = self.work / 'logs'
        stand_in = C.run_stage
        def dispatch(common, marker, name, argv, cwd, env, deadline, logs, budget, groups):
            if name in (prepare, recipe):
                return self.real_stage(common, marker, name, argv, cwd, dict(env, PATH=str(fixtures) + ':' + os.defpath),
                                       deadline, logs, budget, identity={}, reap=lambda uid: {'remaining': 0})
            return stand_in(common, marker, name, argv, cwd, env, deadline, logs, budget, groups)

        self.profile['environment'] = {'OCI_EXE': 'docker'}
        for mode, move in [('preparation cutoff', 'exec /bin/sleep 15'), ('recipe cutoff', 'exec /bin/mv "$@"'),
                           ('preparation failure', 'exit 37')]:
            with self.subTest(mode=mode), patch.object(C, 'run_stage', dispatch):
                (native / 'target/ducible').mkdir(parents=True, exist_ok=True)
                (native / 'make-started').unlink(missing_ok=True)
                (log_root / mode).mkdir(parents=True)
                tool('mv', 'echo moving; ' + move)
                stages = []
                C.native_targets(C.load_common(), marker, self.profile, self.copy, time.monotonic() + 1.2,
                                 log_root / mode, PROFILES['budget'], [], self.work, {}, stages)
                rows = {s['name']: s for s in stages}
                self.assertEqual([s['target'] for s in stages if 'target' in s], [target, 'freebsd-x86'])
                prep, make = rows[prepare], rows[recipe]
                self.assertFalse(prep['required'])
                self.assertTrue(prep['started'] and prep['ownedProcessCleanup']['complete'])
                self.assertEqual((log_root / mode / (prepare + '.stdout')).read_text(), 'moving\n')
                self.assertGreater(prep['elapsedSeconds'], 0)
                ran = mode == 'recipe cutoff'
                self.assertEqual(make['started'], ran)
                self.assertEqual((native / 'make-started').exists(), ran)
                if ran:
                    self.assertEqual((prep['stopReason'], prep['exitCode']), (None, 0))
                    self.assertTrue(make['ownedProcessCleanup']['complete'])
                elif mode == 'preparation failure':
                    self.assertEqual((prep['stopReason'], prep['exitCode'], make['stopReason']), (None, 37, 'not-run'))
                else:
                    self.assertEqual(prep['stopReason'], 'window-exhausted')
                self.assertEqual(rows['target-freebsd-x86']['started'], mode == 'preparation failure')
                facets = C.facet_outcomes(stages, outputs(), WINDOW, [recipe, 'target-freebsd-x86'])
                if ran:
                    self.assertEqual(make['stopReason'], 'make-cutoff-unproven')
                self.assertEqual(facets['exhaustedStages'], [])
                self.assertEqual(facets['exhaustedOptionalStages'], [prepare] if mode == 'preparation cutoff' else [])
                self.assertFalse(facets['measuredBudgetExhaustion'])
                self.assertFalse(facets['sourceBuildFacet'])
                self.assertEqual(facets['missingExpectedStages'], [])

    def test_incomplete_teardown_stops_at_pull_wrapper_or_target_with_all_fifteen_rows(self):
        self.profile = copy.deepcopy(PROFILES['producers']['jline-native'])
        images = self.profile['images']
        targets = [target for image in images for target in image['targets']]
        for image in images:
            if image.get('wrapper'):
                image['wrapperSha256'] = C.sha256_bytes(self.WRAPPER.encode())
        sequence = []
        for image in images:
            sequence.append('pull-' + image['variable'])
            if image.get('wrapper'):
                sequence.append('wrapper-' + image['variable'])
            for target in image['targets']:
                if target in ('win-x86', 'win-x86_64', 'win-arm64'):
                    sequence.append('prepare-ducible-' + target)
                sequence.append('target-' + target)
        for halted in ('pull-cross-build-digest', 'pull-linux-x86-digest', 'wrapper-linux-x86-digest',
                       'target-linux-x86_64', 'target-linux-x86', 'prepare-ducible-win-x86',
                       'prepare-ducible-win-x86_64', 'target-win-x86_64', 'prepare-ducible-win-arm64'):
            for primary in ('teardown-incomplete', 'window-exhausted', 'log-bound', 'late-observation'):
                with self.subTest(stage=halted, primary=primary):
                    self.invoked.clear(); self.quick_calls.clear()
                    self.stops = {halted: primary}; self.incomplete = {halted}
                    stages = self.run_targets({'OCI_EXE': 'docker'})
                    reached = sequence[:sequence.index(halted) + 1]
                    self.assertEqual([name for name, _ in self.invoked], reached)
                    self.assertEqual(len(self.quick_calls), self.quick_count_at_stop)
                    rows = [s for s in stages if 'target' in s]
                    self.assertEqual([r['target'] for r in rows], targets)
                    for row in rows:
                        self.assertTrue(row['required'])
                        self.assertEqual(row['started'], row['name'] in reached)
                        if not row['started']:
                            self.assertIsNone(row['exitCode'])
                            self.assertEqual(row['stopReason'], 'not-run')
                            self.assertIn('teardown-incomplete', row['notRunReason'])
                    f = C.facet_outcomes(stages, outputs(), WINDOW, [r['name'] for r in rows])
                    self.assertEqual(f['teardownIncompleteStages'], [halted])
                    self.assertFalse(f['sourceBuildFacet']); self.assertFalse(f['measuredBudgetExhaustion'])

    def test_stopped_download_includes_keeps_every_native_target_unrun(self):
        profile = PROFILES['producers']['jline-native']
        expected = C.expected_required(profile)
        with patch.object(C, 'make_copy', return_value=self.copy), patch.object(C, 'native_targets') as native:
            for primary, incomplete, unrun in [('teardown-incomplete', True, 'not-run'), ('log-bound', True, 'not-run'),
                                               ('window-exhausted', True, 'not-run'), ('late-observation', True, 'not-run'),
                                               ('window-exhausted', False, 'window-exhausted'), ('late-observation', False, 'not-run')]:
                with self.subTest(primary=primary, incomplete=incomplete):
                    self.invoked.clear(); self.stops = {'download-includes': primary}
                    self.incomplete = {'download-includes'} if incomplete else set()
                    stages = []; headers = []
                    C.run_profile(None, {'toolRoots': {}}, profile, 'jline-native', time.monotonic() + 60,
                                  self.work, self.work, {}, stages, {}, headers)
                    self.assertEqual([name for name, _ in self.invoked], ['download-includes'])
                    self.assertEqual([r['name'] for r in stages], expected)
                    self.assertEqual([(r['started'], r['exitCode'], r['stopReason'], r['required']) for r in stages[1:]],
                                     [(False, None, unrun, True)] * 15)
                    self.assertEqual(headers, [])
                    native.assert_not_called()

    def test_raised_teardown_query_keeps_earlier_stages_and_every_unstarted_native_target(self):
        profile = copy.deepcopy(PROFILES['producers']['jline-native'])
        targets = [t for image in profile['images'] for t in image['targets']]
        for image in profile['images']:
            if image.get('wrapper'):
                image['wrapperSha256'] = C.sha256_bytes(self.WRAPPER.encode())
        profile['headers'] = []  # This control isolates scheduling after the header command.
        marker = {'work': str(self.work), 'toolRoots': {}, 'buildUid': os.getuid(), 'buildGid': os.getgid()}
        synthetic_stage = C.run_stage
        for name in ('download-includes', 'wrapper-linux-x86-digest', 'target-freebsd-x86'):
            for fails in (True, False):
                with self.subTest(name=name, fails=fails):
                    self.invoked.clear()
                    logs = self.work / (name + '-' + str(fails)); logs.mkdir()
                    query = ['/bin/ps', '-axo', 'pid=,uid=,pgid=,stat=']
                    def run(common, marker, stage, argv, cwd, env, deadline, logs, budget, groups):
                        entry = synthetic_stage(common, marker, stage, argv, cwd, env, deadline, logs, budget, groups)
                        if stage != name:
                            return entry
                        outcome = subprocess.TimeoutExpired(query, 10) if fails else None
                        with patch.object(C, 'quick', side_effect=outcome, return_value=subprocess.CompletedProcess(query, 0, b'', b'')):
                            return self.real_stage(common, marker, stage, ['/bin/sh', '-c', 'printf reached'],
                                                   cwd, env, deadline, logs, budget, identity={})
                    stages = []
                    with patch.object(C, 'make_copy', return_value=self.copy), patch.object(C, 'run_stage', run):
                        C.run_profile(C.load_common(), marker, profile, 'jline-native', time.monotonic() + 60,
                                      logs, self.work, PROFILES['budget'], stages, {}, [])
                    selected = next(i for i, row in enumerate(stages) if row['name'] == name)
                    row = stages[selected]
                    self.assertEqual((row['started'], row['exitCode'], row['receivedBytes']['stdout']), (True, 0, 7))
                    self.assertEqual(row.get('teardownIncomplete', False), fails)
                    started = [s['name'] for s in stages if s['started']]
                    self.assertEqual([stage for stage, _ in self.invoked], started)
                    self.assertEqual([s['target'] for s in stages if 'target' in s], targets)
                    if fails:
                        self.assertEqual(started, [s['name'] for s in stages[:selected + 1]])
                        self.assertEqual(row['teardownErrors'][0]['argv'], query)
                        self.assertTrue(all(s['required'] and s['exitCode'] is None and s['stopReason'] == 'not-run'
                                            for s in stages[selected + 1:]))
                    else:
                        self.assertEqual(started[-1], 'target-' + targets[-1])
                        self.assertTrue(all(s['started'] for s in stages))
                    facets = C.facet_outcomes(stages, outputs(), WINDOW, C.expected_required(profile))
                    self.assertEqual(facets['missingExpectedStages'], [])
                    self.assertEqual(facets['originalCommandsCompleted'], not fails)
                    self.assertEqual(facets['sourceBuildFacet'], not fails)
                    self.assertFalse(facets['measuredBudgetExhaustion'])

    def test_wrapper_choosing_podman_never_runs_its_target(self):
        stages = self.run_targets({})
        self.assertNotIn('target-linux-x86', [name for name, _ in self.invoked])
        row = [s for s in stages if s['name'] == 'target-linux-x86'][0]
        self.assertEqual((row['started'], row['stopReason']), (False, 'not-run')); self.assertIn('podman', row['notRunReason'])

    def test_wrapper_choosing_docker_runs_its_target(self):
        self.run_targets({'OCI_EXE': 'docker'})
        self.assertIn(('target-linux-x86', 'docker'), self.invoked)
        self.assertIn('target-freebsd-x86', [name for name, _ in self.invoked])

    def test_malformed_wrapper_is_refused_and_later_images_still_run(self):
        self.generated = '#!/usr/bin/env bash\necho no image line\n'
        stages = self.run_targets({'OCI_EXE': 'docker'})
        row = [s for s in stages if s['name'] == 'target-linux-x86'][0]
        self.assertEqual((row['stopReason'], row['notRunReason']), ('not-run', 'wrapper differs from its reviewed bytes'))
        self.assertIn('target-freebsd-x86', [name for name, _ in self.invoked])

    def test_changed_wrapper_is_never_bound_to_an_image(self):
        self.generated = self.WRAPPER.replace('if [ -z "$OCI_EXE" ]', 'OCI_EXE=\nif [ -z "$OCI_EXE" ]')
        self.run_targets({'OCI_EXE': 'docker'})
        self.assertFalse([argv for argv in self.quick_calls if argv[:2] == ['docker', 'tag']])
        self.assertNotIn('target-linux-x86', [name for name, _ in self.invoked])

    def test_deadline_during_wrapper_generation_keeps_the_window_reason(self):
        self.stops['wrapper-linux-x86-digest'] = 'window-exhausted'
        stages = self.run_targets({'OCI_EXE': 'docker'})
        rows = {s['name']: s for s in stages if s['name'].startswith('target-')}
        self.assertEqual({r['stopReason'] for r in rows.values()}, {'window-exhausted'})
        self.assertEqual(set(rows), {'target-linux-x86', 'target-freebsd-x86'})
        f = C.facet_outcomes(stages, outputs(present=False), WINDOW, ['target-linux-x86', 'target-freebsd-x86'])
        self.assertFalse(f['measuredBudgetExhaustion']); self.assertEqual(f['controllerStoppedStages'], [])

    def test_deadline_during_a_pull_keeps_the_window_reason(self):
        self.stops['pull-linux-x86-digest'] = 'window-exhausted'
        stages = self.run_targets({'OCI_EXE': 'docker'})
        self.assertEqual({s['stopReason'] for s in stages if s['name'].startswith('target-')}, {'window-exhausted'})


class Environment(unittest.TestCase):
    def test_environment_is_built_from_the_allowlist_only(self):
        os.environ['A09_SYNTHETIC_SECRET'] = 'synthetic-value-4127'
        try:
            profile = PROFILES['producers']['scala']
            env = C.build_environment(profile, profile['stages'][0], {'temurin-8u472-b08-x64': '/t/jdk8', 'sbt-runner-v1.6.2': '/t/sbt'}, '/w/home')
        finally:
            del os.environ['A09_SYNTHETIC_SECRET']
        self.assertNotIn('A09_SYNTHETIC_SECRET', env)
        self.assertEqual(env['JAVA_HOME'], '/t/jdk8'); self.assertTrue(env['PATH'].startswith('/t/jdk8/bin:/t/sbt/bin:'))
        self.assertEqual((env['SCALA_VER_BASE'], env['SCALA_VER_SUFFIX'], env['TRAVIS']), ('2.13.18', '', 'true'))

    def test_only_jline_native_builds_gain_the_engine_selection(self):
        native = C.build_environment(PROFILES['producers']['jline-native'], {}, {}, '/h')
        self.assertEqual(native['OCI_EXE'], 'docker')
        for name in ('scala', 'scala-asm', 'jline'):
            profile = PROFILES['producers'][name]
            for stage in profile['stages']:
                env = C.build_environment(profile, stage, {t: '/t/' + t for t in PROFILES['tools']}, '/h')
                self.assertNotIn('OCI_EXE', env, name)

    def test_stage_toolchain_overrides_the_profile(self):
        profile = PROFILES['producers']['jline']
        roots = {'temurin-22.0.2+9-x64': '/t/22', 'temurin-23.0.2+7-x64': '/t/23', 'maven-3.9.8': '/t/mvn'}
        self.assertEqual(C.build_environment(profile, profile['stages'][1], roots, '/h')['JAVA_HOME'], '/t/23')
        self.assertEqual(C.build_environment(profile, profile['stages'][0], roots, '/h')['PATH'].split(':')[:2], ['/t/22/bin', '/t/mvn/bin'])

    def test_unresolved_tool_is_refused(self):
        with self.assertRaisesRegex(C.Refusal, 'unresolved tool'):
            C.expand('${jdk:missing}/bin', {})


class Stages(unittest.TestCase):
    """Run synthetic commands as the current user; the build-user sweep is stubbed.

    Every fixture command ends on its own within seconds and writes a bounded amount,
    so one orphaned by a test process that dies abruptly cannot run on or fill a disk.
    Each also carries a per-test token, and cleanup kills the process group of any
    process still carrying it, including after a test error."""

    def setUp(self):
        self.token = 'a09-fixture-' + uuid.uuid4().hex
        self.addCleanup(self.kill_fixtures)
        self.tmp = tempfile.TemporaryDirectory(); self.work = pathlib.Path(self.tmp.name)
        (self.work / 'logs').mkdir(); (self.work / 'logs').chmod(0o755)
        self.common = C.load_common()
        self.marker = {'work': str(self.work), 'buildUid': os.getuid(), 'buildGid': os.getgid()}
        self.budget = dict(PROFILES['budget'])
        self.swept = []

    def tearDown(self):
        self.tmp.cleanup()

    def sh(self, body):
        return ['/bin/sh', '-c', ': ' + self.token + '; ' + body]

    def fixture_groups(self):
        rows = subprocess.run(['/bin/ps', '-axo', 'pid=,pgid=,command='], capture_output=True, text=True, timeout=10).stdout
        return {int(line.split()[1]) for line in rows.splitlines() if self.token in line and len(line.split()) > 2}

    def kill_fixtures(self):
        for group in self.fixture_groups():
            try:
                os.killpg(group, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def run_stage(self, name, argv, seconds):
        return C.run_stage(self.common, self.marker, name, argv, self.work, {'PATH': '/usr/bin:/bin'},
                           time.monotonic() + seconds, self.work / 'logs', self.budget, identity={},
                           reap=lambda uid: self.swept.append(uid) or {'killed': [], 'remaining': 0})

    @unittest.skipUnless(sys.platform == 'linux', 'requires the Linux PTY and procfs')
    def test_real_pty_distinguishes_live_make_from_a_lingering_script(self):
        for mode, body, expected in [
            ('active', 'sleep 2', 'active-at-deadline'),
            ('exited', 'sleep .1; kill -STOP $$(ps -o ppid= -p $$PPID); exit 2', 'exited-before-deadline'),
        ]:
            with self.subTest(mode=mode):
                target = self.token + '-' + mode
                (self.work / 'Makefile').write_text(target + ':\n\t@' + body + '\n')
                row = self.run_stage('target-' + target, ['script', '-qefc', 'exec make ' + target, '/dev/null'], .7)
                evidence = row['makeCutoff']
                self.assertEqual(evidence['state'], expected, row)
                self.assertEqual(C.confirmed_make_cutoff(row), mode == 'active')
                if mode == 'exited':
                    self.assertTrue(evidence['wrapperRunningAtObservation'])
                    self.assertEqual(evidence['makeExitCode'], 2)
                    self.assertLess(evidence['exitObservedMonotonic'], evidence['deadlineMonotonic'])
                    self.assertEqual(row['stopReason'], 'make-cutoff-unproven')
                else:
                    self.assertEqual(row['stopReason'], 'window-exhausted')

    def test_teardown_query_errors_keep_the_started_command_and_independent_observations(self):
        user_ps = ['/bin/ps', '-axo', 'pid=,uid=,pgid=,stat=']
        container_ps = ['docker', 'ps', '-aq', '--no-trunc']
        remove = ['docker', 'rm', '-f', 'synthetic-id']
        group_ps = ['/bin/ps', '-axo', 'pid=,ppid=,pgid=,uid=,stat=']
        operations = [('user', 'reapedBuildUser', user_ps, 10), ('list', 'containers', container_ps, 60),
                      ('remove', 'containers', remove, 120), ('relist', 'containers', container_ps, 60),
                      ('group', 'groupAfterTeardown', group_ps, 1)]
        group_frame = self.common.owned_group_frame
        self.marker.update(dockerGid=os.getgid(), baselineContainers=['baseline-id'])
        for failed in [set(), *({site} for site, _, _, _ in operations), {'user', 'relist', 'group'}]:
            with self.subTest(failed=failed):
                calls = []
                def observe(site, argv, timeout):
                    calls.append(site)
                    if site in failed:
                        raise subprocess.TimeoutExpired(argv, timeout)
                def quick(argv, timeout, **kwargs):
                    if argv == user_ps:
                        site, body = 'user', b''  # Never sweep the real test user's processes.
                    elif argv == container_ps:
                        site = 'relist' if 'list' in calls else 'list'
                        body = b'baseline-id\nsynthetic-id\n' if site == 'list' else b'baseline-id\n'
                    else:
                        self.assertEqual(argv, remove)
                        site, body = 'remove', b''
                    observe(site, argv, timeout)
                    return subprocess.CompletedProcess(argv, 0, body, b'')
                def group(pid, **kwargs):
                    if not kwargs:  # The independent final query, after cleanup_owned's observations.
                        observe('group', group_ps, 1)
                    return group_frame(pid, **kwargs)
                name = 'queries-' + '-'.join(sorted(failed))
                with patch.object(C, 'quick', quick), patch.object(self.common, 'owned_group_frame', group):
                    row = C.run_stage(self.common, self.marker, name, self.sh('printf seen; exit 7'),
                                      self.work, {}, time.monotonic() + 30, self.work / 'logs', self.budget, identity={})
                self.assertEqual((row['started'], row['exitCode'], row['exitObservedInWindow']), (True, 7, True))
                self.assertEqual(row['stdout'], {'bytes': 4, 'sha256': C.sha256_bytes(b'seen')})
                self.assertEqual((row['receivedBytes'], row['outputStreamsOpen']), ({'stdout': 4, 'stderr': 0}, 0))
                self.assertEqual(row.get('teardownErrors', []), [
                    {'operation': field, 'type': 'TimeoutExpired', 'argv': argv, 'timeoutSeconds': timeout}
                    for site, field, argv, timeout in operations if site in failed])
                expected_calls = ['user', 'list']
                if 'list' not in failed:
                    expected_calls.append('remove')
                    if 'remove' not in failed:
                        expected_calls.append('relist')
                self.assertEqual(calls, expected_calls + ['group'])
                self.assertEqual(row['reapedBuildUser'], None if 'user' in failed else {'killed': [], 'remaining': 0})
                self.assertEqual(row['containers'], None if failed & {'list', 'remove', 'relist'} else
                                 {'created': ['synthetic-id'], 'remaining': []})
                self.assertEqual(row['groupAfterTeardown'], None if 'group' in failed else [])
                self.assertEqual(row['stopReason'], 'teardown-incomplete' if failed else None)
                self.assertEqual(row.get('teardownIncomplete', False), bool(failed))

    def test_owned_group_query_failure_withholds_credit_even_when_final_query_succeeds(self):
        group_frame = self.common.owned_group_frame
        for index, phase in enumerate(('group-inspection-or-authority', 'post-wait-group-inspection'), start=1):
            with self.subTest(phase=phase):
                observed = []
                def group(pid, **kwargs):
                    if kwargs:
                        observed.append(pid)
                        if len(observed) == index:
                            raise subprocess.TimeoutExpired(['/bin/ps'], kwargs['timeout'])
                    return group_frame(pid, **kwargs)
                with patch.object(self.common, 'owned_group_frame', group):
                    row = self.run_stage('cleanup-query-' + str(index), self.sh('exit 0'), 30)
                self.assertEqual((row['started'], row['exitCode'], row['groupAfterTeardown']), (True, 0, []))
                self.assertEqual(row['ownedProcessCleanup']['errors'], [{'stage': phase, 'type': 'TimeoutExpired', 'errno': None}])
                self.assertFalse(row['ownedProcessCleanup']['complete'])
                self.assertTrue(row['teardownIncomplete'])
                self.assertEqual(row['stopReason'], 'teardown-incomplete')

    def test_cutoff_keeps_the_observed_exit_but_needs_confirmed_cleanup_for_budget_credit(self):
        group_frame = self.common.owned_group_frame
        for fails in (True, False):
            with self.subTest(fails=fails):
                def group(pid, **kwargs):
                    if fails and not kwargs:
                        raise subprocess.TimeoutExpired(['/bin/ps'], 1)
                    return group_frame(pid, **kwargs)
                with patch.object(self.common, 'owned_group_frame', group):
                    row = self.clocked_stage('cut-query-' + str(fails), 'exec sleep 5')
                self.assertTrue(row['started']); self.assertLess(row['exitCode'], 0)
                self.assertEqual(row['stopReason'], 'window-exhausted')
                self.assertEqual(row.get('teardownIncomplete', False), fails)
                facets = C.facet_outcomes([dict(row, required=True)], outputs(), WINDOW, [row['name']])
                self.assertEqual(facets['measuredBudgetExhaustion'], not fails)
                self.assertFalse(facets['sourceBuildFacet'])

    def test_completed_command_keeps_its_exit_code(self):
        row = self.run_stage('exit', self.sh('echo synthetic; exit 7'), 30)
        self.assertEqual((row['exitCode'], row['stopReason']), (7, None))
        self.assertEqual(row['stdout']['bytes'], len(b'synthetic\n')); self.assertEqual(self.swept, [os.getuid()])
        self.assertTrue(row['ownedProcessCleanup']['groupAbsent'])

    def test_command_running_past_the_window_is_cut_off(self):
        row = self.run_stage('slow', self.sh('sleep 10; exit 0'), 1.5)
        self.assertEqual(row['stopReason'], 'window-exhausted'); self.assertIsNotNone(row['cutoffAt'])
        self.assertLess(row['elapsedSeconds'], 8); self.assertLess(row['exitCode'], 0)
        self.assertTrue(row['ownedProcessCleanup']['groupAbsent'])

    def test_command_after_the_window_never_starts(self):
        row = self.run_stage('late', self.sh('exit 0'), -1)
        self.assertEqual((row['started'], row['stopReason']), (False, 'window-exhausted'))

    def test_exit_after_the_deadline_is_a_cutoff(self):
        row = self.run_stage('late-exit', self.sh('sleep 0.4; exit 0'), 0.15)
        self.assertEqual(row['stopReason'], 'window-exhausted')

    def test_exit_inside_the_window_is_completion(self):
        row = self.run_stage('quick-exit', self.sh('exit 0'), 20)
        self.assertEqual((row['exitCode'], row['stopReason'], row['exitObservedInWindow']), (0, None, True))
        self.assertEqual(row['groupAfterTeardown'], [])

    def clocked_stage(self, name, body):
        """Run with a clock that is inside the window at start and past it, half a second later, at the first check."""
        deadline = 1000.0; calls = []

        def clock():
            calls.append(1)
            if len(calls) == 1:
                return deadline - 10
            if len(calls) == 2:
                time.sleep(0.5)
            return deadline + 1
        return C.run_stage(self.common, self.marker, name, self.sh(body), self.work, {'PATH': '/usr/bin:/bin'},
                           deadline, self.work / 'logs', self.budget, identity={},
                           reap=lambda uid: {'killed': [], 'remaining': 0}, clock=clock)

    def test_exit_first_seen_after_the_deadline_is_a_late_observation(self):
        row = self.clocked_stage('finished', 'exit 0')
        self.assertEqual((row['exitCode'], row['stopReason']), (0, 'late-observation'))

    def test_command_still_running_at_the_deadline_is_a_cutoff(self):
        row = self.clocked_stage('running', 'sleep 5; exit 0')
        self.assertEqual(row['stopReason'], 'window-exhausted'); self.assertLess(row['exitCode'], 0)

    def test_log_bound_applies_after_a_fast_exit(self):
        self.budget['logBytesPerStream'] = 2
        row = self.run_stage('fast', self.sh('printf 01234567; exit 0'), 30)
        self.assertEqual((row['exitCode'], row['stopReason']), (0, 'log-bound'))

    def test_incomplete_teardown_stops_the_profile(self):
        row = C.run_stage(self.common, self.marker, 'leftover', self.sh('exit 0'), self.work, {'PATH': '/usr/bin:/bin'},
                          time.monotonic() + 30, self.work / 'logs', self.budget, identity={},
                          reap=lambda uid: {'killed': [], 'remaining': 1})
        self.assertEqual(row['stopReason'], 'teardown-incomplete'); self.assertTrue(row['teardownIncomplete'])

    def test_log_bound_stops_the_command(self):
        # 64 KiB, sixteen times the bound, then a 20 s hold before a clean exit: only a
        # controller stop yields a signalled exit well inside the hold.
        self.budget['logBytesPerStream'] = 4096
        row = self.run_stage('noisy', self.sh('head -c 65536 /dev/zero; sleep 20; exit 0'), 30)
        self.assertEqual(row['stopReason'], 'log-bound')
        self.assertLess(row['exitCode'], 0); self.assertLess(row['elapsedSeconds'], 15)
        # The log keeps the bound; the count of what arrived shows it was exceeded.
        self.assertEqual(row['stdout']['bytes'], 4096); self.assertGreater(row['receivedBytes']['stdout'], 4096)

    def test_a_log_exactly_at_its_bound_is_not_log_bound(self):
        self.budget['logBytesPerStream'] = 6
        row = self.run_stage('at-bound', self.sh('printf 418273; printf 9 >&2; exit 0'), 30)
        self.assertEqual((row['exitCode'], row['stopReason']), (0, None))
        self.assertEqual((row['stdout']['bytes'], row['receivedBytes']), (6, {'stdout': 6, 'stderr': 1}))
        self.assertEqual((self.work / 'logs' / 'at-bound.stdout').read_bytes(), b'418273')

    def test_the_stage_writes_to_pipes_the_controller_reads_never_to_a_log_file(self):
        row = self.run_stage('piped', self.sh('if [ -p /dev/fd/1 ] && [ -p /dev/fd/2 ]; then echo piped-5813; '
                                              'else echo file-5813; fi; echo err-5813 >&2; exit 0'), 30)
        self.assertEqual((row['exitCode'], row['stopReason'], row['outputStreamsOpen']), (0, None, 0))
        self.assertEqual((self.work / 'logs' / 'piped.stdout').read_bytes(), b'piped-5813\n')
        self.assertEqual((self.work / 'logs' / 'piped.stderr').read_bytes(), b'err-5813\n')
        for name in ('piped.stdout', 'piped.stderr'):
            info = (self.work / 'logs' / name).lstat()
            self.assertEqual((info.st_uid, info.st_mode & 0o777, info.st_nlink), (os.geteuid(), 0o644, 1))

    def test_a_log_directory_others_can_write_is_refused_before_the_stage_starts(self):
        for mode in (0o775, 0o757, 0o777):
            with self.subTest(mode=oct(mode)):
                (self.work / 'logs').chmod(mode)
                with self.assertRaisesRegex(C.Refusal, 'not controller-owned'):
                    self.run_stage('shared-' + oct(mode), self.sh('echo ran > ran-' + oct(mode) + '; exit 0'), 30)
                self.assertEqual(list((self.work / 'logs').iterdir()), [])
                self.assertFalse((self.work / ('ran-' + oct(mode))).exists())
        (self.work / 'logs').chmod(0o755)

    def test_a_linked_log_directory_is_refused_before_the_stage_starts(self):
        real = self.work / 'elsewhere'; real.mkdir(); real.chmod(0o755)
        (self.work / 'logs').rmdir(); (self.work / 'logs').symlink_to(real, target_is_directory=True)
        with self.assertRaisesRegex(C.Refusal, 'not controller-owned'):
            self.run_stage('linked', self.sh('exit 0'), 30)
        self.assertEqual(list(real.iterdir()), [])

    def test_only_the_stage_copies_are_handed_to_the_build_user(self):
        self.assertEqual(C.BUILD_OWNED_DIRECTORIES, ('copies',))

    def detached_holder(self):
        """A child in its own session, outside the stage's group, that keeps the inherited streams for 9 s; it carries the token."""
        return "'%s' -I -S -c 'import os,time;os.setsid();time.sleep(9)' %s" % (sys.executable, self.token)

    def test_a_writer_that_survives_teardown_keeps_the_stage_incomplete(self):
        # The leader exits at once; a child in its own session keeps both streams open and the stubbed sweep leaves it running.
        C.OUTPUT_DRAIN_SECONDS, drain = 1, C.OUTPUT_DRAIN_SECONDS
        try:
            row = self.run_stage('holder', self.sh(self.detached_holder() + ' & exit 0'), 30)
        finally:
            C.OUTPUT_DRAIN_SECONDS = drain
        self.assertEqual(row['exitCode'], 0); self.assertEqual(row['outputStreamsOpen'], 2)
        self.assertEqual(row['stopReason'], 'teardown-incomplete'); self.assertTrue(row['teardownIncomplete'])
        self.assertLess(row['elapsedSeconds'], 8)

    def test_a_writer_the_sweep_stops_lets_the_streams_end(self):
        row = C.run_stage(self.common, self.marker, 'swept', self.sh(self.detached_holder() + ' & exit 0'), self.work,
                          {'PATH': '/usr/bin:/bin'}, time.monotonic() + 30, self.work / 'logs', self.budget, identity={},
                          reap=lambda uid: self.kill_fixtures() or {'killed': [], 'remaining': 0})
        self.assertEqual((row['exitCode'], row['stopReason'], row['outputStreamsOpen']), (0, None, 0))
        self.assertNotIn('teardownIncomplete', row); self.assertLess(row['elapsedSeconds'], 8)

    def test_fixture_cleanup_kills_a_surviving_group(self):
        holder = subprocess.Popen(self.sh('sleep 15; exit 0'), start_new_session=True)
        try:
            self.assertIn(holder.pid, self.fixture_groups())
            self.kill_fixtures()
            self.assertEqual(holder.wait(timeout=5), -signal.SIGKILL)
        finally:
            if holder.poll() is None:
                holder.kill(); holder.wait()


if __name__ == '__main__':
    unittest.main()
