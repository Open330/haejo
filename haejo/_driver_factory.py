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
