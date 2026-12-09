"""`haejo run` reads a flow file written with a UTF-8 BOM (Windows PowerShell 5 default)."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from haejo import cli


class RunFlowBomTests(unittest.TestCase):
    def test_bom_is_not_part_of_the_json(self):
        seen = []

        def from_json(text, **kwargs):
            seen.append(text)
            raise ValueError('stop after load')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'flow.json'
            path.write_bytes('﻿{"schema":2,"name":"n","target":"t","steps":[]}'.encode('utf-8'))
            err = io.StringIO()
            with mock.patch('haejo.flow.Flow.from_json', side_effect=from_json), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(2, cli.main(['run', str(path)]))
        self.assertEqual(['{"schema":2,"name":"n","target":"t","steps":[]}'], seen)


if __name__ == '__main__':
    unittest.main()
