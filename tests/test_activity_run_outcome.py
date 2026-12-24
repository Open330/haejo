"""A typed `run_outcome` row (execution receipts) next to the `haejo activity` reader."""
try:
    from tests import _isolation  # noqa: F401
except ImportError:  # discovered with tests/ as the top level
    import _isolation  # noqa: F401
import json
import tempfile
import unittest
from pathlib import Path

from haejo import access_log, activity


class ActivityReadsRunsWithOutcomes(unittest.TestCase):
    def test_run_outcome_row_keeps_the_activity_status_and_steps(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder)/'Haejo'/'Logs'
            log = access_log.AccessLog('run', root=logs)
            log.event('access_start', operation='act', action='click', target='com.example.app')
            log.event('access_end', operation='act', action='click', target='com.example.app', type='error')
            log.run_outcome({'outcome': 'not_started', 'effect': 'not_started', 'reason': 'flow_changed'})
            log.finish(2)
            log.close()
            rows = [json.loads(line) for path in logs.glob('haejo-*.jsonl') for line in path.read_text().splitlines()]
            self.assertEqual(1, sum(row.get('event') == 'run_outcome' for row in rows))
            found, more = activity.runs(logs)
        self.assertFalse(more)
        self.assertEqual([('run', 'failed', 2, ['failed'])],
                         [(r['command'], r['status'], r['exit_code'], [s['outcome'] for s in r['steps']]) for r in found])


if __name__ == '__main__':
    unittest.main()
