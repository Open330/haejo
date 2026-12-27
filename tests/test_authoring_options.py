"""Options of do, compile and parameterize: read as documented, never as the request."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from haejo import cli
from haejo.command_help import command_help

CALC = os.path.join(os.path.dirname(__file__), "..", "flows", "calc_12x34.json")


def run(*argv):
    out = io.StringIO()
    with mock.patch.object(cli, "_make_driver", return_value=mock.Mock()), \
            mock.patch("haejo.authoring.author", side_effect=RuntimeError("asked")) as author, \
            mock.patch.object(cli.FlowStore, "save", side_effect=AssertionError("saved to the library")), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return cli._dispatch_command(argv[0], list(argv[1:])), out.getvalue(), author


class Compile(unittest.TestCase):
    def test_a_mistake_never_reaches_the_model(self):
        for extra in (["--verfy"], ["--verify=yes"], ["-o"], ["-o", "--verify"], ["--provider"],
                      ["--provider", "bogus"], ["-p", "a=1"], ["--engine", "codex", "--engine", "claude"]):
            with self.subTest(extra=extra):
                code, said, author = run("compile", "계산해줘", *extra)
                self.assertEqual(2, code)
                self.assertTrue(said)
                author.assert_not_called()

    def test_valid_options_stay_out_of_the_request(self):
        _, _, author = run("compile", "계산해줘", "--provider", "codex", "--helper", "--verify-rounds", "2")
        self.assertEqual("계산해줘", author.call_args.args[0])
        self.assertEqual(("codex", True, 2), tuple(author.call_args.kwargs[k] for k in ("provider", "verify", "rounds")))


class Parameterize(unittest.TestCase):
    INPUTS = ("-p", "12=a", "-p", "34=b", "-p", "408=result", "--digits")

    def test_a_formula_is_kept_in_either_form(self):
        formula = "result={{a}} * {{b}}"
        for words in (["--derived", formula], ["--derived=" + formula], ["--derived", "{{a}} * {{b}}"]):
            with self.subTest(words=words), tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "out.json")
                code, said, _ = run("parameterize", CALC, *self.INPUTS, *words, "-o", path)
                self.assertEqual(0, code, said)
                with open(path, encoding="utf-8") as saved:
                    self.assertEqual({"result": "{{a}} * {{b}}"}, json.load(saved)["derived"])
                self.assertNotIn("-p result=", said)     # worked out, not asked for

    def test_a_mistake_saves_nothing(self):
        for words in (["-o"], ["--derived"], ["--digit"], ["--derived", "--digits"], ["--derived", "result="],
                      ["-p", "12"], ["-p", "=a"], ["-p"]):
            with self.subTest(words=words):
                self.assertEqual(2, run("parameterize", CALC, *self.INPUTS, *words)[0])

    def test_an_unknown_name_is_said_without_a_traceback(self):
        code, said, _ = run("parameterize", "no-such-recipe", *self.INPUTS)
        self.assertEqual(2, code)
        self.assertIn("unknown_flow", said)


class Help(unittest.TestCase):
    def test_help_names_every_option_the_command_takes(self):
        for command, options in (
                ("do", cli._DO_OPTIONS + cli._DO_MENU_OPTIONS + cli._DO_READ_EARLIER),
                ("compile", cli._COMPILE_OPTIONS),
                ("parameterize", ("-p", "-o", "--digits", "--derived")),
                ("replay", cli._RUN_FLAGS + cli._RUN_VALUES + ("--think",)),
                ("run", cli._RUN_FLAGS + cli._RUN_VALUES + cli._FILE_RUN_FLAGS + cli._FILE_RUN_VALUES + ("--think",))):
            text = command_help(command, ["--help"])
            for option in options:
                with self.subTest(command=command, option=option):
                    self.assertRegex(text, r"(?<![\w-])" + option + r"(?![\w-])")


if __name__ == "__main__":
    unittest.main()
