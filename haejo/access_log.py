"""Small automatic access receipts, deliberately excluding screen/argument data."""
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from .preferences import load_preferences
from .private_fs import access_repair_hint, mkdir_private
import json
import os
import re
import stat
import sys
import time
import uuid

current = ContextVar('haejo_access_log', default=None)
COMMANDS = frozenset(('doctor', 'apps', 'launch', 'activate', 'open-url', 'keep-awake', 'first-run', 'observe', 'session', 'batch', 'parallel',
                      'document-attachments', 'capture', 'drag', 'vroid-drag', 'vroid-focus',
                      'run', 'replay', 'do', 'web-upload', 'auth'))
# tacto-: logs written before the 2026-11-09 rename; same format, new files use haejo-.
_NAMES = re.compile(r'^(?:haejo|tacto)-\d{8}T\d{12}Z-[0-9a-f]{32}\.jsonl$')
# Finished runs from earlier days, merged one file per day (each line names its
# run). A file per run cost a 4 KB disk block for a ~700-byte receipt: 2,010
# receipts took 7.9 MB on disk for 1.7 MB of content (june-mba, 2026-11-11).
_DAYS = re.compile(r'^haejo-day-(\d{8})\.jsonl$')
_CODE = re.compile(r'^[a-z][a-z0-9_]{0,80}$')
_BUNDLE = re.compile(r'^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$')
_METHODS = frozenset(('credential_input','credential_submit','observe', 'act', 'ask', 'capture', 'list_targets', 'probe', 'selection',
                     'menu_state', 'menu_items', 'document_text', 'document_window_status',
                     'document_rtf_export', 'document_attachment_metadata', 'save_panel',
                     'readiness_read_cost', 'readiness_preflight'))
_ACTIONS = frozenset(('click', 'click_point', 'double_click', 'drag', 'vroid_drag', 'vroid_focus',
                     'window_input', 'prepare_window', 'set_value', 'type_text', 'scroll',
                     'secondary_action', 'menu', 'open_folder', 'reopen_window', 'close_menu', 'status_item',
                     'read', 'press_key', 'select_option', 'open_select', 'select_custom_option', 'upload', 'attach_files'))
MAX_FILE = 1024 * 1024
# Measured as disk usage (allocated blocks), not content bytes.
MAX_TOTAL = 100 * 1024 * 1024
MAX_DAY = 64 * 1024 * 1024
# Receipts average a few KB; MAX_TOTAL is the real bound. A low file count let a
# polling loop of short reads evict the whole retention window within a day.
MAX_FILES = 5000
MAX_AGE = 30 * 86400


def log_directory():
    if sys.platform == 'darwin':
        return Path.home()/'Library/Application Support/Haejo/Logs'
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData/Local')/'Haejo/Logs'
    return Path.home()/'.local/state/haejo/logs'


def private_directory(path):
    """Only product-owned leaf directories; never follow a Logs/Haejo symlink."""
    path = Path(path)
    for folder in (path.parent, path):
        mkdir_private(folder, parents=True, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or (hasattr(os, 'getuid') and info.st_uid != os.getuid()):
            raise OSError('unsafe_access_log_directory')
        if os.name != 'nt':
            folder.chmod(0o700)
    return path


def _files(root):
    found = []
    if not root.exists():
        return found
    if root.is_symlink() or root.parent.is_symlink():
        raise OSError('unsafe_access_log_directory')
    for p in root.iterdir():
        if _NAMES.fullmatch(p.name):
            try:
                info = p.lstat()
            except FileNotFoundError:
                continue  # another Haejo process pruned it meanwhile
            if stat.S_ISREG(info.st_mode) and (not hasattr(os, 'getuid') or info.st_uid == os.getuid()):
                found.append((p, info))
    return sorted(found, key=lambda row: row[1].st_mtime, reverse=True)


def _disk(info):
    blocks = getattr(info, 'st_blocks', None)
    return blocks * 512 if blocks else info.st_size


def _day_files(root):
    found = []
    if not root.exists():
        return found
    for p in root.iterdir():
        if _DAYS.fullmatch(p.name):
            try:
                info = p.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) and (not hasattr(os, 'getuid') or info.st_uid == os.getuid()):
                found.append((p, info))
    return sorted(found, key=lambda row: row[0].name, reverse=True)


def _run_day(name):
    return name.split('-', 2)[1][:8]


def compact(root, *, now=None, settle=3600, files=None):
    """Merge finished runs into one file per day (the run's start date).

    Only runs idle for `settle` seconds move, so a run still writing is never
    touched. One process merges
    at a time; others skip. A run's lines are appended (each tagged `run`),
    flushed, then its own file is removed — a crash in between leaves a
    duplicate that readers drop by (run, sequence), never a lost receipt.
    """
    try:
        import fcntl
    except ImportError:
        return 0  # Windows keeps one file per run
    now = time.time() if now is None else now
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    try:
        lock = os.open(root/'.compact.lock', flags, 0o600)
    except OSError:
        return 0
    moved = 0
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        groups = {}
        for p, info in (files if files is not None else _files(root)):
            if now - info.st_mtime >= settle:
                groups.setdefault(_run_day(p.name), []).append((p, info))
        for day, runs in sorted(groups.items()):
            target = root/f'haejo-day-{day}.jsonl'
            try:
                current_size = target.lstat().st_size
            except FileNotFoundError:
                current_size = 0
            out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            try:
                for p, info in sorted(runs, key=lambda row: row[0].name):
                    if info.st_size > MAX_FILE + 65536 or current_size + info.st_size * 2 > MAX_DAY:
                        continue
                    try:
                        raw = p.read_bytes()
                    except FileNotFoundError:
                        continue
                    lines = []
                    for line in raw.split(b'\n'):
                        if not line.strip():
                            continue
                        try:
                            row = json.loads(line)
                        except (ValueError, UnicodeError):
                            row = {'schema': 1, 'event': 'damaged_line'}
                        if type(row) is not dict:
                            row = {'schema': 1, 'event': 'damaged_line'}
                        row['run'] = p.name
                        lines.append(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
                    data = ('\n'.join(lines) + '\n').encode() if lines else b''
                    view = memoryview(data)
                    while view:
                        size = os.write(out, view)
                        if size <= 0:
                            raise OSError('access_log_compact_failed')
                        view = view[size:]
                    os.fsync(out)
                    current_size += len(data)
                    p.unlink(missing_ok=True)
                    moved += 1
            finally:
                os.close(out)
    finally:
        os.close(lock)
    return moved


# Merging and pruning walk the whole folder; once per interval is enough. On a
# busy day 5,000 run files made every command pay ~0.18 s for two full scans
# (2026-11-11). The stamp also records the retention setting, so changing it
# applies at the next command.
HOUSEKEEPING_INTERVAL = 600


def housekeeping(root, retention_days, *, now=None):
    now = time.time() if now is None else now
    stamp = root/'.housekeeping'
    mark = f'{retention_days}'
    try:
        info = stamp.lstat()
        # Names only (no per-file stat): cheap enough to keep the file-count
        # cap exact on every command while the full scan waits.
        if (now - info.st_mtime < HOUSEKEEPING_INTERVAL and stamp.read_text(encoding='utf-8') == mark
                and len(os.listdir(root)) < MAX_FILES):
            return False
    except (FileNotFoundError, OSError):
        pass
    try:
        fd = os.open(stamp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(mark)
    except OSError:
        pass
    runs = _files(root)
    try:
        if compact(root, now=now, files=runs):
            runs = _files(root)
    except OSError:
        pass  # merging is housekeeping; this run's receipt comes first
    keep = retention_days * 86400
    total = count = 0
    # Newest first: run files, then day files by date.
    for p, info in sorted(runs, key=lambda row: row[1].st_mtime, reverse=True) + _day_files(root):
        total += _disk(info)
        if _NAMES.fullmatch(p.name):
            count += 1
            age = now - info.st_mtime
        else:
            day = datetime.strptime(_DAYS.fullmatch(p.name).group(1), '%Y%m%d').replace(tzinfo=timezone.utc)
            age = now - day.timestamp() - 86400
        if count >= MAX_FILES or total > MAX_TOTAL - MAX_FILE or age > keep:
            # Concurrent runs prune the same oldest files; a file already
            # gone must not cost this run its own receipt.
            p.unlink(missing_ok=True)
    return True


def read_run(name, root=None, limit=MAX_FILE + 65536):
    """One run's receipt lines, from its own file or the day file it moved into."""
    root = Path(root) if root is not None else log_directory()
    if not _NAMES.fullmatch(name):
        raise ValueError('invalid_access_log_name')
    own = root/name
    try:
        info = own.lstat()
    except FileNotFoundError:
        info = None
    if info is not None:
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('access_log_unreadable')
        fd = os.open(own, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            return stream.read(limit + 1)
    day = root/f'haejo-day-{_run_day(name)}.jsonl'
    try:
        dinfo = day.lstat()
    except FileNotFoundError:
        raise FileNotFoundError(name) from None
    if not stat.S_ISREG(dinfo.st_mode) or dinfo.st_size > MAX_DAY + MAX_FILE:
        raise ValueError('access_log_unreadable')
    rows, seen = [], set()
    marker = ('"run":"' + name + '"').encode()
    for line in day.read_bytes().split(b'\n'):
        if marker not in line:
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if type(row) is not dict or row.pop('run', None) != name:
            continue
        key = row.get('sequence')
        if key in seen:
            continue
        seen.add(key)
        rows.append(json.dumps(row, ensure_ascii=False, separators=(',', ':')))
    if not rows:
        raise FileNotFoundError(name)
    return ('\n'.join(rows) + '\n').encode()


def recent_logs(root=None, limit=20):
    root = Path(root) if root is not None else log_directory()
    rows = sorted(_files(root) + _day_files(root), key=lambda row: row[1].st_mtime, reverse=True)
    return {'directory': str(root), 'files': [
        {'name': p.name, 'bytes': info.st_size, 'disk_bytes': _disk(info), 'modified_at': info.st_mtime}
        for p, info in rows[:limit]]}


class AccessLog:
    def __init__(self, command, *, root=None, task=None):
        self.command = command
        self.fd = None
        self.targets = set()
        self.last_failure = None
        self.path = None
        self.bytes = 0
        self.truncated = False
        self.finished = False
        self.started = time.monotonic()
        self.sequence = 0
        self.failure_recorded = False
        self.run_outcome_recorded = False
        self.preferences = load_preferences((Path(root) if root is not None else log_directory()).parent)
        if not self.preferences['logging_enabled']:
            return
        try:
            root = private_directory(root or log_directory())
            housekeeping(root, self.preferences['retention_days'])
            name = 'haejo-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ-') + uuid.uuid4().hex + '.jsonl'
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
            self.fd = os.open(root/name, flags, 0o600)
            self.path = root/name
            bound = {} if task is None else {'task_id': task.task_id, 'invocation_id': task.invocation}
            self.event('command_start', command=command, pid=os.getpid(), **bound)
        except OSError as exc:
            self.close()
            print('haejo: 실행 기록을 저장할 수 없습니다 (작업은 계속합니다).' + access_repair_hint(exc), file=sys.stderr)

    def event(self, kind, *, force=False, **fields):
        if isinstance(fields.get('target'), str):
            self.targets.add(fields['target'])
        if self.fd is None:
            return
        if self.bytes >= MAX_FILE and not force:
            if not self.truncated:
                self.truncated = True
                self.event('log_truncated', force=True)
            return
        self.sequence += 1
        row = dict(schema=1, sequence=self.sequence, event=kind,
                   at=datetime.now(timezone.utc).isoformat(),
                   elapsed_ms=round((time.monotonic() - self.started)*1000), **fields)
        data = (json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n').encode()
        try:
            view = memoryview(data)
            while view:
                size = os.write(self.fd, view)
                if size <= 0:
                    raise OSError('access_log_write_failed')
                view = view[size:]
            self.bytes += len(data)
        except OSError:
            self.close()
            print('haejo: 실행 기록 저장이 중단되었습니다 (작업은 계속합니다).', file=sys.stderr)

    def task_result(self, result):
        fields = {}
        target = result.get('target')
        if isinstance(target, str) and len(target) <= 255 and _BUNDLE.fullmatch(target):
            fields['target'] = target
        for key in ('status', 'stage', 'error', 'presentation_error'):
            value = result.get(key)
            if isinstance(value, str) and _CODE.fullmatch(value):
                fields[key] = value
        for key in ('model_calls', 'identity_reads', 'before_document_count', 'after_document_count',
                    'new_document_count', 'missing_existing_document_count'):
            value = result.get(key)
            if type(value) is int and 0 <= value < 1000000:
                fields[key] = value
        for key in ('foreground_verified', 'window_verified', 'presentation_skipped', 'save_command_sent', 'repeat_write'):
            if type(result.get(key)) is bool:
                fields[key] = result[key]
        if fields.get('status') == 'failed' or 'error' in fields:
            self.failure_recorded = True
            self.last_failure = {k: fields[k] for k in ('error', 'stage') if k in fields}
        self.event('task_result', **fields)

    def run_outcome(self, snapshot):
        """One final typed outcome for a Flow replay: closed values only.

        Written like the command end (past the size cap), so the terminal
        state survives a long log; nothing outside the vocabulary is stored."""
        from .execution_summary import valid_outcome
        if (self.fd is None or self.finished or self.command not in ('run', 'replay', 'session')
                or self.run_outcome_recorded or not valid_outcome(snapshot)):
            return
        self.run_outcome_recorded = True
        self.event('run_outcome', force=True,
                   **{key: snapshot[key] for key in ('outcome', 'effect', 'reason', 'step_index') if key in snapshot})

    def finish(self, exit_code):
        if not self.finished:
            self.finished = True
            if exit_code == 2 and not self.failure_recorded:
                # Argument and validation refusals return before any task result; name
                # them so a history row is not an unexplained exit code.
                self.task_result({'status': 'failed', 'error': 'unreported_refusal', 'stage': 'command'})
            self.event('command_end', force=True, exit_code=exit_code)

    def close(self):
        if self.fd is not None:
            fd = self.fd
            self.fd = None
            try:
                os.close(fd)
            except OSError:
                pass


def record_failure(error, stage=None, target=None):
    """Name why a run failed, so the history shows a reason and not only an exit code.

    Only closed codes reach the receipt; free text (selectors, typed values,
    detail strings) never does.
    """
    log = current.get()
    if log is not None:
        if not (isinstance(error, str) and _CODE.fullmatch(error)):
            error = 'unknown_failure'
        log.task_result({'status': 'failed', 'error': error, 'stage': stage, 'target': target})


class AccessLoggingDriver:
    """Transparent transport wrapper. No argument bodies or returned UI text."""
    def __init__(self, inner, log):
        self._inner, self._log = inner, log

    def __getattr__(self, name):
        attribute = getattr(self._inner, name)
        if name not in _METHODS or not callable(attribute):
            return attribute
        def call(*args, **kwargs):
            fields = {'operation': name}
            target = (kwargs.get('target') or (args[1] if name in ('act','credential_input','credential_submit') and len(args) > 1 else
                      args[0] if args and name != 'ask' else None))
            if isinstance(target, str) and len(target) <= 255 and _BUNDLE.fullmatch(target):
                fields['target'] = target
            if name == 'act':
                action = kwargs.get('action') or (args[2] if len(args) > 2 else None)
                if isinstance(action, dict) and isinstance(action.get('name'), str) and action['name'] in _ACTIONS:
                    fields['action'] = action['name']
            # Start survives a worker crash; an absent end means unknown,
            # never evidence of success or permission to resend input.
            self._log.event('access_start', **fields)
            try:
                result = attribute(*args, **kwargs)
            except BaseException:
                self._log.event('access_end', **fields, outcome='exception')
                raise
            result_fields = {}
            if name != 'ask' and isinstance(result, dict):
                for key in ('type', 'status', 'error', 'effect'):
                    value = result.get(key)
                    if isinstance(value, str) and _CODE.fullmatch(value):
                        result_fields[key] = value
                # A locked screen hides every window; the reason says which it was.
                if (result_fields.get('error'), result.get('reason')) == ('no_window_content', 'screen_locked'):
                    result_fields['error'] = 'screen_locked'
            self._log.event('access_end', **fields, **result_fields)
            return result
        return call
