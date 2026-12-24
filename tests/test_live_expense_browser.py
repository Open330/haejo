"""Headless browser run of the Haejo Live expense fixture.

A real browser engine (Playwright Chromium headless shell, and WebKit when
installed) loads http://127.0.0.1:<port>/expense in a fresh ephemeral context
and types and clicks like a person would. The server ledger, never the
page or Playwright, decides what was received. No user profile, no network
beyond the loopback fixture (every other request is aborted and counted), no
installs or downloads, no desktop app, no Safari. The first group proves the
fixture's own JavaScript and ledger.

The `test_live_*` group joins the REAL Python LiveSession, live_intent
classifier and live_screen selector to this page through the test-only
DomDriver/MenuChannel (tests/fixtures/live_browser_driver.py): Korean
utterances in, the card's confirm line from a simulated button, one Playwright
fill/click as the input. The launcher, Swift helper, Accessibility, Safari,
menu app and microphone are NOT involved; outcomes are judged by the server
ledger the page reports to.

Runs when `playwright` and its browsers are already installed, else skips.
    HAEJO_LIVE_BROWSER=0        skip always
    HAEJO_LIVE_BROWSER=require  fail instead of skipping when unavailable
    .venv/bin/python -B -m unittest tests.test_live_expense_browser
"""
import http.client
import json
import os
import random
import secrets
import time
import unittest
from urllib.parse import urlsplit

try:
    from tests.fixtures import live_expense_server as fixture
    from tests.fixtures.live_browser_driver import (SIMULATED_BUNDLE, SIMULATED_PID, SIMULATED_WINDOW,
                                                     DomDriver, MenuChannel)
except ImportError:
    from fixtures import live_expense_server as fixture
    from fixtures.live_browser_driver import (SIMULATED_BUNDLE, SIMULATED_PID, SIMULATED_WINDOW,
                                              DomDriver, MenuChannel)

MODE = os.environ.get('HAEJO_LIVE_BROWSER', '').strip().lower()
# What the page may ask for: the page itself, the read-only layout poll and
# its own reports. Anything else is a fixture bug.
ALLOWED = {('GET', '/expense'), ('GET', '/api/layout'), ('POST', '/api/input'),
           ('POST', '/api/submit'), ('POST', '/api/ack')}


def _brief(text, limit=160):
    """One printable line, bounded: enough to name an error, never a dump."""
    line = str(text).splitlines()[0] if str(text) else ''
    return ''.join(ch if ch.isprintable() else '?' for ch in line)[:limit]


class _BrowserCase:
    ENGINE = None

    @classmethod
    def setUpClass(cls):
        if MODE in ('0', 'off', 'skip'):
            raise unittest.SkipTest('HAEJO_LIVE_BROWSER=0')
        try:
            from playwright.sync_api import sync_playwright
            cls._pw = sync_playwright().start()
        except Exception as error:   # missing package or driver
            cls._unavailable(f'playwright unavailable ({type(error).__name__})')
        try:
            cls.browser = getattr(cls._pw, cls.ENGINE).launch(headless=True)
        except Exception as error:   # browser not installed for this playwright
            cls._pw.stop()
            cls._unavailable(f'{cls.ENGINE} unavailable ({type(error).__name__})')

    @classmethod
    def _unavailable(cls, reason):
        if MODE in ('1', 'require'):
            raise RuntimeError(reason)
        raise unittest.SkipTest(reason)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls._pw.stop()

    def setUp(self):
        cm = fixture.serve_expense_fixture(run_id=f'{self.ENGINE}-unit')
        self.server = cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        self.requests, self.blocked, self.errors = [], [], []
        self.context = self.browser.new_context(service_workers='block', locale='ko-KR',
                                                accept_downloads=False)
        self.addCleanup(self.context.close)
        self.context.route('**/*', self._gate)
        self.page = self.context.new_page()
        self.page.on('pageerror', self._page_error)
        self.page.on('console', lambda msg: msg.type == 'error' and self.errors.append(
            'network' if msg.text.startswith('Failed to load resource') else f'console: {_brief(msg.text)}'))
        self.addCleanup(self._check_traffic)
        self.page.goto(self.server.url)
        self.assertEqual(self.page.url, self.server.url)

    def _gate(self, route):
        request = route.request
        parts = urlsplit(request.url)
        origin = f'{parts.scheme}://{parts.netloc}'
        if origin != self.server.origin or parts.query or parts.fragment:
            self.blocked.append(request.method)
            return route.abort()
        self.requests.append((request.method, parts.path))
        route.continue_()

    def _page_error(self, error):
        # The page holds only synthetic fixture data, so the error's type and a
        # bounded first line of its message are safe to report and say what broke.
        self.errors.append(f'pageerror {_brief(getattr(error, "name", "") or "Error")}: '
                           f'{_brief(getattr(error, "message", ""))} @ {self.page.url == self.server.url}')

    def _check_traffic(self):
        self.assertEqual(self.blocked, [], 'off-origin request attempted')
        self.assertEqual(set(self.requests) - ALLOWED, set())
        self.assertEqual(self.errors, [], 'page script or CSP error')

    # -- helpers ----------------------------------------------------------
    def field(self, key):
        return self.page.locator(f'#{fixture.amount_id(key)}')

    def button(self, key):
        return self.page.locator(f'#{fixture.submit_id(key)}')

    def status(self, key):
        return self.page.locator(f'#{fixture.status_id(key)}')

    def wait_for(self, predicate, timeout=5.0, interval_ms=50):
        """Polls while letting Playwright dispatch events (the route gate runs in them)."""
        deadline = time.monotonic() + timeout
        while True:
            value = predicate()
            if value:
                return value
            if time.monotonic() > deadline:
                raise AssertionError('condition not met in time')
            self.page.wait_for_timeout(interval_ms)

    def values(self, key):
        return [r['value'] for r in self.server.inputs(key)]

    def settle(self, seconds=0.6):
        """Lets in-flight reports and a couple of polls land before asserting absence."""
        self.page.wait_for_timeout(int(seconds * 1000))

    def direct_submit(self, key, value):
        conn = http.client.HTTPConnection(fixture.HOST, self.server.port, timeout=5)
        try:
            body = json.dumps({'token': self.server.page_token, 'generation': self.server.generation,
                               'key': key, 'value': value, 'trusted': False})
            conn.request('POST', '/api/submit', body, {
                'Host': f'{fixture.HOST}:{self.server.port}', 'Content-Type': 'application/json',
                fixture.CONTROL_HEADER: self.server.control_token})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    # -- tests ------------------------------------------------------------
    def test_page_loads_accessible_and_scripted(self):
        page = self.page
        self.assertEqual(page.title(), f'해조 라이브 경비 테스트 {self.ENGINE}-unit')
        for key, label, value in fixture.ROWS:
            by_label = page.get_by_label(label, exact=True)
            self.assertEqual(by_label.get_attribute('id'), fixture.amount_id(key))
            self.assertEqual(by_label.input_value(), value)
            self.assertTrue(by_label.is_visible() and by_label.is_editable())
            self.assertTrue(self.button(key).is_enabled())
            self.assertEqual(self.status(key).inner_text(), fixture.STATUS_IDLE)
        self.assertEqual(page.get_by_role('button', name='제출', exact=True).count(), 3)
        self.assertEqual(page.get_by_role('status').count(), 3)
        self.status('food').focus()
        self.assertEqual(page.evaluate('document.activeElement.id'), fixture.status_id('food'))
        # The script runs: polling has reached the server.
        self.wait_for(lambda: ('GET', '/api/layout') in self.requests)

    def test_typing_records_each_new_value_and_invalid_writes(self):
        field = self.field('food')
        field.click()
        field.fill('')                       # clearing is an (invalid) write too
        self.page.keyboard.type('25')
        self.page.keyboard.type('a')
        self.page.keyboard.press('Backspace')
        self.page.keyboard.type('00')
        self.page.keyboard.press('Enter')     # must not submit
        self.page.keyboard.press('Tab')       # blur fires `change` with the same value
        self.wait_for(lambda: self.values('food')[-1:] == ['2500'])
        self.settle()
        records = self.server.inputs('food')
        self.assertEqual([r['value'] for r in records], ['', '2', '25', '25a', '25', '250', '2500'])
        self.assertEqual([r['valid'] for r in records], [False, True, True, False, True, True, True])
        self.assertTrue(all(r['channel'] == 'page' and r['trusted'] for r in records))
        self.assertEqual(self.server.submissions(), [])
        self.assertEqual(field.input_value(), '2500', 'value stays exactly as typed')

    def test_submit_once_then_locked_and_duplicates_only_direct(self):
        self.field('books').click()
        self.page.keyboard.type('7000')
        self.wait_for(lambda: self.values('books')[-1:] == ['7000'])
        self.button('books').click()
        self.wait_for(lambda: self.status('books').inner_text() == fixture.STATUS_SENT, timeout=5)
        self.assertTrue(self.button('books').is_disabled())
        # Further attempts through the page do nothing.
        self.button('books').click(force=True)
        self.button('books').evaluate('b => b.click()')
        self.page.keyboard.press('Enter')
        self.settle()
        (record,) = self.server.submissions('books')
        self.assertEqual((record['channel'], record['trusted'], record['value'], record['attempt'],
                          record['duplicate'], record['matches_last_input']),
                         ('page', True, '7000', 1, False, True))
        # A rapid double click on another row still yields exactly one record.
        self.button('food').dblclick()
        self.wait_for(lambda: self.server.submissions('food'))
        self.settle()
        self.assertEqual([r['attempt'] for r in self.server.submissions('food')], [1])
        self.assertTrue(self.button('food').is_disabled())
        # A direct request bypassing the page is still accounted as a duplicate.
        self.assertEqual(self.direct_submit('books', '7000'), (200, {'accepted': True, 'duplicate': True}))
        records = self.server.submissions('books')
        self.assertEqual([(r['channel'], r['attempt'], r['duplicate']) for r in records],
                         [('page', 1, False), ('simulated', 2, True)])
        # A reload in the same generation keeps submitted rows locked.
        self.page.reload()
        self.assertTrue(self.button('books').is_disabled())
        self.assertTrue(self.button('food').is_disabled())
        self.assertTrue(self.button('transport').is_enabled())

    def test_uncertain_result_keeps_row_locked(self):
        def deliver_then_drop(route):
            route.fetch()        # the server receives it...
            route.abort()        # ...but the page never learns the result
        self.page.route('**/api/submit', deliver_then_drop)
        self.button('food').click()
        self.wait_for(lambda: self.status('food').inner_text() == '제출 결과 확인 불가')
        self.assertTrue(self.button('food').is_disabled())
        self.button('food').click(force=True)
        self.settle()        # several polls later, the page still does not claim to know
        self.assertEqual(self.status('food').inner_text(), '제출 결과 확인 불가')
        # Only the independent ledger tells that it was received, once.
        self.assertEqual([(r['value'], r['attempt']) for r in self.server.submissions('food')], [('18000', 1)])
        # The dropped reply is reported by some engines as a load failure; that one is expected.
        self.assertLessEqual(self.errors.count('network'), 1)
        self.errors = [e for e in self.errors if e != 'network']

    def test_direct_submission_elsewhere_locks_open_page(self):
        self.direct_submit('transport', '100')
        self.wait_for(lambda: self.button('transport').is_disabled())
        self.assertEqual(self.status('transport').inner_text(), fixture.STATUS_SENT)

    def test_controls_mutate_hide_reorder_then_user_edits(self):
        page = self.page
        self.server.set_value('food', '25000')               # changed after a preview
        self.wait_for(lambda: self.field('food').input_value() == '25000')
        self.server.set_hidden('books', True)
        self.wait_for(lambda: self.page.locator('li[data-key="books"]').is_hidden())
        self.assertFalse(self.field('books').is_visible())
        self.server.reorder(['food', 'transport', 'books'])
        self.wait_for(lambda: page.eval_on_selector_all('li[data-key]', 'rows => rows.map(r => r.dataset.key)')
                 == ['food', 'transport', 'books'])
        boxes = [self.field(key).bounding_box() for key in ('food', 'transport')]
        self.assertLess(boxes[0]['y'], boxes[1]['y'])
        self.wait_for(lambda: self.server.state()['applied_version'] == 3)
        self.settle()
        self.assertEqual(self.server.inputs(), [], 'programmatic writes are not input records')
        # The person then edits the selected field directly before submitting.
        self.field('food').select_text()
        page.keyboard.type('30000')
        self.wait_for(lambda: self.values('food')[-1:] == ['30000'])
        self.assertEqual(self.values('food'), ['3', '30', '300', '3000', '30000'])
        self.button('food').click()
        self.wait_for(lambda: self.server.submissions('food'))
        (record,) = self.server.submissions('food')
        self.assertEqual((record['value'], record['position'], record['matches_last_input'], record['hidden']),
                         ('30000', 1, True, False))
        self.server.set_hidden('books', False)
        self.wait_for(lambda: self.field('books').is_visible())

    def test_reset_leaves_open_page_inert_until_reload(self):
        self.server.reset()
        self.wait_for(lambda: self.field('food').is_disabled())
        for key, _, _ in fixture.ROWS:
            self.assertTrue(self.button(key).is_disabled())
            self.assertEqual(self.status(key).inner_text(), '초기화됨 · 새로 고침 필요')
        before = len(self.requests)
        self.settle()
        self.assertEqual(len(self.requests), before, 'an inert page stops polling')
        self.assertEqual(self.server.state()['inputs'], [])
        self.page.reload()
        self.assertTrue(self.field('food').is_enabled() and self.button('food').is_enabled())
        self.field('transport').click()
        self.page.keyboard.type('9')
        self.wait_for(lambda: self.values('transport') == ['9'])

    def test_idle_polling_has_no_side_effects(self):
        before = self.server.state()
        self.wait_for(lambda: self.requests.count(('GET', '/api/layout')) >= 3)
        self.settle()
        self.assertEqual(self.server.state(), before)
        self.assertEqual({method for method, _ in self.requests}, {'GET'})

    def test_reloads_during_polling_leave_no_obsolete_requests(self):
        # Regression: WebKit reported "Fetch API cannot load …/api/layout due to
        # access control checks" as a page error when a reload caught the old
        # document's poll in flight. The page now stops polling once navigation
        # starts; any error here still fails through _check_traffic.
        self.button('food').click()
        self.button('transport').click()
        self.wait_for(lambda: len(self.server.submissions()) == 2)
        rng = random.Random(1216)
        for _ in range(40):
            self.page.wait_for_timeout(rng.randint(0, 260))
            self.page.reload()
        self.settle()
        self.assertTrue(self.button('food').is_disabled() and self.button('transport').is_disabled())
        self.assertTrue(self.button('books').is_enabled())
        self.assertEqual(len(self.server.submissions()), 2)

    def test_leaving_stops_polling_and_a_page_left_behind_goes_inert(self):
        self.wait_for(lambda: ('GET', '/api/layout') in self.requests)
        # Lifecycle event only (no input): as if a navigation started and then did not happen.
        self.page.evaluate("dispatchEvent(new Event('pagehide'))")
        polls = self.requests.count(('GET', '/api/layout'))
        self.wait_for(lambda: self.field('food').is_disabled(), timeout=6)
        self.assertEqual(self.status('food').inner_text(), '초기화됨 · 새로 고침 필요')
        self.assertTrue(self.button('food').is_disabled())
        self.settle()
        self.assertEqual(self.requests.count(('GET', '/api/layout')), polls, 'no poll after leaving')
        self.assertEqual(self.server.inputs(), [])

    # -- the real Python Live session joined to this page ------------------
    # LiveSession, live_intent.classify and live_screen.select are the real
    # modules. The launcher, Swift helper, Accessibility, Safari and the menu
    # app are NOT involved: DomDriver and MenuChannel are test-only stand-ins.
    def live(self, react, *lines, prepare=None):
        from haejo.live_runtime import LiveArgs, LiveSession
        epoch = secrets.token_hex(16)
        driver = DomDriver(self.page, self.server.url, epoch)
        if prepare is not None:
            prepare(driver)
        channel = MenuChannel(epoch, react)
        channel.driver = driver               # lets the menu script inspect call order
        self.addCleanup(channel.dispose)
        args = LiveArgs(SIMULATED_BUNDLE, SIMULATED_PID, SIMULATED_WINDOW, epoch)
        # As run_live does: pin the window, run one directive, release at the end.
        self.assertEqual(driver.scope_window(args.bundle, args.window_id)['type'], 'window_scope')
        for kind, text in lines:
            channel.say(kind, text)
        outcome = LiveSession(args, driver, channel).run()
        driver.release_targets()
        return outcome, channel.replies, driver

    def rect(self, key):
        box = self.field(key).bounding_box()
        return [float(box[k]) for k in ('x', 'y', 'width', 'height')]

    def test_live_partial_previews_then_corrected_final_sets_only_final_amount(self):
        seen = {}

        def menu(channel, reply):
            if reply['state'] == 'preview':
                # Highlight only: nothing written anywhere yet.
                seen['value'] = self.field('food').input_value()
                seen['inputs'] = self.server.inputs()
                channel.say('final', '두 번째 줄 금액을 3만 원… 아니, 5만 원. 제출하지 마')
            elif reply['state'] == 'confirm':
                seen['calls_at_card'] = list(channel.driver.calls)
                channel.press(reply['token'])

        outcome, replies, driver = self.live(menu, ('partial', '두 번째 줄 3만 원'))
        preview, card, done = replies
        self.assertEqual((preview['state'], preview['reason'], preview['row'], preview['amount'], preview['label']),
                         ('preview', 'target_preview', 2, 30000, '식비 금액'))
        self.assertEqual(preview['target_frame'], self.rect('food'))
        self.assertEqual((seen['value'], seen['inputs']), ('18000', []))
        self.assertEqual((card['state'], card['reason'], card['kind'], card['amount'], card['previous'], card['row']),
                         ('confirm', 'awaiting_confirmation', 'set_amount', 50000, 18000, 2))
        # The lease was released before the card was shown; re-pinned before the re-observe.
        self.assertEqual(seen['calls_at_card'][-1], 'release_targets')
        # After the button: re-pin, fresh observe, one input, readback (then this test's own final release).
        self.assertEqual(driver.calls[len(seen['calls_at_card']):],
                         ['scope_window', 'observe', 'act', 'observe', 'release_targets'])
        self.assertEqual(outcome, ('verified', 'value_matched'))
        self.assertEqual(done['amount'], 50000)
        # Independent ledger: exactly one page-side write of 50000, never 30000, no submission.
        self.wait_for(lambda: self.values('food'))
        self.settle()
        records = self.server.inputs()
        self.assertEqual([(r['key'], r['value'], r['channel'], r['trusted']) for r in records],
                         [('food', '50000', 'page', True)])
        self.assertEqual(self.server.submissions(), [])
        self.assertEqual(driver.acts, 1)

    def test_live_card_closed_without_button_writes_nothing(self):
        def menu(channel, reply):
            if reply['state'] == 'confirm':
                channel.close_input()          # card dismissed: no button press
        outcome, replies, driver = self.live(menu, ('final', '두 번째 줄 금액 5만 원으로 해 줘'))
        self.assertEqual([r['state'] for r in replies], ['confirm', 'stopped'])
        self.assertEqual(outcome, ('stopped', 'input_closed'))
        self.settle()
        self.assertEqual((driver.acts, self.server.inputs(), self.server.submissions()), (0, [], []))
        self.assertEqual(self.field('food').input_value(), '18000')

    def _submit_changed_during_card(self, change):
        def menu(channel, reply):
            if reply['state'] == 'confirm':
                change()
                channel.press(reply['token'])
        outcome, replies, driver = self.live(menu, ('final', '두 번째 줄 제출해 줘'))
        card = replies[0]
        self.assertEqual((card['state'], card['reason'], card['kind'], card['amount'], card['row'], card['label']),
                         ('confirm', 'awaiting_demo_submit', 'submit', 18000, 2, '식비 금액'))
        self.assertEqual(outcome, ('error', 'target_changed'))
        self.assertNotIn('act', driver.calls)
        self.settle()
        self.assertEqual(self.server.submissions(), [])
        self.assertTrue(self.button('food').is_enabled())

    def test_live_submit_refused_when_value_changes_during_card(self):
        def change():
            self.server.set_value('food', '25000')
            self.wait_for(lambda: self.field('food').input_value() == '25000')
        self._submit_changed_during_card(change)

    def test_live_submit_refused_when_person_types_during_card(self):
        def change():
            self.field('food').select_text()
            self.page.keyboard.type('25000')
            self.wait_for(lambda: self.values('food')[-1:] == ['25000'])
        self._submit_changed_during_card(change)

    def test_live_submit_refused_when_rows_reorder_during_card(self):
        def change():
            self.server.reorder(['food', 'transport', 'books'])
            self.wait_for(lambda: self.page.eval_on_selector_all(
                'li[data-key]', 'rows => rows.map(r => r.dataset.key)') == ['food', 'transport', 'books'])
        self._submit_changed_during_card(change)

    def test_live_driver_refuses_change_between_reobserve_and_input(self):
        def menu(channel, reply):
            if reply['state'] == 'confirm':
                channel.press(reply['token'])

        def change():
            self.server.set_value('food', '26000')
            self.wait_for(lambda: self.field('food').input_value() == '26000')
        outcome, _, driver = self.live(menu, ('final', '두 번째 줄 제출해 줘'),
                                       prepare=lambda d: setattr(d, 'before_act', change))
        self.assertEqual(outcome, ('error', 'dispatch_refused'))
        self.assertEqual(driver.acts, 0)
        self.settle()
        self.assertEqual(self.server.submissions(), [])

    def test_live_explicit_row_submit_once_dispatched_and_ledger_counts_one(self):
        self.field('books').click()
        self.page.keyboard.type('7000')            # the person fills the row first
        self.wait_for(lambda: self.values('books') == ['7', '70', '700', '7000'])
        presses = []

        def menu(channel, reply):
            if reply['state'] == 'confirm':
                presses.append(reply['token'])
                channel.press(reply['token'])
        outcome, replies, driver = self.live(menu, ('final', '세 번째 줄 제출해 줘'))
        card = replies[0]
        self.assertEqual((card['kind'], card['amount'], card['row'], card['label']), ('submit', 7000, 3, '도서비 금액'))
        self.assertEqual(len(presses), 1)
        # A click reply is never a receipt.
        self.assertEqual(outcome, ('dispatched', 'click_delivered_unverified'))
        self.assertNotIn('verified', [r['state'] for r in replies])
        self.assertEqual(driver.calls.count('act'), 1)
        self.wait_for(lambda: self.server.submissions('books'))
        self.settle()
        (record,) = self.server.submissions()
        self.assertEqual((record['key'], record['value'], record['channel'], record['trusted'], record['attempt']),
                         ('books', '7000', 'page', True, 1))
        # A new directive for the same row finds nothing to submit: the button is locked.
        def no_card(channel, reply):
            self.assertNotEqual(reply['state'], 'confirm')
        outcome, _, again = self.live(no_card, ('final', '세 번째 줄 제출해 줘'))
        self.assertEqual(outcome[0], 'held')
        self.assertEqual(again.acts, 0)
        self.settle()
        self.assertEqual(len(self.server.submissions()), 1)


class ChromiumExpenseBrowserTest(_BrowserCase, unittest.TestCase):
    ENGINE = 'chromium'


class WebKitExpenseBrowserTest(_BrowserCase, unittest.TestCase):
    ENGINE = 'webkit'


if __name__ == '__main__':
    unittest.main()
