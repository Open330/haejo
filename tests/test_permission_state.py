"""Run the setup window's permission and connection checks, and hold the helper to the same receipt."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PermissionStateTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'macOS Swift required')
    def test_state_check_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'state-check'
            subprocess.run(['swiftc', str(ROOT / 'setup/PermissionState.swift'), str(ROOT / 'setup/state-check.swift'),
                            '-o', str(binary)], check=True, capture_output=True, timeout=180)
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30)
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        self.assertIn('Agent connection: 13 isolated checks PASS', run.stdout)

    def test_helper_answers_with_every_name_the_window_reads(self):
        window = (ROOT / 'setup/PermissionState.swift').read_text(encoding='utf-8')
        receipt = re.search(r'struct PermissionReceipt: Decodable \{(.*?)\n    func ', window, re.S).group(1)
        names = re.findall(r'^    let (\w+):', receipt, re.M)
        self.assertIn('first_task_app_allowed', names)
        helper = (ROOT / 'helper/HaejoHelper.swift').read_text(encoding='utf-8')
        answer = helper.split('CommandLine.arguments.contains("--screen-capture-preflight")', 1)[1].split('print(answer)', 1)[0]
        for name in names:
            # An optional name that never arrives only hides the hint, so nothing else would notice.
            self.assertIn(f'\\"{name}\\": ', answer)


if __name__ == '__main__':
    unittest.main()
