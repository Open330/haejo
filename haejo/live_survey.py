"""Haejo Live read-only survey: the closed menu frame, pure and side-effect free.

Imported by ``live_runtime.make_reply`` only when a survey frame is written. A
``surveyed`` frame carries counts of visible controls by kind, the kinds that
can be numbered, and, for one requested kind, its first reading-order ranks
with their places. Never a name, value, identifier or address; nothing of any
other kind's frame; nothing that outlives the directive.
"""
from __future__ import annotations

ROLES = ('button', 'link', 'search', 'text', 'checkbox', 'radio', 'popup')
MAX_COUNT = 200
MAX_MARKS = 12
MIN_SIDE = 4
MAX_COORD = 1_000_000
MAX_EXTENT = 100_000
TERMINAL_REFUSALS = frozenset(('held', 'stopped', 'error'))


def _int(value, low, high) -> bool:
    return type(value) is int and low <= value <= high


def int_rect(value, *, minimum=1, inside=None):
    """[x, y, w, h] of genuine ints, bounded, sides >= ``minimum``, wholly ``inside``."""
    if type(value) not in (list, tuple) or len(value) != 4:
        return None
    x, y, w, h = value
    if not (_int(x, -MAX_COORD, MAX_COORD) and _int(y, -MAX_COORD, MAX_COORD)
            and _int(w, minimum, MAX_EXTENT) and _int(h, minimum, MAX_EXTENT)):
        return None
    if inside is not None:
        wx, wy, ww, wh = inside
        if x < wx or y < wy or x + w > wx + ww or y + h > wy + wh:
            return None
    return [x, y, w, h]


def _overlaps(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def surveyed(reason, fields) -> dict | None:
    """The success frame's own keys, exactly, in a fixed order; None when anything is off."""
    counts, ordered, window = fields.get('counts'), fields.get('ordered'), fields.get('window_frame')
    if type(counts) is not dict or set(counts) != set(ROLES) \
            or not all(_int(counts[role], 0, MAX_COUNT) for role in ROLES):
        return None
    if type(ordered) not in (list, tuple) or not all(type(role) is str and role in ROLES for role in ordered):
        return None
    positions = [ROLES.index(role) for role in ordered]
    if positions != sorted(set(positions)) or any(counts[role] < 1 for role in ordered):
        return None                                 # fixed order, no duplicate, only counted kinds
    window = int_rect(window)
    if window is None:
        return None
    out = {'counts': {role: counts[role] for role in ROLES}, 'ordered': list(ordered), 'window_frame': window}
    mark_kind, marks = fields.get('mark_kind'), fields.get('marks')
    if reason == 'survey_counted':
        return out if mark_kind is None and marks is None else None
    if reason != 'survey_marked' or type(mark_kind) is not str or mark_kind not in ordered:
        return None
    if type(marks) not in (list, tuple) or not 1 <= len(marks) <= MAX_MARKS:
        return None
    top = min(MAX_MARKS, counts[mark_kind])
    rows, last = [], 0
    for mark in marks:
        if type(mark) not in (list, tuple) or len(mark) != 5 or not _int(mark[0], last + 1, top):
            return None
        rect = int_rect(mark[1:], minimum=MIN_SIDE, inside=window)
        if rect is None or any(_overlaps(rect, row[1:]) for row in rows):
            return None
        last = mark[0]
        rows.append([mark[0], *rect])
    return {**out, 'mark_kind': mark_kind, 'marks': rows}


def closed_reply(reply: dict, fields: dict) -> dict:
    """``reply`` is {epoch, state, reason}. Survey frames, and any ``surveyed`` state, end here."""
    error = {'epoch': reply['epoch'], 'state': 'error', 'reason': 'internal_error'}
    if fields.get('kind') != 'survey':
        return error                                # "surveyed" belongs to the survey kind only
    state = reply['state']
    if state in TERMINAL_REFUSALS:
        return {**reply, 'kind': 'survey'}
    body = surveyed(reply['reason'], fields) if state == 'surveyed' else None
    if body is None:
        return {**error, 'kind': 'survey'}
    return {'epoch': reply['epoch'], 'state': 'surveyed', 'kind': 'survey', 'reason': reply['reason'], **body}
