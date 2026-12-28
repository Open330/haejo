"""The first-run VM check's screen reading, without a VM (no GUI)."""
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('first_run_vm', ROOT / 'setup/first_run_vm/check.py')
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def line(text, x, y, w=200, h=30):
    return {'text': text, 'x': x, 'y': y, 'w': w, 'h': h, 'cx': x + w // 2, 'cy': y + h // 2}


class FirstRunVMTests(unittest.TestCase):
    def setUp(self):
        self.vm = check.VM.__new__(check.VM)

    def test_guide_over_the_sidebar_leaves_the_list_row_and_ignores_other_windows(self):
        # Guide over the Settings sidebar; a Finder window to the right of Settings.
        lines = [line('Haejo 권한 도우미', 538, 125, 160), line('Haejo Helper', 517, 514, 160),
                 line('Device Control and Data Access', 937, 151, 400),
                 line('this access can view and send email, edit contacts and photos,', 940, 263, 780),
                 line('ur keyboard, track websites, record your screen, control any', 937, 300, 760),
                 line('Helper', 943, 407, 86), line('Console', 1750, 470, 100)]
        lay = self.vm.layout(lines, Path('shot.png'), r'Device Control and Data Access')
        self.assertEqual(1760, lay['right'])   # from the description, not the Finder label
        self.assertEqual('Helper', self.vm.list_row(lay, 'Haejo Helper')['text'])

    def test_guide_name_is_not_taken_for_the_list_row(self):
        lines = [line('Haejo 권한 도우미', 538, 125, 160), line('Haejo', 568, 514, 80),
                 line('Screen & System Audio Recording', 937, 154, 480),
                 line('plications below to record the content of your screen', 940, 283, 700),
                 line('No Items', 1215, 382, 80)]
        lay = self.vm.layout(lines, Path('shot.png'), r'Screen & System Audio Recording')
        self.assertIsNone(self.vm.list_row(lay, 'Haejo'))
        self.assertEqual(['No Items'], [l['text'] for l in check.VM.find(lay['pane'], r'^No Items$', exact=True)])

    def test_password_prompt_fragments_match_when_partly_covered(self):
        for text in ('1odify Settings', 'password to continue', 'Modify Settings'):
            self.assertTrue(check.VM.find([line(text, 0, 0)], check.PASSWORD_PROMPT))

    # Texts and places read by the same OCR from macOS 27.3 screens (2026-12-26).
    PANE = [line('System & App Protection Override', 648, 154, 491), line('Haejo 권한 도우미', 1640, 128, 175),
            line('Apps that override system and app protections can', 601, 303, 815),
            line('Haejo Helper', 1625, 514, 181), line('TextEdit', 1538, 788, 107), line('+', 1443, 571, 20)]
    SHEET = PANE + [line('Choose when this app can control each app that', 342, 540, 786), line('Done', 1059, 999, 71)]

    def next_step(self, *lines):
        what, x, y = check.app_list_step(list(lines))
        return what, x // 2, y // 2

    def near(self, expected, got):
        self.assertEqual(expected[0], got[0])
        self.assertLess(abs(expected[1] - got[1]) + abs(expected[2] - got[2]), 16, (expected, got))

    def test_the_icon_read_as_a_letter_does_not_hide_the_app(self):
        self.near(('click', 321, 447), self.next_step(*self.PANE, line('Recently Requested', 540, 834, 216),
                                                      line('ㅎ Haejo Helper', 544, 879, 196)))

    def test_a_notice_over_the_first_card_is_closed_not_mistaken(self):
        card = [line('O 화면 캡처 (선택)', 660, 983, 286, 44), line('설정 열기', 1589, 994, 101)]
        app = line('설정 열기', 1589, 371, 101)
        notices = [line('App Running in Background', 1440, 111, 356), line('Login Item Added', 1440, 301, 231)]
        self.assertIsNone(check.settings_button(card, 0))
        self.assertEqual(386, check.settings_button(card + [app], 0)['cy'])
        self.assertEqual(1009, check.settings_button(card + [app], 1)['cy'])
        self.assertEqual((1336, 94), check.notice_close(card + notices))
        self.assertEqual((1336, 284), check.notice_close(card + notices[1:]))
        self.assertIsNone(check.notice_close(card + [app]))

    def test_a_misread_title_still_names_the_screen_capture_card(self):
        # Read this way from a 27.3 screen on 2026-12-27; the card was in plain view.
        card = [line('ㅇ 화면 캡치 (선택)', 651, 696, 300, 92), line('설정 열기', 1589, 726, 104)]
        self.assertIsNone(check.settings_button(card, 0))
        self.assertEqual(741, check.settings_button(card, 1)['cy'])

    def test_a_new_27_3_vm_is_read_as_it_was_on_2026_12_28(self):
        card = [line('ㅇ 확면 캡처 (선택)', 654, 713, 300, 44), line('설정 열기', 1589, 740, 101)]
        self.assertIsNone(check.settings_button(card, 0))
        self.assertEqual(755, check.settings_button(card, 1)['cy'])
        # Three apps are listed and the thin + under them was not read.
        apps = [line('System & App Protection Override', 884, 264, 414), line('Apps that override system and app', 884, 298, 815),
                *(line(name, 868, y) for name, y in (('osascript', 414), ('sshd-keygen-wrapper', 512), ('tart-guest-agent', 610))),
                *(line('Control your entire Mac and all apps', 903, y, 380) for y in (446, 544, 642))]
        self.near(('click', 405, 357), self.next_step(*apps))
        picker = [line('Cancel', 1571, 999, 84), line('Add', 1756, 996, 53)]
        self.near(('click', 891, 505), self.next_step(*apps, *picker, line('_ TextEdit', 497, 907, 140), line('TextEdit', 970, 761, 123)))

    def test_only_the_first_screen_capture_list_is_used(self):
        # 27.3 with three apps allowed; the audio-only list below is empty.
        pane = [line('osascript', 580, 383, 122, 27), line('tart-guest-agent', 580, 544, 211, 24),
                line('System Audio Recording Only', 520, 708, 378), line('No Items', 916, 800, 114, 27)]
        self.assertIsNone(check.empty_list(pane))
        self.assertEqual(395, check.empty_list([line('No Items', 916, 382, 114, 27)] + pane[2:])['cy'])
        x, y = check.plus_button(pane)
        self.assertLess(abs(x - 528) + abs(y - 618), 8)
        self.assertIsNone(check.plus_button(pane[:2]))

    def test_app_list_steps_follow_the_screens_of_27_3(self):
        row, ask = line('TextEdit', 395, 651, 107), line('Ask First', 958, 651, 119)
        picker = [line('Cancel', 1568, 999, 84), line('Add', 1759, 999, 53), line('App Store', 537, 329, 120)]
        for expected, lines in (
                (('click', 264, 357), self.PANE + [line('osascript', 580, 419, 119), line('+', 514, 705, 23)]),
                (('click', 330, 446), self.PANE + [line('Recently Requested', 540, 832, 216),
                                                   line('Haejo Helper', 584, 877, 156)]),
                (('click', 567, 506), self.PANE + [line('Override System Protections', 258, 1002, 354),
                                                   line('Choose AppS', 1050, 1002, 169)]),
                (('click', 172, 368), self.SHEET + [line('No Items', 681, 651, 116)]),
                (('choose', 298, 171), self.PANE + picker),
                (('click', 892, 505), self.PANE + picker + [line('TextEdit', 529, 909, 107), line('TextEdit', 969, 764, 123)]),
                (('click', 508, 331), self.SHEET + [row, ask]),
                (('click', 509, 356), self.SHEET + [row, line('~ ASK TTSt', 937, 651, 149), line('Always', 972, 700, 90)]),
                (('done', 548, 505), self.SHEET + [row, line('Always', 984, 651, 90)])):
            with self.subTest(expected=expected):
                self.near(expected, self.next_step(*lines))

    def test_app_list_ignores_the_dock_when_the_plus_was_not_read(self):
        listed = [line('System & App Protection Override', 884, 267, 416, 28),
                  line('Apps that override system and app protections can fully', 884, 303, 818, 28),
                  line('osascript', 863, 418, 119, 28), line('tart-guest-agent', 866, 615, 208, 28),
                  line('Control your entire Mac and all apps', 871, 645, 414, 28)]
        dock = [line('Mon', 848, 1446, 29, 15), line('28', 836, 1461, 50, 35), line('Stv', 1166, 1458, 50, 26)]
        self.near(('click', 405, 356), self.next_step(*listed, *dock))   # the + of 27.3's saved screen

    def test_app_list_never_allows_every_app_and_waits_on_other_screens(self):
        self.assertEqual('wait', self.next_step(*self.PANE, line('Override System Protections', 258, 1002, 354))[0])
        self.assertEqual('wait', self.next_step(line('권한·에이전트 연결', 634, 200), line('Haejo Helper', 740, 460))[0])

    @unittest.skipUnless(sys.platform == 'darwin', 'Vision OCR')
    def test_ocr_tool_typechecks(self):
        result = subprocess.run(['swiftc', '-typecheck', str(ROOT / 'setup/first_run_vm/ocr.swift')],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_every_command_is_refused_outside_a_vm(self):
        self.vm.ssh_base = ['/bin/sh', '-c']   # this machine in place of the VM
        real = check.run
        for present, expected in (('0', 'REFUSED: not a VM\n'), ('1', 'ran\n')):
            def fake(args, **kw):
                self.assertIn('/usr/sbin/sysctl -n kern.hv_vmm_present', args[-1])
                return real([*args[:-1], args[-1].replace('/usr/sbin/sysctl -n kern.hv_vmm_present', f'echo {present}')], **kw)
            with mock.patch.object(check, 'run', fake):
                result = self.vm.sh('echo ran', check=False)
            self.assertEqual(expected, result.stdout)
            self.assertEqual(present == '0', result.returncode != 0)

    @unittest.skipUnless(sys.platform == 'darwin', 'expect')
    def test_the_ssh_key_is_not_added_outside_a_vm(self):
        real = check.run
        for present in ('0', '1'):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                fake_ssh = work / 'ssh'   # runs the remote command here, with a home of its own
                fake_ssh.write_text(f'''#!/bin/bash
printf 'Password:'; read -r _
command="${{@: -1}}"
HOME={tmp} exec /bin/sh -c "${{command//\\/usr\\/sbin\\/sysctl -n kern.hv_vmm_present/echo {present}}}"
''')
                fake_ssh.chmod(0o755)
                self.vm.work, self.vm.ip = work, '192.0.2.1'
                self.vm.sh = lambda *a, **kw: mock.Mock(returncode=0)
                with mock.patch.dict('os.environ', PATH=f'{tmp}:/usr/bin:/bin'), \
                        mock.patch.object(check, 'run', real):
                    self.vm.install_key()
                keys = work / '.ssh/authorized_keys'
                self.assertEqual(present == '1', keys.exists() and 'ssh-ed25519' in keys.read_text())

    def test_security_section_is_scrolled_to_when_the_pane_opens_at_its_top(self):
        top = [line('Privacy & Security', 560, 700), line('Privacy & Security', 940, 150)]
        there = top + [line('Allow applications from', 940, 800)]
        screens, sent = [top, top, there], []
        self.vm.screen = lambda label: (screens.pop(0), Path('shot.png'))
        self.vm._vncdo = lambda *c, **kw: sent.append(c)
        with mock.patch.object(check.time, 'sleep'):
            hits, _, _ = self.vm.security_section('privacy-security')
        self.assertEqual('Allow applications from', hits[0]['text'])
        self.assertEqual(2, len(sent))
        self.assertEqual(('move', 1240, 665), sent[0][:3])   # over the pane, not the sidebar


if __name__ == '__main__':
    unittest.main()
