"""Loopback checks for the Haejo Live expense fixture.

These are SIMULATED requests over 127.0.0.1 HTTP: no browser, no GUI, no
Haejo app. They prove the fixture's page shape, ledger rules and request
guards, so a later real Safari acceptance run can trust the ledger. Records
made here carry channel "simulated" (or "page" where a test deliberately
plays the page) and never stand in for a real Safari receipt.
"""
import http.client
import io
import json
import re
import socket
import unittest
from html.parser import HTMLParser
from types import SimpleNamespace
from unittest import mock

try:
    from tests.fixtures import live_expense_server as fixture
except ImportError:
    from fixtures import live_expense_server as fixture


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements, self.forms, self.scripts = {}, 0, []
        self.order, self._script, self._in_label, self.labels, self.items = [], False, None, {}, {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.forms += 1
        if tag == 'li' and 'data-key' in attrs:
            self.order.append(attrs['data-key'])
            self.items[attrs['data-key']] = attrs
        if 'id' in attrs:
            self.elements[attrs['id']] = (tag, attrs)
        if tag == 'label':
            self._in_label = attrs.get('for')
        self._script = tag == 'script'

    def handle_endtag(self, tag):
        if tag == 'label':
            self._in_label = None
        self._script = False

    def handle_data(self, data):
        if self._in_label:
            self.labels[self._in_label] = self.labels.get(self._in_label, '') + data
        if self._script:
            self.scripts.append(data)


class ExpenseFixtureTest(unittest.TestCase):
    def setUp(self):
        self._cm = fixture.serve_expense_fixture(run_id='unit')
        self.server = self._cm.__enter__()
        self.addCleanup(self._cm.__exit__, None, None, None)

    # -- raw HTTP helpers -------------------------------------------------
    def request(self, method, path, body=None, *, host=None, origin='same', control=None,
                content_type='application/json', headers=None):
        conn = http.client.HTTPConnection(fixture.HOST, self.server.port, timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader('Host', host or f'{fixture.HOST}:{self.server.port}')
        if origin == 'same':
            origin = self.server.origin
        if origin is not None:
            conn.putheader('Origin', origin)
        if control is not None:
            conn.putheader(fixture.CONTROL_HEADER, control)
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            conn.putheader('Content-Type', content_type)
            conn.putheader('Content-Length', str(len(data)))
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        conn.endheaders(data)
        response = conn.getresponse()
        payload = response.read()
        return response, payload

    def page_post(self, path, **body):
        """Plays the page: same Origin, page token, no control token."""
        return self.request('POST', path, self.page_body(**body))

    def page_body(self, **body):
        return {'token': self.server.page_token, 'generation': self.server.generation, **body}

    def sim_post(self, path, **body):
        """A simulated client: carries the control token, recorded as simulated."""
        return self.request('POST', path, self.page_body(**body),
                            origin=None, control=self.server.control_token)

    def control(self, **body):
        return self.request('POST', '/api/control', body, origin=None, control=self.server.control_token)

    def page(self):
        response, payload = self.request('GET', '/expense', origin=None)
        self.assertEqual(response.status, 200)
        parsed = _Page()
        parsed.feed(payload.decode('utf-8'))
        return response, payload.decode('utf-8'), parsed

    def assert_unchanged(self, before):
        self.assertEqual(self.server.state(), before)

    # -- page shape -------------------------------------------------------
    def test_loopback_ephemeral_bind(self):
        self.assertEqual(self.server.origin, f'http://127.0.0.1:{self.server.port}')
        self.assertGreater(self.server.port, 0)
        self.assertEqual(self.server._server.server_address[0], '127.0.0.1')
        with self.assertRaises(ValueError):
            fixture.ExpenseServer(port=80)
        with self.assertRaises(ValueError):
            fixture.ExpenseServer(run_id='Bad Id')

    def test_page_has_three_accessible_rows(self):
        response, text, page = self.page()
        self.assertIn("script-src 'nonce-", response.getheader('Content-Security-Policy'))
        self.assertIn("form-action 'none'", response.getheader('Content-Security-Policy'))
        self.assertEqual(response.getheader('X-Frame-Options'), 'DENY')
        self.assertIn('<html lang="ko">', text)
        self.assertEqual(page.forms, 0, 'no form element, so Enter cannot submit implicitly')
        self.assertEqual(page.order, ['transport', 'food', 'books'])
        expected = {'transport': ('교통비 금액', ''), 'food': ('식비 금액', '18000'), 'books': ('도서비 금액', '')}
        for key, (label, value) in expected.items():
            tag, attrs = page.elements[f'haejo-live-{key}-amount']
            self.assertEqual(tag, 'input')
            self.assertEqual(attrs['type'], 'text')
            self.assertEqual(attrs['inputmode'], 'numeric')
            self.assertEqual(attrs['aria-label'], label)
            self.assertEqual(attrs['value'], value)
            self.assertEqual(page.labels[f'haejo-live-{key}-amount'], label)
            self.assertTrue('금액' in label)
            tag, attrs = page.elements[f'haejo-live-{key}-submit']
            self.assertEqual((tag, attrs['type'], attrs['aria-label']), ('button', 'button', '제출'))
            tag, attrs = page.elements[f'haejo-live-{key}-status']
            self.assertEqual((attrs['role'], attrs['tabindex']), ('status', '0'))
            self.assertTrue(re.fullmatch(r'haejo-live-[a-z0-9]{1,32}-amount', f'haejo-live-{key}-amount'))
        script = ''.join(page.scripts)
        self.assertIn("e.key === 'Enter') e.preventDefault()", script)
        self.assertNotIn('.submit(', script)
        self.assertNotIn('requestSubmit', script)
        self.assertIn('해조 라이브 경비 테스트 unit', text)
        self.assertNotIn(self.server.control_token, text)

    def test_page_nonce_is_fresh_per_load(self):
        first = self.page()[0].getheader('Content-Security-Policy')
        second = self.page()[0].getheader('Content-Security-Policy')
        self.assertNotEqual(first, second)

    # -- input ledger -----------------------------------------------------
    def test_input_records_each_new_value_once_including_invalid(self):
        for value in ('2', '25', '25', '25a', '25', '2500', '2500'):
            response, _ = self.page_post('/api/input', key='food', value=value, trusted=True)
            self.assertEqual(response.status, 200)
        self.page_post('/api/input', key='food', value='18000', trusted=True)
        records = self.server.inputs('food')
        self.assertEqual([r['value'] for r in records], ['2', '25', '25a', '25', '2500', '18000'])
        self.assertEqual([r['valid'] for r in records], [True, True, False, True, True, True])
        self.assertTrue(all(r['channel'] == 'page' and r['trusted'] for r in records))
        self.assertEqual(self.server.inputs('transport'), [])

    def test_initial_value_is_baseline_not_a_record(self):
        response, payload = self.page_post('/api/input', key='food', value='18000', trusted=True)
        self.assertEqual(json.loads(payload), {'recorded': False})
        self.assertEqual(self.server.inputs(), [])

    def test_invalid_amounts(self):
        for value in ('', '0', '000', '1234567890123', '１２', '-5', '1,000', '12.5', ' 12'):
            self.assertFalse(fixture.valid_amount(value), value)
        for value in ('1', '18000', '999999999999', '0012'):
            self.assertTrue(fixture.valid_amount(value), value)

    # -- submissions ------------------------------------------------------
    def test_submissions_record_duplicates_explicitly(self):
        self.page_post('/api/input', key='food', value='25000', trusted=True)
        first = json.loads(self.page_post('/api/submit', key='food', value='25000', trusted=True)[1])
        second = json.loads(self.page_post('/api/submit', key='food', value='25000', trusted=True)[1])
        self.assertEqual(first, {'accepted': True, 'duplicate': False})
        self.assertEqual(second, {'accepted': True, 'duplicate': True})
        records = self.server.submissions('food')
        self.assertEqual([(r['attempt'], r['duplicate']) for r in records], [(1, False), (2, True)])
        self.assertTrue(all(r['matches_last_input'] and r['valid'] and r['position'] == 2 for r in records))
        self.assertEqual(self.server.submissions('books'), [])

    def test_submission_of_unreported_value_is_flagged(self):
        self.page_post('/api/submit', key='books', value='7000', trusted=False)
        (record,) = self.server.submissions('books')
        self.assertFalse(record['matches_last_input'])
        self.assertFalse(record['trusted'])

    def test_simulated_channel_is_distinct(self):
        self.sim_post('/api/input', key='transport', value='4500', trusted=True)
        self.sim_post('/api/submit', key='transport', value='4500', trusted=True)
        self.assertEqual(self.server.inputs(channel='page'), [])
        self.assertEqual(self.server.submissions(channel='page'), [])
        self.assertEqual([r['channel'] for r in self.server.submissions('transport')], ['simulated'])
        response, payload = self.request('POST', '/api/submit',
                                         self.page_body(key='food', value='1', trusted=True),
                                         origin=None, control='0' * 32)
        self.assertEqual((response.status, payload), (403, b'bad_control'))

    # -- test controls ----------------------------------------------------
    def test_mutation_after_preview_and_reorder(self):
        self.assertEqual(json.loads(self.control(op='set_value', key='food', value='25000')[1]),
                         {'ok': True, 'version': 1})
        self.assertEqual(json.loads(self.control(op='reorder', order=['books', 'food', 'transport'])[1]),
                         {'ok': True, 'version': 2})
        layout = json.loads(self.request('GET', '/api/layout', origin=None)[1])
        self.assertEqual(layout['order'], ['books', 'food', 'transport'])
        self.assertEqual(layout['writes'], [{'version': 1, 'key': 'food', 'value': '25000'}])
        # A reload renders the mutated value in the new order.
        _, _, page = self.page()
        self.assertEqual(page.order, ['books', 'food', 'transport'])
        self.assertEqual(page.elements['haejo-live-food-amount'][1]['value'], '25000')
        # Programmatic write is the new baseline: the page echoing it is not a new record.
        self.page_post('/api/input', key='food', value='25000', trusted=False)
        self.assertEqual(self.server.inputs(), [])
        self.page_post('/api/submit', key='books', value='3000', trusted=True)
        self.assertEqual(self.server.submissions('books')[0]['position'], 1)
        # The page acknowledges the applied version.
        self.assertEqual(self.page_post('/api/ack', version=2)[0].status, 200)
        self.assertEqual(self.server.state()['applied_version'], 2)
        self.assertEqual(self.page_post('/api/ack', version=3)[0].status, 400)
        controls = self.server.state()['controls']
        self.assertEqual([c['op'] for c in controls], ['set_value', 'reorder'])

    def test_hidden_row_is_marked_everywhere(self):
        self.assertEqual(json.loads(self.control(op='set_hidden', key='transport', hidden=True)[1]),
                         {'ok': True, 'version': 1})
        layout = json.loads(self.request('GET', '/api/layout', origin=None)[1])
        self.assertEqual(layout['hidden'], ['transport'])
        _, _, page = self.page()
        self.assertIn('hidden', page.items['transport'])
        self.assertNotIn('hidden', page.items['food'])
        # A receipt on a hidden row is recorded and visibly flagged, not dropped.
        self.sim_post('/api/submit', key='transport', value='100', trusted=False)
        self.assertTrue(self.server.submissions('transport')[0]['hidden'])
        self.control(op='set_hidden', key='transport', hidden=False)
        self.assertEqual(json.loads(self.request('GET', '/api/layout', origin=None)[1])['hidden'], [])
        for body in (dict(op='set_hidden', key='transport'), dict(op='set_hidden', key='transport', hidden=1),
                     dict(op='set_hidden', key='rent', hidden=True)):
            self.assertEqual(self.control(**body)[0].status, 400, body)

    def test_submitted_row_renders_locked(self):
        self.sim_post('/api/submit', key='food', value='18000', trusted=False)
        layout = json.loads(self.request('GET', '/api/layout', origin=None)[1])
        self.assertEqual(layout['submitted'], ['food'])
        _, text, page = self.page()
        self.assertIn('disabled', page.elements['haejo-live-food-submit'][1])
        self.assertNotIn('disabled', page.elements['haejo-live-books-submit'][1])
        self.assertIn(fixture.STATUS_SENT, text)

    def test_submit_reply_carries_no_receipt_id(self):
        _, payload = self.page_post('/api/submit', key='food', value='18000', trusted=True)
        self.assertEqual(set(json.loads(payload)), {'accepted', 'duplicate'})

    def test_control_rejects_bad_input_and_page_callers(self):
        before = self.server.state()
        cases = [dict(op='set_value', key='food', value='12a'),
                 dict(op='set_value', key='rent', value='1'),
                 dict(op='set_value', key='food'),
                 dict(op='reorder', order=['food', 'food', 'books']),
                 dict(op='reorder', order=['food', 'books']),
                 dict(op='reorder', order=['food', 'books', 'transport', 'x']),
                 dict(op='click', key='food'),
                 dict(op='reset', key='food')]
        for body in cases:
            self.assertEqual(self.control(**body)[0].status, 400, body)
        # The page cannot reach controls, even with a valid Origin and page token.
        response, _ = self.request('POST', '/api/control', {'op': 'reset'})
        self.assertEqual(response.status, 403)
        self.assert_unchanged(before)

    def test_reset_starts_new_generation(self):
        self.page_post('/api/input', key='food', value='1', trusted=True)
        self.control(op='reorder', order=['books', 'food', 'transport'])
        self.control(op='set_hidden', key='books', hidden=True)
        self.page_post('/api/submit', key='food', value='1', trusted=True)
        old = self.page_body(key='food', value='2', trusted=True)
        generation = self.server.state()['generation']
        response, payload = self.control(op='reset')
        self.assertEqual(json.loads(payload), {'ok': True, 'generation': generation + 1})
        state = self.server.state()
        self.assertEqual(state['generation'], generation + 1)
        self.assertEqual((state['inputs'], state['submissions'], state['order']),
                         ([], [], ['transport', 'food', 'books']))
        self.assertEqual(state['rows'][1]['shown'], '18000')
        self.assertFalse(any(row['hidden'] for row in state['rows']))
        # A page loaded before the reset is refused and cannot pollute the new ledger.
        for path in ('/api/input', '/api/submit'):
            response, payload = self.request('POST', path, old)
            self.assertEqual((response.status, payload), (409, b'stale_generation'), path)
        response, _ = self.request('POST', '/api/ack', {'token': old['token'], 'generation': generation, 'version': 0})
        self.assertEqual(response.status, 409)
        self.assertEqual(self.server.state()['inputs'], [])
        self.assertEqual(self.server.state()['submissions'], [])
        # The fresh page renders every row enabled again.
        _, _, page = self.page()
        self.assertNotIn('disabled', page.elements['haejo-live-food-submit'][1])

    def test_python_controls(self):
        self.server.set_value('transport', '1200')
        self.server.reorder(['food', 'books', 'transport'])
        self.assertEqual(self.server.state()['rows'][0]['shown'], '1200')
        with self.assertRaises(ValueError):
            self.server.set_value('transport', 'abc')
        with self.assertRaises(ValueError):
            self.server.reorder(['food'])

    # -- request guards ---------------------------------------------------
    def test_get_never_mutates(self):
        before = self.server.state()
        for path in ('/api/submit', '/api/input', '/api/control', '/api/ack'):
            self.assertEqual(self.request('GET', path)[0].status, 405, path)
        for path in ('/', '/api/submit?key=food&value=1', '/expense?value=1', '/state', '/reset',
                     '/../etc/passwd', '/favicon.ico', '/expense/', '/api/state/x'):
            self.assertEqual(self.request('GET', path)[0].status, 404, path)
        self.request('GET', '/api/state')
        self.request('GET', '/api/layout')
        self.assert_unchanged(before)

    def test_rejects_bad_host_and_origin(self):
        before = self.server.state()
        body = self.page_body(key='food', value='1', trusted=True)
        for host in ('localhost:%d' % self.server.port, 'evil.example', '127.0.0.1', '127.0.0.1:1',
                     '[::1]:%d' % self.server.port):
            self.assertEqual(self.request('GET', '/expense', host=host)[0].status, 421, host)
            self.assertEqual(self.request('POST', '/api/submit', body, host=host)[0].status, 421, host)
        for origin in ('http://evil.example', 'http://localhost:%d' % self.server.port, 'null',
                       'https://127.0.0.1:%d' % self.server.port):
            self.assertEqual(self.request('POST', '/api/submit', body, origin=origin)[0].status, 403, origin)
        # No Origin and no control token: not a page and not a test client.
        self.assertEqual(self.request('POST', '/api/submit', body, origin=None)[0].status, 403)
        self.assertEqual(self.request('POST', '/api/submit', body,
                                      headers={'Sec-Fetch-Site': 'cross-site'})[0].status, 403)
        self.assert_unchanged(before)

    def test_rejects_bad_bodies(self):
        before = self.server.state()
        good = self.page_body(key='food', value='1', trusted=True)
        cases = [
            ({**good, 'token': 'x' * 32}, 403),
            ({k: v for k, v in good.items() if k != 'token'}, 400),
            ({k: v for k, v in good.items() if k != 'generation'}, 400),
            ({**good, 'generation': '1'}, 400),
            ({**good, 'generation': True}, 400),
            ({**good, 'generation': good['generation'] + 1}, 409),
            ({**good, 'key': 'Food'}, 400),
            ({**good, 'key': 'rent'}, 400),
            ({**good, 'value': 5}, 400),
            ({**good, 'value': '1' * 65}, 400),
            ({**good, 'trusted': 'yes'}, 400),
            ({**good, 'extra': 1}, 400),
            ({k: v for k, v in good.items() if k != 'trusted'}, 400),
            ([good], 400),
            (b'{not json', 400),
            (b'\xff\xfe', 400),
            (b'{"token":"' + b'a' * 2000 + b'"}', 413),
        ]
        for body, status in cases:
            response, payload = self.request('POST', '/api/submit', body)
            self.assertEqual(response.status, status, body if not isinstance(body, bytes) else body[:20])
            self.assertTrue(re.fullmatch(rb'[a-z_]+', payload), payload)
        self.assertEqual(self.request('POST', '/api/submit', good, content_type='text/plain')[0].status, 415)
        self.assertEqual(self.request('POST', '/api/nowhere', good)[0].status, 404)
        self.assert_unchanged(before)

    def test_rejects_missing_length_and_chunked(self):
        before = self.server.state()
        with socket.create_connection((fixture.HOST, self.server.port), timeout=5) as sock:
            sock.sendall((f'POST /api/submit HTTP/1.1\r\nHost: 127.0.0.1:{self.server.port}\r\n'
                          f'Origin: {self.server.origin}\r\nContent-Type: application/json\r\n'
                          'Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n').encode())
            self.assertIn(b' 411 ', sock.recv(4096).split(b'\r\n')[0] + b' ')
        with socket.create_connection((fixture.HOST, self.server.port), timeout=5) as sock:
            sock.sendall((f'POST /api/submit HTTP/1.1\r\nHost: 127.0.0.1:{self.server.port}\r\n'
                          f'Origin: {self.server.origin}\r\nContent-Type: application/json\r\n\r\n').encode())
            self.assertIn(b' 411', sock.recv(4096).split(b'\r\n')[0])
        self.assert_unchanged(before)

    def test_ledger_is_bounded(self):
        for index in range(fixture.MAX_RECORDS):
            self.server.ledger.add_input('simulated', 'books', str(index + 1), False)
        response, payload = self.page_post('/api/input', key='books', value='0', trusted=True)
        self.assertEqual((response.status, payload), (429, b'ledger_full'))

    def test_state_has_no_tokens(self):
        self.page_post('/api/input', key='food', value='9', trusted=True)
        raw = self.request('GET', '/api/state', origin=None)[1].decode()
        self.assertNotIn(self.server.page_token, raw)
        self.assertNotIn(self.server.control_token, raw)

    def test_close_releases_port(self):
        with fixture.serve_expense_fixture() as other:
            port = other.port
        with self.assertRaises(OSError):
            socket.create_connection((fixture.HOST, port), timeout=1).close()


class ExpenseFixtureDisconnectTest(unittest.TestCase):
    """One real submit request through the handler, with the reply stream failing on cue."""

    PORT = 8800

    def handle_submit(self, *writes):
        """Runs one submit synchronously; `writes` is the reply stream's side effect per write."""
        config = SimpleNamespace(port=self.PORT, origin=f'http://{fixture.HOST}:{self.PORT}',
                                 page_token='a' * 32, control_token='b' * 32, ledger=fixture.Ledger())
        body = json.dumps({'token': config.page_token, 'generation': config.ledger.generation,
                           'key': 'food', 'value': '18000', 'trusted': True}).encode()
        handler = fixture._Handler.__new__(fixture._Handler)
        handler.server, handler.client_address = SimpleNamespace(fixture=config), None
        handler.close_connection = True
        handler.rfile = io.BytesIO(
            f'POST /api/submit HTTP/1.1\r\nHost: {fixture.HOST}:{self.PORT}\r\nOrigin: {config.origin}\r\n'
            f'Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n'.encode() + body)
        handler.wfile = mock.Mock(**{'write.side_effect': list(writes)})
        try:
            handler.handle_one_request()
        finally:
            # Handled exactly once whatever happened to the reply: one record, never a duplicate.
            self.assertEqual([(r['key'], r['attempt']) for r in config.ledger.submissions], [('food', 1)])
        return handler

    def test_reply_paths(self):
        # Write 1 is the status line and headers (end_headers), write 2 the body.
        for writes in ([BrokenPipeError()], [None, BrokenPipeError()],
                       [ConnectionResetError()], [None, ConnectionResetError()]):
            with self.subTest(writes=writes):
                handler = self.handle_submit(*writes)
                self.assertTrue(handler.close_connection)
                self.assertEqual(handler.wfile.write.call_count, len(writes), 'no retry after the disconnect')
        # (TimeoutError is left out: handle_one_request itself treats it as a request timeout.)
        for error in (OSError(5, 'io'), ValueError('closed file')):
            with self.subTest(error=type(error).__name__), self.assertRaises(type(error)):
                self.handle_submit(None, error)
        handler = self.handle_submit(None, None)
        head, body = (call.args[0] for call in handler.wfile.write.call_args_list)
        self.assertTrue(head.startswith(f'{handler.protocol_version} 200 '.encode()))
        self.assertEqual(json.loads(body), {'accepted': True, 'duplicate': False})


class ExpenseFixtureCliTest(unittest.TestCase):
    def test_cli_serves_until_interrupted(self):
        import os
        import signal
        import subprocess
        import sys
        script = os.path.join(os.path.dirname(fixture.__file__), 'live_expense_server.py')
        proc = subprocess.Popen([sys.executable, '-B', script], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        try:
            lines = [proc.stdout.readline() for _ in range(3)]
            url = re.search(r'http://127\.0\.0\.1:(\d+)/expense', lines[1])
            self.assertIsNotNone(url, lines)
            conn = http.client.HTTPConnection('127.0.0.1', int(url.group(1)), timeout=5)
            conn.request('GET', '/expense')
            self.assertEqual(conn.getresponse().status, 200)
            conn.close()
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
        self.assertEqual(proc.returncode, 0)


if __name__ == '__main__':
    unittest.main()
