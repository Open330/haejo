"""Drive the signed Swift helper instead of holding permissions ourselves.

Same L2 protocol, different side of a process boundary: `observe` and `act` go
out as one JSON line each and come back the same way. Because the protocol was
designed for that boundary, switching between this and the in-process driver is
a constructor change and nothing else.

The point is not speed — AX round-trips dominate either way — it is that the
Accessibility grant then belongs to one signed, single-purpose binary instead of
a shared Python interpreter that every other script on the machine also uses
(PROTOCOL.md §3.8).
"""

from __future__ import annotations

import json
import math
import socket
import threading
import os
import subprocess
import time
import uuid
from .environment import value as _environment_value

# Host cancellation of a launcher-routed ask: watcher poll interval, and how
# long the reply may take after the cancel (launcher grace 2 s plus cleanup).
ASK_CANCEL_POLL_SECONDS = 0.05
ASK_CANCEL_REPLY_GRACE_SECONDS = 4.0

def _runtime_root(module_file, prefix):
    """Locate either a source package or the fixed standalone .venv layout."""
    from pathlib import Path
    package_root = Path(module_file).resolve().parent.parent
    environment = Path(prefix).resolve()
    runtime = environment.parent
    helper = runtime / "helper/Haejo Helper.app/Contents/MacOS/HaejoHelper"
    if (environment.name == ".venv" and package_root.is_relative_to(environment)
            and helper.is_file() and helper.resolve().is_relative_to(runtime)):
        return str(runtime)
    return str(package_root)


import sys
_ROOT = _runtime_root(__file__, sys.prefix)

# Prefer the .app bundle: TCC identifies it by signature and lists it by name,
# so the grant belongs to "Haejo Helper" rather than to whatever the bare
# executable happens to be called, and survives rebuilds of the same identity.
_BUNDLED = os.path.join(_ROOT, "helper", "Haejo Helper.app",
                        "Contents", "MacOS", "HaejoHelper")
_BARE = os.path.join(_ROOT, "helper", "haejo-helper")
def helper_candidates():
    """Existing builds, ordered exactly as launcher selection (bundle first)."""
    return [path for path in (_BUNDLED, _BARE) if os.path.isfile(path)]


HELPER = next((path for path in (_BUNDLED, _BARE) if os.path.isfile(path)), _BARE)


def helper_display_name(path=None) -> str:
    """Name the installed permission holder as macOS lists it."""
    import plistlib
    from pathlib import Path
    binary = Path(HELPER if path is None else path)
    if binary.is_file() and binary.parent.name == "MacOS":
        try:
            from Foundation import NSFileManager
            name = str(NSFileManager.defaultManager().displayNameAtPath_(str(binary.parent.parent.parent)))
            return name[:-4] if name.endswith(".app") else name
        except ImportError:
            pass
    if binary.parent.name == "MacOS" and binary.parent.parent.name == "Contents":
        try:
            contents = binary.parent.parent
            with (contents / "Info.plist").open("rb") as stream:
                info = plistlib.load(stream)
            # Both shipped locales use the same product name. Keep the base
            # name matching the filename so Finder also localizes it.
            localized = contents / "Resources/en.lproj/InfoPlist.strings"
            if localized.is_file():
                with localized.open("rb") as stream:
                    names = plistlib.load(stream)
                if isinstance(names, dict):
                    info = {**info, **names}
            if not isinstance(info, dict):
                return "Haejo Helper"
            for key in ("CFBundleDisplayName", "CFBundleName"):
                name = info.get(key)
                if isinstance(name, str) and name.strip():
                    return name
        except (OSError, ValueError, TypeError):
            pass
    return "Haejo Helper"


def _unhide_target(target: str) -> bool:
    """Unhide `target` without activating it; True if its windows came back."""
    try:
        from AppKit import NSWorkspace
        from .driver import _unhide_quietly
        pid = next((int(a.processIdentifier())
                    for a in NSWorkspace.sharedWorkspace().runningApplications()
                    if target in (a.bundleIdentifier(), a.localizedName())), None)
        return pid is not None and _unhide_quietly(pid)
    except Exception:
        return False


def _explain_no_window(target: str) -> dict:
    """Lock state, reason and detail for a helper's bare no_window_content."""
    try:
        from AppKit import NSWorkspace
        from .driver import _why_no_window
        from .session import lock_state
        lock = lock_state()
        pid = next((int(a.processIdentifier())
                    for a in NSWorkspace.sharedWorkspace().runningApplications()
                    if target in (a.bundleIdentifier(), a.localizedName())), None)
        if pid is None:
            return {"lock": lock}
        reason, detail = _why_no_window(pid, lock)
        return {"lock": lock, "reason": reason, "detail": detail}
    except Exception:
        return {}


def _explain_not_found(target: str) -> dict:
    """Next step for an app that is not running; a locked screen comes first.

    Agents read a bare target_not_found as "Haejo cannot start apps" and gave
    up or switched to `open -a` (2026-10-19), and on a locked screen they
    retried observe → launch in a loop (2026-11-04).
    """
    try:
        from .session import lock_state
        from .app_launch import SCREEN_LOCKED_HINT
        lock = lock_state()
    except Exception:
        lock = None
    if isinstance(lock, dict) and lock.get("locked") is True:
        return {"lock": lock, "reason": "screen_locked", "hint": SCREEN_LOCKED_HINT}
    from .app_names import app_hint
    return {"hint": app_hint(target)}


TASK_CLAIMS = 'session.task_claims'


LEASE_WAIT = 'session.lease_wait'


def lease_wait_seconds(environ=None):
    """How long each request stays in line for a busy app, window or input
    before it answers `*_busy`: HAEJO_LEASE_WAIT_SECONDS, whole seconds 1..120.
    None (the helper's own 10 s) when unset or outside that range."""
    raw = _environment_value('LEASE_WAIT_SECONDS', environ=environ)
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= 120:
        return None
    return int(raw)


def _task_identity(driver, msg):
    """Name the bound task on a request for a target, so the helper keeps the
    target with that task between its commands, and the time the request may
    wait in line when one is set (docs/parallel-execution.md)."""
    if not msg.get('target'):
        return msg
    capabilities = getattr(driver, 'capabilities', ())
    wait = lease_wait_seconds() if LEASE_WAIT in capabilities else None
    if wait is not None:
        msg = dict(msg, lease_wait_seconds=wait)
    if TASK_CLAIMS not in capabilities:
        return msg
    from .task import current
    binding = current.get()
    if binding is None:
        return msg
    return dict(msg, task_id=binding.task_id, invocation_id=binding.invocation)


def _busy_hint(reply):
    """Say in words how long a busy target stays with another task."""
    if (isinstance(reply, dict) and reply.get('type') == 'error' and 'hint' not in reply
            and str(reply.get('error', '')).endswith('_busy')
            and isinstance(reply.get('holder_task'), str) and type(reply.get('retry_after_ms')) is int):
        seconds = max(1, -(-reply['retry_after_ms'] // 1000))
        reply['hint'] = (f"다른 작업({reply['holder_task']})이 이 대상을 쓰고 있습니다 — 약 {seconds}초 뒤 다시 시도하세요. "
                         "그 작업이 끝나면 바로 풀리고, 그동안 다른 앱이나 창의 일을 먼저 할 수 있습니다.")
    return reply


def release_task_claims(task_id):
    """A task ended: ask the helper to put back the app that was in front
    before the task raised one. The launcher answers by itself when the task
    holds no front, so no helper starts for it. Best effort; None when no
    channel is available."""
    try:
        shared = InheritedHelperDriver._shared
        if shared is not None and getattr(shared, '_ready', False):
            if getattr(shared, '_poisoned', False) or TASK_CLAIMS not in shared.capabilities:
                return None
            return shared._send({'type': 'task_release', 'task_id': task_id})
        fd = _environment_value('HELPER_FD')
        if fd is None or shared is not None:
            return None
        import socket as _s
        with _s.socket(fileno=os.dup(int(fd))) as channel:
            channel.settimeout(5)
            channel.sendall((json.dumps({'type': 'task_release', 'task_id': task_id}) + '\n').encode())
            with channel.makefile('r', encoding='utf-8', newline='\n') as stream:
                reply = json.loads(stream.readline() or 'null')
        return reply if isinstance(reply, dict) else None
    except Exception:
        return None


class HelperUnavailable(RuntimeError):
    pass


class HelperLeaseRefused(HelperUnavailable):
    """An allowlisted pre-dispatch refusal, never arbitrary peer text."""
    def __init__(self, code):
        if code not in ('helper_busy', 'aborted_by_user'):
            raise ValueError('invalid lease refusal')
        self.code = code
        self.detail = ('다른 작업이 도우미를 사용 중입니다. 작업이 끝난 뒤 다시 시도해 주세요.'
                       if code == 'helper_busy' else '도우미 대기를 취소했습니다')
        super().__init__(self.detail)

    def result(self):
        return {'type': 'error', 'error': self.code, 'effect': 'not_started',
                'retryable': self.code == 'helper_busy', 'detail': self.detail}


# What this client sends and therefore needs honoured. A helper that does not
# name all of these is one whose refusals and preconditions cannot be relied
# on, and silence is not agreement.
# Every risk class this transport knows how to honour. A value outside it is
# not a weaker one — it is one this code has no rule for, and passing it
# through let `blocked` act as though it had said `none` (peer request).
# Module level rather than a class attribute, because the L2 methods are copied
# onto the other transports and a class attribute would not travel with them.
RISK_CLASSES = ("none", "preapproved", "confirm", "handoff", "blocked")

REQUIRED_CAPABILITIES = {
    "observe", "act", "probe", "selection", "effect",
    "action.click.deadline_uptime",
    "expect.role", "expect.label", "expect.attribute", "expect.enabled",
    "expect.no_modal", "expect.selection",
}


DOCUMENT_WINDOW_STATUS_REASONS = frozenset({
    'native_read_failed','request_invalid_or_pin_missing','process_changed','process_unavailable',
    'window_enumeration_unavailable','window_role_unavailable','window_changed',
    'document_path_changed','document_path_ambiguous_or_reopened','global_windows_unavailable',
    'global_window_identity_malformed','global_window_still_present','window_snapshot_changed','deadline_or_abort',
    'global_window_still_present_ax_invalid','global_window_still_present_ax_valid','global_window_still_present_ax_error',
    'global_window_still_present_ax_invalid_metadata_unknown','global_window_still_present_ax_invalid_onscreen',
})


class InheritedHelperDriver:
    """Speak L2 over the socket the signed launcher handed us.

    Python never connects to the helper itself — a shared interpreter cannot be
    authenticated, since it looks the same whoever runs it — and it never learns
    the helper's address. The launcher is the peer the helper authenticates, it
    vets every message, and it passes this end of a socketpair as fd 3. There is
    no way to obtain this channel other than being the launcher's child."""

    FD_ENV = "HAEJO_HELPER_FD"
    # One inherited descriptor means one channel. Wrapping it twice would give
    # two objects that each close the same fd, so the second user finds it gone.
    _shared = None

    @classmethod
    def available(cls) -> bool:
        return _environment_value("HELPER_FD") is not None

    def __new__(cls):
        if cls._shared is None:
            cls._shared = super().__new__(cls)
            cls._shared._ready = False
        return cls._shared

    def __init__(self):
        if getattr(self, "_poisoned", False):
            raise HelperUnavailable("오류 또는 시간 초과로 권한 채널이 종료되었습니다")
        if getattr(self, "_ready", False):
            return                      # already connected on this channel
        fd = _environment_value("HELPER_FD")
        if fd is None:
            raise HelperUnavailable(
                "권한 채널이 없습니다 — 서명된 런처로 실행하세요:  ./launcher/haejo <명령>")
        import socket as _s
        self._sock = _s.socket(fileno=int(fd))
        self._sock.setblocking(True)
        self._f = self._sock.makefile("rw", encoding="utf-8", newline="\n")
        self._last_action_at = 0.0
        # `_ready` is set at the END, and only on the way out of a successful
        # handshake. Setting it before the checks made the refusal last exactly
        # one construction: this class shares one instance, `__init__` returns
        # early when `_ready` is set, and so the SECOND `InheritedHelperDriver()`
        # got a driver whose handshake had failed — with the failure already
        # reported and forgotten (peer finding, with a regression that proves
        # it). A check that can be retried past is not a check.
        try:
            pong = self._send({"type": "ping"})
            self.handshake = pong       # what the helper said about itself
            if (isinstance(pong, dict) and pong.get('type') == 'error'
                    and pong.get('effect') == 'not_started'
                    and pong.get('error') in ('helper_busy', 'aborted_by_user')):
                raise HelperLeaseRefused(pong['error'])
            if not isinstance(pong, dict) or pong.get("type") != "pong":
                raise HelperUnavailable(f"도우미가 응답하지 않습니다: {pong}")
            if not pong.get("trusted"):
                raise HelperUnavailable(
                    "도우미에 접근성 권한이 없습니다 — "
                    "시스템 설정에서 'Haejo Helper' 를 켜주세요")
            caps = set(pong.get("capabilities") or ())
            missing = REQUIRED_CAPABILITIES - caps
            if missing:
                # An ignored precondition looks exactly like a satisfied one,
                # which is how `expect` held in-process and did nothing here for
                # several commits. Refusing is the only honest answer: the
                # alternative is a client that thinks its checks ran.
                raise HelperUnavailable(
                    "도우미가 오래된 판입니다 — 다시 빌드해 주세요 "
                    f"(./helper/build.sh). 빠진 기능: {', '.join(sorted(missing))}")
            from .helper_identity import parse_helper_identity, HelperIdentityError
            try:
                self.helper_process_identity = parse_helper_identity(pong.get('helper_process'), pong.get('helper_peer'))
            except HelperIdentityError:
                raise HelperUnavailable('도우미 프로세스 메타데이터가 올바르지 않습니다') from None
        except BaseException:
            # Leave nothing a later construction could mistake for a working
            # channel, and drop the shared instance so the next attempt starts
            # over rather than inheriting this one.
            for attr in ('_f', '_sock'):
                resource = getattr(self, attr, None)
                if resource is not None:
                    try:
                        resource.close()
                    except Exception:
                        pass
            for attr in ("_sock", "_f", "capabilities", "helper_process_identity", "launcher_capabilities"):
                if hasattr(self, attr):
                    delattr(self, attr)
            self._ready = False
            type(self)._shared = None
            raise
        launcher_caps = pong.get('launcher_capabilities')
        self.launcher_capabilities = (frozenset(launcher_caps) if isinstance(launcher_caps, list)
                                      and all(isinstance(c, str) for c in launcher_caps) else frozenset())
        self.capabilities = caps
        self._ready = True

    def _ask_launcher_response(self, prompt: str, want_json: bool = False,
                               provider: str = "auto", *, timeout_seconds=420, image=None, model=None) -> dict:
        """Put a question to a model through the launcher, which is outside.

        The same channel, a different destination: the launcher answers this
        one itself rather than passing it to the helper, because asking needs
        the user's PATH and touching the screen must not have it.
        """
        if (type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not 0 < timeout_seconds <= 420):
            raise ValueError("timeout_seconds must be finite, positive, and at most 420")
        if image is not None:
            from .provider_images import decode_image, validate_model
            decode_image(image); validate_model(model)
            if provider not in ('claude', 'codex'):
                raise ValueError('image provider must be explicitly pinned')
        elif model is not None:
            raise ValueError('image model requires an image')
        if getattr(self, "_poisoned", False):
            raise HelperUnavailable("model channel is permanently closed")
        # A request already cancelled is never sent, whatever the launcher
        # supports; the watcher only covers cancellation after the write.
        from .model_budget import raise_if_model_cancelled
        raise_if_model_cancelled()
        expired = threading.Event()
        deadline = time.monotonic() + timeout_seconds
        def expire():
            expired.set()
            self._poisoned = True
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._sock.close()
        timer = threading.Timer(timeout_seconds, expire)
        timer.daemon = True
        timer.start()
        r = None
        # Host cancellation of this one request: a per-request id, sent by a
        # watcher only after the ask frame is written, never read by it. The
        # main thread stays the channel's only reader, so the launcher's one
        # reply (cancelled envelope, or an answer that raced) is still read.
        from .model_budget import ModelCancelled, cancellation_probe
        probe = cancellation_probe()
        cancel_id = (uuid.uuid4().hex if probe is not None
                     and 'ask_cancel_v1' in getattr(self, 'launcher_capabilities', ()) else None)
        written, done, cancel_sent = threading.Event(), threading.Event(), threading.Event()
        def watch():
            # Every wait is done-aware: a request that fails before its frame
            # is written (or ends at any time) releases this thread at once.
            while not written.is_set():
                if done.wait(ASK_CANCEL_POLL_SECONDS):
                    return
            while not done.wait(ASK_CANCEL_POLL_SECONDS):
                if probe():
                    frame = (json.dumps({'type': 'ask_cancel', 'cancel_id': cancel_id}) + '\n').encode()
                    cancel_sent.set()
                    try:
                        # Never block: the frame is tiny, and one that cannot
                        # be written whole would desynchronize the channel.
                        sent = self._sock.send(frame, socket.MSG_DONTWAIT)
                    except OSError:
                        sent = -1
                    if sent != len(frame):
                        expire()
                        return
                    # Bounded: the launcher's cooperative grace and cleanup.
                    # A missing reply after that closes the channel for good.
                    if not done.wait(ASK_CANCEL_REPLY_GRACE_SECONDS):
                        expire()
                    return
        watcher = (threading.Thread(target=watch, name='haejo-ask-cancel', daemon=True)
                   if cancel_id is not None else None)
        if watcher is not None:
            watcher.start()
        def timeout_error():
            error = TimeoutError("model channel deadline exceeded")
            if isinstance(r, dict) and r.get("error") == "model_timeout":
                error.provider_response = r
            return error
        try:
            message = {"type": "ask", "prompt": prompt, "json": want_json,
                       "provider": provider, "timeout_seconds": timeout_seconds}
            if image is not None:
                message['image'] = image
                if model is not None:
                    message['model'] = model
            if cancel_id is not None:
                message['cancel_id'] = cancel_id
            r = self._send(message, after_write=written.set)
            if cancel_sent.is_set() or r.get("error") == "model_cancelled":
                return dict(r, _host_cancelled=True)
            if r.get("error") == "model_timeout":
                expire()
                raise timeout_error()
            return r
        except HelperUnavailable:
            if cancel_sent.is_set():
                raise ModelCancelled('model channel closed after host cancellation') from None
            raise
        finally:
            done.set()
            if watcher is not None:
                # The watcher only waits on `done` or sends without blocking.
                watcher.join(ASK_CANCEL_POLL_SECONDS * 4 + 1)
            timer.cancel()
            timer.join()
            if cancel_sent.is_set() and expired.is_set():
                raise ModelCancelled('model channel closed after host cancellation')
            if expired.is_set() or time.monotonic() >= deadline:
                expire()
                try:
                    self._f.close()
                except (OSError, ValueError):
                    pass
                raise timeout_error()

    def ask_launcher(self, prompt: str, want_json: bool = False,
                     provider: str = "auto", *, timeout_seconds=420) -> str | None:
        response = self._ask_launcher_response(prompt, want_json, provider,
                                               timeout_seconds=timeout_seconds)
        if response.get("_host_cancelled"):
            from .model_budget import ModelCancelled
            raise ModelCancelled()
        # The launcher's code for a refusal, kept for the caller's message.
        self.last_ask_error = response.get("error")
        failure = (response.get("provider_result_v1") or {}).get("error")
        from .provider_result import UNAVAILABLE_REASONS
        code = failure.get("code") if isinstance(failure, dict) else None
        if isinstance(code, str) and (code == "ModelNotInstalled" or code in UNAVAILABLE_REASONS):
            self.last_ask_error = code
        return response.get("text") if response.get("type") == "answer" else None

    def ask_launcher_result(self, prompt: str, want_json: bool = False,
                            provider: str = "auto", *, timeout_seconds=420, image=None, model=None):
        import uuid
        from dataclasses import replace
        from .provider_result import ProviderError, ProviderResult, parse_provider_result
        if image is None and model is not None:
            raise ValueError('image model requires an image')
        started = time.monotonic()
        try:
            extra = {'image': image, 'model': model} if image is not None else {}
            response = self._ask_launcher_response(prompt, want_json, provider,
                                                   timeout_seconds=timeout_seconds, **extra)
        except TimeoutError as exc:
            response = getattr(exc, "provider_response", None)
            if not isinstance(response, dict) or "provider_result_v1" not in response:
                raise
        host_cancelled = bool(response.get("_host_cancelled"))
        if host_cancelled and "provider_result_v1" not in response:
            from .provider_result import CANCELLED_MESSAGE
            return ProviderResult(str(uuid.uuid4()), provider, None if provider == "auto" else provider,
                "launcher", "cancelled", None, ProviderError("ModelCancelled", CANCELLED_MESSAGE),
                max(0, time.monotonic()-started))
        if "provider_result_v1" in response:
            result = parse_provider_result(response["provider_result_v1"])
            if result.requested_provider != provider:
                raise ValueError("provider request mismatch")
            if result.status == "ok" and (response.get("type") != "answer" or response.get("text") != result.text):
                raise ValueError("provider response text mismatch")
            if result.status != "ok":
                expected_error = {"timeout": "model_timeout", "cancelled": "model_cancelled"}.get(
                    result.status, "no_answer")
                if (response.get("type") != "error" or response.get("error") != expected_error
                        or response.get("text") is not None):
                    raise ValueError("provider error response mismatch")
            if host_cancelled and result.status != "cancelled":
                # An answer that raced the cancel is not accepted; its
                # observed telemetry is kept, its text is not.
                from .provider_result import CANCELLED_MESSAGE
                result = replace(result, status="cancelled", text=None,
                                 error=ProviderError("ModelCancelled", CANCELLED_MESSAGE))
            return replace(result, transport="launcher", elapsed_seconds=max(0, time.monotonic()-started))
        if image is not None:
            raise ValueError('image requests require a structured provider envelope')
        # Old launchers expose text only. Do not invent actual model/usage IDs.
        text = response.get("text") if response.get("type") == "answer" else None
        ok = isinstance(text, str) and bool(text)
        return ProviderResult(str(uuid.uuid4()), provider, None if provider == "auto" else provider,
            "launcher", "ok" if ok else "error", text if ok else None,
            None if ok else ProviderError("no_answer", "Model request failed"),
            max(0, time.monotonic()-started))

    def close(self):
        # Deliberately does not close the descriptor: the channel belongs to the
        # process, not to one driver object, and the launcher tears it down when
        # the command ends.
        try:
            self._f.flush()
        except Exception:
            pass

    def _send(self, msg: dict, *, after_write=None) -> dict:
        scope = getattr(self, '_window_scope', None)
        if scope is not None and msg.get('target'):
            if msg['target'] != scope[0]:
                return {'type':'error','error':'window_scope_changed','effect':'not_started'}
            msg = dict(msg, window_scope_id=scope[1])
        if getattr(self, "_poisoned", False):
            raise HelperUnavailable("권한 채널이 영구적으로 종료되었습니다")
        msg = _task_identity(self, msg)
        # A caller's serialization error happens before sending anything and
        # does not desynchronize the stream. Once IO starts, a lost or malformed
        # reply leaves the effect unknown; a queued reply must never answer the
        # next request, and this channel cannot be reused or silently reattached.
        payload = json.dumps(msg, ensure_ascii=False) + "\n"
        try:
            self._f.write(payload)
            self._f.flush()
            if after_write is not None:
                after_write()
            line = self._f.readline()
            if not line:
                raise HelperUnavailable("권한 채널이 닫혔습니다")
            response = json.loads(line)
            if (not isinstance(response, dict) or not isinstance(response.get('type'), str)
                    or not response['type']):
                raise HelperUnavailable("권한 채널 응답 형식이 잘못되었습니다")
            return _busy_hint(response)
        except BaseException as exc:
            self._poisoned = True
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                # macOS returns ENOTCONN for SHUT_RDWR after peer write-EOF,
                # even though our write half remains open. Close that half
                # before a buffered file close could flush pending bytes.
                try:
                    self._sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            for resource in (self._f, self._sock):
                try:
                    resource.close()
                except (OSError, ValueError):
                    pass
            if isinstance(exc, (OSError, ValueError, HelperUnavailable)):
                # Never leak a malformed reply or OS diagnostic (possibly
                # containing observed document text) through the exception.
                raise HelperUnavailable("권한 채널의 응답을 확인할 수 없어 종료했습니다") from None
            raise


# `SocketHelperDriver` was removed here. It spawned the helper with `--listen`
# and connected to it, and the helper does not listen any more: it is opened
# through LaunchServices, so that TCC attributes its screen-recording grant to
# the helper's own identity rather than to whatever spawned it, and it connects
# back to the launcher. Rewriting it around the new direction would not have
# given it back, either — the helper authenticates its peer against a compiled-in
# code requirement naming the signed launcher, which no Python process can
# satisfy. What is left would have been a transport that cannot connect,
# offered as though it could.


# How long one observation keeps asking an app for its window list.
WINDOW_LIST_WAIT_SECONDS = 3.0


class HelperDriver:
    """L2 endpoint backed by the Swift helper process."""

    def __init__(self, path: str = HELPER):
        if not os.path.exists(path):
            raise HelperUnavailable(
                f"{path} 이 없습니다. helper/build.sh 로 빌드하세요.")
        # A secret generated per launch and handed to the helper through its
        # environment: a process that cannot read that environment cannot drive
        # the helper even if it can execute the binary.
        import secrets
        self._token = secrets.token_hex(16)
        env = dict(os.environ, HAEJO_HELPER_TOKEN=self._token)
        self._proc = subprocess.Popen(
            [path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1, env=env)
        self._last_action_at = 0.0
        try:
            try:
                pong = self._send({"type": "ping", "token": self._token})
            except HelperUnavailable:
                # Bound collection even if a broken helper closed stdout but
                # stayed alive. communicate also reaps the exited process.
                try:
                    _, err = self._proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    _, err = self._proc.communicate(timeout=2)
                if self._proc.returncode == 3:
                    raise HelperUnavailable(
                        "도우미가 이 클라이언트를 거부했습니다. 서명된 런처를 통해 "
                        "실행하세요:  ./launcher/haejo <명령> --helper\n"
                        "동일한 서명으로 런처와 도우미를 함께 빌드하세요.") from None
                raise HelperUnavailable(f"도우미가 시작되지 못했습니다: {(err or '').strip()[:200]}")
            self.handshake = pong           # what the helper said about itself
            if not isinstance(pong, dict) or pong.get("type") != "pong":
                raise HelperUnavailable(f"도우미가 응답하지 않습니다: {pong}")
            if not pong.get("trusted"):
                raise HelperUnavailable(
                    "도우미에 접근성 권한이 없습니다 — 시스템 설정 > 개인정보 보호 및 "
                    "보안 > 손쉬운 사용 에서 'Haejo Helper' 를 켜주세요 "
                    "(macOS 27 에서는 'Device Control and Data Access', 27.3 부터는 "
                    "'System & App Protection Override' 에서 + 로 추가하고 조작할 앱을 고르세요)")
            from .helper_identity import parse_helper_identity, HelperIdentityError
            try:
                self.helper_process_identity = parse_helper_identity(pong.get('helper_process'), pong.get('helper_peer'))
            except HelperIdentityError:
                raise HelperUnavailable('도우미 프로세스 메타데이터가 올바르지 않습니다') from None
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=2)
        finally:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream:
                    stream.close()

    def _send(self, msg: dict) -> dict:
        # The same window scope contract as the inherited channel: a scoped
        # driver names its window on every targeted request, and a request for
        # another target is refused before anything is written.
        scope = getattr(self, '_window_scope', None)
        if scope is not None and msg.get('target'):
            if msg['target'] != scope[0]:
                return {'type':'error','error':'window_scope_changed','effect':'not_started'}
            msg = dict(msg, window_scope_id=scope[1])
        msg = _task_identity(self, msg)
        self._proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise HelperUnavailable("도우미 프로세스가 종료되었습니다")
        return _busy_hint(json.loads(line))

    # ---------------------------------------------------------- L2 surface

    def foreground_begin(self, target):
        if getattr(self,'_window_scope',None) is not None:
            return {'type':'error','error':'window_scope_requires_app','effect':'not_started'}
        return self._send({'type':'foreground_begin','target':target})

    def foreground_end(self, target):
        return self._send({'type':'foreground_end','target':target})

    def release_targets(self):
        """Yield this connection's app/window leases; later actions must reobserve."""
        if 'session.release_targets' not in getattr(self, 'capabilities', ()):
            return {'type':'error','error':'target_release_unavailable','effect':'not_started'}
        reply = self._send({'type':'release_targets'})
        if reply.get('type') == 'targets_released' and reply.get('observation_invalidated') is True:
            self._window_scope = None
        return reply

    def windows(self, target):
        return self._send({'type':'window_list','target':target})

    def scope_window(self, target, window_id):
        if (not isinstance(target,str) or not target or type(window_id) is not int
                or not 0 < window_id <= 0xffffffff):
            return {'type':'error','error':'invalid_window_scope','effect':'not_started'}
        if 'session.window_scope' not in getattr(self,'capabilities',()):
            return {'type':'error','error':'window_scope_unavailable','effect':'not_started'}
        existing = getattr(self,'_window_scope',None)
        if existing is not None and existing != (target,window_id):
            return {'type':'error','error':'window_scope_changed','effect':'not_started'}
        self._window_scope = (target,window_id)
        return {'type':'window_scope','window_id':window_id}

    def select_tab(self, target, index, title=None, route=None):
        """Show one tab of the pinned browser window; the reply names the route."""
        if getattr(self,'_window_scope',None) is None or type(index) is not int or index < 0:
            return {'type':'error','error':'invalid_tab_select','effect':'not_started'}
        tab = {'index':index}
        if title is not None: tab['title'] = title
        if route is not None: tab['route'] = route
        return self._send({'type':'tab_select','target':target,'tab':tab})

    def identity(self, target: str) -> str:
        return target

    def list_targets(self):
        return self._send({"type": "list_targets"})

    def app_control_allowed(self, target: str) -> bool | None:
        """Whether macOS lets the helper control one app, without asking the person.

        None: this macOS or this helper has no per-app answer.
        """
        value = self._send({"type": "ping", "app_control_target": target}).get("app_control_allowed")
        return value if isinstance(value, bool) else None

    def observe(self, target: str, mode: str = "tree_full",
                require_window: bool = True, *, document_token=None, window_identity=False, reveal=None,
                continuation=None, _settle_after_action=True, unhide=True, _live_scroll=False):
        if unhide not in (True, False):
            return {'type':'error', 'error':'invalid_observe_request', 'effect':'not_started'}
        if _live_scroll is not False:
            # Haejo Live's dedicated scroll look, and nothing else: the one
            # private flag, on an otherwise plain observe of the pinned window,
            # only when both the helper and the launcher serve it.
            from .live_scroll import supported
            if (_live_scroll is not True or unhide is not False or require_window is not True
                    or mode != 'tree_full' or document_token is not None or window_identity is not False
                    or reveal is not None or continuation is not None or _settle_after_action is not True):
                return {'type':'error', 'error':'invalid_observe_request', 'effect':'not_started'}
            if not supported(self):
                return {'type':'error', 'error':'scroll_not_supported', 'effect':'not_started'}
        from .protocol import CONTINUATION_CAPABILITY, REVEAL_CAPABILITY, continuation_problem, reveal_problem
        problem = continuation_problem(continuation, reveal=reveal, window_identity=window_identity)
        if problem:
            return {'type':'error', 'error':'invalid_continuation', 'effect':'not_started', 'detail':problem}
        if continuation is not None and CONTINUATION_CAPABILITY not in getattr(self, 'capabilities', ()):
            return {'type':'error', 'error':'continuation_unavailable', 'effect':'not_started',
                    'detail':'helper does not page past the observation caps'}
        if reveal_problem(reveal):
            return {'type':'error', 'error':'invalid_reveal', 'effect':'not_started', 'detail':reveal_problem(reveal)}
        if reveal is not None and REVEAL_CAPABILITY not in getattr(self, 'capabilities', ()):
            return {'type':'error', 'error':'reveal_unavailable', 'effect':'not_started',
                    'detail':'helper does not look past the per-container cap'}
        if type(window_identity) is not bool:
            return {'type':'error', 'error':'invalid_window_identity_request', 'effect':'not_started'}
        if window_identity and 'observe.window_identity' not in getattr(self, 'capabilities', ()):
            return {'type':'error', 'error':'window_identity_unavailable', 'effect':'not_started'}
        if document_token is not None and (target != 'com.apple.TextEdit'
                or not isinstance(document_token, str) or not document_token or len(document_token) > 128):
            return {'type':'error', 'error':'document_snapshot_unavailable', 'effect':'not_started'}
        if document_token is not None and 'observe.document_token' not in getattr(self, 'capabilities', ()):
            return {'type':'error', 'error':'document_snapshot_unavailable', 'effect':'not_started',
                    'detail':'helper does not support scoped document observations'}
        # Same settle contract as the in-process driver: an action's effect may
        # land a moment after the call returns, so wait before capturing — up
        # to one second, less once the screen has visibly changed and settled.
        settle_until = self._last_action_at + 1.0
        settling = _settle_after_action and settle_until > time.monotonic()
        # `require_window` travels on the wire because the two drivers have to
        # return the same tree for the same app: a recipe that starts from an
        # app with nothing open must behave identically whichever one runs it.
        message = {"type":"observe", "target":target, "require_window":require_window}
        if _live_scroll is True:
            message['live_scroll'] = True
        if window_identity:
            message['window_identity'] = True
        if document_token is not None:
            message['document_token'] = document_token
        if reveal is not None:
            message['reveal'] = list(reveal)
        if continuation is not None:
            # A page of the previous observation, not a new look at the app:
            # no settle wait was needed, and no unhide retry applies.
            if settling:
                time.sleep(max(0, settle_until - time.monotonic()))
            message['continuation'] = continuation
            return self._send(message)
        key = json.dumps(message, sort_keys=True)
        out = self._settled(message, key, settle_until) if settling else self._send(message)
        if _settle_after_action and out.get("error") == "window_list_unavailable":
            # An app that has just started (or is busy for a moment) does not
            # hand out its window list yet. One read then failed the command
            # (a freshly launched app, 12 times on one Mac, 2026-11): read
            # again for a few seconds before saying so. Waits that poll
            # (`_settle_after_action=False`) already keep their own deadline.
            until = time.monotonic() + WINDOW_LIST_WAIT_SECONDS
            while out.get("error") == "window_list_unavailable" and time.monotonic() < until:
                time.sleep(0.25)
                out = self._send(message)
        if out.get("type") == "observation" and isinstance(out.get("tree"), str):
            if not hasattr(self, '_seen_trees'):
                self._seen_trees = {}
            self._seen_trees[key] = out["tree"]
        if out.get("error") == "target_not_found" and "hint" not in out:
            out = {**out, **_explain_not_found(target)}
        if out.get("error") == "no_window_content" and "reason" not in out:
            # The helper says only that there is no window. Which of the
            # causes it is — a locked screen, a hidden app, minimised windows —
            # is what tells a person what to do, and none of it needs the
            # helper's permission to find out.
            out = {**out, **_explain_no_window(target)}
            # `unhide=False` (Haejo Live) reports the hidden app and changes nothing.
            if unhide and out.get("reason") == "app_hidden" and _unhide_target(target):
                # Same as the in-process driver: a hidden app's windows come
                # back without it being made frontmost, then look once more.
                # Without this the `--helper` path still told agents to "click
                # TextEdit in the Dock" (2026-10-07 comparison, run 0).
                again = self._send(message)
                if again.get("error") == "no_window_content" and "reason" not in again:
                    again = {**again, **_explain_no_window(target)}
                # Preserve the latest refusal; a failed re-observation is not
                # evidence that the old hidden-window diagnosis still applies.
                return again
        return out

    def _settled(self, message, key, until):
        """The observation after an action, without waiting out the full settle when it is clear.

        The fixed second protects apps whose effect lands late (a dialog 0.3 s
        after Save): reading at once would see the old screen and miss the next
        control. So the wait ends early only when the screen differs from the
        last look before the action AND two consecutive reads agree — the
        effect landed and stopped moving. An unchanged screen, an error, or a
        screen still changing waits the full second, as before."""
        reference = getattr(self, '_before_action', {}).get(key)
        previous = None
        while reference is not None:
            out = self._send(message)
            tree = out.get("tree") if out.get("type") == "observation" else None
            if not isinstance(tree, str):
                break
            if tree != reference and tree == previous:
                return out
            previous = tree
            if until - time.monotonic() <= 0.05:
                break
            time.sleep(0.05)
        time.sleep(max(0, until - time.monotonic()))
        return self._send(message)

    def act(self, obs_id, target, action, expect=None, risk_class="none",
            intent_text="", approved=False, *, save_panel_token=None, submit_authorized=False, credential_origin=None, sensitive_input=False,
            live_binding=None):
        if live_binding is not None:
            # Haejo Live: the one extra field, on the one live action shape,
            # only after the card was approved. Anything else is refused here
            # before the launcher ever sees it.
            from .live_runtime import live_action_problem
            if live_action_problem(action, live_binding) or risk_class != 'confirm' or approved is not True \
                    or expect or save_panel_token is not None or submit_authorized is not False \
                    or credential_origin is not None or sensitive_input is not False:
                return {'type': 'error', 'error': 'live_action_invalid', 'effect': 'not_started'}
        if isinstance(action, dict) and action.get('name') == 'scroll_vertical':
            # A Live scroll is no ordinary action: only with its binding, and
            # only where both the helper and the launcher serve it.
            from .live_scroll import supported
            if live_binding is None or not supported(self):
                return {'type': 'error', 'error': 'live_action_invalid', 'effect': 'not_started'}
        if action.get('name') == 'attach_files':
            # The step names a registration; the helper is given the pinned
            # paths and digests, and hashes the bytes again before choosing.
            if 'action.choose_files' not in getattr(self, 'capabilities', ()):
                return {'type': 'error', 'error': 'attach_unavailable', 'effect': 'not_started'}
            from .page_attach import helper_action
            action, problem = helper_action(action)
            if problem is not None:
                return problem
        if action.get('name') == 'resize_window' and 'action.resize_window' not in getattr(self,'capabilities',()):
            return {'type':'error','error':'resize_unavailable','effect':'not_started'}
        if 'input_method' in action:
            if (action.get('name')!='set_value' or action['input_method']!='paste'
                    or 'action.credential_paste' not in getattr(self,'capabilities',())
                    or type(action.get('element_index')) is not int or 'point' in action
                    or risk_class not in ('confirm','preapproved') or approved is not True
                    or not (sensitive_input is True or credential_origin is not None)):
                return {'type':'error','error':'invalid_paste_input','effect':'not_started'}
        if sensitive_input is not False:
            if (sensitive_input is not True or action.get('name') not in ('set_value','type_text')
                    or risk_class not in ('confirm','preapproved') or approved is not True
                    or 'action.approved_credential_input' not in getattr(self,'capabilities',())):
                return {'type':'error','error':'credential_approval_required','effect':'not_started'}
        if credential_origin is not None:
            if (not isinstance(credential_origin,str) or len(credential_origin)>2048
                    or action.get('name') not in ('set_value','click','read')
                    or type(action.get('element_index')) is not int
                    or risk_class!='preapproved' or approved is not True
                    or 'action.credential_input' not in getattr(self,'capabilities',())):
                return {'type':'error','error':'credential_scope_unavailable','effect':'not_started'}
        if 'route' in action:
            if (action.get('name') != 'click' or action['route'] != 'pointer'
                    or type(action.get('element_index')) is not int or 'point' in action
                    or save_panel_token is not None
                    or 'click.route_pointer' not in getattr(self, 'capabilities', ())):
                return {'type':'error','error':'invalid_click_route','effect':'not_started'}
        if action.get('name') == 'open_select':
            from .protocol import native_opening_parameters_problem
            problem = native_opening_parameters_problem(action)
            if problem:
                return {'type':'error','error':'invalid_selection_parameters',
                        'effect':'not_started','detail':problem}
            if 'opening_action' in action and 'action.open_select.explicit_ax' not in getattr(self,'capabilities',()):
                return {'type':'error','error':'unsupported_opening_action','effect':'not_started'}
        if action.get('name') in ('select_option', 'select_custom_option'):
            from .protocol import native_selection_parameters_problem
            problem = native_selection_parameters_problem(action)
            if problem:
                return {'type':'error', 'error':'invalid_selection_parameters',
                        'effect':'not_started', 'detail':problem}
        if save_panel_token is not None:
            if (not isinstance(save_panel_token, str) or not save_panel_token
                    or len(save_panel_token) > 128
                    or not isinstance(action, dict)
                    or set(action) != {'name', 'element_index'}
                    or action['name'] != 'click'
                    or type(action['element_index']) is not int
                    or action['element_index'] < 0
                    or risk_class not in ('confirm', 'preapproved') or approved is not True
                    or 'action.click.save_panel_guard' not in getattr(self, 'capabilities', ())):
                return {'type': 'error', 'error': 'save_panel_guard_unavailable',
                        'effect': 'not_started'}
        if action.get('name') == 'drag':
            from .native_drag import drag_problem
            problem = drag_problem(action)
            if problem:
                return {'type':'error','error':'invalid_drag','effect':'not_started','detail':problem}
        if action.get('name') == 'window_input':
            from .native_window_payload import window_input_problem, WINDOW_INPUT_CAPABILITIES
            problem = window_input_problem(action)
            if problem or not WINDOW_INPUT_CAPABILITIES <= set(getattr(self, 'capabilities', ())):
                return {'type':'error', 'error':'window_input_unavailable', 'effect':'not_started', 'detail':problem}
            if risk_class not in ('confirm','preapproved') or approved is not True:
                return {'type':'error','error':'window_input_authorization_required','effect':'not_started'}
        if action.get('name') == 'menu' and 'text' in action \
                and 'action.menu.prepared_text' not in getattr(self, 'capabilities', ()):
            return {'type': 'error', 'error': 'menu_text_unavailable', 'effect': 'not_started'}
        if action.get('name') == 'menu' and 'focused_document' in action \
                and 'action.menu.focused_document' not in getattr(self, 'capabilities', ()):
            # An older helper ignores the field and presses anyway — Save on
            # whatever is in front. Refused before anything is sent (Codex
            # review of 31955f0).
            return {'type': 'error', 'error': 'focused_document_guard_unavailable',
                    'effect': 'not_started'}
        if submit_authorized is not False:
            # Only replay sets this, after checking the step's submit contract.
            if (submit_authorized is not True or action.get('name') != 'press_key'
                    or action.get('key') != 'Return'
                    or 'press_key.return_bound' not in getattr(self, 'capabilities', ())):
                return {'type': 'error', 'error': 'submit_authorization_invalid',
                        'effect': 'not_started'}
        if action.get('name') in ('click_point', 'drag', 'hover', 'vroid_drag', 'vroid_focus'):
            if risk_class not in ('confirm','preapproved') or approved is not True:
                return {'type':'error','error':'coordinate_authorization_required','effect':'not_started'}
            if ('action.' + action['name'] if action['name'] in ('drag','hover','vroid_drag','vroid_focus') else 'action.click_point') not in getattr(self,'capabilities',()):
                return {'type':'error','error':'coordinate_authorization_required','effect':'not_started',
                        'detail':'helper does not support authorized window points'}
        if risk_class not in RISK_CLASSES:
            return {"type": "error", "error": "unknown_risk_class",
                    "effect": "not_started",
                    "detail": f"모르는 위험 등급이라 실행하지 않았습니다: "
                              f"{risk_class!r}"}
        if risk_class == "blocked":
            # Blocked means nobody could say what this would do. There is no
            # approval that fixes that, so there is nothing to ask.
            return {"type": "error", "error": "blocked",
                    "effect": "not_started",
                    "detail": intent_text or "무슨 일이 일어날지 확정할 수 없습니다"}
        if risk_class == "handoff":
            return {"type": "handoff_request", "reason": intent_text}
        if risk_class in ("confirm", "preapproved") and not approved:
            return {"type": "confirm_request", "what": intent_text,
                    "risk_class": risk_class}
        msg = {"type": "act", "obs_id": obs_id, "target": target,
               "action": action}
        if sensitive_input is True:msg['sensitive_input_authorized']=True
        if credential_origin is not None:
            msg['credential_origin'] = credential_origin
        if save_panel_token is not None:
            msg['save_panel_token'] = save_panel_token
        if action.get('name') in ('click_point', 'drag', 'hover', 'vroid_drag', 'vroid_focus'):
            msg['coordinate_authorized'] = True
        if action.get('name') == 'window_input':
            msg['window_input_authorized'] = True
        if submit_authorized is True:
            msg['submit_authorized'] = True
        if live_binding is not None:
            msg['live_binding'] = live_binding
        if action.get("name") in ("click", "click_point", "drag", "hover", "vroid_drag", "vroid_focus", "prepare_window", "press_key", "window_input"):
            from .model_budget import remaining_model_seconds
            # Capture before computing remaining time; never extend the budget
            # by serialization or time spent waiting for the helper.
            started = time.monotonic()
            try:
                msg["click_deadline_uptime"] = started + remaining_model_seconds(5)
            except TimeoutError:
                return {"type": "error", "error": "input_deadline_expired",
                        "effect": "not_started"}
        if expect:
            msg["expect"] = expect
        before = dict(getattr(self, '_seen_trees', {}))
        r = self._send(msg)
        if r.get("type") == "acted" and action.get("name") != "read":
            self._last_action_at = time.monotonic()
            self._before_action = before
        if target == 'com.apple.TextEdit' and action.get('name') == 'menu':
            from .textedit_receipt import explain_save_as_menu_refusal
            return explain_save_as_menu_refusal(action.get('path'), r)
        return r

    def credential_input(self,obs_id,target,element_index,value,*,expected_origin=None,check_only=False,input_method=None):
        action={'name':'read' if check_only else 'set_value','element_index':element_index}
        if not check_only:
            action['value']=value
            if input_method is not None:action['input_method']=input_method
        r=self.act(obs_id,target,action,risk_class='preapproved',approved=True,
                   credential_origin=expected_origin or '')
        return {'type':'credential_ready'} if check_only and r.get('type')=='acted' else r

    def credential_submit(self,obs_id,target,element_index,*,expected_origin=None):
        return self.act(obs_id,target,{'name':'click','element_index':element_index},
            risk_class='preapproved',approved=True,credential_origin=expected_origin or '')

    def probe(self, obs_id, target, element_index):
        return self._send({"type": "probe", "obs_id": obs_id, "target": target,
                           "element_index": element_index})

    def menu_items(self, target, path=None):
        return self._send({"type": "menu_items", "target": target, "path": [] if path is None else path})

    def menu_state(self, target, path):
        """Read a running target's menu over the signed channel; never invoke it."""
        return self._send({"type": "menu_state", "target": target, "path": path})

    def selection(self, target):
        return self._send({"type": "selection", "target": target})

    def capture(self, target, *, obs_id=None, window_index=None, path=None,
                timeout_seconds=5, element_index=None):
        """A picture of one observed window, taken by the side that holds the grant.

        The screen-recording permission belongs here for the same reason the
        accessibility one does: on a shared Python interpreter it would be a
        permission every script on that interpreter holds, and a screenshot
        reaches further than a click.

        The helper writes the PNG to a file it owns and answers with the path,
        so the pixels never travel through the frame. `path` copies it where
        the caller asked and says so; the original stays until the caller
        removes it.
        """
        if (type(timeout_seconds) not in (int, float)
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 10):
            raise ValueError('capture timeout must be finite, positive, and at most 10')
        if (window_index is not None
                and (type(window_index) is not int or not 0 <= window_index < 64)):
            raise ValueError('invalid capture window index')
        if element_index is not None and (type(element_index) is not int or not 0 <= element_index < 100000
                                          or window_index is not None):
            raise ValueError('invalid capture element index')
        if obs_id is None:
            return {"type": "error", "error": "stale_observation",
                    "effect": "not_started",
                    "detail": "observe first: a capture is of an OBSERVED window"}
        message = {"type": "capture", "target": target, "obs_id": obs_id,
                   "timeout_seconds": timeout_seconds}
        if window_index is not None:
            message["window_index"] = window_index
        if element_index is not None:
            message["element_index"] = element_index
        answer = self._send(message)
        if answer.get("type") == "capture" and path is not None:
            import hashlib
            import shutil
            created = False
            try:
                # A screenshot destination is a new private artifact. Do not
                # truncate an existing file, including one reached by a symlink.
                with open(answer["path"], 'rb') as source:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    created = True
                    with os.fdopen(fd, 'wb') as destination:
                        shutil.copyfileobj(source, destination)
                with open(path, 'rb') as copied:
                    digest = hashlib.file_digest(copied, 'sha256').hexdigest()
                if digest != answer.get('sha256'):
                    raise OSError('capture artifact digest mismatch')
                answer = {**answer, "path": str(path), "helper_path": answer["path"]}
                # The verified copy is the artifact now. The helper's PNG is a
                # screenshot nobody else reads, and it used to stay in $TMPDIR.
                source = answer["helper_path"]
                if os.path.basename(os.path.dirname(source)).startswith("haejo-capture-"):
                    try:
                        os.unlink(source)
                    except OSError:
                        pass
            except OSError as exc:
                if created:
                    os.unlink(path)
                return {"type": "error", "error": "visual_read_failed",
                        "effect": "not_started", "detail": str(exc)}
        return answer

    def save_panel(self, obs_id, target, window_element_index=None, *, panel_token=None,
                   document_token=None, require_format=False, commit_element_index=None):
        """Read observation-bound settings; this never authorizes Save.

        commit_element_index names the panel by its observed commit button
        (exclusive with window_element_index): no new observation is taken, so
        the click event's obs_id stays current, and the returned commit control
        must be exactly that button.
        """
        by_commit = commit_element_index is not None
        index = commit_element_index if by_commit else window_element_index
        if by_commit and 'evidence.save_panel.commit_selector' not in self.capabilities:
            return {'type': 'error', 'error': 'save_panel_unavailable', 'effect': 'not_started',
                    'detail': 'helper does not select a save panel by its commit control'}
        if (not isinstance(obs_id, str) or not obs_id.strip() or len(obs_id) > 128
                or not isinstance(target, str) or not target
                or (by_commit and window_element_index is not None)
                or type(index) is not int or not 0 <= index < 5000
                or type(require_format) is not bool
                or (panel_token is not None and (not isinstance(panel_token, str)
                    or not panel_token or len(panel_token) > 128))
                or (document_token is not None and (target != 'com.apple.TextEdit'
                    or not isinstance(document_token, str) or not document_token or len(document_token) > 128))):
            return {'type': 'error', 'error': 'save_panel_unavailable', 'effect': 'not_started',
                    'detail': 'invalid save panel observation request'}
        if 'evidence.save_panel' not in self.capabilities:
            return {'type': 'error', 'error': 'save_panel_unavailable', 'effect': 'not_started',
                    'detail': 'helper lacks save-panel observation capability'}
        message = {'type': 'save_panel', 'target': target, 'obs_id': obs_id,
                   'commit_element_index' if by_commit else 'window_element_index': index,
                   'require_format': require_format}
        if panel_token is not None:
            message['panel_token'] = panel_token
        if document_token is not None:
            message['document_token'] = document_token
        reply = self._send(message)
        if by_commit and isinstance(reply, dict) and reply.get('type') == 'save_panel':
            action = (reply.get('commit_control') or {}).get('action') if isinstance(reply.get('commit_control'), dict) else None
            if not isinstance(action, dict) or action.get('element_index') != commit_element_index:
                return {'type': 'error', 'error': 'save_panel_unavailable', 'effect': 'not_started',
                        'detail': 'observed commit control is not the requested button'}
        return reply

    def document_rtf_export(self, target, document_token, *, max_utf16_units=1000000,
                            timeout_seconds=3):
        """Export the pinned AX text range; never certify its original format."""
        if (target != 'com.apple.TextEdit' or not isinstance(document_token, str)
                or not document_token or len(document_token) > 128
                or type(max_utf16_units) is not int or not 0 <= max_utf16_units <= 1000000
                or type(timeout_seconds) not in (int, float)
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 6
                or 'evidence.document_rtf_export' not in getattr(self, 'capabilities', ())):
            return {'type':'error', 'error':'document_rtf_export_unavailable', 'effect':'not_started'}
        response = self._send({'type':'document_rtf_export', 'target':target,
            'document_token':document_token, 'max_utf16_units':max_utf16_units,
            'timeout_seconds':timeout_seconds})
        if not isinstance(response, dict):
            return {'type':'error', 'error':'document_rtf_export_unavailable', 'effect':'not_started'}
        if response.get('type') != 'document_rtf_export':
            return response
        import base64
        import hashlib
        import re
        try:
            encoded = response['rtf_base64']
            count = response['utf16_length']
            if (response.get('document_token') != document_token
                    or type(count) is not int or not 0 <= count <= max_utf16_units
                    or not isinstance(encoded, str) or len(encoded) > 4 * ((2097152 + 2) // 3)
                    or any(response.get(k) is not False for k in
                        ('source_format_verified', 'attachment_completeness_verified', 'authorizes_save'))
                    or response.get('evidence_kind') != 'ax_range_rtf_export'
                    or not isinstance(response.get('text_sha256'), str)
                    or re.fullmatch('[0-9a-f]{64}', response['text_sha256']) is None
                    or 'document_path' not in response):
                raise ValueError('invalid document export metadata')
            raw = base64.b64decode(encoded, validate=True)
            if (not raw.startswith(b'{\\rtf') or len(raw) > 2097152
                    or base64.b64encode(raw).decode('ascii') != encoded
                    or hashlib.sha256(raw).hexdigest() != response.get('rtf_sha256')):
                raise ValueError('invalid document export bytes')
            if response['document_path'] is not None:
                from .native_document import validate_document_selection_path
                validate_document_selection_path(response['document_path'])
        except (KeyError, ValueError, TypeError, UnicodeError):
            return {'type':'error', 'error':'document_rtf_export_unavailable', 'effect':'not_started'}
        return response

    def document_attachment_metadata(self, target, document_token, *, max_utf16_units=100000,
                                     timeout_seconds=3):
        """Live attributed attachment references; never certify payload bytes."""
        unavailable = {'type':'error', 'error':'document_attachment_metadata_unavailable', 'effect':'not_started'}
        if (target != 'com.apple.TextEdit' or not isinstance(document_token, str)
                or not document_token or len(document_token) > 128
                or type(max_utf16_units) is not int or not 0 <= max_utf16_units <= 100000
                or type(timeout_seconds) not in (int, float)
                or not 0 < timeout_seconds <= 6
                or 'evidence.document_attachment_metadata' not in getattr(self, 'capabilities', ())):
            return unavailable
        response = self._send({'type':'document_attachment_metadata', 'target':target,
            'document_token':document_token, 'max_utf16_units':max_utf16_units,
            'timeout_seconds':timeout_seconds})
        if (isinstance(response, dict) and response.get('type') == 'error'
                and response.get('error') == unavailable['error']
                and response.get('reason_code') in {
                    'request_invalid_or_pin_missing','document_identity_unavailable',
                    'document_text_unavailable','attributed_metadata_unavailable',
                    'metadata_changed_during_read','document_identity_changed'}):
            return {**unavailable, 'reason_code':response['reason_code']}
        import re
        try:
            if not isinstance(response, dict) or response.get('type') != 'document_attachment_metadata':
                return unavailable
            allowed = {'type','document_token','document_path','utf16_length','text_sha256','occurrences',
                       'evidence_kind','sampled_stable','proves_no_intermediate_change','source_format_verified',
                       'attachment_completeness_verified','attachment_payload_verified','authorizes_save'}
            count = response['utf16_length']
            rows = response['occurrences']
            if (set(response) - {'coordination_elapsed_ms'} != allowed or response['document_token'] != document_token
                    or type(count) is not int or not 0 <= count <= max_utf16_units
                    or response['evidence_kind'] != 'ax_attributed_attachment_metadata'
                    or response['sampled_stable'] is not True
                    or any(response[k] is not False for k in ('proves_no_intermediate_change','source_format_verified',
                        'attachment_completeness_verified','attachment_payload_verified','authorizes_save'))
                    or not isinstance(response['text_sha256'], str)
                    or re.fullmatch('[0-9a-f]{64}', response['text_sha256']) is None
                    or type(rows) is not list or len(rows) > 256):
                raise ValueError('invalid attachment metadata')
            previous = -1
            for row in rows:
                if (type(row) is not dict or set(row) != {'utf16_index','ax_attachment_present','ax_element_reference'}
                        or type(row['utf16_index']) is not int or not previous < row['utf16_index'] < count
                        or type(row['ax_attachment_present']) is not bool
                        or type(row['ax_element_reference']) is not bool
                        or (row['ax_element_reference'] and not row['ax_attachment_present'])):
                    raise ValueError('invalid attachment occurrence')
                previous = row['utf16_index']
            if response['document_path'] is not None:
                from .native_document import validate_document_selection_path
                validate_document_selection_path(response['document_path'])
        except (KeyError, ValueError, TypeError, UnicodeError):
            return unavailable
        return response

    def document_window_status(self, target, document_token):
        """Read a pinned window's lifecycle; errors never mean absence."""
        unavailable = {'type':'error', 'error':'document_window_status_unavailable', 'effect':'not_started'}
        if (target != 'com.apple.TextEdit' or not isinstance(document_token, str)
                or not document_token or len(document_token) > 128
                or 'evidence.document_window_status' not in getattr(self, 'capabilities', ())):
            return unavailable
        result = self._send({'type':'document_window_status', 'target':target,
                             'document_token':document_token})
        # ParallelSession adds timing after handling an otherwise valid reply.
        # Timing is diagnostic metadata, not part of the document identity.
        fields = set(result) - {'coordination_elapsed_ms'} if type(result) is dict else set()
        if (type(result) is dict and fields == {'type','error','effect','reason_code'}
                and result.get('type') == 'error' and result.get('error') == unavailable['error']
                and result.get('effect') == 'not_started' and isinstance(result.get('reason_code'),str)
                and result['reason_code'] in DOCUMENT_WINDOW_STATUS_REASONS):
            return {**unavailable, 'reason_code':result['reason_code']}
        if (type(result) is not dict or result.get('type') != 'document_window_status'
                or fields != {'type','document_token','state','same_process_verified'}
                or result['document_token'] != document_token
                or result['state'] not in ('open','closed')
                or result['same_process_verified'] is not True):
            return unavailable
        return result

    def document_text(self, target, document_token=None, *, max_utf16_units=1000000,
                      document_path=None, obs_id=None, window_element_index=None):
        """A pinned document's complete text, read over the signed channel.

        The same shape `Driver.document_text` answers with, and the same thing
        it refuses to claim: this witnesses what a document contains and where
        it lives, never its source format or where a save panel would put it.

        Malformed arguments are refused here as well as at the launcher and in
        the helper. Sending them on would make this end the one place a caller
        could get a different answer from the same request.
        """
        if (type(max_utf16_units) is not int or isinstance(max_utf16_units, bool)
                or not 0 <= max_utf16_units <= 1000000):
            return {"type": "error", "error": "document_snapshot_unavailable",
                    "effect": "not_started", "detail": "invalid max_utf16_units"}
        if document_path is not None:
            from .native_document import validate_document_selection_path, DocumentSnapshotError
            try:
                validate_document_selection_path(document_path)
                if document_token is not None or target != 'com.apple.TextEdit':
                    raise DocumentSnapshotError('invalid document selector combination')
            except DocumentSnapshotError as exc:
                return {'type':'error', 'error':'document_snapshot_unavailable',
                        'effect':'not_started', 'detail':str(exc)}
            if 'evidence.document_text.path_selector' not in getattr(self, 'capabilities', ()):
                return {'type':'error', 'error':'document_snapshot_unavailable', 'effect':'not_started',
                        'detail':'helper does not support document path selection'}
        from .protocol import DOCUMENT_WINDOW_SELECTOR_CAPABILITY, window_selector_problem
        problem = window_selector_problem(obs_id, window_element_index,
                                          document_token=document_token, document_path=document_path)
        if problem or (obs_id is not None and target != 'com.apple.TextEdit'):
            return {'type':'error', 'error':'document_snapshot_unavailable', 'effect':'not_started',
                    'detail':problem or 'window selector requires TextEdit'}
        if obs_id is not None and DOCUMENT_WINDOW_SELECTOR_CAPABILITY not in getattr(self, 'capabilities', ()):
            return {'type':'error', 'error':'document_snapshot_unavailable', 'effect':'not_started',
                    'detail':'helper does not support observed-window document selection'}
        message = {"type": "document_text", "target": target,
                   "max_utf16_units": max_utf16_units}
        if obs_id is not None:
            message.update(obs_id=obs_id, window_element_index=window_element_index)
        if document_token is not None:
            if not isinstance(document_token, str) or not document_token or len(document_token)>128:
                return {"type": "error", "error": "document_snapshot_unavailable",
                        "effect": "not_started", "detail": "invalid document token"}
            message["document_token"] = document_token
        if document_path is not None:
            message['document_path'] = document_path
        return self._send(message)

    def document_mode(self, target, document_token):
        """A pinned document's editing mode from TextEdit's Format menu.

        Read only; never a source-format certificate. Any other shape is refused.
        """
        unavailable = {'type':'error', 'error':'document_mode_unavailable', 'effect':'not_started'}
        from .protocol import DOCUMENT_MODE_CAPABILITY
        if (target != 'com.apple.TextEdit' or not isinstance(document_token, str)
                or not document_token or len(document_token) > 128
                or DOCUMENT_MODE_CAPABILITY not in getattr(self, 'capabilities', ())):
            return unavailable
        response = self._send({'type':'document_mode', 'target':target, 'document_token':document_token})
        if not isinstance(response, dict) or response.get('type') != 'document_mode':
            return response if isinstance(response, dict) and response.get('type') == 'error' else unavailable
        witness = response.get('witness')
        if (set(response) - {'coordination_elapsed_ms'} != {'type','document_token','editing_mode','witness','edited','source_format_verified'}
                or response['document_token'] != document_token
                or response['editing_mode'] not in ('rich_text', 'plain_text')
                or response['source_format_verified'] is not False
                or response['edited'] not in (True, False, None)
                or not isinstance(witness, dict)
                or set(witness) != {'source','menu_title','menu_enabled','title_current_verified','main_window_before','main_window_after'}
                or type(witness['menu_enabled']) is not bool
                or witness['title_current_verified'] is not witness['menu_enabled']
                or witness['source'] != 'format_menu' or witness['main_window_before'] is not True
                or witness['main_window_after'] is not True or not isinstance(witness['menu_title'], str)):
            return unavailable
        from .native_document import document_mode_from_format_menu, DocumentModeUnavailable
        try:
            mode, _ = document_mode_from_format_menu([(witness['menu_title'], witness['menu_enabled'])])
        except DocumentModeUnavailable:
            return unavailable
        return response if mode == response['editing_mode'] else unavailable

    def wait_until(self, target, predicate, timeout_ms=4000, poll_ms=250, *, search_pages=False, yield_between=False):
        """As the in-process driver; search_pages only for presence predicates.

        yield_between: a read-only wait gives the app back between polls, so
        another Haejo client can act on it meanwhile (a 30-second wait used to
        refuse every other command with target_busy). A busy app is then just
        another poll that saw nothing yet."""
        from .observation_state import retryable_observation_error
        from .observation_wait import match_in_pages
        from .protocol import CONTINUATION_CAPABILITY
        search_pages = bool(search_pages) and CONTINUATION_CAPABILITY in getattr(self, 'capabilities', ())
        deadline = time.monotonic() + timeout_ms / 1000
        from .observation_wait import poll_gaps
        gaps = poll_gaps(poll_ms)
        last = None
        pages_checked = 0
        while True:
            # The predicate is the readiness witness. Check immediately;
            # sleeping first adds a second wait ahead of the polling loop.
            obs = self.observe(target, _settle_after_action=False)
            if not yield_between:
                last = obs
            if obs.get("type") == "observation" and predicate(obs["tree"]):
                return obs
            if search_pages and obs.get("type") == "observation":
                page, read = match_in_pages(self.observe, target, predicate, obs, deadline=deadline)
                pages_checked += read
                if page is not None:
                    return {**page, "observation_pages_checked": pages_checked}
            busy = yield_between and obs.get("error") == "target_busy"
            if obs.get("type") != "observation" and not busy and not retryable_observation_error(obs):
                return obs
            if obs.get("type") == "observation":
                last = obs
            if time.monotonic() >= deadline:
                if last is None or last.get("type") != "observation":
                    return obs
                return {"type": "timeout", "last_obs": last,
                        **({"observation_pages_checked": pages_checked} if search_pages else {})}
            if yield_between and 'session.release_targets' in getattr(self, 'capabilities', ()):
                self.release_targets()
            time.sleep(min(next(gaps), max(0, deadline - time.monotonic())))


# The L2 surface is transport-independent: observe/act/wait_until only need a
# `_send`, so the inherited-socket driver borrows the spawn driver's
# implementations rather than keeping a second copy in step with the first.
for _name in ("document_mode", "release_targets", "foreground_begin", "foreground_end", "windows", "scope_window", "select_tab", "identity", "list_targets", "app_control_allowed", "observe", "_settled", "act", "credential_input", "credential_submit", "probe",
              "selection", "menu_state", "menu_items", "document_text", "document_window_status", "document_rtf_export", "document_attachment_metadata", "save_panel", "capture",
              "wait_until"):
    impl = getattr(HelperDriver, _name)
    setattr(InheritedHelperDriver, _name, impl)
