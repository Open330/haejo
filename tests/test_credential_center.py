"""Native credential UI uses metadata previews and stdin-only local secrets."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(sys.platform=='darwin','AppKit required')
class CredentialCenterTests(unittest.TestCase):
    def test_native_management_actions_and_tab_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);(directory/'ActivityCenter.swift').write_text((ROOT/'setup/ActivityCenter.swift').read_text().replace('private ',''))
            (directory/'main.swift').write_text(r'''
import AppKit
import QuartzCore
let app=NSApplication.shared;app.setActivationPolicy(.prohibited)
final class Recorder {
 let lock=NSLock();var calls:[[String]]=[]
 var vaults: [String: [String: Any]] = ["aaa-local":["kind":"keychain"]]
 var scopes: [String: [String: Any]] = [
  "aaa-login":["target":"com.apple.Safari","origin":"https://example.test","level":"login"]
 ]
 var failList = false
 func run(_ args:[String],_ data:Data?) throws -> [String:Any] {
  lock.lock()
  defer { lock.unlock() }
  calls.append(args)
  assert(!args.joined().contains("owned-ui-secret"))
  switch args.first {
  case "put":
   assert(data==Data("owned-ui-secret\n".utf8))
   return ["status":"credential_stored"]
  case "inspect":
   if args[1].hasSuffix("/invalid.json") { return ["error":"credential_plan_invalid"] }
   if args[1].hasSuffix("/no-digest.json") { return ["target":"com.apple.Safari"] }
   return ["target":"com.apple.Safari","origin":"https://example.test","level":"login","stages":2,"account_check":true,"review_digest":"owned-review-digest"]
  case "vault":
   let name = args[1]
   vaults[name] = args[2] == "--keychain" ? ["kind":"keychain"] : ["kind":"bitwarden","server":args[3]]
   return ["status":"vault_registered","vault":name]
  case "grant":
   let name = args[1]
   scopes[name] = ["target":"com.apple.Safari","origin":"https://example.test","level":args.contains("--fill-only") ? "fill" : "login"]
   return ["status":"credential_delegated","grant":name]
  case "revoke":
   scopes.removeValue(forKey:args[1])
   return ["status":"credential_grant_revoked"]
  case "list":
   if failList {
    failList = false
    return ["ok":false,"error":"credential_configuration_invalid"]
   }
   return ["grants":scopes.keys.sorted(),"scopes":scopes,"vaults":vaults]
  default:
   preconditionFailure("Unexpected credential operation")
  }
 }
}
let recorder=Recorder();let center=CredentialCenter(runner:recorder.run)
func settle() {
 let deadline=Date().addingTimeInterval(3)
 while center.busy && Date()<deadline {RunLoop.current.run(until:Date().addingTimeInterval(0.01))}
 assert(!center.busy)
}
assert(!center.saveSecretButton.isEnabled && center.grantControls.isHidden)
assert(center.secretHint.stringValue.contains("항목 이름과 비밀값"))
assert(center.reviewedPlanFields.isHidden && center.preview.isHidden)
recorder.failList = true
center.loadLists();settle()
assert(center.grantDetails.stringValue.contains("읽지 못했습니다"))
center.status.stringValue = ""
center.loadLists();settle()
assert(center.grants.titleOfSelectedItem=="aaa-login" && !center.grantControls.isHidden)
assert(center.status.stringValue.isEmpty, "Automatic load announced a refresh")
center.reload();settle()
assert(center.status.stringValue=="목록을 새로고침했습니다.")
center.providerName.stringValue="work"
center.provider.selectItem(at:1);center.providerChanged()
center.server.stringValue="https://vault.example.test"
center.registerProvider();settle()
assert(center.providers.titleOfSelectedItem=="work" && center.status.stringValue=="‘work’ 연결을 등록했습니다.")
center.server.stringValue="https://new.example.test"
center.registerProvider();settle()
assert(center.providers.titleOfSelectedItem=="work" && center.server.stringValue=="https://new.example.test")
assert(center.status.stringValue=="‘work’ 연결을 수정했습니다.")
center.server.stringValue="unsaved draft"
center.reload();settle()
assert(center.providers.titleOfSelectedItem=="work" && center.server.stringValue=="unsaved draft")
center.providers.selectItem(at:0);center.selectProvider()
assert(center.providerName.stringValue.isEmpty && center.server.stringValue.isEmpty && !center.server.isEnabled)

recorder.failList = true
center.providerName.stringValue="later"
center.registerProvider();settle()
assert(center.providers.item(withTitle:"work") != nil && center.providers.item(withTitle:"later") == nil)
assert(center.status.stringValue.contains("‘later’ 연결을 등록했습니다.") && center.status.stringValue.contains("목록을 갱신하지 못했습니다"))
center.reload();settle()
assert(center.providers.item(withTitle:"later") != nil)

center.itemName.stringValue="  "
center.secret.stringValue="owned-ui-secret"
center.controlTextDidChange(Notification(name:NSControl.textDidChangeNotification))
assert(!center.saveSecretButton.isEnabled)
center.itemName.stringValue="owned-item"
center.controlTextDidChange(Notification(name:NSControl.textDidChangeNotification))
assert(center.saveSecretButton.isEnabled)
center.storeSecret();assert(center.secret.stringValue.isEmpty && !center.saveSecretButton.isEnabled);settle()
assert(!center.saveSecretButton.isEnabled, "Completing the save reenabled an empty form")
center.review(URL(fileURLWithPath:"/invalid.json"));settle()
assert(center.reviewedPlanFields.isHidden && !center.preview.isHidden)
assert(!center.savePlan.isEnabled && !center.preview.stringValue.contains("검토하는 중"))
center.review(URL(fileURLWithPath:"/no-digest.json"));settle()
assert(center.reviewedPlanFields.isHidden && !center.savePlan.isEnabled)
center.review(URL(fileURLWithPath:"/owned-fixture.json"));settle()
assert(center.savePlan.isEnabled && !center.reviewedPlanFields.isHidden && !center.preview.isHidden)
center.grantName.stringValue=""
center.controlTextDidChange(Notification(name:NSControl.textDidChangeNotification))
assert(!center.savePlan.isEnabled)
center.grantName.stringValue="owned-login";center.level.selectItem(at:1);center.registerGrant();settle()
assert(center.reviewedPlanFields.isHidden && center.preview.isHidden)
assert(recorder.calls.contains{ $0.contains("--review-digest") && $0.contains("owned-review-digest") && $0.contains("--fill-only") })
assert(center.grants.titleOfSelectedItem=="owned-login" && center.grantDetails.stringValue.contains("fill"))
assert(center.status.stringValue=="‘owned-login’ 위임을 저장했습니다." && !center.savePlan.isEnabled)
center.reload();settle();assert(center.grants.titleOfSelectedItem=="owned-login")
center.revoke();settle()
assert(recorder.calls.contains(["revoke","owned-login"]) && center.grants.item(withTitle:"owned-login")==nil)
assert(center.grants.titleOfSelectedItem=="aaa-login" && center.status.stringValue=="‘owned-login’ 위임을 취소했습니다.")
center.revoke();settle()
assert(center.grants.numberOfItems==0 && !center.revokeButton.isEnabled && center.grantControls.isHidden)
assert(center.grantDetails.stringValue.contains("위임 파일을 가져와"))
let workspace=ActivityCenter(refreshAutomatically:false)
workspace.credentialCenter=center
workspace.pin(center.view, into:workspace.settingsBody(in:workspace.vaultPane,title:"Vault·로그인 위임"),inset:0)
workspace.vaultButton.performClick(nil)
workspace.window!.setContentSize(NSSize(width:900,height:600))
let rootView=workspace.window!.contentView!
rootView.layoutSubtreeIfNeeded()
let content=center.view
content.layoutSubtreeIfNeeded()
assert(content.window === workspace.window)
let scroll=center.scroll
let document=center.document
assert(workspace.vaultButton.state == .on && !workspace.vaultPane.isHidden)
assert(center.bitwardenRows.allSatisfy { $0.isHidden })
center.provider.selectItem(at:1);center.providerChanged()
assert(center.bitwardenRows.allSatisfy { !$0.isHidden })
center.executable.stringValue="/Users/fixture/Library/Application Support/Example Enterprise/Approved Command Line Tools/Bitwarden CLI/versions/2026.11.0/darwin-arm64/bin/bw"
center.sessionFile.stringValue="/Users/fixture/Library/Application Support/Example Enterprise/Delegated Login/Managed Browser Profiles/Finance Operations/bitwarden-session.txt"
rootView.layoutSubtreeIfNeeded()
scroll.tile()
assert(rootView.bounds.size == NSSize(width:900,height:600))
let clip = scroll.contentView
let providerFrame = center.provider.convert(center.provider.bounds, to:clip)
let serverFrame = center.server.convert(center.server.bounds, to:clip)
assert(abs(providerFrame.width - 350) < 1 && abs(serverFrame.width - 350) < 1)
assert(abs(serverFrame.maxX - providerFrame.maxX) < 1)
for (field, label) in [(center.executable, "실행 파일"), (center.sessionFile, "세션 파일")] {
 let pathControls = field.superview as! NSStackView
 let chooser = pathControls.arrangedSubviews.last as! NSButton
 let rowFrame = pathControls.convert(pathControls.bounds, to:clip)
 let fieldFrame = field.convert(field.bounds, to:clip)
 let chooserFrame = chooser.convert(chooser.bounds, to:clip)
 assert(abs(rowFrame.width - 350) < 1 && abs(rowFrame.maxX - providerFrame.maxX) < 1,
        "\(label) controls lost their width or alignment: \(rowFrame)")
 assert(fieldFrame.width > 0 && fieldFrame.maxX <= chooserFrame.minX,
        "\(label) path field collapsed or overlaps its chooser")
 assert(chooser.isEnabled && !chooser.isHiddenOrHasHiddenAncestor && chooser.accessibilityLabel() == "\(label) 선택")
 assert(chooserFrame.width >= chooser.intrinsicContentSize.width - 1 && chooserFrame.height > 0
        && clip.bounds.insetBy(dx:-1,dy:-1).contains(chooserFrame),
        "\(label) chooser is clipped: \(chooserFrame) in \(clip.bounds)")
}
center.provider.selectItem(at:0);center.providerChanged()
rootView.layoutSubtreeIfNeeded()
let output=URL(fileURLWithPath:CommandLine.arguments[1]);try! FileManager.default.createDirectory(at:output,withIntermediateDirectories:true)
let sections=document.arrangedSubviews.compactMap { $0 as? ActivityCard }
assert(sections.count == 3 && sections.allSatisfy { $0.superview === document })
func check(_ view:NSView) {
 if view.isHidden {return}
 if view is NSControl {
  let r=view.convert(view.bounds,to:content)
  let frame=view.convert(view.bounds,to:document)
  assert(r.minX>=0 && r.maxX<=content.bounds.width+1 && frame.minY>=0 && frame.maxY<=document.bounds.height+1,"control outside scrollable content: \(r)")
 }
 for v in view.subviews {check(v)}
}
check(document)
assert(document.bounds.height > scroll.contentSize.height, "Expected to scroll through Vault sections")
func redraw(_ view:NSView) {view.needsDisplay=true;view.displayIfNeeded();for v in view.subviews {redraw(v)}}
let jumps=center.toolbar.arrangedSubviews.compactMap { $0 as? NSButton }
assert(jumps.map(\.title) == ["연결", "로그인 위임", "로컬 인증 정보", "목록 새로고침"])
assert(jumps.allSatisfy { $0.bezelStyle == .rounded })
let window = workspace.window!
let localJump = jumps[2]
func tabEvent(backwards: Bool = false) -> NSEvent {
    let value = backwards ? "\u{19}" : "\t"
    return NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: backwards ? .shift : [],
        timestamp: 0, windowNumber: window.windowNumber, context: nil,
        characters: value, charactersIgnoringModifiers: value, isARepeat: false, keyCode: 48)!
}
assert(window.makeFirstResponder(center.providerName))
(center.providerName.currentEditor() as! NSTextView).keyDown(with: tabEvent())
assert(window.firstResponder === center.provider)
center.provider.keyDown(with: tabEvent(backwards: true))
assert(window.firstResponder === center.providerName.currentEditor())
center.provider.selectItem(at: 1); center.providerChanged()
(center.providerName.currentEditor() as! NSTextView).keyDown(with: tabEvent())
center.provider.keyDown(with: tabEvent())
assert(window.firstResponder === center.server.currentEditor())
(center.server.currentEditor() as! NSTextView).keyDown(with: tabEvent(backwards: true))
assert(window.firstResponder === center.provider)
center.provider.selectItem(at: 0); center.providerChanged()
center.provider.keyDown(with: tabEvent())
assert((window.firstResponder as? NSButton)?.title == "연결 등록·수정")
assert(window.makeFirstResponder(localJump) && window.firstResponder === localJump,
       "The local credential jump cannot take AppKit focus")
assert(window.makeFirstResponder(center.itemName))
let nameEditor = center.itemName.currentEditor() as! NSTextView
nameEditor.doCommand(by: #selector(NSStandardKeyBindingResponding.insertTab(_:)))
assert(center.secret.currentEditor() != nil && window.firstResponder === center.secret.currentEditor(),
       "Tab did not focus the secure Vault field")
let secretEditor = center.secret.currentEditor() as! NSTextView
secretEditor.doCommand(by: #selector(NSStandardKeyBindingResponding.insertBacktab(_:)))
assert(center.itemName.currentEditor() != nil && window.firstResponder === center.itemName.currentEditor(),
       "Shift-Tab did not return to the Keychain name")
assert(window.makeFirstResponder(nil))
for (i,section) in sections.enumerated() {
 jumps[i].performClick(nil)
 assert(section.isJumpDestination && sections.filter(\.isJumpDestination).count == 1)
 let rect=section.convert(section.bounds,to:document)
 let visible=scroll.contentView.bounds
 assert(visible.intersects(rect) && abs(visible.minY - rect.minY) <= 1 && visible.maxY > rect.minY+30,
        "Jump did not reveal the section heading")
 redraw(rootView)
 CATransaction.flush();RunLoop.current.run(until:Date().addingTimeInterval(0.05));redraw(rootView)
 let image=rootView.bitmapImageRepForCachingDisplay(in:rootView.bounds)!
 rootView.cacheDisplay(in:rootView.bounds,to:image)
 try! image.representation(using:.png,properties:[:])!.write(to:output.appendingPathComponent("vault-section-\(i).png"))
}
let permissions=NSView()
workspace.installPermissionsView(permissions)
center.secret.stringValue="owned-unsaved-secret"
workspace.permissionsButton.performClick(nil)
assert(workspace.isShowingPermissions && center.secret.stringValue.isEmpty && permissions.window === workspace.window)
assert(sections.allSatisfy { !$0.isJumpDestination })
workspace.vaultButton.performClick(nil)
assert(workspace.window!.makeFirstResponder(center.secret))
let activeEditor = center.secret.currentEditor()!
activeEditor.string="owned-unsaved-secret"
center.controlTextDidChange(Notification(name:NSControl.textDidChangeNotification))
assert(center.saveSecretButton.isEnabled, "Save did not follow the active field editor")
workspace.historyButton.performClick(nil)
assert(center.secret.currentEditor() == nil && center.secret.stringValue.isEmpty && activeEditor.string.isEmpty && !center.saveSecretButton.isEnabled)
workspace.vaultButton.performClick(nil)
center.secret.stringValue="owned-unsaved-secret"
workspace.window!.performClose(nil)
assert(center.secret.stringValue.isEmpty)
print("native credential management, stdin-only secret, immutable review and sidebar layout passed")
''')
            binary=directory/'fixture'
            result=subprocess.run(['swiftc','ActivityCenter.swift','main.swift','-o',str(binary)],cwd=directory,capture_output=True,text=True,timeout=90)
            self.assertEqual(0,result.returncode,result.stderr)
            artifacts=Path(os.environ.get('HAEJO_CREDENTIAL_UI_ARTIFACTS',str(directory/'render'))).absolute()
            result=subprocess.run([str(binary),str(artifacts)],capture_output=True,text=True,timeout=30)
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual(3,len(list(artifacts.glob('vault-section-*.png'))))
