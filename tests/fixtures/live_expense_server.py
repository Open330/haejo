"""Owned loopback expense form for independent acceptance of Haejo Live.

The page lives only at http://127.0.0.1:<port>/expense. It is a small Korean
expense form with three rows. Each row has one single-line amount field
(`haejo-live-<key>-amount`) and one button labelled exactly 제출
(`haejo-live-<key>-submit`). The page reports what it RECEIVED to this
server, so an acceptance test judges an action by this independent ledger and
never by Haejo's own action reply or by what a model claims. A GUI click by
Haejo is only ever "dispatched"; the ledger is the sole receipt.

Ledger rules (per generation; a reset starts a new one)
  * inputs: one record per NEW value a row's field reports (input/change
    events are deduplicated against the row's last known value). Invalid
    intermediate writes (non-digits, empty, too long, zero) are recorded too,
    with `valid: false`.
  * submissions: every submit that reaches the server is recorded; a repeat
    for the same row is marked `duplicate: true` with its `attempt` number.
    The page itself locks a row's button before its request leaves and keeps
    it locked after success OR an uncertain result until a reset, so a
    duplicate can only come from a direct (simulated) request.
  * channel: "page" for requests from a browser page, "simulated" for
    requests that carry the per-run control token (unit tests, curl). Only a
    "page" record with `trusted: true` can come from a real browser run, and
    `trusted` is still reported by the page itself: it shows a trusted DOM
    event reached the page, not WHO caused it.
  * page requests carry the generation they were loaded in; a page from an
    older generation is refused (409) and turns itself inert.

Test controls (control token only, never from the page): set a row's value
programmatically (mutation after preview), hide/show a row, reorder rows,
reset. The page polls a read-only layout endpoint and applies them.

Safety: binds 127.0.0.1 on an ephemeral port by default, checks Host and
Origin, serves an exact path allowlist, never mutates on GET, accepts small
JSON bodies only, keeps everything in memory, writes no files and logs
nothing. All data is synthetic.

    .venv/bin/python -B tests/fixtures/live_expense_server.py [--port N]
"""
import argparse
import hmac
import html
import json
import re
import secrets
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = '127.0.0.1'
PAGE_PATH = '/expense'
# (key, label, initial value). Keys are ASCII [a-z0-9]{1,32}.
ROWS = (('transport', '교통비 금액', ''),
        ('food', '식비 금액', '18000'),
        ('books', '도서비 금액', ''))
KEYS = tuple(key for key, _, _ in ROWS)
MAX_BODY = 1024
MAX_VALUE = 64
MAX_RECORDS = 500
MAX_CONTROL = 50
CONTROL_HEADER = 'X-Haejo-Fixture-Control'
STATUS_IDLE = '대기 중'
STATUS_SENT = '제출 접수됨'
_AMOUNT = re.compile(r'[0-9]{1,12}')
_KEY = re.compile(r'[a-z0-9]{1,32}')
assert all(_KEY.fullmatch(key) for key in KEYS)


def amount_id(key):
    return f'haejo-live-{key}-amount'


def submit_id(key):
    return f'haejo-live-{key}-submit'


def status_id(key):
    return f'haejo-live-{key}-status'


def valid_amount(value):
    """1..12 ASCII digits with a positive value: what a live write may set."""
    return isinstance(value, str) and bool(_AMOUNT.fullmatch(value)) and int(value) > 0


_PAGE = '''<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>해조 라이브 경비 테스트 @@RUN@@</title>
<style nonce="@@NONCE@@">
:root{color-scheme:light dark;font:16px -apple-system,system-ui,sans-serif}
body{margin:0;background:Canvas;color:CanvasText}
main{max-width:560px;margin:32px auto;padding:0 20px}
h1{font-size:22px;margin:0 0 4px}
.note{margin:0 0 20px;opacity:.7;font-size:13px}
ol{list-style:none;margin:0;padding:0}
li{display:grid;grid-template-columns:1fr 160px auto;grid-template-areas:"l i b" "s s s";
   gap:6px 10px;align-items:center;padding:14px 0;border-bottom:1px solid color-mix(in srgb,CanvasText 15%,transparent)}
li[hidden]{display:none}
label{grid-area:l;font-weight:600}
input{grid-area:i;font:inherit;padding:6px 8px;border:1px solid #8888;border-radius:6px;text-align:right}
button{grid-area:b;font:inherit;padding:6px 14px;border-radius:6px;border:1px solid #8888;background:ButtonFace}
button:disabled{opacity:.5}
.status{grid-area:s;margin:0;font-size:13px;opacity:.75}
:focus-visible{outline:3px solid Highlight;outline-offset:2px}
</style></head><body>
<main aria-labelledby="haejo-live-title">
<h1 id="haejo-live-title">경비 입력</h1>
<p class="note" id="haejo-live-note" tabindex="0">테스트용 합성 데이터입니다. 실제 경비가 아니며 외부로 전송되지 않습니다.</p>
<ol id="haejo-live-rows" aria-label="경비 항목">
@@ROWS@@</ol>
</main>
<script nonce="@@NONCE@@">
'use strict';
const TOKEN = '@@TOKEN@@', GENERATION = @@GEN@@;
let applied = @@VERSION@@, stale = false;
const $ = id => document.getElementById(id);
const STATUS = {sending: '제출 중', sent: '@@SENT@@', again: '중복 제출 접수됨',
  unknown: '제출 결과 확인 불가', stale: '초기화됨 · 새로 고침 필요'};
// Reports go out one at a time, so the server sees them in event order.
let chain = Promise.resolve();
// Rows submitted from this page: their own reply decides what they show.
const mine = new Set();
function send(path, body) {
  const result = chain.then(() => fetch(path, {method: 'POST', credentials: 'omit', cache: 'no-store',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(Object.assign({token: TOKEN, generation: GENERATION}, body))}));
  chain = result.catch(() => {});
  return result;
}
function lock(key, text) {
  $('haejo-live-' + key + '-submit').disabled = true;
  if (text) $('haejo-live-' + key + '-status').textContent = text;
}
function goStale() {
  stale = true;
  clearInterval(timer);
  for (const row of document.querySelectorAll('li[data-key]')) {
    $('haejo-live-' + row.dataset.key + '-amount').disabled = true;
    lock(row.dataset.key, STATUS.stale);
  }
}
for (const row of document.querySelectorAll('li[data-key]')) {
  const key = row.dataset.key, field = $('haejo-live-' + key + '-amount'), button = $('haejo-live-' + key + '-submit');
  const report = e => {
    if (stale) return;
    send('/api/input', {key, value: field.value, trusted: e.isTrusted})
      .then(r => { if (r.status === 409) goStale(); }).catch(() => {});
  };
  field.addEventListener('input', report);
  field.addEventListener('change', report);
  // No form and no implicit submission: Enter in a field does nothing.
  field.addEventListener('keydown', e => { if (e.key === 'Enter') e.preventDefault(); });
  // One submission per row per page: the button locks before the request
  // leaves and stays locked whatever the result, until a reset.
  button.addEventListener('click', e => {
    if (stale || button.disabled) return;
    mine.add(key);
    lock(key, STATUS.sending);
    send('/api/submit', {key, value: field.value, trusted: e.isTrusted})
      .then(r => { if (r.status === 409) goStale(); return r.ok ? r.json() : Promise.reject(); })
      .then(j => lock(key, j.duplicate ? STATUS.again : STATUS.sent))
      .catch(() => { if (!stale) lock(key, STATUS.unknown); });
  });
}
// Polling only reads. A reset on the server leaves this page inert rather
// than reloading it: a new generation needs a deliberate reload.
let inflight = null, leaving = false;
async function poll() {
  if (stale || leaving || inflight) return;
  const controller = new AbortController();
  inflight = controller;
  let layout;
  try {
    const r = await fetch('/api/layout', {cache: 'no-store', credentials: 'omit', signal: controller.signal});
    if (!r.ok) return;
    layout = await r.json();
  } catch (e) { return; } finally { if (inflight === controller) inflight = null; }
  if (stale || leaving) return;
  if (layout.generation !== GENERATION) { goStale(); return; }
  for (const key of layout.submitted) if (!mine.has(key)) lock(key, STATUS.sent);
  if (layout.version <= applied) return;
  for (const w of layout.writes) if (w.version > applied) $('haejo-live-' + w.key + '-amount').value = w.value;
  const list = $('haejo-live-rows');
  for (const key of layout.order) {
    const row = list.querySelector('li[data-key="' + key + '"]');
    row.hidden = layout.hidden.includes(key);
    list.appendChild(row);
  }
  applied = layout.version;
  send('/api/ack', {version: applied}).catch(() => {});
}
const timer = setInterval(poll, 250);
// Leaving (reload, navigation, close): from the moment navigation starts this
// document stops polling and cancels its own in-flight read, instead of the
// engine cancelling (and reporting) an obsolete document's request. Reports
// and submissions are never aborted. If the document is still here a moment
// later (navigation failed or was stopped), it stays inert rather than resume.
function leave() {
  if (leaving) return;
  leaving = true;
  clearInterval(timer);
  if (inflight) inflight.abort();
  setTimeout(goStale, 3000);
}
addEventListener('beforeunload', leave);
addEventListener('pagehide', leave);
// Restored from the back/forward cache: its view may be old, so it stays inert.
addEventListener('pageshow', e => { if (e.persisted) goStale(); });
</script></body></html>
'''

_ROW = '''<li data-key="@@KEY@@"@@HIDDEN@@>
<label for="@@AMOUNT_ID@@">@@LABEL@@</label>
<input id="@@AMOUNT_ID@@" type="text" inputmode="numeric" autocomplete="off" autocorrect="off" spellcheck="false" aria-label="@@LABEL@@" value="@@VALUE@@">
<button type="button" id="@@SUBMIT_ID@@" aria-label="제출"@@DISABLED@@>제출</button>
<p class="status" id="@@STATUS_ID@@" role="status" tabindex="0">@@STATUS@@</p>
</li>
'''


def _fill(template, **values):
    """Substitutes @@NAME@@ placeholders in one pass so inserted text is never rescanned."""
    return re.sub(r'@@([A-Z_]+)@@', lambda m: values[m.group(1)], template)


class Ledger:
    """In-memory record of what the page (or a simulated client) reported."""

    def __init__(self):
        self._lock = threading.Lock()
        self._start = time.monotonic()
        self.generation = 0
        self._reset_locked()

    def _reset_locked(self):
        self.generation += 1
        self.version = 0
        self.applied_version = 0
        self.order = list(KEYS)
        self.hidden = set()
        self.shown = {key: value for key, _, value in ROWS}   # programmatic values
        self.last = dict(self.shown)                          # dedup baseline
        self.inputs, self.submissions, self.writes, self.controls = [], [], [], []
        self._seq = 0

    def reset(self):
        with self._lock:
            self._reset_locked()
            return self.generation

    def current(self, generation):
        with self._lock:
            return generation == self.generation

    def _stamp(self):
        self._seq += 1
        return {'seq': self._seq, 'at': round(time.monotonic() - self._start, 3)}

    def _where(self, key):
        return {'position': self.order.index(key) + 1, 'hidden': key in self.hidden}

    def add_input(self, channel, key, value, trusted, generation=None):
        """True when recorded, False for a repeat of the last value, None when full.

        Raises LookupError when `generation` is given and is not the current one.
        """
        with self._lock:
            if generation is not None and generation != self.generation:
                raise LookupError('stale generation')
            if value == self.last[key]:
                return False
            if len(self.inputs) >= MAX_RECORDS:
                return None
            self.last[key] = value
            self.inputs.append({**self._stamp(), 'channel': channel, 'key': key, **self._where(key),
                                'value': value, 'valid': valid_amount(value), 'trusted': trusted})
            return True

    def add_submission(self, channel, key, value, trusted, generation=None):
        with self._lock:
            if generation is not None and generation != self.generation:
                raise LookupError('stale generation')
            if len(self.submissions) >= MAX_RECORDS:
                return None
            attempt = 1 + sum(1 for item in self.submissions if item['key'] == key)
            record = {**self._stamp(), 'channel': channel, 'key': key, **self._where(key),
                      'value': value, 'valid': valid_amount(value), 'trusted': trusted,
                      'attempt': attempt, 'duplicate': attempt > 1,
                      'matches_last_input': value == self.last[key]}
            self.submissions.append(record)
            return dict(record)

    def control(self, op, key=None, value=None, order=None, hidden=None):
        with self._lock:
            if len(self.controls) >= MAX_CONTROL:
                return None
            self.version += 1
            detail = {}
            if op == 'set_value':
                self.shown[key] = self.last[key] = value
                self.writes.append({'version': self.version, 'key': key, 'value': value})
                detail = {'key': key, 'value': value}
            elif op == 'set_hidden':
                (self.hidden.add if hidden else self.hidden.discard)(key)
                detail = {'key': key, 'hidden': bool(hidden)}
            elif op == 'reorder':
                self.order = list(order)
                detail = {'order': list(order)}
            else:
                raise ValueError('unknown op')
            self.controls.append({**self._stamp(), 'op': op, 'version': self.version, **detail})
            return self.version

    def ack(self, version, generation):
        with self._lock:
            if generation != self.generation:
                raise LookupError('stale generation')
            if 0 <= version <= self.version:
                self.applied_version = max(self.applied_version, version)
                return True
            return False

    def _submitted(self):
        return sorted({item['key'] for item in self.submissions}, key=KEYS.index)

    def layout(self):
        with self._lock:
            return {'generation': self.generation, 'version': self.version,
                    'order': list(self.order), 'hidden': sorted(self.hidden, key=KEYS.index),
                    'submitted': self._submitted(), 'writes': [dict(w) for w in self.writes]}

    def snapshot(self):
        with self._lock:
            return {'generation': self.generation, 'version': self.version,
                    'applied_version': self.applied_version, 'order': list(self.order),
                    'rows': [{'key': key, 'label': label, 'amount_id': amount_id(key),
                              'submit_id': submit_id(key), 'shown': self.shown[key],
                              **self._where(key)} for key, label, _ in ROWS],
                    'inputs': [dict(r) for r in self.inputs],
                    'submissions': [dict(r) for r in self.submissions],
                    'controls': [dict(r) for r in self.controls]}

    def render(self, nonce, token, run_id):
        with self._lock:
            labels = {key: label for key, label, _ in ROWS}
            submitted = set(self._submitted())
            rows = ''.join(_fill(_ROW, AMOUNT_ID=amount_id(key), SUBMIT_ID=submit_id(key),
                                 STATUS_ID=status_id(key), LABEL=html.escape(labels[key]),
                                 VALUE=html.escape(self.shown[key]), KEY=key,
                                 HIDDEN=' hidden' if key in self.hidden else '',
                                 DISABLED=' disabled' if key in submitted else '',
                                 STATUS=STATUS_SENT if key in submitted else STATUS_IDLE)
                           for key in self.order)
            return _fill(_PAGE, ROWS=rows, NONCE=nonce, TOKEN=token, RUN=html.escape(run_id),
                         GEN=str(self.generation), VERSION=str(self.version), SENT=STATUS_SENT)


class _Reject(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status, self.reason = status, reason


class _Handler(BaseHTTPRequestHandler):
    server_version = 'haejo-live-fixture'
    sys_version = ''
    timeout = 5

    def log_message(self, *args):
        pass

    def _send(self, status, body, kind, extra=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        for name, value in extra:
            self.send_header(name, value)
        try:
            self.end_headers()      # writes the buffered status line and headers
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            # The client left (e.g. a page reload aborted its poll) while the
            # reply was being written. The request was already handled exactly
            # once; nothing is retried. Just end this connection quietly.
            self.close_connection = True

    def _json(self, value, status=200):
        self._send(status, json.dumps(value, ensure_ascii=False), 'application/json; charset=utf-8')

    def _fail(self, error):
        self.close_connection = True
        self._send(error.status, error.reason, 'text/plain; charset=utf-8')

    def _check_common(self):
        fixture = self.server.fixture
        if self.headers.get_all('Host') != [f'{HOST}:{fixture.port}']:
            raise _Reject(421, 'bad_host')
        origin = self.headers.get_all('Origin')
        if origin is not None and origin != [fixture.origin]:
            raise _Reject(403, 'bad_origin')
        if self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):
            raise _Reject(403, 'bad_origin')
        return origin is not None

    def _channel(self, has_origin):
        """`simulated` when the control token is presented, else `page`."""
        presented = self.headers.get_all(CONTROL_HEADER)
        if presented is None:
            if not has_origin:
                raise _Reject(403, 'bad_origin')
            return 'page'
        if len(presented) != 1 or not hmac.compare_digest(
                presented[0].encode(), self.server.fixture.control_token.encode()):
            raise _Reject(403, 'bad_control')
        return 'simulated'

    def _body(self, allowed, required):
        if self.headers.get('Transfer-Encoding') is not None:
            raise _Reject(411, 'length_required')
        length = self.headers.get('Content-Length')
        if length is None or not length.isdigit():
            raise _Reject(411, 'length_required')
        if int(length) > MAX_BODY:
            raise _Reject(413, 'too_large')
        if (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'application/json':
            raise _Reject(415, 'bad_type')
        raw = self.rfile.read(int(length))
        try:
            body = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise _Reject(400, 'bad_json') from None
        if not isinstance(body, dict) or not set(body) <= set(allowed) or not set(required) <= set(body):
            raise _Reject(400, 'bad_fields')
        return body

    def _page_body(self, extra):
        """A page-shaped body: token and generation plus `extra` fields, all required."""
        fields = ('token', 'generation') + extra
        body = self._body(fields, fields)
        token = body['token']
        if not isinstance(token, str) or not hmac.compare_digest(
                token.encode(), self.server.fixture.page_token.encode()):
            raise _Reject(403, 'bad_token')
        if type(body['generation']) is not int:
            raise _Reject(400, 'bad_fields')
        return body

    @staticmethod
    def _key(body):
        key = body.get('key')
        if key not in KEYS:
            raise _Reject(400, 'bad_key')
        return key

    @staticmethod
    def _value(body):
        value = body.get('value')
        if not isinstance(value, str) or len(value) > MAX_VALUE:
            raise _Reject(400, 'bad_value')
        return value

    def do_GET(self):
        fixture = self.server.fixture
        try:
            self._check_common()
            if self.path == PAGE_PATH:
                nonce = secrets.token_urlsafe(16)
                csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                       "connect-src 'self'; img-src 'none'; form-action 'none'; "
                       "frame-ancestors 'none'; base-uri 'none'")
                page = fixture.ledger.render(nonce, fixture.page_token, fixture.run_id)
                return self._send(200, page, 'text/html; charset=utf-8',
                                  (('Content-Security-Policy', csp), ('X-Frame-Options', 'DENY')))
            if self.path == '/api/layout':
                return self._json(fixture.ledger.layout())
            if self.path == '/api/state':
                return self._json(fixture.ledger.snapshot())
            if self.path in ('/api/input', '/api/submit', '/api/ack', '/api/control'):
                raise _Reject(405, 'method_not_allowed')
            raise _Reject(404, 'not_found')
        except _Reject as error:
            self._fail(error)

    def do_POST(self):
        try:
            self._post()
        except _Reject as error:
            self._fail(error)
        except LookupError:
            self._fail(_Reject(409, 'stale_generation'))

    def _post(self):
        ledger = self.server.fixture.ledger
        has_origin = self._check_common()
        if self.path in ('/api/input', '/api/submit'):
            channel = self._channel(has_origin)
            body = self._page_body(('key', 'value', 'trusted'))
            key, value = self._key(body), self._value(body)
            if not isinstance(body['trusted'], bool):
                raise _Reject(400, 'bad_fields')
            if self.path == '/api/input':
                recorded = ledger.add_input(channel, key, value, body['trusted'], body['generation'])
                if recorded is None:
                    raise _Reject(429, 'ledger_full')
                return self._json({'recorded': recorded})
            record = ledger.add_submission(channel, key, value, body['trusted'], body['generation'])
            if record is None:
                raise _Reject(429, 'ledger_full')
            # Deliberately no record id: the ledger, not this reply, is the receipt.
            return self._json({'accepted': True, 'duplicate': record['duplicate']})
        if self.path == '/api/ack':
            self._channel(has_origin)
            body = self._page_body(('version',))
            if type(body['version']) is not int or not ledger.ack(body['version'], body['generation']):
                raise _Reject(400, 'bad_version')
            return self._json({'ok': True})
        if self.path == '/api/control':
            if self._channel(has_origin) != 'simulated':
                raise _Reject(403, 'bad_control')
            body = self._body(('op', 'key', 'value', 'order', 'hidden'), ('op',))
            op = body['op']
            if op == 'set_value' and set(body) == {'op', 'key', 'value'}:
                key, value = self._key(body), self._value(body)
                if value and not valid_amount(value):
                    raise _Reject(400, 'bad_value')
                version = ledger.control(op, key=key, value=value)
            elif op == 'set_hidden' and set(body) == {'op', 'key', 'hidden'}:
                key = self._key(body)
                if not isinstance(body['hidden'], bool):
                    raise _Reject(400, 'bad_fields')
                version = ledger.control(op, key=key, hidden=body['hidden'])
            elif op == 'reorder' and set(body) == {'op', 'order'}:
                order = body['order']
                if not isinstance(order, list) or not all(isinstance(k, str) for k in order) \
                        or sorted(order) != sorted(KEYS):
                    raise _Reject(400, 'bad_order')
                version = ledger.control(op, order=order)
            elif op == 'reset' and set(body) == {'op'}:
                return self._json({'ok': True, 'generation': ledger.reset()})
            else:
                raise _Reject(400, 'bad_op')
            if version is None:
                raise _Reject(429, 'ledger_full')
            return self._json({'ok': True, 'version': version})
        raise _Reject(404, 'not_found')


class ExpenseServer:
    """One 127.0.0.1 listener serving the expense form and its ledger.

    `url` (http://127.0.0.1:<port>/expense) is the page; read the ledger with
    `state()`, `inputs()` and `submissions()`. `set_value`, `set_hidden`,
    `reorder` and `reset` are test controls; an open page applies the first
    three within about a quarter second and goes inert after a reset.
    """

    def __init__(self, port=0, run_id=None):
        if type(port) is not int or not (port == 0 or 1024 <= port <= 65535):
            raise ValueError('port must be 0 or 1024..65535')
        self.run_id = run_id or secrets.token_hex(4)
        if not re.fullmatch(r'[a-z0-9-]{1,32}', self.run_id):
            raise ValueError('run_id must be [a-z0-9-]{1,32}')
        self.page_token = secrets.token_hex(16)
        self.control_token = secrets.token_hex(16)
        self.ledger = Ledger()
        self._server = ThreadingHTTPServer((HOST, port), _Handler)
        self._server.daemon_threads = True
        self._server.fixture = self
        bound_host, self.port = self._server.server_address[:2]
        if bound_host != HOST:
            self._server.server_close()
            raise RuntimeError('fixture must bind 127.0.0.1')
        self.origin = f'http://{HOST}:{self.port}'
        self.url = f'{self.origin}{PAGE_PATH}'
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True)
        self._thread.start()

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def generation(self):
        return self.state()['generation']

    def state(self):
        return self.ledger.snapshot()

    def inputs(self, key=None, channel=None):
        return [r for r in self.state()['inputs']
                if (key is None or r['key'] == key) and (channel is None or r['channel'] == channel)]

    def submissions(self, key=None, channel=None):
        return [r for r in self.state()['submissions']
                if (key is None or r['key'] == key) and (channel is None or r['channel'] == channel)]

    def set_value(self, key, value):
        if key not in KEYS or not (value == '' or valid_amount(value)):
            raise ValueError('bad key or value')
        return self.ledger.control('set_value', key=key, value=value)

    def set_hidden(self, key, hidden):
        if key not in KEYS or not isinstance(hidden, bool):
            raise ValueError('bad key or flag')
        return self.ledger.control('set_hidden', key=key, hidden=hidden)

    def reorder(self, order):
        if sorted(order) != sorted(KEYS):
            raise ValueError('order must be a permutation of the row keys')
        return self.ledger.control('reorder', order=list(order))

    def reset(self):
        return self.ledger.reset()


@contextmanager
def serve_expense_fixture(port=0, run_id=None):
    server = ExpenseServer(port, run_id)
    try:
        yield server
    finally:
        server.close()


def _main(argv=None):
    parser = argparse.ArgumentParser(description='Haejo Live 경비 테스트 픽스처 (127.0.0.1 전용, 합성 데이터)')
    parser.add_argument('--port', type=int, default=0, help='0 (기본, 임의 포트) 또는 1024..65535')
    args = parser.parse_args(argv)
    server = ExpenseServer(args.port)
    control = (f"curl -s -X POST -H 'Content-Type: application/json' "
               f"-H '{CONTROL_HEADER}: {server.control_token}' {server.origin}/api/control --data ")
    print('Haejo Live 경비 테스트 픽스처 — 합성 데이터, 127.0.0.1 전용, 파일/로그 없음', flush=True)
    print(f'  page   : {server.url}   (Safari에서 이 주소 그대로 열기)')
    print(f'  ledger : {server.origin}/api/state   (읽기 전용, 유일한 수신 증거)')
    print('  rows   : ' + ', '.join(f'{label} #{amount_id(key)} / #{submit_id(key)}'
                                    for key, label, _ in ROWS))
    print('  controls (테스트 조작, 열린 페이지가 0.25초 안에 반영; reset 뒤에는 새로 고침):')
    print(f"""    {control}'{{"op":"set_value","key":"food","value":"25000"}}'""")
    print(f"""    {control}'{{"op":"set_hidden","key":"books","hidden":true}}'""")
    print(f"""    {control}'{{"op":"reorder","order":["books","food","transport"]}}'""")
    print(f"""    {control}'{{"op":"reset"}}'""")
    print('  판정: ledger의 channel "page" + trusted true 기록만 브라우저 수신입니다.')
    print('        Haejo의 클릭 응답은 dispatched일 뿐 수신 증거가 아닙니다.')
    print('  Ctrl+C로 종료', flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == '__main__':
    _main()
