"""Haejo Live read-only name location through the real classifier and selector.

Every snapshot is a few handcrafted synthetic AX rows. Nothing here touches a
real app, the helper, the screen or the microphone. A name as said is tried
before any shortened reading, a shortened reading is only used when the whole
window was read and nothing begins with the name as said, and none of it
reaches an amount, submit or correction write.
"""
import json
import unittest

from haejo import live_runtime as lr
from haejo.live_intent import LiveIntent, classify
from haejo.live_screen import resolve

EPOCH = 'a' * 32
ARGS = lr.LiveArgs('com.example.Editor', 4242, 77, EPOCH)


def item(index, role, label, *, x=10, y=None, w=80, focused=False, identifier='', value='', binding=''):
    return {'index': index, 'role': role, 'label': label, 'identifier': identifier,
            'frame': [x, 10 + index * 40 if y is None else y, w, 24], 'focused': focused, 'enabled': True,
            'binding': binding, 'value': value}


def buttons(*labels):
    return [item(i, 'AXButton', label) for i, label in enumerate(labels, start=1)]


def snapshot(items, *, complete=True, pointer=None):
    live = {'epoch': EPOCH, 'pid': 4242, 'window_id': 77, 'window_frame': [0, 0, 800, 600],
            'complete': complete, 'items': items}
    if pointer is not None:
        live['pointer'] = list(pointer)
    return live


def find(text, live, *, final=True):
    candidate, reason = resolve(live, classify(text, final=final))
    return (candidate.label if candidate else None), reason


class SpokenNameTests(unittest.TestCase):
    def test_names_ending_like_a_particle_are_found_as_said(self):
        live = snapshot(buttons('추가', '메모 추가', '동의', '회의', '내 위치', '마을', '단가'))
        for text, label in (('추가 어디야', '추가'), ('메모 추가 어디야', '메모 추가'), ('동의 찾아줘', '동의'),
                            ('회의 찾아줘', '회의'), ('내 위치 찾아줘', '내 위치'), ('마을 찾아줘', '마을'),
                            ('단가 어디야', '단가')):
            with self.subTest(text=text):
                self.assertEqual(find(text, live), (label, 'located'))

    def test_said_name_wins_over_the_shortened_one(self):
        live = snapshot(buttons('저장하기', '저장', '추가', '추'))
        self.assertEqual(find('저장하기 버튼 어디야', live), ('저장하기', 'located'))
        self.assertEqual(find('저장 버튼 어디야', live), ('저장', 'located'))
        self.assertEqual(find('추가 어디야', live), ('추가', 'located'))

    def test_shortened_name_only_when_precise(self):
        # The window has no "저장하기": the button the person called that is "저장".
        self.assertEqual(find('저장하기 버튼 어디야', snapshot(buttons('저장', '취소'))), ('저장', 'located'))
        self.assertEqual(find('식비가 어디야', snapshot(buttons('식비', '교통비'))), ('식비', 'located'))
        # A longer label begins with the name as said: the person may mean it, so no shorter guess.
        self.assertEqual(find('저장하기 버튼 어디야', snapshot(buttons('저장', '저장하기 및 닫기'))),
                         (None, 'ambiguous'))
        self.assertEqual(find('추가 어디야', snapshot(buttons('추', '추가 옵션'))), (None, 'ambiguous'))
        # Part of the window unread: the name as said may be there, so nothing is guessed.
        for text in ('저장하기 버튼 어디야', '식비가 어디야', '내 위치 찾아줘'):
            with self.subTest(text=text):
                self.assertEqual(find(text, snapshot(buttons('저장', '식비', '내'), complete=False)),
                                 (None, 'incomplete_snapshot'))
        # Exact as said in a partial snapshot stays the ordinary excerpt locate.
        self.assertEqual(find('추가 어디야', snapshot(buttons('추가', '저장'), complete=False)), ('추가', 'located'))

    def test_nothing_is_invented_from_a_prefix(self):
        live = snapshot(buttons('추가하기', '동의함', '저장 후 닫기'))
        for text in ('추가 어디야', '동의 찾아줘', '저장 어디야', '저장하기 버튼 어디야', '추 어디야'):
            with self.subTest(text=text):
                self.assertEqual(find(text, live), (None, 'not_found'))

    def test_duplicates_and_alias_conflicts_still_refuse(self):
        self.assertEqual(find('추가 어디야', snapshot(buttons('추가', '추가'))), (None, 'ambiguous'))
        self.assertEqual(find('추가 어디야', snapshot(buttons('추가', 'Add'))), (None, 'ambiguous'))
        self.assertEqual(find('저장하기 버튼 어디야', snapshot(buttons('저장하기', '저장하기'))), (None, 'ambiguous'))
        self.assertEqual(find('추가 어디야', snapshot(buttons('Add', '저장'))), ('Add', 'located'))

    def test_existing_shortened_names_are_unchanged(self):
        live = snapshot(buttons('Bold', '저장', '제출', '버튼'))
        for text, label in (('굵게 하는 버튼이 어디야?', 'Bold'), ('저장 버튼 찾아 줘', '저장'),
                            ('제출 버튼 위치만 보여 줘', '제출'), ('버튼 어디야', '버튼')):
            with self.subTest(text=text):
                intent = classify(text)
                self.assertEqual(intent.spoken, intent.query)   # nothing taken off beyond R1's own
                self.assertEqual(find(text, live), (label, 'located'))

    def test_common_location_endings(self):
        live = snapshot(buttons('검색', '설정'))
        for text, label in (('검색 버튼 어디에 있어요?', '검색'), ('설정 어디에 있나요?', '설정'), ('설정 어딨나요', '설정'),
                            ('추가 어디에 있어요?', None)):
            with self.subTest(text=text):
                self.assertEqual(classify(text).kind, 'locate')
                self.assertEqual(find(text, live)[0], label)

    def test_amount_field_by_name_with_particle(self):
        fields = [item(1, 'AXTextField', '식비 금액', w=120, identifier='food', value='18000', binding='b' * 64),
                  item(2, 'AXTextField', '교통비 금액', w=120, identifier='trip', binding='c' * 64)]
        candidate, reason = resolve(snapshot(fields), classify('식비 금액이 어디야'))
        self.assertEqual((candidate.label, candidate.row, reason), ('식비 금액', 1, 'located'))
        self.assertEqual(find('식비 칸이 어디야', snapshot(fields)), ('식비 금액', 'located'))


class RelativeWordTests(unittest.TestCase):
    def form(self, *extra, pointer=None, complete=True):
        return snapshot([item(1, 'AXTextField', '이름', y=10, w=200, focused=True),
                         item(2, 'AXButton', 'Clear', x=220, y=10, w=60), *extra],
                        pointer=pointer, complete=complete)

    def test_controls_named_next_and_previous_are_names(self):
        live = self.form(item(3, 'AXButton', 'Next', x=700, y=550, w=60),
                         item(4, 'AXButton', 'Previous', x=600, y=550, w=60))
        self.assertEqual(find('Next 어디야', live), ('Next', 'located'))
        self.assertEqual(find('Previous 어디야', live), ('Previous', 'located'))
        # The pointer over another control changes nothing for a name.
        pointed = self.form(item(3, 'AXButton', 'Next', x=700, y=550, w=60), pointer=(240, 20))
        self.assertEqual(find('Next 어디야', pointed), ('Next', 'located'))
        self.assertEqual(find('Next 어디야', self.form(item(3, 'AXButton', 'Next', x=700, y=550, w=60),
                                                     item(4, 'AXButton', 'Next', x=600, y=550, w=60))),
                         (None, 'ambiguous'))

    def test_absent_english_names_mark_nothing(self):
        # A named question for "Next" never marks the control beside focus ("Clear").
        for text in ('Next 어디야', 'Previous 어디야', 'next 버튼 찾아 줘', 'Right 어디야', 'this one 어디야'):
            with self.subTest(text=text):
                self.assertEqual(find(text, self.form()), (None, 'not_found'))
                self.assertEqual(find(text, self.form(complete=False)), (None, 'not_found'))
                self.assertEqual(find(text, self.form(pointer=(240, 20))), (None, 'not_found'))

    def test_r1_english_pointer_words_without_a_spoken_name(self):
        class Pointer:          # the selector's own callers, as in the R1 screen tests
            kind, row, amount, corrected = 'locate', None, None, False

            def __init__(self, query):
                self.query = query
        self.assertEqual(resolve(self.form(), Pointer('this one'))[0].label, '이름')
        self.assertEqual(resolve(self.form(), Pointer('right one'))[0].label, 'Clear')
        self.assertEqual(resolve(self.form(item(3, 'AXButton', 'Next', x=700, y=550, w=60)),
                                 Pointer('next'))[0].label, 'Next')

    def test_korean_relative_and_pointer_words_are_never_names(self):
        live = self.form(item(3, 'AXButton', '오른쪽', x=700, y=550, w=60),
                         item(4, 'AXButton', '이거', x=600, y=550, w=60))
        self.assertEqual(find('오른쪽 거', live), ('Clear', 'located'))
        self.assertEqual(find('아니, 오른쪽 거', live), ('Clear', 'located'))
        self.assertEqual(find('이거 어디야', live), ('이름', 'located'))

    def test_row_grammar_unchanged(self):
        fields = [item(1, 'AXTextField', '교통비 금액', w=120), item(2, 'AXTextField', '식비 금액', w=120)]
        intent = classify('두 번째 줄 금액 어디야')
        self.assertEqual((intent.kind, intent.row, intent.query, intent.spoken), ('locate', 2, '', ''))
        self.assertEqual(find('두 번째 줄 금액 어디야', snapshot(fields)), ('식비 금액', 'located'))
        self.assertEqual(classify('두 번째 줄 추가 버튼 어디야').kind, 'hold')


class PreviewAndEffectTests(unittest.TestCase):
    def test_partial_carries_the_said_name_for_highlight_only(self):
        partial = classify('저장하기 버튼 어디야', final=False)
        self.assertEqual((partial.kind, partial.reason, partial.query, partial.spoken),
                         ('hold', 'partial', '저장', '저장하기'))
        self.assertFalse(partial.effectful)
        self.assertEqual(resolve(snapshot(buttons('저장', '저장하기')), partial)[0].label, '저장하기')

    def test_spoken_never_reaches_writes(self):
        writes = ('두 번째 줄 금액 5만 원으로 바꿔 줘', '두 번째 줄 제출해 줘', '금액 3만 원으로 바꿔 줘',
                  '두 번째 줄 금액을 3만 원 아니 5만 원', '제출해 줘')
        for text in writes:
            with self.subTest(text=text):
                intent = classify(text)
                self.assertIn(intent.kind, ('set_amount', 'submit'))
                self.assertEqual(intent.spoken, '')
        for text in ('추가 어디야 5만 원으로 바꿔 줘', '추가 어디야 아니 두 번째 줄 5만 원', '저장하기 버튼 눌러줘',
                     '추가 제출해 줘', '저장하기 버튼 어디야 제출해 줘', '내 위치 찾아줘 그리고 제출해 줘'):
            with self.subTest(text=text):
                self.assertNotIn(classify(text).kind, ('set_amount', 'submit', 'flow', 'undo'))

    def test_selector_ignores_spoken_on_writes(self):
        fields = [item(1, 'AXTextField', '식비 금액', w=120, identifier='food', value='18000', binding='b' * 64),
                  item(2, 'AXTextField', '교통비 금액', w=120, identifier='trip', binding='c' * 64)]
        intent = LiveIntent('set_amount', amount=50000, spoken='식비 금액')
        self.assertEqual(resolve(snapshot(fields), intent), (None, 'row_required'))
        submit = LiveIntent('submit', spoken='제출')
        self.assertEqual(resolve(snapshot(buttons('제출')), submit), (None, 'not_found'))

    def test_malformed_and_multi_action_text(self):
        live = snapshot(buttons('추가', '저장'))
        self.assertEqual(classify('추​가 어디야').kind, 'hold')
        self.assertEqual(find('추가 어디야 그리고 저장 어디야', live), (None, 'not_found'))
        self.assertEqual(classify('나' * 31 + ' 어디야').kind, 'hold')
        # 30 characters and a particle: the said name is over the limit, so only the R1 query remains.
        over = classify('가' * 31 + ' 어디야')
        self.assertEqual((over.kind, len(over.query), over.spoken), ('locate', 30, over.query))

    def test_odd_spoken_value_is_refused(self):
        class Odd:
            kind, query, row, amount, corrected, relative = 'locate', '추', None, None, False, False
            spoken = 5
        self.assertEqual(resolve(snapshot(buttons('추가')), Odd()), (None, 'unsupported_intent'))

    def test_spoken_is_not_shown_in_repr(self):
        self.assertNotIn('저장하기', repr(classify('저장하기 버튼 어디야')))


class _Driver:
    def __init__(self, items):
        self.items, self.acts = items, 0

    def observe(self, target, **kwargs):
        live = snapshot(json.loads(json.dumps(self.items)))
        return {'type': 'observation', 'obs_id': 'o1', 'live': live}

    def act(self, *args, **kwargs):
        self.acts += 1
        return {'type': 'acted'}

    def scope_window(self, target, window_id):
        return {'type': 'window_scope', 'window_id': window_id}

    def release_targets(self):
        return {'type': 'targets_released', 'observation_invalidated': True}


class _Channel:
    epoch = EPOCH

    def __init__(self, *messages):
        self.messages, self.sent = list(messages), []

    def receive(self, deadline, clock=None):
        return self.messages.pop(0) if self.messages else None

    def pending(self):
        return bool(self.messages)

    def send(self, state, reason, **fields):
        self.sent.append(lr.make_reply(EPOCH, state, reason, **fields))
        return True


class SessionTests(unittest.TestCase):
    def run_session(self, items, *texts):
        messages = [{'epoch': EPOCH, 'type': 'partial', 'text': text} for text in texts[:-1]]
        messages.append({'epoch': EPOCH, 'type': 'final', 'text': texts[-1]})
        driver, channel = _Driver(items), _Channel(*messages)
        lr.LiveSession(ARGS, driver, channel).run()
        return driver, channel.sent

    def test_final_locates_the_name_as_said_and_inputs_nothing(self):
        items = buttons('저장', '저장하기', '추가')
        for text, label in (('저장하기 버튼 어디야', '저장하기'), ('추가 어디야', '추가')):
            with self.subTest(text=text):
                driver, sent = self.run_session(items, text, text)
                self.assertEqual((sent[-1]['state'], sent[-1].get('label')), ('located', label))
                self.assertEqual(driver.acts, 0)
                self.assertFalse(any(reply['state'] == 'confirm' for reply in sent))

    def test_locate_then_amount_in_one_utterance_is_held(self):
        fields = [item(1, 'AXTextField', '식비 금액', w=120, identifier='food', value='18000', binding='b' * 64),
                  item(2, 'AXButton', '추가', x=200)]
        driver, sent = self.run_session(fields, '추가 어디야', '추가 어디야 아니 5만 원')
        self.assertEqual(sent[-1]['state'], 'held')
        self.assertEqual(driver.acts, 0)


class SeparatePreviewTests(unittest.TestCase):
    """The early ring (``_preview``) and the final (``_final``), called one after the other."""

    def session(self, items, classify_fn=None):
        driver, channel = _Driver(items), _Channel()
        return lr.LiveSession(ARGS, driver, channel, classify=classify_fn), driver, channel

    def test_early_ring_anchor_and_final_agree_on_the_full_label(self):
        for labels, text in ((('저장', '저장하기'), '저장하기 버튼 어디야'), (('동', '동의'), '동의 찾아줘'),
                             (('회', '회의'), '회의 찾아줘'), (('내', '내 위치'), '내 위치 찾아줘'),
                             (('추', '추가'), '추가 어디야')):
            label = labels[1]
            with self.subTest(text=text):
                session, driver, channel = self.session(buttons(*labels))
                session._preview(text)
                early = channel.sent[-1]
                self.assertEqual((early['state'], early['reason'], early.get('label')),
                                 ('preview', 'target_preview', label))
                self.assertEqual(session.anchor.label, label)
                self.assertTrue(session._final(text))
                self.assertEqual((channel.sent[-1]['state'], channel.sent[-1].get('label')), ('located', label))
                self.assertEqual(driver.acts, 0)

    def test_corrected_follow_up_moves_from_the_full_label(self):
        items = [item(1, 'AXButton', '저장하기', x=10, y=100), item(2, 'AXButton', '공유', x=100, y=100),
                 item(3, 'AXButton', '저장', x=10, y=300), item(4, 'AXButton', '다운로드', x=100, y=300)]
        session, driver, channel = self.session(items)
        session._preview('저장하기 버튼 어디야')
        self.assertEqual(session.anchor.label, '저장하기')
        self.assertTrue(session._final('아니, 오른쪽 거'))
        self.assertEqual((channel.sent[-1]['state'], channel.sent[-1].get('label')), ('located', '공유'))
        # With nothing found before, "no, the right one" corrects nothing: held, not a neighbour of focus.
        session, driver, channel = self.session(items)
        self.assertTrue(session._final('아니, 오른쪽 거'))
        self.assertEqual(channel.sent[-1]['state'], 'held')
        # Name and correction in one final stay a held correction, as in R1.
        session, driver, channel = self.session(items)
        session._preview('저장하기 버튼 어디야')
        self.assertTrue(session._final('저장하기 버튼 어디야 아니 오른쪽 거'))
        self.assertEqual(channel.sent[-1]['state'], 'held')
        self.assertEqual(driver.acts, 0)

    def test_pointer_and_relative_words_never_become_the_anchor(self):
        focus_on_word = [item(1, 'AXButton', '이거', x=10, y=10, focused=True), item(2, 'AXButton', 'right', x=100, y=10)]
        session, _, channel = self.session(focus_on_word)
        session._preview('이거 어디야')
        self.assertEqual(channel.sent[-1].get('label'), '이거')
        self.assertIsNone(session.anchor)
        session._preview('오른쪽 거')
        self.assertEqual(channel.sent[-1].get('label'), 'right')
        self.assertIsNone(session.anchor)

    def test_absent_english_name_marks_nothing_early_or_final(self):
        form = [item(1, 'AXTextField', '이름', y=10, w=200, focused=True), item(2, 'AXButton', 'Clear', x=220, y=10, w=60)]
        for text in ('Next 어디야', 'Previous 어디야'):
            with self.subTest(text=text):
                session, driver, channel = self.session(form)
                session._preview(text)
                self.assertEqual((channel.sent[-1]['reason'], channel.sent[-1].get('label')), ('target_not_found', None))
                self.assertIsNone(session.anchor)
                self.assertTrue(session._final(text))
                self.assertEqual((channel.sent[-1]['state'], channel.sent[-1].get('label')), ('held', None))
                self.assertEqual(driver.acts, 0)

    def test_malformed_spoken_from_a_classifier_is_dropped(self):
        class Partial:
            kind, query, row, amount, corrected, relative, deictic, reason = \
                'hold', '저장', None, None, False, False, False, 'partial'

            def __init__(self, spoken):
                self.spoken = spoken
        for spoken in (5, None, '저장​하기', '저장하기\n', '가' * 65, b'\xec\xa0\x80'):
            with self.subTest(spoken=repr(spoken)[:12]):
                session, _, channel = self.session(buttons('저장하기', '저장'),
                                                   classify_fn=lambda text, final=True, s=spoken: Partial(s))
                session._preview('x')
                self.assertEqual(channel.sent[-1].get('label'), '저장')

    def test_preview_request_repr_shows_no_text(self):
        wanted = lr._PreviewIntent('hold', '비밀이름', None, False, spoken='비밀이름하기')
        self.assertNotIn('비밀', repr(wanted))


if __name__ == '__main__':
    unittest.main()
