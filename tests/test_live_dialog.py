"""Haejo Live: a web dialog's button over same-named look-alikes, listed read-only only when proven.

helper/LiveDirective.swift keeps one name listed when every other control of
that name is known covered and the one shown is an ordinary, enabled, wholly
visible AXButton inside an AXGroup of subrole AXApplicationDialog on the
window's one top-level web page, every sample point showing it
(HaejoLiveSnapshotBuilder.dialogCollisions, HaejoLiveOcclusion.proveWebDialogs,
HaejoLiveFacts.webDialog), in Safari or Safari Technology Preview in front and
on screen, on a read that completed. It binds nothing, adds nothing to the
wire and writes nothing. Everything else keeps the original protection: the
name stays withheld.

The real helper/LiveDirective.swift is compiled with
tests/fixtures/live_dialog.swift in a temporary directory and run against a
made-up app (integer nodes, parents, subroles and a front-to-back stack of
rectangles, a fake clock). The wires it builds are read by the real
live_screen selector. Nothing here touches AX, an app, the screen, input, the
network or the microphone.
"""
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from haejo import live_screen as ls

ROOT = Path(__file__).resolve().parents[1]
CLT_SWIFTC = '/Library/Developer/CommandLineTools/usr/bin/swiftc'
TARGET = ('arm64' if platform.machine() == 'arm64' else 'x86_64') + '-apple-macos27.0'
ROWS = [20, 21, 22, 23, 24, 25]
AMOUNTS = [20, 22, 24]
TWINS = ('save-page', 'save-old', 'save-en', 'save-btn')
SWIFT_VERSIONS = ('5', '6')


@dataclass(frozen=True)
class Ask:
    kind: str
    query: str = ''
    row: int | None = None
    amount: int | None = None
    corrected: bool = False
    relative: bool = False
    submit_forbidden: bool = False
    deictic: bool = False
    spoken: str = ''


def locate(name):
    return Ask('locate', query=name, spoken=name)


def swiftc():
    # The xcrun shim on PATH (Xcode or the Command Line Tools, as selected), else the CLT one.
    return shutil.which('swiftc') or (CLT_SWIFTC if Path(CLT_SWIFTC).exists() else None)


class _Harness:
    results = {}
    errors = {}

    @classmethod
    def get(cls, version):
        if version not in cls.results and version not in cls.errors:
            with tempfile.TemporaryDirectory(prefix='haejo-live-dialog-') as folder:
                folder = Path(folder)
                shutil.copy(ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
                shutil.copy(ROOT / 'tests' / 'fixtures' / 'live_dialog.swift', folder / 'main.swift')
                built = subprocess.run([swiftc(), '-swift-version', version, '-target', TARGET,
                                        str(folder / 'LiveDirective.swift'), str(folder / 'main.swift'),
                                        '-o', str(folder / 'harness')],
                                       capture_output=True, text=True, timeout=600)
                if built.returncode != 0:
                    cls.errors[version] = built.stderr[-4000:]
                    return None
                ran = subprocess.run([str(folder / 'harness')], capture_output=True, text=True, timeout=60)
                if ran.returncode != 0:
                    cls.errors[version] = ran.stderr[-4000:]
                    return None
                cls.results[version] = json.loads(ran.stdout)
        return cls.results.get(version)


class _Base(unittest.TestCase):
    VERSION = '5'

    @classmethod
    def setUpClass(cls):
        result = _Harness.get(cls.VERSION)
        if result is None:
            # Both language modes must build and run: any error, in the helper
            # or the fixture, fails.
            raise AssertionError(f'dialog harness (Swift {cls.VERSION}) failed: ' + str(_Harness.errors.get(cls.VERSION)))
        cls.r = result

    def assert_withheld(self, value, key=''):
        """The original protection: no 저장 of any kind is listed or located."""
        for name in ('저장', 'Save', '저장 버튼'):
            self.assertNotIn(name, value['labels'], key)
        for identifier in ('dlg-save',) + TWINS:
            self.assertNotIn(identifier, value['identifiers'], key)
        self.assertIsNone(ls.resolve(value['wire'], locate('저장'))[0], key)

    def assert_listed_read_only(self, value, key=''):
        """Exactly the dialog's button, unbound, no value; every covered twin withheld."""
        self.assertEqual(['저장'], [label for label in value['labels'] if label in ('저장', 'Save', '저장 버튼')], key)
        self.assertIn('dlg-save', value['identifiers'], key)
        for identifier in TWINS:
            self.assertNotIn(identifier, value['identifiers'], key)
        self.assertEqual('', value['bindings']['dlg-save'], key)
        self.assertEqual({''}, {v for i, v in zip(value['identifiers'], value['values']) if i == 'dlg-save'}, key)
        candidate, why = ls.resolve(value['wire'], locate('저장'))
        self.assertEqual('dlg-save', candidate.identifier if candidate else None, why)

    def assert_wire_unchanged(self, value, key=''):
        self.assertEqual(set(ls._ITEM_KEYS), set(value['wire_keys']), key)
        self.assertLessEqual(set(value['top_keys']), set(ls._LIVE_KEYS) | set(ls._LIVE_OPTIONAL), key)
        self.assertGreaterEqual(set(value['top_keys']), set(ls._LIVE_KEYS), key)
        self.assertNotRegex(value['wire_text'].lower(), r'dialog|modal|web_dialog|webdialog', key)


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class ProofPointTests(_Base):
    def test_nine_points_the_ordinary_centre_and_edges_corners_further_in(self):
        p = self.r['points']
        inset = p['corner_inset']
        self.assertGreaterEqual(inset, 2.25, 'never closer to a corner than the input check')
        dialog, full = p['dialog'], p['full']
        self.assertEqual(p['full_points'], len(dialog))
        self.assertEqual(full[:5], dialog[:5], 'same centre and edge middles, same order')
        # 90x30 at (620, 380): corners `inset` inside both edges.
        self.assertEqual([[620 + inset, 380 + inset], [710 - inset, 380 + inset], [710 - inset, 410 - inset],
                          [620 + inset, 410 - inset]], [[round(x, 6), round(y, 6)] for x, y in dialog[5:]])
        self.assertEqual(len(dialog), len({tuple(point) for point in dialog}))

    def test_nothing_to_prove_outside_the_window_or_an_unknown_view(self):
        self.assertEqual([], self.r['points']['outside'])
        self.assertEqual([], self.r['points']['unknown_view'])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class DialogCollisionTests(_Base):
    def c(self, key):
        return self.r['collisions'][key]

    def test_one_shown_enabled_button_over_covered_enabled_and_disabled_lookalikes(self):
        self.assertEqual([45], self.c('base'))
        self.assertEqual([45], self.c('one_twin'))

    def test_no_collision_without_a_covered_twin_or_a_shown_button(self):
        for key in ('no_twin', 'no_shown', 'no_covered_anywhere'):
            self.assertEqual([], self.c(key), key)

    def test_any_twin_not_affirmatively_covered_and_wholly_visible_refuses(self):
        for key in ('twin_unasked', 'twin_unknown', 'twin_path_unknown', 'twin_clipped', 'twin_viewport_unknown',
                    'twin_tiny'):
            self.assertEqual([], self.c(key), key)

    def test_a_second_shown_control_enabled_or_not_refuses(self):
        for key in ('twin_shown_enabled', 'twin_shown_disabled'):
            self.assertEqual([], self.c(key), key)

    def test_the_shown_one_must_be_an_enabled_wholly_visible_ordinary_button(self):
        for key in ('shown_disabled', 'shown_link', 'shown_text_field', 'shown_path_unknown', 'shown_clipped',
                    'shown_viewport_unknown', 'shown_secure'):
            self.assertEqual([], self.c(key), key)

    def test_any_same_named_would_be_target_anywhere_refuses(self):
        for key in ('candidate_visible', 'candidate_covered', 'candidate_offscreen', 'candidate_unasked',
                    'candidate_amount_named'):
            self.assertEqual([], self.c(key), key)

    def test_a_lookalike_outside_the_window_is_ignored_as_it_always_was(self):
        # Never listable, so it never hid a name before; it changes nothing here.
        self.assertEqual([45], self.c('twin_outside_window'))


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class BuilderTests(_Base):
    def b(self, key):
        return self.r['build'][key]

    def test_proven_in_safari_or_technology_preview_lists_only_the_dialog_button(self):
        for key in ('safari', 'stp'):
            with self.subTest(app=key):
                value = self.b(key)
                self.assert_listed_read_only(value, key)
                self.assertEqual([], value['bound'])
                self.assert_wire_unchanged(value, key)

    def test_without_the_proof_on_the_shown_button_the_name_stays_withheld(self):
        for key in ('not_proven', 'flag_on_twin'):
            self.assert_withheld(self.b(key), key)

    def test_other_apps_background_or_partial_reads_keep_the_original_protection(self):
        for key in ('chrome', 'unknown_bundle', 'safari_lookalike_bundle', 'background_app', 'window_not_front',
                    'off_screen', 'read_partial'):
            with self.subTest(case=key):
                self.assert_withheld(self.b(key), key)
                self.assertIn('도움말', self.b(key)['labels'], 'other names unaffected')

    def test_uncertain_duplicate_or_candidate_collisions_keep_the_original_protection(self):
        for key in ('twin_unknown', 'duplicate_shown', 'candidate_covered', 'candidate_offscreen'):
            self.assert_withheld(self.b(key), key)
        self.assertIs(self.b('twin_unknown')['complete'], False)
        self.assertIs(self.b('candidate_covered')['complete'], False)
        self.assertIs(self.b('candidate_offscreen')['complete'], False)


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class ObservationTests(_Base):
    def o(self, key):
        return self.r['observe'][key]

    def test_safari_and_technology_preview_prove_and_list_the_dialog_button(self):
        for key in ('safari', 'stp'):
            with self.subTest(app=key):
                value = self.o(key)
                self.assertEqual([45], value['web_dialog'])
                self.assertEqual('shown', value['verdicts']['45'])
                for twin in ('40', '41', '42', '43'):
                    self.assertEqual('covered', value['verdicts'][twin], twin)
                self.assert_listed_read_only(value, key)
                self.assertIn('취소', value['labels'])
                # The rows still bind as before and nothing new is bound (submit
                # buttons bind in Safari only, the fixture's app, as always).
                rows = ROWS if key == 'safari' else AMOUNTS
                self.assertIs(value['complete'], True)
                self.assertEqual(rows, value['bound'])
                self.assertEqual(rows, value['kinds'])
                self.assert_wire_unchanged(value, key)
                # Only the AXGroups between the button and its web area are asked, inner first.
                self.assertEqual([14, 13], value['subrole_reads'])
                candidate, why = ls.resolve(value['wire'], Ask('set_amount', row=2, amount=3000))
                self.assertEqual(('haejo-live-food-amount', 2), (candidate.identifier, candidate.row), why)

    def test_a_full_page_modal_lists_the_button_and_binds_nothing(self):
        value = self.o('full_page_modal')
        self.assertEqual([45], value['web_dialog'])
        self.assert_listed_read_only(value, 'full_page_modal')
        self.assertIs(value['complete'], False)
        self.assertEqual([], value['bound'])
        self.assertNotIn('제출', value['labels'])
        self.assert_wire_unchanged(value)

    def test_proven_elsewhere_is_never_listed_outside_safari_in_front(self):
        for key in ('chrome', 'unknown_bundle', 'background_app', 'window_not_front', 'off_screen'):
            with self.subTest(case=key):
                value = self.o(key)
                self.assertEqual([45], value['web_dialog'], 'the proof is facts only')
                self.assert_withheld(value, key)
                self.assertEqual([], [i for i in value['bound'] if i >= 40])

    def test_without_a_collision_nothing_extra_is_read_and_the_button_lists_as_before(self):
        value = self.o('no_collision')
        self.assertEqual([], value['subrole_reads'])
        self.assertEqual([], value['web_dialog'])
        self.assertEqual(['저장'], [label for label in value['labels'] if label == '저장'])
        self.assertEqual('', value['bindings']['dlg-save'])

    def test_only_the_proof_sets_the_flag(self):
        for key in ('no_subrole_reader', 'stale_flags_cleared'):
            with self.subTest(case=key):
                value = self.o(key)
                self.assertEqual([], value['web_dialog'])
                self.assert_withheld(value, key)
        self.assertEqual([], self.o('no_subrole_reader')['subrole_reads'])

    def test_unproven_dialog_paths_keep_the_original_protection(self):
        for key in ('subrole_unreadable', 'not_a_dialog', 'dialog_not_a_group', 'dialog_above_web_area',
                    'native_dialog', 'nested_web_dialog', 'dialog_button_corner_covered', 'dialog_button_disabled',
                    'dialog_button_link', 'dialog_button_clipped', 'stopped_during_proof', 'no_time_for_proof'):
            with self.subTest(case=key):
                value = self.o(key)
                self.assertEqual([], value['web_dialog'])
                self.assert_withheld(value, key)
                self.assert_wire_unchanged(value, key)
        self.assertNotIn(16, self.o('dialog_above_web_area')['subrole_reads'], 'never above the web area')
        self.assertEqual([], self.o('native_dialog')['subrole_reads'])
        self.assertEqual([], self.o('nested_web_dialog')['subrole_reads'])
        self.assertIs(self.o('stopped_during_proof')['read_complete'], False)
        # The centre showed it (ordinary pass); a corner did not (the proof's nine points).
        self.assertEqual('shown', self.o('dialog_button_corner_covered')['verdicts']['45'])

    def test_duplicates_or_uncertain_lookalikes_keep_the_original_protection(self):
        for key in ('duplicate_visible', 'duplicate_visible_disabled', 'twin_unanswered', 'twin_path_unreadable',
                    'twin_clipped'):
            with self.subTest(case=key):
                value = self.o(key)
                self.assertEqual([], value['web_dialog'])
                self.assert_withheld(value, key)
                self.assertNotIn('save-footer', value['identifiers'])
        for key in ('twin_unanswered', 'twin_path_unreadable'):
            self.assertEqual('unknown', self.o(key)['verdicts']['40'], key)
            self.assertIs(self.o(key)['complete'], False, key)
            self.assertEqual([], self.o(key)['bound'], key)

    def test_any_same_named_submit_candidate_keeps_the_original_protection(self):
        for key in ('hidden_submit_candidate', 'offscreen_submit_candidate', 'visible_submit_candidate'):
            with self.subTest(case=key):
                value = self.o(key)
                self.assertEqual([], value['collisions'])
                self.assertEqual([], value['web_dialog'])
                self.assert_withheld(value, key)
                self.assertNotIn('haejo-live-save-submit', value['identifiers'])
                self.assertIs(value['complete'], False)
                self.assertEqual([], value['bound'])


@unittest.skipUnless(sys.platform == 'darwin' and swiftc(), 'Swift toolchain required')
class Swift6Tests(_Base):
    """The same harness compiles and agrees in the Swift 6 language mode."""
    VERSION = '6'

    def test_same_results_as_swift_5(self):
        five = _Harness.get('5')
        self.assertIsNotNone(five, _Harness.errors.get('5'))
        self.assertEqual(five, self.r)


@unittest.skipUnless(sys.platform == 'darwin', 'macOS helper sources')
class SourceTests(unittest.TestCase):
    """The proof only reads; the flag never reaches a binding, a hash or the wire."""

    @classmethod
    def setUpClass(cls):
        cls.directive = (ROOT / 'helper' / 'LiveDirective.swift').read_text()

    def body(self, start, end):
        i = self.directive.index(start)
        return self.directive[i:self.directive.index(end, i)]

    def test_proof_and_collisions_never_write_or_act(self):
        for start, end in (('static func proveWebDialogs<', 'static func recallOverflow<'),
                           ('static func dialogCollisions(', 'static func listable(')):
            body = self.body(start, end)
            self.assertNotRegex(body, r'AXUIElement(SetAttributeValue|PerformAction|SetMessagingTimeout)', start)
            self.assertNotRegex(body, r'\.binding\s*=|\.kind\s*=|\.value\s*=', start)

    def test_the_flag_is_never_hashed_or_put_on_the_wire(self):
        self.assertNotIn('webDialog', self.body('enum HaejoLiveBinding {', 'enum HaejoLiveSnapshotBuilder {'))
        self.assertNotIn('webDialog', self.body('    var wire: [String: Any]? {', '\n}\n'))
        self.assertNotIn('dialog', set(ls._ITEM_KEYS) | set(ls._LIVE_KEYS) | set(ls._LIVE_OPTIONAL))

    def test_the_flag_is_set_only_by_the_proof_and_cleared_first(self):
        sets = [m.start() for m in re.finditer(r'facts\.webDialog = true', self.directive)]
        proof = self.body('static func proveWebDialogs<', 'static func recallOverflow<')
        self.assertEqual(1, len(sets))
        self.assertIn('elements[i].facts.webDialog = true', proof)
        observe = self.body('    static func observe<Node>(_ elements: inout', 'static func proveWebDialogs<')
        self.assertLess(observe.index('facts.webDialog = false'), observe.index('proveWebDialogs(&elements'))

    def test_the_recheck_before_an_input_never_uses_the_proof(self):
        recheck = self.body('    static func binding<Node>(epoch: String, scope: HaejoLiveScope, index: Int, node: Node',
                            '\n    }\n')
        for name in ('webDialog', 'proveWebDialogs', 'dialogCollisions', 'subrole'):
            self.assertNotIn(name, recheck, name)

    def test_production_probe_reads_the_subrole_only(self):
        probe = self.body('static func hitProbe(', 'private static func unboundedFacts')
        sub = probe[probe.index('subrole: {'):]
        self.assertIn('AXUIElementCopyAttributeValue(node, kAXSubroleAttribute as CFString', sub)
        self.assertNotRegex(sub, r'AXUIElement(SetAttributeValue|PerformAction)')

    def test_cover_reads_are_installed_once_under_a_private_lock(self):
        box = self.body('    private final class Installed: @unchecked Sendable {', '    private static let box = Installed()')
        self.assertIn('private let lock = NSLock()', box)
        self.assertIn('private var reads: DockReads? = nil', box)
        self.assertIn('if reads == nil { reads = new }', box)
        self.assertEqual(2, box.count('lock.lock(); defer { lock.unlock() }'))
        self.assertNotIn('nonisolated', self.directive)
        self.assertEqual(3, self.directive.count(': @unchecked Sendable {'),
                         'only the locked boxes (epochs, in-flight, cover reads)')

    def test_only_safari_and_technology_preview(self):
        self.assertIn('static let webDialogBundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]',
                      self.directive)


if __name__ == '__main__':
    unittest.main()
