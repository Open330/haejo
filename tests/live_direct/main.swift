import Foundation

try await testDirectRecovery()
try testTreeDiagnostics()
try await testTreeApproval()
testDirectSession()
testDirectFocusAndReadback()
testCorrectionAndDelayedRollback()
testDirectClickOutcomes()
await testApprovalOrder()
for text in ["전송 버튼 누르지 마", "전송하지마 버튼 눌러", "안눌러 버튼 눌러",
             "보내지 말고 저장 버튼 눌러", "전송 버튼 눌러 줘?", "전송 버튼 눌러 그리고 멈춰",
             "그만 눌러 버튼 눌러", "멈추지 마", "do not click “Send”", "click “Pay” then stop",
             "메모에 “hello” 쓰지마", "메모에 “hello” 입력해 줘 말고", "암호에 “hello” 써 줘",
             "type “x” into “PIN”", "메모에 “a\nb” 써", "메모에 “a\u{202e}b” 써"] {
    precondition(DirectCommand.parse(text) == nil, text)
}
for text in ["멈춰!", "중단", "그만", "Stop."] {
    precondition(DirectCommand.parse(text) == .stop)
}
precondition(DirectCommand.parse("다음 버튼 눌러 줘") == .press("다음"))
precondition(DirectCommand.parse("메모 칸에 “  오늘 5시 🐈 ” 써 줘") == .fill("메모", "  오늘 5시 🐈 "))
precondition(DirectCommand.parse("type \"stop\" into \"Note\"") == .fill("Note", "stop"))
for label in ["전송", "결제", "삭제", "Next"] {
    var s = DirectSession<String>()
    let action = DirectCommand.parse("click “\(label)”")!
    let id = s.begin(action)!
    precondition(s.approve(label, id: id, now: 0) == nil)
    precondition(s.stage(label, id: id, now: 1))
    precondition(!s.stage("other", id: id, now: 2))
    precondition(s.approve(label, id: id, now: 2) == .press(label))
    precondition(s.approve(label, id: id, now: 3) == nil)
}
for label in ["PIN번호", "OTP번호", "CVC번호", "CVV코드", "계정 PW", "ＰＩＮ번호"] {
    precondition(DirectCommand.parse("\(label)에 “123” 써 줘") == nil)
}
for label in ["전송하기", "결제", "송금", "삭제", "Send", "Pay now", "DELETE"] {
    precondition(DirectCommand.requiresDocument(label))
}
precondition(DirectCommand.parse("click “ ”") == nil)
for stop in ["잠깐 멈춰", "중단해 주세요", "그만해요", "스톱", "정지해 줘"] {
    precondition(DirectCommand.parse(stop) == .stop)
}
for negation in ["누르지 않게 전송 버튼 눌러", "중지해 결제 버튼 눌러", "누르기 금지 버튼 눌러"] {
    precondition(DirectCommand.parse(negation) == nil)
}
for label in ["2FA code", "Recovery Code", "복구 코드", "인증번호"] {
    precondition(DirectCommand.parse("type “123” into “\(label)”") == nil)
}
func context(_ recipient: String, _ amount: String) -> DirectContext {
    var scan = DirectContext.Scan()
    scan.add("AXTextField", recipient)
    scan.add("AXPopUpButton", amount)
    return scan.finish()
}
let original = context("A", "10")
precondition(context("A", "10").verified(against: original, document: nil, elapsed: 0.01))
precondition(!context("B", "10").verified(against: original, document: nil, elapsed: 0.01))
precondition(!original.verified(against: original, document: nil, elapsed: 0.5))
let empty = DirectContext.Scan().finish()
precondition(!empty.verified(against: empty, document: nil, elapsed: 0))
for command in [DirectCommand.press("Send"), .fill("Note", "message")] {
    var session = DirectSession<DirectContext>()
    let id = session.begin(command)!
    precondition(session.stage(original, id: id, now: 0))
    precondition(session.approve(context("A", "20"), id: id, now: 1) == nil)
    precondition(session.approve(original, id: id, now: 2) == nil)
}
var oldRecipient = DirectContext.Scan(), newRecipient = DirectContext.Scan()
oldRecipient.add("AXButton", "A")
newRecipient.add("AXButton", "B")
precondition(!oldRecipient.finish().verified(against: newRecipient.finish(), document: "file", elapsed: 0))
var delivered = DirectSession<String>()
let dispatchedID = delivered.begin(.press("Next"))!
precondition(delivered.stage("Next", id: dispatchedID, now: 0))
precondition(delivered.approve("Next", id: dispatchedID, now: 1) == .press("Next"))
delivered.stop() // dictation preparation and partial stop
precondition(delivered.releasedForExecution)
for phrase in ["중단", "멈춰", "stop"] {
    precondition(delivered.begin(DirectCommand.parse(phrase)!) == nil)
    precondition(delivered.releasedForExecution)
}
precondition(delivered.begin(.fill("Note", "서울")) != nil)
precondition(!delivered.releasedForExecution)
print("Direct command and approval tests passed")
