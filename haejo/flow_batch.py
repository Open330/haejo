"""Bounded replay of one immutable saved Flow on one signed connection."""
import json
import os
import select
import sys
import time
from pathlib import Path

from .flow import Flow, every_step
from .flow_errors import feedback
from .flow_session import flow_input_mode
from .menu_approval import PENDING_EXIT, enabled as menu_enabled

MAX_REQUEST_BYTES = 65536


class RequestLines:
    def __init__(self, fd, *, platform=None):
        self.fd = fd
        self.buffer = bytearray()
        # select() takes only sockets on Windows; a thread reads the pipe there,
        # as for `session`.
        self._windows = None
        if (platform or sys.platform) == "win32":
            from .flow_session import _windows_reader
            self._windows = _windows_reader(fd)

    def read(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if b'\n' in self.buffer:
                line, tail = self.buffer.split(b'\n', 1)
                if len(line) > MAX_REQUEST_BYTES:
                    raise ValueError('request_over_budget')
                self.buffer = bytearray(tail)
                return line.decode('utf-8')
            if len(self.buffer) > MAX_REQUEST_BYTES:
                raise ValueError('request_over_budget')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('idle_timeout')
            if self._windows is not None:
                try:
                    chunk = self._windows(remaining)
                except TimeoutError:
                    raise TimeoutError('idle_timeout') from None
            elif not select.select([self.fd], [], [], remaining)[0]:
                raise TimeoutError('idle_timeout')
            else:
                chunk = os.read(self.fd, 65536)
            if not chunk:
                if self.buffer:
                    raise ValueError('request_requires_newline')
                return None
            self.buffer.extend(chunk)


class BatchDriver:
    """Preserve the foreground latch across individual ReplayResults."""
    def __init__(self, inner):
        self.inner = inner
        self.activated = False
        self.verified = False
        self.first_observation = False

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def begin_job(self):
        self.first_observation = True

    def observe(self, *args, **kwargs):
        if self.first_observation:
            self.first_observation = False
            if self.verified:
                # The last dispatched action already passed its result check.
                # Still request a new tree; do not reuse an observation ID.
                kwargs['_settle_after_action'] = False
        reply=self.inner.observe(*args, **kwargs)
        if isinstance(reply,dict) and reply.get('activated_target') is True:
            self.activated=True
        return reply

    def wait_until(self, target, predicate, *args, **kwargs):
        reply = self.inner.wait_until(target, predicate, *args, **kwargs)
        if isinstance(reply,dict) and (reply.get('activated_target') is True or
                isinstance(reply.get('last_obs'),dict) and reply['last_obs'].get('activated_target') is True):
            self.activated=True
        if isinstance(reply,dict) and reply.get('type')=='observation' and predicate(reply.get('tree','')):
            self.verified = True
        return reply

    def act(self, *args, **kwargs):
        action=kwargs.get('action',args[2] if len(args)>2 else {})
        if self.activated and action.get('name')!='read':
            return {'type':'error','error':'target_seen_in_front','effect':'not_started'}
        self.verified = False
        reply = self.inner.act(*args, **kwargs)
        if isinstance(reply, dict) and reply.get('activated_target') is True:
            self.activated = True
        return reply


def _emit_batch_result(emit, result, state=None):
    if state is not None:
        result['run_outcome'] = state.snapshot()
    emit('HAEJO_BATCH_RESULT ' + json.dumps(result,separators=(',',':')))


def _emit_unstarted_row(emit, number, code, state, reason):
    if state is not None:
        state.set('not_started', 'not_started', reason)
        _emit_batch_result(emit, {'job': number, 'exit': code, 'failed_step': None,
                                  'remaining_steps': None, 'next': None}, state)


def run_batch(args, *, make_driver, run_flow, stdin, emit, load_recipe=None):
    from .auto_repair import parse_options, RepairRefused
    try:args,auto_repair=parse_options(args)
    except RepairRefused as exc:
        emit(str(exc));return 2
    if args.count('--row-outcomes') > 1:
        emit('batch_invalid_option: --row-outcomes');return 2
    row_outcomes = '--row-outcomes' in args
    if row_outcomes and auto_repair is not None:
        emit('batch_invalid_option: --row-outcomes requires single-attempt rows without --auto-repair');return 2
    timeout, maximum = 90, 10
    repair_path = None
    # `--yes` is the user's approval of these rows: confirmation steps run for
    # every job instead of stopping the batch at the first one.
    if args.count('--yes') > 1:
        emit('batch_invalid_option: --yes');return 2
    approved = '--yes' in args
    if approved:args = [a for a in args if a != '--yes']
    if '--repair-packet' in args:
        i = args.index('--repair-packet')
        if (args.count('--repair-packet') != 1 or i+1 >= len(args)
                or not os.path.isabs(args[i+1]) or os.path.lexists(args[i+1])
                or not Path(args[i+1]).parent.is_dir()):
            emit('repair_packet: use one absolute new output path in an existing directory');return 2
        repair_path = args[i+1];del args[i:i+2]
    for flag, low, high in (('--idle-timeout',1,600),('--max-jobs',1,1000)):
        if flag in args:
            i=args.index(flag)
            if args.count(flag)!=1 or i+1>=len(args) or not args[i+1].isdigit() or not low<=int(args[i+1])<=high:
                emit('batch_invalid_limit: '+flag);return 2
            value=int(args[i+1]);del args[i:i+2]
            if flag=='--idle-timeout':timeout=value
            else:maximum=value
    # Windows has no signed helper: there UI Automation runs in this process,
    # so --helper is refused, as for `session`; on macOS it is required.
    helper = [] if sys.platform == "win32" else ['--helper']
    files=[v for v in args if v not in ('--helper','--timings','--row-outcomes')]
    if len(files)!=1 or files[0].startswith('-') or args.count('--helper')!=len(helper) or args.count('--timings')>1:
        usage = ('usage: batch <flow.json | saved name> [--yes] [--row-outcomes] [--max-jobs 1..1000] [--idle-timeout 1..600] [--timings] [--repair-packet /absolute/new.json]'
                 if not helper else
                 'usage: batch <flow.json | saved name> --helper [--yes] [--row-outcomes] [--max-jobs 1..1000] [--idle-timeout 1..600] [--timings] [--repair-packet /absolute/new.json]')
        emit(usage);return 2
    try:
        # A saved name repeats the recipe `haejo replay <name>` runs, so going
        # from one replay to many needs no exported file. A path stays a path.
        is_name = load_recipe is not None and os.sep not in files[0] and not files[0].endswith('.json')
        recipe=load_recipe(files[0]) if is_name else Flow.from_json(Path(files[0]).read_text(encoding='utf-8'))
    except (OSError,ValueError,TypeError,KeyError,RecursionError) as exc:
        emit('invalid_flow: '+feedback(exc));return 2
    if recipe.target.startswith('ios:'):
        emit(json.dumps({'type':'error','error':'ios_bridge_not_configured',
                         'effect':'not_started'},separators=(',',':')))
        return 2
    if '{{' in recipe.target or any(s.action in ('decide','visual') for s in every_step(recipe.steps)):
        emit('batch_requires_fixed_target_deterministic_flow; use run');return 2
    driver=None;completed=0;started=time.monotonic()
    from .execution_summary import interruption_summary
    if row_outcomes:
        from .execution_summary import RunOutcomeState
    try:
        driver=BatchDriver(make_driver(list(helper)))
        with flow_input_mode(stdin.fileno()):
            reader=RequestLines(stdin.fileno())
            emit('HAEJO_BATCH_READY '+json.dumps({'target':recipe.target,'max_jobs':maximum},separators=(',',':')))
            for number in range(1,maximum+1):
                state = None
                try:
                    line=reader.read(timeout)
                    if line is None:
                        return 0 if completed else 2
                    if row_outcomes:
                        state = RunOutcomeState()
                    record=json.loads(line)
                    if (not isinstance(record,dict) or set(record)!={'params'} or not isinstance(record['params'],dict)
                            or not all(isinstance(k,str) and isinstance(v,str) for k,v in record['params'].items())):
                        raise ValueError('request_shape')
                    bound=recipe.bind(**record['params'])
                except (ValueError,TypeError,KeyError,ArithmeticError,TimeoutError,RecursionError):
                    emit('HAEJO_BATCH_STOP invalid_request_or_parameters; use one {"params":{"name":"value"}} JSON line; no request was replayed')
                    _emit_unstarted_row(emit, number, 2, state, 'invalid_parameters')
                    return 2
                if bound.target!=recipe.target:
                    emit('HAEJO_BATCH_STOP target_mismatch')
                    _emit_unstarted_row(emit, number, 2, state, 'preflight_failed')
                    return 2
                if recipe.window and number>1:
                    # A connection stays pinned to the window it first scoped.
                    # The window this selector names is usually a new one each
                    # job (a popup opened per item), so each job gets a fresh
                    # connection and resolves the selector again.
                    try:
                        driver.close()
                        driver=None
                        driver=BatchDriver(make_driver(list(helper)))
                    except Exception:
                        if state is None:
                            raise
                        emit('HAEJO_BATCH_STOP connection_failed; no request was replayed')
                        _emit_unstarted_row(emit, number, 1, state, 'preflight_failed')
                        return 1
                flags=[*helper,'--think','0','--no-indicator',*(['--yes'] if approved else [])]
                if '--timings' in args:flags.append('--timings')
                if repair_path is not None:
                    flags.extend(['--repair-packet', repair_path])
                driver.begin_job()
                run_started=time.monotonic()
                calls_before=auto_repair.calls if auto_repair is not None else 0
                replayed=[]
                def checked_run_flow(*positional,**options):
                    offset=0 if auto_repair is None else len(bound.steps)-len(positional[0].steps)
                    replayed.append((None,offset))
                    previous=options.get('_result_observer')
                    def observe_result(result):
                        replayed[-1]=(result,offset)
                        if previous is not None:previous(result)
                    if state is not None:
                        options['_run_state'] = state
                    if number>1:
                        options['_earlier_input'] = True
                    return run_flow(*positional,**dict(options,_result_observer=observe_result))
                def summary():
                    result,offset=replayed[-1] if replayed else (None,0)
                    return interruption_summary(result,len(bound.steps),step_offset=offset,failed=True)
                try:
                    if auto_repair is None:
                        code=checked_run_flow(bound,flags,_driver=driver,_confirm=None if menu_enabled() else (lambda description:approved))
                    else:
                        code,learned=auto_repair.run(recipe,record['params'],flags,
                            driver=driver,run_flow=checked_run_flow,emit=emit,
                            **({'earlier_input':True} if number>1 else {}))
                        if code==0:recipe=learned
                except Exception:
                    # Transport/unknown completion is not a retry instruction.
                    emit('HAEJO_BATCH_STOP runtime_error; inspect current state, do not resend')
                    _emit_batch_result(emit, {'job':number,'exit':1, **summary()}, state)
                    return 1
                if type(code) is not int or code not in (0,1,2,3,PENDING_EXIT):
                    emit('HAEJO_BATCH_STOP invalid_runtime_result')
                    if state is not None:
                        _emit_batch_result(emit, {'job':number,'exit':1, **summary()}, state)
                    return 1
                result = {'job':number,'exit':code,
                    'seconds':round(time.monotonic()-run_started,6),
                    'model_requests':auto_repair.calls-calls_before if auto_repair is not None else 0}
                if code == 0 and state is not None and state.snapshot()['outcome'] in ('unknown', 'dispatched_unknown'):
                    result.update(exit=1, failed_step=None, remaining_steps=None,
                                  next={'action': 'inspect_receiving_state', 'automatic_resume': False})
                    _emit_batch_result(emit, result, state)
                    emit('HAEJO_BATCH_STOP uncertain_completion; inspect current state, do not resend')
                    return 1
                result.update(summary() if code else
                              {'failed_step':None,'remaining_steps':0,'next':None})
                if code == PENDING_EXIT:
                    result['next'] = {'action':'review_approval','automatic_resume':False}
                elif code != 0 and repair_path is not None and Path(repair_path).is_file():
                    result['repair_packet'] = repair_path
                _emit_batch_result(emit, result, state)
                if code!=0:return code
                completed+=1
                if driver.activated:
                    emit('HAEJO_BATCH_STOP activation_observed; completed job recorded, next job not started');return 1
            return 0
    finally:
        if driver is not None:driver.close()
        emit('HAEJO_BATCH_DONE '+json.dumps({'completed':completed,'seconds':round(time.monotonic()-started,6)},separators=(',',':')))
