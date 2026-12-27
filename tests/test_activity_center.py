"""Read real JSONL fixtures and exercise native controls, never user windows."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from haejo.preferences import load_preferences
from haejo.access_log import AccessLog

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform=='darwin','AppKit required')
class ActivityCenterTests(unittest.TestCase):
    def test_history_groups_calls_by_task(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder); product=folder/'Haejo'; logs=product/'Logs'; logs.mkdir(parents=True)
            tid='t-'+'a'*24; ended='t-'+'b'*24; missing='t-'+'c'*24
            for task_id, meta in ((tid, dict(state='open',result=None,goal='수강 진행',detail='사용자 요청: 법정교육 3과목 수강')), (ended, dict(state='closed',result='failed',goal='끝난 작업'))):
                d=product/'Tasks'/task_id; d.mkdir(parents=True)
                (d/'task.json').write_text(json.dumps(dict(schema=1,id=task_id,created_at='x',closed_at=None,**meta)))
            (product/'Tasks'/tid/'events.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in (
                dict(schema=1,event='invocation_start',invocation='e'*32,why='진도 화면 확인',at='2026-11-09T02:12:00.000000+00:00'),
                dict(schema=1,event='note',text='팝업을 닫기로 결정',at='2026-11-09T02:13:00.000000+00:00'),
                dict(schema=1,event='note',text='오래된 판단',at='2026-11-09T01:00:00.000000+00:00'))))
            def write(index, minute, task_id=None, exit_code=0, command='session'):
                start=dict(schema=1,event='command_start',command=command,at=f'2026-11-09T02:{minute:02d}:00.000000+00:00',elapsed_ms=0)
                if task_id: start['task_id']=task_id
                if index==2: start['invocation_id']='e'*32
                rows=[start,dict(schema=1,event='access_start',operation='observe',target='com.apple.Safari',elapsed_ms=5),
                      dict(schema=1,event='access_end',operation='observe',target='com.apple.Safari',type='observation',elapsed_ms=9),
                      dict(schema=1,event='command_end',exit_code=exit_code,elapsed_ms=10)]
                (logs/(f'haejo-20261109T02{minute:02d}00000000Z-'+format(index,'x')*32+'.jsonl')).write_text(''.join(json.dumps(r)+'\n' for r in rows))
            write(1,10,tid);write(2,12,tid,2);write(3,14,tid);write(4,11);write(5,5,ended);write(6,6,missing);write(7,7,'t-NOTVALID')
            source=(ROOT/'setup/ActivityCenter.swift').read_text().replace('private ', '')
            (folder/'ActivityCenter.swift').write_text(source)
            (folder/'main.swift').write_text(r'''
import AppKit
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
let store=ActivityStore(root:URL(fileURLWithPath:CommandLine.arguments[1]))
let groups=try! store.groups()
assert(groups.count==5, "\(groups.count)")
let open=groups[0]
assert(open.isTask && open.records.count==3 && open.title=="수강 진행" && open.status=="진행 중")
assert(!open.failed && !open.complete && open.records.first!.started > open.records.last!.started)
let closed=groups.first{$0.taskID?.hasPrefix("t-bbb") == true}!
assert(closed.failed && closed.complete && closed.status=="실패")
assert(closed.records[0].failed == (closed.records[0].reason=="unknown_failure"))
let refused=open.records.first{$0.failed}!
assert(refused.reason=="unknown_failure" && open.records.filter{!$0.reason.isEmpty}.count==1)
let orphan=groups.first{$0.taskID?.hasPrefix("t-ccc") == true}!
assert(orphan.task == nil && orphan.title.hasPrefix("작업 t-ccc"))
assert(groups.filter{!$0.isTask}.count==2)
let center=ActivityCenter(store:store,refreshAutomatically:false)
try! center.snapshot(to:URL(fileURLWithPath:CommandLine.arguments[1]).appendingPathComponent("snapshot"))
assert(center.filtered.count==5 && center.filtered[0].key==open.key)
assert(center.summary.stringValue.hasPrefix("최근 7개 실행 · 작업 3개"), center.summary.stringValue)
let texts=center.detail.arrangedSubviews.compactMap{($0 as? NSTextField)?.stringValue}
assert(texts.contains("수강 진행") && texts.contains{$0.hasPrefix("1. 연속 작업")} && texts.contains{$0.hasPrefix("3. 연속 작업")}, "\(texts)")
assert(texts.contains("요청 설명") && texts.contains("사용자 요청: 법정교육 3과목 수강") && texts.contains("이유 · 진도 화면 확인"), "\(texts)")
let notes=center.detail.arrangedSubviews.compactMap{($0 as? NSStackView)?.arrangedSubviews.last as? NSStackView}.compactMap{($0.arrangedSubviews.first as? NSTextField)?.stringValue}.filter{$0.hasPrefix("판단 · ")}
assert(notes==["판단 · 팝업을 닫기로 결정","판단 · 오래된 판단"], "\(notes)")
let flat=center.detail.arrangedSubviews.map{v -> String in (v as? NSTextField)?.stringValue ?? ((v as? NSStackView)?.arrangedSubviews.last as? NSStackView).flatMap{($0.arrangedSubviews.first as? NSTextField)?.stringValue} ?? ""}
let i3=flat.firstIndex{$0.hasPrefix("3.")}!, iNote=flat.firstIndex(of:"판단 · 팝업을 닫기로 결정")!, i2=flat.firstIndex{$0.hasPrefix("2.")}!
assert(i3 < iNote && iNote < i2, "note between call 3 and call 2: \(flat)")
let heads=texts.filter{$0.first?.isNumber == true}
assert(heads.first!.hasPrefix("3.") && heads.last!.hasPrefix("1."), "newest first: \(heads)")
var many=open; many.records=(0..<45).map{_ in open.records[0]}
center.showDetail(many)
let manyTexts=center.detail.arrangedSubviews.compactMap{($0 as? NSTextField)?.stringValue}
assert(manyTexts.filter{$0.first?.isNumber == true}.count==ActivityCenter.taskCallLimit && manyTexts.contains{$0.hasPrefix("최근 30회")}, "\(manyTexts.prefix(6))")
center.showDetail(open)
center.search.stringValue="수강";center.applyFilter();assert(center.filtered.count==1)
center.search.stringValue="";center.filter.selectedSegment=1;center.applyFilter();assert(center.filtered.count==1 && center.filtered[0].key==closed.key)
center.filter.selectedSegment=0
// Opening the page again starts from the newest run; a refresh in place does not move it.
let all=center.allRecords, newest=all[0].key, older=all[2].key
center.allRecords=Array(all.dropFirst());center.navigate(center.historyButton);center.applyFilter()
let first=center.selected!;assert(first==all[1].key)
center.allRecords=all;center.applyFilter();assert(center.selected==first, "a refresh keeps the shown run")
center.navigate(center.permissionsButton);center.navigate(center.historyButton);center.applyFilter()
assert(center.selected==newest && center.table.selectedRow==0, "reopening shows the newest run")
// A row the person picked stays until the window closes.
center.table.selectRowIndexes(IndexSet(integer:2),byExtendingSelection:false)
assert(center.selected==older && center.pickedByPerson)
center.navigate(center.permissionsButton);center.navigate(center.historyButton);center.applyFilter()
assert(center.selected==older, "the person's pick stays")
center.windowWillClose(Notification(name:NSWindow.willCloseNotification))
center.navigate(center.historyButton);center.applyFilter()
assert(center.selected==newest, "a new window starts from the newest run")
print("task-groups-pass")
''')
            binary=folder/'check'
            built=subprocess.run(['swiftc','ActivityCenter.swift','main.swift','-o',str(binary)],cwd=folder,capture_output=True,text=True,timeout=120)
            self.assertEqual(0,built.returncode,built.stderr)
            result=subprocess.run([str(binary),str(product)],capture_output=True,text=True,timeout=30)
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertIn('task-groups-pass',result.stdout)

    def test_native_reader_filters_settings_and_private_deletion(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder); product=folder/'Haejo'; logs=product/'Logs'; logs.mkdir(parents=True)
            def write(index, command, end=None, target='com.apple.TextEdit', partial=False):
                rows=[dict(schema=1,event='command_start',command=command,at='2026-10-20T00:00:00.000000+00:00',elapsed_ms=0),
                      dict(schema=1,event='access_start',operation='observe',target=target,elapsed_ms=10)]
                if end is not None:
                    rows += [dict(schema=1,event='access_end',operation='observe',target=target,type='observation',elapsed_ms=20),
                             dict(schema=1,event='command_end',exit_code=end,elapsed_ms=30)]
                text=''.join(json.dumps(r)+'\n' for r in rows)+('{"partial":' if partial else '')
                (logs/('haejo-20261020T000000000000Z-'+str(index)*32+'.jsonl')).write_text(text)
            write(1,'first-run',0);write(2,'run',1);write(3,'observe',partial=True)
            sentinel=logs/'notes.txt';sentinel.write_text('KEEP')
            (logs/('haejo-20261020T000000000000Z-'+'4'*32+'.jsonl')).symlink_to(sentinel)
            source=(ROOT/'setup/ActivityCenter.swift').read_text().replace('private ', '')
            (folder/'ActivityCenter.swift').write_text(source)
            (folder/'main.swift').write_text(r'''
import AppKit
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
let root=URL(fileURLWithPath:CommandLine.arguments[1])
let store=ActivityStore(root:root)
let records=try! store.records()
assert(records.count==3)
assert(records.filter{$0.failed}.count==1)
assert(records.filter{!$0.complete}.count==1)
assert(records.allSatisfy{$0.steps.count==1})
let partial=records.first{!$0.complete}!
assert(!partial.damaged && !partial.steps[0].ended)
let boolEnd=Data("{\"schema\":1,\"event\":\"command_start\",\"command\":\"observe\"}\n{\"schema\":1,\"event\":\"command_end\",\"exit_code\":false}\n".utf8)
assert(!store.parse(boolEnd,url:root,modified:Date()).complete)
func retried(_ exit:Int) -> ActivityRecord {
  let rows = "{\"schema\":1,\"event\":\"command_start\",\"command\":\"activate\"}\n"
    + "{\"schema\":1,\"event\":\"access_start\",\"operation\":\"observe\"}\n"
    + "{\"schema\":1,\"event\":\"access_end\",\"operation\":\"observe\",\"type\":\"error\",\"error\":\"no_window_content\"}\n"
    + "{\"schema\":1,\"event\":\"command_end\",\"exit_code\":\(exit)}\n"
  return store.parse(Data(rows.utf8),url:root,modified:Date())
}
assert(retried(0).steps[0].outcome=="다시 확인")
assert(retried(1).steps[0].outcome=="실패")
let future=Data("{\"schema\":2,\"event\":\"command_end\",\"exit_code\":0}\n".utf8)
assert(store.parse(future,url:root,modified:Date()).damaged)
assert(HaejoPreferences(["retention_days":7.0]).retentionDays==30)
let center=ActivityCenter(store:store,refreshAutomatically:false)
try! center.snapshot(to:root.appendingPathComponent("snapshot"))
assert(center.split.subviews[0].frame.width>=240 && center.split.subviews[0].frame.width<=380)
assert(center.split.subviews[1].frame.width>=300)
let initialListWidth=center.split.subviews[0].frame.width
try! center.snapshot(to:root.appendingPathComponent("compact"),size:NSSize(width:900,height:600))
assert(abs(center.split.subviews[0].frame.width-initialListWidth)<2)
assert(center.split.subviews[1].frame.width>=300)
assert(center.historyButton.bounds.width==176)
assert(center.historyButton.title=="실행 기록" && center.historyButton.image != nil)
assert(center.generalButton.title=="일반" && center.generalButton.image != nil)
let glyph = center.generalButton.iconRect(for: NSSize(width: 20, height: 10))
let tallGlyph = center.vaultButton.iconRect(for: NSSize(width: 10, height: 20))
assert(abs(glyph.width - 18) < 0.1 && abs(glyph.height - 9) < 0.1)
assert(abs(tallGlyph.width - 9) < 0.1 && abs(tallGlyph.height - 18) < 0.1)
assert(abs(glyph.midX - tallGlyph.midX) < 0.1)
assert(abs(glyph.midY - center.generalButton.bounds.midY) < 0.1)
assert(abs(tallGlyph.midY - center.vaultButton.bounds.midY) < 0.1)

func luminance(_ color: NSColor) -> CGFloat {
    let rgb = color.usingColorSpace(.sRGB)!
    func linear(_ x: CGFloat) -> CGFloat { x <= 0.04045 ? x / 12.92 : pow((x + 0.055) / 1.055, 2.4) }
    return 0.2126 * linear(rgb.redComponent) + 0.7152 * linear(rgb.greenComponent) + 0.0722 * linear(rgb.blueComponent)
}
let cell = (0..<records.count).compactMap { center.tableView(center.table, viewFor: nil, row: $0) as? ActivityRowCell }.first { $0.mark.stringValue == "실패" }!
cell.backgroundStyle = .emphasized
assert(cell.mark.textColor == .alternateSelectedControlTextColor)
cell.backgroundStyle = .normal
assert(cell.mark.textColor == .systemRed)
let previousAppearance = NSApp.appearance
for (name, appearance) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
    NSApp.appearance = NSAppearance(named: appearance)
    for size in [NSSize(width: 900, height: 600), NSSize(width: 1060, height: 700)] {
        let output = root.appendingPathComponent("sidebar-\(Int(size.width))-\(name)")
        try! center.snapshot(to: output, settingsPage: true, size: size)
        let view = center.window!.contentView!
        assert(center.generalButton.state == .on)
        let button = center.generalButton.convert(center.generalButton.bounds, to: view)
        let image = NSBitmapImageRep(data: try! Data(contentsOf: output.appendingPathComponent("app.png")))!
        let scale = CGFloat(image.pixelsWide) / size.width
        let title = CGRect(x: (button.minX + 36) * scale, y: (view.bounds.maxY - button.midY - 10) * scale,
                           width: 48 * scale, height: 20 * scale).integral
        let sample = NSBitmapImageRep(cgImage: image.cgImage!.cropping(to: title)!)
        let background = luminance(sample.colorAt(x: sample.pixelsWide - 2, y: sample.pixelsHigh / 2)!)
        var readablePixels = 0
        for y in 0..<sample.pixelsHigh {
            for x in 0..<sample.pixelsWide {
                let foreground = luminance(sample.colorAt(x: x, y: y)!)
                if (max(foreground, background) + 0.05) / (min(foreground, background) + 0.05) >= 4.5 {
                    readablePixels += 1
                }
            }
        }
        assert(readablePixels >= 6, "Selected sidebar label has insufficient contrast in \(name) at \(size)")
    }
}
NSApp.appearance = previousAppearance
center.historyButton.performClick(nil)

center.filter.selectedSegment=1;center.applyFilter();assert(center.filtered.count==1)
center.search.stringValue="no-match";center.applyFilter();assert(center.filtered.isEmpty)
center.window!.contentView!.layoutSubtreeIfNeeded()
assert(center.detail.arrangedSubviews.allSatisfy{abs($0.alignmentRect(forFrame:$0.frame).width-(center.detail.frame.width-48))<2})
center.search.stringValue="";center.filter.selectedSegment=2;center.applyFilter();assert(center.filtered.count==1)
center.generalButton.performClick(nil)
assert(center.retention.accessibilityLabel() == "기록 보관 기간")
assert(center.helperIdle.accessibilityLabel() == "빠른 실행 종료 대기 시간")
assert(center.generalButton.state == .on && center.permissionsButton.state == .off && center.vaultButton.state == .off)
let generalCards = center.settings.arrangedSubviews.compactMap { $0 as? ActivityCard }
let recordsCard = generalCards.first!
assert((recordsCard.arrangedSubviews.first as? NSTextField)?.stringValue == "기록 및 보관")
assert(center.logToggle.isDescendant(of:recordsCard) && center.retention.isDescendant(of:recordsCard))
assert(recordsCard.arrangedSubviews.contains { ($0 as? NSButton)?.accessibilityIdentifier() == "haejo.settings.delete-records" })
assert((generalCards.last?.arrangedSubviews.first as? NSTextField)?.stringValue == "Haejo 제거")

assert(center.warmToggle.state == .off && !center.helperIdle.isEnabled)
center.warmToggle.performClick(nil)
assert(center.helperIdle.isEnabled)
center.helperIdle.selectItem(at:9);center.saveSettings()
assert(try! store.preferences().keepHelperWarm)
assert(try! store.preferences().helperIdleMinutes==10)
assert(HaejoPreferences(["helper_idle_minutes":1.5]).helperIdleMinutes==2)
assert(HaejoPreferences(["keep_helper_warm":1]).keepHelperWarm==false)
try! center.snapshot(to:root.appendingPathComponent("settings"),settingsPage:true,size:NSSize(width:900,height:600))
let generalPane = center.generalPane
assert(generalPane.subviews.contains { ($0 as? NSTextField)?.stringValue == "일반" })
let generalBody = center.saveStatus.superview!
let generalScroll = generalBody.subviews.compactMap { $0 as? NSScrollView }.first!
assert(generalScroll.scrollerStyle == .legacy && !generalScroll.autohidesScrollers)
assert(center.saveStatus.superview === generalBody)
let feedbackFrame = center.saveStatus.convert(center.saveStatus.bounds, to: generalPane)
assert(feedbackFrame.minY >= 0 && feedbackFrame.maxY <= generalPane.bounds.maxY)
let initialOffset = generalScroll.contentView.bounds.minY
assert(!center.moreSettings.isHidden)
center.moreSettings.performClick(nil)
assert(generalScroll.contentView.bounds.minY > initialOffset)
generalScroll.documentView!.scroll(NSPoint(x: 0, y: generalScroll.documentView!.bounds.height))
assert(center.saveStatus.convert(center.saveStatus.bounds, to: generalPane) == feedbackFrame)
assert(center.moreSettings.isHidden)
center.logToggle.performClick(nil)
center.bannerToggle.performClick(nil)
center.retention.selectItem(at:0);center.saveSettings()
let settings=try! store.preferences()
assert(!settings.loggingEnabled && !settings.showControlBanner && settings.retentionDays==7)
assert(HaejoPreferences(["show_control_banner":0]).showControlBanner)
assert(!HaejoPreferences(["show_control_banner":false]).showControlBanner)
let permissions=try! FileManager.default.attributesOfItem(atPath:store.preferencesURL.path)
assert((permissions[.posixPermissions] as! NSNumber).intValue==0o600)
center.deleteStoredRecords()
assert(!center.deleteRecordsButton.isEnabled && !center.recordStatus.isHidden)
assert(center.recordStatus.stringValue.contains("삭제하는 중"))
center.deleteStoredRecords()
let deleteDeadline = Date().addingTimeInterval(3)
while (!center.deleteRecordsButton.isEnabled || center.loading) && Date() < deleteDeadline {
    RunLoop.current.run(until: Date().addingTimeInterval(0.01))
}
assert(center.deleteRecordsButton.isEnabled && center.recordStatus.stringValue == "저장된 기록을 삭제했어요.")
assert(center.allRecords.isEmpty)
assert(try! store.records().isEmpty)
assert(FileManager.default.fileExists(atPath:store.logs.appendingPathComponent("notes.txt").path))
assert(FileManager.default.fileExists(atPath:store.logs.appendingPathComponent("haejo-20261020T000000000000Z-44444444444444444444444444444444.jsonl").path))
print("activity-and-settings-pass")
''')
            binary=folder/'check'
            built=subprocess.run(['swiftc','ActivityCenter.swift','main.swift','-o',str(binary)],cwd=folder,capture_output=True,text=True,timeout=90)
            self.assertEqual(0,built.returncode,built.stderr)
            result=subprocess.run([str(binary),str(product)],capture_output=True,text=True,timeout=30)
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertIn('activity-and-settings-pass',result.stdout)
            prefs=load_preferences(product)
            self.assertFalse(prefs['show_control_banner'])
            self.assertTrue(prefs['keep_helper_warm'])
            self.assertEqual(10,prefs['helper_idle_minutes'])
            self.assertEqual((False,7),(prefs['logging_enabled'],prefs['retention_days']))
            self.assertNotIn('present_first_result',prefs)
            log=AccessLog('observe',root=logs);log.finish(0);log.close()
            self.assertIsNone(log.path)
            self.assertTrue((product/'snapshot/app.png').is_file())
