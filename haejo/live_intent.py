"""Deterministic Korean intent classifier for Haejo Live speech.

Pure and side-effect free: no model, no Agent, no approvals, no I/O.  It only
recognises a narrow, anchored grammar and holds for everything else.  The
result is a request for the runtime, never an authorisation: the runtime must
still check anchors (for example a prior anchored row for a corrected amount)
and run its own approval for effectful kinds.

Raw speech is never placed in reasons, errors or ``repr``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace

KINDS = frozenset({'hold', 'locate', 'set_amount', 'submit', 'stop', 'undo', 'flow', 'scroll', 'survey'})
EFFECTFUL_KINDS = frozenset({'set_amount', 'submit', 'undo', 'flow', 'scroll'})
# One vertical scroll of the window's main area; the runtime turns the code into a target.
SCROLL_CODES = frozenset({'top', 'bottom', 'up', 'down'})
MAX_TEXT_CHARS = 200
MAX_QUERY_CHARS = 30
MAX_AMOUNT_WON = 10 ** 12 - 1
# Read-only control-kind locate ("두 번째 링크", "검색창", "find the last checkbox").
# ``role`` names a kind of control, never an AX role string; ``live_screen`` maps it.
ROLE_CODES = frozenset({'button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup'})
# ``position`` is a screen-space pick within that kind; exclusive with ``ordinal``.
POSITION_CODES = frozenset({'last', 'leftmost', 'rightmost', 'top', 'bottom', 'focused'})
MAX_ORDINAL = 99


@dataclass(frozen=True, repr=False)
class LiveIntent:
    kind: str = 'hold'
    query: str = ''              # label for UI, or a relative code when ``relative``
    row: int | None = None       # 1-based
    amount: int | None = None    # won
    corrected: bool = False
    reason: str = ''             # static code, never user text
    flow_name: str = ''          # exact saved Flow name from ``flows``
    relative: bool = False       # query is one of RELATIVE_CODES
    submit_forbidden: bool = False  # utterance contained "제출하지 마"
    deictic: bool = False        # query is a pointer/focus word from DEICTIC_QUERIES (read-only)
    # Named locate only: the name as said, before a particle, "위치" or "하기" was
    # taken off ("추가", "저장하기"), else ``query`` itself. Tried first, read-only.
    # Set means a named question: "Next" is a name there, never "the next one".
    spoken: str = ''
    # Control-kind locate only (read-only, ``locate`` or a partial ``hold``). ``ordinal`` is
    # 1-based in reading order among that kind, never a row; ``role_label`` is the label said
    # with the kind ("도움말" in "도움말 링크"). ``query`` stays the literal name, tried first.
    role: str = ''
    ordinal: int | None = None
    position: str = ''
    role_label: str = ''
    # ``scroll`` only: one of SCROLL_CODES, set by the exact final grammar and nothing else.
    scroll: str = ''
    # Named locate only (read-only): punctuation was written before the end ("내보내기… 어디야"),
    # so a label that differs from another only by punctuation is not picked over it.
    punctuated: bool = False

    def __post_init__(self):
        if self.kind not in KINDS:
            raise ValueError('invalid live intent kind')
        if (self.kind == 'scroll') != (type(self.scroll) is str and self.scroll in SCROLL_CODES) \
                or type(self.scroll) is not str:
            raise ValueError('invalid live intent scroll')
        if self.kind == 'scroll' and (
                self.query or self.row is not None or self.amount is not None or self.corrected or self.reason
                or self.flow_name or self.relative or self.submit_forbidden or self.deictic or self.spoken
                or self.role or self.ordinal is not None or self.position or self.role_label):
            raise ValueError('invalid live intent scroll')     # a scroll carries no other target
        if self.kind == 'survey' and (
                self.query or self.row is not None or self.amount is not None or self.corrected or self.reason
                or self.flow_name or self.relative or self.submit_forbidden or self.deictic or self.spoken
                or self.ordinal is not None or self.position or self.role_label or self.scroll):
            raise ValueError('invalid live intent survey')     # a survey carries a kind at most
        if self.role not in ROLE_CODES and self.role != '':
            raise ValueError('invalid live intent role')
        if self.position not in POSITION_CODES and self.position != '':
            raise ValueError('invalid live intent position')
        if self.ordinal is not None and (type(self.ordinal) is not int or not 1 <= self.ordinal <= MAX_ORDINAL):
            raise ValueError('invalid live intent ordinal')
        if type(self.role_label) is not str:
            raise ValueError('invalid live intent role label')
        if type(self.punctuated) is not bool or (self.punctuated and (
                self.kind not in ('locate', 'hold') or not self.query or self.relative or self.deictic)):
            raise ValueError('invalid live intent punctuation')
        typed = self.ordinal is not None or self.position or self.role_label
        if (typed and not self.role) or (self.role and self.kind not in ('locate', 'hold', 'survey')) \
                or (self.ordinal is not None and self.position) \
                or (self.role_label and (self.ordinal is not None or self.position)) \
                or (self.role and (self.row is not None or self.relative or self.deictic)):
            raise ValueError('invalid live intent role fields')

    def __repr__(self):
        query = repr(self.query) if self.relative or self.deictic else f'<{len(self.query)} chars>'
        return (f'LiveIntent(kind={self.kind!r}, query={query}, row={self.row!r}, '
                f'amount={self.amount!r}, corrected={self.corrected!r}, reason={self.reason!r}, '
                f'flow_name=<{len(self.flow_name)} chars>, relative={self.relative!r}, '
                f'submit_forbidden={self.submit_forbidden!r}, deictic={self.deictic!r}, '
                f'spoken=<{len(self.spoken)} chars>, role={self.role!r}, ordinal={self.ordinal!r}, '
                f'position={self.position!r}, role_label=<{len(self.role_label)} chars>, '
                f'scroll={self.scroll!r}, punctuated={self.punctuated!r})')

    __str__ = __repr__

    @property
    def effectful(self):
        return self.kind in EFFECTFUL_KINDS


def _hold(reason, **extra):
    return LiveIntent('hold', reason=reason, **extra)


# --- normalisation -----------------------------------------------------------

_ZERO_WIDTH = dict.fromkeys(map(ord, '​‌‍⁠﻿­'), None)
_QUOTES = re.compile(r'[\'"‘’“”`「」『』]')
# '.' and ',' next to a digit are kept so "3.5만" / "3," stay visibly malformed.
_SOFT_SEP = re.compile(r'(?<![0-9])[.,](?![0-9])')
_HARD_SEP = re.compile(r'[!?;:~。、…·؟‽¿⁉]+')
_CAPTION = re.compile(r'[\[\]()♪♫【】]|자막|구독|시청해주셔|시청해주셨|좋아요와|알림설정|mbc뉴스')
_DASH = re.compile(r'[-−‐‑‒–—]')
_FOREIGN_CURRENCY = re.compile(
    r'[$€¥£₩]|[0-9십백천만억](?:달러|불|엔|유로|위안|파운드|usd|krw|dollars?)|마이너스|음수')


# Bare or conjoining jamo, Hangul fillers and U+FFFD left after NFC mean a broken or
# misread word; NFKC would otherwise compose "ㅎㅐ" into "해".
_BROKEN_HANGUL = re.compile('[ᄀ-ᇿ㄰-㆏ꥠ-꥿ힰ-퟿ﾠ-ￜ�]')
# Arabic digits separated by anything but a single ',' or '.' ("1~2", "3 3만", "3:5")
# are two numbers or a range, never one.
_SPLIT_ARABIC = re.compile(r'(?<=[0-9])([^0-9a-z가-힣]+)(?=[0-9])')
# Inside an amount or row, a space after a bare numeral ("오 만", "3 3만") splits it;
# spaces after a unit ("3만 5천", "십오만 삼천") stay valid.
_SPLIT_NUMERAL = re.compile(r'[0-9일이삼사오육칠팔구십] [0-9일이삼사오육칠팔구십백천만억]'
                            # "3천 5만": a space after a small unit cannot start a larger group.
                            r'|[십백천] [0-9일이삼사오육칠팔구십백천]+[만억]')
# A numeral token with a digit or unit, then punctuation, then another numeral
# ("3천~5만", "천/2만", "삼천·오만", "3만, 5만") is a range or two numbers.  Checked on
# NFKC text before punctuation becomes spaces.  Lone ','/'.' inside Arabic digits is
# left to the grouping/decimal checks.
_NUMERAL = '0-9일이삼사오육칠팔구십백천만억'
_SPLIT_COMPOUND = re.compile(rf'([{_NUMERAL}]+)(\s*)([^\s0-9a-z가-힣]+)(\s*)(?=[{_NUMERAL}])')
# Partial text ending in a numeral (or 원) plus punctuation may still grow into a range.
_PARTIAL_OPEN_NUMBER = re.compile(rf'[{_NUMERAL}원]\s*[^\s0-9a-z가-힣]+\s*$')
_QUESTION_MARKS = re.compile('[?？﹖⁇⁈⁉؟‽¿]')


def _malformed_text(text):
    """True for surrogates, format/zero-width, private, unassigned, combining or broken Hangul."""
    nfc = unicodedata.normalize('NFC', text)
    if _BROKEN_HANGUL.search(nfc):
        return True
    for ch in nfc:
        cat = unicodedata.category(ch)
        if cat in ('Cs', 'Cf', 'Co', 'Cn') or cat[0] == 'M' or (cat == 'Cc' and ch not in '\t\n\r'):
            return True
    return False


def _split_number(text):
    t = unicodedata.normalize('NFKC', text)
    if any(m.group(1) not in (',', '.') for m in _SPLIT_ARABIC.finditer(t)):
        return True
    for m in _SPLIT_COMPOUND.finditer(t):
        token, before, punct, after = m.groups()
        if not re.search(r'[0-9십백천만억]', token):
            continue                    # a lone Korean digit word ("금액이, 오만") is not a number
        if punct in (',', '.') and not before and not after and token[-1].isdigit() \
                and t[m.end()].isdigit():
            continue                    # 30,000 / 3.5: grouping and decimals are checked later
        return True
    return False


def _open_partial_number(text):
    """Partial text whose last number may still be growing ("3천~", "3천 5")."""
    t = unicodedata.normalize('NFKC', text).casefold()
    if _PARTIAL_OPEN_NUMBER.search(t):
        return True
    tokens = _normalize(text)[0].split(' ')
    return len(tokens) > 1 and re.fullmatch(r'[0-9일이삼사오육칠팔구]+', tokens[-1]) is not None \
        and re.search(rf'[{_NUMERAL}]$', tokens[-2]) is not None


def _normalize(text):
    t = unicodedata.normalize('NFKC', text).translate(_ZERO_WIDTH)
    t = ''.join(' ' if unicodedata.category(c)[0] in 'CZ' else c for c in t).casefold()
    question = bool(_QUESTION_MARKS.search(t))
    t = _QUOTES.sub('', t)
    t = _SOFT_SEP.sub(' ', t)
    t = _HARD_SEP.sub(' ', t)
    return ' '.join(t.split()), question


def spoken_form(label):
    """A screen label as ``classify`` would leave it had a person said it ("저장…" -> "저장")."""
    return _normalize(label)[0]


def _punctuated(text):
    """Punctuation that ``_normalize`` drops, anywhere but at the end of the utterance."""
    t = unicodedata.normalize('NFKC', text).rstrip(' \t\r\n.,!?;:~。、…·؟‽¿⁉')
    return bool(_SOFT_SEP.search(t) or _HARD_SEP.search(t))


def _compact(s):
    return s.replace(' ', '')


# --- vocabulary --------------------------------------------------------------

_ACKS = frozenset({'네', '예', '응', '어', '음', '그래', '좋아', '맞아', '오케이', 'ok', 'okay',
                   '알겠어', '알았어', '네네', '예예', '그래요', '좋아요', '네맞아요', '맞아요'})
_NO_ANSWERS = frozenset({'아니요', '아뇨', '아니오', '노', 'no'})
_DEICTIC = frozenset({'여기', '거기', '저기', '이거', '그거', '저거', '여긴', '거긴', '이게', '그게',
                      '저게', '이곳', '그곳', '지금', '나', '내가', '우리', '이건', '그건', '뭐'})
_STOP = frozenset({'멈춰', '멈춰줘', '멈춰요', '멈춰주세요', '그만', '그만해', '그만해줘', '그만해요',
                   '그만해주세요', '중지', '중지해', '중지해줘', '정지', '정지해', '정지해줘',
                   '중단', '중단해', '중단해줘', '중단해주세요', '스톱', 'stop', '잠깐멈춰'})
_UNDO = frozenset({'되돌려', '되돌려줘', '되돌려주세요', '실행취소', '실행취소해', '실행취소해줘',
                   '실행취소해주세요', '방금거되돌려줘', '원래대로돌려줘', '원래대로되돌려줘', 'undo'})
_NEGATION = re.compile(r'지마|지말|지않|않아|않게|안해|안돼|안되|안바|안넣|안눌|안적|못해|말아|금지')
_SUBMIT = re.compile(r'(?:이한건|이건|이거|이것|이항목)?(?:을|를)?제출(?:해|해줘|해주세요|해요|하자)')
_FLOW = re.compile(r'(?P<name>.+?)(?P<word>플로우|플로|흐름)(?:을|를)?(?:실행|시작|돌려)(?:해)?(?:줘|주세요)?')
RELATIVE_CODES = {'옆': 'adjacent', '오른쪽': 'right', '왼쪽': 'left', '위': 'up', '아래': 'down',
                  '밑': 'down', '다음': 'next', '이전': 'previous'}
_RELATIVE = re.compile(r'(?:그|이|저)?(?P<rel>옆|오른쪽|왼쪽|위|아래|밑|다음|이전)'
                       r'(?:에|쪽|쪽에|에있는|쪽에있는|의)?(?:거|것|꺼|칸|버튼|항목)(?:야|요|이야)?')
# Said alone these name a paging button at least as often as a step from focus: held.
_PAGE_BUTTON = re.compile(r'(?:다음|이전)버튼(?:야|요|이야)?')
_WHERE = (r'(?:어디야|어디있어|어딨어|어디에있어|어디있지|어디예요|어디에요|어디있어요|어딨어요|어디있나요|'
          r'어디지|어딨지|어디에있지|어디에있어요|어디에있나요|어딨나요)')
_SHOW = r'(?:찾아줘|찾아주세요|보여줘|보여주세요)'
_LOCATE_Q = re.compile(r'(?P<q>.+?)(?:이|가|은|는)?' + _WHERE)
_FIND = re.compile(r'(?P<q>.+?)(?:을|를|의)?(?:위치|자리)?(?:만|를|을)?' + _SHOW)
# Words a control may be named with that the filters above also use. A find question is
# read-only and matches a label exactly, so there they are a name: nowhere else.
_CAPTION_NAME = re.compile(r'자막|구독|알림설정')
_NEGATION_NAME = re.compile(r'지않(?:기|음)|금지')
# Trailing control nouns are dropped so the screen can alias the bare label ("굵게", "제출").
_LABEL_SUFFIX = re.compile(r'(?:하는|하기|할수있는)?(?:버튼|아이콘|단추)$')
# The name as said: everything before the question, keeping what ``q`` may have
# taken for a particle, "위치" or "하기" ("추가", "내 위치", "저장하기"). After a
# control noun the rest is grammar only ("저장 버튼이", "제출 버튼 위치만").
_SPOKEN_WHERE = re.compile(r'(?P<body>.+?)' + _WHERE)
_SPOKEN_SHOW = re.compile(r'(?P<body>.+?)(?:만)?' + _SHOW)
_SPOKEN_CONTROL = re.compile(r'(?P<name>.+?)(?:할수있는|하는)?(?:버튼|아이콘|단추)'
                             r'(?:이|가|은|는|을|를|의)?(?:위치|자리)?(?:만|를|을)?')
# A particle that cannot follow the syllable before it is part of the name
# ("마을": 을 never follows a vowel), so ``q`` keeps it.
_AFTER_CODA = frozenset('이은을')
_AFTER_VOWEL = frozenset('가는를')
# Pointer/focus words a screen may resolve read-only; other deictic words still hold.
DEICTIC_QUERIES = {'여기': '여기', '여긴': '여기', '이거': '이거', '이게': '이거', '이건': '이거',
                   '거기': '거기', '그거': '그거', '저기': '저기', '저거': '저거'}
_KO_ORD_BEONJJAE = {'첫': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10}
_KO_ORD_JJAE = {'첫': 1, '둘': 2, '셋': 3, '넷': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8, '아홉': 9, '열': 10}
_ROW = (r'(?:(?P<rd>[1-9][0-9]?)(?:(?:번째|번)(?:줄|행|항목)|행)'
        r'|(?P<rb>첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열)번째(?:줄|행|항목)'
        r'|(?P<rj>첫|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)째(?:줄|행|항목))')
_ROW_ONLY = re.compile(_ROW + r'(?:의)?(?:금액|가격|액수)?(?:을|를|은|는)?(?:보여줘|보여주세요)?')
_ROW_SUBMIT = re.compile(_ROW + r'(?:만)?(?:을|를|은|는)?제출(?:해|해줘|해주세요|해요|하자)?')
_ROW_PREFIX = re.compile(_ROW)
# Read-only row lookup inside a locate question: "(이 표의) 두 번째 줄 (금액) (칸)".
_ROW_LOCATE = re.compile(r'(?:이표의|이표에서|표의|표에서)?' + _ROW +
                         r'(?:의)?(?:금액|가격|액수)?(?:칸|필드|입력칸|입력란)?(?:을|를|은|는|이|가)?')
# Dictation drops "줄": "두 번째 금액 어디야" is a read-only lookup of the 2nd amount.  Locate only;
# never part of the write/submit/correction grammar, and only with an explicit 금액.
_ORDINAL_AMOUNT_LOCATE = re.compile(
    r'(?:(?P<rd>[1-9][0-9]?)번째|(?P<rb>첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열)번째'
    r'|(?P<rj>첫|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)째)'
    r'금액(?:칸|필드|입력칸|입력란)?(?:을|를|은|는|이|가)?')
_ORDINAL_ANY = re.compile(r'(?:[0-9]+|첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열)번째'
                          r'|(?:첫|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)째')
# After a correction marker only, STT may drop "거": "아니 오른쪽" == "아니 오른쪽 거".
_BARE_RELATIVE = frozenset(RELATIVE_CODES)
_AMOUNT = re.compile(
    r'(?:' + _ROW + r'(?:의|에)?)?'
    r'(?P<field>금액|가격|액수)?(?:을|를|은|는)?'
    r'(?P<amt>[0-9.,영공일이삼사오육칠팔구십백천만억]+)'
    r'(?:(?P<won>원)(?:이야|이요|입니다|요|(?P<obj>을|를))?)?'
    r'(?P<to>으로|로)?'
    r'(?P<verb>(?:바꿔|변경해|수정해|입력해|넣어|적어|맞춰|해)(?:줘|주세요)?)?')
_PUT_VERBS = ('입력해', '넣어', '적어')
_PARTICLE_MAN = re.compile(r'(?:줄|행|항목|금액|가격|액수)(?:에|을|를|은|는)?만')
_SUBMIT_GUARD = re.compile(
    r'제출\s*(?:은|는)?\s*(?:아직\s*)?(?:하지|하진)\s*'
    r'(?:마세요|마요|마|말아\s*(?:줘|주세요|요)?|말고|말자)(?=\s|$)')
_MARKER = re.compile(
    r'(?:(?<=\s)|^)(?:(?:아니\s*)?그게\s*아니라|그거\s*아니고|그거\s*말고|이거\s*말고|'
    r'아니야|아니지|아니고|아니|말고)(?=\s|$)')


def _row_value(m):
    if m.group('rd'):
        return int(m.group('rd'))
    if m.group('rb'):
        return _KO_ORD_BEONJJAE[m.group('rb')]
    if m.group('rj'):
        return _KO_ORD_JJAE[m.group('rj')]
    return None


# --- won amounts -------------------------------------------------------------

_KO_DIGIT = {'일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, '육': 6, '칠': 7, '팔': 8, '구': 9}
_D = r'([1-9]|[일이삼사오육칠팔구])'
_SMALL = re.compile(r'(?:' + _D + r'?(천))?(?:' + _D + r'?(백))?(?:' + _D + r'?(십))?' + _D + r'?')


def _digit(token):
    return int(token) if token.isdigit() else _KO_DIGIT[token]


def _small(s, *, allow_long):
    if re.fullmatch(r'[0-9]+', s):
        value = int(s)
        return value if allow_long or value <= 9999 else None
    m = _SMALL.fullmatch(s)
    if not s or not m:
        return None
    total = 0
    for index, mult in ((0, 1000), (2, 100), (4, 10)):
        if m.group(index + 2):
            total += (_digit(m.group(index + 1)) if m.group(index + 1) else 1) * mult
    if m.group(7):
        total += _digit(m.group(7))
    return total


def parse_won(amount, *, has_won):
    """Parse a compact Korean/Arabic won expression; None when malformed."""
    if '.' in amount:
        return None
    for run in re.findall(r'[0-9,]+', amount):
        if ',' in run:
            if not re.fullmatch(r'[1-9][0-9]{0,2}(?:,[0-9]{3})+', run):
                return None
        elif len(run) > 1 and run[0] == '0':
            return None
    s = amount.replace(',', '')
    if not has_won and not re.search(r'[십백천만억]', s):
        return None
    total, rest, seen_big = 0, s, False
    for unit, mult in (('억', 10 ** 8), ('만', 10 ** 4)):
        if unit not in rest:
            continue
        head, _, rest = rest.partition(unit)
        if unit in rest:
            return None
        if head == '':
            if seen_big:
                return None
            value = 1
        else:
            value = _small(head, allow_long=False)
            if not value:
                return None
        total += value * mult
        seen_big = True
    if rest:
        value = _small(rest, allow_long=not seen_big)
        if not value or (seen_big and value < 10):
            return None
        total += value
    return total if 0 < total <= MAX_AMOUNT_WON else None


# --- segments ----------------------------------------------------------------

@dataclass(frozen=True)
class _Frag:
    kind: str
    row: int | None = None
    amount: int | None = None
    query: str = ''
    relative: bool = False
    flow_name: str = ''
    anchored: bool = False
    deictic: bool = False
    weak: bool = False      # Korean numerals only, no 원: "이만" may be the idiom "enough"
    spoken: str = ''        # locate only, see ``LiveIntent.spoken``
    role: str = ''          # control-kind locate only, see ``LiveIntent.role``
    ordinal: int | None = None
    position: str = ''
    role_label: str = ''


def _spaced_prefix(spaced, compact_len):
    seen = 0
    for i, ch in enumerate(spaced):
        if ch != ' ':
            seen += 1
            if seen == compact_len:
                return spaced[:i + 1].strip()
    return spaced.strip()


def _has_coda(syllable):
    return (ord(syllable) - 0xAC00) % 28 != 0


def _spoken_name(c, q):
    """(q, spoken) for a named locate: see ``LiveIntent.spoken``; both compact."""
    m = _SPOKEN_WHERE.fullmatch(c) or _SPOKEN_SHOW.fullmatch(c)
    if m is None:
        return q, q
    spoken = m.group('body')
    control = _SPOKEN_CONTROL.fullmatch(spoken)
    if control:
        spoken = control.group('name')
    if spoken == q or not spoken.startswith(q) or len(spoken) > MAX_QUERY_CHARS \
            or spoken in _DEICTIC or spoken in DEICTIC_QUERIES \
            or _ROW_PREFIX.search(spoken) or _ORDINAL_ANY.search(spoken):
        return q, q
    tail, last = spoken[len(q):], q[-1]
    if len(tail) == 1 and '가' <= last <= '힣' and (
            (tail in _AFTER_CODA and not _has_coda(last)) or (tail in _AFTER_VOWEL and _has_coda(last))):
        return spoken, spoken   # not a particle here: "마을", "단가"
    return q, spoken


def _label(seg, q, c):
    m = _ROW_LOCATE.fullmatch(q) or _ORDINAL_AMOUNT_LOCATE.fullmatch(q)
    if m:
        if _SPLIT_NUMERAL.search(seg):
            return _Frag('split_number')
        return _Frag('row', row=_row_value(m))
    # Any other label containing a row phrase ("두 번째 줄 제출 버튼", "그 표의 두 번째 줄") is not guessed.
    if _ROW_PREFIX.search(q) or _ORDINAL_ANY.search(q):
        return _Frag('row_label')
    if q in DEICTIC_QUERIES:
        return _Frag('locate', query=DEICTIC_QUERIES[q], deictic=True)
    if q in _DEICTIC:
        return _Frag('deictic')
    q = _LABEL_SUFFIX.sub('', q) or q
    if len(q) > MAX_QUERY_CHARS:
        return _Frag('unsupported')
    q, spoken = _spoken_name(c, q)
    return _Frag('locate', query=_spaced_prefix(seg, len(q)),
                 spoken=_spaced_prefix(seg, len(spoken)))


# --- control kinds -------------------------------------------------------------
#
# "<position> <kind> 어디야 / 찾아줘 / 보여줘", "<label> <kind> ...", "<kind> ..." and the English
# "find / show (me) / where is (the) <position> <label> <kind>". Read-only locate only: no verb
# of input, press or check is accepted here, and negation is caught before this runs. Bare
# buttons and "<label> 버튼" keep the R2 name reading; "<label> 입력란/입력칸" is a text kind whose
# whole name (and so the amount field alias) is tried first. Anything else that looks like a
# kind with a position held is never guessed.

_KO_KIND_NOUNS = {
    'search': ('검색입력란', '검색입력창', '검색필드', '검색상자', '검색박스', '검색창', '검색란', '검색바'),
    'radio': ('라디오버튼', '라디오단추', '라디오'),
    'popup': ('드롭다운메뉴', '드롭다운', '팝업버튼', '팝업메뉴', '콤보박스', '콤보상자', '선택상자', '선택박스'),
    'checkbox': ('체크박스', '체크상자', '확인란'),
    'text': ('텍스트입력란', '텍스트필드', '텍스트상자', '텍스트박스', '입력필드', '입력창', '입력란', '입력칸'),
    'link': ('하이퍼링크', '링크'),
    'button': ('버튼', '단추'),
}
_KO_NOUN_KIND = {noun: kind for kind, nouns in _KO_KIND_NOUNS.items() for noun in nouns}
_KO_NOUNS = '|'.join(sorted(_KO_NOUN_KIND, key=len, reverse=True))
# A survey numbers up to 12, so a read-only kind ordinal also takes 11 and 12 in words
# ("열한 번째 버튼"). Rows and every effect keep the R2 one-to-ten words above.
_KO_KIND_ORD_BEONJJAE = {**_KO_ORD_BEONJJAE, '열한': 11, '열두': 12}
_KO_KIND_ORD_JJAE = {**_KO_ORD_JJAE, '열한': 11, '열두': 12, '열둘': 12}
_KO_KIND_ORDINAL = (r'(?P<od>[1-9][0-9]?)번째|(?P<ob>첫|두|세|네|다섯|여섯|일곱|여덟|아홉|열한|열두|열)번째'
                    r'|(?P<oj>첫|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열한|열두|열둘|열)째')
# "두 번째 링크" said alone, without 어디야/찾아줘: exactly an ordinal and a kind, nothing else.
_KO_BARE_ORDINAL = re.compile(rf'(?:{_KO_KIND_ORDINAL})(?P<noun>{_KO_NOUNS})')
_KO_KIND_BODY = re.compile(
    rf'(?:(?:{_KO_KIND_ORDINAL}'
    r'|(?P<last>(?:맨|가장|제일)?마지막|맨끝)'
    r'|(?:맨|가장|제일)(?P<edge>왼쪽|오른쪽|위|아래|밑)'
    r'|(?P<focus>(?:지금|현재)?포커스(?:가)?(?:된|있는|간)))(?:쪽에있는|에있는|쪽|의|에)?)?'
    rf'(?P<label>.*?)(?P<noun>{_KO_NOUNS})'
    r'(?:이|가|은|는|을|를|의)?(?:위치|자리)?(?:만)?(?:을|를)?')
_KO_EDGE = {'왼쪽': 'leftmost', '오른쪽': 'rightmost', '위': 'top', '아래': 'bottom', '밑': 'bottom'}
_EN_ORDINAL = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5, 'sixth': 6, 'seventh': 7,
               'eighth': 8, 'ninth': 9, 'tenth': 10, 'eleventh': 11, 'twelfth': 12, '1st': 1, '2nd': 2,
               '3rd': 3, '4th': 4, '5th': 5, '6th': 6, '7th': 7, '8th': 8, '9th': 9, '10th': 10, '11th': 11,
               '12th': 12}
_EN_POSITION = {'last': 'last', 'very last': 'last', 'leftmost': 'leftmost', 'left most': 'leftmost',
                'rightmost': 'rightmost', 'right most': 'rightmost', 'topmost': 'top', 'top': 'top',
                'bottommost': 'bottom', 'bottom': 'bottom', 'focused': 'focused',
                'currently focused': 'focused'}
_EN_NOUN_KIND = {'button': 'button', 'link': 'link', 'hyperlink': 'link',
                 'search field': 'search', 'search box': 'search', 'search bar': 'search',
                 'text field': 'text', 'text box': 'text', 'input field': 'text', 'text input': 'text',
                 'checkbox': 'checkbox', 'check box': 'checkbox',
                 'radio button': 'radio', 'radio': 'radio',
                 'popup button': 'popup', 'pop up button': 'popup', 'popup menu': 'popup',
                 'pop up menu': 'popup', 'dropdown': 'popup', 'drop down': 'popup',
                 'dropdown menu': 'popup', 'drop down menu': 'popup', 'combo box': 'popup', 'combobox': 'popup'}


def _alternation(words):
    return '|'.join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_EN_KIND = re.compile(
    r'(?:please |can you |could you )?'
    r'(?:find|show|show me|highlight|locate|point to|point out|where is|wheres|where s)'
    r'(?: me)? (?:the |a )?'
    rf'(?:(?P<ord>{_alternation(list(_EN_ORDINAL) + list(_EN_POSITION))}) )?'
    r'(?:(?P<label>[a-z0-9](?:[a-z0-9 ]{0,28}[a-z0-9])?) )??'
    rf'(?P<noun>{_alternation(_EN_NOUN_KIND)})(?: for me)?(?: please)?')
# English words that turn a label into a pointer, a relative step or a position.
_EN_NOT_LABEL = frozenset({'this', 'that', 'these', 'those', 'it', 'here', 'there', 'next', 'previous',
                           'right', 'left', 'other', 'another', 'same', 'top', 'bottom', 'last', 'first',
                           'only', 'one', 'focused', 'selected', 'current', 'my', 'your'})
_KO_POINTER_LABELS = frozenset({'이', '그', '저', '요', '이런', '그런', '저런', '방금', '아까', '같은', '다른'})
_KO_RELATIVE_WORDS = re.compile(r'옆|오른쪽|왼쪽|위|아래|밑|다음|이전|앞|뒤')


def _spaced_slice(spaced, start, end):
    """``spaced`` characters whose compact positions fall in [start, end), spaces collapsed."""
    out, seen = [], 0
    for ch in spaced:
        if ch == ' ':
            if start < seen < end:
                out.append(ch)
            continue
        if start <= seen < end:
            out.append(ch)
        seen += 1
    return ' '.join(''.join(out).split())


def _ko_kind(seg, c):
    """A control-kind frag for a Korean locate question, or None to read it as before."""
    m = _SPOKEN_WHERE.fullmatch(c) or _SPOKEN_SHOW.fullmatch(c)
    # Rows and amount fields keep their R2 readings ("둘째 줄 금액 입력칸").
    if m is None or _ROW_PREFIX.search(m.group('body')) or re.search(r'금액|가격|액수', m.group('body')):
        return None
    body = _KO_KIND_BODY.fullmatch(m.group('body'))
    if body is None:
        return None
    kind, noun, label = _KO_NOUN_KIND[body.group('noun')], body.group('noun'), body.group('label')
    ordinal = _row_value_of(body.group('od'), body.group('ob'), body.group('oj'))
    position = ('last' if body.group('last') else _KO_EDGE.get(body.group('edge') or '', '')
                or ('focused' if body.group('focus') else ''))
    positioned = ordinal is not None or bool(position)
    if label:
        if _ROW_PREFIX.search(label) or _ORDINAL_ANY.search(label):
            return None                     # R2 row_label hold
        if positioned:
            return _Frag('row_label')       # "두 번째 도움말 링크": not guessed
        # "<이름> 입력란/입력칸" is a text kind too: the selector still tries the whole name as
        # said first, so the R2 amount field alias ("식비 입력란" -> "식비 금액") wins and
        # stays strict (ambiguous holds); only a name it does not find falls to the field kind.
        if kind == 'button' or _KO_RELATIVE_WORDS.search(label):
            return None                     # R2 name or literal reading
        if label in _KO_POINTER_LABELS or label in _DEICTIC or label in DEICTIC_QUERIES:
            return _Frag('deictic')         # "이 링크": no pointer-and-kind guess
        if len(label) > MAX_QUERY_CHARS:
            return _Frag('unsupported')
    elif kind == 'button' and not positioned:
        return None                         # bare "버튼": the R2 literal name
    if positioned:
        return _Frag('locate', role=kind, ordinal=ordinal, position=position)
    q = (_LOCATE_Q.fullmatch(c) or _FIND.fullmatch(c))
    literal = _label(seg, q.group('q'), c) if q else _Frag('unsupported')
    if literal.kind != 'locate' or literal.relative or literal.deictic:
        return literal
    start = m.start('body') + body.start('label')
    return _Frag('locate', query=literal.query, spoken=literal.spoken, role=kind,
                 role_label=_spaced_slice(seg, start, start + len(label)) if label else '')


_EN_BUTTON_NAME = re.compile(r'[a-z]+(?: [a-z]+){0,3}')
_EN_NOT_BUTTON_NAME = frozenset({'click', 'press', 'tap', 'push', 'hit', 'type', 'enter', 'fill', 'check',
                                 'uncheck', 'toggle', 'select', 'scroll', 'and', 'then', 'or', 'also', 'not',
                                 'dont', 'don', 'no', 'number', 'numbers', 'times', 'twice', 'button',
                                 'buttons', 'link', 'field'})


def _bare_ordinal(c):
    """A kind ordinal said alone ("두 번째 링크"), or None."""
    m = _KO_BARE_ORDINAL.fullmatch(c)
    if m is None:
        return None
    return _Frag('locate', role=_KO_NOUN_KIND[m.group('noun')],
                 ordinal=_row_value_of(m.group('od'), m.group('ob'), m.group('oj')))


def _en_kind(seg):
    m = _EN_KIND.fullmatch(seg)
    if m is None:
        return None
    kind, word, label = _EN_NOUN_KIND[m.group('noun')], m.group('ord'), m.group('label') or ''
    ordinal = _EN_ORDINAL.get(word or '')
    position = _EN_POSITION.get(word or '', '')
    positioned = ordinal is not None or bool(position)
    if label:
        words = set(label.split())
        if positioned or words & _EN_NOT_LABEL or words & set(_EN_ORDINAL):
            return _Frag('unsupported')
        if kind == 'button':
            # "find the sign in button": the R2 name reading of "<이름> 버튼", in English. A few
            # plain words only: never a digit, a number, an action or a joined request.
            if not _EN_BUTTON_NAME.fullmatch(label) or words & _EN_NOT_BUTTON_NAME:
                return _Frag('unsupported')
            return _Frag('locate', query=label, spoken=label)
    elif kind == 'button' and not positioned:
        return _Frag('unsupported')
    return _Frag('locate', role=kind, ordinal=ordinal, position=position, role_label=label)


# --- explicit rank of one kind ----------------------------------------------------
#
# "2번 버튼 찾아줘", "버튼 2번 어디야?", "find button number 2", "where is link number 2?":
# the number a survey badge shows, said with its kind, is that kind's ordinal, located
# read-only on a fresh read exactly as "두 번째 버튼". Only ASCII digits 1..12 (the badges),
# only a singular kind word, only with "번" or "number", and only with a where/find/show
# verb: "버튼 2" or "button 2" may be a label and keeps its literal reading, "2번" alone,
# "2번 줄", "주소 2번", "2번 버튼 눌러줘" and every effect read as before. Nothing is
# remembered from the badges: the selector counts the window as it is now.

MAX_RANK = 12
_RANK_PARTICLES = r'(?:이|가|은|는|을|를|의)?(?:위치|자리)?(?:만)?(?:을|를)?'
_KO_RANK = re.compile(rf'(?:(?P<n1>[0-9]{{1,3}})번(?P<k1>{_KO_NOUNS})|(?P<k2>{_KO_NOUNS})(?P<n2>[0-9]{{1,3}})번)'
                      + _RANK_PARTICLES)
_EN_RANK = re.compile(
    r'(?:please |can you |could you )?'
    r'(?:find|show|show me|highlight|locate|point to|point out|where is|wheres|where s)'
    r'(?: me)? (?:the )?'
    rf'(?P<noun>{_alternation(_EN_NOUN_KIND)}) number (?P<n>[0-9]{{1,3}})(?: for me)?(?: please)?')


def _rank_number(digits):
    """1..MAX_RANK from plain digits, no leading zero; None otherwise."""
    if not digits.isascii() or not digits.isdigit() or digits[0] == '0':
        return None
    n = int(digits)
    return n if 1 <= n <= MAX_RANK else None


def _rank(seg, c):
    """A kind ordinal frag for an explicit "<n>번 <kind>" / "<kind> number <n>", or None."""
    m = _SPOKEN_WHERE.fullmatch(c) or _SPOKEN_SHOW.fullmatch(c)
    ko = _KO_RANK.fullmatch(m.group('body')) if m else None
    if ko:
        noun, digits = (ko.group('k1'), ko.group('n1')) if ko.group('n1') else (ko.group('k2'), ko.group('n2'))
        kind = _KO_NOUN_KIND[noun]
    else:
        en = _EN_RANK.fullmatch(seg)
        if en is None:
            return None
        kind, digits = _EN_NOUN_KIND[en.group('noun')], en.group('n')
    n = _rank_number(digits)
    if n is None:
        return _Frag('unsupported')     # "0번 버튼", "13번 버튼": a rank no badge shows
    return _Frag('locate', role=kind, ordinal=n)


def _row_value_of(rd, rb, rj):
    """A read-only kind ordinal from ``_KO_KIND_BODY``; never a row."""
    if rd:
        return int(rd)
    if rb:
        return _KO_KIND_ORD_BEONJJAE[rb]
    if rj:
        return _KO_KIND_ORD_JJAE[rj]
    return None


def _flow_names(flows):
    if isinstance(flows, (str, bytes)) or flows is None:
        return {}
    names = {}
    for name in flows:
        if type(name) is not str or not name.strip() or len(name) > MAX_TEXT_CHARS:
            continue
        key = _compact(_normalize(name)[0])
        if key:
            names.setdefault(key, set()).add(name)
    return names


def _finds(spaced):
    """One whole read-only find question ("… 어디야 / 찾아줘 / 보여줘"), nothing corrected."""
    c = _compact(spaced)
    return bool(_LOCATE_Q.fullmatch(c) or _FIND.fullmatch(c)) and len(_split_corrections(spaced)) == 1


def _parse_segment(seg, flow_names, *, finds=False):
    c = _compact(seg)
    if not c:
        return _Frag('empty')
    if c in _ACKS:
        return _Frag('ack')
    if c in _NO_ANSWERS:
        return _Frag('negative_answer')
    if c in _DEICTIC:
        return _Frag('deictic')
    if _NEGATION.search(_NEGATION_NAME.sub(' ', c) if finds else c):
        return _Frag('negated')
    if c in _STOP:
        return _Frag('stop')
    if c in _UNDO:
        return _Frag('undo')
    if _SUBMIT.fullmatch(c):
        return _Frag('submit')
    m = _ROW_SUBMIT.fullmatch(c)
    if m:
        if _SPLIT_NUMERAL.search(seg):
            return _Frag('split_number')
        return _Frag('submit', row=_row_value(m))
    m = _FLOW.fullmatch(c)
    if m:
        found = flow_names.get(m.group('name'), set()) | flow_names.get(m.group('name') + m.group('word'), set())
        return _Frag('flow', flow_name=next(iter(found))) if len(found) == 1 else _Frag('unknown_flow')
    m = _RELATIVE.fullmatch(c)
    if m:
        return _Frag('locate', query=RELATIVE_CODES[m.group('rel')], relative=True)
    if c in _BARE_RELATIVE:
        return _Frag('bare_relative', query=RELATIVE_CODES[c], relative=True)
    m = _ROW_ONLY.fullmatch(c)
    if m:
        if _SPLIT_NUMERAL.search(seg):
            return _Frag('split_number')
        return _Frag('row', row=_row_value(m))
    kind = _rank(seg, c) or _ko_kind(seg, c) or _bare_ordinal(c) or _en_kind(seg)
    if kind is not None:
        return kind
    m = _LOCATE_Q.fullmatch(c) or _FIND.fullmatch(c)
    if m:
        return _label(seg, m.group('q'), c)
    m = _AMOUNT.fullmatch(c)
    if m:
        if _SPLIT_NUMERAL.search(seg):
            return _Frag('split_number')
        won = bool(m.group('won'))
        # "줄만" / "금액만": 만 glued to a row or field noun is the particle "only".  A bare unit
        # ("만", "천만", "억") with no digit is only an amount with an explicit 원.
        if _PARTICLE_MAN.search(seg) or (not won and re.fullmatch(r'[십백천만억]+', m.group('amt'))):
            return _Frag('ambiguous_unit')
        amount = parse_won(m.group('amt'), has_won=won)
        if amount is None:
            return _Frag('malformed_amount')
        row = _row_value(m)
        verb = m.group('verb') or ''
        # "오만 원을" only as the direct object of an input/put verb, never alone or with 해/바꿔.
        if m.group('obj') and not (verb.startswith(_PUT_VERBS) and not m.group('to')):
            return _Frag('unsupported')
        # Bare "해 (줘)" only sets an amount after "(으)로" or 원: "이만 해" means "that's enough".
        if verb.startswith('해') and not (m.group('to') or won):
            return _Frag('unsupported')
        weak = not won and not re.search(r'[0-9]', m.group('amt'))
        anchored = row is not None or bool(m.group('field')) or bool(verb)
        return _Frag('set_amount' if anchored else 'amount', row=row, amount=amount, anchored=anchored,
                     weak=weak)
    return _Frag('unsupported')


def _split_corrections(spaced):
    segments, start = [], 0
    for m in _MARKER.finditer(spaced):
        if m.group(0) == '말고' and spaced[:m.start()].rstrip().endswith('지'):
            continue
        segments.append(spaced[start:m.start()].strip())
        start = m.end()
    segments.append(spaced[start:].strip())
    return segments


_FRAG_HOLD_REASON = {'empty': 'empty', 'ack': 'acknowledgement', 'negative_answer': 'negative_answer',
                     'deictic': 'deictic', 'negated': 'negated', 'malformed_amount': 'malformed_amount',
                     'amount': 'unanchored_amount', 'unknown_flow': 'unknown_flow', 'unsupported': 'unsupported',
                     'split_number': 'split_number', 'ambiguous_unit': 'ambiguous_unit', 'row_label': 'row_label_unsupported'}


def _from_frag(f, *, corrected, guarded):
    common = dict(corrected=corrected, submit_forbidden=guarded)
    if f.kind == 'submit':
        return LiveIntent('submit', row=f.row, **common)
    if f.kind in ('stop', 'undo'):
        return LiveIntent(f.kind, **common)
    if f.kind == 'flow':
        return LiveIntent('flow', flow_name=f.flow_name, **common)
    if f.kind == 'locate':
        return LiveIntent('locate', query=f.query, relative=f.relative, deictic=f.deictic, spoken=f.spoken,
                          role=f.role, ordinal=f.ordinal, position=f.position, role_label=f.role_label,
                          **common)
    if f.kind == 'row':
        return LiveIntent('locate', row=f.row, **common)
    if f.kind == 'set_amount':
        return LiveIntent('set_amount', row=f.row, amount=f.amount, **common)
    return _hold(_FRAG_HOLD_REASON.get(f.kind, 'unsupported'), **common)


def _merge(frags, guarded):
    if frags[-1].kind == 'empty':
        return _hold('incomplete_correction', corrected=True, submit_forbidden=guarded)
    if frags[-1].kind == 'stop':
        return LiveIntent('stop', corrected=True, submit_forbidden=guarded)
    cur = None
    for f in frags:
        if f.kind == 'empty':
            continue
        if f.kind in ('amount', 'set_amount'):
            if f.kind == 'amount' and f.weak:
                return _hold('unanchored_amount', corrected=True, submit_forbidden=guarded)
            if cur is not None and cur.kind not in ('amount', 'set_amount'):
                return _hold('unsupported_correction', corrected=True, submit_forbidden=guarded)
            row = f.row if f.row is not None else (cur.row if cur else None)
            cur = _Frag('set_amount', row=row, amount=f.amount, anchored=True)
        elif (f.kind == 'locate' and f.relative) or f.kind == 'bare_relative':
            f = _Frag('locate', query=f.query, relative=True)
            if cur is not None and cur.kind not in ('deictic', 'locate'):
                return _hold('unsupported_correction', corrected=True, submit_forbidden=guarded)
            cur = f
        elif f.kind == 'deictic' and cur is None:
            cur = f
        elif f.kind in ('negated', 'malformed_amount', 'split_number', 'ambiguous_unit'):
            return _hold(f.kind, corrected=True, submit_forbidden=guarded)
        else:
            return _hold('unsupported_correction', corrected=True, submit_forbidden=guarded)
    return _from_frag(cur, corrected=True, guarded=guarded)


# --- vertical scroll -----------------------------------------------------------
#
# Exactly these sentences, spaces aside, and nothing else in the utterance:
#   맨 위로 / 맨 아래로 + 스크롤해 줘 | 스크롤해 주세요 | 가 줘 | 가 주세요       -> top / bottom
#   위로 조금 | 조금 위로 | 아래로 조금 | 조금 아래로 + 스크롤해 줘 | 스크롤해 주세요 -> up / down
#   scroll to the top | scroll to the bottom | scroll up a little | scroll down a little
# The raw text may hold only Hangul syllables, ASCII letters, spaces and one final period.
# Any other sentence about scrolling holds; it never falls through to another kind.

_SCROLL_ENDS = ('스크롤해줘', '스크롤해주세요')
_SCROLL_KO = {
    **{f'맨위로{end}': 'top' for end in _SCROLL_ENDS + ('가줘', '가주세요')},
    **{f'맨아래로{end}': 'bottom' for end in _SCROLL_ENDS + ('가줘', '가주세요')},
    **{f'{body}{end}': 'up' for body in ('위로조금', '조금위로') for end in _SCROLL_ENDS},
    **{f'{body}{end}': 'down' for body in ('아래로조금', '조금아래로') for end in _SCROLL_ENDS},
}
_SCROLL_EN = {'scroll to the top': 'top', 'scroll to the bottom': 'bottom',
              'scroll up a little': 'up', 'scroll down a little': 'down'}
# The scroll patterns live in live_phrases: an utterance without "스크롤" or "scroll"
# can match none of them, so ordinary directives never compile them.


def _scroll(text, spaced, compact, *, quoted, question):
    """A ``scroll`` intent, a hold for any other sentence about scrolling, or None."""
    code = _SCROLL_KO.get(compact) or _SCROLL_EN.get(spaced)
    if code is not None:
        if question:
            return _hold('question')
        if quoted:
            return _hold('quoted')
        from .live_phrases import _SCROLL_RAW
        if not _SCROLL_RAW.fullmatch(unicodedata.normalize('NFKC', text).strip()):
            return _hold('unsupported')
        return LiveIntent('scroll', scroll=code)
    if '스크롤' not in compact and 'scroll' not in compact:
        return None                         # _SCROLL_WORD needs one of them ("scroll" in spaced is in compact)
    from .live_phrases import _EN_NEGATION, _SCROLL_DIRECTION, _SCROLL_UNIT, _SCROLL_UNIT_EN, _SCROLL_WORD
    if not ((_SCROLL_WORD.search(compact) or _SCROLL_WORD.search(spaced))
            and (_SCROLL_DIRECTION.search(compact) or _SCROLL_DIRECTION.search(spaced))):
        return None
    if _LOCATE_Q.fullmatch(compact) or _FIND.fullmatch(compact) or _FLOW.fullmatch(compact):
        return None                         # a name to find ("위로 스크롤 버튼 어디야") or a saved Flow
    if _NEGATION.search(compact) or _EN_NEGATION.search(spaced):
        return _hold('negated')
    if len(_split_corrections(spaced)) > 1:
        return _hold('unsupported_correction', corrected=True)
    if _SCROLL_UNIT.fullmatch(compact) or _SCROLL_UNIT_EN.fullmatch(spaced):
        return _hold('scroll_unit_required')
    return _hold('unsupported')


# --- read-only screen survey -----------------------------------------------------
#
# Exactly these sentences, spaces aside, and nothing else in the utterance:
#   (이 화면에 | 화면에 | 여기 | 여기에 | 이 창에 | 창에)(는)? (뭐가 | 뭐) (있어 | 있어요 | 있나요 | 있지)
#   what's / what is on (this | the) (screen | window) | what's / what is on screen
#     -> survey, no kind: counts of visible controls by kind
#   <kind noun>(에 | 의 | 마다)? 번호(를)? (붙여 | 보여 | 매겨 | 달아) (줘 | 주세요)
#   number (the | all the | all)? <kinds> | show (the)? numbers on/for (the | all the | all)? <kinds>
#     -> survey of one kind, its numbers being that kind's reading-order ordinals
# A survey is read-only, so a question mark is fine; quotes (other than an English
# contraction), digits and any other text hold. A number without its kind ("2번 어디야")
# holds: numbers shown earlier are never remembered, and a person says "두 번째 버튼 찾아 줘".

_SURVEY_KO = frozenset(
    f'{place}{topic}{what}{verb}'
    for place in ('이화면에', '화면에', '여기', '여기에', '이창에', '창에')
    for topic in ('', '는')
    for what in ('뭐가', '뭐')
    for verb in ('있어', '있어요', '있나요', '있지')
    if not (place == '여기' and topic))
_SURVEY_EN = frozenset(f'{what} on {where}' for what in ('whats', 'what is')
                       for where in ('this screen', 'the screen', 'screen', 'this window', 'the window'))
_MARK_KO = re.compile(rf'(?P<noun>{_KO_NOUNS})(?:에|의|마다)?번호(?:를)?(?:붙여|보여|매겨|달아)(?:줘|주세요)')
_EN_PLURAL = {**{(noun + ('es' if noun.endswith('x') else 's')): kind for noun, kind in _EN_NOUN_KIND.items()},
              **_EN_NOUN_KIND}
_EN_PLURALS = _alternation(_EN_PLURAL)
_MARK_EN = re.compile(r'(?:please )?(?:number (?:the |all the |all )?(?P<a>' + _EN_PLURALS + r')'
                      r'|show (?:the )?numbers (?:on|for) (?:the |all the |all )?(?P<b>' + _EN_PLURALS + r'))'
                      r'(?: please)?')
_CONTRACTION = re.compile(r"(?<=[A-Za-z])['’](?=[A-Za-z])")
# _SURVEY_RAW and the number-without-kind patterns live in live_phrases (see _survey).


def _survey(text, spaced, compact):
    """A ``survey`` intent, a hold for a number said without its kind, or None."""
    role = None
    if compact in _SURVEY_KO or spaced in _SURVEY_EN:
        role = ''
    else:
        m = _MARK_KO.fullmatch(compact)
        if m:
            role = _KO_NOUN_KIND[m.group('noun')]
        else:
            m = _MARK_EN.fullmatch(spaced)
            if m:
                role = _EN_PLURAL[m.group('a') or m.group('b')]
    if role is None:
        said = _SPOKEN_WHERE.fullmatch(compact) or _SPOKEN_SHOW.fullmatch(compact)
        # Each pattern needs its word ("번"; "number " or "no "), so only then is it loaded.
        ko = said is not None and '번' in said.group('body')
        en = 'number ' in spaced or 'no ' in spaced
        if ko or en:
            from .live_phrases import _NUMBER_ONLY_EN, _NUMBER_ONLY_KO
            if (ko and _NUMBER_ONLY_KO.fullmatch(said.group('body'))) or (en and _NUMBER_ONLY_EN.fullmatch(spaced)):
                return _hold('number_without_role')
        return None
    from .live_phrases import _SURVEY_RAW
    raw = _CONTRACTION.sub('', unicodedata.normalize('NFKC', text)).strip()
    if _QUOTES.search(raw):
        return _hold('quoted')
    if not _SURVEY_RAW.fullmatch(raw):
        return _hold('unsupported')
    return LiveIntent('survey', role=role)


def _r3_form(seg):
    """An explicit rank, a bare ordinal or an English button name: the R3 locate forms."""
    c = _compact(seg)
    if _rank(seg, c) is not None or _KO_BARE_ORDINAL.fullmatch(c):
        return True
    named = _en_kind(seg)
    return named is not None and named.kind == 'locate' and bool(named.query)


def _classify_final(text, flows):
    if _malformed_text(text):
        return _hold('malformed_text')
    if _split_number(text):
        return _hold('split_number')
    quoted = bool(_QUOTES.search(text))
    spaced, question = _normalize(text)
    if not spaced:
        return _hold('empty')
    compact = _compact(spaced)
    finds = _finds(spaced)
    if _CAPTION.search(_CAPTION_NAME.sub(' ', compact) if finds else compact):
        return _hold('caption_artifact')
    if _DASH.search(compact):
        if re.search(r'[0-9원만천]', compact):
            return _hold('malformed_amount')
        if not finds:
            return _hold('unsupported')
    if _FOREIGN_CURRENCY.search(compact):
        return _hold('malformed_amount')
    scroll = _scroll(text, spaced, compact, quoted=quoted, question=question)
    if scroll is not None:
        return scroll
    survey = _survey(text, spaced, compact)
    if survey is not None:
        return survey
    spaced, count = _SUBMIT_GUARD.subn(' ', spaced)
    spaced = ' '.join(spaced.split())
    guarded = count > 0
    if guarded and '제출' in _compact(spaced):
        return _hold('conflicting_submit', submit_forbidden=True)
    if guarded and not spaced:
        return _hold('negated', submit_forbidden=True)
    names = _flow_names(flows)
    segments = _split_corrections(spaced)
    if quoted and _QUOTES.search(_CONTRACTION.sub('', text)) and any(_r3_form(s) for s in segments):
        # '"2번 버튼" 찾아줘', '"두 번째 링크"', 'find the "save" button': the R3 forms never take quotes
        return _hold('quoted', submit_forbidden=guarded)
    frags = [_parse_segment(s, names, finds=finds and len(segments) == 1) for s in segments]
    if len(frags) == 1:
        if _PAGE_BUTTON.fullmatch(_compact(spaced)):
            return _hold('unsupported', submit_forbidden=guarded)
        result = _from_frag(frags[0], corrected=False, guarded=guarded)
    else:
        result = _merge(frags, guarded)
    if question and result.kind in EFFECTFUL_KINDS:
        return _hold('question', corrected=result.corrected, submit_forbidden=guarded)
    if quoted and result.kind in EFFECTFUL_KINDS:
        return _hold('quoted', corrected=result.corrected, submit_forbidden=guarded)
    if result.kind == 'locate' and result.query and not (result.relative or result.deictic) and _punctuated(text):
        return replace(result, punctuated=True)
    return result


def classify(text: str, *, final: bool = True, flows=()) -> LiveIntent:
    """Classify one Live utterance.

    ``final=False`` (partial transcript) never yields an effectful kind: it
    returns ``stop`` or a ``hold`` with reason ``'partial'`` that carries
    preview ``query``/``row``/``amount`` only.  ``flows`` is an iterable of
    saved Flow names; a ``flow`` intent is only produced for an exact
    (space/case-insensitive) match to exactly one of them.
    """
    if type(text) is not str:
        return _hold('invalid_input')
    if len(text) > MAX_TEXT_CHARS:
        return _hold('too_long')
    result = _classify_final(text, flows)
    if final is True or result.kind == 'stop':
        return result
    if result.kind in ('locate', 'set_amount'):
        amount = None if _open_partial_number(text) else result.amount
        return LiveIntent('hold', query=result.query, row=result.row, amount=amount,
                          corrected=result.corrected, reason='partial', relative=result.relative,
                          submit_forbidden=result.submit_forbidden, deictic=result.deictic,
                          spoken=result.spoken, role=result.role, ordinal=result.ordinal,
                          position=result.position, role_label=result.role_label,
                          punctuated=result.punctuated)
    return _hold('partial', row=_partial_row(text, result), corrected=result.corrected,
                 submit_forbidden=result.submit_forbidden)


def _partial_row(text, result):
    """Leading row of an uncorrected, unnegated partial utterance, for preview only."""
    if result.corrected or result.reason in ('negated', 'caption_artifact', 'invalid_input', 'too_long',
                                             'malformed_text', 'split_number', 'row_label_unsupported'):
        return None
    spaced = _normalize(text)[0]
    if len(_split_corrections(spaced)) != 1 or _NEGATION.search(_compact(spaced)) or \
            _SPLIT_NUMERAL.search(spaced):
        return None
    m = _ROW_PREFIX.match(_compact(spaced))
    return _row_value(m) if m else None
