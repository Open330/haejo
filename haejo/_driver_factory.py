"""The one place a command gets its L2 driver.

`haejo.cli` re-exports these names unchanged (`haejo.cli._make_driver` is the
same function), so every CLI call site and patch point stays where it was.
Haejo Live imports this module directly: it needs the driver, not the agent
and Flow layers that importing `haejo.cli` would load first.
"""
import sys
from contextvars import ContextVar

_execution_journal = ContextVar('haejo_execution_journal', default=None)


class _JournalUnavailable(Exception):
    pass


class DirectPermissionMissing(RuntimeError):
    """The in-process driver has no Accessibility grant.

    Installed Haejo gives that grant to Haejo Helper, never to Python, so this
    is almost always a command typed without --helper."""
    code = "accessibility_permission_missing"
    detail = ("이 명령은 Haejo Helper를 거치지 않아 앱을 조작할 권한이 없어요. "
              "같은 명령 끝에 --helper를 붙여 다시 실행하세요. "
              "그래도 안 되면 haejo doctor로 권한을 확인하세요.")

    def __init__(self, effect="not_started"):
        self.effect = effect
        super().__init__(f"{self.code}: {self.detail}")

    def result(self):
        return {"type": "error", "error": self.code, "effect": self.effect, "detail": self.detail}


def _make_driver(argv):
    """--helper uses the signed Swift helper (which holds the permissions);
    otherwise the in-process Python driver. Same L2 protocol either way."""
    if sys.platform == "win32":
        # UI Automation needs no OS permission grant, so there is no signed
        # helper to hold one; --helper cannot be honoured and is refused.
        if "--helper" in argv:
            raise SystemExit("--helper is macOS-only; on Windows run without it")
        from .windows_driver import WindowsDriver
        driver = WindowsDriver()
    elif "--helper" in argv:
        # Fail closed: --helper asks to run with the permission boundary in
        # place, so falling back to the in-process driver would run the task
        # with exactly the privileges the flag exists to avoid.
        from .helper import InheritedHelperDriver
        driver = InheritedHelperDriver()
    else:
        from .driver import Driver
        driver = Driver()
    return _with_journal(driver)


def _with_journal(driver):
    from .access_log import current, AccessLoggingDriver
    log = current.get()
    if log is not None and not isinstance(driver, AccessLoggingDriver):
        driver = AccessLoggingDriver(driver, log)
    scope = _execution_journal.get()
    if scope is None:
        return driver
    from .dispatch_journal import DurableDispatchDriver
    directory, stack = scope
    try:
        return stack.enter_context(DurableDispatchDriver(driver, directory))
    except (OSError, ValueError):
        raise _JournalUnavailable from None
