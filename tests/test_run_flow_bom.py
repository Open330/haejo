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

    def test_reviewed_digest_covers_the_bom_but_the_json_does_not(self):
        import hashlib
        from haejo import flow_library
        seen = []

        def from_json(text, **kwargs):
            seen.append(text)
            raise ValueError('stop after load')
        raw = '﻿{"schema":2,"name":"n","target":"t","steps":[]}'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'flow.json'
            path.write_bytes(raw.encode('utf-8'))
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            # Flow detail reports the same digest a reviewer hands to run.
            self.assertEqual(digest, flow_library._content_sha256(raw))
            err = io.StringIO()
            with mock.patch('haejo.flow.Flow.from_json', side_effect=from_json), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(2, cli.main(['run', str(path), '--flow-sha256', digest]))
        self.assertNotIn('flow_changed', err.getvalue())
        self.assertEqual([raw[1:]], seen)


class RawByteDigestTests(unittest.TestCase):
    """Every Flow digest covers the file's raw bytes, a BOM and CRLF line ends included."""

    def test_detail_discovery_set_and_run_agree_on_the_raw_bytes(self):
        import hashlib
        import json
        from haejo import flow_library
        from haejo.command_help import calculator_example
        from haejo.store import FlowStore
        with tempfile.TemporaryDirectory() as folder:
            user = Path(folder, 'user'); bundled = Path(folder, 'bundled')
            user.mkdir(); bundled.mkdir()
            doc = calculator_example(); doc['name'] = 'a_windows'
            text = json.dumps(doc, indent=2).replace('\n', '\r\n')
            path = user / 'a_windows.json'
            path.write_bytes(b'\xef\xbb\xbf' + text.encode('utf-8'))
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            normalized = hashlib.sha256(('\ufeff' + text.replace('\r\n', '\n')).encode('utf-8')).hexdigest()
            self.assertNotEqual(digest, normalized)

            store = FlowStore(str(user), builtin_path=str(bundled))
            shown = flow_library.detail('a_windows', store, regular=True)['flow']
            self.assertTrue(shown['ok'])
            self.assertEqual(digest, shown['content_sha256'])

            with mock.patch('haejo.flow_library._builtin_names', return_value=set()):
                found = flow_library.discover_for_target(doc['target'], user_dir=str(user),
                                                         builtin_dir=str(bundled))
            self.assertEqual([('a_windows', digest)],
                             [(e['name'], e['content_sha256']) for e in found['flows']])

            with self.assertRaises(flow_library.LibraryError) as stale:
                flow_library.set_fields('a_windows', params={}, expected_sha256=normalized, store=store)
            self.assertEqual('flow_changed', stale.exception.code)

            seen = []

            def from_json(source, **kwargs):
                seen.append(source)
                raise ValueError('stop after load')
            for given, changed in ((digest, False), (normalized, True)):
                err = io.StringIO()
                with mock.patch('haejo.flow.Flow.from_json', side_effect=from_json), \
                        contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(2, cli.main(['run', str(path), '--flow-sha256', given]))
                self.assertEqual(changed, 'flow_changed' in err.getvalue())
                self.assertEqual(changed, '다시 실행해도 돼요' in err.getvalue())
            self.assertEqual([text], seen)

            # The raw-byte digest a reviewer holds is the one flows set accepts.
            self.assertTrue(flow_library.set_fields('a_windows', params={}, expected_sha256=digest,
                                                    store=store)['ok'])

class FlowJsonBomTests(unittest.TestCase):
    """Every route that loads a Flow file (batch template, parameterize, flows) goes through Flow.from_json."""

    def test_from_json_ignores_a_leading_bom(self):
        from haejo.flow import Flow
        flow = Flow.from_json('\ufeff{"schema":2,"name":"n","target":"t","steps":[]}')
        self.assertEqual("n", flow.name)

    def test_a_bom_inside_the_document_is_still_rejected(self):
        from haejo.flow import Flow
        with self.assertRaises(ValueError):
            Flow.from_json('{"schema":2,\ufeff"name":"n","target":"t","steps":[]}')


if __name__ == '__main__':
    unittest.main()
