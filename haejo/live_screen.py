"""Pure Haejo Live target selection over the helper's bounded AX ``live`` snapshot.

No driver I/O happens here. The caller passes the inner ``live`` dict from one
fresh observation and a classified intent; ``resolve`` answers with at most one
candidate plus a static snake_case reason. Anything uncertain is refused rather
than guessed: malformed or tampered snapshots, duplicates, ties in geometry,
unverifiable anchors, disabled or unbound fields.

Pointer: the helper may add ``"pointer": [x, y]`` (global Quartz points) when
the cursor is inside the scoped window; callers may also pass ``pointer=``.
It only ever feeds read-only resolution ("이거", "여기", "옆에 거", partial
preview), never a write. A pointer that is non-finite or outside the window is
withheld (treated as absent); two pointers that disagree, or a pointer and AX
focus naming different elements, are refused rather than reconciled.

Incomplete snapshots (``complete=False``) are a *visible excerpt* of a large or
truncated window. They allow only exact named locate of a unique, visible
element within that excerpt; never rows, relative or deictic targets, and never
a write. Uniqueness there means unique among what was observed, not the window.
"""

from __future__ import annotations

import functools
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Final, Protocol

__all__ = ['Candidate', 'IntentLike', 'resolve', 'select', 'MAX_AMOUNT',
           'is_amount_label', 'is_submit_label', 'same_label']

MAX_ITEMS: Final = 4000
# Matches ``live_runtime.live_snapshot`` bounds so both sides accept the same snapshots.
MAX_LABEL: Final = 1024
MAX_IDENTIFIER: Final = 1024
MAX_INDEX: Final = 1_000_000
MAX_ROLE: Final = 64
MAX_COORD: Final = 1_000_000.0
MAX_AMOUNT: Final = 999_999_999_999
# Same-row overlap: two rows conflict when their vertical extents overlap by
# more than this share of the smaller height.
ROW_OVERLAP: Final = 0.25
FRAME_TOLERANCE: Final = 0.5
NEIGHBOR_TIE: Final = 1.0

_HEX32 = re.compile(r'[0-9a-f]{32}')
_HEX64 = re.compile(r'[0-9a-f]{64}')
_DIGITS = re.compile(r'[0-9]{1,12}')
_ROLE = re.compile(r'AX[A-Za-z]{1,62}')
_FIXTURE_AMOUNT = re.compile(r'haejo-live-([a-z0-9]{1,32})-amount')
_FIXTURE_SUBMIT = re.compile(r'haejo-live-([a-z0-9]{1,32})-submit')
_FIXTURE_ANY = re.compile(r'haejo-live-.*')
_ITEM_KEYS: Final = frozenset({'index', 'role', 'label', 'identifier', 'frame', 'focused',
                               'enabled', 'binding', 'value'})
_LIVE_KEYS: Final = frozenset({'epoch', 'pid', 'window_id', 'window_frame', 'complete', 'items'})
_LIVE_OPTIONAL: Final = frozenset({'pointer'})

_HERE: Final = frozenset({'이거', '이것', '이거요', '여기', '여기요', '이 버튼', '이버튼',
                          'this', 'this one', 'here', 'this button'})
_RIGHT: Final = frozenset({'옆', '옆에', '옆에 거', '옆에거', '옆 거', '옆엣거', '옆에 것', '옆의 것',
                           '오른쪽', '오른쪽 거', '오른쪽거', '오른쪽 것', '오른쪽에 거', '오른쪽 버튼',
                           'next', 'next one', 'the next one', 'right', 'right one',
                           'the right one', 'one on the right', 'the one on the right'})
_LEFT: Final = frozenset({'왼쪽', '왼쪽 거', '왼쪽거', '왼쪽 것', '왼쪽에 거', '왼쪽 버튼',
                          'previous', 'previous one', 'the previous one', 'left', 'left one',
                          'the left one', 'one on the left', 'the one on the left'})
# Korean spoken names to the English AX labels many macOS apps expose. A match
# is still exact on the label; aliases only widen the accepted names, and two
# different elements matching different aliases are refused as ambiguous.
_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    '굵게': ('bold',), '볼드': ('bold',), '기울임': ('italic',), '기울임꼴': ('italic',),
    '이탤릭': ('italic',), '밑줄': ('underline',), '취소선': ('strikethrough',),
    '저장': ('save',), '취소': ('cancel',), '확인': ('ok',), '닫기': ('close',),
    '제출': ('submit',), '삭제': ('delete',), '추가': ('add',), '검색': ('search',),
    # Common toolbar names an English app labels: each one exact, so a screen that has two
    # of a set ("Refresh" and "새로 고침") is refused as ambiguous, never ranked.
    '공유': ('share',), '글꼴': ('font',), '폰트': ('font',),
    '글자 크기': ('font size', 'size'), '글자크기': ('font size', 'size'),
    '글꼴 크기': ('font size', 'size'), '글꼴크기': ('font size', 'size'),
    '새로고침': ('새로 고침', 'refresh', 'reload'), '새로 고침': ('새로고침', 'refresh', 'reload'),
}
_NAME_SUFFIXES: Final = (' 버튼', '버튼', ' button')
# Read-only Korean field words: "식비 칸" / "식비 입력란" may name the amount
# text field labeled exactly "식비 금액". Never used for writes.
_FIELD_ALIAS = re.compile(r'(?P<stem>\S(?:.*?\S)?)\s*(?:칸|입력란|입력칸)')
_FIELD_ALIAS_STOP: Final = frozenset({'이', '그', '저', '이거', '그거', '저거', '여기', '거기', '저기',
                                      '금액', '옆', '오른쪽', '왼쪽', '위', '아래', '다음', '이전'})
# ``live_intent`` reports relative targets as codes with ``relative=True``.
# "옆" (adjacent) and "다음" (next) read as the following element to the right.
_RELATIVE_CODES: Final[dict[str, str]] = {
    'adjacent': 'right', 'right': 'right', 'next': 'right',
    'left': 'left', 'previous': 'left', 'up': 'up', 'down': 'down',
}


Frame = tuple[float, float, float, float]


class IntentLike(Protocol):
    """Structural view of ``live_intent.LiveIntent``; no import dependency."""

    @property
    def kind(self) -> str: ...
    @property
    def query(self) -> str: ...
    @property
    def row(self) -> int | None: ...
    @property
    def amount(self) -> int | None: ...
    @property
    def corrected(self) -> bool: ...


@dataclass(frozen=True)
class Candidate:
    index: int
    role: str
    identifier: str
    label: str = field(repr=False)
    frame: Frame
    binding: str
    value: str = field(repr=False)
    row: int | None
    amount: int | None
    enabled: bool


@dataclass(frozen=True)
class _Item:
    index: int
    role: str
    label: str
    identifier: str
    frame: Frame
    focused: bool
    enabled: bool
    binding: str
    value: str


Point = tuple[float, float]


@dataclass(frozen=True)
class _Snapshot:
    window: Frame
    complete: bool
    items: tuple[_Item, ...]
    pointer: Point | None = None


class _Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def select(snapshot: dict[str, object], intent: IntentLike, *, anchor: Candidate | None = None,
           pointer: tuple[float, float] | None = None) -> Candidate | None:
    """Return the single unequivocal target for ``intent``, or ``None``."""
    return resolve(snapshot, intent, anchor=anchor, pointer=pointer)[0]


def resolve(snapshot: dict[str, object], intent: IntentLike, *, anchor: Candidate | None = None,
            pointer: tuple[float, float] | None = None) -> tuple[Candidate | None, str]:
    """Like ``select`` but also returns a static snake_case reason code."""
    try:
        snap = _parse(snapshot)
        snap = _with_pointer(snap, pointer)
        kind = _intent_str(intent, 'kind')
        if kind == 'locate':
            return _preview(snap, intent, anchor), 'located'
        if kind == 'hold':
            return _preview(snap, intent, anchor), 'preview'
        if kind in ('set_amount', 'submit') and (
                getattr(intent, 'role', '') != '' or getattr(intent, 'ordinal', None) is not None
                or getattr(intent, 'position', '') != '' or getattr(intent, 'role_label', '') != ''):
            raise _Refused('unsupported_intent')     # a control kind never picks a write target
        if kind == 'set_amount':
            return _set_amount(snap, intent, anchor), 'set_amount'
        if kind == 'submit':
            return _submit(snap, intent, anchor), 'submit'
        raise _Refused('unsupported_intent')
    except _Refused as refused:
        return None, refused.reason


# -- parsing -----------------------------------------------------------------

def _number(value: object) -> float:
    if type(value) not in (int, float):
        raise _Refused('malformed_snapshot')
    number = float(value)  # type: ignore[arg-type]
    if not math.isfinite(number) or abs(number) > MAX_COORD:
        raise _Refused('malformed_snapshot')
    return number


def _frame(value: object) -> Frame:
    if type(value) not in (list, tuple) or len(value) != 4:  # type: ignore[arg-type]
        raise _Refused('malformed_snapshot')
    x, y, w, h = (_number(part) for part in value)  # type: ignore[union-attr]
    if w < 0 or h < 0:
        raise _Refused('malformed_snapshot')
    return (x, y, w, h)


def _positive_int(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise _Refused('malformed_snapshot')
    return value


def _bounded_str(value: object, limit: int) -> str:
    if type(value) is not str or len(value) > limit:
        raise _Refused('malformed_snapshot')
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value):
        raise _Refused('malformed_snapshot')
    return value


def _point(value: object, window: Frame) -> Point | None:
    """A usable pointer, or ``None`` when it is non-finite or outside the window.

    Wrong shapes or types raise; the caller picks the reason code.
    """
    if type(value) not in (list, tuple) or len(value) != 2:  # type: ignore[arg-type]
        raise _Refused('pointer_invalid')
    if any(type(part) not in (int, float) for part in value):  # type: ignore[union-attr]
        raise _Refused('pointer_invalid')
    x, y = float(value[0]), float(value[1])  # type: ignore[index]
    if not (math.isfinite(x) and math.isfinite(y)) or not _contains(window, x, y):
        return None
    return (x, y)


def _with_pointer(snap: _Snapshot, explicit: object) -> _Snapshot:
    """Merge the caller's pointer with the helper's; disagreement is refused."""
    if explicit is None:
        return snap
    mine = _point(explicit, snap.window)
    if mine is None:
        return snap
    if snap.pointer is not None and (abs(mine[0] - snap.pointer[0]) > FRAME_TOLERANCE
                                     or abs(mine[1] - snap.pointer[1]) > FRAME_TOLERANCE):
        raise _Refused('pointer_conflict')
    return _Snapshot(snap.window, snap.complete, snap.items, mine)


def _parse(raw: object) -> _Snapshot:
    if type(raw) is not dict or not _LIVE_KEYS <= set(raw) <= _LIVE_KEYS | _LIVE_OPTIONAL:
        raise _Refused('malformed_snapshot')
    epoch = raw['epoch']
    if type(epoch) is not str or not _HEX32.fullmatch(epoch):
        raise _Refused('malformed_snapshot')
    _positive_int(raw['pid'])
    _positive_int(raw['window_id'])
    window = _frame(raw['window_frame'])
    if window[2] <= 0 or window[3] <= 0:
        raise _Refused('malformed_snapshot')
    complete = raw['complete']
    items = raw['items']
    if type(complete) is not bool or type(items) is not list or len(items) > MAX_ITEMS:
        raise _Refused('malformed_snapshot')
    parsed: list[_Item] = []
    seen: set[int] = set()
    for entry in items:
        item = _parse_item(entry)
        if item.index in seen:
            raise _Refused('malformed_snapshot')
        seen.add(item.index)
        parsed.append(item)
    pointer: Point | None = None
    if 'pointer' in raw:
        try:
            pointer = _point(raw['pointer'], window)
        except _Refused:
            raise _Refused('malformed_snapshot') from None
    return _Snapshot(window, complete, tuple(parsed), pointer)


def _parse_item(entry: object) -> _Item:
    if type(entry) is not dict or set(entry) != _ITEM_KEYS:
        raise _Refused('malformed_snapshot')
    index = entry['index']
    if type(index) is not int or not 0 <= index < MAX_INDEX:
        raise _Refused('malformed_snapshot')
    role = _bounded_str(entry['role'], MAX_ROLE)
    if not _ROLE.fullmatch(role):
        raise _Refused('malformed_snapshot')
    label = _bounded_str(entry['label'], MAX_LABEL)
    identifier = _bounded_str(entry['identifier'], MAX_IDENTIFIER)
    frame = _frame(entry['frame'])
    focused, enabled = entry['focused'], entry['enabled']
    if type(focused) is not bool or type(enabled) is not bool:
        raise _Refused('malformed_snapshot')
    binding = entry['binding']
    if type(binding) is not str or (binding and not _HEX64.fullmatch(binding)):
        raise _Refused('malformed_snapshot')
    value = entry['value']
    if type(value) is not str or (value and not _DIGITS.fullmatch(value)):
        raise _Refused('malformed_snapshot')
    item = _Item(index, role, label, identifier, frame, focused, enabled, binding, value)
    # The helper only reports a value on amount fields; anything else is tampered.
    if value and not _amount_labeled(item):
        raise _Refused('malformed_snapshot')
    return item


def _intent_str(intent: IntentLike, name: str) -> str:
    value = getattr(intent, name, None)
    if type(value) is not str:
        raise _Refused('unsupported_intent')
    return value


def _intent_int(intent: IntentLike, name: str) -> int | None:
    value = getattr(intent, name, None)
    if value is None:
        return None
    if type(value) is not int:
        raise _Refused('unsupported_intent')
    return value


# -- geometry and identity ---------------------------------------------------

def _center(frame: Frame) -> tuple[float, float]:
    return frame[0] + frame[2] / 2, frame[1] + frame[3] / 2


def _contains(frame: Frame, x: float, y: float) -> bool:
    return frame[0] <= x <= frame[0] + frame[2] and frame[1] <= y <= frame[1] + frame[3]


# The overlay's smallest ring (LiveOverlay ``minimumSide``, the helper's
# ``HaejoLiveBinding.minimumSide``): a thinner element is not one a person sees.
MIN_TARGET_SIDE: Final = 4.0


def _visible(item: _Item, window: Frame) -> bool:
    x, y, w, h = item.frame
    if not (w >= MIN_TARGET_SIDE and h >= MIN_TARGET_SIDE):
        return False
    return (x >= window[0] - FRAME_TOLERANCE and y >= window[1] - FRAME_TOLERANCE
            and x + w <= window[0] + window[2] + FRAME_TOLERANCE
            and y + h <= window[1] + window[3] + FRAME_TOLERANCE)


def _vertical_overlap(a: Frame, b: Frame) -> float:
    return max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def _same_row(a: Frame, b: Frame) -> bool:
    smaller = min(a[3], b[3])
    if smaller <= 0:
        return abs(a[1] - b[1]) < NEIGHBOR_TIE
    return _vertical_overlap(a, b) > smaller * ROW_OVERLAP


def _normalize(text: str) -> str:
    """Compatibility-folded, case-folded text without invisible format characters.

    Look-alike decoys ("Ｂｏｌｄ", "Bold\u200b") fold onto the same name, so they
    collide with the real label and are refused as ambiguous instead of hidden.
    """
    folded = unicodedata.normalize('NFKC', text)
    visible = ''.join(ch for ch in folded if unicodedata.category(ch) != 'Cf')
    return ' '.join(visible.split()).casefold()


# -- label rules shared with the helper ----------------------------------------
#
# ``HaejoLive.isAmountLabel`` / ``isSubmitLabel`` (helper/LiveDirective.swift)
# decide which fields and buttons the helper binds; rows and writes here must
# see the same fields. Swift compares canonically (NFC and NFD "금액" are
# equal) and never by compatibility: fullwidth "AMOUNT", "金額" and "금 액"
# are not amount labels there, so they are not here either.
#
# Swift's answer at a cluster edge depends on how the string is stored
# (measured): a native string matches whole grapheme clusters only, one bridged
# from NSString (as AX labels may be) also matches next to a Hangul jamo, ZWJ,
# spacing mark or prepended format character. An amount label here is one that
# either form accepts. Counting an extra field only adds an unbound row, which
# is refused; missing one would renumber every row below it onto the wrong field.

_ASCII_LOWER: Final = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')
# Characters that extend the cluster before them in both forms (measured):
# combining marks (Mn, Me), ZWNJ, halfwidth sound marks, emoji modifiers.
_EXTEND_BOTH: Final = ((0x200C, 0x200C), (0xFF9E, 0xFF9F), (0x1F3FB, 0x1F3FF))
# ``CharacterSet.whitespaces`` as both forms trim it (measured): space
# separators, tab and U+200B; not line breaks or other format characters.
_SWIFT_EXTRA_WHITESPACE: Final = frozenset(('\t', '\u200b'))


def _extends(ch: str) -> bool:
    code = ord(ch)
    return (unicodedata.category(ch) in ('Mn', 'Me')
            or any(low <= code <= high for low, high in _EXTEND_BOTH))


def _contains_word(text: str, word: str) -> bool:
    """``word`` occurs in ``text`` with no mark joined onto its last letter."""
    start = text.find(word)
    while start >= 0:
        end = start + len(word)
        if end == len(text) or not _extends(text[end]):
            return True
        start = text.find(word, start + 1)
    return False


def is_amount_label(label: str) -> bool:
    """The helper's amount label rule: "금액" canonically, or ASCII "amount" in any case."""
    text = unicodedata.normalize('NFC', label)
    return _contains_word(text, '금액') or _contains_word(text.translate(_ASCII_LOWER), 'amount')


def _swift_trim(text: str) -> str:
    def blank(ch: str) -> bool:
        return ch in _SWIFT_EXTRA_WHITESPACE or unicodedata.category(ch) == 'Zs'
    start, end = 0, len(text)
    while start < end and blank(text[start]):
        start += 1
    while end > start and blank(text[end - 1]):
        end -= 1
    return text[start:end]


def is_submit_label(label: str) -> bool:
    """The helper's submit label rule: exactly "제출" (canonically) or "Submit" in any case."""
    text = unicodedata.normalize('NFC', _swift_trim(label))
    return text == '제출' or text.casefold() == 'submit'


def _canonical_name(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).split()).casefold()


def same_label(label: str, query: str) -> bool:
    """``label`` is exactly the spoken name: canonical (NFC), case-folded, spaces collapsed.

    Unlike ``_normalize`` this never folds look-alikes onto each other.
    """
    return bool(query) and _canonical_name(label) == _canonical_name(query)


def _amount_labeled(item: _Item) -> bool:
    return item.role == 'AXTextField' and is_amount_label(item.label)


# -- look-alike veto ---------------------------------------------------------
#
# A field a person may read as one more amount row while the rule above
# excludes it would let every row below it renumber onto its neighbour. Such a
# field never becomes a row, a match or a write target; it only makes row
# numbering refuse. The skeleton is deliberately coarse because it can only
# refuse: compatibility forms, case, marks, controls, invisible format
# characters, separators, punctuation and Hangul fillers are dropped, and
# Hangul jamo become their plain letters ("금 액", fullwidth "AMOUNT",
# "ㄱㅡㅁㅇㅐㄱ", "금<ZWJ>액" all keep "금액" or "amount").

_JAMO_POSITIONS: Final = ('HANGUL CHOSEONG ', 'HANGUL JUNGSEONG ', 'HANGUL JONGSEONG ')


@functools.lru_cache(maxsize=4096)
def _skeleton(text: str) -> str:
    letters = []
    for ch in unicodedata.normalize('NFKD', unicodedata.normalize('NFKD', text).casefold()):
        if unicodedata.category(ch)[0] in 'MCZP':
            continue
        name = unicodedata.name(ch, '')
        if name.startswith('HANGUL ') and name.endswith('FILLER'):
            continue
        for position in _JAMO_POSITIONS:
            if name.startswith(position):
                try:
                    ch = unicodedata.lookup('HANGUL LETTER ' + name[len(position):])
                except KeyError:
                    pass
                break
        letters.append(ch)
    return ''.join(letters)


_AMOUNT_SKELETONS: Final = (_skeleton('금액'), _skeleton('amount'))


def _amount_lookalike(item: _Item) -> bool:
    """Plausibly an amount field to a person, but not one by the label rule."""
    if _amount_labeled(item):
        return False
    if _FIXTURE_AMOUNT.fullmatch(item.identifier):
        return True     # the expense fixture's amount field under any other label, empty included
    if item.role != 'AXTextField':
        return False
    skeleton = _skeleton(item.label)
    return any(word in skeleton for word in _AMOUNT_SKELETONS)


def _refuse_lookalikes(snap: _Snapshot) -> None:
    if any(_amount_lookalike(item) for item in snap.items):
        raise _Refused('rows_ambiguous')


def _stable_identifier(identifier: str) -> bool:
    # AppKit's auto-generated identifiers ("_NS:123") change between launches.
    return bool(identifier) and identifier == identifier.strip() and not identifier.startswith('_NS:')


def _unique_identifier(snap: _Snapshot, item: _Item) -> bool:
    return sum(1 for other in snap.items if other.identifier == item.identifier) == 1


def _check_writable(snap: _Snapshot, item: _Item) -> None:
    if not _amount_labeled(item):
        raise _Refused('not_amount_field')
    if not item.enabled:
        raise _Refused('disabled')
    if not item.binding:
        raise _Refused('unbound')
    if not _stable_identifier(item.identifier) or not _unique_identifier(snap, item):
        raise _Refused('identifier_ambiguous')
    if not _visible(item, snap.window):
        raise _Refused('not_visible')


def _candidate(item: _Item, *, row: int | None, amount: int | None) -> Candidate:
    return Candidate(index=item.index, role=item.role, identifier=item.identifier, label=item.label,
                     frame=item.frame, binding=item.binding, value=item.value, row=row,
                     amount=amount, enabled=item.enabled)


def _current(item: _Item) -> int | None:
    return int(item.value) if item.value else None


def _verify_anchor(snap: _Snapshot, anchor: Candidate | None) -> _Item | None:
    """Find the anchor in this snapshot by identity, never by index alone."""
    if anchor is None:
        return None
    if type(anchor) is not Candidate:
        raise _Refused('anchor_unverified')
    try:
        anchor_frame = _frame(anchor.frame)
    except _Refused:
        raise _Refused('anchor_unverified') from None
    if not anchor.identifier and not anchor.label and not anchor.binding:
        raise _Refused('anchor_unverified')
    matches = [item for item in snap.items
               if item.role == anchor.role and item.identifier == anchor.identifier
               and item.label == anchor.label and item.binding == anchor.binding
               and item.value == anchor.value
               and all(abs(a - b) <= FRAME_TOLERANCE for a, b in zip(item.frame, anchor_frame))]
    if len(matches) != 1:
        raise _Refused('anchor_unverified')
    return matches[0]


# -- rows --------------------------------------------------------------------

def _rows(snap: _Snapshot) -> list[_Item]:
    """Amount fields ordered top to bottom; refuse if the order is not unequivocal.

    Every amount-labeled text field counts, eligible or not, so a disabled or
    unbound row never silently shifts the numbering of the rows below it. A
    look-alike amount field anywhere in the window refuses the numbering too.
    """
    _refuse_lookalikes(snap)
    fields = [item for item in snap.items if _amount_labeled(item)]
    if any(not _visible(item, snap.window) for item in fields):
        raise _Refused('rows_ambiguous')
    fields.sort(key=lambda item: item.frame[1])
    for upper, lower in zip(fields, fields[1:]):
        if _same_row(upper.frame, lower.frame) or lower.frame[1] - upper.frame[1] < NEIGHBOR_TIE:
            raise _Refused('rows_ambiguous')
    return fields


def _row_of(snap: _Snapshot, item: _Item) -> int | None:
    try:
        rows = _rows(snap)
    except _Refused:
        return None
    for number, candidate in enumerate(rows, start=1):
        if candidate is item:
            return number
    return None


def _pick_row(snap: _Snapshot, row: int) -> tuple[_Item, int]:
    if row <= 0:
        raise _Refused('row_out_of_range')
    rows = _rows(snap)
    if row > len(rows):
        raise _Refused('row_out_of_range')
    return rows[row - 1], row


# -- intents -----------------------------------------------------------------

def _require_complete(snap: _Snapshot) -> None:
    if not snap.complete:
        raise _Refused('incomplete_snapshot')


def _name_matches(snap: _Snapshot, items: tuple[_Item, ...] | list[_Item], names: set[str],
                  punctuated: bool) -> list[_Item]:
    """``items`` carrying one of ``names``, for a read-only locate; never a write.

    ``live_intent`` drops the punctuation of a spoken name, so a label also matches by
    its own spoken form ("저장…" for "저장"). An exact label wins, unless the person wrote
    punctuation: then both are returned and the caller refuses the tie. A label that only
    matches without its punctuation needs a complete read.
    """
    exact = [item for item in items if item.label and _normalize(item.label) in names]
    if exact and not punctuated:
        return exact
    from .live_intent import spoken_form        # loaded by then; not at start-up
    loose = [item for item in items if item.label and item not in exact
             and spoken_form(_normalize(item.label)) in names]
    if loose and not exact:
        _require_complete(snap)
    return exact + loose


def _named_matches(snap: _Snapshot, query: str, punctuated: bool) -> list[_Item]:
    names = {query}
    for suffix in _NAME_SUFFIXES:
        if query.endswith(suffix) and len(query) > len(suffix):
            names.add(query[:-len(suffix)].strip())
    for name in list(names):
        names.update(_ALIASES.get(name, ()))
    return _name_matches(snap, snap.items, names, punctuated)


def _field_alias_matches(snap: _Snapshot, query: str, punctuated: bool) -> list[_Item] | None:
    """Amount text fields "<stem> 금액" for a "<stem> 칸/입력란" query; None if not that form."""
    match = _FIELD_ALIAS.fullmatch(query)
    if match is None or match.group('stem') in _FIELD_ALIAS_STOP:
        return None
    stem = match.group('stem')
    names = {f'{stem} 금액', f'{stem}금액'}
    if is_amount_label(stem):
        names.add(stem)             # "식비 금액 칸": the stem already is the whole field name
    return _name_matches(snap, [item for item in snap.items if _amount_labeled(item)], names, punctuated)


def _field_kind_matches(snap: _Snapshot, query: str, punctuated: bool) -> list[_Item]:
    """Text fields named exactly "<stem>" for "<stem> 칸" ("이메일 칸"), on a complete read only.

    Asked only when neither the name as said nor the amount alias names anything. An amount
    name keeps the amount rules alone, and a partial read adds nothing.
    """
    match = _FIELD_ALIAS.fullmatch(query)
    if not snap.complete or match is None or match.group('stem') in _FIELD_ALIAS_STOP:
        return []
    stem = match.group('stem')
    if is_amount_label(stem):
        return []
    return _name_matches(snap, [item for item in snap.items if _kind_member(item, 'text')], {stem}, punctuated)


def _refuse_private(items) -> None:
    """Refuse when a credential field is among the possible picks.

    A name, a step or a pointer whose possible picks include a credential field is
    refused as private before any tie is told: "ambiguous" would say how many such
    fields there are. The private member is never dropped to let another one win.
    """
    if any(_private(item) for item in items):
        raise _Refused('private_field')


def _refuse_tie(items) -> None:
    """Two or more possible picks: private if any is a credential field, else ambiguous."""
    _refuse_private(items)
    raise _Refused('ambiguous')


def _said_matches(snap: _Snapshot, spoken: str, query: str, punctuated: bool) -> list[_Item] | None:
    """Elements named exactly as said ("추가", "저장하기"); None to go on with ``query``.

    ``query`` is the shortened name ("추", "저장"). It is only tried when the
    whole window was read and no label begins with the name as said, so a
    longer label the person may have meant is never passed over for a shorter one.
    """
    if not spoken or spoken == query:
        return None
    said = _named_matches(snap, spoken, punctuated)
    if said:
        return said
    _require_complete(snap)
    longer = [item for item in snap.items if item.label and _normalize(item.label).startswith(spoken)]
    if longer:
        shortened = _named_matches(snap, query, punctuated) or _field_alias_matches(snap, query, punctuated)
        if shortened:
            _refuse_tie(longer + shortened)
        raise _Refused('not_found')
    return None


def _locate(snap: _Snapshot, query_text: str, anchor: Candidate | None, *,
            relative: bool = False, spoken_text: str = '', deictic: bool = False,
            punctuated: bool = False) -> Candidate:
    query = _normalize(query_text)
    if not query:
        raise _Refused('no_query')
    spoken = _normalize(spoken_text)
    words = query in _HERE or query in _RIGHT or query in _LEFT
    # "Next 어디야" names a control, on screen or not; never "the one after focus".
    # Korean pointer words keep their meaning; a bare English word does too
    # unless a control really carries that label.
    if words and not relative and not deictic and (
            (spoken and query.isascii())
            or any(item.label and _normalize(item.label) == query for item in snap.items)):
        words = False
    if relative or words:
        _require_complete(snap)
    if relative:
        direction = _RELATIVE_CODES.get(query)
        if direction is None:
            raise _Refused('unsupported_intent')
        target = _neighbor(snap, anchor, direction=direction)
    elif words and query in _HERE:
        target = _deictic(snap, labelled=True)
    elif words and query in _RIGHT:
        target = _neighbor(snap, anchor, direction='right')
    elif words and query in _LEFT:
        target = _neighbor(snap, anchor, direction='left')
    else:
        # Uniqueness counts every observed element, visible or not, so an
        # off-screen or look-alike duplicate makes the name ambiguous.
        said = _said_matches(snap, spoken, query, punctuated)
        matches = said if said is not None else _named_matches(snap, query, punctuated)
        aliased = None if said is not None else _field_alias_matches(snap, query, punctuated)
        if aliased:
            # Literal and field-alias readings naming different elements: hold.
            if matches and {id(item) for item in matches} != {id(item) for item in aliased}:
                _refuse_tie(matches + aliased)
            if not matches:
                # The alias is only trusted when every element was observed.
                _require_complete(snap)
                matches = aliased
        if not matches and said is None and aliased is not None:
            matches = _field_kind_matches(snap, query, punctuated)      # "이메일 칸": the text field "이메일"
        if not matches:
            raise _Refused('not_found')
        if len(matches) > 1:
            _refuse_tie(matches)
        target = matches[0]
        if not _visible(target, snap.window):
            raise _Refused('not_visible')
    if _private(target):
        # A credential field ("인증번호", "Password") is never pointed at, by name, by
        # "이거" or by a step from another element: the same rule as a kind's pick.
        raise _Refused('private_field')
    if not snap.complete:           # only a plain name is located on a partial read
        return _candidate(target, row=None, amount=None)
    return _candidate(target, row=_row_of(snap, target), amount=_current(target))


def _under_pointer(snap: _Snapshot) -> _Item | None:
    """The innermost named visible element under the pointer, if any."""
    if snap.pointer is None:
        return None
    px, py = snap.pointer
    under = [item for item in snap.items
             if item.label and _visible(item, snap.window) and _contains(item.frame, px, py)]
    if not under:
        return None
    smallest = min(item.frame[2] * item.frame[3] for item in under)
    innermost = [item for item in under if item.frame[2] * item.frame[3] == smallest]
    if len(innermost) != 1:
        _refuse_tie(innermost)
    return innermost[0]


def _focused(snap: _Snapshot, *, labelled: bool) -> _Item | None:
    focused = [item for item in snap.items if item.focused]
    if len(focused) > 1:
        _refuse_tie(focused)
    if not focused or not _visible(focused[0], snap.window):
        return None
    if labelled and not focused[0].label:
        return None
    return focused[0]


def _deictic(snap: _Snapshot, *, labelled: bool) -> _Item:
    """What "this/here" means: pointer and focus must agree when both exist."""
    pointed = _under_pointer(snap)
    focused = _focused(snap, labelled=labelled)
    if pointed is not None and focused is not None and pointed is not focused:
        raise _Refused('pointer_focus_conflict')
    target = pointed or focused
    if target is None:
        raise _Refused('not_found' if snap.pointer is not None else 'no_reference')
    return target


def _reference(snap: _Snapshot, anchor: Candidate | None) -> _Item:
    verified = _verify_anchor(snap, anchor)
    if verified is not None:
        return verified
    return _deictic(snap, labelled=False)


def _same_column(a: Frame, b: Frame) -> bool:
    overlap = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    return overlap > min(a[2], b[2]) * ROW_OVERLAP


def _gap(base: Frame, other: Frame, direction: str) -> float | None:
    """Distance from ``base`` to ``other`` in ``direction``; ``None`` if not that way."""
    bx, by, bw, bh = base
    ox, oy, ow, oh = other
    if direction in ('right', 'left'):
        if not _same_row(base, other):
            return None
        return ox - (bx + bw) if direction == 'right' else bx - (ox + ow)
    if not _same_column(base, other):
        return None
    return oy - (by + bh) if direction == 'down' else by - (oy + oh)


def _neighbor(snap: _Snapshot, anchor: Candidate | None, *, direction: str) -> _Item:
    base = _reference(snap, anchor)
    if base.frame[2] <= 0 or base.frame[3] <= 0:
        raise _Refused('no_reference')
    options: list[tuple[float, _Item]] = []
    unnamed: list[tuple[float, _Item]] = []
    for item in snap.items:
        if item is base or not _visible(item, snap.window):
            continue
        # Containers enclosing the base are not its neighbours.
        if _encloses(item.frame, base.frame):
            continue
        gap = _gap(base.frame, item.frame, direction)
        if gap is None or gap < -FRAME_TOLERANCE:
            continue
        (options if item.label else unnamed).append((gap, item))
    if not options:
        raise _Refused('not_found')
    options.sort(key=lambda pair: pair[0])
    if len(options) > 1 and options[1][0] - options[0][0] < NEIGHBOR_TIE:
        # Every element as near as the nearest could be the one meant.
        _refuse_tie([item for gap, item in options if gap - options[0][0] < NEIGHBOR_TIE])
    nearest, target = options[0]
    # An unnamed control in between is the neighbour a person sees: stop, as a kind's
    # ordinal does, unless it is part of the named one (around it or inside it).
    if any(gap - nearest < NEIGHBOR_TIE and not _encloses(item.frame, target.frame)
           and not _encloses(target.frame, item.frame) for gap, item in unnamed):
        raise _Refused('unlabeled')
    return target


def _encloses(outer: Frame, inner: Frame) -> bool:
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[0] + outer[2] >= inner[0] + inner[2]
            and outer[1] + outer[3] >= inner[1] + inner[3])


# -- control kinds (read-only) -------------------------------------------------
#
# "두 번째 링크", "검색창", "맨 오른쪽 버튼", "find the last checkbox": a kind of control
# picked by its place on screen. Only a complete snapshot is ordered, and only what a
# person can see is counted: elements thinner than the overlay ring are left out, any
# other one outside the window, two that overlap, or two whose line or column cannot be
# told apart refuse the whole order. The pick must be visible, enabled, labeled and not
# a credential field. Nothing here is ever a write target.

_KIND_ROLES: Final[dict[str, frozenset[str]]] = {
    'button': frozenset({'AXButton', 'AXMenuButton'}),
    'link': frozenset({'AXLink'}),
    'search': frozenset({'AXSearchField'}),      # plus text fields labeled as search, see _kind_member
    'text': frozenset({'AXTextField', 'AXTextArea', 'AXSearchField', 'AXSecureTextField'}),
    'checkbox': frozenset({'AXCheckBox'}),
    'radio': frozenset({'AXRadioButton'}),
    'popup': frozenset({'AXPopUpButton', 'AXComboBox'}),
}
_KIND_POSITIONS: Final = frozenset({'last', 'leftmost', 'rightmost', 'top', 'bottom', 'focused'})
MAX_ORDINAL: Final = 99
# Matches the helper's ``HaejoLive.maxItems``: more of one kind is not ordered.
MAX_KIND_ITEMS: Final = 200
# Lines whose vertical extents overlap by at most this share of the smaller height are
# apart (text lines often touch); between this and ``ROW_OVERLAP`` the line is unclear.
LINE_APART: Final = 0.125
_SEARCH_WORD = re.compile(r'(?<![a-z])search(?![a-z])|검색')
_TEXT_ROLES: Final = frozenset({'AXTextField', 'AXTextArea', 'AXSearchField', 'AXComboBox',
                                'AXSecureTextField'})
_PRIVATE_WORDS: Final = tuple(_skeleton(word) for word in (
    'password', 'passwd', 'passcode', '비밀번호', '패스워드', '암호', '인증번호', '보안코드',
    '카드번호', 'cardnumber', '주민등록번호', '주민번호',
    # the English and short forms of 인증번호/보안코드 above, and one-time codes
    '인증코드', 'verificationcode', 'securitycode', 'onetimecode', 'onetimepassword', 'onetimepasscode',
    '일회용코드'))      # "일회용 비밀번호", "일회용 인증번호" already hold a word above
# "비번" is short for 비밀번호; "장비번호" (an equipment number) only contains it.
_PRIVATE_SHORT = re.compile(r'(?<![a-z])(?:pin|otp|cvc|cvv|ssn)(?![a-z])|비번(?!호)')


def _kind_member(item: _Item, kind: str) -> bool:
    if item.role in _KIND_ROLES[kind]:
        return True
    # A plain text field is a search field only when its own label says so.
    return (kind == 'search' and item.role == 'AXTextField' and not _amount_labeled(item)
            and bool(_SEARCH_WORD.search(_normalize(item.label))))


def _private(item: _Item) -> bool:
    if item.role not in _TEXT_ROLES:
        return False
    if item.role == 'AXSecureTextField':
        return True
    skeleton = _skeleton(item.label)
    return any(word in skeleton for word in _PRIVATE_WORDS) or bool(_PRIVATE_SHORT.search(_normalize(item.label)))


def _check_locatable(snap: _Snapshot, item: _Item) -> None:
    if not _visible(item, snap.window):
        raise _Refused('not_visible')
    if not item.label.strip():
        raise _Refused('unlabeled')
    if not item.enabled:
        raise _Refused('disabled')
    if _private(item):
        raise _Refused('private_field')


def _seen(snap: _Snapshot, members: list[_Item]) -> list[_Item]:
    """Members a person sees; one only partly in the window leaves the count unknown."""
    seen = [item for item in members if item.frame[2] >= MIN_TARGET_SIDE and item.frame[3] >= MIN_TARGET_SIDE]
    if any(not _visible(item, snap.window) for item in seen):
        raise _Refused('ambiguous')
    return seen


def _horizontal_overlap(a: Frame, b: Frame) -> float:
    return max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))


def _line_relation(a: Frame, b: Frame) -> str:
    overlap, smaller = _vertical_overlap(a, b), min(a[3], b[3])
    if overlap > smaller * ROW_OVERLAP:
        return 'same'
    if overlap <= max(FRAME_TOLERANCE, smaller * LINE_APART):
        return 'apart'
    return 'unclear'


def _lines(items: list[_Item]) -> list[list[_Item]]:
    """``items`` in reading order as lines, top to bottom, each left to right.

    Independent of input order. Refused when two overlap on screen, when a line is not
    clearly shared or clearly apart, or when lines interleave.
    """
    count = len(items)
    parent = list(range(count))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    same: set[tuple[int, int]] = set()
    for i in range(count):
        for j in range(i + 1, count):
            a, b = items[i].frame, items[j].frame
            relation = _line_relation(a, b)
            if relation == 'unclear':
                raise _Refused('ambiguous')
            if relation == 'same':
                if _horizontal_overlap(a, b) > FRAME_TOLERANCE:
                    raise _Refused('ambiguous')     # stacked or covering: no visible order
                same.add((i, j))
                parent[root(i)] = root(j)
    groups: dict[int, list[int]] = {}
    for i in range(count):
        groups.setdefault(root(i), []).append(i)
    for members in groups.values():
        # One line means every pair shares it: a tall element bridging two lines does not.
        if any((i, j) not in same for n, i in enumerate(members) for j in members[n + 1:]):
            raise _Refused('ambiguous')
    lines = [sorted((items[i] for i in members), key=lambda item: item.frame[0])
             for members in groups.values()]
    lines.sort(key=lambda line: min(item.frame[1] for item in line))
    for upper, lower in zip(lines, lines[1:]):
        if min(item.frame[1] for item in lower) - min(item.frame[1] for item in upper) < NEIGHBOR_TIE:
            raise _Refused('ambiguous')
    for n, upper in enumerate(lines):
        for lower in lines[n + 1:]:
            for a in upper:
                for b in lower:
                    if not (a.frame[1] < b.frame[1] and a.frame[1] + a.frame[3] < b.frame[1] + b.frame[3]):
                        raise _Refused('ambiguous')
    for line in lines:
        for left, right in zip(line, line[1:]):
            if right.frame[0] - left.frame[0] < NEIGHBOR_TIE:
                raise _Refused('ambiguous')
    return lines


def _ranked(seen: list[_Item]) -> list[_Item]:
    """The one reading order a kind's ordinals count in; shared with ``survey``."""
    return [item for line in _lines(seen) for item in line]


def _extreme(items: list[_Item], position: str) -> _Item:
    """The one member furthest in ``position`` by both its edge and its centre."""
    if not items:
        raise _Refused('not_found')
    _lines(items)       # overlap and unclear-line checks; the order itself is not needed

    def edge(item: _Item) -> tuple[float, float]:
        x, y, w, h = item.frame
        if position == 'leftmost':
            return x, x + w / 2
        if position == 'rightmost':
            return -(x + w), -(x + w / 2)
        if position == 'top':
            return y, y + h / 2
        return -(y + h), -(y + h / 2)

    ranked = sorted(items, key=edge)
    best = edge(ranked[0])
    for other in ranked[1:]:
        if any(o - b < NEIGHBOR_TIE for o, b in zip(edge(other), best)):
            raise _Refused('ambiguous')
    return ranked[0]


def _kind_fields(intent: IntentLike) -> tuple[int | None, str, str]:
    ordinal = getattr(intent, 'ordinal', None)
    position = getattr(intent, 'position', '')
    label = getattr(intent, 'role_label', '')
    if ordinal is not None and (type(ordinal) is not int or not 1 <= ordinal <= MAX_ORDINAL):
        raise _Refused('unsupported_intent')
    if type(position) is not str or (position and position not in _KIND_POSITIONS):
        raise _Refused('unsupported_intent')
    if type(label) is not str or len(label) > MAX_LABEL:
        raise _Refused('unsupported_intent')
    if (ordinal is not None and position) or (label and (ordinal is not None or position)):
        raise _Refused('unsupported_intent')
    if getattr(intent, 'relative', False) is not False or getattr(intent, 'deictic', False) is not False:
        raise _Refused('unsupported_intent')
    return ordinal, position, label


def _kind_locate(snap: _Snapshot, intent: IntentLike, anchor: Candidate | None, kind: str) -> Candidate:
    if kind not in _KIND_ROLES:
        raise _Refused('unsupported_intent')
    ordinal, position, label = _kind_fields(intent)
    query = _intent_str(intent, 'query')
    spoken = getattr(intent, 'spoken', '')
    if type(spoken) is not str:
        raise _Refused('unsupported_intent')
    punctuated = getattr(intent, 'punctuated', False) is True
    if query.strip() and ordinal is None and not position:
        # A control literally named as said ("검색창", "도움말 링크") wins, exactly as in R2.
        try:
            return _locate(snap, query, anchor, spoken_text=spoken, punctuated=punctuated)
        except _Refused as refused:
            if refused.reason != 'not_found':
                raise
    _require_complete(snap)
    members = [item for item in snap.items if _kind_member(item, kind)]
    if len(members) > MAX_KIND_ITEMS:
        raise _Refused('ambiguous')
    if label:
        names = {_normalize(label)}
        names.update(_ALIASES.get(next(iter(names)), ()))
        # Uniqueness counts every member, seen or not, as a named locate does.
        matches = _name_matches(snap, members, names, punctuated)
        if not matches:
            raise _Refused('not_found')
        if len(matches) > 1:
            _refuse_tie(matches)
        target = matches[0]
    elif position == 'focused':
        focused = _focused(snap, labelled=False)
        if focused is None or not _kind_member(focused, kind):
            raise _Refused('not_found')
        target = focused
    else:
        seen = _seen(snap, members)
        if position in ('leftmost', 'rightmost', 'top', 'bottom'):
            target = _extreme(seen, position)
        elif ordinal is None and not position:
            if not seen:
                raise _Refused('not_found')
            if len(seen) > 1:
                _refuse_tie(seen)          # "입력창 어디야" with a credential field among them
            target = seen[0]
        else:
            order = _ranked(seen)
            if not order:
                raise _Refused('not_found')
            if position == 'last':
                target = order[-1]
            elif ordinal is not None and ordinal <= len(order):
                target = order[ordinal - 1]
            else:
                raise _Refused('not_found')
    _check_locatable(snap, target)
    return _candidate(target, row=_row_of(snap, target), amount=_current(target))


# -- read-only survey -----------------------------------------------------------
#
# "이 화면에 뭐가 있어?" counts, for each control kind, what a person sees; "버튼에 번호 붙여 줘"
# adds the first ranks of one kind. A rank is exactly the ordinal ``_kind_locate`` gives
# ("두 번째 버튼"), from the same members, filter and reading order, so a number shown
# and a later spoken ordinal can only ever name the same element on the same screen.
# Nothing is remembered: the next directive reads the window again. Private fields are
# never counted or numbered, and a kind that has one is not numbered at all.

SURVEY_ROLES: Final = ('button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup')
MAX_MARKS: Final = 12
_MAX_SURVEY_EXTENT: Final = 100_000


@dataclass(frozen=True)
class Survey:
    counts: tuple[tuple[str, int], ...]        # every kind of SURVEY_ROLES, in that order
    ordered: tuple[str, ...]                   # kinds whose ranks can be numbered, same order
    window_frame: tuple[int, int, int, int]
    mark_kind: str = ''
    marks: tuple[tuple[int, int, int, int, int], ...] = ()     # (rank, x, y, w, h)


def _int_rect(value: object, *, minimum: int, inside: tuple[int, int, int, int] | None = None):
    """Exactly four genuine integers, bounded, sides >= ``minimum``, wholly ``inside``."""
    if type(value) not in (list, tuple) or len(value) != 4 or any(type(v) is not int for v in value):
        return None
    x, y, w, h = value
    if abs(x) > MAX_COORD or abs(y) > MAX_COORD or not minimum <= w <= _MAX_SURVEY_EXTENT \
            or not minimum <= h <= _MAX_SURVEY_EXTENT:
        return None
    if inside is not None:
        wx, wy, ww, wh = inside
        if x < wx or y < wy or x + w > wx + ww or y + h > wy + wh:
            return None
    return (x, y, w, h)


def _overlaps(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _kind_survey(snap: _Snapshot, kind: str, window, frames) -> tuple[int, tuple | None, str]:
    """(count, marks or None, why none) for one kind of a complete snapshot."""
    members = [item for item in snap.items if _kind_member(item, kind)]
    shown = [item for item in members if not _private(item) and _visible(item, snap.window)]
    count = min(len(shown), MAX_KIND_ITEMS)
    if not shown:
        return count, None, 'survey_none'
    if len(members) > MAX_KIND_ITEMS or any(_private(item) for item in members):
        return count, None, 'survey_order_unclear'
    try:
        order = _ranked(_seen(snap, members))
    except _Refused:
        return count, None, 'survey_order_unclear'
    if len(order) != len(shown):
        return count, None, 'survey_order_unclear'
    marks: list[tuple[int, int, int, int, int]] = []
    for rank, item in enumerate(order[:MAX_MARKS], 1):
        try:
            _check_locatable(snap, item)
        except _Refused:
            continue                        # disabled, unlabeled: its rank stays a gap
        rect = _int_rect(frames.get(item.index), minimum=int(MIN_TARGET_SIDE), inside=window)
        if rect is None or any(_overlaps(rect, mark[1:]) for mark in marks):
            return count, None, 'survey_order_unclear'
        marks.append((rank, *rect))
    if not marks:
        return count, None, 'survey_none'
    return count, tuple(marks), ''


def survey(snapshot: dict[str, object], role: str = '') -> tuple[Survey | None, str]:
    """(survey, static reason): ``survey_counted``, ``survey_marked`` or why there is none."""
    try:
        if type(role) is not str or (role and role not in _KIND_ROLES):
            raise _Refused('unsupported_intent')
        snap = _parse(snapshot)
        _require_complete(snap)
        window = _int_rect(snapshot['window_frame'], minimum=1)         # type: ignore[index]
        if window is None:
            raise _Refused('malformed_snapshot')
        frames = {entry['index']: entry['frame'] for entry in snapshot['items']}   # type: ignore[index,union-attr]
        counts, marked, why = [], {}, {}
        for kind in SURVEY_ROLES:
            count, marks, reason = _kind_survey(snap, kind, window, frames)
            counts.append((kind, count))
            if marks:
                marked[kind] = marks
            why[kind] = reason
        ordered = tuple(kind for kind in SURVEY_ROLES if kind in marked)
        if not role:
            return Survey(tuple(counts), ordered, window), 'survey_counted'
        if role not in marked:
            raise _Refused(why[role])
        return Survey(tuple(counts), ordered, window, role, marked[role]), 'survey_marked'
    except _Refused as refused:
        return None, refused.reason


def _preview(snap: _Snapshot, intent: IntentLike, anchor: Candidate | None) -> Candidate:
    """Highlight-only resolution for ``locate`` and partial ``hold`` intents."""
    row = _intent_int(intent, 'row')
    role = getattr(intent, 'role', '')
    if type(role) is not str:
        raise _Refused('unsupported_intent')
    if role:
        if row is not None:
            raise _Refused('unsupported_intent')     # a kind is never a row
        return _kind_locate(snap, intent, anchor, role)
    if (getattr(intent, 'ordinal', None) is not None or getattr(intent, 'position', '') != ''
            or getattr(intent, 'role_label', '') != ''):
        raise _Refused('unsupported_intent')         # kind fields without a kind
    if row is not None:
        _require_complete(snap)
        item, number = _pick_row(snap, row)
        return _candidate(item, row=number, amount=_current(item))
    relative = getattr(intent, 'relative', False)
    spoken = getattr(intent, 'spoken', '')
    if type(relative) is not bool or type(spoken) is not str:
        raise _Refused('unsupported_intent')
    return _locate(snap, _intent_str(intent, 'query'), anchor, relative=relative, spoken_text=spoken,
                   deictic=getattr(intent, 'deictic', False) is True,
                   punctuated=getattr(intent, 'punctuated', False) is True)


def _set_amount(snap: _Snapshot, intent: IntentLike, anchor: Candidate | None) -> Candidate:
    _require_complete(snap)
    amount = _intent_int(intent, 'amount')
    if amount is None or not 1 <= amount <= MAX_AMOUNT:
        raise _Refused('amount_invalid')
    row = _intent_int(intent, 'row')
    corrected = getattr(intent, 'corrected', False) is True
    if row is not None:
        item, number = _pick_row(snap, row)
    else:
        item = _unrowed_amount_target(snap, intent, anchor, corrected)
        number = _row_of(snap, item)
    _check_writable(snap, item)
    return _candidate(item, row=number, amount=_current(item))


def _unrowed_amount_target(snap: _Snapshot, intent: IntentLike, anchor: Candidate | None,
                           corrected: bool) -> _Item:
    fields = [item for item in snap.items if _amount_labeled(item)]
    if len(fields) == 1:
        _refuse_lookalikes(snap)    # "the only amount field" must be the only one a person sees
        return fields[0]
    if not fields:
        raise _Refused('not_found')
    spoken = _intent_str(intent, 'query')
    query = _normalize(spoken)
    if query and query not in _HERE | _RIGHT | _LEFT and getattr(intent, 'relative', False) is not True:
        # Look-alikes fold together only to be refused as ambiguous; the one
        # field written must carry the spoken name itself (canonically).
        named = [item for item in fields if _normalize(item.label) == query]
        if len(named) == 1 and same_label(named[0].label, spoken):
            return named[0]
        raise _Refused('ambiguous' if len(named) > 1 else 'row_required')
    # A correction may only reuse the target named in the same utterance;
    # an earlier anchor is not enough to write after "no, ..." without a row.
    if corrected:
        raise _Refused('row_required')
    verified = _verify_anchor(snap, anchor)
    if verified is None:
        raise _Refused('row_required')
    if not _amount_labeled(verified):
        raise _Refused('not_amount_field')
    return verified


def _fixture_pairs(snap: _Snapshot) -> tuple[dict[str, tuple[_Item, _Item]], int]:
    """Valid fixture pairs by key, plus how many fixture-looking submits exist at all."""
    amounts: dict[str, list[_Item]] = {}
    submits: dict[str, list[_Item]] = {}
    fixture_submits = 0
    for item in snap.items:
        amount_match = _FIXTURE_AMOUNT.fullmatch(item.identifier)
        submit_match = _FIXTURE_SUBMIT.fullmatch(item.identifier)
        if amount_match:
            amounts.setdefault(amount_match.group(1), []).append(item)
        elif submit_match:
            submits.setdefault(submit_match.group(1), []).append(item)
            fixture_submits += 1
        elif _FIXTURE_ANY.fullmatch(item.identifier) and item.role == 'AXButton':
            fixture_submits += 1  # malformed fixture-like button keeps the count honest
    pairs: dict[str, tuple[_Item, _Item]] = {}
    for key, buttons in submits.items():
        fields = amounts.get(key, [])
        if len(buttons) != 1 or len(fields) != 1:
            continue
        button, amount = buttons[0], fields[0]
        if button.role != 'AXButton' or not is_submit_label(button.label):
            continue
        pairs[key] = (amount, button)
    return pairs, fixture_submits


def _check_pair(snap: _Snapshot, amount: _Item, button: _Item) -> int:
    _check_writable(snap, amount)
    if not button.enabled:
        raise _Refused('disabled')
    if not button.binding:
        raise _Refused('unbound')
    if not _unique_identifier(snap, button) or not _visible(button, snap.window):
        raise _Refused('pair_invalid')
    current = _current(amount)
    if current is None or current <= 0:
        raise _Refused('amount_invalid')
    return current


def _submit(snap: _Snapshot, intent: IntentLike, anchor: Candidate | None) -> Candidate:
    # ``live_intent`` marks "don't submit" utterances; fail closed if it is anything but False.
    if getattr(intent, 'submit_forbidden', False) is not False:
        raise _Refused('submit_forbidden')
    _require_complete(snap)
    pairs, fixture_submits = _fixture_pairs(snap)
    if not pairs:
        raise _Refused('pair_invalid' if fixture_submits else 'not_found')
    row = _intent_int(intent, 'row')
    chosen: tuple[_Item, _Item] | None = None
    if row is not None:
        field_item, _ = _pick_row(snap, row)
        chosen = next((pair for pair in pairs.values() if pair[0] is field_item), None)
        if chosen is None:
            raise _Refused('pair_invalid')
    elif len(pairs) == 1 and fixture_submits == 1:
        _refuse_lookalikes(snap)
        chosen = next(iter(pairs.values()))
    else:
        if getattr(intent, 'corrected', False) is True:
            raise _Refused('row_required')
        verified = _verify_anchor(snap, anchor)
        if verified is None:
            raise _Refused('row_required')
        chosen = next((pair for pair in pairs.values() if verified is pair[0] or verified is pair[1]),
                      None)
        if chosen is None:
            raise _Refused('pair_invalid')
    amount_item, button = chosen
    current = _check_pair(snap, amount_item, button)
    expected = _intent_int(intent, 'amount')
    if expected is not None and expected != current:
        raise _Refused('amount_mismatch')
    return _candidate(button, row=_row_of(snap, amount_item), amount=current)
