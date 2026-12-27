"""observe and menu-state say which option is wrong before reading anything."""
import contextlib
import io
import unittest
from unittest import mock

from haejo import cli

APP = "com.example.app"


def run(*argv):
    out = io.StringIO()
    with mock.patch.object(cli, "_make_driver", side_effect=AssertionError("connected")), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return cli._dispatch_command(argv[0], list(argv[1:])), out.getvalue()


class Usage(unittest.TestCase):
    def test_observe_names_the_mistake(self):
        for argv, reason in (
                ([], "name one app"), ([APP, "other"], "only one app"),
                ([APP, "--helpr"], "unknown option --helpr"),
                ([APP, "--document=/private-1"], "separate words"),
                ([APP, "--timeout", "5"], "--timeout only limits"),
                ([APP, "--until-text", "a", "--until-gone", "b"], "use one of"),
                ([APP, "--until-text"], "give --until-text once"),
                ([APP, "--until-text", "a", "--document", "/x"], "a wait cannot"),
                ([APP, "--reveal"], "exact label"), ([APP, "--reveal", ""], "--reveal: "),
                ([APP, "--reveal", "a", "--document", "/x"], "--reveal cannot"),
                ([APP, "--document", "private-1"], "absolute path"), ([APP, "--document"], "give --document once"),
                ([APP, "--document", "/x", "--all-windows"], "either --document"),
                ([APP, "--overview", "--region", "a"], "either --overview"), ([APP, "--region"], "region name"),
                ([APP, "--window-identity", "--overview"], "--window-identity cannot"),
                ([APP, "--json", "--json"], "--json once"), ([APP, "--overview", "--overview"], "--overview once")):
            with self.subTest(argv=argv):
                code, said = run("observe", *argv)
                self.assertEqual(2, code)
                first, second = said.splitlines()[:2]
                self.assertIn(reason, first)
                self.assertTrue(second.startswith("usage: observe "))
                self.assertNotIn("private-1", said)

    def test_menu_state_does_not_look_for_an_option_in_the_menu(self):
        code, said = run("menu-state", APP, "File", "Save", "--helpr")
        self.assertEqual(2, code)
        self.assertIn("unknown option --helpr", said)


if __name__ == "__main__":
    unittest.main()
