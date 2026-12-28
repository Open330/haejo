"""Entry points into the Live agent panel: the menu action and the local panel's
agent button. Source guards only; nothing is built, shown, recorded or sent.

The agent panel itself (LiveAgentController, LiveAgentSession, LiveTend) is
checked by its own tests; here only the routing into it.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def code(text):
    """Source without comments, so rules apply to what compiles."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return re.sub(r'//[^\n]*', '', text)


def body(text, head):
    """One function's body: from its head to its closing brace at 4 spaces."""
    return text.split(head, 1)[1].split('\n    }\n', 1)[0]


def closure_body(text, head):
    """One installed closure's body: from its head to its closing brace at 12 spaces."""
    return text.split(head, 1)[1].split('\n            }\n', 1)[0]


SOURCE = code((ROOT/'setup/LiveController.swift').read_text())
CONTROLLER = SOURCE.split('final class LiveController', 1)[1]
SESSION = SOURCE.split('final class LiveSession', 1)[1].split('enum LiveTakeover', 1)[0]
MAIN = code((ROOT/'setup/main.swift').read_text())
LIVE_BLOCKS = '\n'.join(re.findall(r'#if HAEJO_LIVE\n(.*?)#endif', MAIN, flags=re.S))


class MenuEntryTests(unittest.TestCase):
    def test_menu_action_is_live_only_and_dev_disabled(self):
        self.assertIn('"에이전트에 말하기…"', LIVE_BLOCKS)
        self.assertIn('action: #selector(showAgent)', LIVE_BLOCKS)
        outside = re.sub(r'#if HAEJO_LIVE\n.*?#endif', '', MAIN, flags=re.S)
        for name in ('에이전트에 말하기', 'showAgent', 'openAgent(', 'agentController', 'LiveAgent'):
            self.assertNotIn(name, outside)
        menu = LIVE_BLOCKS.split('"에이전트에 말하기…"', 1)[1].split('\n        }', 1)[0]
        self.assertIn('if !LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) {', menu)
        self.assertIn('agent.isEnabled = false', menu)

    def test_open_is_review_only_lazy_and_never_over_local_work(self):
        opening = body(LIVE_BLOCKS, '@MainActor func openAgent(draft: String) {')
        self.assertIn('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier) else { return }', opening)
        self.assertLess(opening.index('live.isBusy { live.show(); return }'), opening.index('LiveAgentController()'))
        self.assertIn('agent.show(draft: handed)', opening)
        for forbidden in ('confirm', 'send', 'pressBegan', 'Process(', 'LiveTendTransport'):
            self.assertNotIn(forbidden, opening)
        self.assertIn('@MainActor @objc func showAgent() { openAgent(draft: "") }', LIVE_BLOCKS)
        launch = MAIN.split('func applicationDidFinishLaunching', 1)[1].split('\n    func ', 1)[0]
        self.assertNotIn('openAgent', launch)

    def test_hooks_installed_before_first_show_and_closed_on_quit(self):
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        for hook in ('live.onAgentRequest = { [weak self] draft in self?.openAgent(draft: draft) }',
                     'live.isAgentBusy = { [weak self] in self?.agentController?.isBusy == true }'):
            self.assertLess(show.index(hook), show.index('live.show()'))
        quit = body(MAIN, 'func applicationWillTerminate(_ notification: Notification) {')
        self.assertIn('liveController?.close()', quit)
        self.assertIn('agentController?.close()', quit)


class AnswerLookupWiringTests(unittest.TestCase):
    """Follow-through answers reach both entries through one helper, installed
    only when the panel is first made, and look nothing up on their own."""

    HELPER = '@MainActor private func wiredAgent(_ agent: LiveAgentController) -> LiveAgentController {'

    def test_both_entries_make_the_one_panel_through_the_helper(self):
        review = body(LIVE_BLOCKS, '@MainActor func reviewWithAgent(draft: String, target: LiveTarget) {')
        opening = body(LIVE_BLOCKS, '@MainActor func openAgent(draft: String) {')
        made = 'let agent = agentController ?? wiredAgent(LiveAgentController())'
        for entry in (review, opening):
            self.assertEqual(1, entry.count(made))
            self.assertLess(entry.index(made), entry.index('agentController = agent'))
        # Not before the entry guards: an unavailable or busy Live makes nothing.
        self.assertLess(review.index('guard !switchingToReview, LiveController.isAvailable('), review.index(made))
        self.assertLess(review.index('if let agent = agentController, agent.isBusy { return }'), review.index(made))
        self.assertLess(opening.index('guard LiveController.isAvailable('), opening.index(made))
        self.assertLess(opening.index('live.isBusy { live.show(); return }'), opening.index(made))
        # Exactly these two panel makers, both wired; no bare one anywhere else.
        self.assertEqual(2, MAIN.count('LiveAgentController()'))
        self.assertEqual(2, MAIN.count('wiredAgent(LiveAgentController())'))
        self.assertEqual(3, MAIN.count('wiredAgent('))      # two calls and the definition
        # Not earlier: never at launch or from the menu and Live hooks directly.
        launch = MAIN.split('func applicationDidFinishLaunching', 1)[1].split('\n    func ', 1)[0]
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        for early in (launch, show):
            self.assertNotIn('wiredAgent', early)
            self.assertNotIn('lookupAnswer', early)
            self.assertNotIn('waitForAnswer', early)
            self.assertNotIn('LiveTendMailbox', early)

    def test_helper_is_live_only_installs_once_and_looks_nothing_up(self):
        outside = re.sub(r'#if HAEJO_LIVE\n.*?#endif', '', MAIN, flags=re.S)
        for name in ('wiredAgent', 'lookupAnswer', 'waitForAnswer', 'LiveTendMailbox', 'answersAvailable'):
            self.assertNotIn(name, outside)
        helper = body(LIVE_BLOCKS, self.HELPER)
        self.assertIn('if agent.lookupAnswer == nil {', helper)
        self.assertEqual(1, helper.count('agent.lookupAnswer = {'))
        self.assertEqual(1, MAIN.count('lookupAnswer = '))
        self.assertIn('return agent', helper)
        # The mailbox appears only inside the two installed closures, never called at install.
        closure = closure_body(helper, 'agent.lookupAnswer = { target, dispatchID in')
        waiting = closure_body(helper, 'agent.waitForAnswer = { target, dispatchID in')
        self.assertEqual(2, MAIN.count('LiveTendMailbox'))
        self.assertEqual(1, closure.count('LiveTendMailbox'))
        self.assertEqual(1, waiting.count('LiveTendMailbox'))
        self.assertLess(helper.index('agent.lookupAnswer = {'), helper.index('LiveTendMailbox()'))
        self.assertIn('LiveTendMailbox().answer(for: target, dispatchID: dispatchID)', closure)
        self.assertIn('LiveTendMailbox().waitAnswer(for: target, dispatchID: dispatchID)', waiting)
        self.assertNotIn('waitAnswer', closure)
        self.assertNotIn('.answer(', waiting)
        self.assertIn('if agent.waitForAnswer == nil {', helper)
        self.assertEqual(1, helper.count('agent.waitForAnswer = {'))
        self.assertEqual(1, MAIN.count('waitForAnswer = '))
        self.assertEqual(1, MAIN.count('waitAnswer('))
        for forbidden in ('send(', 'preview(', 'confirm', 'show(', 'Process(', 'URLSession', 'Task {', 'Task.detached',
                          'print(', 'NSLog', 'UserDefaults', 'self', 'showReview', 'close()'):
            self.assertNotIn(forbidden, helper, forbidden)

    def test_lookup_checks_availability_before_and_after(self):
        helper = body(LIVE_BLOCKS, self.HELPER)
        for head, call in (('agent.lookupAnswer = { target, dispatchID in',
                            'let answer = await LiveTendMailbox().answer('),
                           ('agent.waitForAnswer = { target, dispatchID in',
                            'let answer = await LiveTendMailbox().waitAnswer(')):
            with self.subTest(head):
                closure = closure_body(helper, head)
                before = closure.index('guard Self.answersAvailable() else { return nil }')
                look = closure.index(call)
                after = closure.index('guard Self.answersAvailable() else { return nil }', look)
                self.assertLess(before, look)
                self.assertLess(look, after)
                self.assertLess(after, closure.index('return answer'))
                self.assertEqual(2, closure.count('Self.answersAvailable()'))
                self.assertEqual(1, closure.count('await '))
                for forbidden in ('while', 'repeat', 'for ', 'sleep', 'Task', 'send(', 'self'):
                    self.assertNotIn(forbidden, closure.replace('(for: target', ''), forbidden)
        rule = LIVE_BLOCKS.split('nonisolated private static func answersAvailable() -> Bool {', 1)[1] \
            .split('\n    }\n', 1)[0]
        self.assertIn('LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)', rule)
        self.assertIn('DesktopSession.current() == .available', rule)
        self.assertIn('&&', rule)
        for forbidden in ('||', 'true', '!'):
            self.assertNotIn(forbidden, rule, forbidden)


class Preview12WiringTests(unittest.TestCase):
    """Default-session preferences, foreground answers and released-speech
    provenance: wired lazily, live-only, and never a send or consent."""

    HELPER = AnswerLookupWiringTests.HELPER
    REVIEW = '@MainActor func reviewWithAgent(draft: String, target: LiveTarget) {'
    OPEN = '@MainActor func openAgent(draft: String) {'

    def test_preferences_and_answers_only_in_the_lazy_helper(self):
        helper = body(LIVE_BLOCKS, self.HELPER)
        self.assertIn('if agent.preferences == nil {\n            agent.preferences = LiveAgentDefaults()\n        }',
                      helper)
        self.assertIn('agent.enableAutomaticAnswers = true', helper)
        self.assertLess(helper.index('agent.enableAutomaticAnswers = true'), helper.index('return agent'))
        # One place assigns the panel's defaults and turns answers on; never
        # outside Live, never at launch or in showLive, never turned on from an
        # entry directly. The only other instance is the home page's read-only
        # summary (pinned below): it reads four flags and is never assigned.
        self.assertEqual(2, MAIN.count('LiveAgentDefaults('))
        self.assertEqual(1, helper.count('LiveAgentDefaults('))
        summary = body(LIVE_BLOCKS, '@MainActor func liveHomeSummary() -> ')
        self.assertEqual(1, summary.count('LiveAgentDefaults('))
        self.assertIn('let settings = agentController?.preferences ?? LiveAgentDefaults()\n', summary)
        self.assertLess(summary.index('guard LiveController.isAvailable(bundleIdentifier: Bundle.main.bundleIdentifier)'),
                        summary.index('LiveAgentDefaults('))
        self.assertEqual(sorted(set(re.findall(r'\bsettings\.(\w+)', summary))),
                         ['hasPin', 'quickQuestions', 'quickSave', 'quickTasks'])
        for forbidden in ('.preferences = ', 'agentController = ', 'LiveAgentController(', 'wiredAgent', '.pin(',
                          '.clear(', 'setQuick', 'enableAutomaticAnswers', 'show(', 'UserDefaults'):
            self.assertNotIn(forbidden, summary, forbidden)
        self.assertEqual(1, MAIN.count('.preferences = '))
        self.assertEqual(1, MAIN.count('enableAutomaticAnswers'))
        outside = re.sub(r'#if HAEJO_LIVE\n.*?#endif', '', MAIN, flags=re.S)
        for name in ('LiveAgentDefaults', 'agent.preferences', 'enableAutomaticAnswers', 'nextReleasedSpeech',
                     'routingReleasedSpeech', 'preferCandidate'):
            self.assertNotIn(name, outside, name)
        launch = MAIN.split('func applicationDidFinishLaunching', 1)[1].split('\n    func ', 1)[0]
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        for early in (launch, show):
            for name in ('LiveAgentDefaults', 'enableAutomaticAnswers', 'agent.preferences'):
                self.assertNotIn(name, early, name)
        # main never pins, opts in or chooses a default on the person's behalf.
        for forbidden in ('.pin(', 'setQuickQuestions', 'setQuickSave', 'quickDelay', 'automaticVisible',
                          'pinnedMatch', 'onFreshSpeech', 'onAcceptedSpeech', 'preferCandidate',
                          'LiveTendTransport', 'LiveAgentIntent'):
            self.assertNotIn(forbidden, MAIN, forbidden)

    def test_released_speech_is_read_before_close_and_set_just_before_review(self):
        review = body(LIVE_BLOCKS, self.REVIEW)
        read = review.index('let released = live.routingReleasedSpeech')
        close = review.index('live.close()')
        set_ = review.index('agent.nextReleasedSpeech = released')
        shown = review.index('agent.showReview(draft: draft, target: target)')
        # Read after every entry guard, before Live closes; set right before the show.
        self.assertLess(review.index('guard !switchingToReview, LiveController.isAvailable('), read)
        self.assertLess(review.index('if let agent = agentController, agent.isBusy { return }'), read)
        self.assertLess(review.index('switchingToReview = true'), read)
        self.assertLess(read, close)
        self.assertLess(close, set_)
        self.assertLess(set_, shown)
        self.assertEqual(1, review.count('nextReleasedSpeech'))
        self.assertEqual(1, review.count('routingReleasedSpeech'))
        self.assertEqual(1, MAIN.count('routingReleasedSpeech'))
        self.assertEqual(1, MAIN.count('nextReleasedSpeech = released'))
        self.assertNotRegex(MAIN, r'nextReleasedSpeech = true')
        for forbidden in ('send', 'confirm', 'Process(', 'pin(', 'Task {'):
            self.assertNotIn(forbidden, review, forbidden)
        # The hook still reaches the review synchronously, so the flag is live while read.
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        self.assertIn('live.onAutomaticAgentReview = { [weak self] draft, target in\n'
                      '                self?.reviewWithAgent(draft: draft, target: target)\n            }', show)

    def test_every_other_show_clears_the_released_flag_first(self):
        opening = body(LIVE_BLOCKS, self.OPEN)
        cleared = opening.index('agent.nextReleasedSpeech = false')
        self.assertLess(opening.index('agentController = agent'), cleared)
        self.assertLess(cleared, opening.index('if agent.isBusy { agent.show(draft: ""); return }'))
        self.assertLess(cleared, opening.index('agent.show(draft: handed)'))
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        cleared = show.index('agent.nextReleasedSpeech = false')
        self.assertLess(cleared, show.index('if agent.isBusy { agent.show(draft: ""); return }'))
        # Every agent show other than the review is preceded by a clear.
        shows = len(re.findall(r'\bagent\.show\(draft:', MAIN))
        self.assertEqual(3, shows)
        self.assertEqual(2, MAIN.count('agent.nextReleasedSpeech = false'))
        self.assertEqual(1, MAIN.count('agent.showReview('))

    def test_window_check_stays_exact(self):
        check = body(LIVE_BLOCKS, '@MainActor private static func windowStillShown(_ reference: '
                                  'LiveAgentWindowReference) -> Bool {')
        for part in ('CGWindowListCopyWindowInfo([.optionIncludingWindow], reference.windowID)',
                     '== reference.windowID', '== reference.pid', 'boolValue == true', '!app.isTerminated',
                     'app.bundleIdentifier == reference.bundle'):
            self.assertIn(part, check)
        for forbidden in ('kCGWindowName', 'kCGWindowBounds', '.optionOnScreenOnly', '||'):
            self.assertNotIn(forbidden, check)
        self.assertEqual(1, body(LIVE_BLOCKS, self.HELPER).count('agent.windowAvailable = { Self.windowStillShown($0) }'))


class ModeSwitchTests(unittest.TestCase):
    """Only one panel is open to record or send at a time."""

    def test_switch_to_agent_takes_the_draft_then_closes_local(self):
        opening = body(LIVE_BLOCKS, '@MainActor func openAgent(draft: String) {')
        busy = opening.index('if agent.isBusy { agent.show(draft: ""); return }')
        take = opening.index('let handed = draft.isEmpty ? liveController?.agentHandoff() ?? "" : draft')
        close = opening.index('liveController?.close()')
        show = opening.index('agent.show(draft: handed)')
        self.assertLess(opening.index('live.isBusy { live.show(); return }'), busy)
        self.assertLess(busy, take)
        self.assertLess(take, close)
        self.assertLess(close, show)
        self.assertEqual(1, opening.count('agent.show(draft: handed)'))
        # The handoff follows the button's rules exactly; it is not another path.
        handoff = body(CONTROLLER, 'func agentHandoff() -> String? {')
        self.assertIn('return agentDraft(session)', handoff)
        for forbidden in ('field.stringValue', 'caption', 'request('):
            self.assertNotIn(forbidden, handoff)

    def test_typed_live_words_review_with_their_exact_window(self):
        opening = body(LIVE_BLOCKS, '@MainActor func openAgent(draft: String) {')
        take = opening.index('let handed = draft.isEmpty ? liveController?.agentHandoff() ?? "" : draft')
        typed = opening.index('if LiveAgentController.refersToScreen(handed), let live = liveController,\n'
                              '           let target = live.takeTypedAgentRequest(handed, menu: draft.isEmpty) {')
        begin = opening.index('beginTabMonitor(target)')
        review = opening.index('reviewWithAgent(draft: handed, target: target)')
        # Released-speech provenance is cleared and the old monitor ended before the take.
        self.assertLess(opening.index('agent.nextReleasedSpeech = false'), take)
        self.assertLess(opening.index('endTabMonitor()'), take)
        self.assertLess(opening.index('if agent.isBusy { agent.show(draft: ""); return }'), typed)
        self.assertLess(take, typed)
        self.assertLess(typed, begin)
        self.assertLess(begin, review)
        self.assertLess(review, opening.index('liveController?.close()'))
        self.assertEqual(1, opening.count('beginTabMonitor('))
        self.assertEqual(1, opening.count('reviewWithAgent('))
        self.assertEqual(1, MAIN.count('takeTypedAgentRequest('))
        # Only the review entry ever shows a review; it never sets the flag true.
        self.assertEqual(1, MAIN.count('agent.showReview('))
        self.assertNotRegex(MAIN, r'nextReleasedSpeech = true')
        # Home drafts and agent-only opens never reach the take with menu or a press.
        home = body(LIVE_BLOCKS, '@MainActor func requestHomeDraft(_ text: String) -> Bool {')
        self.assertIn('openAgent(draft: text)', home)
        self.assertNotIn('takeTypedAgentRequest', home)
        for forbidden in ('submit(', 'pressBegan', 'confirm', 'send', 'quickStart'):
            self.assertNotIn(forbidden, opening, forbidden)
        # The controller side: exact committed field text, fully idle, read-only re-read.
        taker = body(CONTROLLER, 'func takeTypedAgentRequest(_ handed: String, menu: Bool) -> LiveTarget? {')
        for part in ('menu || pressingAgent', '!routingReleasedSpeech', 'panelShown', '!isBusy', '!spaceHeld',
                     '!keyTalking', '!holdControl.isPressed', 'routePending == nil', 'session.card == nil',
                     '!Self.asksResultCheck(session)', 'session.unresolvedNotice == nil', 'session.target != nil',
                     'session.targetIssue == nil', 'isAgentBusy?() != true', 'editor.hasMarkedText()',
                     'typed == handed', 'agentDraft(session) == typed', 'session.typedPinnedWindow()'):
            self.assertIn(part, taker, part)
        self.assertLess(taker.index('session.typedPinnedWindow()'), taker.index('endWindowCheck()'))
        for forbidden in ('submit(', 'pressBegan', 'confirm', 'channel', 'request(', 'onBeginWindowCheck',
                          'heldFinal', 'reviewedFinal', 'pin('):
            self.assertNotIn(forbidden, taker, forbidden)
        pressed = body(CONTROLLER, '@objc private func agentPressed() {')
        self.assertLess(pressed.index('pressingAgent = true'), pressed.index('request(draft)'))
        self.assertIn('defer { pressingAgent = false }', pressed)
        self.assertEqual(1, CONTROLLER.count('pressingAgent = true'))
        fresh = body(SESSION, 'func typedPinnedWindow() -> LiveTarget? {')
        for part in ('targetIssue == nil', '!isBusy', 'card == nil', 'unresolved == nil',
                     'environment.resolveTarget()', 'fresh.sameWindow(as: pinned)'):
            self.assertIn(part, fresh, part)
        # No true assignment (`=` not followed by `=`) to these; `targetIssue == nil` stays required above.
        for name in ('target', 'targetIssue', 'notice'):
            self.assertNotRegex(fresh, r'\b' + name + r'\b\s*=(?!=)', name)
        for forbidden in ('changed()', 'channel', 'restartIdle', 'stopIdle'):
            self.assertNotIn(forbidden, fresh, forbidden)
        # The help says it opens for review and what Return does instead.
        help_ = CONTROLLER.split('static let typedAgentHelp = ', 1)[1].split('\n\n', 1)[0]
        for word in ('검토', 'Return', '보내지 않아요'):
            self.assertIn(word, help_)
        self.assertIn(': Self.typedAgentHelp', body(CONTROLLER, 'private func renderAgent('))

    def test_switch_to_live_never_over_agent_work(self):
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        guard = show.index('if agent.isBusy { agent.show(draft: ""); return }')
        idle = show.index('agent.close()')
        self.assertLess(show.index('guard let root, LiveController.isAvailable('), guard)
        self.assertLess(guard, idle)
        self.assertLess(idle, show.index('LiveController(root: root)'))
        self.assertLess(idle, show.index('live.show()'))
        # Agent-side busy is read only through the agent controller, never forced.
        for forbidden in ('pressBegan', 'confirm', 'stop()', 'Process('):
            self.assertNotIn(forbidden, show)


class ManualSwitchKeepsUnsentWordsTests(unittest.TestCase):
    """A manual switch between the panels never closes one holding words,
    composition, a result, an answer or a countdown the switch cannot take."""

    OPEN = '@MainActor func openAgent(draft: String) {'
    KEEP_LIVE = ('if draft.isEmpty, agentController?.isBusy != true, let live = liveController,\n'
                 '           live.keepForAgentSwitch() { return }')

    def test_agent_open_keeps_a_visible_live_panel_before_anything_changes(self):
        opening = body(LIVE_BLOCKS, self.OPEN)
        keep = opening.index(self.KEEP_LIVE)
        self.assertLess(opening.index('if liveHandoffTask != nil { cancelLiveHandoff() }'), keep)
        self.assertLess(opening.index('live.isBusy { live.show(); return }'), keep)
        for later in ('endTabMonitor()', 'LiveAgentController()', 'agentController = agent',
                      'if agent.isBusy { agent.show(draft: ""); return }',
                      'let handed = draft.isEmpty ? liveController?.agentHandoff() ?? "" : draft',
                      'takeTypedAgentRequest(', 'liveController?.close()', 'agent.show(draft: handed)'):
            self.assertLess(keep, opening.index(later), later)
        # Only the menu-style open asks; a draft handed by Live's button or the
        # home (already checked there) never does. One call in the app.
        self.assertEqual(1, MAIN.count('keepForAgentSwitch()'))
        self.assertEqual(1, opening.count('live.show()'))

    def test_live_keep_is_front_only_and_never_shows_pins_or_clears(self):
        keep = body(CONTROLLER, 'func keepForAgentSwitch() -> Bool {')
        self.assertIn('guard holdsForAgentSwitch(replacing: false) else { return false }', keep)
        self.assertIn('panel?.orderFrontRegardless()', keep)
        self.assertIn('if !isBusy { notice.stringValue = Self.agentSwitchKept }', keep)
        self.assertLess(keep.index('guard holdsForAgentSwitch'), keep.index('orderFrontRegardless'))
        for forbidden in ('show(', 'pin(', 'close(', 'clearDraft', 'stringValue = ""', 'makeKey', 'activate',
                          'NSApp', 'session?.', 'request(', 'onAgentRequest', 'endWindowCheck', 'routeEpoch',
                          'submit(', 'confirm', 'unmarkText'):
            self.assertNotIn(forbidden, keep, forbidden)
        holds = body(CONTROLLER, 'func holdsForAgentSwitch(replacing: Bool) -> Bool {')
        self.assertIn('guard panelShown, let session else { return false }', holds)
        self.assertIn('Self.keepsForAgentSwitch(handoff: agentDraft(session), field: field.stringValue, '
                      'replacing: replacing)', holds)
        for forbidden in ('=', 'orderFront', 'render(', 'show('):
            self.assertNotIn(forbidden, holds.replace('==', '').replace('!=', ''), forbidden)
        rule = body(CONTROLLER, 'nonisolated static func keepsForAgentSwitch(handoff: String?, field: String, '
                                'replacing: Bool) -> Bool {')
        self.assertIn('guard let handoff else { return true }', rule)
        self.assertIn('if replacing { return typed || !handoff.isEmpty }', rule)
        self.assertIn('return typed && handoff != field', rule)
        # The keep is checked offscreen by the route fixture.
        fixture = (ROOT / 'tests/fixtures/live_auto_route.swift').read_text()
        self.assertIn('    agentSwitchChecks()\n', fixture)
        for phrase in ('lost pin: words kept', 'lost pin: no show, close or re-pin', 'composing: kept',
                       'closed and hidden: never blocks', 'never shown: never blocks',
                       'empty: menu and home go on', 'unverified: kept, no show or close'):
            self.assertIn(f'"{phrase}"', fixture)

    def test_home_draft_refuses_only_a_visible_live_panel_holding_something(self):
        home = body(LIVE_BLOCKS, '@MainActor func requestHomeDraft(_ text: String) -> Bool {')
        self.assertIn('guard !live.isBusy, !live.holdsForAgentSwitch(replacing: true) else { return false }', home)
        self.assertNotIn('agentHandoff', home)
        self.assertNotIn('keepForAgentSwitch', home)
        self.assertLess(home.index('holdsForAgentSwitch'), home.index('openAgent(draft: text)'))
        self.assertLess(home.index('guard !agent.isBusy, agent.canAcceptHomeDraft else { return false }'),
                        home.index('openAgent(draft: text)'))

    def test_live_open_keeps_an_agent_panel_holding_a_draft(self):
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        keep = show.index('if agent.keepForLiveSwitch() { return }')
        self.assertLess(show.index('if liveHandoffTask != nil { cancelLiveHandoff() }'), keep)
        self.assertLess(show.index('agent.nextReleasedSpeech = false'), keep)
        self.assertLess(show.index('if agent.isBusy { agent.show(draft: ""); return }'), keep)
        for later in ('agent.close()', 'LiveController(root: root)', 'liveController = live', 'live.show()'):
            self.assertLess(keep, show.index(later), later)
        start = body(LIVE_BLOCKS, '@MainActor func startLiveFromHome() {')
        busy = start.index('if liveController?.isBusy == true || agentController?.isBusy == true { showLive(); return }')
        keep = start.index('if agentController?.keepForLiveSwitch() == true { return }')
        self.assertLess(busy, keep)
        for later in ('guard liveHandoffTask == nil else { return }', 'guard NSApp.isActive',
                      'CGWindowListCopyWindowInfo(', 'liveHandoffEpoch &+= 1', 'home.orderOut(nil)',
                      'NSApp.yieldActivation(to: app)', 'app.activate(', 'liveHandoffTask = Task'):
            self.assertLess(keep, start.index(later), later)
        # The busy path and the hidden-home fallback still open Live as before.
        self.assertIn('home.isVisible, !home.isMiniaturized else { showLive(); return }', start)
        self.assertEqual(2, MAIN.count('keepForLiveSwitch()'))
        # No other agent show or confirmed action was added for the switch.
        self.assertEqual(3, len(re.findall(r'\bagent\.show\(draft:', MAIN)))
        for forbidden in ('confirm', 'send(', 'pressBegan', 'userActivity'):
            self.assertNotIn(forbidden, show, forbidden)
        for forbidden in ('send(', 'pressBegan', 'userActivity', 'agent.show(', 'agent.close('):
            self.assertNotIn(forbidden, start, forbidden)


class PanelButtonTests(unittest.TestCase):
    def test_callback_is_optional_and_button_only_with_it(self):
        self.assertIn('var onAgentRequest: ((String) -> Void)?', CONTROLLER)
        self.assertIn('agentButton.isHidden = !offersAgent', CONTROLLER)
        self.assertIn('agentButton.isHidden = onAgentRequest == nil || !agentReserved', CONTROLLER)
        # Without the hook the key hint keeps its old width and sits in the stack itself.
        self.assertIn('fit(keyHint, inset: offersAgent ? 2 * Self.edge + agentWidth + Self.footerGap : 2 * Self.edge)',
                      CONTROLLER)
        self.assertIn('footer = keyHint', CONTROLLER)

    def test_footer_is_explicit_and_hint_fits_beside_the_button(self):
        panel = body(CONTROLLER, 'private func makePanel() -> LivePanelWindow {')
        hooked = panel.split('if offersAgent {', 1)[1].split('} else {', 1)[0]
        # No stack in the footer: every frame is fixed by explicit constraints.
        self.assertNotIn('NSStackView', hooked)
        for rule in ('keyHint.leadingAnchor.constraint(equalTo: row.leadingAnchor)',
                     'agentButton.trailingAnchor.constraint(equalTo: row.trailingAnchor)',
                     'agentButton.widthAnchor.constraint(equalToConstant: agentWidth)',
                     'fit(row, inset: 2 * Self.edge)'):
            self.assertIn(rule, hooked)
        # One width for both titles, measured, so neither truncates.
        self.assertIn('ceil(max(heldWidth, agentButton.intrinsicContentSize.width))', panel)
        fit = body(CONTROLLER, 'private func fitKeyHint(_ shorter: [String], widen: Bool = false) {')
        self.assertIn('guard agentReserved', fit)
        self.assertIn('keyHint.preferredMaxLayoutWidth - Self.hintSlack', fit)
        update = body(CONTROLLER, 'private func updateKeyHint(panelKey: Bool) {')
        self.assertIn('defer { fitKeyHint(shorter, widen: widen) }', update)
        # Only the no-target line may widen, and only beside the short title.
        self.assertIn('var widen = false', update)
        self.assertEqual(1, update.count('widen = true'))
        no_target = update.split('} else if session?.target == nil {', 1)[1].split('} else {', 1)[0]
        self.assertIn('widen = true', no_target)
        self.assertIn('if widen, agentButton.title == Self.agentShortTitle, '
                      '!fits(keyHint.stringValue, button: agentWidth) {', fit)
        self.assertNotIn('agentLongTitle', fit)
        # The short title's own width first, then the same title without its symbol.
        short = fit.index('if fits(keyHint.stringValue, button: agentShortWidth) {')
        bare = fit.index('} else if fits(keyHint.stringValue, button: agentBareWidth) {')
        self.assertLess(short, bare)
        self.assertLess(bare, fit.index('symbol = false'))
        self.assertIn('var button = agentWidth', fit)
        self.assertIn('var symbol = true', fit)
        # Every fit measures against the button width it would actually use.
        self.assertIn('let room = panelWidth - 2 * Self.edge - button - Self.footerGap - Self.hintSlack', fit)
        # The narrower widths are measured once, only with agents offered, never wider than the fixed one.
        self.assertIn('agentShortWidth = offersAgent ? min(agentWidth, ceil(agentButton.intrinsicContentSize.width)) : 0',
                      panel)
        self.assertIn('agentBareWidth = offersAgent ? min(agentShortWidth, ceil(agentButton.intrinsicContentSize.width)) : 0',
                      panel)
        self.assertLess(panel.index('agentShortWidth = offersAgent'), panel.index('agentButton.image = nil'))
        self.assertLess(panel.index('agentButton.image = nil'), panel.index('agentBareWidth = offersAgent'))
        self.assertLess(panel.index('agentBareWidth = offersAgent'), panel.index('agentButton.image = Self.agentSymbol\n'
                                                                                 '        fit(keyHint'))
        # Button and hint widths change together, through one place, before the line is chosen.
        self.assertIn('agentWidthConstraint = agentWide', hooked)
        self.assertLess(fit.index('setAgentFooter(width: button, symbol: symbol)'),
                        fit.index('keyHint.preferredMaxLayoutWidth - Self.hintSlack'))
        footer = body(CONTROLLER, 'private func setAgentFooter(width: CGFloat, symbol: Bool) {')
        for rule in ('let image = symbol ? Self.agentSymbol : nil',
                     'constraint.constant = width',
                     'let inset = 2 * Self.edge + width + Self.footerGap',
                     'widthRules[index].inset = inset',
                     'widthRules[index].constraint.constant = panelWidth - inset',
                     'keyHint.preferredMaxLayoutWidth = panelWidth - inset'):
            self.assertIn(rule, footer)

    def test_typed_draft_title_follows_every_edit(self):
        render = body(CONTROLLER, 'private func renderAgent(_ session: LiveSession, busy: Bool, checkResult: Bool) {')
        self.assertIn('heldFinal(session) != nil && typed.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty', render)
        changed = body(CONTROLLER, 'private func draftChanged() {')
        self.assertLess(changed.index('reviewedFinal = nil'), changed.index('renderAgent(session'))
        for head in ('func controlTextDidChange(_ notification: Notification) {', 'private func clearDraft() {',
                     '@objc private func suggestionPressed(_ sender: NSButton) {'):
            self.assertIn('draftChanged()', body(CONTROLLER, head), head)
        edited = body(CONTROLLER, 'func controlTextDidChange(_ notification: Notification) {')
        self.assertLess(edited.index('defer { draftChanged() }'), edited.index('guard !awaitingResult'))
        # The only call of the hook is the button's, after every check.
        self.assertEqual(1, len(re.findall(r'\brequest\(draft\)', CONTROLLER)))
        self.assertNotRegex(CONTROLLER, r'onAgentRequest\?\(')
        pressed = body(CONTROLLER, '@objc private func agentPressed() {')
        self.assertLess(pressed.index('Self.isKeyRepeat(event)'), pressed.index('request(draft)'))
        self.assertLess(pressed.index('let draft = agentDraft(session)'), pressed.index('request(draft)'))

    def test_draft_never_in_flight_unverified_partial_or_composing(self):
        draft = body(CONTROLLER, 'private func agentDraft(_ session: LiveSession) -> String? {')
        for guard in ('!isBusy', '!Self.asksResultCheck(session)', 'session.unresolvedNotice == nil',
                      'isAgentBusy?() != true', 'editor.hasMarkedText()'):
            self.assertIn(guard, draft)
        self.assertLess(draft.index('isAgentBusy?() != true'), draft.index('field.stringValue'))
        self.assertIn('session.target != nil && field.isEnabled ? field.stringValue : ""', draft)
        self.assertNotIn('caption', draft)                 # only through heldFinal
        self.assertIn('return heldFinal(session) ?? ""', draft)
        self.assertIn('var isBusy: Bool { session?.isBusy == true || keyTalking || holdControl.isPressed }', CONTROLLER)

    def test_held_final_is_the_sessions_recorded_final_only(self):
        rule = body(CONTROLLER, 'private static func heldOutsideLive(_ session: LiveSession) -> Bool {')
        for part in ('session.pendingReview != nil', 'session.phase == .finished', '!session.isBusy',
                     'session.target != nil', 'session.targetIssue == nil', 'session.unresolvedNotice == nil'):
            self.assertIn(part, rule)
        held = body(CONTROLLER, 'private func heldFinal(_ session: LiveSession) -> String? {')
        for part in ('let review = session.pendingReview', 'kept == review.text', 'kept == session.caption'):
            self.assertIn(part, held)
        render = body(CONTROLLER, 'private func renderAgent(_ session: LiveSession, busy: Bool, checkResult: Bool) {')
        # Taken from the session's own record, once per directive; never from the
        # caption at a render the synchronous reply may have skipped.
        self.assertIn('if let review = session.pendingReview, Self.heldOutsideLive(session) {\n'
                      '            if reviewSeen != review.id {', render)
        self.assertIn('} else {\n            reviewedFinal = nil', render)
        self.assertEqual(1, CONTROLLER.count('reviewedFinal = review.text'))
        for gone in ('reviewedFinal = session.caption', 'session.phase == .thinking'):
            self.assertNotIn(gone, CONTROLLER)
        self.assertIn('reviewedFinal = nil', body(CONTROLLER, 'func close() {'))
        self.assertIn('held ? Self.agentLongTitle : Self.agentShortTitle', render)
        self.assertIn('private static let agentLongTitle = "에이전트로 보내기…"', CONTROLLER)
        self.assertIn('private static let agentShortTitle = "에이전트…"', CONTROLLER)
        self.assertIn('!busy && !checkResult && !keyTalking && !holdControl.isPressed', render)

    def test_session_records_the_final_before_it_goes_out(self):
        final = body(SESSION, 'private func sendFinal(_ text: String) {')
        self.assertLess(final.index('finalText = text'), final.index('environment.channel.final(text)'))
        self.assertEqual(2, SESSION.count('finalText = text'))          # sendFinal and the local long review
        for name in ('private func settleAll() -> Bool {', 'private func finish(_ outcome: LiveNotice, keepHighlight: Bool) {'):
            self.assertIn('finalText = nil; agentReview = nil', body(SESSION, name), name)
        pending = body(SESSION, 'var pendingReview: AgentReview? {')
        for part in ('review.id == generation', 'phase == .finished', '!isBusy', 'unresolved == nil',
                     'targetIssue == nil', 'target.sameWindow(as: review.target)', 'caption == review.text',
                     'Self.reviewable(notice)'):
            self.assertIn(part, pending)
        take = body(SESSION, 'func takeReview(_ expected: AgentReview) -> AgentReview? {')
        self.assertIn('freshTarget()', take)
        for forbidden in ('channel', 'confirm', 'begin', 'sendFinal', 'agentReview = nil'):
            self.assertNotIn(forbidden, take)

    def test_read_only_locate_miss_is_the_only_other_held_final(self):
        rule = body(SESSION, 'static func reviewable(_ notice: LiveNotice) -> Bool {')
        self.assertIn('notice == .agentReview || notice == .held("unsupported_intent") || readOnlyMiss(notice)', rule)
        miss = body(SESSION, 'static func readOnlyMiss(_ notice: LiveNotice) -> Bool {')
        # Exactly the two locate misses: no generic held miss (it may be a write),
        # no ambiguity, partial, found item, negation, safety hold or flow.
        self.assertEqual(sorted(re.findall(r'\.\w+\("[a-z_]+"\)', miss)),
                         ['.locateHeld("not_found")', '.locateHeld("target_not_found")'])
        for forbidden in ('.held(', 'surveyHeld', 'located', 'ambiguous', 'negated', 'unknown_flow', 'no_query',
                          'no_reference', 'default', 'case ', 'reason'):
            self.assertNotIn(forbidden, miss)
        # Only one place decides what may be offered; the controller asks the session.
        self.assertEqual(2, SESSION.count('readOnlyMiss('))
        self.assertEqual(2, SESSION.count('Self.reviewable('))
        self.assertNotIn('readOnlyMiss', CONTROLLER)
        self.assertNotIn('.held("unsupported_intent")', CONTROLLER)
        held = SESSION.split('case "held":', 1)[1].split('case "review":', 1)[0]
        self.assertIn('guard finalSent, Self.reviewable(heldNotice) else {', held)
        self.assertIn('endForReview(heldNotice)', held)

    def test_notice_names_the_button_only_when_a_press_hands_over(self):
        render = body(CONTROLLER, 'private func renderAgent(_ session: LiveSession, busy: Bool, checkResult: Bool) {')
        self.assertIn('let offered = held && !agentButton.isHidden && agentButton.isEnabled && isAgentBusy?() != true',
                      render)
        self.assertLess(render.index('agentButton.isEnabled = '), render.index('let offered = '))
        self.assertLess(render.index('agentButton.isHidden = '), render.index('let offered = '))
        # Only over the held notice itself, never over a target issue or a follow-up line.
        self.assertIn('if [base, Self.handoffNotice(base), Self.routeNotice(base), Self.agentReady]'
                      '.contains(notice.stringValue) {', render)
        self.assertIn('notice.stringValue = routes ? Self.routeNotice(base) : offered ? Self.handoffNotice(base)\n'
                      '                : ready ? Self.agentReady : base', render)
        self.assertIn('let routes = held && onAutomaticAgentReview != nil && agentButton.isEnabled '
                      '&& isAgentBusy?() != true', render)
        self.assertIn('let ready = session.notice == .ready && offersAgents && !busy && !checkResult', render)
        route = body(CONTROLLER, 'private static func routeNotice(_ base: String) -> String {')
        self.assertIn('base + ', route)
        for word in ('보냈', '보낼게', '자동'):
            self.assertNotIn(word, route)
        hint = body(CONTROLLER, 'private static func handoffNotice(_ base: String) -> String {')
        self.assertIn('base + ', hint)                       # the full held text stays first
        self.assertIn('agentLongTitle', hint)
        self.assertIn('검토하세요', hint)
        for word in ('보냈', '보낼게', '자동'):
            self.assertNotIn(word, hint)
        # Typing goes through renderAgent, so the hint leaves with the held final.
        changed = body(CONTROLLER, 'private func draftChanged() {')
        self.assertIn('renderAgent(session', changed)
        # The no-hook texts are untouched: LiveNotice itself never names the agent button.
        notices = SOURCE.split('enum LiveNotice: Equatable {', 1)[1].split('\n}\n', 1)[0]
        self.assertNotIn('에이전트로 보내기', notices)
        self.assertIn('static let noAgent = "에이전트에게도 보내지 않았어요."', notices)

    def test_local_operations_wait_for_a_busy_agent_panel(self):
        press = CONTROLLER.split('holdControl.onPress = {', 1)[1].split('\n        }', 1)[0]
        self.assertLess(press.index('self.isAgentBusy?() != true'), press.index('pressBegan()'))
        talk = body(CONTROLLER, 'private func beginSpaceTalk() {')
        self.assertLess(talk.index('isAgentBusy?() != true'), talk.index('session?.pressBegan()'))
        command = body(CONTROLLER, 'func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {')
        newline = command.split('case #selector(NSResponder.insertNewline(_:)):', 1)[1].split('case ', 1)[0]
        # A stop word still ends local work; only a new directive waits.
        self.assertLess(newline.index('LiveText.isExactStop'), newline.index('isAgentBusy?() != true'))
        self.assertLess(newline.index('isAgentBusy?() != true'), newline.index('session?.submit(text)'))

    def test_button_is_a_safe_keyboard_stop_and_copy_is_not_an_example(self):
        # The button joins the Tab loop and its key sync only when offered, so
        # without the hook the loop is exactly the old one.
        panel = body(CONTROLLER, 'private func makePanel() -> LivePanelWindow {')
        self.assertIn('let agentStop: [NSView] = offersAgent ? [agentButton] : []', panel)
        self.assertIn('[cardCancel, stopButton, repinButton, closeButton] + agentStop\n', panel)
        self.assertNotIn('closeButton] + [agentButton]', CONTROLLER)
        sync = body(CONTROLLER, 'private func syncKeyTraversal(panelKey: Bool) {')
        self.assertIn('let agentStop: [LiveFirstMouseButton] = agentReserved ? [agentButton] : []', sync)
        self.assertIn('[cardCancel, stopButton, repinButton, closeButton] + agentStop where', sync)
        self.assertIn('agentButton.refusesFirstResponder = true', CONTROLLER)
        raw = (ROOT/'setup/LiveController.swift').read_text()
        agent = code(raw.split('// MARK: Agent handoff', 1)[1].split('// MARK: Accessibility', 1)[0])
        # Curly double quotes mark grammar examples elsewhere; none here.
        self.assertNotIn('“', agent)
        for forbidden in ('print(', 'NSLog', 'UserDefaults', 'Process(', 'confirm('):
            self.assertNotIn(forbidden, agent)


class AutomaticReviewSourceTests(unittest.TestCase):
    """General requests reach the agent panel for review, never for sending."""

    def test_hook_is_optional_and_installed_before_first_show(self):
        self.assertIn('var onAutomaticAgentReview: ((String, LiveTarget) -> Void)?', CONTROLLER)
        show = body(LIVE_BLOCKS, '@MainActor @objc func showLive() {')
        self.assertIn('live.onAutomaticAgentReview = ', show)
        self.assertLess(show.index('live.onAutomaticAgentReview = '), show.index('live.show()'))

    def test_review_frame_is_exact_and_answers_only_the_own_final(self):
        review = SESSION.split('case "review":', 1)[1].split('case "verified":', 1)[0]
        self.assertIn('let bare = LiveReply(state: "review", reason: "agent_review", kind: nil, token: nil, label: nil, '
                      'amount: nil,\n                                 previous: nil, row: nil, windowFrame: nil, '
                      'targetFrame: nil, number: nil)', review)
        self.assertIn('guard reply == bare, finalSent, !cardOffered, sentKind == nil, phase == .thinking, '
                      'finalText != nil else {\n                return settle(.protocolError)', review)
        self.assertLess(review.index('LiveVoiceCheck.surveyDoubt(voice)'), review.index('endForReview(.agentReview)'))
        for forbidden in ('channel', 'confirm', 'card =', 'highlight', 'overlay.show', 'remember('):
            self.assertNotIn(forbidden, review)
        # Preview, card and hold paths are where they were.
        self.assertLess(SESSION.index('case "held":'), SESSION.index('case "review":'))

    def test_review_ending_is_neutral_and_keeps_only_a_whole_final(self):
        notices = SOURCE.split('enum LiveNotice: Equatable {', 1)[1].split('\n}\n', 1)[0]
        tone = notices.split('var tone: Tone {', 1)[1].split('\n    }\n', 1)[0]
        self.assertRegex(tone, r'\.agentReview:\s*\n\s*return \.neutral\n')
        text = re.search(r'case \.agentReview: return "([^"]+)"', notices).group(1)
        for refusal in ('지원하지', '못', '보내지 않았', '다시', '거부'):
            self.assertNotIn(refusal, text)
        end = body(SESSION, 'private func endForReview(_ outcome: LiveNotice) {')
        for part in ('let text = finalText', 'var whole = sentKind == nil && !cardOffered',
                     'LiveVoiceCheck.surveyDoubt(voice) != nil { whole = false }',
                     'guard whole, let text, let target, targetIssue == nil, unresolved == nil else { return }',
                     'agentReview = AgentReview(text: text, id: generation, target: target)'):
            self.assertIn(part, end)
        self.assertLess(end.index('let text = finalText'), end.index('finish(outcome, keepHighlight: false)'))
        self.assertLess(end.index('finish(outcome, keepHighlight: false)'), end.index('agentReview = AgentReview('))
        for forbidden in ('channel', 'confirm', 'sendFinal', 'onChange'):
            self.assertNotIn(forbidden, end)

    def test_long_final_is_reviewed_whole_and_never_sent(self):
        text = SOURCE.split('enum LiveText {', 1)[1].split('\n}\n', 1)[0]
        self.assertIn('static let inputLimit = 200', text)
        self.assertIn('static let reviewLimit = 2000', text)
        review = body(text, 'static func reviewInput(_ text: String) -> String? {')
        self.assertIn('guard case .failure(.tooLong) = check(text) else { return nil }', review)
        self.assertIn('(inputLimit + 1...reviewLimit).contains(cleaned.unicodeScalars.count)', review)
        for forbidden in ('prefix', 'dropLast', 'suffix', '"…"'):
            self.assertNotIn(forbidden, review)
        long = body(SESSION, 'private func reviewableLong(_ text: String) -> String? {')
        self.assertIn('guard offersAgentReview, unresolved == nil, target != nil else { return nil }', long)
        local = body(SESSION, 'private func reviewLocally(_ text: String) {')
        for forbidden in ('channel', 'ensureBegun', 'sendFinal', 'finalSent', 'prefix', 'display('):
            self.assertNotIn(forbidden, local)
        self.assertLess(local.index('freshTarget()'), local.index('endForReview(.agentReview)'))
        submit = body(SESSION, 'func submit(_ text: String) {')
        speech = body(SESSION, 'private func speech(_ event: LiveSpeechEvent, _ current: UInt64) {')
        for path in (submit, speech):
            self.assertIn('if problem == .tooLong, let long = reviewableLong(text) {', path)
        self.assertEqual(2, SESSION.count('reviewLocally(long)'))
        self.assertIn('session.offersAgentReview = offersAgents', body(CONTROLLER, 'private func render() {'))

    def test_route_is_scheduled_once_after_render_and_rechecked(self):
        render = body(CONTROLLER, 'private func render() {')
        # Scheduled once, after the agent controls are rendered and placed, as
        # the step right before the final accessibility announcement; the
        # route itself runs only later through deferReview.
        self.assertEqual(1, render.count('scheduleReview(session)'))
        self.assertLess(render.index('renderAgent(session, busy: busy, checkResult: checkResult)'), render.index('scheduleReview(session)'))
        self.assertLess(render.index('place(panel, near: session.target)'), render.index('scheduleReview(session)'))
        self.assertLess(render.index('scheduleReview(session)'), render.index('accessibilityRendered(session, panel: panel)'))
        schedule = body(CONTROLLER, 'private func scheduleReview(_ session: LiveSession) {')
        self.assertLess(schedule.index('routedReview != review.id'), schedule.index('routedReview = review.id'))
        self.assertLess(schedule.index('routedReview = review.id'), schedule.index('deferReview {'))
        self.assertIn('agentDraft(session) == held', schedule)
        self.assertNotIn('hook(', schedule)
        route = body(CONTROLLER, 'private func routeReview(id: UInt64, text: String, epoch: UInt64) {')
        for part in ('epoch == routeEpoch', 'review.id == id', 'review.text == text', '!spaceHeld', 'session.card == nil',
                     'session.unresolvedNotice == nil', 'heldFinal(session) == text', 'agentDraft(session) == text',
                     'let taken = session.takeReview(review)'):
            self.assertIn(part, route)
        self.assertLess(route.index('session.takeReview(review)'), route.index('hook(taken.text, taken.target)'))
        # One call of the automatic hook, from the re-checked route only.
        self.assertEqual(1, CONTROLLER.count('hook(taken.text, taken.target)'))
        self.assertNotRegex(CONTROLLER, r'onAutomaticAgentReview\?\(')
        for forbidden in ('confirm', 'submit(', 'pressBegan', 'channel', 'request('):
            self.assertNotIn(forbidden, route)
        self.assertIn('Task { @MainActor in action() }', CONTROLLER)
        for head in ('func show() {', 'func close() {'):
            self.assertIn('routeEpoch &+= 1', body(CONTROLLER, head), head)

    def test_idle_help_says_general_requests_work(self):
        ready = CONTROLLER.split('static let agentReady = ', 1)[1].split('\n\n', 1)[0]
        self.assertIn('일반 요청', ready)
        self.assertNotIn('“', ready)                       # not a grammar example
        self.assertIn('그 밖의 일반 요청은 에이전트 창에 채워 검토해요', body(CONTROLLER, 'private func updateInputHelp('))
        # Without a hook the old line and help stay exactly.
        self.assertIn('"200자까지 적고 Return을 누르면 전달합니다. "', CONTROLLER)

    def test_too_long_names_the_bound_that_refused(self):
        # With an agent panel only finals past 2,000자 are refused; without a
        # hook, a target or with an unverified result the local 200자 stays.
        words = body(CONTROLLER, 'static func noticeText(')
        for part in ('session.notice == .tooLong', 'session.offersAgentReview', 'session.target != nil',
                     'session.unresolvedNotice == nil', 'return session.notice.text'):
            self.assertIn(part, words)
        self.assertIn('static let agentTooLong = "2,000자 안으로', CONTROLLER)
        self.assertIn('case .tooLong: return "200자 안으로 짧게 말하거나 적어 주세요."', SOURCE)
        self.assertIn('notice.stringValue = followUpIssue ?? Self.noticeText(session)', CONTROLLER)

    def test_route_fixture_keeps_every_controller_alive(self):
        # session.onChange holds the controller weakly: a dropped controller
        # never renders, so "not routed" checks would pass vacuously.
        fixture = (ROOT / 'tests/fixtures/live_auto_route.swift').read_text()
        self.assertNotRegex(fixture, r'let \(\w+, _, \w+\) = routed\(')
        for phrase in ('저장 버튼 눌러 줘', '이 페이지를 요약해 줘'):
            self.assertIn(f'("{phrase}", ', fixture)
        self.assertIn('check(c.routeReturn(long), "Return handled for a long request")', fixture)


FIXTURE = ROOT / 'tests/fixtures/live_auto_route.swift'
STUBS = ROOT / 'tests/fixtures/live_controller_check.swift'
RUNTIME_STATUS = ROOT / 'RuntimeStatus.swift'
SWIFTC = shutil.which('swiftc')
MAIN_MARK = '\n// @@ main\n'
STUB_END = '@MainActor func run()'
UNAVAILABLE = 3


def build(folder, version):
    """Controller (+ companion), the shared stubs and the fixture's main, offscreen."""
    companion, main = FIXTURE.read_text().split(MAIN_MARK, 1)
    stubs = STUBS.read_text()
    if STUB_END not in stubs:
        raise RuntimeError(f'{STUBS.name}: marker {STUB_END!r} not found')
    (folder / 'LiveController.swift').write_text((ROOT/'setup/LiveController.swift').read_text() + '\n' + companion)
    (folder / 'main.swift').write_text(stubs.split(STUB_END, 1)[0] + '\n' + main)
    shutil.copy2(RUNTIME_STATUS, folder / 'RuntimeStatus.swift')
    binary = folder / 'check'
    built = subprocess.run([SWIFTC, '-swift-version', version, 'RuntimeStatus.swift', 'LiveController.swift',
                            'main.swift', '-o', str(binary)], cwd=folder, capture_output=True, text=True, timeout=600)
    return binary, built


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'swiftc on macOS required')
class AutomaticReviewRunTests(unittest.TestCase):
    def test_builds_in_swift_5(self):
        with tempfile.TemporaryDirectory() as folder:
            _, built = build(Path(folder), '5')
        self.assertEqual(0, built.returncode, built.stderr[-6000:])

    def test_automatic_review_route(self):
        with tempfile.TemporaryDirectory() as folder:
            binary, built = build(Path(folder), '6')
            self.assertEqual(0, built.returncode, built.stderr[-6000:])
            result = subprocess.run([str(binary)], capture_output=True, text=True, timeout=120, cwd=folder)
        output = result.stdout + result.stderr
        if result.returncode == UNAVAILABLE and 'appkit-unavailable' in output:
            self.skipTest('needs a logged-in GUI session for AppKit views')
        self.assertEqual(0, result.returncode, output)
        self.assertIn('live-auto-route-pass', result.stdout)


if __name__ == '__main__':
    unittest.main()
