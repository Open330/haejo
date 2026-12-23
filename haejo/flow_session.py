"""One signed connection: observe, accept one bounded flow, replay, exit."""
import json
import shlex
import os
import select
import sys
import time
from contextlib import contextmanager

from .access_log import current as current_log, record_failure
from .flow import Flow, Step, every_step, literal_step


MAX_FLOW_BYTES = 1024 * 1024
MAX_OBSERVATION_PAGES = 8


@contextmanager
def flow_input_mode(fd):
    original = None
    # Windows consoles have no termios; their line mode already delivers
    # one whole line, which is all a session reads.
    if os.isatty(fd) and sys.platform != "win32":
        import termios
        original = termios.tcgetattr(fd)
        settings = list(original)
        settings[6] = list(original[6])
        settings[3] &= ~(termios.ICANON | termios.ECHO)
        settings[6][termios.VMIN] = 1
        settings[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, settings)
    try:
        yield
    finally:
        if original is not None:
            termios.tcsetattr(fd, termios.TCSANOW, original)


def _windows_reader(fd, *, depth=2):
    """select() takes only sockets on Windows, so one thread reads the pipe.

    The queue holds at most `depth` chunks: while a long batch job runs, the
    thread waits instead of reading the rest of stdin into memory.
    """
    import queue
    import threading
    chunks = queue.Queue(maxsize=depth)

    def pump():
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                chunk = b''
            chunks.put(chunk)
            if not chunk:
                return
    threading.Thread(target=pump, daemon=True).start()

    def read(remaining):
        try:
            return chunks.get(timeout=remaining)
        except queue.Empty:
            raise TimeoutError('session_idle_timeout') from None
    read.queue = chunks   # for tests: bounded backlog
    return read


def read_flow_line(fd, timeout, *, platform=None, reader=None):
    deadline = time.monotonic() + timeout
    data = bytearray()
    windows = (platform or sys.platform) == "win32"
    if windows and reader is None:
        reader = _windows_reader(fd)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('session_idle_timeout')
        if windows:
            chunk = reader(remaining)
            if len(data) + len(chunk) > MAX_FLOW_BYTES + 1:
                chunk = chunk[:MAX_FLOW_BYTES + 1 - len(data)]
        elif not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError('session_idle_timeout')
        else:
            chunk = os.read(fd, min(65536, MAX_FLOW_BYTES + 1 - len(data)))
        if not chunk:
            raise ValueError('session_input_closed')
        data.extend(chunk)
        if len(data) > MAX_FLOW_BYTES:
            raise ValueError('session_flow_over_budget')
        if b'\n' in data:
            line, tail = data.split(b'\n', 1)
            if tail.strip():
                raise ValueError('session_accepts_one_flow')
            return line.decode('utf-8')


def decode_session_flow(raw, target, document=None, *, steps=False):
    """Expand optional bound steps; keep full Flow and pinned-edit semantics."""
    payload = json.loads(raw)
    if steps and isinstance(payload, dict) and set(payload) == {'steps'}:
        from .command_help import session_defaults
        payload = {**session_defaults(target, document), **payload}
        raw = json.dumps(payload, ensure_ascii=False)
    single_edit = isinstance(payload, dict) and ('set_value' in payload or 'check_value' in payload)
    if single_edit:
        from .flow_errors import FlowFieldError
        if document is None:
            raise FlowFieldError('edit requires document session', 'set_value',
                                 'Use a full Flow, or a session with --document for a single edit step.')
        allowed = (set(Step.__dataclass_fields__) - {'action', 'params'}) | {'set_value', 'check_value'}
        if set(payload) - allowed:
            raise FlowFieldError('mixed edit and Flow header', 'set_value',
                                 'Send one edit step without Flow header fields, or a full Flow.')
        payload = {'schema': 2, 'name': 'document-edit', 'target': target,
                   'selector_defaults': {'role': 'TextArea', 'identifier': 'First Text View',
                                         'ancestor': document},
                   'safety_defaults': {'effects': ['read'], 'reversibility': 'reversible',
                                       'resource': {'object_type': 'document', 'scope': 'item'}},
                   'steps': [payload]}
        raw = json.dumps(payload, ensure_ascii=False)
    flow = Flow.from_json(raw, strict_checks=True)
    if single_edit:
        # A step-only message has no parameter namespace. Its supplied text,
        # selectors and evidence are literal data, including {{template}} text.
        flow.steps = [literal_step(step) for step in flow.steps]
    return flow


def read_session_flow(fd, timeout, emit, *, prepare=None, observe_next=None, find_observation=None,
                      observation_region=None, metrics=None, decode=None, allow_saved_flow_handoff=False):
    """Repair interactive schema errors before dispatch on the same connection."""
    deadline = time.monotonic() + timeout
    reader = (_CHAIN_READER.get(fd) or _windows_reader(fd)) if sys.platform == 'win32' else None
    while True:
        # Framing, EOF and budget errors are terminal; only a complete JSON line
        # rejected by Flow parsing can be corrected without starting over.
        raw = read_flow_line(fd, max(0, deadline - time.monotonic()), reader=reader)
        counted = False
        try:
            if allow_saved_flow_handoff or observe_next is not None or find_observation is not None or observation_region is not None:
                command = json.loads(raw)
                if (allow_saved_flow_handoff and isinstance(command, dict)
                        and set(command) == {'end_for_saved_flow'} and command['end_for_saved_flow'] is True):
                    return None, None
                if isinstance(command, dict) and 'observe_next' in command:
                    if (set(command) != {'observe_next'} or command['observe_next'] is not True
                            or observe_next is None):
                        from .flow_errors import FlowFieldError
                        raise FlowFieldError('invalid_observation_request', 'observe_next',
                                             'Send only {"observe_next":true}; send the Flow separately.')
                    observe_next()
                    continue
                if isinstance(command, dict) and 'find_in_observation' in command:
                    from .protocol import reveal_problem
                    from .flow_errors import FlowFieldError
                    label = command['find_in_observation']
                    if (set(command) != {'find_in_observation'} or not isinstance(label, str)
                            or reveal_problem([label]) or find_observation is None):
                        raise FlowFieldError('invalid_observation_lookup', 'find_in_observation',
                                             'Send one exact label as text, without a Flow or other commands.')
                    find_observation(label)
                    continue
                if isinstance(command, dict) and 'observation_region' in command:
                    from .flow_errors import FlowFieldError
                    index = command['observation_region']
                    if (set(command) != {'observation_region'} or observation_region is None
                            or (index is not None and (type(index) is not int or index < 0))):
                        raise FlowFieldError('invalid_observation_region', 'observation_region',
                                             'Send one displayed region index or null on its own.')
                    observation_region(index)
                    continue
            if metrics is not None:
                metrics['flow_input_attempts'] = metrics.get('flow_input_attempts', 0) + 1
                metrics['flow_input_utf8_bytes'] = metrics.get('flow_input_utf8_bytes', 0) + len(raw.encode('utf-8'))
                counted = True
            flow = decode(raw) if decode is not None else Flow.from_json(raw, strict_checks=True)
            return prepare(flow) if prepare is not None else flow
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            if metrics is not None and not counted:
                metrics['flow_input_attempts'] = metrics.get('flow_input_attempts', 0) + 1
                metrics['flow_input_utf8_bytes'] = metrics.get('flow_input_utf8_bytes', 0) + len(raw.encode('utf-8'))
            if not os.isatty(fd):
                raise
            from .flow_errors import feedback
            if metrics is not None:
                metrics['flow_input_corrections'] = metrics.get('flow_input_corrections', 0) + 1
            record_failure('session_invalid_flow', 'load')
            emit('session_invalid_flow: ' + feedback(exc))
            emit('HAEJO_SESSION_READY correct the JSON on this same session; no UI input was sent. The original input deadline still applies.')


def _only_reads(flow):
    steps = every_step(flow.steps)
    return bool(steps) and all(step.action in ('read', 'wait_until') for step in steps)


def _answered_nothing(flow, result):
    """An `answers` read of a read-only stage finished without any value.

    An optional or empty capture, a check that binds to empty text and a
    skipped read all succeed; only the finished run can tell."""
    if not _only_reads(flow):
        return False
    reported = {row.get('step') for row in result.log
                if row.get('status') == 'ok' and 'branch' not in row
                and (row.get('verified') or row.get('captured') or row.get('result'))}
    return any(step.action == 'read' and step.answers and index not in reported
               for index, step in enumerate(flow.steps))


def _require_reported_read(flow):
    """Refuse a read-only stage that would hand the next app nothing.

    `answers` only marks which checked value is the answer. A read without a
    check or capture succeeds, prints no value and can never be verified, so
    say so before it runs, while the author can still correct the line."""
    steps = every_step(flow.steps)
    if not _only_reads(flow):
        return

    def reports(step):      # an empty `expect` is no check to the engine
        return bool(step.captures or step.postcondition is not None or step.expect or step.until is not None)
    # Another step's check says nothing about the value this one calls the answer.
    empty = next((i for i, step in enumerate(steps)
                  if step.action == 'read' and step.answers and not reports(step)), None)
    if empty is None:
        if any(step.action == 'wait_until' or reports(step) for step in steps):
            return
        empty = len(steps) - 1
    from .flow_errors import FlowFieldError
    raise FlowFieldError('session_read_reports_nothing', 'steps[' + str(empty) + ']',
                         'This read returns no value for the next app to use; answers:true alone reports nothing. '
                         'To return the value add "captures":[{"name":"result","field":{"identifier":"<observed field>"},'
                         '"attribute":"Value"}], or add a postcondition with equals to check it.')


def prepare_session_flow(flow, target, window=None):
    from .flow_errors import FlowFieldError
    if flow.target != target:
        raise FlowFieldError('session_target_mismatch', 'target', 'Match the target of this session.')
    # The session already chose its window; a saved Flow keeps the selector
    # (never the live ID) so a replay finds the same kind of window again.
    if isinstance(window, dict):
        if flow.window is None:
            flow.window = dict(window)
        elif flow.window != window:
            raise FlowFieldError('session_window_mismatch', 'window',
                                 'Use the same selector as this session\'s --window-match, or omit "window".')
    elif flow.window is not None:
        raise FlowFieldError('session_window_mismatch', 'window',
                             'Start this session with --window-match matching "window", or omit it.')
    if any(step.action in ('decide', 'visual') for step in every_step(flow.steps)):
        raise FlowFieldError('session_requires_deterministic_flow', 'steps', 'Use deterministic steps here; use run for model judgment.')
    template = flow.to_json(compact=True)
    if flow.params or flow.tables or flow.derived:
        try:
            flow = flow.bind()
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            raise FlowFieldError('session_invalid_parameters', 'params',
                                 'Provide defaults for every {{name}}; session accepts no -p flags.') from exc
    if flow.target != target:
        raise FlowFieldError('session_target_mismatch', 'target', 'Bound parameters must keep the session target.')
    from .flow_errors import contract_field_error
    for index, step in enumerate(every_step(flow.steps)):
        if step.safety is not None:
            problem = contract_field_error(step.safety, 'steps['+str(index)+'].safety')
            if problem is not None:
                raise problem
    return flow, template


_OUTCOME_RECEIPT = '--outcome-receipt'
OUTCOME_RECEIPT_USAGE = ('session_outcome_receipt: use --outcome-receipt /absolute/private/new.json '
                         'with one app-wide --guide --steps session')
_OUTCOME_EXCLUDED = {'--then', '--receipt', '--save', '--document', '--window-id', '--window-match',
                     '--reuse-guide', '--journal-dir', '--'}
_OUTCOME_OPERANDS = {'--idle-timeout', '--task', '--goal', '--detail', '--why'}


def outcome_receipt_requested(args):
    return any(arg == _OUTCOME_RECEIPT or arg.startswith(_OUTCOME_RECEIPT + '=') for arg in args)


def outcome_receipt_index(args):
    """Validate the option pair before task/journal parsers can remove words."""
    if (sys.platform == 'win32' or args.count(_OUTCOME_RECEIPT) != 1
            or any(arg.split('=', 1)[0] in _OUTCOME_EXCLUDED or arg.startswith(_OUTCOME_RECEIPT + '=')
                   for arg in args)):
        return None
    for required in ('--helper', '--guide', '--steps'):
        if args.count(required) != 1:
            return None
        position = args.index(required)
        if position and args[position - 1] in _OUTCOME_OPERANDS:
            return None
    index = args.index(_OUTCOME_RECEIPT)
    if (index == 0 or index + 1 >= len(args) or args[index - 1] in _OUTCOME_OPERANDS
            or not os.path.isabs(args[index + 1]) or '\0' in args[index + 1]):
        return None
    return index


def run_session(args, *, make_driver, run_flow, stdin, emit):
    """Optionally publish the guided outcome or an existing coordinator receipt."""
    args = list(args)
    if outcome_receipt_requested(args):
        index = outcome_receipt_index(args)
        if index is None:
            emit(OUTCOME_RECEIPT_USAGE)
            return 2
        from .execution_summary import GuidedSessionOutcomeReceipt
        try:
            outcome_receipt = GuidedSessionOutcomeReceipt(args[index + 1])
        except (OSError, ValueError):
            emit(OUTCOME_RECEIPT_USAGE)
            return 2
        del args[index:index + 2]
        try:
            code = _run_session(args, make_driver=make_driver, run_flow=run_flow, stdin=stdin, emit=emit,
                                outcome_receipt=outcome_receipt)
            try:
                outcome_receipt.publish()
            except OSError:
                # The command's original result still holds. The caller treats
                # a missing receipt as uncertain and inspects before resending.
                pass
            return code
        finally:
            outcome_receipt.close()
    if '--receipt' not in args:
        return _run_session(args, make_driver=make_driver, run_flow=run_flow, stdin=stdin, emit=emit)
    i = args.index('--receipt')
    if (args.count('--receipt') != 1 or i+1 >= len(args)
            or '\0' in args[i+1] or not os.path.isabs(args[i+1]) or os.path.lexists(args[i+1])
            or not os.path.isdir(os.path.dirname(args[i+1]))):
        emit('session_receipt: use one absolute new path in an existing directory'); return 2
    path = args[i+1]; del args[i:i+2]
    from .parallel_run import SessionReceipt
    from .storage import write_private
    receipt = SessionReceipt(chained='--then' in args)
    def driver_factory(flags):
        return receipt.wrap(make_driver(flags))
    def replay_flow(*positional, **kwargs):
        from .execution_summary import RunOutcomeState
        state = kwargs.get('_run_state')
        if state is None:
            state = RunOutcomeState()
        receipt.state = state
        previous = kwargs.get('_result_observer')
        def observed(result):
            receipt.replayed = result
            if previous is not None:
                previous(result)
        return run_flow(*positional, **dict(kwargs, _result_observer=observed, _run_state=state))
    try:
        code = _run_session(args, make_driver=driver_factory, run_flow=replay_flow, stdin=stdin, emit=emit)
    except BaseException as exc:
        from .helper import HelperLeaseRefused, HelperUnavailable
        if isinstance(exc, HelperLeaseRefused):
            receipt.note(exc.result())
        elif isinstance(exc, HelperUnavailable):
            receipt.error = 'helper_unavailable'
        try:
            write_private(path, json.dumps(receipt.summary(1)), overwrite=False)
        except OSError:
            pass
        raise
    try:
        write_private(path, json.dumps(receipt.summary(code)), overwrite=False)
    except OSError:
        emit('session_receipt_write_failed: inspect the task before replaying'); return 1
    return code


MAX_CHAINED_APPS = 4
# Chained apps read their Flows from one stdin. On Windows a reader is a thread
# blocked on that pipe, so the chain owns one reader for every app; a second
# would race the first for the next app's line.
_CHAIN_READER = {}
_INHERITED = ('--helper', '--timings', '--guide', '--steps', '--overview')
_CHECKED_CHAIN_FLAGS = frozenset(('--helper', '--guide', '--steps'))
_SCOPED_CHAIN_FLAGS = frozenset(('--document', '--window-id', '--window-match', '--save', '--reuse-guide'))


def _run_session(args, *, make_driver, run_flow, stdin, emit, outcome_receipt=None):
    """One app, or several in order with `--then <bundle-id> [its options]`.

    A guided app-wide source needs a checked result before the next app's
    guide and observation. Each app has its own target, replay and checks."""
    args = list(args)
    if '--then' not in args:
        return _run_one_session(args, make_driver=make_driver, run_flow=run_flow, stdin=stdin, emit=emit,
                                outcome_receipt=outcome_receipt)
    segments, current = [], []
    for value in args:
        if value == '--then':
            segments.append(current); current = []
        else:
            current.append(value)
    segments.append(current)
    if len(segments) > MAX_CHAINED_APPS or any(not seg or seg[0].startswith('-') for seg in segments[1:]):
        emit('session_then: use --then <bundle-id> [--document /absolute/path] after the first app, up to '
             + str(MAX_CHAINED_APPS) + ' apps'); return 2
    inherited = [flag for flag in _INHERITED if flag in segments[0]]
    # The signed launcher hands this process one helper channel; every app in
    # the chain uses it, and it closes once at the end.
    shared = {}

    class _Kept:
        def __init__(self, inner):
            self._inner = inner
        def __getattr__(self, name):
            return getattr(self._inner, name)
        def close(self):
            pass

    def kept_driver(flags):
        key = tuple(flags)
        if key not in shared:
            shared[key] = make_driver(flags)
        return _Kept(shared[key])

    def end_app():
        # The next app starts unpinned: the previous app's window scope and
        # leases end with it, exactly as if its own command had ended.
        for driver in shared.values():
            if getattr(driver, '_window_scope', None) is None:
                continue
            release = getattr(driver, 'release_targets', None)
            try:
                if callable(release):
                    release()
            except Exception:
                pass
            if getattr(driver, '_window_scope', None) is not None:
                return False
        return True

    def stop(index, segment, completed, *, inspect=False, unsent=False):
        later = segments[index + 1:]
        emit('HAEJO_SESSION_STOPPED later apps not started: ' + ', '.join(seg[0] for seg in later))
        if unsent:
            emit('session_then: this app\'s Flow did not run and no UI input was sent. '
                 'Correct the problem above, then start again from ' + segment[0] + '.')
            return
        if inspect:
            emit('session_then: inspect the receiving state before continuing. Do not resend an uncertain stage.')
            return
        later = [later[0] + [flag for flag in inherited if flag not in later[0]]] + later[1:]
        if completed:
            emit('HAEJO_SESSION_RESUME ' + segment[0] + ' already finished its task; continue with the next app: '
                 'haejo session ' + ' --then '.join(shlex.join(seg) for seg in later))
        else:
            emit('HAEJO_SESSION_RESUME after handling the failure above, continue from this app: haejo session '
                 + ' --then '.join(shlex.join(seg) for seg in [segment] + segments[index + 1:]))

    fd = None
    try:
        fd = stdin.fileno()
    except Exception:
        pass
    if sys.platform == 'win32' and fd is not None:
        _CHAIN_READER[fd] = _windows_reader(fd)
    result = 0
    try:
        for index, segment in enumerate(segments):
            if index:
                segment = segment + [flag for flag in inherited if flag not in segment]
                emit('HAEJO_SESSION_NEXT ' + segment[0] + ' (' + str(index + 1) + '/' + str(len(segments)) + ')')
            has_later = index + 1 < len(segments)
            flags = set(segment)
            checked_transition = (has_later and sys.platform != 'win32' and _CHECKED_CHAIN_FLAGS <= flags
                                  and _SCOPED_CHAIN_FLAGS.isdisjoint(flags))
            transition_state = None
            if checked_transition:
                from .execution_summary import RunOutcomeState
                transition_state = RunOutcomeState()
            saved = []

            def watch(line, saved=saved):
                # A save failure comes after the app's task already ran.
                if isinstance(line, str) and line.startswith('session_save_failed'):
                    saved.append(line)
                emit(line)
            # Saved-Flow discovery is for one app-wide session; a chain carries
            # its values from app to app and keeps authoring its own Flows.
            try:
                result = _run_one_session(segment, make_driver=kept_driver, run_flow=run_flow, stdin=stdin, emit=watch,
                                          discover=False, transition_state=transition_state, earlier_input=index > 0)
            except (Exception, KeyboardInterrupt):
                if checked_transition:
                    try:
                        stop(index, segment, False, inspect=True)
                    except OSError:
                        pass       # The original exception still owns the exit.
                raise
            if checked_transition and (type(result) is not int
                                       or (result == 0 and transition_state.snapshot()['outcome'] != 'verified')):
                record_failure('session_transition_unverified', 'verify')
                stop(index, segment, False, inspect=True)
                return 1
            if result != 0:
                if has_later:
                    stop(index, segment, bool(saved), inspect=checked_transition,
                         unsent=(checked_transition
                                 and transition_state.snapshot().get('reason') == 'invalid_flow'))
                return result
            if has_later and not end_app():
                emit('session_then: the previous app\'s window pin could not be released')
                stop(index, segment, True, inspect=checked_transition)
                return 1
        return result
    finally:
        _CHAIN_READER.pop(fd, None)
        for driver in shared.values():
            driver.close()


def _emit_saved_flows(target, emit):
    """Name saved Flows for exactly this app after an app-wide guide.

    Read only: no driver call, no model call, and nothing is created. Any
    failure leaves the session exactly as it was without the line."""
    try:
        from .flow_library import discover_for_target
        found = discover_for_target(target)
    except Exception:
        return False
    if not found:
        return False
    found['guidance'] = (
        'Inspect a suitable candidate with `haejo flows show <name> --json` while this session is open. '
        'Require ok=true in both the result and its flow, an exact target match, the same content_sha256 '
        'as the suggestion, and an absolute file path. Inspect flow.schema and flow.params for inputs and defaults. '
        'Plan a literal -p name=value for every changed input the person requested. '
        'Use saved defaults only when clearly intended. Quote each name=value as one shell argument. '
        'Keep flow.literal_params fixed. Use the credential flow for secrets and keep them out of command arguments. '
        'If the recipe and inputs fit, send {"end_for_saved_flow":true} on its own line. '
        'After the session closes, use `haejo run <quoted flow.path> --flow-sha256 <content_sha256> '
        '--strict-params --helper --think 0`. '
        'Continue under the ID from HAEJO_TASK_CONTINUE when present, with --finish-task on the final UI command. '
        'Include the required -p arguments. If the recipe or inputs are unsuitable, send the usual Flow or compact steps '
        'line on this session.'
    )
    emit('HAEJO_SAVED_FLOWS ' + json.dumps(found, ensure_ascii=False, separators=(',', ':')))
    return True


def _run_one_session(args, *, make_driver, run_flow, stdin, emit, discover=True, outcome_receipt=None,
                     transition_state=None, earlier_input=False):
    args = list(args)
    # Windows has no signed helper: the session drives UI Automation in this
    # process, so --helper is refused there and required on macOS.
    windows = sys.platform == "win32"
    helper = [] if windows else ['--helper']
    usage = ('usage: session <app.exe | pid:N> [--guide] [--steps] [--overview] [--timings] [--idle-timeout 1..600]' if windows
             else 'usage: session <bundle-id> --helper [--document /absolute/path] [--guide] [--steps] [--overview] [--timings] [--idle-timeout 1..600] [--then <bundle-id> [--document /absolute/path]]')
    from .window_scope import take_window_arg, bind_window
    try:args,window_id=take_window_arg(args)
    except ValueError as error:emit(str(error));return 2
    if windows and window_id is not None:emit('window_scope_unavailable');return 2
    bound_steps = '--steps' in args
    if bound_steps:
        if args.count('--steps') != 1:
            emit('session_steps: use --steps once'); return 2
        args.remove('--steps')
    timeout = 90
    save_path = None
    document = None
    if '--document' in args:
        index = args.index('--document')
        if (windows or args.count('--document') != 1 or index+1 >= len(args)
                or not os.path.isabs(args[index+1]) or '\0' in args[index+1]):
            emit('session_document: --document needs one absolute TextEdit path');return 2
        document = args[index+1];del args[index:index+2]
    if '--save' in args:
        index = args.index('--save')
        if args.count('--save') != 1 or index+1 >= len(args) or args[index+1].startswith('-'):
            emit('session_save: --save needs one absolute new path');return 2
        save_path = args[index+1];del args[index:index+2]
        if not os.path.isabs(save_path) or os.path.lexists(save_path) or not os.path.isdir(os.path.dirname(save_path)):
            emit('session_save: use an absolute new path in an existing directory');return 2
    if '--idle-timeout' in args:
        index = args.index('--idle-timeout')
        if args.count('--idle-timeout') != 1 or index + 1 >= len(args):
            emit(usage)
            return 2
        value = args[index + 1]
        if not value.isdigit() or not 1 <= int(value) <= 600:
            emit('session_invalid_idle_timeout')
            return 2
        timeout = int(value)
        del args[index:index + 2]
    targets = [value for value in args if value not in ('--helper', '--timings', '--guide', '--reuse-guide', '--overview')]
    if (len(targets) != 1 or targets[0].startswith('-') or args.count('--helper') != len(helper)
            or args.count('--timings') > 1 or args.count('--guide') > 1 or args.count('--reuse-guide') > 1
            or args.count('--overview') > 1):
        emit(usage)
        return 2
    target = targets[0]
    if document is not None and target != 'com.apple.TextEdit':
        emit('document_scope_unavailable: --document requires com.apple.TextEdit');return 2
    driver = None
    ordinary_guide = (discover and not windows and '--guide' in args and '--reuse-guide' not in args
                      and window_id is None and document is None and save_path is None)
    bound_window_id = None
    started = time.monotonic()
    timing = {}
    try:
        driver = make_driver(list(helper))
        if window_id is not None:
            problem=bind_window(driver,target,window_id)
            if problem is not None:emit(json.dumps(problem,ensure_ascii=False));return 1
            scope=getattr(driver,'_window_scope',None)
            bound_window_id=scope[1] if isinstance(scope,tuple) else None
        if document is not None:
            from .document_scope import DocumentScopedDriver, DocumentScopeUnavailable
            try:
                driver = DocumentScopedDriver(driver, target, document)
            except DocumentScopeUnavailable as exc:
                from .pin_diagnostic import format_pin_diagnostic
                diagnostic = format_pin_diagnostic(exc.pin_reason)
                if diagnostic is not None:emit(diagnostic)
                emit('document_scope_unavailable: ' + str(exc));return 1
        observation = driver.observe(target, 'tree_full')
        timing['observation_ready_seconds'] = time.monotonic() - started
        if observation.get('type') != 'observation':
            emit(json.dumps(observation, ensure_ascii=False))
            return 1
        continuation_pages = 0
        region_requests = 0
        regions = {}

        def show_observation(*, mode='overview', region=None, include_saved_flows=False):
            nonlocal regions
            from .observation_paging import observation_regions, observation_view
            # The live cursor belongs to this connection; authors see only
            # whether there are more candidates, never a reusable native token.
            hidden = set()
            if '--timings' not in args:
                hidden.update(('observation_timing_ms', 'observation_metrics',
                               'window_listing_diagnostic', 'coordination_elapsed_ms'))
            more = bool(observation.get('next_observation_cursor'))
            if '--overview' in args and mode == 'overview':
                regions = {item.index: item for item in observation_regions(observation['tree'])}
            visible = observation_view({key: value for key, value in observation.items() if key not in hidden},
                                       regions=regions.values() if mode == 'overview' else None, region=region)
            emit(json.dumps(visible, ensure_ascii=False, separators=(',', ':')))
            if regions and mode != 'full':
                emit('HAEJO_OBSERVATION_REGIONS send {"observation_region":<displayed index>} for one region, '
                     'or {"observation_region":null} for the full current observation page. No UI input is sent.')
            if more:
                lookup = (' If the exact name is known, send {"find_in_observation":"exact label"} instead.'
                          if 'observe.reveal' in getattr(driver, 'capabilities', ()) else '')
                emit('HAEJO_OBSERVATION_MORE send {"observe_next":true} to inspect omitted candidates on this session; no UI input is sent.' + lookup)
            if mode == 'overview' and not more and window_id is None and document is None:
                # Waiting for the author's JSON can take a minute. Holding the
                # app meanwhile turned every other observe/capture on it into
                # a 10 s target_busy (2026-11-05/06). The replay observes again
                # on this connection, so nothing stale is acted on.
                release = getattr(driver, 'release_targets', None)
                if callable(release) and 'session.release_targets' in getattr(driver, 'capabilities', ()):
                    try:
                        release()
                    except Exception:
                        pass
            offered_saved_flows = include_saved_flows and _emit_saved_flows(target, emit)
            emit('HAEJO_SESSION_READY send one compact Flow JSON line, then newline; target=' + target)
            return offered_saved_flows

        def show_region(index):
            nonlocal region_requests
            from .flow_errors import FlowFieldError
            if region_requests >= MAX_OBSERVATION_PAGES:
                raise FlowFieldError('observation_region_limit', 'observation_region',
                                     'Eight region requests were made on this session.')
            if index is not None and index not in regions:
                raise FlowFieldError('observation_region_unavailable', 'observation_region',
                                     'Use a region index from the current observation page.')
            region_requests += 1
            show_observation(mode='full' if index is None else 'region', region=regions.get(index))

        def additional_observation(label=None):
            nonlocal observation, continuation_pages
            from .flow_errors import FlowFieldError
            field = 'observe_next' if label is None else 'find_in_observation'
            if continuation_pages >= MAX_OBSERVATION_PAGES:
                raise FlowFieldError('observation_page_limit', field,
                                     'Eight additional observations were requested; narrow the window or task.')
            if label is not None and 'observe.reveal' not in getattr(driver, 'capabilities', ()):
                raise FlowFieldError('observation_lookup_unavailable', field,
                                     'This runtime cannot search omitted labels; use observe_next.')
            cursor = observation.pop('next_observation_cursor', None)
            if not isinstance(cursor, str) or not cursor:
                raise FlowFieldError('observation_continuation_unavailable', field,
                                     'No next observation is available on this session.')
            continuation_pages += 1
            try:
                options = {'continuation': cursor} if label is None else {'reveal': [label]}
                next_page = driver.observe(target, 'tree_full', **options)
            except Exception:
                next_page = None
            if (label is None and (not isinstance(next_page, dict) or next_page.get('type') != 'observation')):
                # A stale page used to end the whole session (continuation_stale,
                # AccessibilityInspector 2026-11-06). Look again from the top.
                try:
                    next_page = driver.observe(target, 'tree_full')
                except Exception:
                    next_page = None
                if isinstance(next_page, dict) and next_page.get('type') == 'observation':
                    emit('HAEJO_OBSERVATION_RESTARTED the previous page expired; this is a fresh first page.')
            if not isinstance(next_page, dict) or next_page.get('type') != 'observation':
                raise FlowFieldError('observation_continuation_failed', field,
                                     'The continuation expired or changed; start a fresh observation.')
            observation = next_page
            show_observation()
        try:
            # Avoid terminal canonical-line limits and echoing document text.
            # Restore this invocation's terminal flags even on cancellation.
            with flow_input_mode(stdin.fileno()):
                if '--guide' in args or '--reuse-guide' in args:
                    from .command_help import session_guide
                    emit(session_guide(target, reusable='--reuse-guide' in args,
                                       document=document, save=save_path is not None, steps=bound_steps))
                if window_id is not None:
                    chosen = bound_window_id if bound_window_id is not None else window_id
                    stored = (' --save stores the selector as the Flow\'s "window", so each replay picks the matching window again.'
                              if isinstance(window_id, dict) else
                              ' The live ID is not stored; for a reusable Flow start with --window-match url=... (or title=..., tab=..., newest).')
                    emit(f'HAEJO_WINDOW_SCOPE {chosen}: read/set_value/type_text and supported AXPress; in a web page also select_option, scroll, typed text and click with params {{"route":"pointer"}}. App menus, other keys and other pointer work use a separate app-wide session.' + stored)
                    from .window_scope import tab_note
                    note=tab_note(driver)
                    if note:emit(note)
                offered_saved_flows = show_observation(include_saved_flows=ordinary_guide)
                timing['input_ready_seconds'] = time.monotonic() - started

                def prepare(parsed):
                    prepared = prepare_session_flow(parsed, target, window_id)
                    if transition_state is not None:
                        # As written: for_each expansion would shift the step number.
                        _require_reported_read(parsed)
                    return prepared
                flow, template = read_session_flow(stdin.fileno(), timeout, emit,
                                                   prepare=prepare,
                                                   observe_next=additional_observation,
                                                   find_observation=additional_observation,
                                                   observation_region=show_region if '--overview' in args else None,
                                                   metrics=timing if '--timings' in args else None,
                                                   decode=lambda raw: decode_session_flow(raw, target, document, steps=bound_steps),
                                                   allow_saved_flow_handoff=offered_saved_flows)
                timing['flow_received_seconds'] = time.monotonic() - started
        except (ValueError, TypeError, KeyError, TimeoutError, RecursionError) as exc:
            # A flow may contain personal text. Do not echo malformed input or
            # decoder excerpts; terminal framing/transport errors end the session.
            from .flow_errors import feedback
            record_failure('session_input_timeout' if isinstance(exc, TimeoutError) else 'session_invalid_flow', 'load')
            emit('session_invalid_flow: ' + feedback(exc))
            if transition_state is not None:
                transition_state.set('not_started', 'not_started', 'invalid_flow')
            return 2
        if flow is None:
            from .task import note_saved_flow_handoff
            if outcome_receipt is not None:
                outcome_receipt.disposition = 'saved_flow_handoff'
            emit('HAEJO_SESSION_CLOSED saved_flow_handoff')
            note_saved_flow_handoff()
            return 0
        # A session is one operation, not a daemon or a source of reusable
        # observation IDs. replay reobserves on this same authenticated channel.
        flags = [*helper, '--think', '0']
        if '--timings' in args:
            flags.append('--timings')
        observed_state = []
        result_options = {}
        if document is not None:
            from .document_readback import failure_readback, present_body_state, MARKER
            def observe_result(replayed):
                readback = failure_readback(driver, flow, replayed)
                if readback is not None:
                    observed_state.append(readback)
            # Unlike _on_result this callback retains no resume authority.
            result_options['_result_observer'] = observe_result
            def present_result(replayed):
                return present_body_state(observed_state[-1], emit) if observed_state else False
            result_options['_result_presenter'] = present_result
        def no_approver(description):
            return False
        no_approver.no_approver = True
        log = current_log.get()
        state = transition_state if flow.steps else None
        track_history = (ordinary_guide and bound_steps and bool(flow.steps) and log is not None
                         and log.command == 'session' and log.fd is not None)
        if track_history or (outcome_receipt is not None and flow.steps):
            from .execution_summary import RunOutcomeState
            state = RunOutcomeState()
            if outcome_receipt is not None:
                outcome_receipt.state = state
                outcome_receipt.disposition = 'replayed'
        if state is not None:
            result_options['_run_state'] = state
        if earlier_input:
            result_options['_earlier_input'] = True
        unanswered = []
        if transition_state is not None:
            # Checked chains take no --document, so this observer is free.
            result_options['_result_observer'] = lambda replayed: unanswered.append(_answered_nothing(flow, replayed))
        try:
            result = run_flow(flow, flags, _driver=driver, _confirm=no_approver, **result_options)
        finally:
            if track_history:
                log.run_outcome(state.snapshot())
        if result == 0 and any(unanswered):
            transition_state.set('completed_unchecked', 'unknown', 'verification_missing')
            emit('session_read_returned_nothing: an answers:true read found no value (absent or empty field, or a '
                 'skipped step), so the next app was not started. This app was only read; no input was sent to it.')
        for readback in observed_state:
            emit(MARKER + json.dumps(readback, separators=(',', ':')))
            if save_path is None and len(flow.steps) == 1:
                from .task import note_visible_document_result
                note_visible_document_result(readback)
        timing['replay_done_seconds'] = time.monotonic() - started
        checked = transition_state is None or transition_state.snapshot()['outcome'] == 'verified'
        if result == 0 and checked and save_path is None:
            from .task import note_session_success
            hint = note_session_success(flow)
            if hint:
                emit(hint)
        if result == 0 and save_path is not None:
            from .storage import write_private
            try:
                write_private(save_path, template, overwrite=False)
            except OSError:
                record_failure('session_save_failed', 'save')
                emit('session_save_failed: UI task completed; file not saved. Do not replay the task.');return 1
            emit('HAEJO_FLOW_SAVED ' + save_path)
            if document is not None:
                emit('HAEJO_FLOW_SCOPE ' + json.dumps({
                    'document':document, 'scope_stored_in_flow':False,
                    'replay_argv':['haejo','run',save_path,'--helper','--document',document],
                }, ensure_ascii=False))
        return result
    finally:
        if driver is not None:
            driver.close()
        if '--timings' in args:
            timing['session_done_seconds'] = time.monotonic() - started
            emit('HAEJO_SESSION_TIMINGS ' + json.dumps(timing, sort_keys=True))
