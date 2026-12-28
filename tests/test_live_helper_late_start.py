"""Haejo Live: a directive that ends while macOS is still opening the helper.

The launcher's own startHelper and its live block are cut from the source at
test time. LaunchServices is a made-up class that hands the helper over late,
and the directive ends at once, as a spoken stop ends it. No app is opened.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from test_live_launcher_stop import SDK, SWIFTC, section, swift_target

STUBS = r'''
import AppKit
import Foundation
final class NSRunningApplication: @unchecked Sendable {
    let processIdentifier: pid_t = 4242
    var isTerminated = false
    func terminate() { print("ended"); isTerminated = true }
    func forceTerminate() { terminate() }
}
final class NSWorkspace: @unchecked Sendable {
    typealias OpenConfiguration = AppKit.NSWorkspace.OpenConfiguration
    static let shared = NSWorkspace()
    func openApplication(at url: URL, configuration: OpenConfiguration,
                         completionHandler: @escaping @Sendable (NSRunningApplication?, Error?) -> Void) {
        guard let delay = Double(CommandLine.arguments[1]) else { print("opened"); return }
        DispatchQueue.global().asyncAfter(deadline: .now() + delay) { print("opened"); completionHandler(NSRunningApplication(), nil) }
    }
}
setvbuf(stdout, nil, _IONBF, 0)
var env: [String: String] = [:]
let inherited = env, python = URL(fileURLWithPath: "/usr/bin/false"), helperApp = URL(fileURLWithPath: "/")
let rendezvousPath = CommandLine.arguments[2], helperRequirement = ""
let liveDirective: Int? = 1
// startHelper's other caller, a tab watch, is not what runs here.
let liveTabWatch: Int? = nil
enum HaejoLiveTabWatch { static func helperArguments(_ watch: Int) -> [String] { [] } }
struct Token { var val: (UInt32, UInt32, UInt32, UInt32, UInt32, UInt32, UInt32, UInt32) = (0, 0, 0, 0, 0, 0, 0, 0) }
@Sendable func peerToken(_ fd: Int32) -> Token? { nil }
@Sendable func peerSatisfies(_ fd: Int32, _ requirement: String) -> (Bool, String) { (false, "") }
@Sendable func fillAddr(_ path: String) -> sockaddr_un? {
    var addr = sockaddr_un(); addr.sun_family = sa_family_t(AF_UNIX)
    withUnsafeMutableBytes(of: &addr.sun_path) { $0.copyBytes(from: Array(path.utf8)) }
    return addr
}
// The directive ends while its relay thread is still inside connect.
enum HaejoLive {
    static func environment(_ raw: [String: String]) -> [String: String] { raw }
    static func run(_ directive: Int, python: String, environment: [String: String],
                    connect: @escaping @Sendable () -> Int32?, helperPeer: @escaping @Sendable (Int32) -> [String: Any]?) -> Int32 {
        if CommandLine.arguments[1] == "unused" { return 75 }
        Thread { _ = connect() }.start()
        usleep(100_000)
        return 75
    }
}
'''


@unittest.skipUnless(sys.platform == 'darwin' and SWIFTC, 'macOS Swift required')
class LateHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix='hl-late-')
        base = Path(cls.folder.name)
        (base / 'main.swift').write_text(
            STUBS + section('var helperRunning: NSRunningApplication?', '// Opt-in only. No helper mode setting')
            + section('if let liveDirective {\n    env =', '// A tab watch: one per-command helper'))
        cls.binary = base / 'late'
        built = subprocess.run([SWIFTC, '-target', swift_target(), *(['-sdk', SDK] if os.path.isdir(SDK) else []),
                                str(base / 'main.swift'), '-o', str(cls.binary)], capture_output=True, text=True, timeout=600)
        if built.returncode:
            raise AssertionError(built.stderr[-4000:])

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def launch(self, delay):
        began = time.monotonic()
        with tempfile.TemporaryDirectory(prefix='hl-', dir='/private/tmp') as folder:
            run = subprocess.run([str(self.binary), delay, folder + '/s'], capture_output=True, text=True, timeout=30)
        self.assertEqual(75, run.returncode, run.stderr)
        return run.stdout.split(), time.monotonic() - began

    def test_a_helper_that_opens_after_the_end_is_ended(self):
        self.assertEqual(['opened', 'ended'], self.launch('0.2')[0])

    def test_the_wait_is_short_and_only_for_a_helper_being_opened(self):
        # Never handed over: given up after about a second.
        lines, took = self.launch('never')
        self.assertEqual(['opened'], lines)
        self.assertLess(took, 4)
        self.assertEqual([], self.launch('unused')[0])


if __name__ == '__main__':
    unittest.main()
