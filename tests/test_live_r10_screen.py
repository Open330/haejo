"""Haejo Live R10: a wide amount field is also asked at 25% and 75% of its centreline.

The real helper/LiveDirective.swift is compiled in a temporary directory with
the made-up app of tests/fixtures/live_occlusion.swift (everything above its
own cases) and the cases below. Nothing here touches AX, an app, the screen,
input or the microphone.
"""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from tests import test_live_occlusion as occ
except ImportError:
    import test_live_occlusion as occ

NINE = occ.CANDIDATE_POINTS
CUT = '\nvar out: [String: Any] = [:]\n'
CASES = r"""
var out: [String: Any] = [:]

func sample(_ width: CGFloat, x: CGFloat = 100, role: String = "AXTextField", label: String = "식비 금액",
            identifier: String = "haejo-live-food-amount", settable: Bool = true) -> [[Double]] {
    var f = HaejoLiveFacts()
    f.role = role; f.description = label; f.identifier = identifier; f.valueSettable = settable
    f.frame = CGRect(x: x, y: 250, width: width, height: 30)
    return HaejoLiveHit.candidatePoints(f, window: WINDOW).map { [Double($0.x), Double($0.y)] }
}
let samples: [String: [[Double]]] = [
    "at_limit": sample(160), "over_limit": sample(160.5), "wide": sample(400),
    "wide_submit": sample(400, role: "AXButton", label: "제출", identifier: "haejo-live-food-submit"),
    "wide_not_settable": sample(400, settable: false),
    "wide_not_amount": sample(400, label: "이름"),
    "outside": sample(400, x: WINDOW.maxX + 1), "clipped": sample(4000)]
out["points"] = samples

/// The food field (22) `width` wide; its submit button (23) starts at x 300.
func form(_ width: CGFloat) -> World {
    let w = page()
    w.move(22, to: CGRect(x: 100, y: 250, width: width, height: 30))
    return w
}
/// A 10-point-wide cover over the food row, centred on `x`.
func cover(_ w: World, _ x: CGFloat) {
    w.add(50, "AXGroup", under: WEB)
    w.front.insert((50, CGRect(x: x - 5, y: 240, width: 10, height: 50)), at: 0)
}
func observe(_ width: CGFloat, _ setup: (World) -> Void) -> [String: Any] {
    let w = form(width); setup(w)
    return report(w, run(w))
}
out["observe"] = [
    "wide": observe(180) { _ in },
    "wide_quarter": observe(180) { cover($0, 145) },
    "wide_three_quarters": observe(180) { cover($0, 235) },
    "narrow_quarter": observe(160) { cover($0, 140) },
    "late": observe(180) { $0.hitCost = 0.04 }]

func act(_ index: Int, _ width: CGFloat, _ after: (World) -> Void) -> [String: Any] {
    let w = form(width)
    guard let item = run(w).snapshot.item(index), let kind = item.kind, !item.binding.isEmpty else {
        return ["type": "not bound"]
    }
    let before = w.hitCount
    after(w)
    var inputs = 0
    let guardrail = HaejoLiveGuard(
        stopped: { w.stopped }, callerGone: { false }, currentEpoch: { E },
        observationCurrent: { true }, scopeCurrent: { true }, foreground: { true },
        freshBinding: {
            let deadline = w.clock + HaejoLive.recheckSeconds
            let facts = w.fresh(index, deadline: deadline)
            var pair: (index: Int, node: Int, facts: HaejoLiveFacts)? = nil
            if let p = item.pairedIndex { pair = (p, p, w.fresh(p, deadline: deadline)) }
            return HaejoLiveOcclusion.binding(epoch: E, scope: scope, index: index, node: index, facts: facts, pair: pair,
                                              probe: w.probe(), now: w.now, deadline: deadline, stopped: { w.stopped })
        })
    let action: HaejoLiveAction = kind == .amount ? .setAmount(index: index, digits: "3000") : .press(index: index)
    let io = HaejoLiveIO(
        recheck: { guardrail.problem(epoch: E, binding: item.binding) },
        halted: { guardrail.standing(epoch: E) },
        write: { _ in inputs += 1; return .success }, read: { "3000" },
        press: { inputs += 1; return .success }, settle: { _, done in done() })
    let reply = HaejoLiveDispatch.perform(action, epoch: E, obsID: "o1", io: io)
    return ["type": reply["type"] as? String ?? "", "error": reply["error"] as? String ?? "", "inputs": inputs,
            "hits": w.hitCount - before, "budgets": w.hitBudgets.dropFirst(before).map(Double.init)]
}
out["act"] = [
    "amount": act(22, 180) { _ in },
    "amount_quarter": act(22, 180) { cover($0, 145) },
    "amount_three_quarters": act(22, 180) { cover($0, 235) },
    "submit": act(23, 180) { _ in },
    "submit_pair_quarter": act(23, 180) { cover($0, 145) },
    "narrow_quarter": act(22, 160) { cover($0, 140) },
    "late": act(22, 180) { $0.hitCost = 0.095 },
    "narrow_in_time": act(22, 160) { $0.hitCost = 0.095 },
    "stopped": act(22, 180) { $0.stopAtHit = $0.hitCount + 10 }]

print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
"""


@unittest.skipUnless(sys.platform == 'darwin' and occ.swiftc(), 'Swift toolchain required')
class WideFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = (occ.ROOT / 'tests' / 'fixtures' / 'live_occlusion.swift').read_text(encoding='utf-8')
        if fixture.count(CUT) != 1:
            raise AssertionError('live_occlusion.swift: the made-up app no longer ends where expected')
        sdk = ['-sdk', occ.SDK] if Path(occ.SDK).exists() else []
        with tempfile.TemporaryDirectory(prefix='haejo-live-r10-') as folder:
            folder = Path(folder)
            shutil.copy(occ.ROOT / 'helper' / 'LiveDirective.swift', folder / 'LiveDirective.swift')
            (folder / 'main.swift').write_text(fixture.split(CUT)[0] + CASES, encoding='utf-8')
            built = subprocess.run([occ.swiftc(), '-target', occ.TARGET, *sdk, str(folder / 'LiveDirective.swift'),
                                    str(folder / 'main.swift'), '-o', str(folder / 'harness')],
                                   capture_output=True, text=True, timeout=300)
            if built.returncode != 0:
                raise AssertionError('r10 harness did not build: ' + built.stderr[-4000:])
            ran = subprocess.run([str(folder / 'harness')], capture_output=True, text=True, timeout=60)
            if ran.returncode != 0:
                raise AssertionError('r10 harness failed: ' + ran.stderr[-4000:])
            cls.r = json.loads(ran.stdout)

    def test_only_a_settable_amount_field_over_160_gets_the_two_points(self):
        p = self.r['points']
        for key in ('at_limit', 'wide_submit', 'wide_not_settable', 'wide_not_amount'):
            self.assertEqual(NINE, len(p[key]), key)
        self.assertEqual([], p['outside'])
        self.assertEqual([[275, 265], [625, 265]], p['clipped'][NINE:])
        self.assertEqual([[140.125, 265], [220.375, 265]], p['over_limit'][NINE:])
        self.assertEqual([[200, 265], [400, 265]], p['wide'][NINE:])
        self.assertEqual(p['wide_submit'], p['wide'][:NINE], 'the nine points are unchanged and come first')

    def test_observation_binds_an_uncovered_wide_field_for_two_more_hits(self):
        value = self.r['observe']['wide']
        self.assertIs(value['complete'], True)
        self.assertEqual(occ.ROWS, value['bound'])
        self.assertEqual(6 * NINE + 2 + 2, value['hits'])

    def test_a_cover_between_the_nine_points_binds_nothing(self):
        for key in ('wide_quarter', 'wide_three_quarters'):
            with self.subTest(case=key):
                value = self.r['observe'][key]
                self.assertEqual(['shown'] * 2 + ['covered'] + ['shown'] * 3, value['candidate_verdicts'])
                self.assertIs(value['complete'], False)
                self.assertEqual([], value['bound'])
                self.assertNotIn('식비 금액', value['labels'])

    def test_a_160_point_field_keeps_exactly_nine_points(self):
        value = self.r['observe']['narrow_quarter']
        self.assertEqual((occ.ROWS, 6 * NINE + 2), (value['bound'], value['hits']))
        act = self.r['act']['narrow_quarter']
        self.assertEqual(('acted', 1, NINE), (act['type'], act['inputs'], act['hits']))

    def test_the_two_points_are_asked_again_before_the_input(self):
        for key, hits in (('amount', NINE + 2), ('submit', 2 * NINE + 2)):
            with self.subTest(case=key):
                act = self.r['act'][key]
                self.assertEqual(('acted', 1, hits), (act['type'], act['inputs'], act['hits']))
        for key, hits in (('amount_quarter', NINE + 1), ('amount_three_quarters', NINE + 2),
                          ('submit_pair_quarter', 2 * NINE + 1)):
            with self.subTest(case=key):
                act = self.r['act'][key]
                self.assertEqual(('error', 'live_target_changed', 0, hits),
                                 (act['type'], act['error'], act['inputs'], act['hits']))

    def test_the_existing_time_limits_and_stop_bound_the_extra_points(self):
        value = self.r['observe']['late']
        self.assertIn('unknown', value['candidate_verdicts'])
        self.assertEqual([], value['bound'])
        self.assertLessEqual(value['elapsed'], 2 + 0.04 + 0.01, 'no hit starts past the observation deadline')
        late, stopped = self.r['act']['late'], self.r['act']['stopped']
        self.assertEqual(('live_target_changed', 0, NINE + 2), (late['error'], late['inputs'], late['hits']))
        self.assertLessEqual(late['budgets'][-1], 0.05 + 1e-6, 'only the time left of the one second')
        self.assertLessEqual(max(late['budgets']), 0.25 + 1e-6)
        self.assertEqual('acted', self.r['act']['narrow_in_time']['type'])
        self.assertEqual(('aborted_by_user', 0, NINE + 1), (stopped['error'], stopped['inputs'], stopped['hits']))


if __name__ == '__main__':
    unittest.main()
