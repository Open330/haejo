// Haejo Live tab identity: behaviour fixture for the pure LiveTabIdentity
// section of helper/ParallelWindows.swift.
//
// tests/test_live_tab_identity.py writes `// BEGIN LiveTabIdentity` ..
// `// END LiveTabIdentity` from the helper source, followed by this file, into
// one main.swift and builds it with nothing imported (standard library only)
// under Swift 5 and Swift 6 language modes. Nodes are synthetic Ints whose
// identity is ==, standing in for CFEqual on AXUIElement. No accessibility,
// screen, app, network or file is touched.
//
// stdin, first line: "cases" or "argv".
//   cases: prints `key<TAB>value` lines; values never contain a raw URL.
//   argv:  each further line is one argv, fields hex-encoded UTF-8 separated
//          by single spaces ("-" is an empty field, an empty line is []);
//          prints `ok <bundle> <pid> <window>` or `nil` per line.

typealias TNode = Int

func same(_ a: TNode, _ b: TNode) -> Bool { a == b }

func emit(_ key: String, _ value: String) { print(key + "\t" + value) }

func letter(_ v: LiveTabVerdict) -> String { String(Character(Unicode.Scalar(v.byte))) }

func byteText(_ b: UInt8) -> String { String(Character(Unicode.Scalar(b))) }

func bar(_ items: [(TNode, Bool?)]) -> [LiveTabButton<TNode>] {
    items.map { LiveTabButton(node: $0.0, selected: $0.1) }
}

/// Window 1 holds a strip of three tabs (nodes 100, 101, 102), 101 selected.
func threeTabs() -> [LiveTabButton<TNode>] { bar([(100, false), (101, true), (102, false)]) }

func url0() -> String { "https://example.test/doc?q=1#top" }

func walk(web: [TNode] = [10], bars: [[LiveTabButton<TNode>]]? = nil, complete: Bool = true) -> LiveTabScan<TNode> {
    LiveTabScan(complete: complete, webAreas: web, tabBars: bars ?? [threeTabs()])
}

func rd(start: Double? = 1000.25, win: UInt32 = 77, window: TNode = 1,
        scan: LiveTabScan<TNode>? = nil, url: String? = nil, noURL: Bool = false) -> LiveTabRead<TNode> {
    LiveTabIdentity.read(processStart: start, windowID: win, window: window, scan: scan ?? walk(),
                         rawURL: noURL ? nil : (url ?? url0()), same: same)
}

func stripText(_ s: LiveTabStrip<TNode>?) -> String {
    guard let s else { return "nil" }
    switch s {
    case .single: return "single"
    case let .tabs(selected, index, count): return "tabs \(selected) \(index) \(count)"
    }
}

func readText(_ r: LiveTabRead<TNode>) -> String {
    switch r {
    case .moved: return "moved"
    case .unreadable: return "unreadable"
    case .page(let p): return "page w\(p.windowID) n\(p.window) a\(p.webArea) " + stripText(p.strip)
    }
}

func page(_ r: LiveTabRead<TNode>) -> LiveTabPage<TNode> {
    guard case .page(let p) = r else { fatalError("fixture: expected a page") }
    return p
}

func urlText(_ raw: String?) -> String {
    guard let kept = LiveTabIdentity.url(raw) else { return "nil" }
    return kept == raw ? "kept" : "altered"
}

func strip(_ bars: [[LiveTabButton<TNode>]], complete: Bool = true) -> String {
    stripText(LiveTabIdentity.strip(bars, complete: complete, same: same))
}

func cmp(_ name: String, _ base: LiveTabPage<TNode>, _ now: LiveTabRead<TNode>) {
    emit("compare." + name, letter(LiveTabIdentity.compare(base, now, same: same)))
}

func baselineText(_ a: LiveTabRead<TNode>, _ b: LiveTabRead<TNode>) -> String {
    guard let p = LiveTabIdentity.baseline(a, b, same: same) else { return "nil" }
    return readText(.page(p))
}

// MARK: - argv

func nibble(_ c: UInt8) -> UInt8? {
    switch c {
    case 0x30...0x39: return c - 0x30
    case 0x61...0x66: return c - 0x57
    default: return nil
    }
}

func unhex(_ field: Substring) -> String {
    if field == "-" { return "" }
    let raw = Array(field.utf8)
    guard raw.count % 2 == 0 else { fatalError("fixture: odd hex") }
    var bytes: [UInt8] = []
    var i = 0
    while i < raw.count {
        guard let hi = nibble(raw[i]), let lo = nibble(raw[i + 1]) else { fatalError("fixture: bad hex") }
        bytes.append(hi << 4 | lo)
        i += 2
    }
    return String(decoding: bytes, as: UTF8.self)
}

func runArgv() {
    while let line = readLine(strippingNewline: true) {
        let argv = line.isEmpty ? [] : line.split(separator: " ", omittingEmptySubsequences: false).map(unhex)
        if let r = LiveTabIdentity.parse(argv) {
            print("ok \(r.bundle) \(r.pid) \(r.windowID)")
        } else {
            print("nil")
        }
    }
}

// MARK: - cases

func runCases() {
    // Wire alphabet and verdict bytes.
    emit("byte.begin", byteText(LiveTabByte.begin))
    emit("byte.ready", byteText(LiveTabByte.ready))
    emit("byte.check", byteText(LiveTabByte.check))
    emit("byte.same", byteText(LiveTabByte.same))
    emit("byte.changed", byteText(LiveTabByte.changed))
    emit("byte.unverifiable", byteText(LiveTabByte.unverifiable))
    emit("verdict.same", letter(.same))
    emit("verdict.changed", letter(.changed))
    emit("verdict.unverifiable", letter(.unverifiable))
    emit("const.flag", LiveTabIdentity.flag)
    emit("const.bundles", LiveTabIdentity.bundles.sorted().joined(separator: ","))
    emit("const.maxTabs", String(LiveTabIdentity.maxTabs))
    emit("const.maxURLBytes", String(LiveTabIdentity.maxURLBytes))
    emit("const.beginTimeout", String(LiveTabIdentity.beginTimeout))
    emit("const.absoluteDeadline", String(LiveTabIdentity.absoluteDeadline))

    // Decimal parsing on its own.
    let decimals: [(String, String)] = [
        ("one", "1"), ("max32", "2147483647"), ("over32", "2147483648"), ("zero", "0"),
        ("lead0", "01"), ("sign", "+1"), ("neg", "-1"), ("space", " 1"), ("nl", "1\n"),
        ("dot", "1.0"), ("hex", "0x1"), ("wide", "\u{FF11}"), ("empty", ""), ("eleven", "12345678901"),
        ("arabic", "\u{0661}"),
    ]
    for (name, text) in decimals {
        emit("decimal." + name, LiveTabIdentity.decimal(text, max: UInt64(Int32.max)).map { String($0) } ?? "nil")
    }

    // URL admission: kept whole, never rewritten; anything else unreadable.
    let long = "https://" + String(repeating: "a", count: LiveTabIdentity.maxURLBytes - 8)
    let urls: [(String, String?)] = [
        ("https", "https://example.test/doc?q=1#top"), ("http", "http://example.test/"),
        ("file", "file:///tmp/page.html"), ("upper", "HTTPS://Example.test/A#B"),
        ("fragment_only_differs", "https://example.test/doc?q=1#other"),
        ("nil", nil), ("empty", ""), ("scheme_only", "https://"), ("file_only", "file://"),
        ("about", "about:blank"), ("javascript", "javascript:alert(1)"), ("data", "data:text/html,x"),
        ("ftp", "ftp://example.test/"), ("blob", "blob:https://example.test/x"),
        ("space", "https://example.test/a b"), ("tab", "https://example.test/\ta"),
        ("newline", "https://example.test/\n"), ("del", "https://example.test/\u{7F}"),
        ("nul", "https://example.test/\u{0}"), ("leading_space", " https://example.test/"),
        ("max_bytes", long), ("over_bytes", long + "a"),
    ]
    for (name, raw) in urls { emit("url." + name, urlText(raw)) }
    emit("url.max_bytes_count", String(long.utf8.count))

    // Tab strip: one bar, every state stated, exactly one selected, distinct nodes.
    let many256 = bar((0..<256).map { i -> (TNode, Bool?) in (1000 + i, i == 7) })
    let many257 = bar((0..<257).map { i -> (TNode, Bool?) in (1000 + i, i == 7) })
    emit("strip.one_bar", strip([threeTabs()]))
    emit("strip.single_page", strip([]))
    emit("strip.single_page_incomplete", strip([], complete: false))
    emit("strip.bar_incomplete", strip([threeTabs()], complete: false))
    emit("strip.empty_bar", strip([[]]))
    emit("strip.unstated_other", strip([bar([(100, nil), (101, true)])]))
    emit("strip.unstated_selected", strip([bar([(100, false), (101, nil)])]))
    emit("strip.all_unstated", strip([bar([(100, nil), (101, nil)])]))
    emit("strip.two_selected", strip([bar([(100, true), (101, true)])]))
    emit("strip.none_selected", strip([bar([(100, false), (101, false)])]))
    emit("strip.duplicate_node", strip([bar([(100, false), (101, true), (100, false)])]))
    emit("strip.duplicate_selected_node", strip([bar([(101, true), (101, false)])]))
    emit("strip.nested_bars", strip([threeTabs(), bar([(200, true)])]))
    emit("strip.same_bar_twice", strip([threeTabs(), threeTabs()]))
    emit("strip.max_tabs", strip([many256]))
    emit("strip.over_max_tabs", strip([many257]))
    emit("strip.lone_tab", strip([bar([(100, true)])]))

    // One read.
    emit("read.ok", readText(rd()))
    emit("read.single_page", readText(rd(scan: walk(bars: []))))
    emit("read.incomplete_single", readText(rd(scan: walk(bars: [], complete: false))))
    emit("read.incomplete_tabs", readText(rd(scan: walk(complete: false))))
    emit("read.no_web_area", readText(rd(scan: walk(web: []))))
    emit("read.two_web_areas", readText(rd(scan: walk(web: [10, 11]))))
    emit("read.same_web_area_twice", readText(rd(scan: walk(web: [10, 10]))))
    emit("read.start_nil", readText(rd(start: nil)))
    emit("read.start_zero", readText(rd(start: 0)))
    emit("read.start_negative", readText(rd(start: -5)))
    emit("read.start_nan", readText(rd(start: Double.nan)))
    emit("read.start_inf", readText(rd(start: Double.infinity)))
    emit("read.window_zero", readText(rd(win: 0)))
    emit("read.no_url", readText(rd(noURL: true)))
    emit("read.about_blank", readText(rd(url: "about:blank")))
    emit("read.ambiguous_strip", readText(rd(scan: walk(bars: [bar([(100, true), (101, true)])]))))
    emit("read.unstated_strip", readText(rd(scan: walk(bars: [bar([(100, nil), (101, true)])]))))
    emit("read.nested_bars", readText(rd(scan: walk(bars: [threeTabs(), bar([(200, true)])]))))
    emit("read.url_kept", page(rd()).url == url0() ? "yes" : "no")
    let fragmentURL = "https://example.test/doc?q=1#other"
    emit("read.url_kept_fragment", page(rd(url: fragmentURL)).url == fragmentURL ? "yes" : "no")

    // Compare one read with the baseline (window 1 / web area 10 / tab 101 of three).
    let base = page(rd())
    cmp("identical", base, rd())
    cmp("unreadable", base, .unreadable)
    cmp("moved_owner_or_front_app", base, .moved)
    cmp("process_restarted", base, rd(start: 2000.5))
    cmp("window_id_changed", base, rd(win: 78))
    cmp("window_node_changed", base, rd(window: 2))
    cmp("url_changed", base, rd(url: "https://example.test/other"))
    cmp("query_changed", base, rd(url: "https://example.test/doc?q=2#top"))
    cmp("fragment_changed", base, rd(url: "https://example.test/doc?q=1#other"))
    cmp("fragment_removed", base, rd(url: "https://example.test/doc?q=1"))
    cmp("case_changed", base, rd(url: "https://EXAMPLE.test/doc?q=1#top"))
    cmp("page_reload", base, rd(scan: walk(web: [11])))
    // Same URL in another tab, the person switched to it: the web area of a
    // different tab, or (worst case) an identical-looking one.
    cmp("same_url_tab_switched", base,
        rd(scan: walk(web: [12], bars: [bar([(100, false), (101, false), (102, true)])])))
    cmp("same_url_tab_switched_same_web_area", base,
        rd(scan: walk(bars: [bar([(100, false), (101, false), (102, true)])])))
    // Duplicate URL and title in two tabs: titles are never read, so only the
    // selected node and position decide.
    cmp("duplicate_url_title_other_tab", base,
        rd(scan: walk(bars: [bar([(100, true), (101, false), (102, false)])])))
    cmp("tab_reordered_selected_moved", base,
        rd(scan: walk(bars: [bar([(101, true), (100, false), (102, false)])])))
    cmp("tab_reordered_others_only", base,
        rd(scan: walk(bars: [bar([(102, false), (101, true), (100, false)])])))
    cmp("other_tab_removed", base, rd(scan: walk(bars: [bar([(100, false), (101, true)])])))
    cmp("earlier_tab_removed", base, rd(scan: walk(bars: [bar([(101, true), (102, false)])])))
    cmp("tab_added", base, rd(scan: walk(bars: [bar([(100, false), (101, true), (102, false), (103, false)])])))
    cmp("selected_tab_replaced_same_slot", base,
        rd(scan: walk(bars: [bar([(100, false), (104, true), (102, false)])])))
    cmp("tab_bar_disappeared", base, rd(scan: walk(bars: [])))
    cmp("now_ambiguous", base, rd(scan: walk(bars: [bar([(100, true), (101, true), (102, false)])])))
    cmp("now_two_web_areas", base, rd(scan: walk(web: [10, 11])))
    cmp("now_incomplete", base, rd(scan: walk(complete: false)))
    // A stock single-page window (no tab bar at all).
    let single = page(rd(scan: walk(bars: [])))
    cmp("single_identical", single, rd(scan: walk(bars: [])))
    cmp("single_reload", single, rd(scan: walk(web: [11], bars: [])))
    cmp("single_tab_bar_appeared", single, rd())
    cmp("single_url_changed", single, rd(scan: walk(bars: []), url: "https://example.test/next"))
    cmp("single_incomplete", single, rd(scan: walk(bars: [], complete: false)))

    // Baseline: two consecutive reads that agree completely.
    emit("baseline.ok", baselineText(rd(), rd()))
    emit("baseline.first_unreadable", baselineText(.unreadable, rd()))
    emit("baseline.first_moved", baselineText(.moved, rd()))
    emit("baseline.second_unreadable", baselineText(rd(), .unreadable))
    emit("baseline.second_moved", baselineText(rd(), .moved))
    emit("baseline.reload_between", baselineText(rd(), rd(scan: walk(web: [11]))))
    emit("baseline.tab_switch_between", baselineText(rd(),
        rd(scan: walk(bars: [bar([(100, true), (101, false), (102, false)])]))))
    emit("baseline.fragment_between", baselineText(rd(), rd(url: "https://example.test/doc?q=1#other")))
    emit("baseline.single_page", baselineText(rd(scan: walk(bars: [])), rd(scan: walk(bars: []))))
    emit("baseline.ambiguous", baselineText(rd(scan: walk(web: [10, 11])), rd(scan: walk(web: [10, 11]))))

    // The recheck: every pair of reads, any change wins, Y only from Y+Y.
    let reads: [(String, LiveTabRead<TNode>)] = [
        ("Y", rd()), ("U", .unreadable), ("U", rd(scan: walk(web: [11]))),
        ("N", .moved), ("N", rd(url: "https://example.test/doc?q=1#other")),
        ("N", rd(scan: walk(bars: [bar([(100, true), (101, false), (102, false)])]))),
    ]
    var pairs = 0, pairBad = 0
    for (la, a) in reads {
        for (lb, b) in reads {
            let expected = (la == "N" || lb == "N") ? "N" : ((la == "Y" && lb == "Y") ? "Y" : "U")
            pairs += 1
            if letter(LiveTabIdentity.verdict(base, a, b, same: same)) != expected { pairBad += 1 }
        }
    }
    emit("verdict.pairs", String(pairs))
    emit("verdict.pairs_wrong", String(pairBad))
    emit("verdict.YY", letter(LiveTabIdentity.verdict(base, rd(), rd(), same: same)))
    emit("verdict.YU", letter(LiveTabIdentity.verdict(base, rd(), .unreadable, same: same)))
    emit("verdict.UY", letter(LiveTabIdentity.verdict(base, .unreadable, rd(), same: same)))
    emit("verdict.YN", letter(LiveTabIdentity.verdict(base, rd(), .moved, same: same)))
    emit("verdict.NY", letter(LiveTabIdentity.verdict(base, .moved, rd(), same: same)))
    emit("verdict.UN", letter(LiveTabIdentity.verdict(base, .unreadable, .moved, same: same)))
    emit("verdict.reload_then_same", letter(LiveTabIdentity.verdict(base, rd(scan: walk(web: [11])), rd(), same: same)))

    // Exhaustive over every fact: Y iff all equal, U iff only the web area
    // differs, N otherwise. Never Y on any difference.
    let strips: [LiveTabStrip<TNode>] = [
        .single, .tabs(selected: 101, index: 1, count: 3), .tabs(selected: 102, index: 1, count: 3),
        .tabs(selected: 101, index: 0, count: 3), .tabs(selected: 101, index: 1, count: 4),
    ]
    var total = 0, wrong = 0, falseSame = 0
    for ref in [0, 1] {
        let reference = LiveTabPage(processStart: 1000.25, windowID: 77, window: 1, webArea: 10,
                                    url: url0(), strip: strips[ref])
        for start in [1000.25, 1000.5] {
            for win in [UInt32(77), UInt32(78)] {
                for window in [1, 2] {
                    for url in [url0(), url0() + "x"] {
                        for s in strips.indices {
                            for web in [10, 11] {
                                let now = LiveTabPage(processStart: start, windowID: win, window: window,
                                                      webArea: web, url: url, strip: strips[s])
                                let facts = start == 1000.25 && win == 77 && window == 1 && url == url0() && s == ref
                                let expected: LiveTabVerdict = facts ? (web == 10 ? .same : .unverifiable) : .changed
                                let got = LiveTabIdentity.compare(reference, .page(now), same: same)
                                total += 1
                                if got != expected { wrong += 1 }
                                if got == .same && !(facts && web == 10) { falseSame += 1 }
                            }
                        }
                    }
                }
            }
        }
    }
    emit("exhaustive.total", String(total))
    emit("exhaustive.wrong", String(wrong))
    emit("exhaustive.false_same", String(falseSame))
}

switch readLine(strippingNewline: true) {
case "argv"?: runArgv()
case "cases"?: runCases()
default: fatalError("fixture: unknown mode")
}
