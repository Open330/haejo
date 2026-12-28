"""`haejo activity --json`: the activity record a GUI renders, with the Swift app's status rules."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from haejo import access_log, activity, cli
from haejo import task as task_store

TASK = 't-' + 'a' * 24
INVOCATION = 'b' * 32


def line(event, **fields):
    return json.dumps({'schema': 1, 'event': event, **fields}) + '\n'


def run_file(root, name_suffix, *lines, stamp='20261206T010203123456'):
    root.mkdir(parents=True, exist_ok=True)
    path = root/f'haejo-{stamp}Z-{name_suffix * 32}.jsonl'
    path.write_text(''.join(lines))
    return path


class ParseRun(unittest.TestCase):
    def parse(self, *lines):
        return activity.parse_run('n', ''.join(lines).encode(), 0)

    def test_completed_run_with_steps_task_and_time(self):
        run = self.parse(
            line('command_start', command='replay', task_id=TASK, invocation_id=INVOCATION,
                 at='2026-12-06T01:02:03.500000+00:00', elapsed_ms=0),
            line('access_start', operation='observe', target='notepad.exe', elapsed_ms=5),
            line('access_end', operation='observe', type='observation', target='notepad.exe', elapsed_ms=40),
            line('access_start', operation='act', action='set_value', target='notepad.exe', elapsed_ms=41),
            line('access_end', operation='act', action='set_value', type='action_result', elapsed_ms=90),
            line('task_result', target='notepad.exe', model_calls=0, foreground_verified=False),
            line('command_end', exit_code=0, elapsed_ms=120))
        self.assertEqual('completed', run['status'])
        self.assertEqual(('replay', 'notepad.exe', TASK, INVOCATION), (run['command'], run['target'], run['task_id'], run['invocation_id']))
        self.assertEqual('2026-12-06T01:02:03.500000+00:00', run['started_at'])
        self.assertEqual(120.0, run['elapsed_ms'])
        self.assertEqual([('observe', '', 'responded', 5.0), ('act', 'set_value', 'responded', 41.0)],
                         [(s['operation'], s['action'], s['outcome'], s['elapsed_ms']) for s in run['steps']])
        self.assertEqual((0, False), (run['model_calls'], run['foreground_verified']))
        self.assertFalse(run['damaged'])

    def test_delivered_but_unseen_result_is_not_a_failure(self):
        for error in ('commit_unverified', 'postcondition_timeout'):
            run = self.parse(line('command_start', command='run'), line('task_result', error=error),
                             line('command_end', exit_code=1))
            self.assertEqual('unverified', run['status'], error)
        run = self.parse(line('command_start', command='run'), line('task_result', error='target_changed'),
                         line('command_end', exit_code=1))
        self.assertEqual(('failed', 'target_changed'), (run['status'], run['error']))
        # As in Swift, a delivered run's failed reads are rechecks too.
        run = self.parse(line('command_start', command='run'),
                         line('access_start', operation='observe'), line('access_end', operation='observe', type='error'),
                         line('task_result', error='commit_unverified'), line('command_end', exit_code=1))
        self.assertEqual(('unverified', ['rechecked']), (run['status'], [s['outcome'] for s in run['steps']]))

    def test_no_end_or_no_start_is_incomplete(self):
        self.assertEqual('incomplete', self.parse(line('command_start', command='run'))['status'])
        self.assertEqual('incomplete', self.parse(line('command_end', exit_code=0))['status'])

    def test_failed_reads_in_a_successful_run_are_rechecks_but_failed_input_stays_failed(self):
        ok = self.parse(line('command_start', command='run'),
                        line('access_start', operation='observe'), line('access_end', operation='observe', type='error'),
                        line('access_start', operation='act', action='click'),
                        line('access_end', operation='act', action='click', outcome='exception'),
                        line('command_end', exit_code=0))
        self.assertEqual(['rechecked', 'failed'], [s['outcome'] for s in ok['steps']])
        bad = self.parse(line('command_start', command='run'),
                         line('access_start', operation='observe'), line('access_end', operation='observe', type='error', error='observation_unavailable'),
                         line('command_end', exit_code=1))
        self.assertEqual([('failed', 'observation_unavailable')], [(s['outcome'], s['error']) for s in bad['steps']])

    def test_an_unmatched_start_stays_unconfirmed(self):
        run = self.parse(line('command_start', command='run'), line('access_start', operation='act', action='click'),
                         line('access_end', operation='act', action='set_value'), line('command_end', exit_code=0))
        self.assertEqual(['unconfirmed'], [s['outcome'] for s in run['steps']])

    def test_only_a_cut_last_line_is_not_damage(self):
        cut = self.parse(line('command_start', command='run'), '{"schema":1,"ev')
        self.assertFalse(cut['damaged'])
        self.assertTrue(self.parse(line('command_start', command='run'), 'nonsense\n', line('command_end', exit_code=0))['damaged'])
        self.assertTrue(self.parse('{"schema":2,"event":"command_start"}\n')['damaged'])
        self.assertTrue(activity.parse_run('n', b'\xff\xfe', 0)['damaged'])

    def test_untrusted_fields_are_bounded_and_codes_validated(self):
        run = self.parse(line('command_start', command='run', task_id='t-short', invocation_id='XYZ', at='yesterday'),
                         line('task_result', error='Not A Code', model_calls=True, foreground_verified='yes'),
                         line('access_start', operation='observe', target='x' * 999, elapsed_ms=float('1e13')),
                         line('log_truncated'), line('command_end', exit_code='0'))
        self.assertEqual((None, None, '', None, None), (run['task_id'], run['invocation_id'], run['error'],
                                                        run['model_calls'], run['foreground_verified']))
        self.assertEqual(255, len(run['steps'][0]['target']))
        self.assertEqual(('1970-01-01T00:00:00+00:00', 'incomplete', True, 0.0),
                         (run['started_at'], run['status'], run['truncated'], run['elapsed_ms']))

    def test_live_held_and_stopped_are_their_own_statuses(self):
        def live(status, exit_code=0, command='live', error=None, *steps):
            result = {'status': status} if status is not None else {}
            if error:
                result['error'] = error
            return self.parse(line('command_start', command=command), *steps,
                              line('task_result', stage='live', **result), line('command_end', exit_code=exit_code))
        self.assertEqual(('held', 'needs_clarification'), (lambda r: (r['status'], r['error']))(
            live('held', error='needs_clarification')))
        self.assertEqual(('stopped', ''), (lambda r: (r['status'], r['error']))(live('stopped')))
        # Legacy Live records ('done', or no status) and a done request stay completed.
        for status in ('done', None):
            self.assertEqual('completed', live(status)['status'], status)
        # A nonzero exit is still a failure, an unfinished run still incomplete.
        self.assertEqual('failed', live('held', 1, error='live_internal_error')['status'])
        self.assertEqual('incomplete', self.parse(line('command_start', command='live'),
                                                  line('task_result', status='held'))['status'])
        # Other commands never borrow the Live outcomes.
        for command in ('run', 'session', 'menu'):
            self.assertEqual('completed', live('stopped', command=command)['status'], command)
            self.assertEqual('completed', live('held', command=command)['status'], command)
        # Malformed status values are ignored.
        for bad in ('HELD', 'held ', ['held'], {'held': 1}, 1, True, 'paused'):
            self.assertEqual('completed', live(bad)['status'], repr(bad))
        # A later task_result without an outcome replaces an earlier one.
        later = self.parse(line('command_start', command='live'), line('task_result', status='held', error='negated'),
                           line('task_result', status='done'), line('command_end', exit_code=0))
        self.assertEqual('completed', later['status'])
        # A held request's failed read is not relabelled as a successful retry.
        held = live('held', 0, 'live', 'snapshot_incomplete',
                    line('access_start', operation='observe'), line('access_end', operation='observe', type='error'))
        self.assertEqual(('held', ['failed']), (held['status'], [s['outcome'] for s in held['steps']]))
        # No new report fields: the Windows fixture's run shape stays the same.
        self.assertEqual(set(self.parse(line('command_start', command='run'))), set(held))

    def test_live_holds_are_not_failures_in_groups(self):
        held = self.parse(line('command_start', command='live'), line('task_result', status='held', error='unknown_flow'),
                          line('command_end', exit_code=0))
        stopped = self.parse(line('command_start', command='live'), line('task_result', status='stopped'),
                             line('command_end', exit_code=0))
        groups = activity.groups([held, stopped])
        self.assertEqual([('held', False, True), ('stopped', False, True)],
                         [(g['status'], g['failed'], g['complete']) for g in groups])

    def test_live_agent_review_is_its_own_status(self):
        def live(status, exit_code=0, command='live'):
            return self.parse(line('command_start', command=command), line('task_result', stage='live', status=status),
                              line('command_end', exit_code=exit_code))
        review = live('review')
        # Waiting for the agent: not completed, failed or held, and no error code.
        self.assertEqual(('review', ''), (review['status'], review['error']))
        self.assertEqual([('review', False, True)],
                         [(g['status'], g['failed'], g['complete']) for g in activity.groups([review])])
        self.assertEqual('failed', live('review', 1)['status'])
        for command in ('run', 'session', 'menu'):
            self.assertEqual('completed', live('review', command=command)['status'], command)
        for bad in ('REVIEW', 'review ', 'agent_review', 'reviewed'):
            self.assertEqual('completed', live(bad)['status'], bad)

    def test_naive_and_offset_times_are_reported_in_utc(self):
        naive = self.parse(line('command_start', command='run', at='2026-12-06T01:02:03'))
        offset = self.parse(line('command_start', command='run', at='2026-12-06T10:02:03+09:00'))
        self.assertEqual(naive['started_at'], offset['started_at'])


class RunsAndGroups(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)/'Haejo'
        self.logs = self.root/'Logs'
        self.tasks = self.root/'Tasks'

    def test_real_access_log_receipt_round_trips(self):
        log = access_log.AccessLog('observe', root=self.logs)
        log.event('access_start', operation='observe', target='notepad.exe')
        log.event('access_end', operation='observe', target='notepad.exe', type='observation')
        log.task_result({'target': 'notepad.exe', 'model_calls': 0})
        log.finish(0)
        log.close()
        found, more = activity.runs(self.logs)
        self.assertFalse(more)
        self.assertEqual([('observe', 'notepad.exe', 'completed', ['responded'])],
                         [(r['command'], r['target'], r['status'], [s['outcome'] for s in r['steps']]) for r in found])

    def test_day_files_add_older_runs_once_and_own_files_win(self):
        own = run_file(self.logs, 'c', line('command_start', command='run', at='2026-12-06T00:00:00+00:00'),
                       line('command_end', exit_code=0))
        older = 'haejo-20261201T000000000000Z-' + 'd' * 32 + '.jsonl'
        rows = [{'run': older, 'sequence': 1, 'schema': 1, 'event': 'command_start', 'command': 'observe', 'at': '2026-12-01T00:00:00+00:00'},
                {'run': older, 'sequence': 1, 'schema': 1, 'event': 'command_start', 'command': 'observe', 'at': '2026-12-01T00:00:00+00:00'},
                {'run': older, 'sequence': 2, 'schema': 1, 'event': 'command_end', 'exit_code': 1},
                {'run': own.name, 'sequence': 1, 'schema': 1, 'event': 'command_start', 'command': 'stale'},
                {'run': '../escape', 'sequence': 1, 'schema': 1, 'event': 'command_start', 'command': 'x'}]
        (self.logs/'haejo-day-20261201.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows) + 'garbage\n')
        found, _ = activity.runs(self.logs)
        self.assertEqual([('run', 'completed'), ('observe', 'failed')], [(r['command'], r['status']) for r in found])

    def test_day_lines_without_a_sequence_are_each_kept(self):
        name = 'haejo-20261201T000000000000Z-' + 'e' * 32 + '.jsonl'
        rows = [{'run': name, 'sequence': 1, 'schema': 1, 'event': 'command_start', 'command': 'run'},
                {'run': name, 'schema': 1, 'event': 'damaged_line'},
                {'run': name, 'schema': 1, 'event': 'damaged_line', 'note': 'second'},
                {'run': name, 'schema': 1, 'event': 'damaged_line', 'note': 'second'},
                {'run': name, 'sequence': [2], 'schema': 1, 'event': 'damaged_line'}]
        path = self.logs/'haejo-day-20261201.jsonl'
        self.logs.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
        [(found, data)] = activity._day_runs(path, path.stat())
        self.assertEqual((name, 4), (found, len(data.decode().splitlines())))

    def test_limit_reports_more(self):
        for i, suffix in enumerate('123'):
            run_file(self.logs, suffix, line('command_start', command='run', at=f'2026-12-0{i + 1}T00:00:00+00:00'),
                     stamp=f'2026120{i + 1}T000000000000')
        found, more = activity.runs(self.logs, limit=2)
        self.assertTrue(more)
        self.assertEqual(2, len(found))

    def test_missing_folder_is_empty(self):
        self.assertEqual(([], False), activity.runs(self.logs))

    def test_runs_grouped_by_task_with_task_status_notes_and_reasons(self):
        meta = task_store.start('메모 저장', root=self.tasks)
        task_id = meta['id']
        directory = self.tasks/task_id
        with open(directory/'events.jsonl', 'a') as events:
            events.write(json.dumps({'event': 'invocation_start', 'invocation': INVOCATION, 'command': 'replay',
                                     'pid': 1, 'at': '2026-12-06T00:00:01+00:00', 'why': '저장 확인'}) + '\n')
        task_store.note(task_id, '판단 메모', root=self.tasks)
        run_file(self.logs, '1', line('command_start', command='observe', task_id=task_id, at='2026-12-06T00:00:00+00:00'),
                 line('command_end', exit_code=0), stamp='20261206T000000000000')
        run_file(self.logs, '2', line('command_start', command='replay', task_id=task_id, invocation_id=INVOCATION,
                                      at='2026-12-06T00:00:05+00:00'), line('command_end', exit_code=0),
                 stamp='20261206T000005000000')
        run_file(self.logs, '3', line('command_start', command='apps', at='2026-12-05T00:00:00+00:00'),
                 line('command_end', exit_code=0), stamp='20261205T000000000000')
        run_file(self.logs, '4', line('command_start', command='run', task_id=TASK, at='2026-12-04T00:00:00+00:00'),
                 stamp='20261204T000000000000')
        found, _ = activity.runs(self.logs)
        groups = activity.groups(found, self.tasks)
        self.assertEqual([(task_id, 'in_progress', 2), (None, 'completed', 1), (TASK, 'incomplete', 1)],
                         [(g['task_id'], g['status'], len(g['runs'])) for g in groups])
        task = groups[0]['task']
        self.assertEqual(('메모 저장', {INVOCATION: '저장 확인'}, ['판단 메모']),
                         (task['goal'], task['reasons'], [n['text'] for n in task['notes']]))
        self.assertEqual(['replay', 'observe'], [r['command'] for r in groups[0]['runs']])
        self.assertEqual('2026-12-06T00:00:05+00:00', groups[0]['latest_at'])
        self.assertEqual((False, False), (groups[0]['failed'], groups[0]['complete']))
        self.assertEqual((False, False), (groups[2]['failed'], groups[2]['complete']))
        task_store.end(task_id, 'done', root=self.tasks)
        closed = activity.groups(found, self.tasks)[0]
        self.assertEqual(('completed', False, True), (closed['status'], closed['failed'], closed['complete']))

    def test_closed_task_results_and_records_only(self):
        statuses = {}
        for result in ('failed', 'abandoned'):
            meta = task_store.start(result, root=self.tasks)
            task_store.end(meta['id'], result, root=self.tasks)
            run = activity.parse_run('n', line('command_start', command='run', task_id=meta['id']).encode(), 0)
            statuses[result] = activity.groups([run], self.tasks)[0]['status']
        self.assertEqual({'failed': 'failed', 'abandoned': 'abandoned'}, statuses)
        failed_run = activity.parse_run('n', (line('command_start', command='run', task_id=TASK) + line('command_end', exit_code=1)).encode(), 0)
        group = activity.groups([failed_run], self.tasks)[0]
        self.assertEqual(('records_only', True, True), (group['status'], group['failed'], group['complete']))
        run = activity.parse_run('n', (line('command_start', command='run', task_id=TASK) + line('command_end', exit_code=0)).encode(), 0)
        self.assertEqual('records_only', activity.groups([run], self.tasks)[0]['status'])


class Command(unittest.TestCase):
    def test_json_report_reads_preferences_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'Haejo'
            root.mkdir()
            (root/'preferences.json').write_text(json.dumps({'schema': 1, 'retention_days': 7, 'logging_enabled': False}))
            with mock.patch('haejo.access_log.log_directory', return_value=root/'Logs'), \
                 mock.patch('haejo.preferences.product_directory', return_value=root), \
                 mock.patch.object(cli, '_make_driver') as make, contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(0, cli.main(['activity', '--json', '--limit', '5']))
            report = json.loads(out.getvalue())
            self.assertEqual(('activity', 1, [], False, 7, False),
                             (report['type'], report['schema'], report['groups'], report['logging_enabled'],
                              report['retention_days'], report['more']))
            make.assert_not_called()
            self.assertEqual(['preferences.json'], os.listdir(root))

    def test_bad_arguments_print_usage(self):
        for args in (['--limit', '0'], ['--limit', '\u00b2'], ['--limit'], ['--json', '--json'], ['--open']):
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(2, activity.main(args))
                self.assertIn('usage: haejo activity', out.getvalue())

    def test_help_is_listed(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(0, cli.main(['activity', '--help']))
        self.assertIn('usage: haejo activity', out.getvalue())


FIXTURE = Path(__file__).resolve().parent.parent/'windows/tests/fixtures/activity-report.json'
FIXTURE_TASK = 't-0123456789abcdef01234567'


def write_fixture_records(root):
    """A small, fixed history: a closed task with two calls, a note and a reason; a failed call; a cut-off call."""
    logs, task_dir = root/'Logs', root/'Tasks'/FIXTURE_TASK
    task_dir.mkdir(parents=True)
    (task_dir/'task.json').write_text(json.dumps({
        'schema': 1, 'id': FIXTURE_TASK, 'goal': '메모장에 회의 메모 저장', 'detail': '오늘 회의 내용을 메모장에 적고 저장',
        'state': 'closed', 'created_at': '2026-12-06T01:00:00+00:00', 'closed_at': '2026-12-06T01:05:00+00:00', 'result': 'done'}))
    (task_dir/'events.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in (
        {'event': 'task_start', 'pid': 1, 'at': '2026-12-06T01:00:00+00:00'},
        {'event': 'invocation_start', 'invocation': INVOCATION, 'command': 'replay', 'pid': 1,
         'at': '2026-12-06T01:02:00+00:00', 'why': '저장된 Flow로 입력'},
        {'event': 'note', 'text': '창이 하나뿐이라 그대로 진행', 'pid': 1, 'at': '2026-12-06T01:01:30+00:00'})))
    run_file(logs, '1', line('command_start', command='observe', task_id=FIXTURE_TASK, at='2026-12-06T01:01:00+00:00', elapsed_ms=0),
             line('access_start', operation='observe', target='notepad.exe', elapsed_ms=2),
             line('access_end', operation='observe', target='notepad.exe', type='observation', elapsed_ms=60),
             line('command_end', exit_code=0, elapsed_ms=61), stamp='20261206T010100000000')
    run_file(logs, '2', line('command_start', command='replay', task_id=FIXTURE_TASK, invocation_id=INVOCATION,
                             at='2026-12-06T01:02:00+00:00', elapsed_ms=0),
             line('access_start', operation='observe', target='notepad.exe', elapsed_ms=3),
             line('access_end', operation='observe', target='notepad.exe', type='error', error='observation_unavailable', elapsed_ms=40),
             line('access_start', operation='act', action='set_value', target='notepad.exe', elapsed_ms=41),
             line('access_end', operation='act', action='set_value', target='notepad.exe', type='action_result', elapsed_ms=95),
             line('task_result', target='notepad.exe', model_calls=0, foreground_verified=False),
             line('command_end', exit_code=0, elapsed_ms=1250), stamp='20261206T010200000000')
    run_file(logs, '3', line('command_start', command='run', at='2026-12-05T09:00:00+00:00', elapsed_ms=0),
             line('access_start', operation='act', action='click', target='notepad.exe', elapsed_ms=5),
             line('access_end', operation='act', action='click', target='notepad.exe', type='error', error='target_changed', elapsed_ms=9),
             line('task_result', target='notepad.exe', error='target_changed'),
             line('command_end', exit_code=1, elapsed_ms=10), stamp='20261205T090000000000')
    run_file(logs, '4', line('command_start', command='apps', at='2026-12-04T09:00:00+00:00', elapsed_ms=0),
             line('access_start', operation='list_targets', elapsed_ms=3), '{"schema":1,"event":"access_e',
             stamp='20261204T090000000000')
    (root/'preferences.json').write_text(json.dumps({'schema': 1, 'retention_days': 90}))


class SharedFixture(unittest.TestCase):
    """The Windows app's tests parse this same report (windows/tests/fixtures)."""

    def test_report_matches_the_committed_fixture(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/'Haejo'
            write_fixture_records(root)
            report = activity.report(root/'Logs', root/'Tasks')
        report['directory'] = 'C:\\Users\\person\\AppData\\Local\\Haejo\\Logs'
        text = json.dumps(report, ensure_ascii=False, indent=1) + '\n'
        if os.environ.get('HAEJO_UPDATE_FIXTURES') == '1':
            FIXTURE.parent.mkdir(parents=True, exist_ok=True)
            FIXTURE.write_text(text, encoding='utf-8')
        self.assertEqual(json.loads(FIXTURE.read_text(encoding='utf-8')), json.loads(text),
                         'run with HAEJO_UPDATE_FIXTURES=1 after an intended report change')
        self.assertEqual(['completed', 'failed', 'incomplete'], [g['status'] for g in report['groups']])


if __name__ == '__main__':
    unittest.main()
