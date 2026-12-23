"""Content-free execution descriptions and optional reviewed-run receipts."""

import json
import os
from pathlib import Path
import secrets
import stat


def interruption_summary(result, total_steps, *, step_offset=0, failed=False):
    if not failed and result is not None and result.ok is True:
        return {'failed_step':None,'remaining_steps':0,'next':None}
    failed_step = None
    if result is not None:
        for row in result.log:
            step = row.get('step')
            if row.get('status') in ('error','gated','unverified') and type(step) is int and 0 <= step+step_offset < total_steps:
                failed_step = step+step_offset
                break
    return {'failed_step':failed_step,'remaining_steps':None if failed_step is None else total_steps-failed_step,
            'next':{'action':'inspect_receiving_state','automatic_resume':False}}


_PENDING = {'approval_pending', 'approval_claimed', 'confirm_request'}
_REFUSED = {'approval_denied', 'approval_refused', 'declined', 'haejo_ui_input_refused'}
_PRE_DISPATCH_ERRORS = {'target_missing', 'target_ambiguous', 'runtime_value_missing',
                        'unsupported_schema', 'contract_required', 'invalid_action'}


def _evidence(log, events):
    dispatched = False
    uncertain = False
    # `effects` is only the recipe's claim: a click declared ["read"] was still
    # sent. Only the read action leaves nothing a retry could repeat.
    for event in events:
        action = event.get('action')
        if isinstance(action, dict) and action.get('name') == 'read':
            continue
        state = event.get('state')
        dispatched |= state in ('dispatched', 'confirmed', 'state_verified')
        uncertain |= state is None or state == 'unknown'
    for row in log:
        credential = row.get('credential_result')
        if isinstance(credential, dict):
            dispatched |= bool(credential.get('filled_fields') or credential.get('submitted'))
        detail = row.get('detail')
        effect = row.get('effect')
        if effect is None and isinstance(detail, dict):
            effect = detail.get('effect')
        dispatched |= effect in ('acted', 'dispatched') or row.get('target_terminated') is True
        # A branch the agent walked itself acts outside these events.
        uncertain |= row.get('walked') is not None
        uncertain |= (row.get('status') == 'unverified' or effect == 'unknown'
                      or row.get('event_state') == 'unknown')
    return dispatched, uncertain


def _host_receipt(index, action, events, row_events):
    """The step row's own last dispatch event carries a host receipt.

    Bound by event_id to the events appended for that row, so an earlier
    confirmed action never certifies a later one with the same name."""
    ids = row_events.get(index)
    if not isinstance(ids, tuple) or not ids or not isinstance(ids[-1], str):
        return False
    own = [event for event in events if event.get('event_id') == ids[-1]]
    if len(own) != 1:
        return False
    event = own[0]
    named = event.get('action')
    effects = event.get('effects')
    return (event.get('state') in ('confirmed', 'state_verified') and isinstance(named, dict)
            and named.get('name') == action and bool(effects) and effects != ['read'])


def _verified(log, events, *, has_input, row_events=None, held_before=None):
    # A checked early action cannot certify a later unchecked edit. Read-only
    # and already-satisfied trailing steps can leave the last effect intact.
    row_events = row_events if isinstance(row_events, dict) else {}
    held_before = held_before if isinstance(held_before, set) else set()
    for index in range(len(log) - 1, -1, -1):
        row = log[index]
        if row.get('status') not in ('ok', 'passed'):
            continue
        action = row.get('action')
        if action is None:
            continue
        if action == 'wait_until':
            # A wait proves its predicate, but the engine does not bind it to
            # any prior input. Leave verification of that input to its evidence.
            if not has_input:
                return True
            continue
        if row.get('receiving_host_verified') is True:
            return True
        credential = row.get('credential_result')
        if action == 'authenticate' and isinstance(credential, dict):
            return credential.get('ok') is True
        verified = row.get('verified')
        if index not in held_before and isinstance(verified, str) and verified and verified not in ('already_true', '[redacted]'):
            return True
        if action == 'read' and not has_input and (
                verified or row.get('captured') or row.get('result')):
            # Nothing was sent, so what this read checked or returned is the
            # result. Its check is always true beforehand (`already_true`).
            # An empty capture alone can be a screen that is still loading.
            return True
        if action != 'read':
            # The terminal action can have an independent host receipt even
            # when its screen postcondition is absent: only its own event.
            return _host_receipt(index, action, events, row_events)
    return False


_ROW_TEXT = ('status', 'action', 'error', 'stage', 'gate', 'event_state', 'effect', 'action_effect', 'event_id')
_EVENT_TEXT = ('state', 'event_id')


def _well_formed(result):
    """The evidence has the engine's shape; anything else is classified unknown."""
    ok, log, events = (getattr(result, name, None) for name in ('ok', 'log', 'events'))
    if type(ok) is not bool or not isinstance(log, list) or not isinstance(events, list):
        return False
    for row in log:
        if not isinstance(row, dict) or any(row.get(key) is not None and not isinstance(row.get(key), str)
                                            for key in _ROW_TEXT):
            return False
        step = row.get('step')
        if step is not None and type(step) is not int:
            return False
        verified = row.get('verified')
        if verified is not None and not isinstance(verified, (str, bool)):
            return False
        if row.get('credential_result') is not None and not isinstance(row.get('credential_result'), dict):
            return False
    for event in events:
        if not isinstance(event, dict) or any(key in event and not isinstance(event[key], str)
                                              for key in _EVENT_TEXT):
            return False
        if 'action' in event:
            action = event['action']
            if not isinstance(action, dict) or not isinstance(action.get('name'), str):
                return False
        if 'effects' in event:
            effects = event['effects']
            if not isinstance(effects, list) or not all(isinstance(effect, str) for effect in effects):
                return False
    return True


# Closed run outcome vocabulary shared by receipts, History and batch rows.
# Each outcome allows only these effects and reasons, so a reader can trust a
# value it recognises and treat anything else as unknown.
OUTCOME_RULES = {
    'verified': ({'verified'}, {'verification_observed'}),
    'completed_unchecked': ({'dispatched', 'unknown'}, {'verification_missing'}),
    'approval_pending': ({'not_started', 'dispatched', 'unknown'}, {'approval_pending'}),
    'approval_refused': ({'not_started', 'dispatched', 'unknown'}, {'approval_refused'}),
    'not_started': ({'not_started'}, {'preflight_failed', 'approval_unavailable', 'run_stopped',
                                      'flow_changed', 'invalid_flow', 'invalid_parameters',
                                      'unknown_flow'}),
    'dispatched_unknown': ({'dispatched', 'unknown'}, {'dispatch_uncertain'}),
    'unknown': ({'unknown'}, {'evidence_missing'}),
}
OUTCOMES = frozenset(OUTCOME_RULES)
EFFECTS = frozenset(effect for effects, _ in OUTCOME_RULES.values() for effect in effects)
REASONS = frozenset(reason for _, reasons in OUTCOME_RULES.values() for reason in reasons)
MAX_STEP_INDEX = 10_000


def valid_outcome(snapshot) -> bool:
    """True when a {outcome, effect, reason[, step_index]} mapping is in the closed vocabulary."""
    if not isinstance(snapshot, dict) or not set(snapshot) <= {'outcome', 'effect', 'reason', 'step_index'}:
        return False
    outcome, effect, reason = (snapshot.get(key) for key in ('outcome', 'effect', 'reason'))
    if not all(isinstance(value, str) for value in (outcome, effect, reason)):
        return False
    rule = OUTCOME_RULES.get(outcome)
    if rule is None or effect not in rule[0] or reason not in rule[1]:
        return False
    step = snapshot.get('step_index', 0)
    return type(step) is int and 0 <= step <= MAX_STEP_INDEX


class RunOutcomeState:
    """One run's typed outcome, in memory, from runtime witnesses only."""

    def __init__(self):
        self.set('unknown', 'unknown', 'evidence_missing')

    def set(self, outcome, effect, reason, step=None):
        current = {'outcome': outcome, 'effect': effect, 'reason': reason}
        if type(step) is int and 0 <= step <= MAX_STEP_INDEX:
            current['step_index'] = step
        if not valid_outcome(current):
            raise ValueError('run outcome outside the closed vocabulary')
        self._current = current

    def snapshot(self):
        return dict(self._current)

    def approval(self, gate, effect='not_started', step=None):
        if not isinstance(gate, str):
            return False
        if gate in _PENDING:
            self.set('approval_pending', effect, 'approval_pending', step)
            return True
        if gate in _REFUSED:
            self.set('approval_refused', effect, 'approval_refused', step)
            return True
        return False

    def observe(self, result):
        # Malformed evidence never raises and never verifies: it is unknown.
        # (A non-dict row is not filtered away: dropping it could make a
        # failing run look like it ended in `done`.)
        if not _well_formed(result):
            self.set('unknown', 'unknown', 'evidence_missing')
            return
        try:
            self._observe(result)
        except (TypeError, AttributeError, ValueError, KeyError):
            self.set('unknown', 'unknown', 'evidence_missing')

    def _observe(self, result):
        log, events = result.log, result.events
        dispatched, uncertain = _evidence(log, events)
        if result.ok is True and log and log[-1].get('status') == 'done':
            if _verified(log, events, has_input=dispatched or uncertain,
                         row_events=getattr(result, 'row_events', None),
                         held_before=getattr(result, 'held_before', None)):
                self.set('verified', 'verified', 'verification_observed')
            else:
                effect = 'dispatched' if dispatched else 'unknown'
                self.set('completed_unchecked', effect, 'verification_missing')
            return
        last = next((row for row in reversed(log)
                     if row.get('status') in ('error', 'gated', 'unverified')), {})
        step = last.get('step') if 'branch' not in last else None
        detail = last.get('detail')
        action_effect = last.get('action_effect') or last.get('effect')
        if action_effect is None and isinstance(detail, dict):
            action_effect = detail.get('effect')
        stopped = (action_effect in ('not_started', 'none') or last.get('status') == 'gated'
                   or last.get('stage') in ('initial_observe', 'authenticate_preflight')
                   or last.get('error') in _PRE_DISPATCH_ERRORS)
        effect = 'dispatched' if dispatched else 'unknown' if uncertain or not stopped else 'not_started'
        if last.get('status') == 'gated' and self.approval(last.get('gate'), effect, step):
            return
        if dispatched or uncertain:
            self.set('dispatched_unknown', effect, 'dispatch_uncertain', step)
        elif stopped:
            self.set('not_started', effect, 'run_stopped', step)
        else:
            self.set('unknown', effect, 'evidence_missing', step)


class _PrivateReceipt:
    """Publish one new file in a canonical, pinned, owner-only directory."""

    def __init__(self, path):
        if (not all(hasattr(os, flag) for flag in ('O_NOFOLLOW', 'O_DIRECTORY', 'getuid'))
                or not os.path.isabs(path) or path != os.path.normpath(path)):
            raise ValueError('receipt path must be canonical and absolute')
        target = Path(path)
        self.directory = str(target.parent)
        self.name = target.name
        if not self.name or os.path.realpath(self.directory) != self.directory:
            raise ValueError('receipt parent must be canonical')
        self.fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(self.fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError('receipt parent must be private and owned')
            self.identity = (info.st_dev, info.st_ino)
            try:
                os.stat(self.name, dir_fd=self.fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError('receipt destination must be new')
        except BaseException:
            os.close(self.fd)
            raise

    def _check_directory(self):
        info = os.stat(self.directory, follow_symlinks=False)
        if ((info.st_dev, info.st_ino) != self.identity or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
                or os.path.realpath(self.directory) != self.directory):
            raise OSError('receipt directory changed')

    def publish(self):
        self._check_directory()
        temporary = '.haejo-receipt-' + secrets.token_hex(16)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=self.fd)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(self.summary, stream, separators=(',', ':'))
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            self._check_directory()
            os.link(temporary, self.name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        finally:
            os.unlink(temporary, dir_fd=self.fd)

    def close(self):
        os.close(self.fd)


class ReviewedRunReceipt(_PrivateReceipt):
    """Publish a typed outcome for a reviewed file or named replay."""

    # A named replay is identified by the recipe it resolved, not by a file:
    # sha256 of the unbound IR as Flow.to_json(compact=True) writes it, key
    # order kept (no sort). A lone surrogate in a string (representable in
    # JSON, not in UTF-8) is encoded as its backslash escape; literal
    # backslashes are already escaped by JSON, so the bytes stay unambiguous.
    RECIPE_IDENTITY = 'flow_ir_compact_json_v1'

    def __init__(self, path, digest, *, named=False, state=None):
        super().__init__(path)
        self.digest = digest
        self.named = named
        self.recipe_sha256 = None
        # The receipt only reads the run's state; it never classifies itself.
        self.state = state if state is not None else RunOutcomeState()

    def identify_recipe(self, flow):
        """Record the resolved recipe's identity (named replay only)."""
        import hashlib
        data = flow.to_json(compact=True).encode('utf-8', errors='backslashreplace')
        self.recipe_sha256 = hashlib.sha256(data).hexdigest()

    def _identity(self):
        if self.recipe_sha256 is None:
            return {}
        return {'recipe_identity': self.RECIPE_IDENTITY, 'recipe_sha256': self.recipe_sha256}

    @property
    def summary(self):
        if self.named:
            # Absent identity means the recipe never loaded; never a guess.
            head = {'schema': 1, 'kind': 'named_replay', **self._identity()}
        else:
            head = {'schema': 1, 'flow_sha256': self.digest}
        return {**head, **self.state.snapshot()}

    def set(self, outcome, effect, reason, step=None):
        self.state.set(outcome, effect, reason, step)

    def approval(self, gate, effect='not_started', step=None):
        return self.state.approval(gate, effect, step)

    def observe(self, result):
        self.state.observe(result)

class GuidedSessionOutcomeReceipt(_PrivateReceipt):
    """Persist one guided session's disposition, with evidence only for a replay."""

    def __init__(self, path):
        super().__init__(path)
        self.disposition = 'no_flow'
        self.state = None

    @property
    def summary(self):
        result = {'schema': 1, 'kind': 'guided_session', 'disposition': self.disposition}
        if self.state is not None:
            result['run_outcome'] = self.state.snapshot()
        return result
