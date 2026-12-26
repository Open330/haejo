"""An empty request reaches neither a model nor the screen."""
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from haejo import authoring, cli


class EmptyRequestTests(unittest.TestCase):
    def test_nothing_is_started(self):
        def reached(*args, **kwargs):
            raise AssertionError('an empty request started work')
        for argv in (['do'], ['do', ''], ['do', '  '], ['do', '--helper'], ['do', '--learn', '--yes'],
                     ['do', '--think', '1'], ['compile', ''], ['compile', '--helper'], ['compile', '--verify']):
            out = io.StringIO()
            with (self.subTest(argv=argv), patch.object(cli, '_make_driver', reached),
                  patch('haejo.onboard.run', return_value=True),
                  patch('haejo.session.preflight', return_value={'verdict': 'ok'}),
                  patch.object(authoring, '_ask_model', reached), patch.object(authoring, 'author', reached),
                  redirect_stdout(out), redirect_stderr(io.StringIO())):
                self.assertEqual(2, cli.main(argv))
                self.assertIn('할 일을 적어 주세요', out.getvalue())
                self.assertIn(f'haejo {argv[0]}', out.getvalue())


class MissingModelCommandTests(unittest.TestCase):
    def ask(self, installed, provider='auto'):
        with (patch.object(authoring, '_try_cli', lambda *a: None), patch.object(authoring, '_try_muxa', lambda *a: None),
              patch.object(authoring, '_unavailable_until', {}),
              patch.object(authoring.shutil, 'which', lambda name, *a, **k: '/x/' + name if name in installed else None),
              # Falling back is only worth a line when there is another command.
              (self.assertLogs if len(installed) > 1 else self.assertNoLogs)('haejo.authoring', 'WARNING')):
            with self.assertRaises(RuntimeError) as caught:
                authoring._ask_model('q', provider=provider)
        return str(caught.exception)

    @unittest.skipIf(authoring.os.name == 'nt', 'model commands are not started on Windows')
    def test_no_model_command_is_said_in_words(self):
        for provider in ('auto', 'claude', 'codex'):
            said = self.ask((), provider)
            self.assertIn('설치하고 로그인', said)
            self.assertNotIn('no answer', said)
            self.assertIn('claude' if provider == 'auto' else provider, said)

    @unittest.skipIf(authoring.os.name == 'nt', 'model commands are not started on Windows')
    def test_an_installed_command_that_fails_keeps_its_attempts(self):
        for installed in (('codex',), ('claude', 'codex')):
            said = self.ask(installed)
            self.assertIn('codex/cli-json: no answer', said)
            self.assertNotIn('설치하고', said)
            self.assertNotIn('cxweb', said)


if __name__ == '__main__':
    unittest.main()
