"""Read-only saved-Flow fast path for Haejo Live ("식비수정 플로우 실행해 줘").

Nothing here writes, talks to a driver or caches. ``prepare`` reads ONE user
Flow file, parses it with the ordinary ``Flow.from_json`` (strict checks), and
accepts it only when it is exactly the narrow shape the live launcher can run:
one ``set_value`` of a positive whole number into an ``AXTextField`` named by a
stable identifier, with an authored ``SafetyContract`` the existing ``policy``
rates ``none``, a ``ContextBinding`` that ``validate`` re-checks against the
fresh live snapshot, and an exact ``Value`` postcondition. Anything else —
templates, loops, captures, branches, model/host actions, extra steps or
fields, pins nothing can re-observe — is refused, never adapted.

The result is an immutable proposal. The live runtime still shows its own card,
and after confirmation calls ``prepare`` again (fresh file read, fresh
snapshot) and compares the result, so an edited Flow or a moved field ends the
directive instead of running.

Example Flow (``<store>/식비수정.json``, mode 0600)::

    {"schema": 2, "name": "식비수정", "target": "com.apple.Safari",
     "steps": [{"action": "set_value",
       "selector": {"role": "AXTextField", "identifier": "haejo-live-meal-amount"},
       "params": {"value": "12000"},
       "safety": {"effects": ["write_ephemeral"], "data_classes": ["none"],
                  "resource": {"object_type": "expense amount", "scope": "entry"},
                  "destination": {"kind": "same_app"}, "reversibility": "reversible"},
       "binding": {"bundle_id": "com.apple.Safari", "role": "AXTextField",
                   "identifier": "haejo-live-meal-amount", "operation": "set_value",
                   "params_digest": "<flow.pin_params({'value': '12000'})>"},
       "postcondition": {"field": {"role": "AXTextField",
                                   "identifier": "haejo-live-meal-amount"},
                         "attribute": "Value", "equals": "12000"}}]}
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, fields
from typing import Final

__all__ = ['LiveFlowProposal', 'live_names', 'prepare', 'MAX_FLOW_BYTES']

MAX_FLOW_BYTES: Final = 64 * 1024
MAX_NAMES: Final = 200
MAX_ROWS: Final = 64
MAX_IDENTIFIER: Final = 256
MAX_AMOUNT: Final = 999_999_999_999

# FlowStore keeps only alnum/_/- of a name; Hangul syllables and ASCII are the
# narrow subset where that filter cannot merge two different spoken names.
_NAME: Final = re.compile(r'[0-9A-Za-z_\-가-힣]{1,40}')
_BUNDLE: Final = re.compile(r'[A-Za-z0-9.-]{1,255}')
_DIGITS: Final = re.compile(r'[1-9][0-9]{0,11}')
_TOP_KEYS: Final = frozenset({'schema', 'name', 'target', 'steps', 'intents'})
_STEP_KEYS: Final = frozenset({
    'action', 'selector', 'params', 'safety', 'binding', 'postcondition', 'intent_text',
    'risk_class', 'expect', 'require_enabled', 'is_submit', 'into_sensitive_field',
    'unverified_ok', 'for_each', 'captures', 'skip_if', 'answers', 'on_uncertain'})


@dataclass(frozen=True, repr=False)
class LiveFlowProposal:
    """One validated, not-yet-approved ``set_value``; compare whole objects on confirm."""

    name: str
    identifier: str
    row: int
    amount: int
    fingerprint: str  # SHA-256 of the exact file bytes that were validated

    def __repr__(self) -> str:  # names, identifiers and amounts stay out of logs
        return 'LiveFlowProposal(<redacted>)'

    __str__ = __repr__


class _Refused(Exception):
    pass


def _directory(directory: str | os.PathLike[str] | None) -> str:
    if directory is not None:
        return os.fspath(directory)
    from .store import default_directory  # path only; FlowStore() would mkdir
    return default_directory()


def _open_directory(path: str) -> int:
    """Open the store directory itself, refusing a symlink or a shared-writable one."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022):
            raise _Refused
        return fd
    except BaseException:
        os.close(fd)
        raise


def _fold(name: str) -> str:
    return unicodedata.normalize('NFC', name).casefold()


def _private_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o022 and info.st_nlink == 1
            and 0 < info.st_size <= MAX_FLOW_BYTES)


def _entries(dir_fd: int) -> dict[str, list[str]]:
    """Every ``*.json`` entry, grouped by case/normalization-folded stem."""
    groups: dict[str, list[str]] = {}
    for entry in os.listdir(dir_fd):
        if entry.endswith('.json') and not entry.startswith('.'):
            stem = entry[:-5]
            groups.setdefault(_fold(stem), []).append(stem)
    return groups


def live_names(*, directory: str | os.PathLike[str] | None = None) -> tuple[str, ...]:
    """Saved user Flow names usable as a live name, without loading any Flow.

    Missing, symlinked or shared-writable stores yield ``()`` and are never
    created. Names that differ only by case/normalization, symlinks and
    non-private files are left out because ``prepare`` would refuse them.
    """
    try:
        dir_fd = _open_directory(_directory(directory))
    except (OSError, _Refused):
        return ()
    try:
        names = []
        for group in _entries(dir_fd).values():
            if len(group) != 1 or not _NAME.fullmatch(group[0]):
                continue
            try:
                info = os.stat(group[0] + '.json', dir_fd=dir_fd, follow_symlinks=False)
            except OSError:
                continue
            if _private_file(info):
                names.append(group[0])
        return tuple(sorted(names)[:MAX_NAMES])
    except OSError:
        return ()
    finally:
        os.close(dir_fd)


def _read(name: str, directory: str | os.PathLike[str] | None) -> bytes:
    dir_fd = _open_directory(_directory(directory))
    try:
        if _entries(dir_fd).get(_fold(name)) != [name]:
            raise _Refused  # absent, or another file folds to the same name
        fd = os.open(name + '.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     dir_fd=dir_fd)
        try:
            if not _private_file(os.fstat(fd)):
                raise _Refused
            raw = b''
            while len(raw) <= MAX_FLOW_BYTES:
                chunk = os.read(fd, MAX_FLOW_BYTES + 1 - len(raw))
                if not chunk:
                    break
                raw += chunk
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)
    if not raw or len(raw) > MAX_FLOW_BYTES:
        raise _Refused
    return raw


def _no_duplicates(pairs):
    keys = [key for key, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _Refused
    return dict(pairs)


def _reject_constant(_token):
    raise _Refused


def _strings(value: object):
    if type(value) is str:
        yield value
    elif type(value) is dict:
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif type(value) is list:
        for item in value:
            yield from _strings(item)


def _check_raw(text: str, name: str, bundle: str) -> None:
    """Shape of the stored JSON before the ordinary parser expands anything."""
    data = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    if type(data) is not dict or not set(data) <= _TOP_KEYS:
        raise _Refused  # params/tables/derived/literals/window/*_defaults stay out
    if data.get('schema') != 2 or type(data.get('schema')) is not int:
        raise _Refused
    if data.get('name') != name or data.get('target') != bundle:
        raise _Refused
    steps = data.get('steps')
    if type(steps) is not list or len(steps) != 1 or type(steps[0]) is not dict:
        raise _Refused
    step = steps[0]
    if not set(step) <= _STEP_KEYS or step.get('action') != 'set_value':
        raise _Refused
    if any('{{' in text or '}}' in text for text in _strings(step)):
        raise _Refused  # a template is runtime input, never a fixed recipe
    for key in ('selector', 'params', 'safety', 'binding', 'postcondition'):
        if type(step.get(key)) is not dict:
            raise _Refused


def _only(obj: object, allowed: dict[str, object]) -> None:
    """Every dataclass field not in ``allowed`` must still hold its default."""
    for info in fields(obj):  # type: ignore[arg-type]
        value = getattr(obj, info.name)
        if info.name in allowed:
            if value != allowed[info.name]:
                raise _Refused
            continue
        default = (info.default_factory() if callable(info.default_factory)  # type: ignore[misc]
                   else info.default)
        if value != default or type(value) is not type(default):
            raise _Refused


def _stable_identifier(identifier: object) -> str:
    if (type(identifier) is not str or not identifier or len(identifier) > MAX_IDENTIFIER
            or identifier != identifier.strip() or identifier.startswith('_NS:')
            or ';' in identifier or any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in identifier)):
        raise _Refused
    return identifier


def _validated_step(text: str, bundle: str):
    """Ordinary parser and policy; returns (step, identifier, value)."""
    from .contract import POLICY_VERSION, ContextBinding, policy
    from .flow import Flow, pin_params

    flow = Flow.from_json(text, strict_checks=True)
    if (flow.schema != 2 or flow.target != bundle or len(flow.steps) != 1 or flow.params
            or flow.tables or flow.derived or flow.literal_params or flow.window is not None
            or flow.runtime_names()):
        raise _Refused
    step = flow.steps[0]
    if step.action != 'set_value' or set(step.params) != {'value'}:
        raise _Refused
    value = step.params['value']
    if type(value) is not str or not _DIGITS.fullmatch(value):
        raise _Refused
    sel = step.selector
    if sel is None or sel.role != 'AXTextField':
        raise _Refused
    identifier = _stable_identifier(sel.identifier)
    _only(sel, {'role': sel.role, 'identifier': identifier,
                'in_focused_window': sel.in_focused_window})
    if type(sel.in_focused_window) is not bool:
        raise _Refused
    _only(step, {'action': 'set_value', 'selector': sel, 'params': {'value': value},
                 'intent_text': step.intent_text, 'safety': step.safety, 'binding': step.binding,
                 'postcondition': step.postcondition})
    if type(step.intent_text) is not str:
        raise _Refused

    contract = step.safety
    if (contract is None or contract.problems() or policy(contract).risk != 'none'
            or contract.effects != ['write_ephemeral'] or contract.data_classes != ['none']
            or contract.reversibility != 'reversible' or contract.unknowns
            or contract.commit_point not in (None, False)
            or contract.resource.scope != 'entry' or contract.resource.selection_count not in (None, 1)
            or contract.destination.kind not in ('none', 'same_app')
            or contract.destination.identity is not None or contract.destination.account is not None):
        raise _Refused

    pinned = step.binding
    if pinned is None or type(pinned) is not ContextBinding or pinned.policy_version != POLICY_VERSION:
        raise _Refused
    _only(pinned, {'bundle_id': bundle, 'role': sel.role, 'identifier': identifier,
                   'operation': 'set_value', 'params_digest': pin_params({'value': value}),
                   'policy_version': POLICY_VERSION})

    post = step.postcondition
    if post is None or post.field is None or post.field.role not in (None, sel.role):
        raise _Refused
    _only(post.field, {'role': post.field.role, 'identifier': identifier,
                       'in_focused_window': post.field.in_focused_window})
    if type(post.field.in_focused_window) is not bool:
        raise _Refused
    _only(post, {'field': post.field, 'equals': value, 'attribute': 'Value'})
    return step, identifier, value


@dataclass(frozen=True)
class _Locate:
    kind: str
    row: int | None
    amount: int | None = None
    query: str = ''
    corrected: bool = False
    relative: bool = False
    submit_forbidden: bool = True


class _Identity:
    """Driver/Flow stand-in for replay's ``_live_binding``: only the live target."""

    def __init__(self, bundle: str) -> None:
        self.target = bundle

    def identity(self, _target: str) -> str:
        return self.target


def _select(snapshot: dict, step, identifier: str, value: str, bundle: str) -> int:
    """Row of the Flow's field through ``live_screen``'s own row and write checks."""
    from dataclasses import replace

    from .contract import validate
    from .flow import _live_binding
    from .live_screen import resolve

    amount = int(value)
    items = snapshot.get('items') if type(snapshot) is dict else None
    if type(items) is not list:
        raise _Refused
    if sum(1 for item in items if type(item) is dict and item.get('identifier') == identifier) != 1:
        raise _Refused  # absent or duplicated identifier
    row = None
    for number in range(1, MAX_ROWS + 1):
        found, reason = resolve(snapshot, _Locate('locate', number))
        if found is None:
            raise _Refused  # row_out_of_range, rows_ambiguous, incomplete, malformed
        if found.identifier == identifier:
            row = number
            break
    if row is None:
        raise _Refused
    chosen, _ = resolve(snapshot, _Locate('set_amount', row, amount))
    if (chosen is None or chosen.identifier != identifier or chosen.row != row
            or chosen.role != 'AXTextField' or not chosen.enabled or not chosen.binding):
        raise _Refused
    # Same re-derivation ordinary replay performs right before acting: the
    # live side carries only the live target, the observed identifier and the
    # exact payload that would be sent. Any hard change, unverifiable pin or
    # drift refuses.
    observed = replace(step, selector=replace(step.selector, role=chosen.role,
                                              identifier=chosen.identifier))
    payload = {'name': 'set_value', 'element_index': chosen.index, 'value': value}
    shim = _Identity(bundle)
    check = validate(step.binding, _live_binding(shim, shim, observed, payload, ''))
    if not check.ok or check.drift:
        raise _Refused
    return row


def prepare(name: str, bundle: str, snapshot: dict, *,
            directory: str | os.PathLike[str] | None = None) -> LiveFlowProposal | None:
    """Validate saved Flow ``name`` for ``bundle`` against one fresh ``live`` snapshot.

    ``snapshot`` is the inner ``live`` object of an observation. Returns
    ``None`` for anything not provably the supported shape. Pure: no writes,
    no driver, no cache; call again after confirmation and compare.
    """
    try:
        if type(name) is not str or not _NAME.fullmatch(name) or unicodedata.normalize('NFC', name) != name:
            return None
        if type(bundle) is not str or not _BUNDLE.fullmatch(bundle):
            return None
        raw = _read(name, directory)
        text = raw.decode('utf-8')
        if text.startswith('\ufeff'):
            return None
        _check_raw(text, name, bundle)
        step, identifier, value = _validated_step(text, bundle)
        amount = int(value)
        if not 1 <= amount <= MAX_AMOUNT:
            return None
        row = _select(snapshot, step, identifier, value, bundle)
        return LiveFlowProposal(name=name, identifier=identifier, row=row, amount=amount,
                                fingerprint=hashlib.sha256(raw).hexdigest())
    except Exception:  # every refusal is the same answer: not runnable live
        return None
