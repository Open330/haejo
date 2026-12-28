"""Built-in recipes on a Korean Mac: menu titles as read from macOS 27.3 (2026-12-28)."""
import unicodedata
import unittest

from haejo import safety
from haejo.contract import ContextBinding, validate
from haejo.existing_file_receipt import SAVE_PATH
from haejo.library import (calendar_today, mail_inbox, textedit_emphasize, textedit_new_document,
                           textedit_save_as)
from haejo.textedit_receipt import explain_save_as_menu_refusal

TEXTEDIT = {
    '파일': {'신규': {}, '열기…': {}, '닫기': {}, '저장…': {}, '별도 저장…': {}, '복제': {}},
    '편집': {'붙여넣기': {}, '붙여넣고 스타일 일치': {}, '삭제': {}, '모두 선택': {}},
    '포맷': {'서체': {'서체 보기': {}, '볼드체': {}, '이탤릭체': {}, '밑줄체': {}, '크게': {}, '작게': {}},
           '일반 텍스트 만들기': {}},
}
# A document that already has a file shows 저장 instead of 저장….
SAVED = {'파일': {'신규': {}, '저장': {}, '별도 저장…': {}}}
ENGLISH = {
    'File': {'New': {}, 'Open…': {}, 'Close': {}, 'Save…': {}, 'Save As…': {}, 'Duplicate': {}},
    'Edit': {'Paste': {}, 'Select All': {}},
    'Format': {'Font': {'Show Fonts': {}, 'Bold': {}, 'Italic': {}}, 'Make Plain Text': {}},
}
MAIL = {'메일상자': {'즐겨찾기 메일상자로 이동': {'모든 받은 편지함': {}}}}
CALENDAR = {'보기': {'오늘로 이동': {}}}


def walk(menu, path):
    """The driver's rule: at every level exactly one title is among those named."""
    walked = []
    for part in path:
        wants = [part] if isinstance(part, str) else part
        hits = [title for title in menu if title in wants]
        if len(hits) != 1:
            return None
        walked.append(hits[0]); menu = menu[hits[0]]
    return walked


def paths(flow):
    return [step.params['path'] for step in flow.steps if step.action == 'menu']


class KoreanMenuTests(unittest.TestCase):
    def test_textedit_recipes_find_their_commands_in_both_languages(self):
        for menu in (TEXTEDIT, ENGLISH):
            for build in (textedit_new_document, textedit_emphasize, textedit_save_as):
                for path in paths(build()):
                    self.assertIsNotNone(walk(menu, path), (build.__name__, path))

    def test_save_in_place_names_one_command_and_never_save_as(self):
        self.assertEqual(['파일', '저장'], walk(SAVED, SAVE_PATH))
        self.assertIsNone(walk(TEXTEDIT, SAVE_PATH))

    def test_mail_and_calendar_recipes_find_their_commands(self):
        self.assertIsNotNone(walk(MAIL, paths(mail_inbox())[0]))
        self.assertIsNotNone(walk(CALENDAR, paths(calendar_today())[0]))

    def test_the_bold_check_reads_the_korean_toolbar_button(self):
        for label in ('bold', '볼드체'):
            tree = f'0 Window  Title: "a" [focused]\n  1 CheckBox  Value: 1, Description: {label}\n'
            self.assertTrue(textedit_emphasize().steps[1].postcondition.check(tree), label)

    def test_korean_edit_and_format_commands_are_document_changes(self):
        for path in (['편집', '붙여넣고 스타일 일치'], ['포맷', '서체', '볼드체'], ['포맷', '서체', '이탤릭체'],
                     ['포맷', '서체', '밑줄체'], ['포맷', '서체', '크게'], ['포맷', '서체', '작게']):
            action = {'name': 'menu', 'path': path}
            self.assertEqual({'write_persistent'}, safety.effects_of(action, target='com.apple.TextEdit')[0], path)
            self.assertEqual({'write_persistent'},
                             safety.document_edit_effects(action, target='com.apple.TextEdit'), path)

    def test_save_as_refusal_is_explained_for_the_recipes_own_path(self):
        reply = {'type': 'error', 'error': 'action_failed', 'reason_code': 'menu_preparation_failed',
                 'effect': 'not_started', 'detail': 'user focus query failed'}
        self.assertIn('저장 명령은 보내지 않았습니다',
                      explain_save_as_menu_refusal(paths(textedit_save_as())[0], reply)['detail'])


class KoreanTitleTests(unittest.TestCase):
    def test_a_title_in_decomposed_jamo_is_the_same_document(self):
        # TextEdit reports 무제 as separate jamo; the tree reader composes it.
        nfd, nfc = (unicodedata.normalize(form, '무제 8') for form in ('NFD', 'NFC'))
        self.assertNotEqual(nfd, nfc)
        for want, got in ((nfd, nfc), (nfc, nfd)):
            self.assertTrue(validate(ContextBinding(resource_identity=want),
                                     ContextBinding(resource_identity=got)).ok)

    def test_another_title_is_still_refused(self):
        for got in ('무제 9', '무제8', '무제 8 ', '무제\u200b 8'):
            self.assertFalse(validate(ContextBinding(resource_identity='무제 8'),
                                      ContextBinding(resource_identity=got)).ok, got)


if __name__ == '__main__':
    unittest.main()
