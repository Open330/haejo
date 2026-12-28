"""The activity record as one JSON report, for a GUI that shows it.

`haejo activity --json` reads the same access receipts (`Logs/`) and task
records (`Tasks/`) the macOS setup app reads, and reports runs grouped by the
task they were made for, newest first. Status rules match the Swift
`ActivityCenter`, so the Windows app only renders codes and never parses the
receipts itself. Nothing here writes, and screen contents are never in the
receipts to begin with.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import access_log
from . import task as task_store

SCHEMA = 1
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
# A delivered input whose result went unseen is not a failure of the action.
DELIVERED_ERRORS = frozenset(('commit_unverified', 'postcondition_timeout'))
# A Live request it declined to act on (held), that ended before acting
# (stopped) or that it handed to the agent without acting (review) exits 0 but
# is neither a success nor a failure. Only `live` runs report these; any other
# command's task_result status keeps its old meaning.
LIVE_OUTCOMES = frozenset(('held', 'stopped', 'review'))
_TASK = re.compile(r'^t-[0-9a-f]{24}$')
_INVOCATION = re.compile(r'^[0-9a-f]{32}$')
_CODE = re.compile(r'^[a-z][a-z0-9_]{0,80}$')
_DAY_LIMIT = access_log.MAX_DAY + access_log.MAX_FILE


def _text(value, limit):
    return value[:limit] if isinstance(value, str) else ''


def _code(value):
    return value if isinstance(value, str) and _CODE.fullmatch(value) else ''


def _integer(value):
    return value if type(value) is int else None


def _elapsed(value):
    if type(value) in (int, float) and value == value and 0 <= value < 1e12:
        return float(value)
    return None


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def parse_run(name, data, modified):
    """One run's receipt lines → a run dict (never raises on bad content)."""
    run = {'name': name, 'command': '', 'target': '', 'started_at': _iso(modified), 'elapsed_ms': 0.0,
           'exit_code': None, 'error': '', 'truncated': False, 'damaged': False, 'foreground_verified': None,
           'presentation_skipped': False, 'model_calls': None, 'task_id': None, 'invocation_id': None,
           'steps': []}
    outcome = None
    try:
        text = data.decode('utf-8')
    except UnicodeError:
        run['damaged'] = True
        return _finish(run)
    lines = [line for line in text.split('\n') if line]
    for index, line in enumerate(lines):
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if type(row) is not dict or not isinstance(row.get('event'), str) or _integer(row.get('schema')) != 1:
            # Only an unterminated last line may be cut short by a crash.
            if index < len(lines) - 1 or text.endswith('\n'):
                run['damaged'] = True
            continue
        elapsed = _elapsed(row.get('elapsed_ms'))
        if elapsed is not None:
            run['elapsed_ms'] = max(run['elapsed_ms'], elapsed)
        if isinstance(row.get('target'), str):
            run['target'] = row['target'][:255]
        event = row['event']
        if event == 'command_start':
            run['command'] = _text(row.get('command'), 80)
            if isinstance(row.get('task_id'), str) and _TASK.fullmatch(row['task_id']):
                run['task_id'] = row['task_id']
            if isinstance(row.get('invocation_id'), str) and _INVOCATION.fullmatch(row['invocation_id']):
                run['invocation_id'] = row['invocation_id']
            if isinstance(row.get('at'), str):
                try:
                    at = datetime.fromisoformat(row['at'])
                except ValueError:
                    at = None
                if at is not None:
                    at = at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at.astimezone(timezone.utc)
                    run['started_at'] = at.isoformat()
        elif event == 'command_end':
            run['exit_code'] = _integer(row.get('exit_code'))
        elif event == 'log_truncated':
            run['truncated'] = True
        elif event == 'task_result':
            run['error'] = _code(row.get('error'))
            if type(row.get('foreground_verified')) is bool:
                run['foreground_verified'] = row['foreground_verified']
            run['presentation_skipped'] = row.get('presentation_skipped') is True
            run['model_calls'] = _integer(row.get('model_calls'))
            status = row.get('status')
            outcome = status if isinstance(status, str) and status in LIVE_OUTCOMES else None
        elif event == 'access_start':
            run['steps'].append({'operation': _code(row.get('operation')), 'action': _code(row.get('action')),
                                 'target': _text(row.get('target'), 255), 'elapsed_ms': run['elapsed_ms'],
                                 'outcome': 'unconfirmed', 'error': ''})
        elif event == 'access_end':
            operation, action = _code(row.get('operation')), _code(row.get('action'))
            for step in run['steps']:
                if step['outcome'] == 'unconfirmed' and step['operation'] == operation and step['action'] == action:
                    step['error'] = _code(row.get('error'))
                    failed = row.get('type') == 'error' or row.get('outcome') == 'exception'
                    step['outcome'] = 'failed' if failed else 'responded'
                    break
    return _finish(run, outcome)


def _finish(run, outcome=None):
    complete = run['exit_code'] is not None and bool(run['command'])
    nonzero = run['exit_code'] not in (None, 0)
    delivered = nonzero and run['error'] in DELIVERED_ERRORS
    if not complete:
        run['status'] = 'incomplete'
    elif delivered:
        run['status'] = 'unverified'
    elif nonzero:
        run['status'] = 'failed'
    elif outcome is not None and run['command'] == 'live':
        run['status'] = outcome
    else:
        run['status'] = 'completed'
    # Waits re-read a window that is still opening; in a run that succeeded
    # those failed reads are retries, not failures. Like Swift ActivityCenter,
    # that holds for a delivered (unverified) run too, but not for a Live
    # request held or stopped: nothing there was retried to success.
    if run['status'] in ('completed', 'unverified'):
        for step in run['steps']:
            if step['outcome'] == 'failed' and step['operation'] != 'act':
                step['outcome'] = 'rechecked'
    return run


def _read(path, info, limit):
    if info.st_size > limit:
        raise OSError('access_log_unreadable')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as stream:
        return stream.read(limit + 1)


def _day_runs(path, info):
    """Runs merged into one day file: split by `run`, drop repeated lines."""
    order, lines, seen = [], {}, set()
    for line in _read(path, info, _DAY_LIMIT).split(b'\n'):
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if type(row) is not dict:
            continue
        name = row.pop('run', None)
        if not isinstance(name, str) or not access_log._NAMES.fullmatch(name):
            continue
        # A line without a sequence (a damaged_line marker) is kept by its own
        # text, as Swift does, not folded into the run's first such line.
        sequence = row.get('sequence')
        if not isinstance(sequence, (int, str)):  # a list or object cannot key a set
            sequence = None
        key = (name, sequence if sequence is not None else line)
        if key in seen:
            continue
        seen.add(key)
        if name not in lines:
            order.append(name)
            lines[name] = []
        lines[name].append(json.dumps(row, ensure_ascii=False, separators=(',', ':')))
    return [(name, ('\n'.join(lines[name]) + '\n').encode()) for name in order]


def runs(root=None, limit=DEFAULT_LIMIT):
    """The newest runs, one dict each, newest first; and whether more exist."""
    root = Path(root) if root is not None else access_log.log_directory()
    found, more = [], False
    for path, info in access_log._files(root):
        if len(found) >= limit:
            more = True
            break
        try:
            data = _read(path, info, access_log.MAX_FILE + 65536)
        except OSError:
            found.append(_finish({**parse_run(path.name, b'', info.st_mtime), 'damaged': True}))
            continue
        found.append(parse_run(path.name, data, info.st_mtime))
    own = {run['name'] for run in found}
    for path, info in access_log._day_files(root):
        if len(found) >= limit:
            more = True
            break
        try:
            merged = _day_runs(path, info)
        except OSError:
            continue
        for name, data in merged:
            if name not in own:
                found.append(parse_run(name, data, info.st_mtime))
    found.sort(key=lambda run: run['started_at'], reverse=True)
    if len(found) > limit:
        found, more = found[:limit], True
    return found, more


def _task(task_id, tasks_root):
    try:
        report = task_store.status(task_id, root=tasks_root)
    except (task_store.TaskRefused, OSError):
        return None
    return {'id': report['task_id'], 'goal': _text(report.get('goal'), task_store.MAX_GOAL),
            'detail': _text(report.get('detail'), task_store.MAX_DETAIL),
            'state': report['state'], 'result': report.get('result'),
            'notes': [note for note in report.get('notes') or [] if isinstance(note.get('at'), str)],
            'reasons': {item['invocation']: item['why'] for item in report.get('invocations') or []
                        if isinstance(item.get('invocation'), str) and isinstance(item.get('why'), str)}}


def _group_status(group):
    if group['task_id'] is None:
        return group['runs'][0]['status']
    task = group['task']
    if task is None:
        return 'incomplete' if any(run['status'] == 'incomplete' for run in group['runs']) else 'records_only'
    if task['state'] != 'closed':
        return 'in_progress'
    return {'done': 'completed', 'failed': 'failed', 'abandoned': 'abandoned'}.get(task['result'], 'closed')


def groups(run_list, tasks_root=None):
    """Runs grouped by task (a run outside any task is its own group), newest activity first."""
    by_task, result = {}, []
    for run in run_list:
        task_id = run['task_id']
        if task_id is not None and task_id in by_task:
            by_task[task_id]['runs'].append(run)
            continue
        group = {'key': task_id or run['name'], 'task_id': task_id, 'task': None, 'runs': [run]}
        if task_id is not None:
            by_task[task_id] = group
            group['task'] = _task(task_id, tasks_root)
        result.append(group)
    for group in result:
        group['runs'].sort(key=lambda run: run['started_at'], reverse=True)
        group['latest_at'] = group['runs'][0]['started_at']
        group['status'] = _group_status(group)
        task = group['task']
        # As in ActivityCenter.swift: an open task is in progress, not failed.
        group['failed'] = (task['state'] == 'closed' and task['result'] == 'failed') if task \
            else any(run['status'] == 'failed' for run in group['runs'])
        group['complete'] = task['state'] == 'closed' if task \
            else all(run['status'] != 'incomplete' for run in group['runs'])
    result.sort(key=lambda group: group['latest_at'], reverse=True)
    return result


def report(root=None, tasks_root=None, limit=DEFAULT_LIMIT):
    from .preferences import load_preferences
    log_root = Path(root) if root is not None else access_log.log_directory()
    run_list, more = runs(log_root, limit)
    prefs = load_preferences(log_root.parent)
    return {'type': 'activity', 'schema': SCHEMA, 'directory': str(log_root),
            'logging_enabled': prefs['logging_enabled'], 'retention_days': prefs['retention_days'],
            'more': more, 'groups': groups(run_list, tasks_root)}


USAGE = 'usage: haejo activity [--json] [--limit 1..1000]'


def main(args):
    as_json, limit, rest = False, DEFAULT_LIMIT, list(args)
    while rest:
        arg = rest.pop(0)
        if arg == '--json' and not as_json:
            as_json = True
        elif arg == '--limit' and rest and rest[0].isascii() and rest[0].isdigit() and 1 <= int(rest[0]) <= MAX_LIMIT:
            limit = int(rest.pop(0))
        else:
            print(USAGE)
            return 2
    try:
        result = report(limit=limit)
    except OSError:
        print(json.dumps({'type': 'activity_unavailable'}) if as_json else 'activity_unavailable')
        return 1
    if as_json:
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0
    print(result['directory'])
    for group in result['groups']:
        title = (group['task'] or {}).get('goal') or group['runs'][0]['command']
        print(f"{group['latest_at'][:19]}  {group['status']:<12} {title}")
    return 0
