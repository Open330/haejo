"""Haejo Live vertical scroll: the wire contract, pure and side-effect free.

One confirmed directive may move the pinned window's single main scroll area
to one fixed position: the top (0), the bottom (1000), or 100 thousandths up
or down from where it is now, clamped. Positions are integer thousandths of
the vertical scroll bar's AXValue. Nothing here observes, acts or logs; the
runtime, the driver and the launcher each check the same rules on their own.
"""
from __future__ import annotations

import re

HELPER_CAPABILITY = 'live.scroll_v1'
LAUNCHER_CAPABILITY = 'live_scroll_v1'
ACTION_NAME = 'scroll_vertical'

DIRECTIONS = frozenset(('top', 'bottom', 'up', 'down'))
STEP = 100
MAX_POSITION = 1000
MAX_INDEX = 99_999
VERIFY_TOLERANCE = 10       # the helper's readback, in thousandths

STATUSES = frozenset(('ready', 'none', 'ambiguous', 'nested', 'covered', 'unreadable', 'incomplete', 'not_front'))
READY_KEYS = frozenset(('status', 'index', 'frame', 'position', 'binding'))
LIVE_KEYS = frozenset(('epoch', 'pid', 'window_id', 'window_frame', 'complete', 'items', 'scroll'))

_BINDING = re.compile(r'[0-9a-f]{64}')
_MAX_COORD = 1_000_000
_MAX_EXTENT = 100_000


def _int(value, low, high) -> bool:
    """A genuine JSON integer in range: never a bool, never a float."""
    return type(value) is int and low <= value <= high


def int_frame(value) -> list[int] | None:
    """[x, y, w, h] of genuine integers, bounded, with a positive size."""
    if not isinstance(value, list) or len(value) != 4:
        return None
    x, y, w, h = value
    if not (_int(x, -_MAX_COORD, _MAX_COORD) and _int(y, -_MAX_COORD, _MAX_COORD)
            and _int(w, 1, _MAX_EXTENT) and _int(h, 1, _MAX_EXTENT)):
        return None
    return [x, y, w, h]


def target(direction, position) -> int | None:
    """The one position a direction asks for from ``position``; None when malformed."""
    if direction not in DIRECTIONS or not _int(position, 0, MAX_POSITION):
        return None
    if direction == 'top':
        return 0
    if direction == 'bottom':
        return MAX_POSITION
    if direction == 'up':
        return max(position - STEP, 0)
    return min(position + STEP, MAX_POSITION)


def legal_move(direction, start, to) -> bool:
    """``to`` is exactly what ``direction`` asks from ``start``, and it moves."""
    return _int(to, 0, MAX_POSITION) and target(direction, start) == to and to != start


def end_reason(direction) -> str:
    """The no-op refusal: already where the direction leads."""
    return 'already_at_top' if direction in ('top', 'up') else 'already_at_bottom'


def refusal(status) -> str:
    """The static reason for a scroll block that is not ready."""
    return 'scroll_incomplete' if status == 'incomplete' else f'scroll_area_{status}'


def parse_block(block) -> dict | None:
    """The ``scroll`` block exactly as the contract has it, or None."""
    if not isinstance(block, dict) or type(block.get('status')) is not str or block['status'] not in STATUSES:
        return None
    if block['status'] != 'ready':
        return {'status': block['status']} if set(block) == {'status'} else None
    if set(block) != READY_KEYS:
        return None
    frame = int_frame(block['frame'])
    binding = block['binding']
    if (frame is None or not _int(block['index'], 0, MAX_INDEX) or not _int(block['position'], 0, MAX_POSITION)
            or not isinstance(binding, str) or not binding.isascii() or not _BINDING.fullmatch(binding)):
        return None
    return {'status': 'ready', 'index': block['index'], 'frame': frame, 'position': block['position'],
            'binding': binding}


def action_problem(action) -> str | None:
    """The one scroll action shape: exactly name, element_index and to."""
    if not isinstance(action, dict) or set(action) != {'name', 'element_index', 'to'} \
            or action.get('name') != ACTION_NAME:
        return 'scroll_vertical'
    if not _int(action['element_index'], 0, MAX_INDEX) or not _int(action['to'], 0, MAX_POSITION):
        return 'scroll_vertical'
    return None


def supported(driver) -> bool:
    """Both the helper and the launcher said, exactly, that they serve Live scroll."""
    helper = getattr(driver, 'capabilities', None)
    launcher = getattr(driver, 'launcher_capabilities', None)
    if not isinstance(helper, (set, frozenset)) or not isinstance(launcher, (set, frozenset)):
        return False
    return HELPER_CAPABILITY in helper and LAUNCHER_CAPABILITY in launcher
