"""A mistyped command says what to try instead of burying the reason."""
import io
import os
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from haejo import cli, command_help


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class WrongCommandTests(unittest.TestCase):
    def test_reason_comes_first_and_stays_short(self):
        code, out, _ = run('zzzz')
        self.assertEqual(2, code)
        self.assertTrue(out.startswith("unknown command 'zzzz'; nothing was run."))
        self.assertLessEqual(len(out.splitlines()), 3)
        self.assertNotIn('Did you mean', out)
        self.assertIn('haejo --help', out)

    def test_typo_and_other_names_point_at_the_command(self):
        for typed, meant in (('obseve', 'haejo observe'), ('Doctor', 'haejo doctor'),
                             ('status', 'haejo doctor'), ('click', 'haejo session'),
                             ('open', 'haejo open-url'), ('screenshot', 'haejo capture')):
            code, out, _ = run(typed)
            self.assertEqual(2, code, typed)
            self.assertIn(meant, out.split('Did you mean: ')[1].splitlines()[0], typed)

    def test_a_request_typed_as_a_command_points_at_do(self):
        for typed in ('계산기로', 'open my notes'):
            self.assertIn('haejo do "<request>"', run(typed)[1])

    def test_every_suggested_name_is_a_command(self):
        with open(cli.__file__, encoding='utf-8') as source:
            handled = set(re.findall(r"cmd == ['\"]([a-z-]+)['\"]", source.read()))
        for typed, meant in command_help._MEANT.items():
            self.assertNotIn(typed, handled)
            self.assertLessEqual(set(meant), handled)

    def test_a_name_given_as_a_file_points_at_replay(self):
        for argv in (('run', 'no-such-flow-here'), ('show', './no-such-flow-here.json')):
            code, _, err = run(*argv)
            self.assertEqual(2, code, argv)
            self.assertTrue(err.startswith('invalid_flow: file: nothing exists at this path'), argv)
            self.assertIn('haejo replay <name>', err)
            self.assertNotIn('no-such-flow-here', err)

    def test_an_unreadable_path_is_not_called_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            _, _, err = run('run', os.path.join(directory))
        self.assertIn('could not read/write this path', err)


if __name__ == '__main__':
    unittest.main()
