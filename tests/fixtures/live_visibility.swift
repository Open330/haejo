// Compiled with the REAL helper/LiveDirective.swift in a temporary directory by
// tests/test_live_visibility.py. Made-up element facts in, the live wire of
// HaejoLiveSnapshotBuilder out: no AX, no app, no screen, no input.
//
// stdin  {"forms": [[element]], "keys": [[code points]]}
// element {"role", "label": [code points], "identifier", "frame": [x, y, w, h],
//          "value": string | null, "web": bool, "viewport": null | "unknown" | [x, y, w, h],
//          "ancestry_unknown": bool}
// stdout {"wires": [live], "keys": [HaejoLiveSnapshotBuilder.nameKey as code points]}

import Foundation
import CoreGraphics

let input = try! JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()) as! [String: Any]
let page = "http://127.0.0.1:8765/expense"
let scope = HaejoLiveScope(bundle: "com.apple.Safari", pid: 4242, start: 1234.5, windowID: 77,
                           windowFrame: CGRect(x: 0, y: 0, width: 800, height: 600),
                           frontPID: 4242, onScreen: true, windowFront: true)

func text(_ any: Any?) -> String {
    var view = String.UnicodeScalarView()
    view.append(contentsOf: ((any as? [NSNumber]) ?? []).map { Unicode.Scalar($0.uint32Value)! })
    return String(view)
}
func rect(_ any: Any?) -> CGRect {
    let n = (any as! [NSNumber]).map { CGFloat($0.doubleValue) }
    return CGRect(x: n[0], y: n[1], width: n[2], height: n[3])
}

var wires: [[String: Any]] = []
for form in input["forms"] as! [[[String: Any]]] {
    var elements: [(index: Int, facts: HaejoLiveFacts)] = []
    for spec in form {
        var f = HaejoLiveFacts()
        f.role = spec["role"] as! String
        f.description = text(spec["label"])
        f.identifier = spec["identifier"] as? String ?? ""
        f.frame = rect(spec["frame"])
        f.enabled = true
        f.value = spec["value"] as? String
        f.valueSettable = f.role == "AXTextField"
        f.pressable = f.role == "AXButton"
        if spec["web"] as? Bool ?? true {
            f.web = true; f.webTopLevel = true; f.webArea = 99; f.page = page
            if spec["viewport"] as? String == "unknown" {
                f.viewport = .unknown
            } else if spec["viewport"] is [NSNumber] {
                f.viewport = .known(rect(spec["viewport"]))
            }
        }
        f.ancestryUnknown = spec["ancestry_unknown"] as? Bool ?? false
        elements.append((index: elements.count + 1, facts: f))
    }
    let snap = HaejoLiveSnapshotBuilder.build(epoch: "0123456789abcdef0123456789abcdef", obsID: "v1", scope: scope,
                                              elements: elements, complete: true)
    wires.append(snap.wire!)
}
let keys = (input["keys"] as! [Any]).map {
    HaejoLiveSnapshotBuilder.nameKey(text($0)).unicodeScalars.map { NSNumber(value: $0.value) }
}
let out: [String: Any] = ["wires": wires, "keys": keys]
print(String(data: try! JSONSerialization.data(withJSONObject: out, options: [.sortedKeys]), encoding: .utf8)!)
