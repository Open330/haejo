"""Windows transport for menu approval: one JSON line each way over a named pipe.

CPython on Windows has no AF_UNIX, so the Haejo Windows app serves the same
protocol on `\\\\.\\pipe\\haejo-approval-<user SID>`. The pipe is created with
an owner-only DACL; before sending anything the client also checks that the
process serving the pipe runs as this same user, so a pipe another account
created under that name first is never asked (and never answers).

Every failure raises OSError, which menu_approval turns into MenuUnavailable:
approval then fails closed.
"""
from __future__ import annotations

import ctypes
import sys
import time

PIPE_PREFIX = r'\\.\pipe\haejo-approval-'
MAX_REPLY = 1 << 20

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000
_SECURITY_SQOS_PRESENT = 0x00100000
_SECURITY_IDENTIFICATION = 0x00010000
_ERROR_FILE_NOT_FOUND = 2
_ERROR_PIPE_BUSY = 231
_ERROR_IO_PENDING = 997
_ERROR_MORE_DATA = 234
_ERROR_BROKEN_PIPE = 109
_WAIT_OBJECT_0 = 0
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_INVALID_HANDLE = ctypes.c_void_p(-1).value


def _api():
    from ctypes import wintypes as w
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    adv = ctypes.WinDLL('advapi32', use_last_error=True)

    class OVERLAPPED(ctypes.Structure):
        _fields_ = [('Internal', ctypes.c_void_p), ('InternalHigh', ctypes.c_void_p),
                    ('Offset', w.DWORD), ('OffsetHigh', w.DWORD), ('hEvent', w.HANDLE)]

    def sig(fn, res, *args):
        fn.restype, fn.argtypes = res, list(args)
        return fn
    api = {
        'OVERLAPPED': OVERLAPPED,
        'CreateFileW': sig(k32.CreateFileW, w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p,
                           w.DWORD, w.DWORD, w.HANDLE),
        'WaitNamedPipeW': sig(k32.WaitNamedPipeW, w.BOOL, w.LPCWSTR, w.DWORD),
        'GetNamedPipeServerProcessId': sig(k32.GetNamedPipeServerProcessId, w.BOOL, w.HANDLE,
                                           ctypes.POINTER(w.ULONG)),
        'OpenProcess': sig(k32.OpenProcess, w.HANDLE, w.DWORD, w.BOOL, w.DWORD),
        'GetCurrentProcess': sig(k32.GetCurrentProcess, w.HANDLE),
        'CloseHandle': sig(k32.CloseHandle, w.BOOL, w.HANDLE),
        'CreateEventW': sig(k32.CreateEventW, w.HANDLE, ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR),
        'WriteFile': sig(k32.WriteFile, w.BOOL, w.HANDLE, ctypes.c_void_p, w.DWORD,
                         ctypes.POINTER(w.DWORD), ctypes.c_void_p),
        'ReadFile': sig(k32.ReadFile, w.BOOL, w.HANDLE, ctypes.c_void_p, w.DWORD,
                        ctypes.POINTER(w.DWORD), ctypes.c_void_p),
        'GetOverlappedResult': sig(k32.GetOverlappedResult, w.BOOL, w.HANDLE, ctypes.c_void_p,
                                   ctypes.POINTER(w.DWORD), w.BOOL),
        'WaitForSingleObject': sig(k32.WaitForSingleObject, w.DWORD, w.HANDLE, w.DWORD),
        'CancelIoEx': sig(k32.CancelIoEx, w.BOOL, w.HANDLE, ctypes.c_void_p),
        'LocalFree': sig(k32.LocalFree, ctypes.c_void_p, ctypes.c_void_p),
        'OpenProcessToken': sig(adv.OpenProcessToken, w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)),
        'GetTokenInformation': sig(adv.GetTokenInformation, w.BOOL, w.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                   w.DWORD, ctypes.POINTER(w.DWORD)),
        'ConvertSidToStringSidW': sig(adv.ConvertSidToStringSidW, w.BOOL, ctypes.c_void_p,
                                      ctypes.POINTER(w.LPWSTR)),
    }
    return api


def _error(what: str) -> OSError:
    code = ctypes.get_last_error()
    return OSError(code, f'{what} failed ({code})')


def _process_user_sid(api, process) -> str:
    """String SID of the account a process runs as."""
    from ctypes import wintypes as w
    token = w.HANDLE()
    if not api['OpenProcessToken'](process, _TOKEN_QUERY, ctypes.byref(token)):
        raise _error('OpenProcessToken')
    try:
        size = w.DWORD()
        api['GetTokenInformation'](token, _TOKEN_USER, None, 0, ctypes.byref(size))
        if not 0 < size.value <= 4096:
            raise _error('GetTokenInformation')
        buffer = ctypes.create_string_buffer(size.value)
        if not api['GetTokenInformation'](token, _TOKEN_USER, buffer, size, ctypes.byref(size)):
            raise _error('GetTokenInformation')
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER.User.Sid
        text = w.LPWSTR()
        if not api['ConvertSidToStringSidW'](sid, ctypes.byref(text)):
            raise _error('ConvertSidToStringSidW')
        try:
            return text.value
        finally:
            api['LocalFree'](text)
    finally:
        api['CloseHandle'](token)


def current_user_sid() -> str:
    api = _api()
    return _process_user_sid(api, api['GetCurrentProcess']())


def pipe_name(sid: str | None = None) -> str:
    return PIPE_PREFIX + (sid or current_user_sid())


def _server_sid(api, pipe) -> str:
    from ctypes import wintypes as w
    pid = w.ULONG()
    if not api['GetNamedPipeServerProcessId'](pipe, ctypes.byref(pid)):
        raise _error('GetNamedPipeServerProcessId')
    process = api['OpenProcess'](_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not process:
        raise _error('OpenProcess')
    try:
        return _process_user_sid(api, process)
    finally:
        api['CloseHandle'](process)


def _wait(api, pipe, overlapped, deadline, what):
    from ctypes import wintypes as w
    remaining = max(0, int((deadline - time.monotonic()) * 1000))
    if api['WaitForSingleObject'](overlapped.hEvent, remaining) != _WAIT_OBJECT_0:
        api['CancelIoEx'](pipe, ctypes.byref(overlapped))
        done = w.DWORD()
        api['GetOverlappedResult'](pipe, ctypes.byref(overlapped), ctypes.byref(done), True)
        raise TimeoutError(f'{what} timed out')
    done = w.DWORD()
    if not api['GetOverlappedResult'](pipe, ctypes.byref(overlapped), ctypes.byref(done), False):
        code = ctypes.get_last_error()
        if code != _ERROR_MORE_DATA:
            raise OSError(code, f'{what} failed ({code})')
    return done.value


def call(payload: bytes, timeout: float, name: str | None = None) -> bytes:
    """Send one line and read one line back. Raises OSError (TimeoutError included)."""
    if sys.platform != 'win32':
        raise OSError('named pipes are Windows-only')
    from ctypes import wintypes as w
    api = _api()
    own = current_user_sid()
    name = name or pipe_name(own)
    deadline = time.monotonic() + timeout
    while True:
        # Identification level: the server may check who we are, never act as us.
        pipe = api['CreateFileW'](name, _GENERIC_READ | _GENERIC_WRITE, 0, None, _OPEN_EXISTING,
                                  _FILE_FLAG_OVERLAPPED | _SECURITY_SQOS_PRESENT | _SECURITY_IDENTIFICATION, None)
        if pipe and pipe != _INVALID_HANDLE:
            break
        code = ctypes.get_last_error()
        if code != _ERROR_PIPE_BUSY or time.monotonic() >= deadline:
            raise OSError(code, 'Haejo app is not answering' if code == _ERROR_FILE_NOT_FOUND else f'pipe open failed ({code})')
        api['WaitNamedPipeW'](name, 500)
    event = None
    try:
        if _server_sid(api, pipe) != own:
            raise PermissionError('the approval pipe is served by another account')
        event = api['CreateEventW'](None, True, False, None)
        if not event:
            raise _error('CreateEventW')
        overlapped = api['OVERLAPPED'](hEvent=event)
        data = ctypes.create_string_buffer(payload, len(payload))
        written = w.DWORD()
        if not api['WriteFile'](pipe, data, len(payload), ctypes.byref(written), ctypes.byref(overlapped)):
            if ctypes.get_last_error() != _ERROR_IO_PENDING:
                raise _error('WriteFile')
        if _wait(api, pipe, overlapped, deadline, 'write') != len(payload):
            raise OSError('short write')
        reply = b''
        chunk = ctypes.create_string_buffer(65536)
        while not reply.endswith(b'\n'):
            overlapped = api['OVERLAPPED'](hEvent=event)
            got = w.DWORD()
            if not api['ReadFile'](pipe, chunk, len(chunk), ctypes.byref(got), ctypes.byref(overlapped)):
                code = ctypes.get_last_error()
                if code == _ERROR_BROKEN_PIPE:
                    break
                if code not in (_ERROR_IO_PENDING, _ERROR_MORE_DATA):
                    raise OSError(code, f'ReadFile failed ({code})')
            try:
                n = _wait(api, pipe, overlapped, deadline, 'read')
            except OSError as error:
                if error.errno == _ERROR_BROKEN_PIPE:
                    break
                raise
            if n == 0:
                break
            reply += chunk.raw[:n]
            if len(reply) > MAX_REPLY:
                raise OSError('reply too large')
        return reply
    finally:
        if event:
            api['CloseHandle'](event)
        api['CloseHandle'](pipe)
