"""Saved-flow library: list, inspect and maintain the recipes in FlowStore.

`haejo flows` is what the app's Flow page calls (with `--json`) and what a
person or agent uses from a shell. Edits change only the fields a person can
change without re-authoring — parameter defaults, the request sentences
(`intents`) and the name. Steps, selectors and safety contracts stay as the
author recorded them; a step change is a re-authoring (`haejo compile`).

Every edit works on the stored JSON text, not a re-serialised Flow, so fields
this runtime does not model survive, and the edited text must still parse as a
Flow before it replaces the file.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import calendar_today
from .flow import Flow, every_step
from .storage import write_private
from .store import FlowStore
from .task import _locked

# Windows has no signed helper and refuses --helper; never suggest it there.
_HELPER = '' if sys.platform == 'win32' else ' --helper'

# The policy levels at which a run stops for the person (or `--yes`).
ASKS = frozenset({'confirm', 'handoff', 'blocked'})
MAX_INTENTS = 20
MAX_TEXT = 500
MAX_FILE = 4 * 1024 * 1024
_BUNDLE_ID = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
_CHECK_PREDICATES = ('equals', 'contains', 'absent', 'absent_role', 'exists')
_SHA256 = re.compile(r'[0-9a-fA-F]{64}')
_SET_DIGEST_ERROR = '--expected-sha256 accepts one 64-digit hexadecimal digest'


class LibraryError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(code)
        self.code, self.detail = code, detail


def valid_name(name) -> bool:
    """FlowStore keeps only alphanumerics (any script), _ and - in a file
    name; a name that sanitising would change would address another file."""
    return (isinstance(name, str) and 1 <= len(name) <= 80
            and all(c.isalnum() or c in '_-' for c in name))


def _builtin_names() -> set[str]:
    try:
        from .library import builders
        return set(builders())
    except Exception:
        return set()


def _user_path(store: FlowStore, name: str) -> str:
    if not valid_name(name):
        raise LibraryError('invalid_name', 'use letters, digits, _ or - (at most 80)')
    return os.path.join(store.path, name + '.json')


def _open_regular(path: str, flags: int) -> int:
    flags |= getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LibraryError('invalid_flow', 'a saved Flow must be a regular file')
    except (OSError, LibraryError):
        os.close(fd)
        raise
    return fd


def _read_text(path: str, *, regular: bool = False) -> str:
    # newline='' keeps the text byte-for-byte (a BOM stays as U+FEFF), so the
    # digest of its UTF-8 encoding is the digest of the file's raw bytes.
    with open(path, encoding='utf-8', newline='', opener=_open_regular if regular else None) as source:
        text = source.read(MAX_FILE + 1)
    if len(text) > MAX_FILE:
        raise LibraryError('flow_too_large', 'flow files are limited to 4 MiB')
    return text


def _json(text: str):
    # A leading BOM (Windows PowerShell 5) is not JSON, as in Flow.from_json;
    # digests keep covering the text as written.
    return json.loads(text[1:] if text.startswith('\ufeff') else text)


def _content_sha256(text: str) -> str:
    # Text read without newline translation re-encodes to the file's raw bytes,
    # BOM and CRLF included; detail, discovery and the reviewed-run CLI agree.
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _locate(store: FlowStore, name: str) -> tuple[str, str]:
    """(path, source) for a listed flow; user files win over bundled ones."""
    path = _user_path(store, name)
    if os.path.lexists(path):
        return path, 'user'
    if store.builtin_path:
        bundled = os.path.join(store.builtin_path, name + '.json')
        if os.path.isfile(bundled):
            return bundled, 'builtin'
    raise LibraryError('flow_not_found', f'no saved flow named {name}')


def _label(step) -> str:
    if step.intent_text:
        return step.intent_text[:MAX_TEXT]
    sel = step.selector
    if sel is not None:
        for key in ('title', 'desc', 'identifier', 'value', 'placeholder'):
            value = getattr(sel, key, None)
            if isinstance(value, list):
                value = ' / '.join(str(v) for v in value)
            if value:
                return str(value)[:MAX_TEXT]
        if getattr(sel, 'role', None):
            return str(sel.role)
    params = step.params or {}
    if step.action == 'menu' and isinstance(params.get('path'), list):
        return ' > '.join(str(p) for p in params['path'])[:MAX_TEXT]
    for key in ('key', 'text', 'value', 'url', 'name'):
        if isinstance(params.get(key), (str, int, float)) and str(params[key]):
            return str(params[key])[:MAX_TEXT]
    return ''


def _predicates(check) -> list[str]:
    predicates = [key for key in _CHECK_PREDICATES if getattr(check, key) is not None]
    if check.all_of:
        predicates.append('all_of')
    return predicates


def _verification(step) -> dict:
    """Describe saved checks without evaluating or copying their operands."""
    checks = []
    for kind in ('postcondition', 'until', 'skip_if'):
        check = getattr(step, kind)
        if check is not None:
            checks.append({'kind': kind, 'predicates': _predicates(check)})
    if step.expect is not None:
        checks.append({'kind': 'expect', 'predicates': ['contains']})
    if step.ready_when is not None:
        checks.append({'kind': 'ready_when', 'predicates': ['equals']})
    return {'outcome': 'not_run', 'checks': checks, 'unverified_ok': step.unverified_ok}


def _app_readiness(target: str, backend) -> tuple[str, str, str]:
    """Match the runtime's bundle/name precedence using a read-only snapshot."""
    apps = [app for app in backend.workspace.runningApplications() if not app.isTerminated()]
    if not apps:
        # A process outside Aqua can receive an empty workspace list.
        return 'unknown', 'workspace_unavailable', 'unknown'
    want = target.lower()
    matches = [app for app in apps if (app.bundleIdentifier() or '').lower() == want]
    if not matches:
        matches = [app for app in apps if app.activationPolicy() == 0
                   and (app.localizedName() or '').lower() == want]
    usable = [app for app in matches if app.processIdentifier() > 0]
    preferred = [app for app in usable if app.activationPolicy() == 0] or usable
    if len(preferred) > 1:
        return 'unknown', 'app_resolution_ambiguous', 'unknown'
    if preferred:
        return 'available', 'target_running', 'running'
    if matches:
        return 'unknown', 'app_process_unavailable', 'unknown'
    if not _BUNDLE_ID.fullmatch(target):
        # Runtime display-name matching is limited to running regular apps.
        return 'unknown', 'app_name_unresolved', 'unknown'
    if backend.resolve(target) is not None:
        return 'available', 'target_installed', 'installed'
    return 'unknown', 'app_not_found', 'not_found'


def _readiness(target) -> dict:
    """Report target and console facts only. Never start a driver or an app."""
    def result(status, reason, target_state='unknown'):
        return {'status': status, 'reason': reason, 'target_state': target_state}

    if not isinstance(target, str) or not target.strip():
        return result('unknown', 'unsupported_target')
    if '{{' in target:
        return result('unknown', 'parameterized_target')
    if any(char in target for char in ':/\\\x00'):
        return result('unknown', 'unsupported_target')
    if sys.platform != 'darwin':
        return result('unknown', 'unsupported_platform')
    try:
        from .session import lock_state
        state = lock_state()
        if state.get('on_console') is not True:
            return result('unknown', 'console_unavailable')
        if state.get('locked') is True:
            return result('blocked', 'screen_locked')
        if state.get('locked') is not False or state.get('login_done') is not True:
            return result('unknown', 'console_unavailable')
        from .app_launch import NativeLaunchBackend
        return result(*_app_readiness(target, NativeLaunchBackend()))
    except Exception:
        # Offline installations may lack AppKit or access to LaunchServices.
        return result('unknown', 'target_resolution_unavailable')


def _steps(flow: Flow, *, inspect: bool = False) -> list[dict]:
    from .contract import policy
    out = []
    for index, step in enumerate(every_step(flow.steps), 1):
        effects, level, reason = [], None, ''
        if step.safety is not None:
            effects = list(step.safety.effects)
            decision = policy(step.safety)
            level, reason = decision.risk, decision.reason
        out.append({'index': index, 'action': step.action, 'label': _label(step),
                    'effects': effects, 'policy': level, 'policy_reason': reason[:MAX_TEXT],
                    'consequential': level in ASKS,
                    'reads_value': bool(step.captures)})
        if inspect:
            out[-1]['verification'] = _verification(step)
    return out


def writable_run_parameters(flow: Flow) -> set[str]:
    """Names accepted as overrides by the strict reviewed-run path."""
    read_only = (set(flow.literal_params) | set(flow.derived) | set(flow.tables)
                 | flow.runtime_names() | {'__tables__'})
    return flow.params.keys() - read_only


def _entry(store: FlowStore, name: str, *, steps: bool = False, builtins=None, regular=False) -> dict:
    path, source = _locate(store, name)
    entry = {'name': name, 'source': source, 'path': path, 'editable': source == 'user',
             'shadowed_by_builtin': name in (_builtin_names() if builtins is None else builtins)}
    try:
        info = os.stat(path)
        entry['modified'] = datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat()
    except OSError:
        entry['modified'] = None
    try:
        text = _read_text(path, regular=regular)
        raw = _json(text)
        if isinstance(raw, dict) and raw.get('schema') == 1:
            raise LibraryError('legacy_schema', 'schema 1 flow; migrate it before use')
        flow = Flow.from_json(text)
    except LibraryError as exc:
        entry.update(ok=False, error=exc.code, detail=exc.detail)
        return entry
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        entry.update(ok=False, error='corrupt_flow', detail=str(exc)[:MAX_TEXT])
        return entry
    walked = _steps(flow, inspect=steps)
    entry.update(ok=True, target=flow.target, schema=flow.schema,
                 params={k: v for k, v in flow.params.items()},
                 literal_params=sorted(flow.literal_params),
                 runtime_values=sorted(flow.runtime_names()),
                 intents=list(flow.intents),
                 step_count=len(walked),
                 consequential_steps=sum(s['consequential'] for s in walked),
                 decisions=sum(s['action'] == 'decide' for s in walked))
    if steps:
        entry['steps'] = walked
        entry['content_sha256'] = _content_sha256(text)
        entry['readiness'] = _readiness(flow.target)
        writable = writable_run_parameters(flow)
        # A strict binding cannot fill a required but read-only name, or
        # represent a name outside the CLI's key=value operand syntax.
        if (all(value is not None or name in writable for name, value in flow.params.items())
                and all(name and not name.startswith('-') and '=' not in name and '\0' not in name
                        for name in writable)):
            entry['strict_run_parameters'] = sorted(writable)
    return entry


def list_flows(store: FlowStore | None = None) -> dict:
    store = store or FlowStore()
    builtins = _builtin_names()
    flows = []
    for name in store.list():
        if not valid_name(name):
            continue
        try:
            flows.append(_entry(store, name, builtins=builtins))
        except LibraryError:
            continue
    return {'ok': True, 'store': store.path, 'flows': flows}


def detail(name: str, store: FlowStore | None = None, *, regular=False) -> dict:
    return {'ok': True, 'flow': _entry(store or FlowStore(), name, steps=True, regular=regular)}


def _editable(store: FlowStore, name: str, *, expected_sha256: str | None = None) -> tuple[str, dict]:
    path, source = _locate(store, name)
    if source != 'user':
        raise LibraryError('flow_read_only', 'bundled flows cannot be changed; import a copy under a new name')
    if os.path.islink(path):
        raise LibraryError('flow_read_only', 'the saved flow is a symbolic link; edit its target directly')
    text = _read_text(path, regular=True)
    if expected_sha256 is not None and _content_sha256(text) != expected_sha256:
        raise LibraryError('flow_changed', 'the saved Flow changed; refresh before saving')
    raw = _json(text)
    if not isinstance(raw, dict) or raw.get('schema') == 1:
        raise LibraryError('legacy_schema', 'schema 1 flow; migrate it before editing')
    return path, raw


def _commit(path: str, raw: dict, *, overwrite: bool = True) -> Flow:
    text = json.dumps(raw, ensure_ascii=False, indent=2) + '\n'
    try:
        flow = Flow.from_json(text)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise LibraryError('invalid_flow', str(exc)[:MAX_TEXT]) from None
    try:
        write_private(path, text, overwrite=overwrite)
    except FileExistsError:
        raise LibraryError('flow_exists', f'{os.path.basename(path)[:-5]} already exists') from None
    return flow


def _coerce(old, new: str):
    """Keep a default's type when the new text reads as that type."""
    if new == '':
        return None                       # required at run time
    if isinstance(old, bool):
        if new.lower() in ('true', 'false'):
            return new.lower() == 'true'
        raise LibraryError('invalid_parameter_value', 'use true or false')
    if isinstance(old, int):
        try:
            return int(new)
        except ValueError:
            pass
    if isinstance(old, float):
        try:
            return float(new)
        except ValueError:
            pass
    return new


def set_fields(name: str, *, params: dict | None = None, intents: list | None = None,
               expected_sha256: str | None = None,
               store: FlowStore | None = None) -> dict:
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256):
            raise LibraryError('invalid_flow_digest', _SET_DIGEST_ERROR)
        expected_sha256 = expected_sha256.lower()
    store = store or FlowStore()
    # Serialize the read, digest comparison, and replace among flows set callers.
    with _locked(Path(store.path)):
        path, raw = _editable(store, name, expected_sha256=expected_sha256)
        _update_fields(raw, name, params, intents)
        _commit(path, raw)
        return detail(name, store, regular=True)


def _update_fields(raw: dict, name: str, params: dict | None, intents: list | None) -> None:
    if params:
        current = raw.get('params') or {}
        unknown = sorted(set(params) - set(current))
        if unknown:
            raise LibraryError('unknown_parameter',
                               f"{', '.join(unknown)} is not a parameter of {name}; parameters: {', '.join(sorted(current)) or 'none'}")
        for key, value in params.items():
            if not isinstance(value, str) or len(value) > MAX_TEXT:
                raise LibraryError('invalid_parameter_value', f'{key}: text of at most {MAX_TEXT} characters')
            current[key] = _coerce(current[key], value)
        raw['params'] = current
    if intents is not None:
        cleaned = [s.strip() for s in intents if isinstance(s, str) and s.strip()]
        if len(cleaned) > MAX_INTENTS or any(len(s) > MAX_TEXT for s in cleaned):
            raise LibraryError('invalid_intents', f'at most {MAX_INTENTS} sentences of {MAX_TEXT} characters')
        names = set(raw.get('params') or {})
        for sentence in cleaned:
            missing = sorted(set(re.findall(r'\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}', sentence)) - names)
            if missing:
                raise LibraryError('invalid_intents', f"{{{{{missing[0]}}}}} is not a parameter of {name}")
        raw['intents'] = list(dict.fromkeys(cleaned))


def rename(old: str, new: str, store: FlowStore | None = None) -> dict:
    store = store or FlowStore()
    # The same library lock as `set`: a guarded save must not rewrite the old
    # path after it was renamed away.
    with _locked(Path(store.path)):
        path, raw = _editable(store, old)
        target = _user_path(store, new)
        if new == old:
            return detail(old, store, regular=True)
        if os.path.lexists(target) or (store.builtin_path and os.path.exists(os.path.join(store.builtin_path, new + '.json'))):
            raise LibraryError('flow_exists', f'{new} already exists')
        raw['name'] = new
        _commit(target, raw, overwrite=False)
        os.unlink(path)
        # Read the receipt before releasing the lock, as `set` does, so it is
        # this rename's revision and not a later writer's.
        return detail(new, store, regular=True)


def remove(name: str, store: FlowStore | None = None) -> dict:
    store = store or FlowStore()
    # Serialized with `set`, so a save in progress cannot resurrect a removed flow.
    with _locked(Path(store.path)):
        path, source = _locate(store, name)
        if source != 'user':
            raise LibraryError('flow_read_only', 'bundled flows cannot be removed')
        os.unlink(path)
    return {'ok': True, 'removed': name}


def import_file(source: str, *, name: str | None = None, force: bool = False,
                store: FlowStore | None = None) -> dict:
    store = store or FlowStore()
    try:
        raw = _json(_read_text(source))
    except OSError as exc:
        raise LibraryError('file_unavailable', exc.strerror or str(exc)) from None
    except ValueError as exc:
        raise LibraryError('invalid_flow', f'not JSON ({exc})') from None
    if not isinstance(raw, dict):
        raise LibraryError('invalid_flow', 'a flow file holds one JSON object')
    if raw.get('schema') == 1:
        raise LibraryError('legacy_schema', 'schema 1 flow; migrate it before saving')
    name = name or raw.get('name') or os.path.splitext(os.path.basename(source))[0]
    target = _user_path(store, str(name))
    if os.path.abspath(source) == os.path.abspath(target):
        return detail(str(name), store)
    # The source is read before the lock; only the library write is serialized.
    with _locked(Path(store.path)):
        if os.path.islink(target):
            raise LibraryError('flow_read_only', 'the saved flow is a symbolic link; replace it directly')
        raw['name'] = name
        _commit(target, raw, overwrite=force)
        return detail(str(name), store, regular=True)


# Saved-Flow discovery for an app-wide `session --guide`. Read only and
# bounded: it never creates the library folder, follows a link, opens a FIFO,
# reads a large file or touches the app. It reports names, counts and digests.
DISCOVERY_LIMIT = 3
_DISCOVERY_NAMES = 1000      # a folder with more entries is skipped whole
_DISCOVERY_PARSED = 24       # files parsed per folder, in name order
_DISCOVERY_FILE = 128 * 1024
_DISCOVERY_SKIPPED_ACTIONS = frozenset({'decide', 'visual', 'authenticate'})


def _discovery_names(folder) -> list[str] | None:
    """Sorted flow names of regular, non-link files; None when unreadable or too large."""
    if not folder or os.path.islink(folder) or not os.path.isdir(folder):
        return None
    names = []
    try:
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries, 1):
                if count > _DISCOVERY_NAMES:
                    return None
                if (entry.name.endswith('.json') and valid_name(entry.name[:-5])
                        and entry.is_file(follow_symlinks=False)):
                    names.append(entry.name[:-5])
    except OSError:
        return None
    return sorted(names)


def _discovery_text(path: str) -> str | None:
    """The file's text when it is still a small regular file (checked on the open descriptor)."""
    try:
        with open(path, 'rb', opener=_open_regular) as source:
            if os.fstat(source.fileno()).st_size > _DISCOVERY_FILE:
                return None
            data = source.read(_DISCOVERY_FILE + 1)
            if len(data) > _DISCOVERY_FILE:
                return None
            # Keep the bytes as written so the digest matches detail and the run CLI.
            return data.decode('utf-8')
    except (OSError, UnicodeDecodeError, LibraryError):
        return None


def _discoverable(flow: Flow, target: str) -> bool:
    if flow.target != target or flow.window:
        return False
    for step in every_step(flow.steps):
        if step.action in _DISCOVERY_SKIPPED_ACTIONS or step.on_uncertain:
            return False
        if 'input_method' in (step.params or {}):
            return False
        safety = step.safety
        if safety is not None and 'credential' in set(safety.effects) | set(safety.data_classes):
            return False
    return True


def discover_for_target(target, *, user_dir: str | None = None, builtin_dir: str | None = None,
                        limit: int = DISCOVERY_LIMIT) -> dict | None:
    """Up to `limit` saved Flows whose target is exactly `target`, or None.

    Only a literal bundle ID is matched, by string equality. Shadowed names
    (a user file over a bundled file or a built-in recipe), damaged files,
    window-pinned Flows and Flows with credential, decision or visual steps
    are left out. Each entry holds the name, source, counts and content digest."""
    if not isinstance(target, str) or not _BUNDLE_ID.fullmatch(target):
        return None
    if user_dir is None or builtin_dir is None:
        from .store import builtin_directory, default_directory
        user_dir = default_directory() if user_dir is None else user_dir
        builtin_dir = builtin_directory() if builtin_dir is None else builtin_dir
    folders = [(user_dir, 'user', _discovery_names(user_dir)),
               (builtin_dir, 'bundled', _discovery_names(builtin_dir))]
    seen = [set(names or ()) for _, _, names in folders]
    shadowed = (seen[0] & seen[1]) | _builtin_names()
    from .contract import policy
    found, more, truncated = [], False, False
    for folder, source, names in folders:
        if not names:
            continue
        parsed = 0
        for name in names:
            if name in shadowed:
                continue
            if source == 'bundled':
                # A user path need not be a discovery candidate to win lookup.
                # A link, damaged file, or unscanned entry still hides this name.
                try:
                    os.lstat(os.path.join(user_dir, name + '.json'))
                except FileNotFoundError:
                    pass
                except OSError:
                    continue
                else:
                    continue
            if parsed >= _DISCOVERY_PARSED:
                truncated = True
                break
            parsed += 1
            text = _discovery_text(os.path.join(folder, name + '.json'))
            if text is None:
                continue
            try:
                raw = _json(text)
                if not isinstance(raw, dict) or raw.get('schema') == 1:
                    continue
                flow = Flow.from_json(text)
                if not _discoverable(flow, target):
                    continue
                steps = list(every_step(flow.steps))
                lasting = sum(policy(s.safety).risk in ASKS for s in steps if s.safety is not None)
            except Exception:
                continue
            if len(found) >= limit:
                more = True
                break
            found.append({'name': name, 'source': source, 'steps': len(steps),
                          'params': len(flow.params), 'consequential_steps': lasting,
                          'content_sha256': _content_sha256(text)})
        if more:
            break
    if not found:
        return None
    return {'target': target, 'match': 'exact_target', 'flows': found,
            'more': more, 'truncated': truncated}


USAGE = """usage: haejo flows [--json]                        saved flows
       haejo flows show <name> [--json]             parameters, sentences and steps
       haejo flows set <name> [-p k=v ...] [--intent "..." ...] [--expected-sha256 DIGEST] [--json]
                                                    change parameter defaults (empty = asked at run) / sentences
       haejo flows rename <name> <new-name> [--json]
       haejo flows rm <name> [--json]
       haejo flows save <flow.json> [--name N] [--force] [--json]
                                                    keep a flow file in the library (then: haejo replay <name>)"""


def _print_entry(entry: dict) -> None:
    mark = '' if entry.get('ok') else f"  [{entry.get('error')}]"
    print(f"  {entry['name']}{mark}")
    if not entry.get('ok'):
        print(f"    {entry.get('detail', '')}")
        return
    bits = [entry['target'], f"{entry['step_count']} steps"]
    if entry['consequential_steps']:
        bits.append(f"{entry['consequential_steps']} lasting")
    if entry['source'] != 'user':
        bits.append('bundled')
    print('    ' + ' · '.join(bits))
    if entry['params']:
        unset = '(today)' if (entry['name'], entry['target']) == calendar_today.RECIPE else '(asked)'
        print('    params: ' + ', '.join(f"{k}={unset if v is None else v}" for k, v in entry['params'].items()))


def main(argv: list[str]) -> int:
    as_json = '--json' in argv
    args = [a for a in argv if a != '--json']

    def emit(result: dict) -> int:
        if as_json:
            print(json.dumps(result, ensure_ascii=False))
        return 0

    try:
        if not args:
            result = list_flows()
            if as_json:
                return emit(result)
            print(f"  library: {result['store']}")
            if not result['flows']:
                print('  (no saved flows — keep one with: haejo flows save <flow.json>)')
            for entry in result['flows']:
                _print_entry(entry)
            return 0
        verb, rest = args[0], args[1:]
        if verb in ('-h', '--help', 'help') or rest[:1] in (['-h'], ['--help']):
            print(USAGE)
            return 0
        if verb == 'show' and len(rest) == 1:
            result = detail(rest[0])
            if as_json:
                return emit(result)
            entry = result['flow']
            _print_entry(entry)
            for sentence in entry.get('intents') or []:
                print(f'    "{sentence}"')
            for step in entry.get('steps') or []:
                tag = f"  [{', '.join(step['effects'])}]" if step['consequential'] else ''
                print(f"    {step['index']:>2}. {step['action']} {step['label']}{tag}")
            print(f"  run: haejo replay {entry['name']}{_HELPER}")
            return 0
        if verb == 'set' and rest:
            name, params, intents, expected_sha256, i = rest[0], {}, None, None, 1
            while i < len(rest):
                if rest[i] == '-p' and i + 1 < len(rest) and '=' in rest[i + 1]:
                    key, value = rest[i + 1].split('=', 1)
                    params[key] = value
                elif rest[i] == '--intent' and i + 1 < len(rest):
                    intents = (intents or []) + [rest[i + 1]]
                elif rest[i] == '--clear-intents':
                    intents, i = [], i - 1
                elif rest[i] == '--expected-sha256':
                    if i + 1 >= len(rest) or expected_sha256 is not None:
                        raise LibraryError('invalid_flow_digest', _SET_DIGEST_ERROR)
                    expected_sha256 = rest[i + 1]
                else:
                    raise LibraryError('invalid_arguments', USAGE)
                i += 2
            if not params and intents is None:
                raise LibraryError('invalid_arguments', 'nothing to change; add -p name=value or --intent "..."')
            result = set_fields(name, params=params, intents=intents, expected_sha256=expected_sha256)
            if as_json:
                return emit(result)
            print(f'  updated {name}')
            _print_entry(result['flow'])
            return 0
        if verb == 'rename' and len(rest) == 2:
            result = rename(rest[0], rest[1])
            if as_json:
                return emit(result)
            print(f'  renamed {rest[0]} → {rest[1]}')
            return 0
        if verb in ('rm', 'remove', 'delete') and len(rest) == 1:
            result = remove(rest[0])
            if as_json:
                return emit(result)
            print(f'  removed {rest[0]}')
            return 0
        if verb in ('save', 'import') and rest:
            source, name, force, i = rest[0], None, False, 1
            while i < len(rest):
                if rest[i] == '--name' and i + 1 < len(rest):
                    name, i = rest[i + 1], i + 2
                elif rest[i] == '--force':
                    force, i = True, i + 1
                else:
                    raise LibraryError('invalid_arguments', USAGE)
            result = save_result = import_file(source, name=name, force=force)
            if as_json:
                return emit(result)
            print(f"  saved {save_result['flow']['name']} → {save_result['flow']['path']}")
            print(f"  run: haejo replay {save_result['flow']['name']}{_HELPER}")
            return 0
        raise LibraryError('invalid_arguments', USAGE)
    except LibraryError as exc:
        if as_json:
            print(json.dumps({'ok': False, 'error': exc.code, 'detail': exc.detail}, ensure_ascii=False))
        else:
            print(f'{exc.code}: {exc.detail}', file=sys.stderr if exc.code != 'invalid_arguments' else sys.stdout)
        return 2 if exc.code in ('invalid_arguments', 'invalid_flow_digest') else 1
    except OSError as exc:
        if as_json:
            print(json.dumps({'ok': False, 'error': 'library_unavailable', 'detail': str(exc)[:MAX_TEXT]}, ensure_ascii=False))
        else:
            print(f'library_unavailable: {exc}', file=sys.stderr)
        return 1
