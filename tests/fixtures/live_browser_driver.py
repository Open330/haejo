"""TEST-ONLY stand-ins that join the real Haejo Live Python session to a headless page.

`DomDriver` plays the launcher+helper pair for `haejo.live_runtime.LiveSession`
against the loopback expense page in a Playwright headless browser. It is NOT
the Swift helper, NOT Accessibility, NOT Safari, and proves nothing about them:
  * observe reads the rendered DOM with one fixed read-only script: rendered
    inputs and buttons with their aria label, id, bounding box, focus, enabled
    state and value. Elements without a layout box (display:none) are absent,
    as they would be from an AX tree.
  * bindings hash the scope (bundle, pid, window, exact page URL, document
    time origin), the element (index, role, id, label, frame, own value) and,
    for a submit button, its paired amount value.
  * act: at most one per driver, only on the latest leased observation, only
    with that observation's binding for the index, and only after a fresh DOM
    read still yields the same binding at that index. Then exactly one
    Playwright `fill` (amount field) or `click` (submit button) on the element
    mapped from the snapshot index. No retries, keys, coordinates or scripts.
  * release_targets drops the lease and the observation; scope_window re-pins.

`MenuChannel` is the real `LiveChannel` over OS pipes. It plays the menu app:
writes speech lines and, from a callback, the card button's confirm line.
Receipt is judged only by the fixture server's ledger.
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from haejo.live_runtime import LiveChannel

SIMULATED_BUNDLE = 'com.apple.Safari'   # the runtime submits only for this bundle id; this is NOT Safari
SIMULATED_PID = 4242
SIMULATED_WINDOW = 7
_ACTIONABLE_ID = re.compile(r'haejo-live-([a-z0-9]{1,32})-(amount|submit)')
_DIGITS = re.compile(r'[0-9]{1,12}')
_AMOUNT_WORDS = ('금액', 'amount')

# Read-only: no event, no write, no network.
_READ_DOM = '''() => {
  const items = [];
  for (const el of document.querySelectorAll('input, button')) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    items.push({tag: el.tagName, id: el.id || '', label: (el.getAttribute('aria-label') || el.textContent || '').trim(),
                frame: [r.x, r.y, r.width, r.height], focused: document.activeElement === el,
                enabled: !el.disabled, value: el.tagName === 'INPUT' ? el.value : ''});
  }
  return {url: location.href, origin: performance.timeOrigin, ready: document.readyState,
          width: innerWidth, height: innerHeight, items};
}'''


class DomDriver:
    def __init__(self, page, page_url, epoch, *, bundle=SIMULATED_BUNDLE, pid=SIMULATED_PID,
                 window=SIMULATED_WINDOW):
        self.page, self.page_url, self.epoch = page, page_url, epoch
        self.bundle, self.pid, self.window = bundle, pid, window
        self.calls: list[str] = []        # frame types only, never content
        self.acts = 0
        self.leased = False
        self.latest = None                # (obs_id, {index: binding})
        self.before_act = None            # test hook, runs after the checks on the old snapshot
        self._count = 0

    # -- reading
    def _read(self):
        dom = self.page.evaluate(_READ_DOM)
        if dom['url'] != self.page_url or dom['ready'] != 'complete':
            return None
        items, scope = [], [self.bundle, self.pid, self.window, dom['url'], dom['origin']]
        values = {}
        for raw in dom['items']:
            match = _ACTIONABLE_ID.fullmatch(raw['id'])
            if raw['tag'] == 'INPUT' and match and match.group(2) == 'amount':
                values[match.group(1)] = raw['value']
        for index, raw in enumerate(dom['items']):
            role = 'AXTextField' if raw['tag'] == 'INPUT' else 'AXButton'
            label = raw['label']
            amount_like = role == 'AXTextField' and any(w in label.casefold() for w in _AMOUNT_WORDS)
            value = raw['value'] if amount_like and _DIGITS.fullmatch(raw['value']) else ''
            frame = [float(v) for v in raw['frame']]
            item = {'index': index, 'role': role, 'label': label, 'identifier': raw['id'], 'frame': frame,
                    'focused': raw['focused'], 'enabled': raw['enabled'], 'value': value, 'binding': ''}
            match = _ACTIONABLE_ID.fullmatch(raw['id'])
            if raw['enabled'] and match:
                if role == 'AXTextField' and match.group(2) == 'amount' and amount_like:
                    item['binding'] = self._hash(scope, item, '')
                elif role == 'AXButton' and match.group(2) == 'submit' and match.group(1) in values:
                    item['binding'] = self._hash(scope, item, values[match.group(1)])
            items.append(item)
        window_frame = [0.0, 0.0, float(dom['width']), float(dom['height'])]
        return {'epoch': self.epoch, 'pid': self.pid, 'window_id': self.window, 'window_frame': window_frame,
                'complete': True, 'items': items}

    @staticmethod
    def _hash(scope, item, related):
        material = scope + [item['index'], item['role'], item['identifier'], item['label'], item['frame'],
                            item['value'], related]
        return hashlib.sha256(json.dumps(material, ensure_ascii=False).encode()).hexdigest()

    # -- the driver surface LiveSession uses
    def scope_window(self, bundle, window_id):
        self.calls.append('scope_window')
        if bundle != self.bundle or window_id != self.window:
            return {'type': 'error', 'error': 'window_scope_refused'}
        return {'type': 'window_scope', 'window_id': self.window}

    def observe(self, bundle, unhide=False, *, _settle_after_action=True):
        self.calls.append('observe')
        if bundle != self.bundle or unhide is not False:
            return {'type': 'error', 'error': 'observe_refused'}
        live = self._read()
        if live is None:
            self.latest, self.leased = None, False
            return {'type': 'error', 'error': 'page_scope_lost'}
        self._count += 1
        obs_id = f'dom-{self._count}'
        self.latest = (obs_id, {item['index']: item['binding'] for item in live['items']})
        self.leased = True
        return {'type': 'observation', 'obs_id': obs_id, 'live': live}

    def release_targets(self):
        self.calls.append('release_targets')
        self.leased, self.latest = False, None
        return {'type': 'targets_released', 'observation_invalidated': True}

    def act(self, obs_id, bundle, action, *, risk_class=None, intent_text=None, approved=None, live_binding=None):
        self.calls.append('act')
        refused = {'type': 'error', 'error': 'refused', 'effect': 'not_started'}
        if self.acts or bundle != self.bundle or approved is not True or risk_class != 'confirm':
            return refused
        if not self.leased or self.latest is None or obs_id != self.latest[0]:
            return {'type': 'error', 'error': 'stale_observation', 'effect': 'not_started'}
        index = action.get('element_index') if isinstance(action, dict) else None
        if not live_binding or self.latest[1].get(index) != live_binding:
            return {'type': 'error', 'error': 'live_binding_stale', 'effect': 'not_started'}
        if self.before_act is not None:
            self.before_act()
        fresh = self._read()     # the recheck immediately before input
        item = next((i for i in fresh['items'] if i['index'] == index), None) if fresh else None
        if item is None or item['binding'] != live_binding:
            return {'type': 'error', 'error': 'live_binding_stale', 'effect': 'not_started'}
        match = _ACTIONABLE_ID.fullmatch(item['identifier'])
        name = action.get('name')
        if name == 'set_value' and item['role'] == 'AXTextField' and match.group(2) == 'amount':
            perform = lambda locator: locator.fill(action['value'], timeout=2000)
        elif name == 'click' and item['role'] == 'AXButton' and match.group(2) == 'submit':
            perform = lambda locator: locator.click(timeout=2000, no_wait_after=True)
        else:
            return refused
        self.acts += 1
        self.leased, self.latest = False, None
        try:
            perform(self.page.locator(f'[id="{item["identifier"]}"]'))
        except Exception:
            return {'type': 'error', 'error': 'dispatch_failed'}     # effect unknown
        return {'type': 'acted'}


class MenuChannel(LiveChannel):
    """The real LiveChannel; `react(channel, reply)` plays the menu after each reply."""

    def __init__(self, epoch, react=None):
        read_in, self._write_in = os.pipe()
        self._read_out, write_out = os.pipe()
        super().__init__(read_in, write_out, epoch)
        self._fds = [read_in, self._write_in, self._read_out, write_out]
        self.replies: list[dict] = []
        self.react = react

    def say(self, kind, text):
        self._line({'epoch': self.epoch, 'type': kind, 'text': text})

    def press(self, token):
        """The card's button: the only source of a confirm line."""
        self._line({'epoch': self.epoch, 'type': 'confirm', 'token': token})

    def close_input(self):
        if self._write_in is not None:
            os.close(self._write_in)
            self._fds.remove(self._write_in)
            self._write_in = None

    def _line(self, message):
        os.write(self._write_in, (json.dumps(message, ensure_ascii=False) + '\n').encode())

    def send(self, state, reason, **fields):
        ok = super().send(state, reason, **fields)
        data = b''
        while not data.endswith(b'\n'):
            data += os.read(self._read_out, 65536)
        reply = json.loads(data)
        self.replies.append(reply)
        if self.react is not None:
            self.react(self, reply)
        return ok

    def dispose(self):
        for fd in self._fds:
            try:
                os.close(fd)
            except OSError:
                pass
        self._fds = []


__all__ = ['DomDriver', 'MenuChannel', 'SIMULATED_BUNDLE', 'SIMULATED_PID', 'SIMULATED_WINDOW']
