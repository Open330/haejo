"""Haejo Live read-only screen survey across the language boundary, end to end and hermetic.

The menu's own LiveChannelWire (frames, reply parser), the launcher's own live section
(Gate, Consent, pythonReply) running HaejoLive.run, the real ``haejo.cli live`` runtime and
classifier with its real HelperDriver, and a helper made of the real LiveDirective.swift
admission and HaejoLiveSnapshotBuilder over synthetic element facts
(tests/fixtures/live_survey_wire_helper.swift). The launcher and menu harness is the scroll
wire's (tests/fixtures/live_scroll_wire_launcher.swift), which hands the survey fields the
menu parser kept back to the test. No app, AX, screen, microphone or network is used.

A survey reads once, counts, may number one kind, and does nothing else: no card, no
token, no act, nothing kept. A number shown is the ordinal a fresh "n번째 ○○ 찾아 줘"
resolves to on the same screen.
"""
import json
import secrets
import socket
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tests.test_live_scroll_wire import BUNDLE, PID, PLAIN_KEYS, WINDOW, build_helper, build_menu
    from tests.test_live_wire import SWIFTC, Lines
except ImportError:
    from test_live_scroll_wire import BUNDLE, PID, PLAIN_KEYS, WINDOW, build_helper, build_menu
    from test_live_wire import SWIFTC, Lines

WINDOW_FRAME = [100, 80, 800, 600]
ROLES = ['button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup']
COUNTED_KEYS = ['counts', 'epoch', 'kind', 'ordered', 'reason', 'state', 'window_frame']
MARKED_KEYS = sorted(COUNTED_KEYS + ['mark_kind', 'marks'])
FOREIGN = ('label', 'amount', 'previous', 'row', 'number', 'reference', 'token', 'target_frame', 'direction',
           'scroll_from', 'scroll_to')


def button(label, x, y, *, enabled=True, identifier=''):
    return dict(role='AXButton', label=label, identifier=identifier, frame=[x, y, 80, 28], enabled=enabled)


BUTTONS = [button('저장', 120, 120), button('취소', 240, 120), button('삭제', 360, 120, enabled=False),
           button('', 480, 120, identifier='icon-gear'), button('도움말', 600, 120)]
BASE = BUTTONS + [
    dict(role='AXLink', label='처음', frame=[120, 200, 80, 20]),
    dict(role='AXLink', label='다음', frame=[300, 200, 80, 20]),
    dict(role='AXSearchField', label='검색', frame=[120, 260, 300, 28]),
    dict(role='AXTextField', label='메모', frame=[120, 320, 300, 28]),
    dict(role='AXPopUpButton', label='정렬', frame=[120, 380, 120, 28]),
]
BASE_COUNTS = {'button': 5, 'link': 2, 'search': 1, 'text': 2, 'checkbox': 0, 'radio': 0, 'popup': 1}
BASE_ORDERED = ['button', 'link', 'search', 'text', 'popup']
BUTTON_MARKS = [[1, 120, 120, 80, 28], [2, 240, 120, 80, 28], [5, 600, 120, 80, 28]]   # 3 disabled, 4 unlabeled
PRIVATE = BASE + [dict(role='AXTextField', label='비밀번호 확인', frame=[120, 440, 300, 28]),
                  dict(role='AXTextField', subrole='AXSecureTextField', label='비밀번호', value='hunter2',
                       frame=[120, 500, 300, 28])]
MANY = [button(f'항목{n + 1}', 120 + 120 * (n % 5), 120 + 50 * (n // 5)) for n in range(15)]
SAY_COUNT = '이 화면에 뭐가 있어?'


@unittest.skipUnless(sys.platform == 'darwin', 'Haejo Live is macOS only')
class LiveSurveyWire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if SWIFTC is None:
            raise AssertionError('swiftc is required on macOS')
        cls._tmp = tempfile.TemporaryDirectory(prefix='haejo-live-survey-wire-')
        base = Path(cls._tmp.name)
        try:
            cls.helper_bin = build_helper(base, 'live_survey_wire_helper.swift')
            cls.launcher_bin, cls.shim = build_menu(base)
        except BaseException:
            cls._tmp.cleanup()
            raise
        cls.home = base / 'home'
        cls.home.mkdir()
        cls.errors = open(base / 'stderr.log', 'wb')

    @classmethod
    def tearDownClass(cls):
        cls.errors.close()
        cls._tmp.cleanup()

    def setUp(self):
        self.procs = []

    def tearDown(self):
        for proc in self.procs:
            proc.stop()

    # ------------------------------------------------------------ plumbing
    def lines(self, argv, **kwargs):
        proc = Lines(argv, errors=self.errors, **kwargs)
        self.procs.append(proc)
        return proc

    def directive(self, elements=BASE, complete=True):
        ours, theirs = socket.socketpair()
        try:
            helper = self.lines([self.helper_bin, theirs.fileno(), BUNDLE, PID, WINDOW], pass_fds=[theirs.fileno()])
        finally:
            theirs.close()
        try:
            self.assertEqual({'ok': True}, helper.call(op='scene', elements=elements, complete=complete))
            menu = self.lines([self.launcher_bin, 'menu', self.shim, self.home, ours.fileno(), helper.proc.pid,
                               BUNDLE, PID, WINDOW], pass_fds=[ours.fileno()])
        finally:
            ours.close()
        head = menu.read()
        self.assertEqual('ok', head['pipes'])
        return menu, helper

    def ask(self, text, elements=BASE, complete=True, kind='final'):
        """One whole directive: (reply to the final, helper state, the close result)."""
        menu, helper = self.directive(elements, complete)
        self.assertEqual({'sent': True}, menu.call(op='send', type=kind, text=text))
        done = menu.call(op='read') if kind == 'final' else None
        closed = menu.call(op='close')
        self.assertNotEqual(-1, closed['exit'], 'the launcher run never ended')
        return done, helper.call(op='state'), closed

    def assert_read_only(self, state, observations=1):
        self.assertEqual(0, state['acts'], 'a survey never acts')
        types = [f['type'] for f in state['frames']]
        self.assertNotIn('act', types)
        self.assertEqual(observations, types.count('observe'), 'exactly one fresh ordinary read')

    def assert_surveyed(self, done, reason, keys):
        self.assertEqual(('surveyed', reason, 'survey', False),
                         (done.get('state'), done.get('reason'), done.get('kind'), done.get('has_token')), done)
        self.assertEqual(keys, done['wire_keys'])
        self.assertEqual([float(v) for v in WINDOW_FRAME], done.get('window_frame'))
        for field in FOREIGN:
            self.assertNotIn(field, done)

    def assert_plain(self, done, state, reason):
        self.assertEqual((state, reason, 'survey'), (done.get('state'), done.get('reason'), done.get('kind')), done)
        self.assertEqual(PLAIN_KEYS, done['wire_keys'])

    def locate(self, text, elements=BASE):
        done, state, _ = self.ask(text, elements)
        self.assert_read_only(state)
        return done

    # ------------------------------------------------------------ counts
    def test_a_survey_counts_once_and_does_nothing_else(self):
        for text in (SAY_COUNT, '화면에 뭐 있어', '여기 뭐가 있어?', "what's on this screen?", 'what is on the screen?'):
            with self.subTest(text):
                done, state, closed = self.ask(text)
                self.assert_surveyed(done, 'survey_counted', COUNTED_KEYS)
                self.assertEqual((BASE_COUNTS, BASE_ORDERED), (done.get('counts'), done.get('ordered')))
                self.assertEqual((0, []), (closed['exit'], closed['rest']))
                self.assert_read_only(state)

    def test_an_empty_window_counts_zero(self):
        done, state, _ = self.ask(SAY_COUNT, elements=[])
        self.assert_surveyed(done, 'survey_counted', COUNTED_KEYS)
        self.assertEqual(({r: 0 for r in ROLES}, []), (done.get('counts'), done.get('ordered')))
        self.assert_read_only(state)

    def test_private_fields_are_never_counted_numbered_or_sent(self):
        done, state, _ = self.ask(SAY_COUNT, elements=PRIVATE)
        self.assert_surveyed(done, 'survey_counted', COUNTED_KEYS)
        self.assertEqual(dict(BASE_COUNTS), done.get('counts'), 'a private field is not counted')
        self.assertEqual(['button', 'link', 'search', 'popup'], done.get('ordered'),
                         'a kind with a private member is not numbered')
        refused, _, _ = self.ask('텍스트 필드에 번호 붙여 줘', elements=PRIVATE)
        self.assert_plain(refused, 'held', 'survey_order_unclear')
        self.assertNotIn('비밀번호', repr([done, refused]))
        self.assertNotIn('hunter2', repr([done, refused]))

    # ------------------------------------------------------------ marks and the next ordinal
    def test_marks_are_the_ordinals_a_fresh_locate_resolves(self):
        done, state, _ = self.ask('버튼에 번호 붙여 줘')
        self.assert_surveyed(done, 'survey_marked', MARKED_KEYS)
        self.assertEqual(('button', BUTTON_MARKS), (done.get('mark_kind'), done.get('marks')))
        self.assertEqual((BASE_COUNTS, BASE_ORDERED), (done.get('counts'), done.get('ordered')))
        self.assert_read_only(state)
        for text, number in (('첫 번째 버튼 찾아줘', 1), ('두 번째 버튼 찾아줘', 2), ('다섯 번째 버튼 찾아줘', 5)):
            with self.subTest(text):
                found = self.locate(text)
                self.assertEqual(('located', 'locate'), (found.get('state'), found.get('kind')), found)
                mark = next(m for m in BUTTON_MARKS if m[0] == number)
                self.assertEqual([float(v) for v in mark[1:]], found.get('target_frame'))
        for text in ('세 번째 버튼 찾아줘', '네 번째 버튼 찾아줘'):     # disabled, unlabeled: no badge
            with self.subTest(text):
                gap = self.locate(text)
                self.assertEqual(('held', PLAIN_KEYS), (gap.get('state'), gap['wire_keys']),
                                 'a rank left unmarked is never located')
        links, _, _ = self.ask('링크 번호 보여 줘')
        self.assert_surveyed(links, 'survey_marked', MARKED_KEYS)
        self.assertEqual(('link', [[1, 120, 200, 80, 20], [2, 300, 200, 80, 20]]),
                         (links.get('mark_kind'), links.get('marks')))
        second = self.locate('두 번째 링크 찾아줘')
        self.assertEqual([300.0, 200.0, 80.0, 20.0], second.get('target_frame'))

    def test_the_next_command_reads_the_screen_again(self):
        done, _, _ = self.ask('버튼에 번호 붙여 줘')
        self.assertEqual(BUTTON_MARKS, done.get('marks'))
        moved = [dict(b, frame=[b['frame'][0], 300, 80, 28]) for b in BUTTONS[1:]]     # 저장 gone, the rest moved
        found = self.locate('첫 번째 버튼 찾아줘', elements=moved)
        self.assertEqual([240.0, 300.0, 80.0, 28.0], found.get('target_frame'),
                         'the ordinal is resolved on the new screen, not the numbers shown before')

    def test_at_most_twelve_marks_and_the_eleventh_and_twelfth_can_be_asked_for(self):
        done, _, _ = self.ask('버튼에 번호 붙여 줘', elements=MANY)
        self.assert_surveyed(done, 'survey_marked', MARKED_KEYS)
        self.assertEqual(list(range(1, 13)), [m[0] for m in done['marks']])
        self.assertEqual(15, done['counts']['button'])
        twelfth = [float(v) for v in done['marks'][11][1:]]
        self.assertEqual(twelfth, self.locate('12번째 버튼 찾아줘', elements=MANY).get('target_frame'))
        for text, number in (('열한 번째 버튼 찾아줘', 11), ('열두 번째 버튼 찾아줘', 12)):
            with self.subTest(text):
                found, state, _ = self.ask(text, elements=MANY)
                self.assertEqual(('located', [float(v) for v in done['marks'][number - 1][1:]]),
                                 (found.get('state'), found.get('target_frame')),
                                 f'badge {number} is shown, but its spoken ordinal does not resolve to it '
                                 f'({found.get("reason")})')
                self.assert_read_only(state)

    # ------------------------------------------------------------ refusals
    def test_unclear_empty_or_incomplete_screens_hold(self):
        overlap = BASE + [button('겹침', 130, 124)]
        disabled = [button('끔1', 120, 120, enabled=False), button('끔2', 240, 120, enabled=False)]
        cases = (('overlapping buttons', '버튼에 번호 붙여 줘', overlap, True, 'held', 'survey_order_unclear'),
                 ('only disabled buttons', '버튼에 번호 붙여 줘', disabled, True, 'held', 'survey_none'),
                 ('no links', '링크에 번호 붙여 줘', [], True, 'held', 'survey_none'),
                 ('no checkboxes', '체크박스에 번호 붙여 줘', BASE, True, 'held', 'survey_none'),
                 ('incomplete count', SAY_COUNT, BASE, False, 'held', 'snapshot_incomplete'),
                 ('incomplete marks', '버튼에 번호 붙여 줘', BASE, False, 'held', 'snapshot_incomplete'))
        for name, text, elements, complete, status, reason in cases:
            with self.subTest(name):
                done, state, _ = self.ask(text, elements, complete)
                self.assert_plain(done, status, reason)
                self.assert_read_only(state)
        counted, _, _ = self.ask(SAY_COUNT, elements=overlap)
        self.assert_surveyed(counted, 'survey_counted', COUNTED_KEYS)
        self.assertEqual(6, counted['counts']['button'])
        self.assertNotIn('button', counted['ordered'], 'a kind without one reading order is not numbered')

    def test_partial_mixed_or_unclear_speech_never_surveys(self):
        _, state, closed = self.ask('버튼에 번호 붙여 줘', kind='partial')
        self.assertFalse([r for r in closed['rest'] if r.get('state') == 'surveyed'], closed)
        self.assertEqual(0, state['acts'])
        for text in ('이 화면에 뭐가 있어? 그리고 저장 눌러 줘', '버튼에 번호 붙이고 눌러 줘', '버튼에 번호 붙이지 마',
                     '"버튼에 번호 붙여 줘"', '2번 어디야'):
            with self.subTest(text):
                done, state, _ = self.ask(text)
                self.assertNotIn(done.get('state'), ('surveyed', 'confirm', 'located'), done)
                self.assertFalse(set(done.get('wire_keys', [])) & {'counts', 'ordered', 'mark_kind', 'marks'})
                self.assertEqual(0, state['acts'])

    # ------------------------------------------------------------ consent and cancellation
    def test_a_survey_grants_no_consent(self):
        menu, helper = self.directive()
        self.assertEqual({'sent': True}, menu.call(op='send', type='final', text='버튼에 번호 붙여 줘'))
        self.assertEqual('surveyed', menu.call(op='read').get('state'))
        self.assertEqual({'sent': True}, menu.call(op='confirm', token=secrets.token_hex(16)))
        closed = menu.call(op='close')
        self.assertFalse([r for r in closed['rest'] if r.get('state') in ('verified', 'dispatched', 'confirm')])
        self.assert_read_only(helper.call(op='state'))

        gate = self.lines([self.launcher_bin, 'gate', BUNDLE, PID, WINDOW])
        epoch = gate.read()['epoch']
        self.assertEqual({'forwarded': True}, gate.call(menu='final', text='버튼에 번호 붙여 줘'))
        frame = {'epoch': epoch, 'state': 'surveyed', 'reason': 'survey_marked', 'kind': 'survey',
                 'counts': BASE_COUNTS, 'ordered': BASE_ORDERED, 'mark_kind': 'button', 'marks': BUTTON_MARKS,
                 'window_frame': WINDOW_FRAME}
        self.assertEqual({'forwarded': True, 'withheld': False}, gate.call(python=frame))
        self.assertEqual({'forwarded': True, 'valid': False}, gate.call(menu='confirm', token=secrets.token_hex(16)),
                         'no card was ever noted, so no confirm is valid')

    def test_stop_while_the_survey_final_is_processing(self):
        menu, helper = self.directive()
        self.assertEqual({'ok': True}, helper.call(op='hold'))
        self.assertEqual({'sent': True}, menu.call(op='send', type='final', text='버튼에 번호 붙여 줘'))
        self.assertEqual({'held': True}, helper.call(op='wait_held'))
        self.assertEqual({'sent': True}, menu.call(op='send', type='final', text='그만'))
        stopped = menu.call(op='read')
        self.assertEqual(('stopped', 'user_stop'), (stopped.get('state'), stopped.get('reason')), stopped)
        self.assertEqual({'ok': True}, helper.call(op='release'))
        closed = menu.call(op='close')
        self.assertFalse([r for r in closed['rest'] if r.get('state') == 'surveyed'], 'a late survey is dropped')
        self.assertEqual(0, helper.call(op='state')['acts'])

    # ------------------------------------------------------------ shapes: launcher and menu agree
    def test_only_the_closed_survey_shapes_cross(self):
        gate = self.lines([self.launcher_bin, 'gate', BUNDLE, PID, WINDOW])
        epoch = gate.read()['epoch']
        counted = {'epoch': epoch, 'state': 'surveyed', 'reason': 'survey_counted', 'kind': 'survey',
                   'counts': dict(BASE_COUNTS), 'ordered': list(BASE_ORDERED), 'window_frame': WINDOW_FRAME}
        marked = dict(counted, reason='survey_marked', mark_kind='button', marks=[list(m) for m in BUTTON_MARKS])
        held = {'epoch': epoch, 'state': 'held', 'reason': 'survey_none', 'kind': 'survey'}

        def accepted(frame):
            line = json.dumps(frame, ensure_ascii=False)        # the exact bytes Python would write
            launcher = 'forwarded' in gate.call(python=line)
            menu = gate.call(parse=line)
            self.assertEqual(launcher, 'parsed' in menu, f'launcher and menu disagree on {frame}')
            return launcher, menu.get('parsed')

        for name, frame in (('counted', counted), ('marked', marked), ('held', held),
                            ('all zero', dict(counted, counts={r: 0 for r in ROLES}, ordered=[])),
                            ('two hundred', dict(counted, counts=dict(BASE_COUNTS, link=200)))):
            with self.subTest(accepted=name):
                ok, parsed = accepted(frame)
                self.assertTrue(ok)
                if 'counts' in frame:
                    self.assertEqual((frame['counts'], frame['ordered']), (parsed['counts'], parsed['ordered']))
        self.assertEqual(('button', BUTTON_MARKS), (accepted(marked)[1]['mark_kind'], accepted(marked)[1]['marks']))

        def without(frame, key):
            return {k: v for k, v in frame.items() if k != key}

        refused = {
            'surveyed on another kind': dict(counted, kind='locate'),
            'survey kind on a located state': dict(held, state='located'),
            'counts on a locate frame': {'epoch': epoch, 'state': 'held', 'reason': 'not_found', 'kind': 'locate',
                                         'counts': BASE_COUNTS},
            'marks on a scroll frame': {'epoch': epoch, 'state': 'held', 'reason': 'scroll_area_none',
                                        'kind': 'scroll', 'marks': BUTTON_MARKS},
            'held with counts': dict(held, counts=BASE_COUNTS),
            'held with a label': dict(held, label='저장'),
            'counted with marks': dict(counted, marks=BUTTON_MARKS),
            'marked without mark_kind': without(marked, 'mark_kind'),
            'marked without marks': without(marked, 'marks'),
            'counted reason with mark fields': dict(marked, reason='survey_counted'),
            'six roles': dict(counted, counts={r: 1 for r in ROLES[:6]}),
            'unknown role': dict(counted, counts=dict(BASE_COUNTS, image=1)),
            'count over 200': dict(counted, counts=dict(BASE_COUNTS, link=201)),
            'float count': dict(counted, counts=dict(BASE_COUNTS, link=2.0)),
            'bool count': dict(counted, counts=dict(BASE_COUNTS, radio=False)),
            'ordered out of order': dict(counted, ordered=['link', 'button']),
            'ordered duplicate': dict(counted, ordered=['button', 'button']),
            'ordered zero count': dict(counted, ordered=['button', 'checkbox']),
            'mark kind not ordered': dict(marked, ordered=['link']),
            'mark number not increasing': dict(marked, marks=[BUTTON_MARKS[1], BUTTON_MARKS[0]]),
            'mark number past count': dict(marked, counts=dict(BASE_COUNTS, button=2)),
            'mark number zero': dict(marked, marks=[[0, 120, 120, 80, 28]]),
            'thirteen marks': dict(marked, counts=dict(BASE_COUNTS, button=20),
                                   marks=[[n, 120 + 50 * (n % 13), 400, 40, 20] for n in range(1, 14)]),
            'no marks': dict(marked, marks=[]),
            'overlapping marks': dict(marked, marks=[[1, 120, 120, 80, 28], [2, 150, 130, 80, 28]]),
            'mark outside the window': dict(marked, marks=[[1, 850, 120, 80, 28]]),
            'mark side under 4': dict(marked, marks=[[1, 120, 120, 3, 28]]),
            'float mark': dict(marked, marks=[[1, 120.0, 120, 80, 28]]),
            'bool mark': dict(marked, marks=[[True, 120, 120, 80, 28]]),
            'short mark': dict(marked, marks=[[1, 120, 120, 80]]),
            'string window frame': dict(counted, window_frame=['100', 80, 800, 600]),
            'token on a survey': dict(counted, token=secrets.token_hex(16)),
            'target frame on a survey': dict(counted, target_frame=[120, 120, 80, 28]),
            'other epoch': dict(counted, epoch=secrets.token_hex(16)),
        }
        for name, frame in refused.items():
            with self.subTest(refused=name):
                self.assertEqual((False, None), accepted(frame))


if __name__ == '__main__':
    unittest.main()
