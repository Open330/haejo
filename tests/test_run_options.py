"""`run` and `replay` start nothing when an option is not one they have."""
import contextlib
import io
import os
import unittest
from unittest import mock

from haejo import cli

CALC = os.path.join(os.path.dirname(__file__), "..", "flows", "calc_12x34.json")


def run(*argv):
    out = io.StringIO()
    with mock.patch.object(cli, "_run_flow", return_value=0) as started, \
            mock.patch("haejo.access_log.record_failure"), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        return cli._dispatch_command(argv[0], list(argv[1:])), out.getvalue(), started


class RunOptions(unittest.TestCase):
    def test_a_mistake_starts_nothing_and_is_named(self):
        for command, recipe in (("run", CALC), ("replay", "calc_12x34")):
            for extra, named in ((["--docment", "/private-1"], "--docment"), (["--hepler"], "--hepler"),
                                 (["--think=0"], "--think"), (["-x"], "-x"), (["-p"], "-p"),
                                 (["-p", "private-1"], "-p"), (["--input", "a=private-1"], "--input"),
                                 (["--receipt", "/private-1/r.json", "--hepler"], "--")):
                with self.subTest(command=command, extra=extra):
                    code, said, started = run(command, recipe, *extra)
                    self.assertEqual(2, code)
                    self.assertIn(named, said)
                    self.assertNotIn("private-1", said)
                    started.assert_not_called()

    def test_a_named_receipt_does_not_hide_the_mistake(self):
        with mock.patch("haejo.execution_summary.ReviewedRunReceipt", side_effect=AssertionError("made a receipt")):
            code, said, _ = run("replay", "calc_12x34", "--receipt", "/x/r.json", "--hepler")
        self.assertEqual(2, code)
        self.assertIn("unknown option --hepler", said)

    def test_every_real_option_still_runs(self):
        extra = ["--helper", "--yes", "-y", "--timings", "--no-indicator", "--think", "--window-match", "url=--odd",
                 "--trace", "t.json", "--repair-packet", "/a.json", "--provider", "codex", "--think", "2"]
        for command, recipe in (("run", CALC), ("replay", "calc_12x34")):
            with self.subTest(command=command):
                code, said, started = run(command, recipe, *extra)
                self.assertEqual(0, code, said)
                started.assert_called_once()

    def test_every_option_the_runner_reads_is_known(self):
        import inspect
        import re
        from haejo import auto_repair, window_scope
        read = set()
        for part in (cli._run_flow, cli._run_file, cli._confirmer, cli._indicator_for,
                     window_scope.take_window_arg, auto_repair.parse_options):
            read |= set(re.findall(r"[\"'](--[a-z][a-z-]+)[\"']", inspect.getsource(part)))
        self.assertIn("--document", read)
        self.assertEqual(set(), read - set(cli._RUN_FLAGS + cli._RUN_VALUES + ("--think",)))


if __name__ == "__main__":
    unittest.main()
