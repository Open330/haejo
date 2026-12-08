"""Public CLI upload boundary against an owned browser and independent inbox."""
try:
    from tests import _isolation  # noqa: F401
    from tests._artifacts import requires_signed_build
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
    from _artifacts import requires_signed_build
import base64
import contextlib
import copy
import io
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from haejo import cli
from haejo import web_upload_cli
from haejo.browser_upload import BrowserUploadFile, BrowserUploadScope
from haejo.flow import ReplayResult, Selector
from haejo.web_upload_cli import load_registration, ConfigurationRefused, _canonical_url
from tests import test_delivery_receipt_integration as fixture_module


class WebUploadCLIDiagnosticTests(unittest.TestCase):
    def test_unverified_receipt_reports_inbox_check(self):
        selector = Selector(title='attachments')
        origin = 'https://fixture.invalid'
        scope = BrowserUploadScope(origin, selector, selector, (BrowserUploadFile('fixture.txt', b'fixture'),))
        registration = web_upload_cli.Registration('owned', origin + '/', scope,
            {'account': 'sender', 'recipient': 'receiver', 'text': 'fixture', 'request_id': 'fixture-request'},
            {}, selector, .5)
        replay_result = ReplayResult()
        replay_result.ok = False
        replay_result.events.append({'state': 'dispatched'})
        replay_result.log.append({'error': 'commit_unverified', 'effect': 'unknown',
                                  'detail': 'delivery_not_observed_before_deadline'})
        with patch('haejo.browser.BrowserDriver') as browser, \
             patch('haejo.browser_upload.BrowserUploadDriver') as adapter, \
             patch('haejo.web_upload_cli.build_opener'), \
             patch('haejo.flow.replay', return_value=replay_result) as replay:
            adapter.return_value.parameters.return_value = {'scope': 'owned', 'attachment_digest': scope.digest}
            result = web_upload_cli.execute(registration, confirm=lambda _: True)

        replay.assert_called_once()
        browser.return_value.close.assert_called_once()
        self.assertFalse(result['ok'])
        self.assertEqual(0, result['confirmed_receipts'])
        self.assertEqual(replay_result.log, result['log'])
        self.assertIn('Do not resend', result.get('next', ''))
        self.assertIn('receiving inbox', result['next'])

    def test_invalid_registration_reports_fixed_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'registration.json'
            config.write_text('{"version": 1, "version": 1}')
            config.chmod(0o600)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = web_upload_cli.main([str(config), '--scope', 'owned', '--check'])
        self.assertEqual(1, code)
        result = json.loads(output.getvalue())
        self.assertEqual('web_upload_refused', result['error'])
        self.assertEqual('ConfigurationRefused', result['error_class'])
        self.assertEqual('duplicate_json_key', result.get('reason'))

    def test_interrupt_warns_against_resending_without_report(self):
        stderr = io.StringIO()
        with patch('haejo.web_upload_cli.load_registration'), \
             patch('haejo.web_runtime.headless_readiness', return_value={'ready': True}), \
             patch('haejo.web_runtime.activate', return_value=True), \
             patch('haejo.web_upload_cli.execute', side_effect=KeyboardInterrupt) as execute, \
             contextlib.redirect_stderr(stderr):
            with self.assertRaises(KeyboardInterrupt):
                web_upload_cli.main(['/fixture.json', '--scope', 'owned', '--yes'])
        execute.assert_called_once()
        self.assertIn('Do not resend', stderr.getvalue())
        self.assertIn('receiving inbox', stderr.getvalue())

    def test_interrupt_report_preserves_unknown_effect(self):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / 'interrupted.json'
            with patch('haejo.web_upload_cli.load_registration'), \
                 patch('haejo.web_runtime.headless_readiness', return_value={'ready': True}), \
                 patch('haejo.web_runtime.activate', return_value=True), \
                 patch('haejo.web_upload_cli.execute', side_effect=KeyboardInterrupt), \
                 contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(KeyboardInterrupt):
                    web_upload_cli.main(['/fixture.json', '--scope', 'owned', '--yes', '--report', str(report)])
            result = json.loads(report.read_text())
            self.assertEqual(0o600, report.stat().st_mode & 0o777)
        self.assertFalse(result['ok'])
        self.assertEqual('web_upload_interrupted', result['error'])
        self.assertEqual('unknown', result['effect'])
        self.assertIn('Do not resend', result['next'])


class _Request:
    def __init__(self, method, url):
        self.method, self.url = method, url


class _Route:
    def __init__(self, method, url):
        self.request = _Request(method, url)
        self.outcome = None
    def continue_(self):
        self.outcome = 'continued'
    def abort(self, reason):
        self.outcome = ('aborted', reason)


class _Socket:
    def __init__(self, url):
        self.url, self.closed = url, False
    def close(self):
        self.closed = True


class SubmitGuardUnitTests(unittest.TestCase):
    """Dummy inputs and mock routes only; no browser, page or network."""
    SUBMIT = {'url': 'https://upload.invalid/api/send', 'method': 'POST'}

    def guard(self):
        return web_upload_cli.SubmitGuard(dict(self.SUBMIT))

    def test_redaction_keeps_only_origin_and_path(self):
        redact = web_upload_cli._redact_location
        cases = {
            'https://user:hunter2@upload.invalid:8443/a/b?token=SECRET#frag-SECRET': 'https://upload.invalid:8443/a/b',
            'http://UPLOAD.invalid/x?q=1': 'http://upload.invalid/x',
            'wss://socket.invalid/live?session=SECRET': 'wss://socket.invalid/live',
            'http://[::1]:9/p#SECRET': 'http://[::1]:9/p',
            'data:text/plain;base64,U0VDUkVU': 'data:',
            'blob:https://upload.invalid/uuid-SECRET': 'blob:',
            'javascript:alert(SECRET)': 'javascript:',
            'http://upload.invalid:99999/p': 'unknown:',
            '': 'unknown:',
            None: 'unknown:',
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(expected, redact(url))
                self.assertNotIn('SECRET', redact(url)); self.assertNotIn('hunter2', redact(url))
        self.assertEqual(len('https://upload.invalid') + 256,
                         len(redact('https://upload.invalid/' + 'p' * 1000)))

    def test_read_requests_and_the_registered_submit_continue(self):
        guard = self.guard()
        routes = [_Route(m, 'https://other.invalid/x?y=1') for m in ('GET', 'HEAD', 'OPTIONS')]
        routes += [_Route('POST', 'https://UPLOAD.invalid:443/api/send'), _Route('POST', 'https://upload.invalid/api/send')]
        for route in routes:
            guard.route(route)
        self.assertEqual(['continued'] * 5, [r.outcome for r in routes])
        self.assertEqual(2, guard.submitted); self.assertEqual([], guard.blocked)

    def test_refused_branches_abort_and_log_only_redacted_location(self):
        guard = self.guard()
        refused = [('POST', 'https://upload.invalid/api/other?k=SECRET'),
                   ('PUT', 'https://upload.invalid/api/send'),
                   ('DELETE', 'https://upload.invalid/api/send'),
                   ('PATCH', 'https://elsewhere.invalid/api/send#SECRET'),
                   ('POST', 'https://user:SECRET@upload.invalid/api/send'),
                   ('POST', 'data:text/plain,SECRET')]
        routes = [_Route(m, u) for m, u in refused]
        for route in routes:
            guard.route(route)
        self.assertTrue(all(r.outcome == ('aborted', 'blockedbyclient') for r in routes))
        self.assertEqual(0, guard.submitted)
        self.assertEqual(['https://upload.invalid/api/other', 'https://upload.invalid/api/send',
                          'https://upload.invalid/api/send', 'https://elsewhere.invalid/api/send',
                          'https://upload.invalid/api/send', 'data:'], [b['url'] for b in guard.blocked])
        self.assertNotIn('SECRET', json.dumps(guard.blocked))

    def test_websocket_is_closed_without_connecting_and_logged_redacted(self):
        guard, socket = self.guard(), _Socket('wss://socket.invalid/live?session=SECRET')
        guard.socket(socket)
        self.assertTrue(socket.closed)
        self.assertEqual([{'method': 'WEBSOCKET', 'url': 'wss://socket.invalid/live'}], guard.blocked)

    def test_install_requires_websocket_routing(self):
        class OldContext:
            def __init__(self): self.routes = []
            def route(self, *args): self.routes.append(args)
        old = OldContext()
        with self.assertRaises(ConfigurationRefused) as raised:
            self.guard().install(old)
        self.assertEqual('submit_guard_requires_websocket_routing', str(raised.exception))
        self.assertEqual([], old.routes, 'nothing is half-installed')
        class Context(OldContext):
            def route_web_socket(self, *args): self.routes.append(('ws',) + args)
        current, guard = Context(), self.guard()
        guard.install(current)
        self.assertEqual([('**/*', guard.route), ('ws', '**/*', guard.socket)], current.routes)

    def test_report_without_blocked_requests_is_unchanged(self):
        output = {'ok': True, 'confirmed_receipts': 1}
        self.assertEqual({'ok': True, 'confirmed_receipts': 1}, self.guard().report(dict(output)))

    def test_blocked_request_after_confirmed_delivery_is_not_success(self):
        guard = self.guard()
        guard.route(_Route('POST', 'https://upload.invalid/api/send'))
        guard.route(_Route('POST', 'https://upload.invalid/leak?x=SECRET'))
        output = guard.report({'ok': True, 'confirmed_receipts': 1})
        self.assertFalse(output['ok']); self.assertEqual('unregistered_request_blocked', output['error'])
        self.assertEqual(1, output['confirmed_receipts']); self.assertEqual(1, output['registered_submits'])
        self.assertIn('Do not resend', output['next']); self.assertIn('delivered', output['next'])
        self.assertNotIn('SECRET', json.dumps(output))

    def test_blocked_request_without_delivery_keeps_reconcile_advice(self):
        guard = self.guard()
        guard.socket(_Socket('ws://socket.invalid/'))
        output = guard.report({'ok': False, 'next': web_upload_cli._RECONCILE_UPLOAD})
        self.assertIn('blocked it in the browser', output['next'])
        self.assertTrue(output['next'].endswith(web_upload_cli._RECONCILE_UPLOAD))
        self.assertNotIn('error', output)

    def test_execute_refuses_before_navigation_when_guard_cannot_install(self):
        class Page:
            class context:
                route = staticmethod(lambda *a: None)
        class Browser:
            visited = []
            def __init__(self): self._page = Page()
            def goto(self, url): self.visited.append(url)
            def close(self): pass
        registration = web_upload_cli.Registration(
            'owned', 'https://upload.invalid/', BrowserUploadScope('https://upload.invalid', Selector(title='a'),
                Selector(title='a'), (BrowserUploadFile('a.txt', b'dummy', 'text/plain'),)),
            {'request_id': 'r', 'inbox_url': 'https://upload.invalid/inbox/r', 'headers': {},
             'submit': dict(self.SUBMIT)}, {}, Selector(title='Send'), 1.0)
        with patch('haejo.browser.BrowserDriver', Browser):
            with self.assertRaises(ConfigurationRefused) as raised:
                web_upload_cli.execute(registration, confirm=lambda review: self.fail('no approval prompt'))
        self.assertEqual('submit_guard_requires_websocket_routing', str(raised.exception))
        self.assertEqual([], Browser.visited)


class SubmitRegistrationUnitTests(unittest.TestCase):
    """Configuration checks with dummy files; runs without Playwright."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        attachment = self.root / 'dummy.txt'; attachment.write_bytes(b'dummy')
        self.config = {'version': 1, 'url': 'https://upload.invalid/', 'scopes': {'owned': {
            'opener': {'title': 'attachments'}, 'chooser': {'title': 'attachments'},
            'files': [{'path': str(attachment), 'filename': 'dummy.txt', 'mime_type': 'text/plain'}],
            'receipt': {'account': 'a', 'recipient': 'r', 'text': 't', 'request_id': 'id',
                'request_control': {'role': 'button', 'title': 'Send'}, 'request_attribute': 'data-request',
                'fields': {n: {'title': n} for n in ('account', 'recipient', 'body')},
                'inbox_url': 'https://upload.invalid/inbox/id', 'headers': {}, 'timeout_seconds': 1}}}}

    def load(self, submit):
        self.config['scopes']['owned']['receipt']['submit'] = submit
        path = self.root / 'registration.json'
        path.unlink(missing_ok=True)
        path.write_text(json.dumps(self.config)); path.chmod(0o600)
        return load_registration(path, 'owned')

    def test_submit_is_canonicalized(self):
        registration = self.load({'url': 'HTTPS://UPLOAD.invalid:443/send', 'method': 'PUT'})
        self.assertEqual({'url': 'https://upload.invalid/send', 'method': 'PUT'}, registration.receipt['submit'])

    def test_invalid_submit_is_refused(self):
        for submit in ({'url': 'https://upload.invalid/send', 'method': 'GET'},
                       {'url': 'https://upload.invalid/send', 'method': 'post'},
                       {'url': 'https://upload.invalid/send#x', 'method': 'POST'},
                       {'url': 'https://user:pw@upload.invalid/send', 'method': 'POST'},
                       {'url': 'ftp://upload.invalid/send', 'method': 'POST'},
                       {'url': 'https://upload.invalid/send'},
                       {'url': 'https://upload.invalid/send', 'method': 'POST', 'extra': 1},
                       ['https://upload.invalid/send', 'POST'], None):
            with self.subTest(submit=submit), self.assertRaises(ConfigurationRefused):
                self.load(submit)


@unittest.skipUnless(importlib.util.find_spec('playwright'), 'optional Playwright required')
class WebUploadCLITests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.DeliveryReceiptIntegrationTests()
        self.fixture.auto_upload = True
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.fixture.driver.close()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.file = self.root / '검토.txt'
        self.data = '소유 첨부 원문 🧪'.encode()
        self.file.write_bytes(self.data)
        f = self.fixture
        f.attachment_payload = [{'filename':self.file.name,'content':base64.b64encode(self.data).decode()}]
        self.config = {'version':1,'url':f.origin+'/', 'scopes': {'owned': {
            'opener':{'title':'attachments'},'chooser':{'title':'attachments'},
            'files':[{'path':str(self.file),'filename':self.file.name,'mime_type':'text/plain'}],
            'receipt':{'account':'fixture-sender','recipient':'fixture-recipient','text':f.text,
                'request_id':f.request_id,'request_control':{'role':'button','title':'Send'},
                'request_attribute':'data-request','fields':{name:{'title':name} for name in ('account','recipient','body')},
                'inbox_url':f.origin+'/inbox/'+f.request_id,
                'headers':{'X-Inbox-Reader':f.reader_key}, 'timeout_seconds':.5}}}}
        self.path = self.root/'registration.json'
        self.write_config()

    def write_config(self):
        self.path.write_text(json.dumps(self.config,ensure_ascii=False))
        self.path.chmod(0o600)

    def run_cli(self, *options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(['web-upload',str(self.path),'--scope','owned',*options])
        self.assertNotIn(self.fixture.reader_key, output.getvalue())
        return code, json.loads(output.getvalue().splitlines()[-1])

    def test_check_reads_only_selected_registration_without_browser_or_network(self):
        self.config['scopes']['unselected'] = {'files':[{'path':'/does/not/exist'}]}
        self.write_config()
        with patch('haejo.browser.BrowserDriver', side_effect=AssertionError('no browser')):
            code, result = self.run_cli('--check')
        self.assertEqual(0,code); self.assertFalse(result['authorizes_input'])
        self.assertEqual(0,self.fixture.posts); self.assertEqual(0,self.fixture.inbox_reads)

    def test_snapshot_is_immutable_after_original_file_changes(self):
        registered = load_registration(self.path,'owned')
        self.file.write_bytes(b'changed')
        self.assertEqual(self.data,registered.scope.files[0].content)

    def test_symlink_and_nonprivate_configuration_refuse_before_browser(self):
        self.path.chmod(0o644)
        with patch('haejo.browser.BrowserDriver', side_effect=AssertionError('no browser')):
            self.assertEqual(1,self.run_cli('--yes')[0])
            self.path.chmod(0o600)
            self.file.unlink(); self.file.symlink_to(self.path)
            self.assertEqual(1,self.run_cli('--yes')[0])
        self.assertEqual(0,self.fixture.posts)

    def test_no_terminal_approval_means_no_input(self):
        with patch('sys.stdin.isatty',return_value=False):
            code,result=self.run_cli()
        self.assertEqual(1,code); self.assertEqual('approval_declined',result['error'])
        self.assertEqual([],result['events']); self.assertEqual(0,self.fixture.posts)

    def test_public_upload_confirms_independent_exact_receipt(self):
        report=self.root/'report.json'
        code,result=self.run_cli('--yes','--report',str(report))
        self.assertEqual(0,code,result)
        self.assertEqual(1,result['confirmed_receipts']); self.assertEqual(1,self.fixture.posts)
        self.assertEqual('confirmed',result['events'][0]['state'])
        self.assertEqual(result,json.loads(report.read_text()))
        self.assertEqual(0o600,report.stat().st_mode & 0o777)
        self.assertEqual(self.fixture.attachment_payload,self.fixture.messages[self.fixture.request_id]['attachments'])

    def register_submit(self, path='/send', method='POST'):
        self.config['scopes']['owned']['receipt']['submit'] = {'url': self.fixture.origin + path, 'method': method}
        self.write_config()

    def serve_page_sending_to(self, path):
        handler = self.fixture.server.RequestHandlerClass
        original = handler.reply
        def reply(h, code, value, content_type='application/json'):
            if content_type == 'text/html':
                value = value.replace("fetch('/send'", f"fetch('{path}'")
            return original(h, code, value, content_type)
        handler.reply = reply
        self.addCleanup(setattr, handler, 'reply', original)

    def test_registered_submit_destination_delivers_once_and_is_reviewed(self):
        self.register_submit()
        reviews = []
        real = web_upload_cli.execute
        def spy(registration, *, confirm, **kwargs):
            return real(registration, confirm=lambda review: reviews.append(review) or confirm(review), **kwargs)
        with patch.object(web_upload_cli, 'execute', spy):
            code, result = self.run_cli('--yes')
        self.assertEqual(0, code, result)
        self.assertEqual(1, result['confirmed_receipts']); self.assertEqual(1, self.fixture.posts)
        self.assertNotIn('blocked_requests', result)
        self.assertEqual({'url': self.fixture.origin + '/send', 'method': 'POST'}, reviews[0]['submit'])

    def test_changed_same_origin_submit_path_is_blocked_before_transmit(self):
        self.register_submit()
        self.serve_page_sending_to('/send-elsewhere')
        code, result = self.run_cli('--yes')
        self.assertEqual(1, code)
        self.assertEqual(0, self.fixture.posts, 'an unregistered destination must receive nothing')
        self.assertEqual([{'method': 'POST', 'url': self.fixture.origin + '/send-elsewhere'}], result['blocked_requests'])
        self.assertEqual(0, result['registered_submits'])
        self.assertIn('blocked it in the browser', result['next']); self.assertIn('Do not resend', result['next'])

    def test_changed_submit_method_is_blocked(self):
        self.register_submit(method='PUT')
        code, result = self.run_cli('--yes')
        self.assertEqual(1, code); self.assertEqual(0, self.fixture.posts)
        self.assertEqual('POST', result['blocked_requests'][0]['method'])

    def test_unregistered_submit_keeps_previous_after_the_fact_check(self):
        self.serve_page_sending_to('/send-elsewhere')
        code, result = self.run_cli('--yes')
        self.assertEqual(1, code); self.assertEqual(1, self.fixture.posts)
        self.assertNotIn('blocked_requests', result)
        self.assertEqual(web_upload_cli._RECONCILE_UPLOAD, result['next'])

    def test_invalid_submit_destination_refuses_before_browser(self):
        for submit in ({'url': self.fixture.origin + '/send', 'method': 'GET'},
                       {'url': self.fixture.origin + '/send#x', 'method': 'POST'},
                       {'url': self.fixture.origin + '/send'},
                       {'url': self.fixture.origin + '/send', 'method': 'POST', 'extra': 1}):
            with self.subTest(submit=submit):
                self.config['scopes']['owned']['receipt']['submit'] = submit
                self.write_config()
                with patch('haejo.browser.BrowserDriver', side_effect=AssertionError('no browser')):
                    code, result = self.run_cli('--yes')
                self.assertEqual(1, code); self.assertEqual('web_upload_refused', result['error'])
        self.assertEqual(0, self.fixture.posts)

    def test_equivalent_loopback_urls_deliver_exactly_once(self):
        # Both navigation and the authenticated inbox use their canonical URL.
        for host in ('LOCALHOST', '127.1', '0x7f000001'):
            with self.subTest(host=host):
                alternate = self.fixture.origin.replace('127.0.0.1', host)
                self.config['url'] = alternate + '/'
                self.config['scopes']['owned']['receipt']['inbox_url'] = alternate + '/inbox/' + self.fixture.request_id
                self.fixture.messages.clear()
                before = self.fixture.posts
                self.write_config()
                code, result = self.run_cli('--yes')
                self.assertEqual(0, code, result)
                self.assertEqual(1, result['confirmed_receipts'])
                self.assertEqual(before + 1, self.fixture.posts)
                message = self.fixture.messages[self.fixture.request_id]
                self.assertEqual(self.fixture.attachment_payload, message['attachments'])
                self.assertEqual(self.fixture.text, message['body'])
                self.assertEqual('fixture-sender', message['account'])
                self.assertEqual('fixture-recipient', message['recipient'])

    def test_url_canonicalization_matches_blank_browser_without_navigation(self):
        from playwright.sync_api import sync_playwright
        urls = ['HTTP://LOCALHOST:80/a', 'https://example.com:443/',
                'https://faß.de/검토', 'https://BÜCHER.example/a b',
                'https://example。com/', 'http://[0:0:0:0:0:0:0:1]:80/',
                'http://127.1:8080/', 'http://0177.0.0.1/', 'http://0x7f000001/',
                'https://example.com/a/../b?x=한글']
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                for value in urls:
                    with self.subTest(value=value):
                        expected = page.evaluate('(s) => { const u = new URL(s); return [u.href, u.origin]; }', value)
                        self.assertEqual(tuple(expected), _canonical_url(value))
                self.assertEqual('about:blank', page.url)
            finally:
                browser.close()
        self.assertEqual(0, self.fixture.posts)
        self.assertEqual(0, self.fixture.inbox_reads)

    def test_ambiguous_or_invalid_urls_refuse_before_attachment_read(self):
        values = ['http://@example.com/', 'http://user:pass@example.com/',
                  'http://example.com/#', 'http://example.com/#fragment',
                  ' http://example.com/', 'http://example.com/ ',
                  'http://example.com/\x7f', 'http://example.com/\n',
                  'http://example.com\\@other.example/', 'http:example.com',
                  'http:///example.com/', 'http://example.com:65536/',
                  'http://[broken]/', 'file:///tmp/a', 'http://%40example.com/']
        from haejo.web_upload_cli import _snapshot
        for value in values:
            with self.subTest(value=value):
                self.config['url'] = value
                self.write_config()
                with patch('haejo.web_upload_cli._snapshot', wraps=_snapshot) as snapshot:
                    with self.assertRaises(ConfigurationRefused):
                        load_registration(self.path, 'owned')
                    self.assertEqual(1, snapshot.call_count)
        self.assertEqual(0, self.fixture.posts)

    def test_missing_url_dependency_refuses_without_browser(self):
        with patch.dict('sys.modules', {'ada_url': None}):
            with self.assertRaisesRegex(ConfigurationRefused, 'web_url_dependency_required'):
                _canonical_url('https://example.com/')

    def test_corrupt_receiver_attachment_stops_without_resend(self):
        self.fixture.mode='corrupt_attachment'
        code,result=self.run_cli('--yes')
        self.assertEqual(1,code,result); self.assertEqual(0,result['confirmed_receipts'])
        self.assertEqual(1,self.fixture.posts); self.assertNotEqual('confirmed',result['events'][0]['state'])

    def test_wrong_account_or_request_identity_never_selects(self):
        for key in ('account','request_id'):
            with self.subTest(key=key):
                config=copy.deepcopy(self.config)
                self.config['scopes']['owned']['receipt'][key]='wrong'
                self.write_config()
                code,result=self.run_cli('--yes')
                self.assertEqual(1,code,result); self.assertEqual(0,self.fixture.posts)
                self.config=config

    def test_existing_report_is_not_overwritten_and_does_not_dispatch(self):
        report=self.root/'report.json';report.write_text('original')
        self.assertEqual(1,self.run_cli('--yes','--report',str(report))[0])
        self.assertEqual('original',report.read_text());self.assertEqual(0,self.fixture.posts)

    def test_interruption_keeps_closed_report_and_original_interrupt(self):
        report=self.root/'interrupted.json'
        with patch('haejo.web_upload_cli.execute',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):self.run_cli('--yes','--report',str(report))
        result=json.loads(report.read_text())
        self.assertFalse(result['ok']);self.assertEqual('unknown',result['effect'])
        self.assertEqual('web_upload_interrupted',result['error'])
        self.assertEqual(0,self.fixture.posts)

    def test_absent_receipt_after_selection_never_completes_or_resends(self):
        self.fixture.mode='noop'
        code,result=self.run_cli('--yes')
        self.assertEqual(1,code,result);self.assertEqual(0,result['confirmed_receipts'])
        self.assertEqual(1,self.fixture.posts)
        self.assertEqual('dispatched',result['events'][0]['state'])
        self.assertEqual('commit_unverified',result['log'][-1]['error'])

    def test_inbox_authentication_refusal_prevents_selection(self):
        self.config['scopes']['owned']['receipt']['headers']['X-Inbox-Reader']='invalid'
        self.write_config()
        code,result=self.run_cli('--yes')
        self.assertEqual(1,code,result);self.assertEqual(0,self.fixture.posts)

    def test_duplicate_json_keys_refuse_even_when_last_value_is_valid(self):
        text=self.path.read_text().replace('"version": 1','"version": 0, "version": 1')
        self.path.write_text(text)
        with self.assertRaises(ConfigurationRefused):load_registration(self.path,'owned')

    def test_fifo_attachment_is_refused_without_blocking(self):
        self.file.unlink();os.mkfifo(self.file)
        with self.assertRaises(ConfigurationRefused):load_registration(self.path,'owned')

    def test_inbox_redirect_cannot_forward_reader_credentials(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                requests.append(self.path)
                self.send_response(302)
                self.send_header('Location','/credential-target')
                self.send_header('Content-Length','0')
                self.end_headers()
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            self.config['scopes']['owned']['receipt']['inbox_url']=f'http://127.0.0.1:{server.server_port}/start'
            self.write_config()
            code,result=self.run_cli('--yes')
            self.assertEqual(1,code,result);self.assertEqual(0,self.fixture.posts)
            self.assertEqual(['/start'],requests)
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)

    @requires_signed_build
    def test_signed_entry_and_journal_restart_do_not_send_twice(self):
        journal=self.root/'journal'; journal.mkdir(mode=0o700)
        # Exercise this checkout's signed entry, not an unrelated installed
        # preview selected through the person's global command alias.
        command=[str(Path(__file__).resolve().parents[1]/'launcher/haejo'),'web-upload',str(self.path),'--scope','owned','--yes',
                 '--journal-dir',str(journal)]
        first=subprocess.run(command,capture_output=True,text=True,timeout=30)
        self.assertEqual(0,first.returncode,first.stdout+first.stderr)
        self.assertEqual(1,json.loads(first.stdout.splitlines()[-1])['confirmed_receipts'])
        original={p.name:p.read_bytes() for p in journal.iterdir()}
        self.assertTrue(original)
        # Remove receiving proof to exercise the durable input barrier itself.
        # This is fixture fault injection, not a proposed recovery operation.
        self.fixture.messages.clear()
        second=subprocess.run(command,capture_output=True,text=True,timeout=30)
        self.assertNotEqual(0,second.returncode,second.stdout+second.stderr)
        self.assertEqual(1,self.fixture.posts)
        result=json.loads(second.stdout.splitlines()[-1])
        self.assertEqual('dispatch_journal_requires_reconciliation',result['log'][-1]['detail']['error'])
        self.assertEqual(original,{p.name:p.read_bytes() for p in journal.iterdir()})
        self.assertNotIn(self.fixture.reader_key,first.stdout+second.stdout)
