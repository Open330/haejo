"""Live R10 language: clear Korean targets draft a manual task; negated actions are held for review.

Compiles tests/fixtures/live_agent_intent.swift with only setup/LiveAgentIntent.swift. Nothing is sent.
"""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

try:
    from tests import test_live_agent_intent as base
except ImportError:
    import test_live_agent_intent as base

CASES = {
    'task': [
        '확인 버튼 눌러 줄 수 있을까?', '확인 버튼을 좀 눌러 줄 수 있을까요?', '확인버튼눌러줄수있을까',
        '해조야, 확인 버튼 클릭해 주실 수 있을까요?', '저장 버튼 눌러 줄 수 있을까?',
        '검색창에 날씨 넣어 줘', '검색창에날씨넣어줘', '검색창에 서울 날씨 넣어 주세요', '날씨를 검색창에 넣어 줘',
        '검색창에 날씨 넣어 줄 수 있을까?',
        # not negation: "inside" and a noun that starts with the same syllable
        '폴더 안 사진 열어 줘', '안내 버튼 눌러 줘',
        # nouns that end in 안, and 제안하다
        '기획안 바꿔 줘', '초안 저장해 줘', '회의 제목 제안해 줘',
    ],
    'review': [
        '확인 버튼 안 눌러 줘', '확인 버튼 안눌러줘', '확인버튼안눌러줘', '확인 버튼 안 눌러 줄 수 있을까?',
        '메모앱안열어줘', '메모 앱안 열어 줘', '메모앱못열어줘', '메모앱안좀열어줘',
        '저장 버튼 안 눌러 줘', '검색창에 날씨 안 넣어 줘', '메모 앱 안 열어 줘',
        '삭제 버튼 눌러 줄 수 있을까?', '검색창에 비밀번호 넣어 줘',
        # a negated read-only request is never sent as a question
        '이 페이지 안 읽어 줘', '이 페이지 안 보여 줘', '날씨 안 찾아 줘', '이 페이지 안읽어줘', '이 페이지 못 읽어 줘',
        '이페이지안읽어줘', '이 페이지 안 읽어 봐 줘', '이 페이지 안 좀 읽어 줘', '이 페이지 안 읽어', '이 페이지 요약 안 해 줘',
        '이 페이지 안 빨리 읽어 줘', '이 페이지 안 자세히 설명해 줘', '노트 앱 안 바로 열어 줘',
        # a question word does not turn "you need not" into a question
        '무슨 내용인지 안 알려 줘도 돼', '무슨 내용인지 안 읽어 줘도 돼', '무슨 내용인지 알려 주지는 마',
        '어떻게 하는지 설명하지는 마', '이 메뉴가 뭔지 설명할 필요 없어',
        '무슨 내용인지 읽을 필요 없어', '무슨 내용인지 설명할 필요가 없어', '무슨 내용인지 볼 필요는 없습니다',
        '무슨내용인지알려줄필요도없어요', '어떻게 하는지 보여 줄 필요가 없다', '무슨 내용인지 볼 필요 없음',
        # joined negatives of every other verb
        '새로고침안해줘', '이 파일 저장안해줘', '제목안바꿔줘', '일정안추가해줘', '회의실안예약해줘', '답장안해줘',
        '음악안틀어줘', '이 페이지 요약안해줘', '이 문제안열어줘', '초안안읽어줘',
        '검색창에 넣어 줘', '검색창에 그거 넣어 줘', '장바구니에 이거 넣어 줘',
    ],
    'question': [
        '어떤 버튼 눌러 줄 수 있을까?', '이 버튼 눌러 줄 수 있을까?', '버튼 눌러 줄 수 있을까?',
        '내가 확인 버튼 눌러 줄 수 있을까?', '왜 확인 버튼이 안 눌러져?', '확인 버튼 누르면 어떻게 돼?',
        '이 문서 설명해 줄 수 있을까?',
        '초안 빨리 읽어 줘', '최종안 요약해 줘', '합의안 보여 줘', '이거 저장 안 해도 돼?', '왜 로그인할 필요 없어?', '왜 읽을 필요가 없어요?',
        '필요 없는 파일이 뭐야', '어떤 걸 지워도 돼', '초안 읽어 줘', '기획안 요약해 줘', '안내 읽어 줘', '폴더 안 사진 찾아 줘', '버튼이 안 눌러지는 이유 알려 줘',
    ],
}


@unittest.skipUnless(sys.platform == 'darwin' and base.SWIFTC, 'swiftc on macOS required')
class LiveR10LanguageTests(unittest.TestCase):
    def run_cases(self, version):
        cases = [(text, plan) for plan, texts in CASES.items() for text in texts]
        cases.append(('초안을 열어 줘', 'task'))
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            shutil.copy2(base.INTENT, folder / 'LiveAgentIntent.swift')
            shutil.copy2(base.FIXTURE, folder / 'main.swift')
            (folder / 'corpus.json').write_text(json.dumps([text for text, _ in cases], ensure_ascii=False),
                                                encoding='utf-8')
            built = subprocess.run([base.SWIFTC, *base.target(), '-swift-version', version,
                                    'LiveAgentIntent.swift', 'main.swift', '-o', 'check'],
                                   cwd=folder, capture_output=True, text=True, timeout=600)
            self.assertEqual(0, built.returncode, built.stderr[-4000:])
            self.assertNotIn('warning:', built.stderr)
            result = subprocess.run([str(folder / 'check'), str(folder / 'corpus.json')], capture_output=True,
                                    text=True, timeout=120,
                                    env={'PATH': '/usr/bin:/bin', 'HOME': str(folder), 'TMPDIR': str(folder)})
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn('live-agent-intent-pass', result.stdout)
        lines = result.stdout.splitlines()
        plans, quick = json.loads(lines[0]), json.loads(lines[1])
        self.assertEqual(len(cases), len(plans))
        self.assertEqual(len(cases), len(quick))
        wrong = [(text, expected, got) for (text, expected), got in zip(cases, plans) if expected != got]
        self.assertEqual([], wrong)
        # A noun ending in 안 with an explicit particle is still affirmative.
        self.assertEqual(['초안을 열어 줘'], [text for (text, _), allowed in zip(cases, quick) if allowed])

    def test_swift6(self):
        self.run_cases('6')

    def test_swift5(self):
        self.run_cases('5')


if __name__ == '__main__':
    unittest.main()
