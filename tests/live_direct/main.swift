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
// Shorthand and spoken corrections exist only in the opt-in candidate.
for (text, label) in [
    ("아니 Next 눌러", "Next"), ("아니, Next 눌러", "Next"), ("아니,Next 눌러", "Next"), ("아니. Next 눌러.", "Next"),
    ("아니，Next 눌러", "Next"), ("  아니,  Next   눌러 ", "Next"), ("Next 눌러", "Next"), ("Next 눌러!", "Next"),
    ("Next 눌러 줘", "Next"), ("Next 좀 눌러주세요", "Next"), ("Next 클릭해 줘", "Next"), ("Next를 눌러", "Next"),
    ("다음 눌러줘", "다음"), ("아니 저장을 눌러", "저장"), ("메모를 눌러", "메모"), ("바다마을 눌러", "바다마을"),
] {
    precondition(DirectCommand.request(text, enabled: true) == .press(label), text)
    precondition(DirectCommand.request(text, enabled: false) == nil, text)
    precondition(DirectCommand.request(text.decomposedStringWithCanonicalMapping, enabled: true) == .press(label), text)
}
precondition(DirectCommand.request("아니 다음 버튼 눌러", enabled: true) == .press("다음"))
precondition(DirectCommand.request("아니 “Next” 눌러", enabled: true) == .press("Next"))
precondition(DirectCommand.request("아니 메모에 “서울” 써 줘", enabled: true) == .fill("메모", "서울"))
for stop in ["멈춰", "아니 멈춰", "아니, 그만해", "아니. 중단해 줘"] {
    precondition(DirectCommand.request(stop, enabled: true) == .stop, stop)
}
for text in [
    // Negation
    "Next 누르지 마", "Next 안 눌러", "안 눌러", "못 눌러", "안눌러", "아니 안 눌러", "아니 Next 누르지 마", "절대 눌러", "하지마 눌러", "아니 눌러", "아니야 눌러",
    // Stops and compounds
    "멈춰 눌러", "아니 그만 눌러", "Next 눌러 그리고 멈춰", "Next 눌러 저장 눌러", "Next 누르고 저장 눌러", "저장하고 눌러", "Top 말고 Next 눌러", "Top 아니 Next 눌러",
    "Top 눌러 아니 Next 눌러", "아니 아니 Next 눌러", "아니면 Next 눌러", "Next, 저장 눌러", "Next/저장 눌러", "Next 눌러줘 말고", "Next 눌러\n저장 눌러",
    // Vague
    "눌러", "좀 눌러", "이거 눌러", "그걸 눌러", "다시 눌러", "꾹 눌러", "네 눌러", "한번 눌러", "두번째 눌러", "오른쪽 눌러", "천천히 눌러", "버튼 눌러", "확인 눌러", "OK 눌러", "Next 눌러?", "꾹눌러", "큰 Next 눌러",
    // Risky or sensitive
    "전송 눌러", "아니 전송 눌러", "아니, 결제를 눌러", "삭제 눌러 줘", "Send 눌러", "ＳＥＮＤ 눌러", "탈퇴 눌러", "초기화 눌러", "구독취소 눌러", "Reset 눌러", "비밀번호 눌러", "PIN 눌러",
    // Reported speech
    "“Next 눌러”", "아니 “Next 눌러”", "“Next 눌러”라고 말했어", "‘Next 눌러’", "'Next 눌러'", "「Next 눌러」", "Next 눌러라고 했어", "친구가 Next 눌러", "“아니 Next 눌러” 읽어 줘",
] {
    precondition(DirectCommand.request(text, enabled: true) == nil, text)
}
// Risky labels keep the explicit grammar, on or off. Approval still follows.
for enabled in [true, false] {
    for (text, label) in [("전송 버튼 눌러", "전송"), ("“삭제” 눌러 줘", "삭제"), ("click “Send”", "Send"), ("확인 버튼 눌러", "확인")] {
        precondition(DirectCommand.request(text, enabled: enabled) == .press(label), text)
    }
}
// One click, then a check for literal text: exact grammar, opt-in only.
for (text, label, expected) in [
    ("Next 눌러서 2페이지 확인해", "Next", "2페이지"), ("다음 눌러서 12페이지 확인해", "다음", "12페이지"),
    ("“Next” 눌러서 “2페이지” 확인해", "Next", "2페이지"), ("\"Next\" 눌러서 \"2페이지\" 확인해.", "Next", "2페이지"),
    ("“ Next ”  눌러서  “ Page 2 of 5 ” 확인해", "Next", "Page 2 of 5"), ("“메뉴” 눌러서 “안내: 3.5%” 확인해", "메뉴", "안내: 3.5%"),
] {
    for prefix in ["", "아니 ", "아니, ", "아니,", "아니. "] {
        precondition(DirectCommand.request(prefix + text, enabled: true) == .pressAndCheck(label, expected), prefix + text)
        precondition(DirectCommand.request(prefix + text, enabled: false) == nil, prefix + text)
    }
    precondition(DirectCommand.request(text.decomposedStringWithCanonicalMapping, enabled: true) == .pressAndCheck(label, expected), text)
    precondition(DirectCommand.parse(text) == nil, text)
}
for text in [
    // Not the exact grammar
    "Next 눌러서 0페이지 확인해", "Next 눌러서 0001페이지 확인해", "Next 눌러서 2페이지 확인하지 마", "전송 눌러서 2페이지 확인해",
    "안 눌러서 2페이지 확인해", "이거 눌러서 2페이지 확인해", "Next 눌러서 2페이지 확인해 그리고 멈춰", "Next 눌러서 완료 확인해",
    "“Next” 눌러서 2페이지 확인해", "Next 눌러서 “2페이지” 확인해", "‘Next’ 눌러서 ‘2페이지’ 확인해", "“Next” 눌러서 “2페이지 확인해",
    "“Next” 버튼 눌러서 “2페이지” 확인해", "“Next” 누르면 “2페이지” 확인해", "“Next” 눌러서 “2페이지” 확인해?", "“2페이지” 확인해", "“” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “ ” 확인해", "“Next” 눌러서 “…” 확인해",
    // Negation, repeats, compounds, reported speech
    "“Next” 안 눌러서 “2페이지” 확인해", "“Next” 눌러서 “2페이지” 확인하지 마", "“Next” 눌러서 “2페이지” 확인해 말고", "“Next” 두 번 눌러서 “2페이지” 확인해", "“Next” 계속 눌러서 “2페이지” 확인해",
    "“Next” 눌러서 “2페이지” 확인해 그리고 멈춰", "“Next” 눌러서 “2페이지” 확인해서 “Top” 눌러", "“Next” 눌러서 “2페이지” 확인해 “Top” 눌러서 “1페이지” 확인해", "“Next” “Top” 눌러서 “2페이지” 확인해",
    "아니 아니 “Next” 눌러서 “2페이지” 확인해", "아니면 “Next” 눌러서 “2페이지” 확인해", "“Top” 말고 “Next” 눌러서 “2페이지” 확인해", "친구가 “Next” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “2페이지” 확인해라고 했어", "“Next” 눌러서\n“2페이지” 확인해",
    "“누르지 마” 눌러서 “2페이지” 확인해", "“멈춰” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “멈춰” 확인해", "“Next” 눌러서 “오류 없음” 확인해", "“Next” 눌러서 “not found” 확인해", "“Next” 눌러서 “Top 눌러” 확인해",
    // Already true before the click
    "“Next” 눌러서 “next” 확인해", "“2페이지 보기” 눌러서 “2페이지” 확인해",
    // Consequential, consenting or sensitive
    "“전송” 눌러서 “2페이지” 확인해", "“Pay now” 눌러서 “2페이지” 확인해", "“ＳＥＮＤ” 눌러서 “2페이지” 확인해", "“Log out” 눌러서 “2페이지” 확인해", "“초 기 화” 눌러서 “2페이지” 확인해", "“구독 취소” 눌러서 “2페이지” 확인해",
    "“모두 동의” 눌러서 “2페이지” 확인해", "“OK” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “결제 완료” 확인해", "“비밀번호” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “PIN 1234” 확인해", "“Next” 눌러서 “인증번호” 확인해",
    // Hidden characters
    "“Ne\u{200d}xt” 눌러서 “2페이지” 확인해", "“Next” 눌러서 “2\u{200b}페이지” 확인해", "“Next” 눌러서 “2\u{202e}페이지” 확인해", "“Next” 눌러서 “\u{3164}2페이지” 확인해", "“Next” 눌러서 “2\u{a0}페이지” 확인해", "“Next” 눌러서 “2페이지\u{2800}” 확인해",
] {
    for prefix in ["", "아니, "] { precondition(DirectCommand.request(prefix + text, enabled: true) == nil, prefix + text) }
}
print("Direct command and approval tests passed")

for field in ["Note", "note", "NOTICE", "notice", "nothing"] {
    for suffix in ["에", " 칸에", " 입력란에"] {
        let text = field + suffix + " “서울 5시” 써"
        precondition(DirectCommand.request(text, enabled: false) == nil)
        precondition(DirectCommand.request(text, enabled: true) == .fill(field, "서울 5시"))
    }
}
for text in ["not에 “x” 써", "NOT Note에 “x” 써", "n o t에 “x” 써", "notNext에 “x” 써",
             "do not Note에 “x” 써", "do not type “x” into “Note”", "Note에 “x” 쓰지 마",
             "notice에 “x” 입력하지 마", "nothing 말고 Note에 “x” 써", "nothing 눌러",
             "not Next 버튼 눌러", "Note PIN에 “x” 써", "Note에 “x” 써 그리고 중단"] {
    precondition(DirectCommand.request(text, enabled: true) == nil, text)
}
print("Note, notice, nothing and negation checks passed")
