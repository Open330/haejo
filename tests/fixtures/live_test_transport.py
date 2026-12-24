"""Test-only simulated launcher+helper end of the Haejo Live private channel.

`SimulatedHelper` owns one end of a socketpair and answers the ordinary L2
frames a live Python child may send (ping, observe, act, release_targets) the
way the vetted launcher+helper pair is specified to:

  * every targeted frame names the pinned bundle and window (window_scope_id);
  * at most one act per connection, only the two live action shapes, with a
    top-level 64-hex `live_binding` recomputed here from the CURRENT scene and
    the latest observation id — a mismatch is refused with effect not_started;
  * anything else is recorded as a violation and refused.

`ExpenseScene` renders the in-memory `Ledger` of tests/fixtures/
live_expense_server.py (no HTTP, no browser) as a `live` snapshot with real
labels, identifiers and indexes, plus a small formatting toolbar. Effects of
an accepted act go to that ledger on its "simulated" channel, so tests judge
outcomes by the independent ledger, never by Haejo's reply.

Nothing here touches a real app, screen, microphone, launcher or network.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import threading

try:
    from tests.fixtures.live_expense_server import KEYS, ROWS, Ledger, amount_id, submit_id
except ImportError:
    from fixtures.live_expense_server import KEYS, ROWS, Ledger, amount_id, submit_id

BUNDLE = 'com.example.HaejoLiveExpense'
# Live submits only in Safari; this is still the simulated channel, never a real Safari run.
SIMULATED_SAFARI = 'com.apple.Safari'
PID = 4321
WINDOW = 9876
WINDOW_FRAME = [0.0, 0.0, 800.0, 600.0]
CAPABILITIES = sorted({
    'observe', 'act', 'probe', 'selection', 'effect', 'action.click.deadline_uptime',
    'expect.role', 'expect.label', 'expect.attribute', 'expect.enabled', 'expect.no_modal',
    'expect.selection', 'session.window_scope', 'session.release_targets'})
TOOLBAR = (('굵게', 'format-bold', [20.0, 40.0, 32.0, 24.0]),
           ('기울임', 'format-italic', [60.0, 40.0, 32.0, 24.0]),
           ('밑줄', 'format-underline', [100.0, 40.0, 32.0, 24.0]))
_HEX64 = re.compile(r'[0-9a-f]{64}')
_DIGITS = re.compile(r'[1-9][0-9]{0,11}')


class ExpenseScene:
    """The expense ledger as the helper would see it in one pinned window."""

    def __init__(self, ledger: Ledger | None = None):
        self.ledger = ledger or Ledger()
        self.labels = {key: label for key, label, _ in ROWS}
        self.focused = None     # identifier of the one focused element, if any

    def value(self, key):
        return self.ledger.last[key]

    def items(self):
        """(item dict, meta) pairs; meta names the fixture role of the element."""
        out = []
        for label, identifier, frame in TOOLBAR:
            out.append(({'role': 'AXButton', 'label': label, 'identifier': identifier, 'frame': frame,
                         'focused': False, 'enabled': True, 'value': ''}, ('toolbar', identifier)))
        # Only the helper's usable roles appear (no AXStaticText such as the row status).
        for position, key in enumerate(self.ledger.order, start=1):
            y = 100.0 + 50.0 * position
            out.append(({'role': 'AXTextField', 'label': self.labels[key], 'identifier': amount_id(key),
                         'frame': [300.0, y, 160.0, 28.0], 'focused': False, 'enabled': True,
                         'value': self.value(key)}, ('amount', key)))
            out.append(({'role': 'AXButton', 'label': '제출', 'identifier': submit_id(key),
                         'frame': [480.0, y, 80.0, 28.0], 'focused': False, 'enabled': True,
                         'value': ''}, ('submit', key)))
        for index, (item, meta) in enumerate(out):
            item['index'] = index
            item['focused'] = item['identifier'] == self.focused
            item['binding'] = self._binding(item, meta) if meta[0] in ('amount', 'submit') else ''
        return out

    def _binding(self, item, meta):
        related = self.value(meta[1]) if meta[0] == 'submit' else ''
        material = [BUNDLE, PID, WINDOW, item['index'], item['role'], item['identifier'], item['label'],
                    item['frame'], item['value'], related]
        return hashlib.sha256(json.dumps(material, ensure_ascii=False).encode()).hexdigest()

    def live(self, epoch, *, pid=PID, window=WINDOW, complete=True):
        return {'epoch': epoch, 'pid': pid, 'window_id': window, 'window_frame': list(WINDOW_FRAME),
                'complete': complete, 'items': [item for item, _ in self.items()]}

    def element(self, *, identifier):
        return next(item for item, _ in self.items() if item['identifier'] == identifier)


class SimulatedHelper:
    """Strict peer for one live connection. Start with `start()`, inspect after `close()`."""

    ACT_KEYS = {'type', 'obs_id', 'target', 'action', 'live_binding', 'window_scope_id'}

    def __init__(self, scene: ExpenseScene, epoch: str, *, pid=PID, window=WINDOW, bundle=BUNDLE):
        self.scene, self.epoch, self.bundle = scene, epoch, bundle
        self.reported_pid, self.reported_window = pid, window
        self.python_end, self._end = socket.socketpair()
        self.frames: list[dict] = []      # every frame Python sent, in order
        self.raw: list[str] = []          # the same, as received bytes
        self.sent_replies: list[dict] = []  # every reply this end wrote back
        self.violations: list[str] = []
        self.leased = False
        self.lease_log: list[tuple[str, bool]] = []
        self.latest_obs = None
        self.acts = 0
        self.before_act = None            # callable(helper) -> reply dict | 'disconnect' | None
        self.after_act_reply = None       # replace the acted reply (e.g. an unknown effect)
        self._count = 0
        self._thread = threading.Thread(target=self._serve, name='live-sim-helper', daemon=True)

    @property
    def fd(self):
        return self.python_end.fileno()

    def start(self):
        self._thread.start()
        return self

    def close(self):
        # shutdown wakes the blocked reader; close alone does not on macOS.
        try:
            self._end.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._thread.join(5)
        for sock in (self._end, self.python_end):
            try:
                sock.close()
            except OSError:
                pass

    def frames_of(self, kind):
        return [f for f in self.frames if f.get('type') == kind]

    def _violate(self, why):
        self.violations.append(why)
        return {'type': 'error', 'error': 'refused_by_test_transport', 'effect': 'not_started'}

    def _serve(self):
        try:
            stream = self._end.makefile('rwb')
            for line in stream:
                text = line.decode('utf-8')
                self.raw.append(text)
                try:
                    frame = json.loads(text)
                except ValueError:
                    self.violations.append('malformed_frame')
                    return
                self.frames.append(frame)
                reply = self._answer(frame)
                if reply == 'disconnect':
                    self._end.shutdown(socket.SHUT_RDWR)
                    return
                self.sent_replies.append(reply)
                stream.write((json.dumps(reply, ensure_ascii=False) + '\n').encode())
                stream.flush()
        except (OSError, ValueError):
            pass

    def _answer(self, frame):
        kind = frame.get('type')
        if 'live_epoch' in frame or 'live_pid' in frame:
            return self._violate('python_sent_launcher_fields')
        if kind == 'ping':
            if set(frame) != {'type'}:
                return self._violate('ping_fields')
            return {'type': 'pong', 'trusted': True, 'capabilities': CAPABILITIES}
        if kind == 'release_targets':
            if set(frame) != {'type'}:
                return self._violate('release_fields')
            self._lease(False, 'release')
            self.latest_obs = None
            return {'type': 'targets_released', 'observation_invalidated': True}
        if kind == 'observe':
            return self._observe(frame)
        if kind == 'act':
            return self._act(frame)
        return self._violate(f'unexpected_type_{kind if isinstance(kind, str) and kind.isascii() else "x"}'[:60])

    def _lease(self, value, why):
        self.leased = value
        self.lease_log.append((why, value))

    def _scoped(self, frame):
        return frame.get('target') == self.bundle and frame.get('window_scope_id') == WINDOW \
            and type(frame.get('window_scope_id')) is int

    def _observe(self, frame):
        if set(frame) != {'type', 'target', 'require_window', 'window_scope_id'} \
                or frame.get('require_window') is not True or not self._scoped(frame):
            return self._violate('observe_shape')
        self._count += 1
        self.latest_obs = f'obs-{self._count}'
        self._lease(True, 'observe')
        live = self.scene.live(self.epoch, pid=self.reported_pid, window=self.reported_window)
        tree = hashlib.sha256(json.dumps(live['items'], ensure_ascii=False).encode()).hexdigest()
        return {'type': 'observation', 'obs_id': self.latest_obs, 'tree': tree, 'live': live}

    def _act(self, frame):
        keys = set(frame)
        action = frame.get('action')
        if keys - {'click_deadline_uptime'} != self.ACT_KEYS or not self._scoped(frame):
            return self._violate('act_shape')
        if isinstance(action, dict) and action.get('name') == 'click':
            if type(frame.get('click_deadline_uptime')) not in (int, float):
                return self._violate('click_deadline')
        elif 'click_deadline_uptime' in keys:
            return self._violate('act_shape')
        self.acts += 1
        if self.acts > 1:
            return self._violate('second_act_on_connection')
        if not isinstance(frame.get('live_binding'), str) or not _HEX64.fullmatch(frame['live_binding']):
            return self._violate('live_binding_shape')
        if not isinstance(action, dict) or type(action.get('element_index')) is not int:
            return self._violate('action_shape')
        if action.get('name') == 'set_value':
            if set(action) != {'name', 'element_index', 'value'} or not isinstance(action['value'], str) \
                    or not action['value'].isascii() or not _DIGITS.fullmatch(action['value']):
                return self._violate('set_value_shape')
        elif action.get('name') != 'click' or set(action) != {'name', 'element_index'}:
            return self._violate('action_shape')
        if self.latest_obs is None or frame['obs_id'] != self.latest_obs or not self.leased:
            return {'type': 'error', 'error': 'stale_observation', 'effect': 'not_started'}
        if self.before_act is not None:
            early = self.before_act(self)
            if early is not None:
                return early
        # The helper's own recheck immediately before input: fresh target, same binding.
        current = {item['index']: (item, meta) for item, meta in self.scene.items()}
        found = current.get(action['element_index'])
        if found is None or found[0]['binding'] != frame['live_binding'] or not found[0]['binding']:
            return {'type': 'error', 'error': 'live_binding_stale', 'effect': 'not_started'}
        item, (role, key) = found
        if action['name'] == 'set_value':
            if role != 'amount':
                return self._violate('set_value_target')
            self.scene.ledger.add_input('simulated', key, action['value'], False)
        else:
            if role != 'submit':
                return self._violate('click_target')
            self.scene.ledger.add_submission('simulated', key, self.scene.value(key), False)
        self.latest_obs = None
        return self.after_act_reply or {'type': 'acted'}


__all__ = ['BUNDLE', 'SIMULATED_SAFARI', 'PID', 'WINDOW', 'KEYS', 'ExpenseScene', 'SimulatedHelper']
