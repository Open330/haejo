"""Haejo Live: one spoken directive, one signed launch, at most one input.

The menu app starts the signed launcher with exactly
``live <bundle> <pid> <window-id> <epoch>``; the launcher authenticates its
parent and runs ``haejo.cli live <bundle> <pid> <window-id>`` with the epoch
only in ``HAEJO_LIVE_EPOCH``, the helper socket (``HAEJO_HELPER_FD``) and
private stdin/stdout pipes to the menu app. This module speaks bounded UTF-8
JSON lines on those pipes:

    in:  {"epoch", "type": "partial"|"final", "text"}  or  {"epoch", "type": "confirm", "token"}
    out: {"epoch", "state", "reason", ...display fields}

Partials only preview (served from a short-lived cached snapshot). One final
may offer exactly one card; only a matching ``confirm`` token from the card
button releases one input, after a fresh observation rechecks every binding.
Text, labels and values are never logged, never echoed, never put on argv.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import select as _select
import sys
import time
import unicodedata
from dataclasses import dataclass

from . import live_scroll
from .live_screen import is_amount_label, is_submit_label, same_label

# ------------------------------------------------------------------ limits
EPOCH_RE = re.compile(r'[0-9a-f]{32}')
TOKEN_RE = re.compile(r'[0-9a-f]{32}')
BINDING_RE = re.compile(r'[0-9a-f]{64}')
BUNDLE_RE = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
DECIMAL_RE = re.compile(r'[1-9][0-9]{0,9}')
DIGITS_RE = re.compile(r'[1-9][0-9]{0,11}')
AMOUNT_VALUE_RE = re.compile(r'[0-9]{1,12}')
SUBMIT_ID_RE = re.compile(r'haejo-live-([a-z0-9]{1,32})-submit')
# Submission exists only for the loopback expense fixture in Safari; the helper
# binds a submit button only under the fixture's exact AXWebArea origin.
SUBMIT_BUNDLES = frozenset(('com.apple.Safari',))

MAX_BUNDLE = 255
# Same bounds as the menu (setup/LiveChannel.swift) and launcher: one request
# line is at most 16 KiB including its newline, and its text at most 4096 UTF-8
# bytes. The classifier keeps its own much shorter limit.
MAX_LINE_BYTES = 16 * 1024
MAX_TEXT_BYTES = 4096
MAX_ITEMS = 4000
MAX_LABEL_BYTES = 512        # display only, never logged; whole or not at all
MAX_OBS_ID_BYTES = 128
MAX_COORD = 1_000_000.0       # |x|, |y| of a reply frame
MAX_EXTENT = 100_000.0        # 0 < width, height
MAX_ROW = 100_000
MAX_NUMBER = 9_999
# Speech may record 60 s and finalize in 8 s before the channel sees a final;
# then at most one 30 s card. The menu allows 165 s, the launcher 180 s.
SESSION_SECONDS = 170.0       # whole directive, listening included
CARD_SECONDS = 30.0           # one card stays answerable this long, never extended
IDLE_WARM_SECONDS = 0.03      # quiet speech pipe before one saved-Flow module loads
PREVIEW_CACHE_SECONDS = 2.0   # partials reuse one snapshot this long
READBACK_READS = 3            # fast readback: immediate read plus bounded re-reads
READBACK_GAP_SECONDS = 0.1
MAX_AMOUNT = 999_999_999_999

STATES = frozenset(('preview', 'located', 'confirm', 'held', 'stopped', 'verified', 'dispatched', 'unknown', 'error',
                    'surveyed', 'review'))
# A general instruction Live has no local kind for ("저장 버튼 눌러 줘", "이 페이지를
# 요약해 줘") is handed to the agent, not refused: this one terminal frame, exactly
# epoch/state/reason. Nothing local ran for it (no look, no card, no input), so
# it names no target, action, screen content or result.
REVIEW_STATE = 'review'
REVIEW_REASON = 'agent_review'
KINDS = frozenset(('set_amount', 'submit', 'flow', 'locate', 'scroll', 'survey'))
_REASON_RE = re.compile(r'[a-z][a-z0-9_]{0,63}')


def live_action_problem(action, binding) -> str | None:
    """The only action shapes Live may send, each with its binding."""
    if not isinstance(binding, str) or not BINDING_RE.fullmatch(binding):
        return 'binding'
    if not isinstance(action, dict):
        return 'action'
    if action.get('name') == live_scroll.ACTION_NAME:
        return live_scroll.action_problem(action)
    index = action.get('element_index')
    if type(index) is not int or not 0 <= index < 1_000_000:
        return 'element_index'
    if action.get('name') == 'set_value':
        value = action.get('value')
        if set(action) != {'name', 'element_index', 'value'} or not isinstance(value, str) \
                or not value.isascii() or not DIGITS_RE.fullmatch(value):
            return 'set_value'
        return None
    if action.get('name') == 'click':
        return None if set(action) == {'name', 'element_index'} else 'click'
    return 'name'


# ------------------------------------------------------------------ argv
@dataclass(frozen=True)
class LiveArgs:
    bundle: str
    pid: int
    window_id: int
    epoch: str


def parse_args(argv, environ=None) -> tuple[LiveArgs | None, str | None]:
    """Exactly ``<bundle> <pid> <window-id>``; the epoch comes only from the launcher's environment."""
    env = os.environ if environ is None else environ
    if not isinstance(argv, (list, tuple)) or len(argv) != 3 or not all(isinstance(a, str) for a in argv):
        return None, 'invalid_arguments'
    bundle, pid, window = argv
    if not (bundle.isascii() and len(bundle) <= MAX_BUNDLE and BUNDLE_RE.fullmatch(bundle)):
        return None, 'invalid_arguments'
    if not (pid.isascii() and DECIMAL_RE.fullmatch(pid) and window.isascii() and DECIMAL_RE.fullmatch(window)):
        return None, 'invalid_arguments'
    if not (0 < int(pid) <= 0x7fffffff and 0 < int(window) <= 0xffffffff):
        return None, 'invalid_arguments'
    epoch = env.get('HAEJO_LIVE_EPOCH')
    if not isinstance(epoch, str) or not EPOCH_RE.fullmatch(epoch) or not env.get('HAEJO_HELPER_FD'):
        return None, 'live_launcher_required'
    return LiveArgs(bundle, int(pid), int(window), epoch), None


# ------------------------------------------------------------------ transport
class ChannelClosed(Exception):
    pass


class ChannelInvalid(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class LiveChannel:
    """Bounded JSON lines over two inherited pipe descriptors."""

    def __init__(self, read_fd: int, write_fd: int, epoch: str):
        self.read_fd, self.write_fd, self.epoch = read_fd, write_fd, epoch
        self._buffer = b''
        self._eof = False
        self.closed = False

    def receive(self, deadline: float, *, clock=time.monotonic, idle=None):
        """The next request, or None at the deadline. Raises on EOF or a malformed frame.

        ``idle`` (optional) is a step of work done only while the pipe stays
        quiet: nothing buffered, not even part of a line, for
        IDLE_WARM_SECONDS, with more than that left before the deadline. One
        step runs at a time, the pipe is polled before each, and a step that
        returns False is never called again in this receive.
        """
        while True:
            newline = self._buffer.find(b'\n')
            if newline >= 0:
                line, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
                if len(line) + 1 > MAX_LINE_BYTES:
                    raise ChannelInvalid('request_too_large')
                return self._parse(line)
            if len(self._buffer) >= MAX_LINE_BYTES:
                # No newline within the bound: refuse now, never buffer more.
                raise ChannelInvalid('request_too_large')
            if self._eof:
                raise ChannelClosed()
            remaining = deadline - clock()
            if remaining <= 0:
                return None
            quiet = idle is not None and not self._buffer and remaining > IDLE_WARM_SECONDS
            ready, _, _ = _select.select([self.read_fd], [], [],
                                         IDLE_WARM_SECONDS if quiet else min(remaining, 1.0))
            if not ready:
                if quiet:
                    idle = self._idle(idle, deadline, clock)
                continue
            chunk = os.read(self.read_fd, 4096)
            if not chunk:
                self._eof = True
                if self._buffer:
                    raise ChannelInvalid('request_truncated')
                raise ChannelClosed()
            self._buffer += chunk

    def _idle(self, idle, deadline, clock):
        """Idle steps until input is readable, the deadline, or the work is done (then None)."""
        while clock() < deadline:
            ready, _, _ = _select.select([self.read_fd], [], [], 0)
            if ready:
                return idle             # the one reader reads it next; no step first
            if not idle():
                return None
        return idle

    def pending(self) -> bool:
        """A complete line is already buffered (used to coalesce partials)."""
        if b'\n' in self._buffer:
            return True
        try:
            ready, _, _ = _select.select([self.read_fd], [], [], 0)
        except (OSError, ValueError):
            return False
        if ready:
            chunk = os.read(self.read_fd, 4096)
            if not chunk:
                self._eof = True
            self._buffer += chunk
        return b'\n' in self._buffer

    def interrupted(self) -> str | None:
        """Anything from the menu since the card (more input, or its close) cancels it."""
        if self.pending() or self._buffer:
            return 'superseded'
        return 'input_closed' if self._eof else None

    def _parse(self, line: bytes) -> dict:
        try:
            message = json.loads(line.decode('utf-8'), parse_constant=_reject_constant,
                                 object_pairs_hook=_unique_keys)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise ChannelInvalid('request_malformed') from None
        if not isinstance(message, dict) or not isinstance(message.get('type'), str):
            raise ChannelInvalid('request_malformed')
        kind = message['type']
        expected = {'partial': {'epoch', 'type', 'text'}, 'final': {'epoch', 'type', 'text'},
                    'confirm': {'epoch', 'type', 'token'}}.get(kind)
        keys = set(message)
        if kind in ('partial', 'final') and 'reference' in keys:
            # Optional display-only hint for a relative locate; present means well-formed.
            if not isinstance(message['reference'], str) or not BINDING_RE.fullmatch(message['reference']):
                raise ChannelInvalid('request_malformed')
            keys.discard('reference')
        if expected is None or keys != expected:
            raise ChannelInvalid('request_unsupported')
        epoch = message['epoch']
        if not isinstance(epoch, str) or not _encodable(epoch) \
                or not secrets.compare_digest(epoch.encode(), self.epoch.encode()):
            raise ChannelInvalid('epoch_mismatch')
        if kind == 'confirm':
            if not isinstance(message['token'], str) or not TOKEN_RE.fullmatch(message['token']):
                raise ChannelInvalid('request_malformed')
        elif not isinstance(message['text'], str) or _utf8_size(message['text']) is None:
            raise ChannelInvalid('request_malformed')
        elif _utf8_size(message['text']) > MAX_TEXT_BYTES:
            raise ChannelInvalid('request_too_large')
        return message

    def send(self, state: str, reason: str, **fields) -> bool:
        reply = make_reply(self.epoch, state, reason, **fields)
        data = (json.dumps(reply, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode()
        if self.closed:
            return False
        try:
            view = memoryview(data)
            while view:
                written = os.write(self.write_fd, view)
                if written <= 0:
                    raise OSError('short write')
                view = view[written:]
            return True
        except OSError:
            self.closed = True      # the menu went away; nothing more to say
            return False


def _reject_constant(name):
    raise ValueError('non-finite')


def _unique_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate key')
    return dict(pairs)


def _utf8_size(text: str) -> int | None:
    """UTF-8 length, or None for text that is not valid Unicode (a lone surrogate)."""
    try:
        return len(text.encode('utf-8'))
    except UnicodeEncodeError:
        return None


def _encodable(text: str) -> bool:
    """Valid Unicode only: JSON's escaped lone surrogates decode but cannot be re-encoded."""
    try:
        text.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False


def _finite(value) -> bool:
    """A real number that converts to a finite float (huge ints never raise here)."""
    if type(value) is int:
        return abs(value) <= 10 ** 15
    return type(value) is float and math.isfinite(value)


def _frame(value):
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(_finite(v) for v in value):
        return [float(v) for v in value]
    return None


def _reply_frame(value):
    """A frame the menu can draw: bounded origin, positive bounded size."""
    frame = _frame(value)
    if frame is None or abs(frame[0]) > MAX_COORD or abs(frame[1]) > MAX_COORD \
            or not 0 < frame[2] <= MAX_EXTENT or not 0 < frame[3] <= MAX_EXTENT:
        return None
    return frame


def _display_label(label) -> str | None:
    """The whole label when it is safe to show; never a truncated one."""
    if not isinstance(label, str) or not label:
        return None
    size = _utf8_size(label)
    if size is None or size > MAX_LABEL_BYTES:
        return None
    if any(unicodedata.category(ch) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') for ch in label):
        return None     # controls, format/bidi marks, line and paragraph separators
    return label


def make_reply(epoch: str, state: str, reason: str, **fields) -> dict:
    """A reply with only the contract's fields, each of its type; others dropped."""
    if state not in STATES:
        state, reason = 'error', 'internal_error'
    if not isinstance(reason, str) or not _REASON_RE.fullmatch(reason):
        reason = 'internal_error'
    reply = {'epoch': epoch, 'state': state, 'reason': reason}
    if state == REVIEW_STATE:
        # Agent review only, and only with its one code: never a display field.
        return reply if reason == REVIEW_REASON else \
            {'epoch': epoch, 'state': 'error', 'reason': 'internal_error'}
    if state == 'surveyed' or fields.get('kind') == 'survey':
        from .live_survey import closed_reply      # only when a survey frame is written
        return closed_reply(reply, fields)
    if fields.get('kind') == 'scroll':
        return _scroll_reply(reply, fields)
    label = _display_label(fields.get('label'))
    if label is not None:
        reply['label'] = label          # local, ephemeral display only; never logged
    for key, low, high in (('amount', 0, MAX_AMOUNT), ('previous', 0, MAX_AMOUNT),
                           ('row', 1, MAX_ROW), ('number', 0, MAX_NUMBER)):
        value = fields.get(key)
        if type(value) is int and low <= value <= high:
            reply[key] = value
    if fields.get('kind') in KINDS:
        reply['kind'] = fields['kind']
    reference = fields.get('reference')
    if state == 'located' and reply.get('kind') == 'locate' and isinstance(reference, str) \
            and BINDING_RE.fullmatch(reference):
        reply['reference'] = reference      # passive, one-use digest for the next locate only
    token = fields.get('token')
    if state == 'confirm' and isinstance(token, str) and TOKEN_RE.fullmatch(token):
        reply['token'] = token
    for key in ('window_frame', 'target_frame'):
        frame = _reply_frame(fields.get(key))
        if frame is not None:
            reply[key] = frame
    return reply


def _scroll_reply(reply: dict, fields: dict) -> dict:
    """A scroll frame has exactly its contract's keys, and nothing of any other kind.

    The card: token, direction, scroll_from, scroll_to and both frames. The
    verified result: direction, scroll_from and scroll_to. Anything else:
    kind and reason only. A card or result whose move is not the legal one
    for its direction is never shown as such.
    """
    reply['kind'] = 'scroll'
    state = reply['state']
    if state not in ('confirm', 'verified'):
        return reply
    direction, start, to = fields.get('direction'), fields.get('scroll_from'), fields.get('scroll_to')
    if not live_scroll.legal_move(direction, start, to):
        if state == 'verified':
            reply.update(state='unknown', reason='dispatch_unknown')
        else:
            reply.update(state='error', reason='internal_error')
        return reply
    if state == 'verified':
        reply.update(direction=direction, scroll_from=start, scroll_to=to)
        return reply
    token = fields.get('token')
    frames = {key: live_scroll.int_frame(fields.get(key)) for key in ('window_frame', 'target_frame')}
    if not (isinstance(token, str) and TOKEN_RE.fullmatch(token)) or None in frames.values():
        reply.update(state='error', reason='internal_error')
        return reply
    reply.update(token=token, direction=direction, scroll_from=start, scroll_to=to, **frames)
    return reply


# ------------------------------------------------------------------ snapshot
def live_snapshot(reply, args: LiveArgs, *, scroll=False) -> tuple[str | None, dict | None, str | None]:
    """(obs_id, inner live dict, refusal) from one observe reply, strictly checked.

    ``scroll=True`` is the dedicated scroll observation only: exactly the
    contract's keys, ``complete`` false, no items, no pointer, and the
    ``scroll`` block as parsed. Any other observation carrying ``scroll`` is
    malformed: a scroll block never rides on an item snapshot.
    """
    if not isinstance(reply, dict) or reply.get('type') != 'observation':
        # macOS 27.3: the person has not allowed this app yet. Say that, not "failed".
        refused = isinstance(reply, dict) and reply.get('error') == 'app_control_not_allowed'
        return None, None, 'app_control_not_allowed' if refused else 'observe_failed'
    obs_id = reply.get('obs_id')
    live = reply.get('live')
    if not isinstance(obs_id, str) or not obs_id or not 0 < (_utf8_size(obs_id) or 0) <= MAX_OBS_ID_BYTES:
        return None, None, 'snapshot_malformed'
    if not isinstance(live, dict):
        return None, None, 'live_unsupported'
    if (live.get('epoch') != args.epoch or type(live.get('pid')) is not int or live['pid'] != args.pid
            or type(live.get('window_id')) is not int or live['window_id'] != args.window_id):
        return None, None, 'target_changed'
    if scroll:
        block = live_scroll.parse_block(live.get('scroll'))
        window = live_scroll.int_frame(live.get('window_frame'))
        if (set(live) != live_scroll.LIVE_KEYS or live['complete'] is not False or live['items'] != []
                or type(live['items']) is not list or block is None or window is None):
            return None, None, 'snapshot_malformed'
        return obs_id, {'epoch': live['epoch'], 'pid': live['pid'], 'window_id': live['window_id'],
                        'window_frame': window, 'complete': False, 'items': [], 'scroll': block}, None
    if 'scroll' in live:
        return None, None, 'snapshot_malformed'
    if type(live.get('complete')) is not bool or _frame(live.get('window_frame')) is None:
        return None, None, 'snapshot_malformed'
    items = live.get('items')
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        return None, None, 'snapshot_malformed'
    seen = set()
    for item in items:
        if not _item_ok(item) or item['index'] in seen:
            return None, None, 'snapshot_malformed'
        seen.add(item['index'])
    return obs_id, live, None


def _item_ok(item) -> bool:
    if not isinstance(item, dict):
        return False
    if type(item.get('index')) is not int or not 0 <= item['index'] < 1_000_000:
        return False
    for key in ('role', 'label', 'identifier', 'binding', 'value'):
        if not isinstance(item.get(key), str) or len(item[key]) > 1024:
            return False
    if item['binding'] and not BINDING_RE.fullmatch(item['binding']):
        return False
    if type(item.get('focused')) is not bool or type(item.get('enabled')) is not bool:
        return False
    return _frame(item.get('frame')) is not None


def _by_index(live: dict, index) -> dict | None:
    return next((item for item in live['items'] if item['index'] == index), None)


def _target_visible(live: dict, item: dict) -> bool:
    """Inside the window and no thinner than the overlay's ring, as live_screen judges it."""
    from .live_screen import FRAME_TOLERANCE, MIN_TARGET_SIDE
    frame, window = _frame(item['frame']), _frame(live['window_frame'])
    if frame is None or window is None:
        return False
    x, y, w, h = frame
    return (w >= MIN_TARGET_SIDE and h >= MIN_TARGET_SIDE
            and x >= window[0] - FRAME_TOLERANCE and y >= window[1] - FRAME_TOLERANCE
            and x + w <= window[0] + window[2] + FRAME_TOLERANCE
            and y + h <= window[1] + window[3] + FRAME_TOLERANCE)


def _identifier_unique(live: dict, identifier: str) -> bool:
    return bool(identifier) and sum(1 for item in live['items'] if item['identifier'] == identifier) == 1


def amount_field_problem(live: dict, item: dict | None) -> str | None:
    """Why this element may not receive a spoken amount, or None."""
    if item is None:
        return 'target_not_found'
    if item['role'] != 'AXTextField' or not item['enabled'] or not BINDING_RE.fullmatch(item['binding']):
        return 'target_not_eligible'
    if not is_amount_label(item['label']):     # the helper's rule, canonically (NFC/NFD alike)
        return 'target_not_eligible'
    if not _identifier_unique(live, item['identifier']) or item['identifier'] != item['identifier'].strip():
        return 'target_ambiguous'
    if item['value'] and not (item['value'].isascii() and AMOUNT_VALUE_RE.fullmatch(item['value'])):
        return 'target_not_eligible'
    return None


def submit_problem(live: dict, item: dict | None, bundle: str) -> tuple[str | None, dict | None]:
    """(refusal, paired amount field): the loopback expense fixture in Safari only.

    The helper separately requires the web area's exact loopback fixture origin
    before it binds a submit button; this is the runtime's own narrower check.
    """
    if bundle not in SUBMIT_BUNDLES:
        return 'submit_not_supported', None
    if item is None:
        return 'target_not_found', None
    if item['role'] != 'AXButton' or not item['enabled'] or not BINDING_RE.fullmatch(item['binding']):
        return 'target_not_eligible', None
    match = SUBMIT_ID_RE.fullmatch(item['identifier'])
    if match is None or not _identifier_unique(live, item['identifier']):
        return 'submit_not_supported', None
    if not is_submit_label(item['label']):
        return 'submit_not_supported', None
    paired_id = f'haejo-live-{match.group(1)}-amount'
    pairs = [other for other in live['items'] if other['identifier'] == paired_id]
    if len(pairs) != 1:
        return 'submit_not_supported', None
    pair = pairs[0]
    if amount_field_problem(live, pair) is not None or not pair['value'] or int(pair['value']) <= 0:
        return 'submit_not_supported', None
    return None, pair


def _reference_eligible(live: dict, item: dict) -> bool:
    """A stable, uniquely named element of a complete snapshot can be pointed back to."""
    identifier = item['identifier']
    return (live['complete'] and bool(identifier) and identifier == identifier.strip()
            and not identifier.startswith('_NS:') and _identifier_unique(live, identifier))


def reference_digest(args: LiveArgs, live: dict, item: dict) -> str | None:
    """Opaque digest of where a located element is, independent of the epoch and its bindings.

    The next directive (new epoch, new launch) may hand it back with a relative
    locate only; it re-identifies the same element in a fresh snapshot and
    authorizes nothing.
    """
    if not _reference_eligible(live, item):
        return None
    anchor = {'role': item['role'], 'identifier': item['identifier'], 'label': item['label'],
              'frame': _frame(item['frame']), 'index': item['index'], 'value': item['value'],
              'enabled': item['enabled']}
    scope = {'bundle': args.bundle, 'pid': args.pid, 'window_id': args.window_id,
             'window_frame': _frame(live['window_frame']), 'anchor': anchor}
    try:
        data = json.dumps(scope, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    except (UnicodeEncodeError, ValueError):
        return None
    return hashlib.sha256(data).hexdigest()


def policy_problem(action: dict, item: dict, *, is_submit: bool) -> str | None:
    """Standard per-step classification; Live always asks, and never for credentials."""
    from .safety import classify, merge
    line = f'{item["role"]} "{item["label"]}" #{item["identifier"]}'
    risk, why = classify(action, line, is_submit=is_submit)
    if why.startswith('credential') or why.startswith('security warning'):
        return 'sensitive_target'
    if merge(risk, 'confirm') != 'confirm':
        return 'policy_refused'
    return None


# A held final utterance tells the menu only one of these fixed codes, so the
# person knows what to say again (whole amount, which row, ...). The classifier's
# reason is a lookup key only; it is never passed on, and anything not listed
# here, including a missing or odd value, stays the generic fallback.
HOLD_REPLY_REASONS = {
    'split_number': 'malformed_amount',
    'ambiguous_unit': 'malformed_amount',
    'malformed_amount': 'malformed_amount',
    'unanchored_amount': 'row_required',
    'negated': 'negated',
    'negative_answer': 'negated',
    'incomplete_correction': 'incomplete_correction',
    'unsupported_correction': 'incomplete_correction',
    # Static, text-free classifier codes the menu explains on its own: a
    # scroll said without its fixed amount, and a number said without its kind.
    'scroll_unit_required': 'scroll_unit_required',
    'number_without_role': 'number_without_role',
    # A saved-Flow phrase whose name is still unknown after the saved names were
    # listed is said as such, not as "say it again". Exact code only. (A general
    # instruction with no local kind is not a hold at all: see _agent_review.)
    'unknown_flow': 'unknown_flow',
}

# The classifier's one code for "a sentence Live has no local kind for". Exact
# str only; every near miss, subclass or other type stays a generic hold.
AGENT_REVIEW_INTENT = 'unsupported'


def _agent_review(intent) -> bool:
    """A general instruction for the agent: a hold whose reason is exactly the code."""
    reason = getattr(intent, 'reason', None)
    return getattr(intent, 'kind', None) == 'hold' and type(reason) is str and reason == AGENT_REVIEW_INTENT


# Holds the local grammar gives for a sentence's *form*, not for its safety: a
# question mark or quotes around a command ("맨 위로 스크롤해 줘?", '"금액을 5만 원으로
# 바꿔 줘"'), a row inside a name ("두 번째 줄 제출 버튼 어디야"), a pointer with a kind
# ("이 링크 찾아 줘"). Spoken naturally these are instructions for the agent, whose
# draft the person reviews; nothing local runs for them. Exact str codes only.
AGENT_REVIEW_FORMS = frozenset({'question', 'quoted'})
AGENT_REVIEW_READS = frozenset({'row_label_unsupported', 'deictic'})
# What a question or quoted sentence may be underneath (the same classifier on the
# same words, its "?" and quotes dropped) to go to the agent. Submit, undo, a saved
# Flow, stop, and every hold (negation, amount, correction, ...) keep their local path.
AGENT_REVIEW_UNDERLYING = frozenset({'set_amount', 'scroll', 'locate', 'survey'})


def _unguarded(intent) -> bool:
    """No submit guard and no correction: the classifier's own flags, exact False only."""
    return getattr(intent, 'submit_forbidden', False) is False and getattr(intent, 'corrected', False) is False


def _bare_pointer(text) -> bool:
    """The whole utterance is one pointer word ("여기", "이거?"): nothing for an agent to do."""
    from .live_intent import _DEICTIC, _compact, _normalize
    try:
        return _compact(_normalize(text)[0]) in _DEICTIC
    except Exception:
        return True


def _form_review(intent, text, classify) -> bool:
    """A hold given only for the sentence's form, with nothing guarded: the agent reviews it."""
    reason = getattr(intent, 'reason', None)
    if getattr(intent, 'kind', None) != 'hold' or type(reason) is not str or not _unguarded(intent) \
            or type(text) is not str:
        return False
    if reason in AGENT_REVIEW_READS:
        # A bare pointer word ('deictic' alone) keeps the generic "say which" hold.
        return reason == 'row_label_unsupported' or not _bare_pointer(text)
    if reason == 'scroll_unit_required':
        # Only a bare up/down scroll, said whole with no amount ("아래로 스크롤해 줘",
        # "scroll up"), goes to the agent. Any count, unit, modifier, other word,
        # question mark, quote or symbol keeps the static scroll_unit_required hold.
        try:
            from .live_intent import _compact, _normalize
            from .live_phrases import _SCROLL_RAW
            if len(text) > 32 or not _SCROLL_RAW.fullmatch(unicodedata.normalize('NFKC', text).strip()):
                return False
            spaced, question = _normalize(text)
        except Exception:
            return False
        bare_ko = frozenset(f'{way}로스크롤{end}' for way in ('위', '아래') for end in ('해줘', '해주세요'))
        return question is False and (_compact(spaced) in bare_ko or spaced in ('scroll up', 'scroll down'))
    if reason not in AGENT_REVIEW_FORMS:
        return False
    from .live_intent import _QUESTION_MARKS, _QUOTES
    # Dropped exactly as the classifier's own normalisation drops quotes; a "?" ends a word.
    plain = _QUOTES.sub('', _QUESTION_MARKS.sub(' ', unicodedata.normalize('NFKC', text)))
    try:
        under = classify(plain, final=True)
    except Exception:
        return False
    kind = getattr(under, 'kind', None)
    return type(kind) is str and kind in AGENT_REVIEW_UNDERLYING and _unguarded(under)


class _LazyRegex:
    """An agent-review regex compiled at its first use or idle warm-up, not at startup."""

    def __init__(self, source, flags=0):
        self._source, self._regex = (source, flags), None

    def compiled(self):
        if self._regex is None:
            self._regex = re.compile(*self._source)
        return self._regex

    def __getattr__(self, name):        # search, fullmatch, sub, subn: the regex's own
        return getattr(self.compiled(), name)


# The classifier holds any sentence with joined digits ("12/22", "11:30", "2~3",
# "2026-12-21") or a foreign currency sign before it reads any words, because such a
# number is never a safe amount. An ordinary request around such a number goes to
# the agent only when a second look at number-neutral words finds nothing local:
# every digit run (with its joiners and a currency sign) becomes the one digit "1",
# the number the local grammar most readily parses, so an amount, row, rank, scroll
# or submit shape still parses as local and stays held. This look is a routing check
# only: its text is never kept, sent, acted on or parsed into an action.
NUMBER_REVIEW_HOLDS = frozenset({'split_number', 'malformed_amount'})
_NUMBER_SPAN = _LazyRegex(r'[$€¥£₩]?[0-9]+(?:\s*[^\w\s]+\s*[0-9]+)*')
# A Latin identifier glued to its number by a dash ("PR-123", "JIRA-45") is a name,
# never a minus sign: the dash is dropped for this look only. A space before the dash,
# a Hangul word or a currency code before it ("usd-100") keeps the classifier's hold.
_ID_DASH = _LazyRegex(r'(?<![A-Za-z0-9])(?!(?:usd|krw|eur|jpy|cny|gbp)[-−‐‑‒–—])([A-Za-z]{1,16})'
                      r'[-−‐‑‒–—](?=[0-9])', re.I)
# A foreign currency word right after a number ("1달러"): the classifier's own words.
# Such an utterance goes on only as a price question ("환율 1달러 얼마야", or with "?"),
# never with a write or money-moving verb.
_CURRENCY_WORD = _LazyRegex(r'(?<=1)\s*(?:달러|불|엔|유로|위안|파운드|usd|krw|dollars?)(?![a-z])', re.I)
_MONEY_MOVE = _LazyRegex(r'송금|이체|입금|출금|결제|충전|보내|구매|구입|(?<![a-z])(?:send|transfer|pay|buy)(?![a-z])')
# Money said with a number (won and its units), an amount field, or a currency
# sign with a write verb is money entry: never handed on, whatever else is said.
_MONEY_NUMBER = _LazyRegex(r'[0-9일이삼사오육칠팔구십백천만억]\s*원|[0-9]\s*(?:[십백천만억]|won(?![a-z]))')
_AMOUNT_FIELD = _LazyRegex(r'금액|가격|액수|(?<![a-z])(?:amount|price)s?(?![a-z])')
_CURRENCY_SIGN = _LazyRegex(r'[$€¥£₩]')
_WRITE_VERB = _LazyRegex(r'바꿔|변경|수정|입력|넣어|적어|맞춰|(?<![a-z])(?:change|set|enter|put|type|fill|update)(?![a-z])')
_LOCAL_WORD = _LazyRegex(r'스크롤|제출|(?<![a-z])(?:scroll|submit)')


def _plain_locate(intent) -> bool:
    """A locate by a spoken name only: no row, rank, kind, position, pointer or relative."""
    query = getattr(intent, 'query', None)
    role, position = getattr(intent, 'role', ''), getattr(intent, 'position', '')
    return (getattr(intent, 'kind', None) == 'locate' and getattr(intent, 'row', None) is None
            and getattr(intent, 'ordinal', None) is None and getattr(intent, 'relative', False) is False
            and getattr(intent, 'deictic', False) is False and type(role) is str and role == ''
            and type(position) is str and position == ''
            and type(query) is str and any(ch.isalpha() for ch in query))


def _number_review(intent, text, classify) -> bool:
    """An unguarded number-shape hold whose number-neutral words are a general request."""
    reason = getattr(intent, 'reason', None)
    if getattr(intent, 'kind', None) != 'hold' or type(reason) is not str or reason not in NUMBER_REVIEW_HOLDS \
            or not _unguarded(intent) or type(text) is not str:
        return False
    try:
        from .live_intent import (_AMOUNT, _NEGATION, _STOP, _UNDO, MAX_TEXT_CHARS, _compact,
                                  _malformed_text, _normalize, _split_corrections)
        from .live_phrases import _EN_NEGATION
        if len(text) > MAX_TEXT_CHARS or _malformed_text(text):
            return False
        plain = unicodedata.normalize('NFKC', text)
        neutral, count = _NUMBER_SPAN.subn('1', _ID_DASH.sub(r'\1', plain))
        if not count:
            return False
        neutral, currencies = _CURRENCY_WORD.subn('', neutral)
        spaced, question = _normalize(neutral)
        compact = _compact(spaced)
        if (not compact or _AMOUNT.fullmatch(compact) or _MONEY_NUMBER.search(spaced)
                or _AMOUNT_FIELD.search(spaced) or _AMOUNT_FIELD.search(compact)
                or ((_CURRENCY_SIGN.search(plain) or currencies) and _WRITE_VERB.search(spaced))
                or (currencies and (_MONEY_MOVE.search(compact) or _MONEY_MOVE.search(spaced)
                                    or not (question or '얼마' in compact)))
                or _LOCAL_WORD.search(spaced) or _NEGATION.search(compact) or _EN_NEGATION.search(spaced)
                or any(word in _STOP or word in _UNDO for word in spaced.split())
                or len(_split_corrections(spaced)) > 1):
            return False
        under = classify(neutral, final=True)
    except Exception:
        return False
    return _unguarded(under) and (_agent_review(under) or _plain_locate(under))


# The classifier's negation pattern looks for letters, not words, so a noun can hold
# its letters: "제안해" (안해), "지마켓" (지마), "이미지 마스킹" (지 + 마). A 'negated' hold
# goes to the agent only when every such match is one of three word shapes and a second
# look at the words, each look-alike syllable replaced by one inert syllable, finds a
# general request and nothing local. A real "-지 마/말-" prohibition is a form of 말다:
# its word after 지 is made only of ending syllables ("마", "마세요", "말아 줘"), so any
# other syllable ("마스킹", "마켓") marks a noun. A "안" glued after more than one
# syllable ("저장안해"), after a one-syllable adverb or pronoun ("다안해", "잘안해"), or
# said apart ("안 해") stays a negation. This look is a routing check only.
_ENDINGS = frozenset('마말아어요세셔셨쇼셈라란랍람랬래렴려십시오고자줘주게죠지까니냐든던며면서야구다기는도가았었으네나봐')
_NEGATING_ONE = frozenset('다또잘왜꼭더좀못걍막늘난넌나너전저그이걘얜쟨뭐')
_INERT = '뷁'


def _ending_word(word) -> bool:
    return bool(word) and all(ch in _ENDINGS for ch in word)


def _neutral_negation(spaced) -> str | None:
    """``spaced`` with each noun-shaped look-alike neutralised; None when there is none."""
    words, changed = spaced.split(' '), False
    out = list(words)
    for i, word in enumerate(words):
        if len(word) > 2 and word[:2] in ('지마', '지말') and not _ending_word(word[1:]):
            out[i], changed = _INERT + out[i][1:], True                     # "지마켓"
        elif len(word) > 1 and word[-1] == '지' and i + 1 < len(words) and words[i + 1][:1] in ('마', '말') \
                and not _ending_word(words[i + 1]):
            out[i], changed = out[i][:-1] + _INERT, True                     # "이미지 마스킹"
        if word[1:3] == '안해' and '가' <= word[0] <= '힣' and word[0] not in _NEGATING_ONE:
            out[i], changed = out[i][:1] + _INERT + out[i][2:], True         # "제안해"
    return ' '.join(out) if changed else None


def _hold_words(intent, reason, text):
    """The spaced words of an unguarded hold with exactly this reason; None otherwise."""
    if getattr(intent, 'kind', None) != 'hold' or getattr(intent, 'reason', None) != reason \
            or type(intent.reason) is not str or not _unguarded(intent) or type(text) is not str:
        return None
    from .live_intent import MAX_TEXT_CHARS, _malformed_text, _normalize
    if len(text) > MAX_TEXT_CHARS or _malformed_text(text):
        return None
    return _normalize(text)[0]


def _second_look(classify, spaced, neutral, negation=None, locate=False) -> bool:
    """The guards shared by the word looks, then one classify of ``neutral``.

    Numbers, money, fields, local words, write verbs, a negation left in ``negation``
    (``neutral`` by default), stop/undo words and corrections are never part of a look.
    Only a general request (or, for ``locate``, a plain spoken-name locate) goes on."""
    if neutral is None:
        return False
    try:
        from .live_intent import _NEGATION, _STOP, _UNDO, _compact, _split_corrections
        from .live_phrases import _EN_NEGATION
        compact = _compact(spaced)
        if (re.search(r'[0-9]', spaced) or _CURRENCY_SIGN.search(spaced) or _MONEY_NUMBER.search(spaced)
                or _AMOUNT_FIELD.search(spaced) or _AMOUNT_FIELD.search(compact)
                or _LOCAL_WORD.search(spaced) or _WRITE_VERB.search(spaced) or _MONEY_MOVE.search(compact)
                or _NEGATION.search(_compact(neutral if negation is None else negation))
                or _EN_NEGATION.search(spaced)
                or any(word in _STOP or word in _UNDO for word in spaced.split())
                or len(_split_corrections(spaced)) > 1):
            return False
        under = classify(neutral, final=True)
    except Exception:
        return False
    return _unguarded(under) and (_agent_review(under) or (locate and _plain_locate(under)))


# "왜 저장이 안 되지?", "이 버튼이 왜 안 돼?", "왜 실행이 안 되는지 알려줘": a person
# asking why something fails, not telling Live not to do it. A 'negated' hold goes to the
# agent only for exactly this shape: one plain subject word (an optional 이/그/저 before
# it and 이/가/은/는 after), "왜", then "안 돼/되" with a question ending. Any verb form in
# the subject ("왜 저장해 줘 안 돼", "왜 결제해 안 돼"), a stop or undo word as the subject
# ("왜 멈춰가 안 돼?", "왜 취소가 안 돼?"), "-지 마", a bare "안 돼" or any other word
# keeps the hold. The 안 is replaced by one inert syllable for a second look.
_WHY_END = r'(?P<no>안) ?(?:돼(?:요)?|되(?:지|죠|나|나요|니|냐|는 ?거야|는 ?거예요|는 ?걸까|는지 ?알려 ?(?:줘|주세요)))'
_WHY_SUBJECT = r'(?:(?:이|그|저) )?(?P<subject>[가-힣]{1,10}?)(?:이|가|은|는)?'
_WHY_FAILS = (_LazyRegex(_WHY_SUBJECT + r' 왜 ' + _WHY_END), _LazyRegex(r'왜 ' + _WHY_SUBJECT + ' ' + _WHY_END))
# Syllables of a verb, prohibition or request, and stop/undo stems: never the subject noun.
_WHY_NOT_NOUN = _LazyRegex(r'[해하했줘주마말않못금]|멈|그만|중지|정지|중단|스톱|되돌|취소')


def _why_neutral(spaced) -> str | None:
    """``spaced`` with the 안 of a plain "why does X not work" question made inert; else None."""
    from .live_intent import _DEICTIC, DEICTIC_QUERIES
    m = _WHY_FAILS[0].fullmatch(spaced) or _WHY_FAILS[1].fullmatch(spaced)
    if m is None:
        return None
    subject = m.group('subject')
    if _WHY_NOT_NOUN.search(subject) or subject in _DEICTIC or subject in DEICTIC_QUERIES:
        return None
    return spaced[:m.start('no')] + _INERT + spaced[m.end('no'):]


def _negation_review(intent, text, classify) -> bool:
    """An unguarded 'negated' hold whose only negation letters sit inside nouns, or that is
    only a "why does X not work" question. Each look is tried on its own."""
    try:
        spaced = _hold_words(intent, 'negated', text)
        if spaced is None:
            return False
        noun = _neutral_negation(spaced)
    except Exception:
        return False
    if _second_look(classify, spaced, noun):
        return True
    try:
        why = _why_neutral(spaced)
    except Exception:
        return False
    return _second_look(classify, spaced, why)


# Two caption words are also everyday nouns: "구독" right before a list noun ("유튜브
# 구독 목록 정리해 줘") and "알림 설정" right before an open verb ("알림설정 열어 줘"). A
# 'caption_artifact' hold goes to the agent only when the whole utterance is one direct
# request of this shape (an optional leading word, the noun, one read/open verb and a
# request ending; a bare noun or any second clause keeps the hold), exactly one such span
# is found and replaced by inert syllables, no caption mark is left ("구독과 좋아요",
# "구독해 줘", "구독 알림 설정", brackets, "[음악]", "시청해 주셔서") and the words are a
# general request or a plain spoken-name locate with nothing local. Routing check only.
_CAPTION_NOUNS = (
    _LazyRegex(r'(?<!\S)구독(?= ?(?:목록|리스트|채널|내역|페이지|메뉴|탭)(?:을|를|이|가|은|는|에|의)?(?: |$))'),
    _LazyRegex(r'(?<!\S)알림(?= ?설정(?:을|를|으로|창|화면|페이지|메뉴)? ?(?:열어|보여|들어가))'),
)
_CAPTION_ASK = _LazyRegex(
    r'(?:[가-힣a-z]{1,10} )?(?:'
    r'구독 ?(?:목록|리스트|채널|내역|페이지|메뉴|탭)(?:을|를)? (?:좀 )?(?:정리해|확인해|보여|열어|찾아)'
    r'|알림 ?설정(?:을|를|으로|창|화면|페이지|메뉴)? ?(?:좀 )?(?:열어|보여|들어가)'
    r') ?(?:줘|주세요|줄래|줄래요)')
# Outro words a caption line carries with these nouns: never part of this look.
_CAPTION_OUTRO = _LazyRegex(r'좋아요|시청|감사|부탁|눌러|자막')
_REVIEW_REGEXES = (_NUMBER_SPAN, _ID_DASH, _CURRENCY_WORD, _MONEY_MOVE, _MONEY_NUMBER, _AMOUNT_FIELD,
                   _CURRENCY_SIGN, _WRITE_VERB, _LOCAL_WORD, *_WHY_FAILS, _WHY_NOT_NOUN, *_CAPTION_NOUNS,
                   _CAPTION_ASK, _CAPTION_OUTRO)


def _caption_review(intent, text, classify) -> bool:
    """One direct request about a plain noun: an unguarded 'caption_artifact' hold, or the
    plain spoken-name locate the classifier gives "구독 목록 보여줘". Other finds stay local."""
    try:
        from .live_intent import _CAPTION, _compact, _normalize
        if _plain_locate(intent) and _unguarded(intent) and type(text) is str:
            spaced = _normalize(text)[0]
            if '찾아' in spaced:
                return False        # "구독 목록 찾아 줘" names a control: found on screen
        else:
            spaced = _hold_words(intent, 'caption_artifact', text)
        if spaced is None or not _CAPTION_ASK.fullmatch(spaced) or _CAPTION_OUTRO.search(_compact(spaced)):
            return False
        neutral, found = spaced, 0
        for noun in _CAPTION_NOUNS:
            neutral, count = noun.subn(_INERT * 2, neutral)
            found += count
        if found != 1 or _CAPTION.search(_compact(neutral)):
            return False
    except Exception:
        return False
    return _second_look(classify, spaced, neutral, negation=spaced, locate=True)


def _flow_phrase(text) -> bool:
    """A saved-Flow phrase the classifier could not read ("식비-수정 플로우 실행해 줘")."""
    from .live_intent import _FLOW, _compact, _normalize
    try:
        return bool(_FLOW.fullmatch(_compact(_normalize(text)[0])))
    except Exception:
        return False


def _general_review(intent) -> bool:
    """The exact general code with nothing guarded: a submit guard or correction stays held."""
    return _agent_review(intent) and _unguarded(intent)


# The agent panel's own cancel words (LiveAgentText.isStop in LiveAgentSession.swift),
# compared the same strict way: NFKC, every space dropped, trailing "." and "!" only.
# A question mark, quotes, any other word ("실행 취소", "취소 버튼 눌러 줘") never match.
AGENT_CANCEL_WORDS = frozenset({'취소', '취소해', '취소해줘', '취소해요', '취소해주세요'})


def _agent_cancel(text) -> bool:
    """The whole final is one bare cancel word the agent panel would refuse to send."""
    if type(text) is not str or len(text) > 64:
        return False
    try:
        from .live_intent import _malformed_text
        if _malformed_text(text):
            return False
        compact = ''.join(ch for ch in unicodedata.normalize('NFKC', text) if not ch.isspace())
    except Exception:
        return False
    return compact.rstrip('.!') in AGENT_CANCEL_WORDS


def _hold_reply_reason(intent) -> str:
    reason = getattr(intent, 'reason', None)
    if type(reason) is not str:
        return 'needs_clarification'
    return HOLD_REPLY_REASONS.get(reason, 'needs_clarification')


# ------------------------------------------------------------------ session
@dataclass(frozen=True)
class _Target:
    """Everything that identifies one element in one snapshot."""
    index: int
    role: str
    identifier: str
    label: str
    frame: tuple
    binding: str
    value: str

    @classmethod
    def of(cls, item: dict) -> '_Target':
        return cls(item['index'], item['role'], item['identifier'], item['label'],
                   tuple(float(v) for v in item['frame']), item['binding'], item['value'])


# A spoken name longer than the classifier ever makes (30) is not one: dropped.
MAX_SPOKEN_CHARS = 64


@dataclass(frozen=True, repr=False)
class _PreviewIntent:
    """A highlight-only request built from a partial: never carries an amount."""
    kind: str
    query: str
    row: int | None
    relative: bool
    amount: None = None
    corrected: bool = False
    submit_forbidden: bool = False
    deictic: bool = False       # pointer/focus word: never a name, never an anchor
    spoken: str = ''            # the name as said, tried first exactly as the final does
    # Control-kind locate ("두 번째 링크"), passed on as the classifier gave it; the
    # selector validates every field and the final re-resolves on a fresh look.
    role: str = ''
    ordinal: int | None = None
    position: str = ''
    role_label: str = ''
    punctuated: bool = False    # the name was written with punctuation, see ``LiveIntent.punctuated``

    def __repr__(self):
        return (f'_PreviewIntent(kind={self.kind!r}, query=<{len(self.query)} chars>, row={self.row!r}, '
                f'relative={self.relative!r}, corrected={self.corrected!r}, deictic={self.deictic!r}, '
                f'spoken=<{len(self.spoken)} chars>, role={self.role!r}, ordinal={self.ordinal!r}, '
                f'position={self.position!r}, role_label=<{len(self.role_label)} chars>, '
                f'punctuated={self.punctuated!r})')

    @staticmethod
    def kind_fields(intent, row) -> dict:
        """The partial's control-kind fields when every one is well formed, else none.

        Only a non-row, non-relative, non-pointer locate keeps a kind; anything odd
        drops it whole (the partial then previews as R2 would), so no free text
        reaches ``repr`` and no kind is ever half applied.
        """
        from .live_intent import MAX_ORDINAL, MAX_QUERY_CHARS, POSITION_CODES, ROLE_CODES
        role = getattr(intent, 'role', '')
        if type(role) is not str or role not in ROLE_CODES or row is not None \
                or getattr(intent, 'relative', False) is not False or getattr(intent, 'deictic', False) is not False:
            return {}
        ordinal = getattr(intent, 'ordinal', None)
        position = getattr(intent, 'position', '')
        label = getattr(intent, 'role_label', '')
        if (ordinal is not None and (type(ordinal) is not int or not 1 <= ordinal <= MAX_ORDINAL)) \
                or type(position) is not str or (position and position not in POSITION_CODES) \
                or type(label) is not str or len(label) > MAX_QUERY_CHARS or (label and not label.isprintable()) \
                or (ordinal is not None and position) or (label and (ordinal is not None or position)):
            return {}
        return dict(role=role, ordinal=ordinal, position=position, role_label=label)


@dataclass
class _Card:
    token: str
    kind: str
    intent: object             # the final intent, re-resolved on confirm
    target: _Target
    pair: _Target | None
    row: int | None
    amount: int
    previous: int | None
    window_frame: tuple
    expires: float
    flow: tuple | None = None  # (name, LiveFlowProposal) for a saved-Flow card

    @property
    def display(self) -> str:
        if self.flow is not None:
            return f'{self.flow[0]} · {self.target.label}'
        return (self.pair or self.target).label


@dataclass
class _ScrollCard:
    """A scroll card: the area, bar position and move shown, nothing of an amount card."""
    token: str
    direction: str
    index: int
    frame: tuple
    position: int
    binding: str
    to: int
    window_frame: tuple
    expires: float
    kind: str = 'scroll'

    def action(self) -> dict:
        return {'name': live_scroll.ACTION_NAME, 'element_index': self.index, 'to': self.to}


@dataclass(frozen=True)
class _FlowIntent:
    """The one write a saved Flow proposes, resolved like a spoken row write."""
    row: int
    amount: int
    kind: str = 'set_amount'
    query: str = ''
    corrected: bool = False
    relative: bool = False
    submit_forbidden: bool = True


def _row_of(intent):
    row = getattr(intent, 'row', None)
    return row if type(row) is int and row > 0 else None


def _same_name(label: str, query: str) -> bool:
    return same_label(label, query)


def _query_of(intent) -> str:
    query = getattr(intent, 'query', '')
    return query.strip() if isinstance(query, str) else ''


class _LeaseLost(Exception):
    """The window lease could not be yielded or re-pinned: never continue without it."""
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# Modules the first directive needs, imported one per idle step before the
# first final so speech does not wait on them: the phrase classifier first
# (every partial and final classifies, so this step is never wasted, and after
# a partial it is already loaded) and its scroll/survey patterns (live_phrases),
# then the saved-Flow modules, leaves first.
# Imports only: none of them reads a file or the environment at import, the
# Flow store is never listed or read before a Flow phrase, and store/storage
# stay out because importing store stats the package root.
_FLOW_WARM = ('live_intent', 'live_phrases', 'flow_errors', 'protocol', 'input_route', 'document_label',
              'commit_evidence', 'contract', 'flow', 'live_flow')


class _FlowWarmer:
    """Idle step for LiveChannel.receive: the next first-directive import, at most once each,
    then the next of ``regexes`` compiled.

    ``done`` once every step ran or any failed; a failure leaves
    the rest to the Flow phrase itself, which then behaves exactly as without
    warming.
    """

    def __init__(self, modules=_FLOW_WARM, importer=None, regexes=()):
        self._pending = [*modules, *regexes]
        self._import = importer
        self.done = not self._pending

    def __call__(self) -> bool:
        if self.done:
            return False
        name = self._pending.pop(0)
        try:
            if isinstance(name, _LazyRegex):
                name.compiled()
            elif self._import is None:
                # __import__, not importlib.import_module: the ordinary import
                # path, which raises the audited 'import' event.
                __import__(f'{__package__}.{name}')
            else:
                self._import(name)
        except Exception:
            self._pending.clear()
        self.done = not self._pending
        return not self.done


class LiveSession:
    """One directive. Serial: preview(s), at most one card, at most one input."""

    def __init__(self, args: LiveArgs, driver, channel, *, classify=None, select=None, clock=time.monotonic,
                 session_seconds=SESSION_SECONDS, card_seconds=CARD_SECONDS, flow_directory=None,
                 sleep=time.sleep, warm=None):
        self.args, self.driver, self.channel, self.clock = args, driver, channel, clock
        self._classify, self._select = classify, select
        self.flow_directory, self._sleep = flow_directory, sleep
        self._warm = warm           # _FlowWarmer used only before the first final, or None
        self._names = None
        self.deadline = clock() + session_seconds
        self.card_seconds = card_seconds
        self.card: _Card | None = None
        self.final_seen = False
        self.dispatched = False
        # Reference for relative *locate* only ("옆에 거"), set by a named or
        # row preview and never by a relative one, so repeating the same
        # relative words does not walk further. Never used for a mutation.
        self.anchor = None
        self._cache = None          # (taken_at, live) for previews only
        self._app_refused = False   # macOS did not allow the app during a preview
        self._pinned = True         # run_live scoped the window before the session began
        self.outcome = None         # (state, reason) of the last reply

    # -- plumbing
    def _say(self, state, reason, **fields):
        self.outcome = (state, reason)
        self.channel.send(state, reason, **fields)

    def _end(self, state, reason, **fields):
        self.card = None
        self._say(state, reason, **fields)
        return self.outcome

    def _classifier(self):
        if self._classify is None:
            from .live_intent import classify
            self._classify = classify
        return self._classify

    def _selector(self):
        if self._select is None:
            from .live_screen import select
            self._select = select
        return self._select

    def _release(self) -> bool:
        """Yield the app/window lease; the next observation re-pins first."""
        try:
            released = self.driver.release_targets()
        except Exception:
            released = None
        if not (isinstance(released, dict) and released.get('type') == 'targets_released'
                and released.get('observation_invalidated') is True):
            return False
        self._pinned = False
        return True

    def _pin(self) -> None:
        if self._pinned:
            return
        try:
            scoped = self.driver.scope_window(self.args.bundle, self.args.window_id)
        except Exception:
            scoped = None
        if not isinstance(scoped, dict) or scoped.get('type') != 'window_scope' \
                or scoped.get('window_id') != self.args.window_id:
            raise _LeaseLost('window_scope_unavailable')
        self._pinned = True

    def _observe(self, *, settle=True, scroll=False):
        """One look at the pinned window.

        ``settle=True`` (every final, card and readback look) is the driver's
        ordinary observation: the post-action settle and the few-second retry
        while the app withholds its window list. ``settle=False`` reads exactly
        once, for a best-effort partial preview or after the helper itself
        verified this epoch's write; a refusal then is reported, never waited out.
        ``scroll=True`` is the dedicated scroll look (a final or a scroll
        card's confirm): no items, only the main area's structural evidence.
        """
        self._pin()                     # never observe through a released scope
        if scroll:
            reply = self.driver.observe(self.args.bundle, unhide=False, _live_scroll=True)
            return live_snapshot(reply, self.args, scroll=True)
        if settle:
            reply = self.driver.observe(self.args.bundle, unhide=False)
        else:
            reply = self.driver.observe(self.args.bundle, unhide=False, _settle_after_action=False)
        return live_snapshot(reply, self.args)

    def _flow_names(self):
        """Saved names, listed at most once and only for a final Flow phrase."""
        if self._names is None:
            from .live_flow import live_names
            self._names = live_names(directory=self.flow_directory)
        return self._names

    def _flow_prepare(self, name, live):
        from .live_flow import prepare
        return prepare(name, self.args.bundle, live, directory=self.flow_directory)

    def _resolve(self, live, intent, anchor):
        """(candidate, snapshot item) when the selector's pick is exactly a snapshot element."""
        return self._resolve_why(live, intent, anchor)[:2]

    # A held locate may tell the menu why, from this fixed list only: the real
    # selector's static code is a lookup key, never passed on. Anything else
    # (not found, malformed, an injected selector, a failed identity recheck)
    # stays target_not_found.
    _LOCATE_REASONS = {
        'ambiguous': 'target_ambiguous',
        'rows_ambiguous': 'rows_ambiguous',
        'row_out_of_range': 'row_out_of_range',
        'incomplete_snapshot': 'snapshot_incomplete',
        'not_visible': 'not_visible',
        'no_reference': 'no_reference',
        'pointer_focus_conflict': 'pointer_focus_conflict',
        'anchor_unverified': 'reference_stale',
    }

    def _resolve_why(self, live, intent, anchor):
        """(candidate, item, refusal code or None), with one selection.

        With the real live_screen selector its ``resolve`` is asked instead
        (``select`` is exactly its first half), so a refusal carries a mapped
        code; an injected selector never does.
        """
        from .live_screen import resolve, select
        selector = self._selector()
        why = None
        try:
            if selector is select:
                candidate, code = resolve(live, intent, anchor=anchor)
                why = self._LOCATE_REASONS.get(code) if type(code) is str else None
            else:
                candidate = selector(live, intent, anchor=anchor)
        except Exception:
            return None, None, None
        if candidate is None:
            return None, None, why
        item = _by_index(live, getattr(candidate, 'index', None))
        frame = _frame(getattr(candidate, 'frame', None))
        if (item is None or frame is None or frame != _frame(item['frame'])
                or getattr(candidate, 'binding', None) != item['binding']
                or getattr(candidate, 'identifier', None) != item['identifier']
                or getattr(candidate, 'role', None) != item['role']
                or getattr(candidate, 'label', None) != item['label']):
            return None, None, None
        if not _target_visible(live, item):
            # Whatever chose it: never a target the window or the overlay cannot show.
            return None, None, None
        return candidate, item, None

    # -- loop
    def run(self) -> tuple[str, str]:
        try:
            while True:
                deadline = min(self.deadline, self.card.expires) if self.card else self.deadline
                warm = self._warm
                try:
                    if warm is not None and not warm.done and not self.final_seen and self.card is None:
                        message = self.channel.receive(deadline, clock=self.clock, idle=warm)
                    else:
                        message = self.channel.receive(deadline, clock=self.clock)
                except ChannelClosed:
                    return self._end('stopped', 'input_closed')
                except ChannelInvalid as exc:
                    return self._end('error', exc.reason)
                if message is None:
                    return self._end('stopped', 'confirmation_expired' if self.card else 'deadline')
                if self.clock() >= self.deadline:
                    return self._end('stopped', 'deadline')
                try:
                    if self._handle(message):
                        return self.outcome
                except _LeaseLost as lost:
                    # A lease that cannot be yielded or re-pinned ends the directive.
                    return self._end('error', lost.reason)
        finally:
            self.card = None
            self._cache = None
            self.anchor = None

    def _handle(self, message) -> bool:
        kind = message['type']
        if self.card is not None:
            if kind != 'confirm':
                # Speech never answers a card: anything spoken starts over.
                self._end('stopped', 'superseded')
                return True
            return self._confirm(message['token'])
        if kind == 'confirm':
            self._end('error', 'token_invalid')
            return True
        if kind == 'partial':
            if self.channel.pending():
                return False        # a newer line is waiting; preview that one
            self._preview(message['text'], message.get('reference'))
            return False
        if self.final_seen:
            self._end('error', 'unexpected_final')
            return True
        self.final_seen = True
        return self._final(message['text'], message.get('reference'))

    def _unanchored_correction(self, reference, corrected) -> bool:
        """A corrected relative locate with no named anchor this turn and no reference."""
        return corrected and self.anchor is None and reference is None

    def _relative_anchor(self, live, reference, *, corrected=False):
        """(anchor, refusal) for a relative locate: this utterance's named anchor first,
        else the previous locate's reference matched exactly once in this snapshot, else
        none (the selector then uses fresh focus/pointer). A reference that does not
        match is refused, never replaced by focus. A corrected relative ("아니, 오른쪽
        거") points back at something already found, so with neither it is refused
        too: focus is never what "no, ..." corrects. When the menu handed on the
        previous locate's reference, a correction means that one: it alone decides,
        exactly or as stale, never this turn's transient preview anchor."""
        if self._unanchored_correction(reference, corrected):
            return None, 'no_reference'
        if (self.anchor is not None and not (corrected and reference is not None)) or reference is None:
            return self.anchor, None
        matches = [item for item in live['items']
                   if secrets.compare_digest((reference_digest(self.args, live, item) or '').encode(),
                                             reference.encode())]
        if len(matches) != 1:
            return None, 'reference_stale'
        from .live_screen import Candidate
        item = matches[0]
        return Candidate(index=item['index'], role=item['role'], identifier=item['identifier'],
                         label=item['label'], frame=tuple(_frame(item['frame'])), binding=item['binding'],
                         value=item['value'], row=None, amount=None, enabled=item['enabled']), None

    # -- partial: highlight only, from a short-lived cached snapshot
    def _preview(self, text, reference=None):
        intent = self._classifier()(text, final=False)
        row, query = _row_of(intent), _query_of(intent)
        if not (intent.kind not in ('stop', 'undo', 'flow') and row is None and query
                and getattr(intent, 'relative', False) is True):
            # The anchor is the name or row the latest non-relative partial
            # showed. Any other one (blank, stop, pointer word, unfound,
            # ambiguous, unreadable) drops it before anything can fail, so a
            # final never steers by words it no longer contains. Only a
            # relative partial keeps it; the final re-verifies it anyway.
            self.anchor = None
        if intent.kind == 'stop':
            self._say('preview', 'stop_heard')
            return
        kind_fields = _PreviewIntent.kind_fields(intent, row)
        if intent.kind in ('undo', 'flow', 'scroll', 'survey') or (row is None and not query and not kind_fields):
            self._say('preview', 'listening')
            return
        relative = getattr(intent, 'relative', False) is True
        corrected = getattr(intent, 'corrected', False) is True
        # A name (not a row, relative or pointer word) resolves as the final will:
        # the name as said first ("저장하기"), so the early ring never marks "저장".
        named = row is None and not relative
        deictic = named and getattr(intent, 'deictic', False) is True
        spoken = getattr(intent, 'spoken', '')
        spoken = spoken if named and not deictic and type(spoken) is str and spoken.isprintable() \
            and 0 < len(spoken) <= MAX_SPOKEN_CHARS else ''
        wanted = _PreviewIntent('hold', '' if row is not None else query, row, relative and row is None,
                                corrected=corrected, deictic=deictic, spoken=spoken,
                                punctuated=getattr(intent, 'punctuated', False) is True, **kind_fields)
        if wanted.relative and self._unanchored_correction(reference, corrected):
            # Nothing found earlier to correct from: no highlight, and no observation for it.
            self._say('preview', 'target_not_found')
            return
        if self._app_refused:
            # Each read opens the macOS prompt again, even right after "Not Now".
            # The final reads once more, in case the person allowed the app.
            self._say('preview', 'app_control_not_allowed')
            return
        now = self.clock()
        if self._cache is None or now - self._cache[0] > PREVIEW_CACHE_SECONDS:
            # One read, no settle or window-list retry: a busy app must not hold
            # a newer final or stop behind a best-effort highlight for seconds.
            # The cache is dated from before the read, so it never outlives it.
            _, live, problem = self._observe(settle=False)
            # The highlight needs no lease: yield it at once, found or not, and
            # keep only the local cache (no authority) while the person speaks.
            if not self._release():
                raise _LeaseLost('release_failed')
            if problem is not None:
                self._cache = None
                self._app_refused = problem == 'app_control_not_allowed'
                self._say('preview', problem)
                return
            self._cache = (now, live)
        live = self._cache[1]
        anchor = None
        if wanted.relative:
            anchor, refused = self._relative_anchor(live, reference, corrected=corrected)
            if refused is not None:
                self._say('preview', 'target_not_found')
                return
        candidate, item = self._resolve(live, wanted, anchor)
        if candidate is None:
            self._say('preview', 'target_not_found')
            return
        if row is not None or (named and not deictic and (_same_name(item['label'], spoken)
                                                          or _same_name(item['label'], query))):
            # Only an element the person named (or a row) can be the reference
            # for a later relative locate; relative and pointer words never move it.
            self.anchor = candidate
        amount = getattr(intent, 'amount', None)
        amount = amount if type(amount) is int else None
        # Beside a spoken amount, the eligible field's current value (private preview only).
        previous = (int(item['value']) if amount is not None and item['value']
                    and amount_field_problem(live, item) is None else None)
        self._say('preview', 'target_preview', label=item['label'], row=getattr(candidate, 'row', None),
                  amount=amount, previous=previous,
                  target_frame=item['frame'], window_frame=live['window_frame'])

    # -- final
    def _final(self, text, reference=None) -> bool:
        intent = self._classifier()(text, final=True)
        self._cache = None
        if intent.kind == 'hold' and getattr(intent, 'reason', '') == 'unknown_flow':
            # "<이름> 플로우 실행해 줘": only now list saved names, then classify again.
            names = self._flow_names()
            if names:
                again = self._classifier()(text, final=True, flows=names)
                # A Flow phrase stays a Flow question: never handed on as a general one.
                intent = intent if _agent_review(again) else again
        elif _general_review(intent) and _agent_cancel(text):
            # A bare "취소" the agent panel would refuse anyway: Live stops here, nothing seen or sent.
            self._end('stopped', 'user_stop')
            return True
        elif _general_review(intent) and _flow_phrase(text):
            # A Flow name that cannot be said ("-") stays a Flow question, never the agent's.
            self._end('held', 'needs_clarification')
            return True
        elif _general_review(intent) or _form_review(intent, text, self._classifier()) \
                or _number_review(intent, text, self._classifier()) \
                or _negation_review(intent, text, self._classifier()) \
                or _caption_review(intent, text, self._classifier()):
            # No local kind (or only the form held it): the agent reviews it. Nothing
            # observed, offered or sent here.
            self._end(REVIEW_STATE, REVIEW_REASON)
            return True
        kind = intent.kind
        if kind == 'stop':
            self._end('stopped', 'user_stop')
            return True
        if kind == 'undo':
            self._end('held', 'undo_unsupported')
            return True
        if kind == 'flow':
            return self._offer_flow(getattr(intent, 'flow_name', ''))
        if kind == 'scroll':
            return self._offer_scroll(getattr(intent, 'scroll', None))
        if kind == 'survey':
            return self._survey(getattr(intent, 'role', None))
        if kind not in ('locate', 'set_amount', 'submit'):
            self._end('held', _hold_reply_reason(intent) if kind == 'hold' else 'needs_clarification')
            return True
        if kind == 'submit' and getattr(intent, 'submit_forbidden', False) is not False:
            self._end('held', 'submit_forbidden', kind='submit')
            return True
        if kind == 'submit' and self.args.bundle not in SUBMIT_BUNDLES:
            self._end('held', 'submit_not_supported', kind='submit')
            return True
        relative = getattr(intent, 'relative', False) is True
        if kind == 'set_amount' and _row_of(intent) is None and (relative or not _query_of(intent)):
            # A write names its field or row in the same utterance; nothing is inferred.
            self._end('held', 'row_required', kind='set_amount')
            return True
        corrected = getattr(intent, 'corrected', False) is True
        if kind == 'locate' and relative and self._unanchored_correction(reference, corrected):
            # "아니, 오른쪽 거" with nothing found earlier to correct from: never fresh focus.
            self._end('held', 'no_reference', kind='locate')
            return True
        obs_id, live, problem = self._observe()
        if problem is not None:
            self._end('error', problem)
            return True
        anchor = None
        if kind == 'locate' and relative:       # the only place a reference is consulted
            anchor, refused = self._relative_anchor(live, reference, corrected=corrected)
            if refused is not None:
                self._end('held', refused, kind='locate')
                return True
        candidate, item, why = self._resolve_why(live, intent, anchor)
        if candidate is None:
            # Only a locate says why; writes and submits keep the generic refusal.
            reason = why if kind == 'locate' and why else 'target_not_found'
            self._end('held', reason, kind=kind)
            return True
        frames = dict(target_frame=item['frame'], window_frame=live['window_frame'])
        row = getattr(candidate, 'row', None)
        if kind == 'locate':
            # A relative result hands on no reference: no chain of step-through.
            next_reference = None if relative else reference_digest(self.args, live, item)
            self._end('located', 'target_located', kind='locate', label=item['label'], row=row,
                      reference=next_reference, **frames)
            return True
        if not live['complete']:
            self._end('held', 'snapshot_incomplete', kind=kind, **frames)
            return True
        if kind == 'set_amount':
            return self._offer_amount(live, item, row, intent, frames)
        return self._offer_submit(live, item, candidate, row, intent, frames)

    def _offer_flow(self, name) -> bool:
        if not isinstance(name, str) or not name or name not in self._flow_names():
            self._end('held', 'flow_unavailable', kind='flow')
            return True
        obs_id, live, problem = self._observe()
        if problem is not None:
            self._end('error', problem)
            return True
        if not live['complete']:
            self._end('held', 'snapshot_incomplete', kind='flow')
            return True
        proposal = self._flow_prepare(name, live)
        if proposal is None:
            self._end('held', 'flow_unavailable', kind='flow')
            return True
        wanted = _FlowIntent(proposal.row, proposal.amount)
        candidate, item = self._resolve(live, wanted, None)
        # A saved Flow card always shows the field's current amount: a blank or
        # unreadable field is never offered (a spoken set_amount may still fill it).
        if (candidate is None or item['identifier'] != proposal.identifier
                or getattr(candidate, 'row', None) != proposal.row or not item['value']):
            self._end('held', 'flow_unavailable', kind='flow')
            return True
        frames = dict(target_frame=item['frame'], window_frame=live['window_frame'])
        return self._offer_amount(live, item, proposal.row, wanted, frames, flow=(name, proposal))

    # live_screen.survey's static codes; anything else is a malformed look.
    _SURVEY_REFUSALS = {
        'incomplete_snapshot': ('held', 'snapshot_incomplete'),
        'survey_none': ('held', 'survey_none'),
        'survey_order_unclear': ('held', 'survey_order_unclear'),
        'unsupported_intent': ('held', 'needs_clarification'),
    }

    def _survey(self, role) -> bool:
        """One ordinary look, counted (and one kind numbered); no card, no input, nothing kept."""
        from .live_screen import SURVEY_ROLES, survey
        if type(role) is not str or (role and role not in SURVEY_ROLES):
            self._end('held', 'needs_clarification', kind='survey')
            return True
        _, live, problem = self._observe()
        if problem is not None:
            self._end('error', problem, kind='survey')
            return True
        try:
            result, reason = survey(live, role)
        except Exception:
            result, reason = None, ''
        if result is None:
            self._end(*self._SURVEY_REFUSALS.get(reason, ('error', 'snapshot_malformed')), kind='survey')
            return True
        fields = dict(counts=dict(result.counts), ordered=list(result.ordered),
                      window_frame=list(result.window_frame))
        if result.mark_kind:
            fields.update(mark_kind=result.mark_kind, marks=[list(mark) for mark in result.marks])
        self._end('surveyed', reason, kind='survey', **fields)
        return True

    def _offer_scroll(self, direction) -> bool:
        """One dedicated scroll look; a card only for a ready area and a move that moves."""
        if type(direction) is not str or direction not in live_scroll.DIRECTIONS:
            self._end('held', 'needs_clarification', kind='scroll')
            return True
        if not live_scroll.supported(self.driver):
            # Asked before any look, so no approval is ever spent on a launcher
            # or helper that would refuse the act afterwards.
            self._end('held', 'scroll_not_supported', kind='scroll')
            return True
        _, live, problem = self._observe(scroll=True)
        if problem is not None:
            self._end('error', problem)
            return True
        block = live['scroll']
        if block['status'] != 'ready':
            self._end('held', live_scroll.refusal(block['status']), kind='scroll')
            return True
        to = live_scroll.target(direction, block['position'])
        if to is None:
            self._end('error', 'snapshot_malformed')
            return True
        if to == block['position']:
            self._end('held', live_scroll.end_reason(direction), kind='scroll')
            return True
        card = _ScrollCard(secrets.token_hex(16), direction, block['index'], tuple(block['frame']),
                           block['position'], block['binding'], to, tuple(live['window_frame']), 0.0)
        return self._offer(card, 'awaiting_scroll_confirmation', direction=direction,
                           scroll_from=card.position, scroll_to=to, target_frame=list(card.frame),
                           window_frame=list(card.window_frame))

    def _recheck_scroll(self, card, live) -> tuple[str | None, dict | None]:
        """(problem, action): the fresh area is the card's, unmoved, and the move is still the one shown."""
        block = live['scroll']
        if block['status'] != 'ready':
            return 'target_changed', None
        if (tuple(live['window_frame']) != card.window_frame or block['index'] != card.index
                or tuple(block['frame']) != card.frame or block['position'] != card.position
                or not secrets.compare_digest(block['binding'].encode(), card.binding.encode())):
            return 'target_changed', None
        if live_scroll.target(card.direction, block['position']) != card.to \
                or not live_scroll.legal_move(card.direction, block['position'], card.to):
            return 'target_changed', None
        action = card.action()
        if live_scroll.action_problem(action) is not None:
            return 'target_changed', None
        return None, action

    def _scroll_outcome(self, card, reply, obs_id) -> bool:
        """verified only on the helper's own exact receipt; never another read, never again."""
        moved = dict(direction=card.direction, scroll_from=card.position, scroll_to=card.to)
        if not isinstance(reply, dict):
            self._end('unknown', 'dispatch_unknown', kind='scroll')
            return True
        if reply.get('type') == 'error':
            if reply.get('effect') == 'not_started':
                self._end('error', 'dispatch_refused', kind='scroll')
            else:
                self._end('unknown', 'dispatch_unknown', kind='scroll')
            return True
        live = reply.get('live')
        if (reply.get('type') == 'acted' and reply.get('action') == live_scroll.ACTION_NAME
                and reply.get('obs_id') == obs_id and reply.get('unverified') is False
                and isinstance(live, dict) and set(live) == {'epoch', 'outcome', 'kind'}
                and live.get('epoch') == self.args.epoch and live.get('outcome') == 'verified'
                and live.get('kind') == 'scroll'):
            self._end('verified', 'scroll_matched', kind='scroll', **moved)
        else:
            self._end('unknown', 'dispatch_unknown', kind='scroll')
        return True

    def _offer_amount(self, live, item, row, intent, frames, *, flow=None) -> bool:
        kind = 'set_amount' if flow is None else 'flow'
        problem = amount_field_problem(live, item)
        amount = intent.amount
        if problem is None and not (type(amount) is int and 0 < amount <= MAX_AMOUNT):
            problem = 'amount_missing'
        if problem is None:
            problem = policy_problem({'name': 'set_value', 'element_index': item['index'], 'value': str(amount)},
                                     item, is_submit=False)
        if problem is not None:
            self._end('held', problem, kind=kind, row=row, **frames)
            return True
        previous = int(item['value']) if item['value'] else None
        card = _Card(secrets.token_hex(16), kind, intent, _Target.of(item), None, row, amount, previous,
                     tuple(live['window_frame']), 0.0, flow)
        if previous == amount:
            self._end('held', 'already_set', kind=kind, label=card.display, amount=amount, row=row, **frames)
            return True
        reason = 'awaiting_confirmation' if flow is None else 'awaiting_flow_confirmation'
        return self._offer(card, reason, label=card.display, amount=amount, previous=previous, row=row, **frames)

    def _offer_submit(self, live, item, candidate, row, intent, frames) -> bool:
        problem, pair = submit_problem(live, item, self.args.bundle)
        if problem is None:
            paired = int(pair['value'])
            spoken = getattr(intent, 'amount', None)
            if (spoken is not None and spoken != paired) or getattr(candidate, 'amount', None) != paired:
                problem = 'amount_mismatch'
        if problem is None:
            problem = policy_problem({'name': 'click', 'element_index': item['index']}, item, is_submit=True)
        if problem is not None:
            self._end('held', problem, kind='submit', row=row, **frames)
            return True
        card = _Card(secrets.token_hex(16), 'submit', intent, _Target.of(item), _Target.of(pair), row, paired, None,
                     tuple(live['window_frame']), 0.0)
        # The card names what is submitted: the paired amount field and its value.
        return self._offer(card, 'awaiting_demo_submit', label=pair['label'], amount=paired, row=row, **frames)

    def _offer(self, card, reason, **fields) -> bool:
        """Yield the app before the person decides; the card's clock starts now."""
        if card.kind != 'scroll' and _display_label(fields.get('label')) is None:
            # Nobody approves what the card cannot show whole.
            self._end('held', 'label_unavailable', kind=card.kind)
            return True
        if not self._release():
            self._end('error', 'release_failed')
            return True
        card.expires = self.clock() + self.card_seconds
        self.card = card
        self._say('confirm', reason, kind=card.kind, token=card.token, **fields)
        return False

    # -- confirm: consume once, re-pin, re-observe, recheck everything, send once
    def _expired(self, card) -> bool:
        now = self.clock()
        return now >= card.expires or now >= self.deadline

    def _confirm(self, token) -> bool:
        card, self.card = self.card, None
        if card is None or not secrets.compare_digest(token.encode(), card.token.encode()):
            self._end('error', 'token_invalid')
            return True
        if self._expired(card):
            self._end('stopped', 'confirmation_expired')
            return True
        try:
            self._pin()                 # released for the card: re-pin before the fresh look
        except _LeaseLost as lost:
            self._end('error', lost.reason)
            return True
        scroll = isinstance(card, _ScrollCard)
        obs_id, live, problem = self._observe(scroll=scroll)
        if problem is not None:
            self._end('error', problem)
            return True
        if self._expired(card):
            self._end('stopped', 'confirmation_expired')
            return True
        if scroll:
            problem, action = self._recheck_scroll(card, live)
            item = None
        else:
            problem, item, action = self._recheck(card, live)
        if problem is not None:
            self._end('error', problem)
            return True
        interrupted = self.channel.interrupted()
        if interrupted is not None:
            self._end('stopped', interrupted)
            return True
        if scroll:
            self.dispatched = True  # from here on, never again in this process
            try:
                reply = self.driver.act(obs_id, self.args.bundle, action, risk_class='confirm', intent_text='',
                                        approved=True, live_binding=card.binding)
            except Exception:
                reply = None
            return self._scroll_outcome(card, reply, obs_id)
        frames = dict(target_frame=item['frame'], window_frame=live['window_frame'])
        shown = dict(kind=card.kind, amount=card.amount, previous=card.previous, row=card.row,
                     label=card.display)
        self.dispatched = True      # from here on, never again in this process
        try:
            reply = self.driver.act(obs_id, self.args.bundle, action, risk_class='confirm', intent_text='',
                                    approved=True, live_binding=card.target.binding)
        except Exception:
            self._end('unknown', 'dispatch_unknown', **shown, **frames)
            return True
        if not isinstance(reply, dict) or reply.get('type') != 'acted':
            if isinstance(reply, dict) and reply.get('type') == 'error' and reply.get('effect') == 'not_started':
                self._end('error', 'dispatch_refused', **shown, **frames)
            else:
                self._end('unknown', 'dispatch_unknown', **shown, **frames)
            return True
        if card.kind == 'submit':
            # Only the fixture's own ledger can show receipt; Live never claims it.
            self._end('dispatched', 'click_delivered_unverified', **shown, **frames)
            return True
        return self._readback(card, shown, frames, fast=self._helper_verified(reply, obs_id))

    def _helper_verified(self, reply, obs_id) -> bool:
        """The helper read this epoch's one write back itself (strong, not a bare 'acted')."""
        live = reply.get('live')
        return (reply.get('action') == 'set_value' and reply.get('obs_id') == obs_id
                and reply.get('unverified') is False and isinstance(live, dict)
                and live.get('epoch') == self.args.epoch and live.get('outcome') == 'verified'
                and live.get('kind') == 'set_amount')

    def _recheck(self, card, live):
        """(problem, item, action): the same intent must pick the same element, still eligible."""
        if not live['complete']:
            return 'snapshot_incomplete', None, None
        if tuple(float(v) for v in live['window_frame']) != tuple(float(v) for v in card.window_frame):
            return 'target_changed', None, None
        candidate, item = self._resolve(live, card.intent, None)
        if candidate is None or _Target.of(item) != card.target or getattr(candidate, 'row', None) != card.row:
            return 'target_changed', None, None
        if card.kind in ('set_amount', 'flow'):
            action = {'name': 'set_value', 'element_index': item['index'], 'value': str(card.amount)}
            if amount_field_problem(live, item) is not None:
                return 'target_changed', None, None
            if card.flow is not None:
                # The saved Flow is read and validated again, against this snapshot.
                name, proposal = card.flow
                if item['identifier'] != proposal.identifier or self._flow_prepare(name, live) != proposal:
                    return 'flow_changed', None, None
            return policy_problem(action, item, is_submit=False), item, action
        action = {'name': 'click', 'element_index': item['index']}
        problem, pair = submit_problem(live, item, self.args.bundle)
        if problem is not None or _Target.of(pair) != card.pair or int(pair['value']) != card.amount \
                or getattr(candidate, 'amount', None) != card.amount:
            return 'target_changed', None, None
        return policy_problem(action, item, is_submit=True), item, action

    def _readback(self, card, shown, frames, *, fast=False) -> bool:
        """verified only for the same unique eligible field now holding exactly the value.

        After the helper's own verified readback the first read is immediate and
        only the read (never the input) is repeated, a bounded few times. Otherwise
        one ordinary settled observation decides.
        """
        for attempt in range(READBACK_READS if fast else 1):
            if attempt:
                self._sleep(READBACK_GAP_SECONDS)
            state, reason = self._read_once(card, settle=not fast)
            if state == 'verified':
                break
        self._end(state, reason, **shown, **frames)
        return True

    def _read_once(self, card, *, settle):
        try:
            _, live, problem = self._observe(settle=settle)
        except Exception:
            return 'dispatched', 'readback_unavailable'
        if problem is not None or live is None:
            return 'dispatched', 'readback_unavailable'
        if not live['complete']:
            return 'dispatched', 'readback_uncertain'
        matches = [item for item in live['items'] if item['identifier'] == card.target.identifier]
        same = (len(matches) == 1 and matches[0]['index'] == card.target.index
                and matches[0]['role'] == card.target.role and matches[0]['label'] == card.target.label
                and amount_field_problem(live, matches[0]) is None)
        if not same:
            return 'dispatched', 'readback_uncertain'
        if matches[0]['value'] == str(card.amount):
            return 'verified', 'value_matched'
        return 'dispatched', 'readback_mismatch'


# ------------------------------------------------------------------ entry
def _release(driver):
    try:
        release = getattr(driver, 'release_targets', None)
        if release is not None:
            release()
    except Exception:
        pass


class _TerminalLast:
    """Channel adapter for the real connection: the terminal reply goes out last.

    Previews and confirm cards are written at once. The first terminal reply is
    validated and held; ``flush`` writes it once, after the helper lease is
    released and the task result recorded, because the menu closes the
    connection (and the launcher revokes the helper) on a terminal frame.
    Later terminal replies are dropped: one directive, one terminal frame.
    """

    IMMEDIATE = ('preview', 'confirm')

    def __init__(self, channel):
        self._channel = channel
        self._held = None
        self._terminal = False

    def __getattr__(self, name):
        return getattr(self._channel, name)

    def send(self, state, reason, **fields):
        if state in self.IMMEDIATE:
            return self._channel.send(state, reason, **fields)
        make_reply(self._channel.epoch, state, reason, **fields)   # refuse a bad frame now
        if self._terminal:
            return False
        self._terminal = True
        self._held = (state, reason, fields)
        return True

    def flush(self):
        held, self._held = self._held, None
        if held is None:
            return False
        state, reason, fields = held
        return self._channel.send(state, reason, **fields)


def run_live(argv, *, environ=None, make_driver=None, preflight=None, read_fd=0, write_fd=1,
             classify=None, select=None, platform=None, log=None, flow_directory=None) -> int:
    """Validate, preflight, connect, scope, run one directive. Returns an exit code.

    Order on the way out: release the helper lease, record the task result,
    then write the single terminal reply.
    """
    args, refused = parse_args(argv, environ)
    if args is None:
        _record(log, 'failed', refused)
        return 2
    channel = _TerminalLast(LiveChannel(read_fd, write_fd, args.epoch))
    driver = [None]
    try:
        return _run_connected(args, channel, driver, make_driver=make_driver,
                              preflight=preflight, classify=classify, select=select,
                              platform=platform, log=log, flow_directory=flow_directory)
    finally:
        if driver[0] is not None:
            _release(driver[0])
        channel.flush()


def _run_connected(args, channel, holder, *, make_driver, preflight, classify, select,
                   platform, log, flow_directory) -> int:
    if (platform or sys.platform) != 'darwin':
        channel.send('error', 'unsupported_platform')
        _record(log, 'failed', 'unsupported_platform', args.bundle)
        return 2
    try:
        if preflight is None:
            from .session import preflight
        verdict = preflight().get('verdict')
    except Exception:
        verdict = None
    if verdict != 'ready':
        reason = 'session_locked' if verdict == 'session_locked' else 'session_unknown'
        channel.send('error', reason)
        _record(log, 'failed', reason, args.bundle)
        return 1
    driver = session = None
    try:
        from .helper import HelperUnavailable, HelperLeaseRefused
        try:
            if make_driver is None:
                # The CLI's own factory (haejo.cli re-exports it), without
                # loading the agent and Flow layers haejo.cli imports.
                from ._driver_factory import _make_driver as make_driver
            driver = holder[0] = make_driver(['--helper'])
        except HelperLeaseRefused as exc:
            channel.send('error', exc.code)
            _record(log, 'failed', exc.code, args.bundle)
            return 2
        except HelperUnavailable:
            channel.send('error', 'helper_unavailable')
            _record(log, 'failed', 'helper_unavailable', args.bundle)
            return 2
        scoped = driver.scope_window(args.bundle, args.window_id)
        if not isinstance(scoped, dict) or scoped.get('type') != 'window_scope' \
                or scoped.get('window_id') != args.window_id:
            channel.send('error', 'window_scope_unavailable')
            _record(log, 'failed', 'window_scope_unavailable', args.bundle)
            return 2
        # Before any speech: load the policy check every card runs, so the
        # card after release never waits on it. Saved-Flow modules load while
        # the speech pipe is quiet before the first final, or else when a Flow
        # is actually requested; the Flow store is read only for a Flow phrase.
        from . import safety  # noqa: F401
        session = LiveSession(args, driver, channel, classify=classify, select=select,
                              flow_directory=flow_directory, warm=_FlowWarmer(regexes=_REVIEW_REGEXES))
        state, reason = session.run()
        ok = state in ('preview', 'located', 'confirm', 'held', 'stopped', 'verified', 'dispatched', 'surveyed',
                       REVIEW_STATE)
        stage = 'dispatch' if session.dispatched else 'live'
        if state == REVIEW_STATE:
            # Waiting for the agent: not done, failed, held or sent. No error code.
            _record(log, REVIEW_STATE, None, args.bundle, stage=stage)
        elif state == 'held':
            # A hold did nothing: never recorded as done. Its code only from the fixed list.
            _record(log, 'held', held_log_error(reason), args.bundle, stage=stage)
        elif state == 'stopped':
            _record(log, 'stopped', None, args.bundle, stage=stage)
        else:
            _record(log, 'done' if ok else 'failed', None if ok else reason, args.bundle, stage=stage)
        return 0 if ok else 1
    except Exception:
        # No traceback: exception text can carry screen or spoken content.
        if session is not None and session.dispatched:
            # Input may have landed: never an outcome that invites a retry.
            channel.send('unknown', 'dispatch_unknown')
            _record(log, 'failed', 'dispatch_unknown', args.bundle, stage='dispatch')
        else:
            channel.send('error', 'internal_error')
            _record(log, 'failed', 'live_internal_error', args.bundle)
        return 1


# Every code this runtime itself ends a directive 'held' with. The task result
# names a hold only from this list; anything else (an injected selector's or
# helper's value, even a valid-looking code) is recorded as the generic one.
LIVE_HELD_ERRORS = frozenset(set(HOLD_REPLY_REASONS.values()) | {
    'needs_clarification', 'undo_unsupported', 'submit_forbidden', 'submit_not_supported', 'row_required',
    'no_reference', 'reference_stale', 'target_not_found', 'target_ambiguous', 'target_not_eligible',
    'rows_ambiguous', 'row_out_of_range', 'snapshot_incomplete', 'not_visible', 'pointer_focus_conflict',
    'flow_unavailable', 'survey_none', 'survey_order_unclear', 'scroll_not_supported', 'scroll_incomplete',
    'already_at_top', 'already_at_bottom', 'amount_missing', 'amount_mismatch', 'sensitive_target',
    'policy_refused', 'already_set', 'label_unavailable',
} | {f'scroll_area_{status}' for status in ('none', 'ambiguous', 'nested', 'covered', 'unreadable', 'not_front')})
HELD_LOG_FALLBACK = 'live_held'


def held_log_error(reason) -> str:
    """The task result's code for a held directive: listed exactly, else the generic one."""
    if type(reason) is str and reason in LIVE_HELD_ERRORS:
        return reason
    return HELD_LOG_FALLBACK


def _record(log, status, error, target=None, *, stage='live'):
    if log is None:
        return
    result = {'status': status, 'stage': stage}
    if error:
        result['error'] = error
    if target:
        result['target'] = target
    try:
        log.task_result(result)
    except Exception:
        pass                # a log failure never changes or repeats the outcome


def cli_main(argv) -> int:
    """``haejo live …`` — its own access log, no task binding, no other flags."""
    from .access_log import AccessLog, current
    log = AccessLog('live')
    token = current.set(log)
    code = 1
    try:
        code = run_live(list(argv), log=log)
        return code
    finally:
        current.reset(token)
        log.finish(code)
        log.close()
