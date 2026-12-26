"""Bounded window jobs, each on its own signed launcher/helper connection.

Window IDs belong to this invocation, never to a saved Flow. A job that names
no window gets one of its app's open windows that no other job has. No shared
Python driver, automatic resend, app-wide fallback, or simulated mouse movement.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

from .flow import Flow, every_step
from .flow_errors import FlowFieldError, feedback

MAX_JOBS = 16
# One warm helper per worker; the helper pool has four (HaejoMode.workerCount).
MAX_WORKERS = 4
MAX_MANIFEST_BYTES = 1024 * 1024
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,39}\Z')
_TARGET = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\Z')
_CODE = re.compile(r'[a-z][a-z0-9_]{0,80}\Z')
_MISSING_RECEIPT = object()


class ParallelRefused(ValueError):
    """The batch was refused before any worker started.

    `job` is the refused job's checked id, or its 0-based position when the id
    itself is wrong; `detail` holds fixed text only, never an authored value."""
    def __init__(self, code, *, job=None, detail=None):
        super().__init__(code)
        self.job = job
        self.detail = detail or _REFUSED.get(code)

    def result(self):
        row = {'type': 'error', 'error': str(self), 'effect': 'not_started'}
        if self.job is not None:
            row['job'] = self.job
        if self.detail:
            row['detail'] = self.detail
        return row


_REFUSED = {
    'parallel_requires_schema_1_and_1_to_16_jobs':
        'Use {"schema":1,"jobs":[{"id":"a","flow":{…}}]} with 1 to 16 jobs and no other top-level field.',
    'parallel_invalid_job_or_duplicate_id':
        'Each job is {"id","flow"} with an optional numeric "window_id"; ids are unique letters, digits, _ or -.',
    'parallel_requires_bundle_id': 'flow.target: use the app bundle id, e.g. com.apple.TextEdit.',
    'parallel_duplicate_window': 'Two jobs name the same app window; give each job its own window_id.',
    'parallel_requires_1_to_100_steps': 'flow.steps: use 1 to 100 steps.',
    'parallel_requires_checked_reversible_ax_steps':
        'Each step is read, click, set_value or type_text with a selector, a postcondition and a reversible '
        'read/write_ephemeral safety contract, without unverified_ok or on_uncertain. Run other Flows one at a time.',
    'parallel_requires_unattended_contracts':
        'A step needs approval, so it cannot run unattended. Run that Flow by itself.',
}


class BatchControl:
    """Listen for the menu's stop-all signal, including workers still waiting.

    This notification can only stop a batch. It cannot start input, reset an
    abort, supply a Flow, or grant permissions. Individual run stops stay local.
    """
    name = 'open330.haejo.runtime.stop-all'

    def __init__(self, *, targets=()):
        self.targets = frozenset(target.lower() for target in targets)

    def __enter__(self):
        if threading.current_thread() is not threading.main_thread():
            raise ParallelRefused('parallel_requires_main_thread')
        try:
            from Foundation import NSDistributedNotificationCenter, NSRunLoop, NSDate
            self.center = NSDistributedNotificationCenter.defaultCenter()
            self.loop, self.date = NSRunLoop.currentRunLoop(), NSDate
            self.stopped = False
            def stop(note):
                info = note.userInfo()
                if info is None:
                    return
                schema, uid = info.get('schema'), info.get('uid')
                # A scoped sender (including the owned-fixture test) can stop
                # just matching batches. The menu omits targets to stop all.
                if 'targets' in info:
                    try:
                        scope = tuple(info['targets'])
                    except TypeError:
                        return
                    if (not 1 <= len(scope) <= MAX_JOBS or not all(isinstance(t, str) for t in scope)
                            or frozenset(t.lower() for t in scope) != self.targets):
                        return
                # Swift NSNumber integers bridge to an int subclass in PyObjC.
                if (isinstance(schema, int) and not isinstance(schema, bool) and schema == 1
                        and isinstance(uid, int) and not isinstance(uid, bool) and uid == os.getuid()):
                    self.stopped = True
            self.observer = self.center.addObserverForName_object_queue_usingBlock_(self.name, None, None, stop)
            if self.observer is None:
                raise RuntimeError('observer unavailable')
        except (ImportError, AttributeError, RuntimeError):
            raise ParallelRefused('parallel_control_unavailable') from None
        return self

    def pump(self):
        self.loop.runUntilDate_(self.date.dateWithTimeIntervalSinceNow_(0.05))

    def __exit__(self, *exc):
        self.center.removeObserver_(self.observer)


@dataclass(frozen=True)
class WindowJob:
    id: str
    target: str
    window_id: int | None      # None until plan_windows gives the job a window
    flow_json: str


def parse_jobs(manifest):
    """Validate the entire batch and freeze bound flows before starting a job."""
    if (not isinstance(manifest, dict) or set(manifest) != {'schema', 'jobs'}
            or type(manifest['schema']) is not int or manifest['schema'] != 1
            or not isinstance(manifest['jobs'], list) or not 1 <= len(manifest['jobs']) <= MAX_JOBS):
        raise ParallelRefused('parallel_requires_schema_1_and_1_to_16_jobs')
    jobs, ids, scopes = [], set(), set()
    for index, raw in enumerate(manifest['jobs']):
        if (not isinstance(raw, dict) or set(raw) not in ({'id', 'window_id', 'flow'}, {'id', 'flow'})
                or not isinstance(raw['id'], str) or not _ID.fullmatch(raw['id'])
                or raw['id'] in ids or not isinstance(raw['flow'], dict)
                or 'window_id' in raw and (type(raw['window_id']) is not int
                                           or not 0 < raw['window_id'] <= 0xffffffff)):
            raise ParallelRefused('parallel_invalid_job_or_duplicate_id', job=index)
        window = raw.get('window_id')
        try:
            template = Flow.from_json(json.dumps(raw['flow'], allow_nan=False), strict_checks=True)
            if any(step.for_each is not None for step in every_step(template.steps)):
                raise FlowFieldError('expand repetitions before submitting parallel jobs', 'for_each',
                                     'Parallel jobs do not repeat a step. Write the repeated steps out, or use haejo run.')
            try:
                flow = template.bind()
            except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                raise FlowFieldError('unbound parallel flow', 'params',
                                     'Give every {{name}} its value in this Flow; parallel jobs take no -p.') from exc
        except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError) as exc:
            raise ParallelRefused('parallel_invalid_flow', job=raw['id'], detail=feedback(exc)) from None
        if not _TARGET.fullmatch(flow.target) or len(flow.target) > 255:
            raise ParallelRefused('parallel_requires_bundle_id', job=raw['id'])
        scope = (flow.target.lower(), window)
        if window is not None and scope in scopes:
            raise ParallelRefused('parallel_duplicate_window', job=raw['id'])
        steps = every_step(flow.steps)
        if not steps or len(steps) > 100:
            raise ParallelRefused('parallel_requires_1_to_100_steps', job=raw['id'])
        for step in steps:
            if (step.action not in ('read', 'click', 'set_value', 'type_text')
                    or step.selector is None or step.postcondition is None
                    or step.unverified_ok or step.on_uncertain
                    or step.safety is None or step.safety.reversibility != 'reversible'
                    or not set(step.safety.effects) <= {'read', 'write_ephemeral'}
                    or (step.action == 'set_value' and set(step.params) != {'value'})):
                raise ParallelRefused('parallel_requires_checked_reversible_ax_steps', job=raw['id'])
        from .contract import policy
        if any(policy(step.safety).risk != 'none' for step in steps):
            raise ParallelRefused('parallel_requires_unattended_contracts', job=raw['id'])
        snapshot = json.dumps(json.loads(flow.to_json(compact=True)), ensure_ascii=False, separators=(',', ':'))
        if len(snapshot.encode('utf-8')) > MAX_MANIFEST_BYTES:
            raise ParallelRefused('parallel_flow_over_budget', job=raw['id'])
        jobs.append(WindowJob(raw['id'], flow.target, window, snapshot))
        ids.add(raw['id']); scopes.add(scope)
    return tuple(jobs)


def plan_windows(jobs, listing, *, task=None):
    """Give each job that names no window a window of its own.

    `listing(target)` is the `haejo windows` reply for that app, asked once per
    app. A job gets the first listed window that no job of the batch has and
    that no other task is working in (`claimed_by`), windows on screen first.
    The batch is refused before any worker starts when an app has fewer free
    windows than jobs; open another window or document there and run it again.
    """
    taken = {(job.target.lower(), job.window_id) for job in jobs if job.window_id is not None}
    free, planned = {}, []
    for job in jobs:
        if job.window_id is not None:
            planned.append(job); continue
        key = job.target.lower()
        if key not in free:
            reply = listing(job.target)
            rows = reply.get('windows') if isinstance(reply, dict) and reply.get('type') == 'windows' else None
            if not isinstance(rows, list):
                if isinstance(reply, dict) and reply.get('error') == 'app_control_not_allowed':
                    raise ParallelRefused('app_control_not_allowed')
                raise ParallelRefused('parallel_window_list_unavailable')
            rows = [row for row in rows if isinstance(row, dict) and type(row.get('window_id')) is int
                    and 0 < row['window_id'] <= 0xffffffff and (key, row['window_id']) not in taken
                    and row.get('claimed_by') in (None, task)]
            rows.sort(key=lambda row: row.get('on_screen') is False)       # stable: listing order within each
            free[key] = list(dict.fromkeys(row['window_id'] for row in rows))
        if not free[key]:
            raise ParallelRefused('parallel_no_free_window')
        planned.append(replace(job, window_id=free[key].pop(0)))
    return tuple(planned)


def _launcher_windows(launcher, env):
    """`haejo windows <app>` through a signed launcher process of its own."""
    def listing(target):
        try:
            process = subprocess.Popen([str(launcher), 'windows', target, '--helper'], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env,
                                       start_new_session=True, close_fds=True)
        except OSError:
            return None
        try:
            output, _ = process.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            return None
        finally:
            _stop(process)
        for line in reversed(output.splitlines()[-8:] if isinstance(output, str) else []):
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if isinstance(reply, dict):
                return reply
        return None
    return listing


class SessionReceipt:
    """Metadata from real replay/driver replies; never includes observed values."""
    def __init__(self, *, chained=False):
        self.replayed = None
        self.state = None
        self.chained = chained
        self.may_have_acted = False
        self.error = None
        self.coordination_ms = 0
        self.helper_pid = None

    def note(self, reply):
        if not isinstance(reply, dict):
            return
        elapsed = reply.get('coordination_elapsed_ms')
        if type(elapsed) is int and 0 <= elapsed <= 600000:
            self.coordination_ms += elapsed
        error = reply.get('error')
        if reply.get('type') == 'error' and isinstance(error, str) and _CODE.fullmatch(error):
            self.error = error

    def wrap(self, inner):
        owner = self
        identity = getattr(inner, 'helper_process_identity', None)
        pid = getattr(identity, 'pid', None)
        if type(pid) is int and 0 < pid <= 0x7fffffff:
            self.helper_pid = pid
        class ReceiptDriver:
            # This is a method/read-only-attribute proxy. Replay/session code
            # must not assign driver state here instead of on the inner driver.
            def __getattr__(self, name):
                method = getattr(inner, name)
                if name not in ('observe', 'act', 'probe', 'wait_until', 'scope_window'):
                    return method
                def traced(*args, **kwargs):
                    previous = owner.may_have_acted
                    if name == 'act':
                        owner.may_have_acted = True
                    reply = method(*args, **kwargs)
                    if name == 'act' and isinstance(reply, dict) and reply.get('effect') == 'not_started':
                        owner.may_have_acted = previous
                    owner.note(reply)
                    return reply
                return traced
        return ReceiptDriver()

    def summary(self, code):
        outcome = self.state.snapshot() if self.state is not None else None
        verified = (code == 0 and not self.chained and getattr(self.replayed, 'ok', None) is True
                    and outcome is not None and outcome['outcome'] == 'verified')
        rows = getattr(self.replayed, 'log', None)
        if not verified and isinstance(rows, list):
            for entry in rows:
                if isinstance(entry, dict) and entry.get('status') in ('error', 'gated', 'unverified'):
                    detail = entry.get('detail')
                    error = entry.get('error') or (detail.get('error') if isinstance(detail, dict) else None)
                    if self.error is None and isinstance(error, str) and _CODE.fullmatch(error):
                        self.error = error
        if verified:
            effect, error = 'observed', None
        else:
            uncertain_effect = self.may_have_acted or (outcome is not None and outcome['effect'] != 'not_started')
            effect = 'unknown' if uncertain_effect else 'not_started'
            error = 'verification_missing' if code == 0 else (self.error or 'session_result_unavailable')
        return {'schema': 1, 'ok': verified, 'effect': effect,
                'error': error,
                'coordination_elapsed_ms': self.coordination_ms, 'helper_pid': self.helper_pid}


def _read_worker_receipt(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return _MISSING_RECEIPT
    except OSError as exc:
        raise ValueError('invalid worker receipt') from exc
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or not 0 < info.st_size <= 4096:
            raise ValueError('invalid worker receipt')
        data = stream.read(4097)
    if len(data) > 4096:
        raise ValueError('invalid worker receipt')
    return json.loads(data.decode('utf-8'))


def _stop(process):
    """Stop the launcher AND its inherited-channel child, then reap the launcher."""
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            if process.poll() is None:
                raise
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
    # The launcher may have exited before its Python child; the group is still
    # ours until every member has gone. Do not leave delayed input behind.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # Darwin can report EPERM for a group whose last live member exited
        # after TERM. A still-running launcher is a real cleanup failure.
        if process.poll() is None:
            raise
    process.wait()


def signed_launcher():
    """The fixed sibling launcher this checkout ships beside the package."""
    return Path(__file__).resolve().parents[1] / 'launcher' / 'haejo'


def run_parallel_jobs(manifest, *, timeout=60, on_event=None, workers=None, windows=None):
    """Run up to 16 checked AX window jobs, `workers` (1..4) at a time; return
    results in input order. `windows(target)` replaces the launcher's window
    listing for jobs that name no window.

    The fixed sibling launcher creates a new authenticated channel for each
    process. Never duplicate or pass this process's inherited helper descriptor.
    A timeout or missing receipt is unknown; this function never retries a job.
    """
    jobs = parse_jobs(manifest)
    if sys.platform != 'darwin':
        raise ParallelRefused('parallel_requires_macos')
    if type(timeout) is not int or not 1 <= timeout <= 600:
        raise ParallelRefused('parallel_timeout_requires_1_to_600_seconds')
    if workers is None:
        workers = min(len(jobs), MAX_WORKERS)
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ParallelRefused('parallel_workers_requires_1_to_4')
    launcher = signed_launcher()
    # Read on the caller's thread: pool workers do not inherit ContextVars.
    # Only the parent's already-validated task, never an inherited raw value.
    from .task import current as task_binding
    bound = task_binding.get()
    task_env = dict(bound.child_env()) if bound is not None else {}
    if not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ParallelRefused('parallel_signed_launcher_unavailable')
    def worker_env():
        env = {k:v for k,v in os.environ.items() if not k.startswith('HAEJO_')}
        env.update(task_env)
        env['HAEJO_HELPER_MODE'] = 'warm'
        return env
    if any(job.window_id is None for job in jobs):
        jobs = plan_windows(jobs, windows or _launcher_windows(launcher, worker_env()),
                            task=bound.task_id if bound is not None else None)
    emit = on_event or (lambda event: None)
    active, lock, cancelled = set(), threading.Lock(), threading.Event()
    def cancel_active():
        cancelled.set()
        with lock:
            processes = tuple(active)
            active.clear()
        for process in processes:
            _stop(process)
    def event(job, state):
        with lock:
            emit({'type':'parallel_job', 'id':job.id, 'target':job.target,
                  'window_id':job.window_id, 'state':state})
    def one(job):
        started = time.monotonic()
        result = {'id':job.id, 'target':job.target, 'window_id':job.window_id,
                  'ok':False, 'effect':'not_started', 'error':'parallel_cancelled',
                  'coordination_elapsed_ms':0, 'helper_pid':None}
        if cancelled.is_set():
            return result
        with tempfile.TemporaryDirectory(prefix='haejo-parallel-') as directory:
            receipt = Path(directory) / 'receipt.json'
            command = [str(launcher), 'session', job.target, '--helper', '--window-id', str(job.window_id),
                       '--receipt', str(receipt)]
            env = worker_env()
            # A worker stays in line for its window for most of the time the
            # batch gives it, and still answers busy (nothing started) 10 s
            # before the coordinator's timeout would end it mid-wait.
            if timeout - 10 > 10:
                env['HAEJO_LEASE_WAIT_SECONDS'] = str(min(timeout - 10, 120))
            process = None
            try:
                with lock:
                    if cancelled.is_set():
                        return result
                    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, text=True, env=env,
                                               start_new_session=True, close_fds=True)
                    active.add(process)
                event(job, 'running')
                process.communicate(job.flow_json + '\n', timeout=timeout)
                try:
                    raw = _read_worker_receipt(receipt)
                except (OSError, ValueError, RecursionError):
                    raw = False
                if raw is not _MISSING_RECEIPT:
                    if (type(raw) is dict and set(raw) == {'schema','ok','effect','error','coordination_elapsed_ms','helper_pid'}
                            and type(raw['schema']) is int and raw['schema'] == 1
                            and type(raw['ok']) is bool
                            and (raw['ok'] == (process.returncode == 0)
                                 or (not raw['ok'] and raw['error'] == 'verification_missing'))
                            and raw['effect'] in ('observed','not_started','unknown')
                            and (raw['error'] is None if raw['ok'] else
                                 isinstance(raw['error'], str) and _CODE.fullmatch(raw['error']))
                            and type(raw['coordination_elapsed_ms']) is int and raw['coordination_elapsed_ms'] >= 0
                            and (raw['helper_pid'] is None or type(raw['helper_pid']) is int and 0 < raw['helper_pid'] <= 0x7fffffff)
                            and (raw['effect'] == 'observed') == raw['ok']):
                        result.update({k:v for k,v in raw.items() if k != 'schema'})
                    else:
                        result.update(effect='unknown', error='parallel_invalid_receipt')
                else:
                    result.update(effect='unknown', error='parallel_cancelled' if cancelled.is_set() else 'parallel_receipt_unavailable')
            except subprocess.TimeoutExpired:
                result.update(effect='unknown', error='parallel_timeout')
            except (OSError, ValueError):
                result.update(effect='unknown' if process is not None else 'not_started', error='parallel_worker_unavailable')
            finally:
                if process is not None:
                    with lock:
                        owns_cleanup = process in active
                        active.discard(process)
                    if owns_cleanup and process.poll() is None:
                        _stop(process)
                    if process.stdin is not None:
                        try:
                            process.stdin.close()
                        except (OSError, ValueError):
                            pass  # A stopped child may have closed its read end.
            result['elapsed_ms'] = round((time.monotonic() - started)*1000)
            event(job, 'verified' if result['ok'] else ('unknown' if result['effect']=='unknown' else 'failed'))
            return result
    with BatchControl(targets=(job.target for job in jobs)) as control:
        pool = ThreadPoolExecutor(max_workers=workers)
        try:
            for job in jobs:
                event(job, 'queued')
            futures = [pool.submit(one, job) for job in jobs]
            while not all(future.done() for future in futures):
                control.pump()
                if control.stopped and not cancelled.is_set():
                    cancel_active()
            results = [future.result() for future in futures]
        except BaseException:
            cancel_active()
            raise
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    return {'type':'parallel_result', 'ok':all(r['ok'] for r in results),
            'cancelled':cancelled.is_set(), 'jobs':results}


def main(args):
    if sys.platform != 'darwin':
        print('parallel is macOS-only'); return 2
    args = list(args)
    timeout, workers = 60, None
    for flag, refusal in (('--timeout', 'parallel_timeout_requires_1_to_600_seconds'),
                          ('--workers', 'parallel_workers_requires_1_to_4')):
        if flag in args:
            i = args.index(flag)
            if args.count(flag) != 1 or i+1 >= len(args) or not args[i+1].isascii() or not args[i+1].isdigit():
                print(refusal); return 2
            if flag == '--timeout':
                timeout = int(args[i+1])
            else:
                workers = int(args[i+1])
            del args[i:i+2]
    files = [v for v in args if v not in ('--helper','--json')]
    if len(files) != 1 or files[0].startswith('-') or args.count('--helper') != 1 or args.count('--json') > 1:
        print('usage: haejo parallel <manifest.json> --helper [--timeout 1..600] [--workers 1..4] [--json]'); return 2
    try:
        with open(files[0], 'rb') as stream:
            data = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(data) > MAX_MANIFEST_BYTES:
            raise ParallelRefused('parallel_manifest_over_budget')
        manifest = json.loads(data)
    except ParallelRefused as exc:
        print(json.dumps(exc.result(), ensure_ascii=False)); return 2
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        refused = ParallelRefused('parallel_invalid_manifest', detail=feedback(exc))
        print(json.dumps(refused.result(), ensure_ascii=False)); return 2
    try:
        events = None if '--json' in args else lambda row: print(json.dumps(row), flush=True)
        result = run_parallel_jobs(manifest, timeout=timeout, on_event=events, workers=workers)
    except ParallelRefused as exc:
        print(json.dumps(exc.result(), ensure_ascii=False)); return 2
    except (OSError, ValueError, TypeError, RecursionError):
        print(json.dumps({'type':'error','error':'parallel_coordinator_failed','effect':'unknown'})); return 1
    print(json.dumps(result)); return 0 if result['ok'] else 1
