"""Saved-flow library: `haejo flows` data layer and the app's Flow page."""
from pathlib import Path
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

from haejo import flow_library as L
from haejo.store import FlowStore

ROOT = Path(__file__).resolve().parents[1]
KOREAN = '계산기로_곱하기_테스트'


def seed(folder, names=None):
    """Write built-in recipes as saved flows (flows/*.json is not tracked)."""
    from haejo.library import builders
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    built = builders()
    for name in names or sorted(built):
        (folder / f'{name}.json').write_text(built[name]().to_json())
    return built


class FlowLibraryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.store = FlowStore(os.path.join(self.folder, 'lib'))
        seed(self.store.path, ['calc_arith', 'textedit_save_as'])
        raw = json.loads(Path(self.store.path, 'calc_arith.json').read_text()); raw['name'] = KOREAN
        Path(self.store.path, f'{KOREAN}.json').write_text(json.dumps(raw, ensure_ascii=False))

    def tearDown(self):
        shutil.rmtree(self.folder)

    def test_lists_every_builtin_recipe_and_reports_damage(self):
        source = Path(self.folder, 'built')
        built = seed(source)
        for f in source.glob('*.json'):
            L.import_file(str(f), store=self.store, force=True)
        Path(self.store.path, 'broken.json').write_text('{"x":')
        flows = {e['name']: e for e in L.list_flows(self.store)['flows']}
        self.assertEqual(set(built) | {KOREAN, 'broken'}, set(flows))
        self.assertEqual('corrupt_flow', flows['broken']['error'])
        self.assertTrue(all(e['ok'] for n, e in flows.items() if n != 'broken'))
        self.assertTrue(flows['calc_arith']['shadowed_by_builtin'])
        self.assertFalse(flows[KOREAN]['shadowed_by_builtin'])

    def test_lasting_steps_follow_the_run_policy(self):
        save_as = L.detail('textedit_save_as', self.store)['flow']
        self.assertEqual(1, save_as['consequential_steps'])
        self.assertEqual(['confirm'], [s['policy'] for s in save_as['steps'] if s['consequential']])
        # Calculator AC is a reversible ephemeral delete: the run does not stop for it.
        calc = L.detail('calc_arith', self.store)['flow']
        self.assertEqual(0, calc['consequential_steps'])
        self.assertEqual('계산기를 지웁니다', calc['steps'][0]['label'])

    def test_detail_describes_saved_checks_without_operands_or_runtime_outcomes(self):
        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text())
        steps = raw['steps']
        steps[0].update(
            postcondition={'equals': 'private-exact-result',
                           'all_of': [{'absent_role': 'private-role'}]},
            skip_if={'field': {'identifier': 'private-check-selector'}, 'exists': True},
            ready_when={'field': {'identifier': 'private-hint-selector'},
                        'attribute': 'Value', 'equals': 'private-ready-value'},
        )
        steps[1].pop('postcondition', None)
        steps[1].pop('ready_when', None)
        steps[1].update(expect='private-legacy-text', unverified_ok=True)
        steps.extend([
            {'action': 'wait_until', 'until': {'contains': 'private-wait-text'}, 'timeout_s': 15},
            {'action': 'click', 'selector': {'identifier': 'another-button'}},
        ])
        path.write_text(json.dumps(raw))

        flow = L.detail('calc_arith', self.store)['flow']
        self.assertTrue(flow['ok'], flow.get('detail'))
        checks = [step['verification'] for step in flow['steps']]
        self.assertEqual({
            'outcome': 'not_run',
            'checks': [
                {'kind': 'postcondition', 'predicates': ['equals', 'all_of']},
                {'kind': 'skip_if', 'predicates': ['exists']},
                {'kind': 'ready_when', 'predicates': ['equals']},
            ],
            'unverified_ok': False,
        }, checks[0])
        self.assertEqual({'outcome': 'not_run', 'checks': [
            {'kind': 'expect', 'predicates': ['contains']},
        ], 'unverified_ok': True}, checks[1])
        self.assertEqual([{'kind': 'until', 'predicates': ['contains']}], checks[-2]['checks'])
        self.assertEqual({'outcome': 'not_run', 'checks': [], 'unverified_ok': False}, checks[-1])
        self.assertNotIn('private-', json.dumps(flow))
        summaries = L.list_flows(self.store)['flows']
        self.assertTrue(all('readiness' not in item and 'steps' not in item for item in summaries))

    def test_detail_preflights_an_unlocked_console_without_launch_or_ax(self):
        def app(bundle, name, *, policy=0, pid=42):
            return SimpleNamespace(bundleIdentifier=lambda: bundle, localizedName=lambda: name,
                                   activationPolicy=lambda: policy, processIdentifier=lambda: pid,
                                   isTerminated=lambda: False)

        path = Path(self.store.path, 'preflight_app.json')
        raw = json.loads(Path(self.store.path, 'calc_arith.json').read_text())
        other = app('test.other', 'Other')
        regular = app('test.editor', 'Editor')
        agent = app('test.editor.agent', 'Editor', policy=2)
        unusable = app('test.editor', 'Editor', pid=-1)
        backend = Mock()
        cases = [
            ('TEST.EDITOR', [regular], None, 'available', 'target_running', 'running'),
            ('Editor', [agent, regular], None, 'available', 'target_running', 'running'),
            ('Editor', [agent], None, 'unknown', 'app_name_unresolved', 'unknown'),
            ('Editor', [regular, app('test.another', 'Editor')], None,
             'unknown', 'app_resolution_ambiguous', 'unknown'),
            ('test.editor', [unusable], None, 'unknown', 'app_process_unavailable', 'unknown'),
            ('test.editor', [other], '/Applications/Editor.app',
             'available', 'target_installed', 'installed'),
            ('test.editor', [other], None, 'unknown', 'app_not_found', 'not_found'),
            ('test.editor', [], None, 'unknown', 'workspace_unavailable', 'unknown'),
        ]
        with patch.object(L.sys, 'platform', 'darwin'), \
                patch('haejo.session.lock_state', return_value={
                    'on_console': True, 'locked': False, 'login_done': True,
                }), patch('haejo.app_launch.NativeLaunchBackend', return_value=backend):
            for target, apps, installed, status, reason, target_state in cases:
                with self.subTest(target=target, reason=reason):
                    backend.reset_mock()
                    backend.workspace.runningApplications.return_value = apps
                    backend.resolve.return_value = installed
                    raw['target'] = target
                    path.write_text(json.dumps(raw))
                    self.assertEqual({'status': status, 'reason': reason, 'target_state': target_state},
                                     L.detail('preflight_app', self.store)['flow']['readiness'])
                    backend.start.assert_not_called()
                    backend.pump.assert_not_called()
                    if reason not in ('target_installed', 'app_not_found'):
                        backend.resolve.assert_not_called()

    def test_reviewed_copy_runs_its_own_target_and_refuses_changed_contents(self):
        from contextlib import redirect_stderr
        from haejo import cli

        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text())
        raw['target'] = 'unrelated.application'
        path.write_text(json.dumps(raw))
        with patch.object(L, '_readiness', return_value={}) as check:
            detail = L.detail('calc_arith', self.store)['flow']
        self.assertEqual('unrelated.application', detail['target'])
        self.assertTrue(detail['shadowed_by_builtin'])
        check.assert_called_once_with('unrelated.application')
        self.assertEqual('com.apple.calculator', cli._load_recipe('calc_arith').target)
        args = ['run', str(path), '--flow-sha256', detail['content_sha256']]
        with patch.object(cli, '_run_flow', return_value=0) as dispatch:
            self.assertEqual(0, cli.main(args))
            self.assertEqual('unrelated.application', dispatch.call_args.args[0].target)
            dispatch.reset_mock()
            path.write_text(path.read_text() + '\n')
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                self.assertEqual(2, cli.main(args))
            self.assertIn('flow_changed', stderr.getvalue())
            dispatch.assert_not_called()

    def test_preflight_leaves_parameterized_and_unavailable_targets_inspectable(self):
        with patch.object(L.sys, 'platform', 'darwin'), \
                patch('haejo.session.lock_state') as lock, \
                patch('haejo.app_launch.NativeLaunchBackend') as backend:
            self.assertEqual('parameterized_target', L._readiness('{{apps[choice]}}')['reason'])
            self.assertEqual('unsupported_target', L._readiness('ios:safari')['reason'])
            lock.assert_not_called()
            lock.return_value = {'on_console': True, 'locked': True, 'login_done': False}
            result = L.detail('calc_arith', self.store)['flow']['readiness']
            self.assertEqual(('blocked', 'screen_locked'), (result['status'], result['reason']))
            lock.return_value = {'on_console': True, 'locked': None, 'login_done': True}
            self.assertEqual('console_unavailable', L._readiness('TextEdit')['reason'])
            backend.assert_not_called()
            lock.return_value = {'on_console': True, 'locked': False, 'login_done': True}
            backend.side_effect = ImportError('private native error')
            flow = L.detail('calc_arith', self.store)['flow']
            self.assertTrue(flow['ok'])
            self.assertEqual('target_resolution_unavailable', flow['readiness']['reason'])
            self.assertNotIn('private native error', json.dumps(flow))
        with patch.object(L.sys, 'platform', 'linux'):
            self.assertEqual('unsupported_platform', L._readiness('TextEdit')['reason'])

    def test_set_keeps_unmodelled_fields_and_types(self):
        path = Path(self.store.path, 'calc_arith.json')
        raw = json.loads(path.read_text()); raw['x_note'] = 'kept'; raw['params']['n'] = 3
        path.write_text(json.dumps(raw))
        result = L.set_fields('calc_arith', params={'a': '99', 'n': '7', 'b': ''},
                              intents=['계산기로 {{a}} 곱하기 {{b}}', '계산기로 {{a}} 곱하기 {{b}}'], store=self.store)
        saved = json.loads(path.read_text())
        self.assertEqual('kept', saved['x_note'])
        self.assertEqual(('99', 7, None), (saved['params']['a'], saved['params']['n'], saved['params']['b']))
        self.assertEqual(['계산기로 {{a}} 곱하기 {{b}}'], result['flow']['intents'])

    def test_edits_that_name_nothing_are_refused_unchanged(self):
        before = Path(self.store.path, 'calc_arith.json').read_text()
        for kwargs, code in (({'params': {'zz': '1'}}, 'unknown_parameter'),
                             ({'intents': ['{{nope}} 해줘']}, 'invalid_intents')):
            with self.assertRaises(L.LibraryError) as caught:
                L.set_fields('calc_arith', store=self.store, **kwargs)
            self.assertEqual(code, caught.exception.code)
        self.assertEqual(before, Path(self.store.path, 'calc_arith.json').read_text())

    def test_rename_remove_and_names(self):
        L.rename('calc_arith', 'calc_mul2', self.store)
        self.assertEqual('calc_mul2', json.loads(Path(self.store.path, 'calc_mul2.json').read_text())['name'])
        self.assertFalse(Path(self.store.path, 'calc_arith.json').exists())
        for bad in ('bad/name', '../x', '', 'a' * 81, 'a.b'):
            with self.assertRaises(L.LibraryError):
                L.rename('calc_mul2', bad, self.store)
        with self.assertRaises(L.LibraryError) as caught:
            L.rename('calc_mul2', 'textedit_save_as', self.store)
        self.assertEqual('flow_exists', caught.exception.code)
        L.remove('calc_mul2', self.store)
        self.assertFalse(Path(self.store.path, 'calc_mul2.json').exists())

    def test_bundled_flows_are_read_only(self):
        bundled = os.path.join(self.folder, 'bundled')
        seed(bundled, ['calendar_today'])
        store = FlowStore(self.store.path, builtin_path=bundled)
        entry = L.detail('calendar_today', store)['flow']
        self.assertEqual(('builtin', False), (entry['source'], entry['editable']))
        for call in (lambda: L.remove('calendar_today', store),
                     lambda: L.rename('calendar_today', 'x', store),
                     lambda: L.set_fields('calendar_today', intents=[], store=store)):
            with self.assertRaises(L.LibraryError) as caught:
                call()
            self.assertEqual('flow_read_only', caught.exception.code)

    def test_save_refuses_overwrite_and_invalid_files(self):
        source = Path(self.folder, 'mine.json')
        seed(self.folder, ['finder_open_folder'])
        raw = json.loads(Path(self.folder, 'finder_open_folder.json').read_text()); raw['name'] = 'mine'
        source.write_text(json.dumps(raw))
        self.assertEqual('mine', L.import_file(str(source), store=self.store)['flow']['name'])
        with self.assertRaises(L.LibraryError) as caught:
            L.import_file(str(source), store=self.store)
        self.assertEqual('flow_exists', caught.exception.code)
        L.import_file(str(source), name='other', store=self.store)
        Path(self.folder, 'bad.json').write_text('{"name": "bad", "steps": "no"}')
        with self.assertRaises(L.LibraryError) as caught:
            L.import_file(str(Path(self.folder, 'bad.json')), store=self.store)
        self.assertEqual('invalid_flow', caught.exception.code)
        self.assertFalse(Path(self.store.path, 'bad.json').exists())

    def test_json_cli_reports_errors_as_codes(self):
        import haejo.store as store_module
        original = store_module.default_directory
        store_module.default_directory = lambda: self.store.path
        try:
            out = io.StringIO()
            with redirect_stdout(out):
                code = L.main(['show', 'missing', '--json'])
            self.assertEqual((1, 'flow_not_found'), (code, json.loads(out.getvalue())['error']))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(0, L.main(['--json']))
            self.assertEqual(3, len(json.loads(out.getvalue())['flows']))
        finally:
            store_module.default_directory = original

    def test_subcommand_help_does_not_read_or_save_flows(self):
        from haejo import cli
        with patch.object(L, 'detail') as detail, patch.object(L, 'import_file') as save:
            for verb in ('show', 'save'):
                for flag in ('-h', '--help'):
                    with self.subTest(verb=verb, flag=flag), redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(0, cli.main(['flows', verb, flag]))
                        self.assertIn(f'haejo flows {verb} <', out.getvalue())
            detail.assert_not_called()
            save.assert_not_called()


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'AppKit required')
class FlowPageTests(unittest.TestCase):
    def test_page_drives_the_real_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder); lib = folder / 'lib'; (folder / 'product/Logs').mkdir(parents=True)
            seed(lib, ['calc_arith', 'textedit_save_as', 'finder_open_folder'])
            (lib / 'broken_one.json').write_text('{"broken": ')
            (folder / 'run.py').write_text(
                'import sys\nsys.path.insert(0, %r)\nimport haejo.store as s\n'
                's.default_directory = lambda: %r\ns.builtin_directory = lambda: None\n'
                'from pathlib import Path\nimport haejo.session as session\n'
                'session.lock_state = lambda: dict(on_console=True, login_done=True, locked=Path(%r).exists())\n'
                'from haejo.flow_library import main\nsys.exit(main(sys.argv[1:]))\n' %
                (str(ROOT), str(lib), str(folder / 'screen-locked')))
            (folder / 'ActivityCenter.swift').write_text((ROOT / 'setup/ActivityCenter.swift').read_text().replace('private ', ''))
            (folder / 'main.swift').write_text(r'''
import AppKit
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
let W=CommandLine.arguments[1], python=CommandLine.arguments[2]
var replays:[[String]]=[]
let releaseDetail = DispatchSemaphore(value: 0)
let delayFile = URL(fileURLWithPath: W + "/delay-detail")
let page=FlowLibraryPage(runner:{ args in
  if args.first == "run" { replays.append(args); return (0, Data("  done — 결과: 418\n".utf8)) }
  if args.prefix(3).elementsEqual(["flows", "show", "finder_open_folder"]),
     FileManager.default.fileExists(atPath: delayFile.path) {
      try FileManager.default.removeItem(at: delayFile)
      _ = releaseDetail.wait(timeout: .now() + 5)
  }
  let p=Process(); p.executableURL=URL(fileURLWithPath:python); p.arguments=["-I",W+"/run.py"]+Array(args.dropFirst())
  let o=Pipe(); p.standardOutput=o; try p.run(); let d=o.fileHandleForReading.readDataToEndOfFile(); p.waitUntilExit(); return (p.terminationStatus,d)
})
func pump(_ until:()->Bool){ let end=Date().addingTimeInterval(30); while !until() && Date()<end { RunLoop.main.run(until:Date().addingTimeInterval(0.05)) } }
let center=ActivityCenter(store:ActivityStore(root:URL(fileURLWithPath:W+"/product")),refreshAutomatically:true,flowPage:page)
center.presentFlows()
pump { page.current != nil && !page.busy }
assert(page.flows.count==4 && page.flows.last!.name=="broken_one" && !page.flows.last!.ok)
assert(page.split.subviews[0].frame.width>=240)
try! Data().write(to: delayFile)
page.search.stringValue="finder_open_folder"; page.applyFilter()
page.search.stringValue="no-match"; page.applyFilter()
releaseDetail.signal()
pump { !page.busy }
assert(page.current == nil && page.filtered.isEmpty && page.actionButtons.isEmpty,
       "An older detail request restored actions after the search became empty")
page.search.stringValue="save_as"; page.applyFilter(); pump { page.current?.name=="textedit_save_as" && !page.busy }
assert(page.current!.consequential==1 && page.current!.shadowed)
page.search.stringValue="calc_arith"; page.applyFilter(); pump { page.current?.name=="calc_arith" && !page.busy }
let rootView = center.window!.contentView!
center.window!.setContentSize(NSSize(width: 900, height: 600))
rootView.layoutSubtreeIfNeeded()
page.split.setPosition(page.split.bounds.width - 300 - page.split.dividerThickness, ofDividerAt: 0)
rootView.layoutSubtreeIfNeeded()
page.layoutDetail()
let detailViewport = (page.split.subviews[1] as! NSScrollView).contentView
assert(detailViewport.bounds.width <= 301)
for control in page.actionButtons.map({ $0 as NSControl }) + page.paramFields.values.map({ $0 as NSControl }) {
    let frame = control.convert(control.bounds, to: detailViewport)
    assert(frame.minX >= 0 && frame.maxX <= detailViewport.bounds.maxX + 1,
           "Flow control is clipped at minimum width: \(frame)")
}
let runButton = page.actionButtons.first { $0.accessibilityIdentifier() == "haejo.flows.run" }!
assert(runButton.keyEquivalent.isEmpty, "Return in an editor must not launch a Flow")
let calculatorRow = page.table.selectedRow
page.table.deselectAll(nil)
assert(page.table.selectedRow == -1 && page.current == nil && page.actionButtons.isEmpty,
       "Deselection left an old Flow actionable")
assert(page.detail.arrangedSubviews.contains { ($0 as? NSTextField)?.stringValue == "Flow를 선택하세요" })
page.runFlow()
assert(!page.running && replays.isEmpty)
page.table.selectRowIndexes(IndexSet(integer: calculatorRow), byExtendingSelection: false)
pump { page.current?.name=="calc_arith" && !page.busy }
let activeInput = page.paramFields["a"]!
assert(center.window!.makeFirstResponder(activeInput))
activeInput.currentEditor()!.string = "99"
assert(page.parameterArguments().contains("a=99"), "Run ignored the active editor")
assert(page.saveArguments().contains("a=99"), "Save ignored the active editor")
let digest = page.current!.contentDigest
assert(digest.count == 64)
assert(page.runArguments(confirmed:false)==["run",W+"/lib/calc_arith.json","--flow-sha256",digest,"-p","a=99","-p","b=34","-p","op=*","--helper"])
assert(page.current?.steps.contains(where: { !$0.verification.isEmpty }) == true)
let reviewSteps = (1...7).map { FlowStepSummary(index: $0, action: "click", label: "검토 \($0)", reason: "변경 \($0)", consequential: true) }
let reviewAlert = page.confirmation(for: "fixture", steps: reviewSteps)
let reviewScroll = reviewAlert.accessoryView as! NSScrollView
let reviewText = reviewScroll.documentView as! NSTextView
assert(reviewAlert.informativeText.contains("7개") && !reviewText.isEditable)
assert(reviewText.string.split(separator: "\n").count == 7 && reviewText.string.contains("검토 7"))
let lockFile = URL(fileURLWithPath:W+"/screen-locked")
try! Data().write(to:lockFile)
page.runFlow(); pump { !page.running && page.status.stringValue.contains("잠겨") }
assert(replays.isEmpty && page.current?.readiness?.status=="blocked")
assert(page.paramFields["a"]?.stringValue=="99")
try! FileManager.default.removeItem(at:lockFile)
page.runFlow(); pump { !page.running && page.status.stringValue.contains("완료") }
assert(replays.count==1 && page.status.stringValue.contains("418"))
assert(replays[0].contains("a=99"))
assert(center.window!.makeFirstResponder(nil))
page.paramFields["b"]!.stringValue=""; page.runFlow(); assert(page.status.stringValue.contains("b") && replays.count==1)
page.paramFields["b"]!.stringValue="34"
page.intentsView.string="계산기로 {{a}} 곱하기 {{b}}\n"
page.saveFields(); pump { page.status.stringValue.contains("저장했어요") && !page.busy }
assert(page.current!.params.first{ $0.0=="a" }!.1=="99" && page.current!.intents==["계산기로 {{a}} 곱하기 {{b}}"])
page.intentsView.string="{{nope}} 해줘"; page.saveFields(); pump { page.status.stringValue.contains("입력값이어야") && !page.busy }
page.rename("calc_arith", to:"calc_mul2"); pump { page.current?.name=="calc_mul2" && !page.busy }
assert(FileManager.default.fileExists(atPath:W+"/lib/calc_mul2.json") && !FileManager.default.fileExists(atPath:W+"/lib/calc_arith.json"))
page.rename("calc_mul2", to:"bad/name"); pump { page.status.stringValue.contains("이름에는") && !page.busy }
center.presentFlows(); page.remove("calc_mul2"); pump { page.status.stringValue.contains("삭제했어요") && !page.busy && page.flows.count==3 }
assert(!FileManager.default.fileExists(atPath:W+"/lib/calc_mul2.json"))
try! center.snapshot(to:URL(fileURLWithPath:W+"/shot"),flowsPage:true)
print("flow-page-pass")
''')
            built = subprocess.run(['swiftc', 'ActivityCenter.swift', 'main.swift', '-o', 'check'], cwd=folder, capture_output=True, text=True, timeout=180)
            self.assertEqual(0, built.returncode, built.stderr)
            result = subprocess.run([str(folder / 'check'), str(folder), sys.executable], capture_output=True, text=True, timeout=120)
            self.assertEqual(0, result.returncode, result.stderr + result.stdout)
            self.assertIn('flow-page-pass', result.stdout)
            self.assertTrue((folder / 'shot/app.png').is_file())


if __name__ == '__main__':
    unittest.main()
