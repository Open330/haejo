"""Haejo Live tab identity (`--live-tab-watch`) in the helper.

Behaviour: the pure `// BEGIN LiveTabIdentity` .. `// END LiveTabIdentity`
section of helper/ParallelWindows.swift is extracted, appended with
tests/fixtures/live_tab_identity.swift and compiled with nothing imported
(standard library only) under Swift 5 and Swift 6 language modes. Nodes are
synthetic integers; no accessibility, Safari, screen, input, network or file
outside a temporary directory is touched, and nothing is signed.

Source shape: the dedicated watch handler in helper/HaejoHelper.swift runs
only after peer authentication, before any ordinary session state, speaks a
single-byte alphabet once, and leaves the regular helper untouched.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'helper/HaejoHelper.swift'
PARALLEL = ROOT / 'helper/ParallelWindows.swift'
FIXTURE = ROOT / 'tests/fixtures/live_tab_identity.swift'
BEGIN, END = '// BEGIN LiveTabIdentity', '// END LiveTabIdentity'
SWIFTC = shutil.which('swiftc')  # xcrun-selected toolchain, as in test_live_agent_intent.py
SAFARI, PREVIEW = 'com.apple.Safari', 'com.apple.SafariTechnologyPreview'
FLAG = '--live-tab-watch'


def pure_section():
    source = PARALLEL.read_text()
    return source[source.index(BEGIN):source.index(END) + len(END)]


def target():
    """Explicit deployment target from signing.sh, same strategy as test_live_agent_intent.py."""
    found = re.search(r'^HAEJO_MACOS_TARGET=(\d+\.\d+)$', (ROOT / 'signing.sh').read_text(), re.M)
    return ['-target', f'arm64-apple-macos{found.group(1)}'] if found else []


def code_only(text):
    """Drop whole-line comments; URL literals keep their `//`."""
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('//'))


def encode_argv(argv):
    return ' '.join(field.encode().hex() if field else '-' for field in argv)


def top_level_args(text, start):
    """Arguments of the call whose '(' is at text[start], split at depth 0."""
    depth, current, args, i = 0, '', [], start
    while True:
        ch = text[i]
        if ch == '(':
            depth += 1
            if depth > 1:
                current += ch
        elif ch == ')':
            depth -= 1
            if depth == 0:
                args.append(current.strip())
                return args
            current += ch
        elif ch == ',' and depth == 1:
            args.append(current.strip())
            current = ''
        else:
            current += ch
        i += 1


def call_args(block, name):
    out = []
    for m in re.finditer(r'(?<![\w.])' + re.escape(name) + r'\(', block):
        if block[max(0, m.start() - 5):m.start()] == 'func ':
            continue
        out.append(top_level_args(block, m.end() - 1))
    return out


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class TabIdentityBehaviour(unittest.TestCase):
    """The extracted section, run over synthetic reads."""

    runs = {}

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='haejo-live-tab-identity-')
        base = Path(cls.folder.name)
        main = base / 'main.swift'
        main.write_text(pure_section() + '\n\n' + FIXTURE.read_text())
        cls.binaries = {}
        for version in ('5', '6'):
            binary = base / f'identity{version}'
            built = subprocess.run([SWIFTC, *target(), '-swift-version', version, str(main), '-o', str(binary)],
                                   capture_output=True, text=True, timeout=600)
            if built.returncode != 0:
                if version == '6' and 'swift-version' in built.stderr and 'invalid value' in built.stderr:
                    continue  # toolchain predates Swift 6 language mode
                raise AssertionError(f'Swift {version} build failed:\n{built.stderr[-4000:]}')
            cls.binaries[version] = binary
        if '5' not in cls.binaries:
            raise AssertionError('Swift 5 build missing')
        cls.cases = {}
        for version, binary in cls.binaries.items():
            ran = subprocess.run([str(binary)], input='cases\n', capture_output=True, text=True, timeout=60)
            if ran.returncode != 0:
                raise AssertionError(ran.stderr[-4000:])
            rows = [line.split('\t', 1) for line in ran.stdout.splitlines()]
            keys = [k for k, _ in rows]
            assert len(keys) == len(set(keys)), 'fixture keys are unique'
            cls.cases[version] = dict(rows)
        cls.out = cls.cases['5']

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def parse(self, argvs, version='5'):
        stdin = 'argv\n' + ''.join(encode_argv(a) + '\n' for a in argvs)
        ran = subprocess.run([str(self.binaries[version])], input=stdin, capture_output=True, text=True, timeout=60)
        self.assertEqual(0, ran.returncode, ran.stderr)
        lines = ran.stdout.splitlines()
        self.assertEqual(len(argvs), len(lines))
        return lines

    def expect(self, prefix, table):
        for name, value in table.items():
            with self.subTest(case=f'{prefix}.{name}'):
                self.assertEqual(value, self.out[f'{prefix}.{name}'])

    # -- language modes --------------------------------------------------------

    def test_swift5_and_swift6_agree(self):
        if '6' not in self.binaries:
            self.skipTest('Swift 6 language mode unavailable in this toolchain')
        self.assertEqual(self.cases['5'], self.cases['6'])
        argv = [['h', '--connect', '/r/s', FLAG, SAFARI, '4242', '77'], [FLAG, SAFARI, '0', '1']]
        self.assertEqual(self.parse(argv, '5'), self.parse(argv, '6'))

    # -- wire alphabet ---------------------------------------------------------

    def test_wire_is_six_distinct_ascii_bytes(self):
        self.expect('byte', {'begin': 'B', 'ready': 'R', 'check': 'C', 'same': 'Y', 'changed': 'N',
                             'unverifiable': 'U'})
        self.expect('verdict', {'same': 'Y', 'changed': 'N', 'unverifiable': 'U'})
        self.expect('const', {'flag': FLAG, 'bundles': f'{SAFARI},{PREVIEW}', 'maxTabs': '256',
                              'maxURLBytes': '8192', 'beginTimeout': '3.0', 'absoluteDeadline': '100.0'})

    def test_no_raw_output_only_verdict_letters(self):
        # Every judgement the section can produce is one of three letters; no
        # URL, node or title ever reaches the verdict.
        # verdict.pairs / verdict.pairs_wrong are numeric counters, not
        # verdicts; they are asserted exactly below and excluded here.
        counters = {'verdict.pairs', 'verdict.pairs_wrong'}
        letters = [key for key in self.out
                   if key.startswith('compare.') or (key.startswith('verdict.') and key not in counters)]
        self.assertIn('verdict.YY', letters)
        self.assertIn('verdict.reload_then_same', letters)
        for key in letters:
            with self.subTest(key=key):
                self.assertIn(self.out[key], ('Y', 'N', 'U'))
        self.assertEqual('36', self.out['verdict.pairs'])
        self.assertEqual('0', self.out['verdict.pairs_wrong'])
        self.assertFalse(any('example.test' in v for v in self.out.values()))

    # -- argv -----------------------------------------------------------------

    def test_argv_accepts_the_launcher_shape_only(self):
        good = ['/x/haejo-helper', '--connect', '/tmp/r/helper.sock', FLAG, SAFARI, '4242', '77']

        def at(index, value):
            out = list(good); out[index] = value; return out
        accepted = [good, at(4, PREVIEW), at(5, str(2**31 - 1)), at(6, str(2**32 - 1)), at(5, '1'), at(6, '1'),
                    [FLAG, SAFARI, '9', '8']]
        self.assertEqual(['ok com.apple.Safari 4242 77', 'ok com.apple.SafariTechnologyPreview 4242 77',
                          f'ok com.apple.Safari {2**31 - 1} 77', f'ok com.apple.Safari 4242 {2**32 - 1}',
                          'ok com.apple.Safari 1 77', 'ok com.apple.Safari 4242 1', 'ok com.apple.Safari 9 8'],
                         self.parse(accepted))

    def test_argv_malformed_pid_window_bundle_or_flag_is_refused(self):
        good = ['/x/haejo-helper', '--connect', '/tmp/r/helper.sock', FLAG, SAFARI, '4242', '77']

        def at(index, value):
            out = list(good); out[index] = value; return out
        refused = [
            [], ['/x/haejo-helper'], good[:-1], good[:-2], good[:4],
            good[:3] + ['--LIVE-TAB-WATCH'] + good[4:], good[:3] + ['--live-tab-watch=1'] + good[4:],
            good[:3] + [' ' + FLAG] + good[4:], good[:3] + good[4:],
            good + [FLAG], [FLAG] + good, good[:3] + [FLAG, FLAG, SAFARI, '1', '1'],
            at(4, 'com.apple.safari'), at(4, 'com.google.Chrome'), at(4, 'com.apple.Safari.'),
            at(4, 'com.apple.Safari\n'), at(4, ' com.apple.Safari'), at(4, ''), at(4, 'open330.haejo.app'),
            at(5, '0'), at(5, '042'), at(5, '-1'), at(5, '+1'), at(5, str(2**31)), at(5, '1.0'), at(5, ' 1'),
            at(5, '1\n'), at(5, '\uff11'), at(5, '0x10'), at(5, ''), at(5, '12345678901'), at(5, '\u0661'),
            at(6, '0'), at(6, '07'), at(6, str(2**32)), at(6, '1\n'), at(6, ''), at(6, '-77'), at(6, '77 '),
            at(6, '99999999999'),
        ]
        self.assertEqual(['nil'] * len(refused), self.parse(refused))

    def test_gap_argv_refuses_trailing_fields(self):
        # Regression: the launcher appends `--live-tab-watch bundle pid window`
        # last, and parse() requires that exact suffix (`argv.count == i + 4`),
        # so anything after the window id is refused.
        good = ['/x/haejo-helper', '--connect', '/tmp/r/helper.sock', FLAG, SAFARI, '4242', '77']
        self.assertEqual(['nil', 'nil', 'nil', 'nil'],
                         self.parse([good + ['extra'], good + ['--connect', '/tmp/other'], good + [''],
                                     good + ['77']]))
        self.assertEqual(['ok com.apple.Safari 4242 77'], self.parse([good]))

    def test_decimal_is_canonical_positive_ascii(self):
        self.expect('decimal', {'one': '1', 'max32': '2147483647', 'over32': 'nil', 'zero': 'nil', 'lead0': 'nil',
                                'sign': 'nil', 'neg': 'nil', 'space': 'nil', 'nl': 'nil', 'dot': 'nil',
                                'hex': 'nil', 'wide': 'nil', 'empty': 'nil', 'eleven': 'nil', 'arabic': 'nil'})

    # -- URL ------------------------------------------------------------------

    def test_url_is_kept_whole_or_refused(self):
        self.expect('url', {
            'https': 'kept', 'http': 'kept', 'file': 'kept', 'upper': 'kept', 'fragment_only_differs': 'kept',
            'max_bytes': 'kept',
            'nil': 'nil', 'empty': 'nil', 'scheme_only': 'nil', 'file_only': 'nil', 'about': 'nil',
            'javascript': 'nil', 'data': 'nil', 'ftp': 'nil', 'blob': 'nil', 'space': 'nil', 'tab': 'nil',
            'newline': 'nil', 'del': 'nil', 'nul': 'nil', 'leading_space': 'nil', 'over_bytes': 'nil'})
        self.assertEqual('8192', self.out['url.max_bytes_count'])
        self.assertEqual('yes', self.out['read.url_kept'])
        self.assertEqual('yes', self.out['read.url_kept_fragment'], 'fragments are part of the identity')

    # -- tab strip ------------------------------------------------------------

    def test_unsafe_tab_states_are_unreadable(self):
        self.expect('strip', {
            'one_bar': 'tabs 101 1 3', 'single_page': 'single', 'lone_tab': 'tabs 100 0 1',
            'max_tabs': 'tabs 1007 7 256',
            'single_page_incomplete': 'nil', 'bar_incomplete': 'nil', 'empty_bar': 'nil',
            'unstated_other': 'nil', 'unstated_selected': 'nil', 'all_unstated': 'nil',
            'two_selected': 'nil', 'none_selected': 'nil', 'duplicate_node': 'nil',
            'duplicate_selected_node': 'nil', 'nested_bars': 'nil', 'same_bar_twice': 'nil',
            'over_max_tabs': 'nil'})

    # -- one read -------------------------------------------------------------

    def test_read_needs_every_fact_and_one_web_area(self):
        self.assertEqual('page w77 n1 a10 tabs 101 1 3', self.out['read.ok'])
        self.assertEqual('page w77 n1 a10 single', self.out['read.single_page'])
        for name in ('incomplete_single', 'incomplete_tabs', 'no_web_area', 'two_web_areas',
                     'same_web_area_twice', 'start_nil', 'start_zero', 'start_negative', 'start_nan',
                     'start_inf', 'window_zero', 'no_url', 'about_blank', 'ambiguous_strip', 'unstated_strip',
                     'nested_bars'):
            with self.subTest(name=name):
                self.assertEqual('unreadable', self.out[f'read.{name}'])

    # -- compare --------------------------------------------------------------

    def test_identity_holds_only_when_everything_is_equal(self):
        self.expect('compare', {'identical': 'Y', 'single_identical': 'Y',
                                # Others moved around the selected tab, which kept its slot.
                                'tab_reordered_others_only': 'Y'})

    def test_window_pid_and_owner_changes_are_changed(self):
        self.expect('compare', {'moved_owner_or_front_app': 'N', 'process_restarted': 'N',
                                'window_id_changed': 'N', 'window_node_changed': 'N'})

    def test_document_changes_are_changed_including_fragment(self):
        self.expect('compare', {'url_changed': 'N', 'query_changed': 'N', 'fragment_changed': 'N',
                                'fragment_removed': 'N', 'case_changed': 'N', 'single_url_changed': 'N'})

    def test_same_url_with_the_selected_tab_switched_is_changed(self):
        self.expect('compare', {'same_url_tab_switched': 'N', 'same_url_tab_switched_same_web_area': 'N',
                                'duplicate_url_title_other_tab': 'N', 'selected_tab_replaced_same_slot': 'N'})

    def test_tab_removal_reorder_and_bar_changes_are_changed(self):
        self.expect('compare', {'tab_reordered_selected_moved': 'N', 'other_tab_removed': 'N',
                                'earlier_tab_removed': 'N', 'tab_added': 'N', 'tab_bar_disappeared': 'N',
                                'single_tab_bar_appeared': 'N'})

    def test_reload_and_ambiguity_are_unverifiable_never_same(self):
        self.expect('compare', {'unreadable': 'U', 'page_reload': 'U', 'single_reload': 'U',
                                'now_ambiguous': 'U', 'now_two_web_areas': 'U', 'now_incomplete': 'U',
                                'single_incomplete': 'U'})

    def test_exhaustive_facts_never_yield_a_false_same(self):
        self.assertEqual('320', self.out['exhaustive.total'])
        self.assertEqual('0', self.out['exhaustive.wrong'])
        self.assertEqual('0', self.out['exhaustive.false_same'])

    # -- baseline and recheck -------------------------------------------------

    def test_baseline_needs_two_agreeing_reads(self):
        self.assertEqual('page w77 n1 a10 tabs 101 1 3', self.out['baseline.ok'])
        self.assertEqual('page w77 n1 a10 single', self.out['baseline.single_page'])
        for name in ('first_unreadable', 'first_moved', 'second_unreadable', 'second_moved', 'reload_between',
                     'tab_switch_between', 'fragment_between', 'ambiguous'):
            with self.subTest(name=name):
                self.assertEqual('nil', self.out[f'baseline.{name}'])

    def test_recheck_change_wins_and_same_needs_both(self):
        self.assertEqual('36', self.out['verdict.pairs'])
        self.assertEqual('0', self.out['verdict.pairs_wrong'])
        self.expect('verdict', {'YY': 'Y', 'YU': 'U', 'UY': 'U', 'YN': 'N', 'NY': 'N', 'UN': 'N',
                                'reload_then_same': 'U'})


class TabIdentitySourceShape(unittest.TestCase):
    """Static checks; no build."""

    @classmethod
    def setUpClass(cls):
        cls.helper = HELPER.read_text()
        cls.parallel = PARALLEL.read_text()
        h = cls.helper
        cls.serve_launcher = h[h.index('@Sendable func serveLauncher(at path: String) -> Never {'):
                               h.index('enum LiveTabWireEvent')]
        cls.wire = h[h.index('enum LiveTabWireEvent'):h.index('/// Write the whole frame')]
        cls.watch = h[h.index('@Sendable func liveTabWatch(_ conn: Int32) -> Never {'):
                      h.index('/// Write the whole frame')]
        p = cls.parallel
        start = p.index('struct LiveTabProbe {')
        cls.probe = p[start:p.index('\n}\n', start) + 3]
        cls.live_region = p[p.index('// MARK: - Live tab continuity'):p.index('\n}\n', start) + 3]

    # -- pure section ---------------------------------------------------------

    def test_section_markers_are_unique_and_ordered(self):
        self.assertEqual(1, self.parallel.count(BEGIN))
        self.assertEqual(1, self.parallel.count(END))
        self.assertLess(self.parallel.index(BEGIN), self.parallel.index(END))
        for other in (HELPER, ROOT / 'launcher/haejo.swift'):
            self.assertNotIn(BEGIN, other.read_text())

    def test_section_is_pure_standard_library(self):
        code = code_only(pure_section())
        for absent in ('import ', 'Foundation', 'AXUIElement', 'CFEqual', 'CFGetTypeID', 'NSRunningApplication',
                       'NSWorkspace', 'CGWindow', 'ProcessInfo', 'FileHandle', 'FileManager', 'print(', 'NSLog',
                       'note(', 'write(', 'read(', 'usleep', 'Date(', 'Dispatch', 'Process(', 'getenv',
                       'CommandLine', 'UserDefaults'):
            with self.subTest(absent=absent):
                self.assertNotIn(absent, code)
        self.assertNotRegex(code.lower(), r'title|description|axvalue', 'no titles or text values are compared')
        self.assertEqual(1, code.count('enum LiveTabIdentity {'))
        self.assertIn('static let flag = "--live-tab-watch"', code)
        self.assertIn('static let bundles: Set<String> = ["com.apple.Safari", "com.apple.SafariTechnologyPreview"]',
                      code)

    def test_section_yes_requires_identity_and_unreadable_never_becomes_yes(self):
        code = code_only(pure_section())
        self.assertIn('case .unreadable: return .unverifiable', code)
        self.assertIn('case .moved: return .changed', code)
        self.assertIn('return same(page.webArea, base.webArea) ? .same : .unverifiable', code)
        self.assertIn('if a == .changed || b == .changed { return .changed }', code)
        self.assertIn('return a == .same && b == .same ? .same : .unverifiable', code)
        self.assertEqual(2, code.count('? .same :'), 'one producer of Y in compare, one in verdict')
        self.assertEqual(0, code.count('return .same'), 'Y is never returned unconditionally')

    # -- authentication and dispatch order ------------------------------------

    def test_watch_runs_only_after_peer_authentication(self):
        h = self.helper
        connect = h[h.index('@Sendable func connectToLauncher(_ path: String) -> Int32? {'):
                    h.index('@Sendable func serveLauncher(at path: String)')]
        self.assertLess(connect.index('PeerAuth.satisfies(fd: fd, requirement: clientRequirement)'),
                        connect.rindex('return fd'))
        self.assertIn('guard ok else {', connect)
        s = self.serve_launcher
        dispatch = 'if CommandLine.arguments.contains(LiveTabIdentity.flag) { liveTabWatch(conn) }'
        self.assertEqual(1, h.count(dispatch))
        self.assertLess(s.index('guard let conn = connectToLauncher(path) else {'), s.index(dispatch))
        # Before any ordinary session state is reset or served.
        for later in ('latestObsID = ""', 'documentTokens.removeAll()', 'abortState.begin()',
                      'RuntimePublisher.shared.resetActivity()', 'serve(connection: conn)'):
            with self.subTest(later=later):
                self.assertLess(s.index(dispatch), s.index(later))
        self.assertIn('@Sendable func liveTabWatch(_ conn: Int32) -> Never {', h, 'never falls through to serve()')

    def test_regular_helper_is_unchanged_outside_the_watch(self):
        h = self.helper
        dispatch = '    if CommandLine.arguments.contains(LiveTabIdentity.flag) { liveTabWatch(conn) }\n'
        rest = h.replace(self.wire, '').replace(dispatch, '')
        self.assertNotIn('livetab', rest.lower(), 'only the dispatch line and the wire block know the watch')
        self.assertEqual(1, h.count('serveLauncher(at: connectPath!)'))
        serve = h[h.index('@Sendable func serve(connection fd: Int32) {'):]
        self.assertNotIn('LiveTab', serve[:serve.index('\n}\n')])
        persistent = h[h.index('if let mode = persistentMode {'):]
        self.assertNotIn('LiveTab', persistent)
        self.assertEqual(2, len(re.findall(r'\bliveTabWatch\(', h)), 'one definition, one call')

    def test_parallel_windows_mentions_the_watch_only_in_its_region(self):
        rest = self.parallel.replace(self.live_region, '')
        self.assertNotIn('LiveTab', rest)
        self.assertNotIn('live-tab-watch', rest)

    # -- single-purpose wire --------------------------------------------------

    def test_wire_order_begin_baseline_ready_check_verdict(self):
        w = self.watch
        steps = ['liveTabReceive(conn, until: min(end, started + LiveTabIdentity.beginTimeout)) == .byte(LiveTabByte.begin)',
                 'LiveTabIdentity.parse(CommandLine.arguments)',
                 'LiveTabProbe(request: request)',
                 'probe.read()',
                 'LiveTabIdentity.baseline(first, second, same: same)',
                 'switch liveTabReceive(conn, until: nil)',
                 'liveTabSend(conn, LiveTabByte.ready)',
                 'liveTabReceive(conn, until: end) == .byte(LiveTabByte.check)',
                 'LiveTabIdentity.verdict(base, again, last, same: same).byte']
        positions = [w.index(step) for step in steps]
        self.assertEqual(sorted(positions), positions)
        self.assertEqual(4, w.count('probe.read()'), 'two reads for the baseline, two for the one recheck')
        self.assertEqual(1, w.count('LiveTabByte.check'), 'exactly one recheck')
        self.assertEqual(1, w.count('LiveTabByte.ready'))
        begin_guard = w[w.index('LiveTabByte.begin)'):]
        self.assertTrue(begin_guard.split('\n', 2)[1].strip() == 'else { finish(nil, 5) }',
                        'a missing or wrong B ends silently, before any probing')
        early = w[w.index('switch liveTabReceive(conn, until: nil)'):w.index('liveTabSend(conn, LiveTabByte.ready)')]
        self.assertIn('case .byte: finish(LiveTabByte.unverifiable, 5)', early, 'a C before R checked nothing')
        code = code_only(w)
        for loop in ('while ', 'for ', 'repeat '):
            self.assertNotIn(loop, code, 'no second round')

    def test_wire_sends_only_its_alphabet_and_nothing_read(self):
        w = self.watch
        sent = {args[1] for args in call_args(self.wire, 'liveTabSend')}
        self.assertEqual({'byte', 'LiveTabByte.ready'}, sent)
        finished = {args[0] for args in call_args(w, 'finish')}
        self.assertEqual({'nil', 'LiveTabByte.unverifiable', 'LiveTabIdentity.verdict(base, again, last, same: same).byte'},
                         finished)
        self.assertEqual(1, self.wire.count('write('), 'one write, one byte')
        self.assertIn('let n = write(fd, &value, 1)', self.wire)
        for absent in ('note(', 'print(', 'NSLog', 'writeAll', 'JSONSerialization', 'FileManager', 'FileHandle',
                       'String(describing', '.url', '.webArea', 'serve(connection', 'RuntimePublisher',
                       'abortState', 'latest', 'documentTokens', 'Process(', 'posix_spawn', 'NSWorkspace'):
            with self.subTest(absent=absent):
                self.assertNotIn(absent, self.wire)

    def test_wire_is_bounded_and_survives_a_closed_peer(self):
        w = self.watch
        self.assertIn('asyncAfter(deadline: .now() + LiveTabIdentity.absoluteDeadline) { _exit(6) }', w)
        self.assertIn('setsockopt(conn, SOL_SOCKET, SO_NOSIGPIPE', w)
        self.assertEqual(2, w.count('guard live() else { finish(nil, 5) }'), 'no verdict past the deadline')

    # -- probe ----------------------------------------------------------------

    def test_probe_reads_no_text_and_changes_nothing(self):
        p = self.probe
        for absent in ('kAXTitleAttribute', 'kAXDescriptionAttribute', 'kAXValueAttribute', 'kAXSelectedText',
                       'kAXHelpAttribute', 'AXUIElementPerformAction', 'AXUIElementSetAttributeValue',
                       'CGEvent', 'activate(', 'print(', 'note(', 'NSLog', 'FileHandle', 'write('):
            with self.subTest(absent=absent):
                self.assertNotIn(absent, p)
        self.assertEqual(1, p.count('"AXURL"'))
        self.assertIn('Self.copy(scan.webAreas[0], "AXURL", until: until)', p)
        self.assertIn('return LiveTabIdentity.read(processStart: start, windowID: id, window: window, scan: scan,', p)
        self.assertIn('same: { CFEqual($0, $1) })', p)


if __name__ == '__main__':
    unittest.main()
