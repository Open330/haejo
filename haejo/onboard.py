"""Permission onboarding wizard.

For the target user (someone uncomfortable with computers), granting macOS
Accessibility permission is the single biggest drop-off point. This wizard
checks each capability, and for a missing one it opens the exact System Settings
pane and gives one plain-language instruction — never a wall of steps.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


_RELEASES = "https://github.com/Open330/haejo/releases"
_INSTALLED_DOCTOR = "~/.local/bin/haejo doctor --check --json"

# The PyObjC bridge costs ~0.3 s to load; it is imported where a check runs, so
# `haejo do --helper` does not pay for a check the helper answers.


@dataclass
class Check:
    key: str
    ok: bool
    title: str          # plain-language name
    fix_hint: str       # one sentence, what the user does
    settings_url: str   # the exact pane to open


def _screen_recording_ok() -> bool:
    # CGPreflightScreenCaptureAccess reports without prompting.
    try:
        import Quartz
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return False


def check_all() -> list[Check]:
    from ApplicationServices import AXIsProcessTrusted
    ax = AXIsProcessTrusted()
    sr = _screen_recording_ok()
    return [
        # macOS 27 renamed this pane: Privacy & Security > Accessibility is now
        # "Device Control and Data Access". The deep link below still resolves,
        # but a person reading only the old name cannot find it (measured on
        # 26A428), so both are said. 27.3 renamed it again and replaced the
        # switch with a list of apps the person picks.
        Check("accessibility", ax, "앱 조작 권한(손쉬운 사용 / Device Control and Data Access / System & App Protection Override)",
              "목록에서 이 앱을 켜주세요(macOS 27.3부터는 + 로 추가하고 조작할 앱을 고릅니다). 그러면 버튼을 대신 눌러드릴 수 있어요.",
              "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"),
        Check("screen_recording", sr, "화면 읽기 권한(화면 및 시스템 오디오 녹음)",
              "목록에서 이 앱을 켜주세요. 스크린샷이 필요한 앱에서만 씁니다.",
              "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"),
    ]


def _screen_recording_for(c: "Check", helper: dict) -> "Check":
    """The screen-recording line, about the process that will actually capture.

    When the signed helper does the work, the grant that matters is the
    helper's, and only the helper can say whether it has it. Otherwise it is
    this interpreter's — named, because "enable this app" left people looking
    for an app called "this app".
    """
    from dataclasses import replace
    if helper.get("built"):
        name = helper.get("screen_name") or helper.get("name") or "Haejo Helper"
        hint = f"목록에서 '{name}' 를 켜주세요. 창 이미지가 필요한 기능에서만 씁니다."
        if helper.get("trusted") is False and "screen_capture" not in helper:
            # The helper never answered, so the grant may well be on already.
            hint = "켜져 있는지 아직 확인하지 못했어요. 위 항목을 먼저 해결한 뒤 다시 확인하세요."
        return replace(c, ok=helper.get("screen_capture") is True,
                       title=f"화면 읽기 권한(화면 및 시스템 오디오 녹음) — '{name}'", fix_hint=hint)
    import os, sys
    name = os.path.basename(os.path.realpath(sys.executable))
    return replace(c, fix_hint=f"목록에서 '{name}' 을(를) 켜주세요. 창 이미지가 필요한 기능에서만 씁니다.")


def request_accessibility(prompt: bool = True) -> bool:
    """Trigger the system's own Accessibility prompt (one-time)."""
    from ApplicationServices import AXIsProcessTrustedWithOptions
    opts = {"AXTrustedCheckOptionPrompt": True} if prompt else {}
    return bool(AXIsProcessTrustedWithOptions(opts))


def open_settings(url: str) -> None:
    subprocess.run(["open", url], check=False)


def run(interactive: bool = True, narrate=print) -> bool:
    """Guide permission setup and return whether the required checks pass."""
    return _run_checks(interactive, narrate)["ok"]


def status() -> dict:
    """Report Mac permission/session status without opening a settings pane."""
    return _run_checks(interactive=False, narrate=lambda _: None)


def blocker(report) -> tuple[str, str]:
    """(reason code, sentence) for a status() report that is not ready.

    A locked screen or a missing screen session is not a permission problem,
    and sending the person to Settings for it cannot help."""
    screen = report["checks"]["gui_session"]
    if screen["locked"] is True:
        return "screen_locked", "화면이 잠겨 있어요. 잠금을 풀고 다시 실행하세요."
    if screen["attached"] is not True:
        return "gui_session_unavailable", ("이 터미널은 Mac 화면에 연결돼 있지 않아요. "
                                           "Mac에서 직접 연 터미널에서 다시 실행하세요.")
    if screen["locked"] is None:
        return "gui_session_unavailable", "화면이 잠겨 있는지 확인하지 못했어요. Mac 화면을 확인한 뒤 다시 실행하세요."
    return "helper_unavailable", "먼저 권한이 필요해요:  haejo doctor"


def _source_build_available():
    root = Path(__file__).resolve().parents[1]
    return (root / "build.sh").is_file() and (root / "helper/build.sh").is_file()


def _helper_installation_guidance():
    if _source_build_available():
        return {"reason": "helper_not_built", "command": "./build.sh"}
    return {"reason": "app_install_required", "install_url": _RELEASES,
            "command": _INSTALLED_DOCTOR}


def _explain_missing_helper(narrate, guidance):
    if guidance["reason"] == "helper_not_built":
        narrate("○ 서명된 앱 조작(--helper) 도우미가 아직 없어요. 소스 체크아웃에서 ./build.sh를 실행하세요.")
    else:
        narrate("○ 서명된 앱 조작(--helper)에는 Haejo.app 설치가 필요해요.")
        narrate(f"   공증 DMG를 열어 Haejo.app을 Applications에 복사하고 실행하세요. {_RELEASES}")
        narrate(f"   {guidance['command']}")


def _launcher_doctor_command():
    return "./launcher/haejo doctor --check --json" if _source_build_available() else _INSTALLED_DOCTOR


def _run_checks(interactive, narrate):
    locked = None
    try:
        from .session import lock_state
        locked = lock_state().get('locked')
    except Exception:
        pass
    # Opening Settings is only useful once the desktop is known to be unlocked.
    screen_locked = locked is True
    lock_unknown = locked is None
    if screen_locked or lock_unknown:
        interactive = False
    # When the signed helper holds the grant, this interpreter does not need it:
    # the whole point of the helper is that permission lives with a named,
    # single-purpose binary instead of a shared Python.
    helper = {}
    try:
        helper = helper_status()
    except Exception:
        helper = {}
    helper_covers = bool(helper.get("built") and helper.get("trusted"))
    checks = {
        "gui_session": {"attached": None, "locked": locked},
        "keychain": {"available": None, "gui_session": None},
        "helper": {"built": helper.get("built"), "ready": helper.get("trusted"),
                   "name": helper.get("name"), "channel": helper.get("channel")},
    }
    if "apps_not_allowed" in helper:   # macOS 27.3 and later only
        checks["helper"]["apps_not_allowed"] = helper["apps_not_allowed"]

    all_ok = True
    direct_accessibility = None
    for c in check_all():
        if c.key == "accessibility":
            direct_accessibility = bool(c.ok)
            if helper.get("built"):
                from dataclasses import replace
                name = helper.get("name") or "Haejo Helper"
                if helper.get("channel") == "direct" and not helper_covers:
                    c = replace(c, ok=False, title="서명된 도우미 연결",
                                fix_hint=f"서명된 런처로 확인하세요. {_launcher_doctor_command()}")
                else:
                    c = replace(c, ok=helper_covers, title=f"앱 조작 권한 — '{name}'",
                                fix_hint=f"목록에서 '{name}'를 켜주세요. 파이썬에는 권한이 필요 없습니다.")
        if c.key == "screen_recording":
            c = _screen_recording_for(c, helper)
        checks[c.key] = {"ok": bool(c.ok), "required": c.key == "accessibility", "name": c.title}
        if c.ok:
            narrate(f"✓ {c.title} — 이미 켜져 있어요.")
            continue
        required = c.key == "accessibility" and not helper_covers
        mark = "✕" if required else "○"
        narrate(f"{mark} {c.title} — {c.fix_hint}")
        if interactive and required and not helper.get("built"):
            if c.key == "accessibility":
                request_accessibility(prompt=True)   # system dialog
            open_settings(c.settings_url)            # jump straight to the pane
        if required:
            all_ok = False
    # Over-broad grant check. TCC identifies a client by binary, and a venv's
    # python is usually a symlink to a SHARED interpreter — so granting Haejo
    # accessibility grants it to every script run with that interpreter.
    # Verified on this machine: an unrelated /tmp script could read other apps'
    # windows. Users deserve to know that before they click Allow.
    try:
        import os as _os, sys as _sys
        real = _os.path.realpath(_sys.executable)
        shared = ("/uv/python/" in real or "/Cellar/" in real
                  or real.startswith("/usr/bin/") or "/Frameworks/Python" in real)
        if shared and not helper_covers and not helper.get("built"):
            narrate(f"⚠ 권한이 공유 파이썬({_os.path.basename(real)})에 부여됩니다 — "
                    "같은 인터프리터로 실행되는 다른 스크립트도 앱을 조작할 수 있어요.")
    except Exception:
        pass

    # App enumeration still succeeds on a locked console. Permission grants
    # and an attached application list do not mean its windows are usable.
    gui_unavailable = False
    if screen_locked:
        narrate("✕ 화면이 잠겨 있어요 — 잠금을 해제한 뒤 작업을 이어가세요. "
                "권한 재설정으로 해결되는 상태는 아니에요.")
        all_ok = False
    else:
        try:
            from AppKit import NSWorkspace
            gui = [a for a in NSWorkspace.sharedWorkspace().runningApplications()
                   if a.activationPolicy() == 0]
            checks["gui_session"]["attached"] = bool(gui)
            if not gui:
                narrate("✕ 화면(GUI) 세션에 연결돼 있지 않아요 — tmux/스크린 밖에서 "
                        "실행하거나 `reattach-to-user-namespace` 를 쓰세요.")
                gui_unavailable = True
                all_ok = False
            else:
                narrate(f"✓ 화면 세션 연결됨 (앱 {len(gui)}개 보임).")
        except Exception:
            narrate("✕ 화면(GUI) 세션을 확인하지 못했어요.")
            gui_unavailable = True
            all_ok = False
    if lock_unknown:
        narrate("✕ 화면 잠금 상태를 확인하지 못했어요.")
        all_ok = False

    # Keychain-backed credentials are optional, so this line informs rather
    # than failing readiness. It never prompts.
    try:
        import sys as _sys
        if _sys.platform == "darwin":
            from .credential_vault import keychain_state
            ks = keychain_state()
            checks["keychain"] = {key: ks.get(key) for key in ("available", "gui_session")}
            if ks["available"]:
                narrate("✓ 키체인 사용 가능 (Keychain 자격 증명).")
            elif not ks["gui_session"]:
                narrate("○ 키체인 — 이 터미널은 Mac 화면 세션 밖에서 실행 중이라 키체인이 잠긴 것으로 보여요. "
                        "Mac에서 연 터미널에서 실행하거나, 이 터미널에서 `security unlock-keychain` 으로 "
                        "잠금을 해제하면 Keychain 자격 증명을 쓸 수 있어요.")
            else:
                narrate("○ 키체인 — login 키체인이 잠겨 있어요. Keychain 자격 증명을 쓸 때 잠금을 해제하세요.")
    except Exception:
        pass

    desktop_ready = checks["gui_session"]["attached"] is True and locked is False
    direct = {"ready": bool(direct_accessibility and desktop_ready), "accessibility": direct_accessibility}
    signed_helper = {"ready": helper_covers and helper.get("channel") == "launcher" and desktop_ready}
    if helper.get("built") is False:
        signed_helper.update(_helper_installation_guidance())
    elif helper.get("channel") == "direct":
        signed_helper.update(reason="signed_launcher_required", command=_launcher_doctor_command())
    elif not helper_covers:
        signed_helper["reason"] = "helper_unavailable"
    elif not desktop_ready:
        signed_helper["reason"] = "desktop_unavailable"

    direct_status = "사용 가능" if direct["ready"] else "준비되지 않았어요"
    narrate(f"Python 직접 실행: {direct_status}.")
    # The helper holds the signed route's grant separately from this interpreter.
    try:
        st = helper
        if st.get("built"):
            narrate("— 권한 경계 —")
            if run_helper_onboarding(narrate, interactive=interactive, status=st):
                narrate("   실행:  haejo <명령> --helper   (설치 전이면 Haejo checkout에서 ./launcher/haejo)")
            else:
                all_ok = False
        elif st.get("built") is False:
            _explain_missing_helper(narrate, signed_helper)
        else:
            narrate("○ 서명된 앱 조작(--helper) 도우미의 상태를 확인하지 못했어요.")
    except Exception:
        pass

    if not all_ok:
        if screen_locked:
            narrate("화면 잠금을 해제한 뒤 상태를 다시 확인하세요.")
        elif gui_unavailable:
            narrate("화면 세션에 연결한 뒤 상태를 다시 확인하세요.")
        elif lock_unknown:
            narrate("Mac 화면의 잠금을 확인한 뒤 상태를 다시 확인하세요.")
        elif helper.get("channel") == "direct":
            narrate("서명된 런처에서 도우미 상태를 다시 확인하세요.")
        else:
            narrate("설정에서 권한을 켜신 뒤, 이 앱을 한 번 다시 열어주세요.")
    elif helper.get("built") and helper.get("channel") != "direct":
        narrate("준비 끝! 이제 무엇을 도와드릴까요?")
    elif direct["ready"]:
        narrate("Python 직접 실행 준비 끝!")
    return {"type": "doctor", "schema": 1, "scope": "mac_permissions_and_session",
            "ok": all_ok, "checks": checks, "backends": {"direct": direct, "signed_helper": signed_helper}}


if __name__ == "__main__":
    import sys
    ok = run(interactive="--check" not in sys.argv)
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------- helper path

def _open_apps() -> list:
    """(name, bundle id) of the apps with windows or a Dock icon."""
    from AppKit import NSWorkspace
    return [(str(app.localizedName() or app.bundleIdentifier()), str(app.bundleIdentifier()))
            for app in NSWorkspace.sharedWorkspace().runningApplications()
            if app.activationPolicy() == 0 and app.bundleIdentifier()]


def _apps_not_allowed(driver):
    """Open apps macOS does not let the helper control yet; None without a per-app answer.

    macOS 27.3 allows apps one by one, so the helper's own grant says nothing
    about them. The question never opens a prompt, and its "no" also covers an
    app set to Ask First. Best effort: it must not turn a working helper into
    a failed check.
    """
    waiting = []
    try:
        for name, bundle in _open_apps()[:40]:
            allowed = driver.app_control_allowed(bundle)
            if allowed is None:
                return None
            if not allowed and not bundle.startswith("open330.haejo"):
                waiting.append({"name": name, "bundle": bundle})
    except Exception:
        return None
    return waiting


def _explain_app_list(narrate, waiting):
    names = [app["name"] for app in waiting]
    more = f" 외 {len(names) - 5}개" if len(names) > 5 else ""
    narrate(f"○ macOS가 조작할 앱을 하나씩 허용해요. 열려 있지만 아직 허용되지 않은 앱: {', '.join(names[:5])}{more}.")
    narrate("   맡길 앱만 시스템 설정 > 개인정보 보호 및 보안 > 시스템 및 앱 보호 기능 오버라이드"
            "(System & App Protection Override)에서 Haejo Helper 옆의 ⓘ를 누르고 +로 추가한 뒤 ‘항상(Always)’으로 바꾸세요.")
    narrate("   ‘먼저 물어보기(Ask First)’로 둔 앱도 여기에 나오고, 쓸 때 macOS가 물어요.")


def helper_status() -> dict:
    """Is the signed helper built, and does it hold the Accessibility grant?

    This is the permission story we actually want users to follow: grant the
    named, signed helper rather than a shared Python interpreter that every
    other script on the machine also uses.
    """
    import os
    from .helper import HELPER, helper_display_name
    out = {"built": os.path.exists(HELPER), "path": HELPER, "trusted": None,
           "bundled": HELPER.endswith("Contents/MacOS/HaejoHelper"),
           "name": helper_display_name()}
    binary = Path(HELPER).resolve()
    # Fixed standalone layout only; never infer this from a loose '.app' substring.
    for parent in binary.parents:
        if parent.name == "runtime" and parent.parent.name == "Resources" and parent.parent.parent.name == "Contents":
            outer = parent.parent.parent.parent
            if outer.suffix == ".app":
                out["screen_name"] = helper_display_name(outer / "Contents/MacOS/HaejoSetup")
                break
    if not out["built"]:
        return out
    try:
        from .helper import HelperDriver, InheritedHelperDriver
        driver = None
        if InheritedHelperDriver.available():
            # Under the signed launcher, the channel it handed down is the
            # only one the helper answers. Dialling the helper directly, as
            # this did, is refused BY DESIGN (peer authentication) — so the
            # check reported "grant the helper" to people whose helper was
            # granted and working, and told them to use the launcher they
            # were already using (2026-09-28).
            out["channel"] = "launcher"
            driver = InheritedHelperDriver()    # its handshake checks AX trust
        else:
            out["channel"] = "direct"
            driver = HelperDriver()             # its ping reports AX trust
            driver.close()
        out["trusted"] = True
        # Screen capture is the helper's grant too, and only it can report it.
        shake = getattr(driver, "handshake", None) or {}
        if isinstance(shake.get("screen_capture"), bool):
            out["screen_capture"] = shake["screen_capture"]
        if out["channel"] == "launcher":
            waiting = _apps_not_allowed(driver)
            if waiting is not None:
                out["apps_not_allowed"] = waiting
    except Exception as e:
        out["trusted"] = False
        out["why"] = str(e)
    return out


def run_helper_onboarding(narrate=print, *, interactive=True, status=None) -> bool:
    """Walk the user through granting the HELPER, not this interpreter."""
    st = helper_status() if status is None else status
    if not st["built"]:
        _explain_missing_helper(narrate, _helper_installation_guidance())
        return False
    if st.get("channel") == "direct":
        narrate(f"○ 서명된 앱 조작(--helper)은 서명된 런처에서 확인하세요. {_launcher_doctor_command()}")
        return bool(st["trusted"])
    name = st.get("name") or ("Haejo Helper" if st["bundled"] else os.path.basename(st["path"]))
    if st["trusted"]:
        narrate(f"✓ '{name}' 에 권한이 있어요. 파이썬에는 권한이 필요 없습니다.")
        if st.get("apps_not_allowed"):
            _explain_app_list(narrate, st["apps_not_allowed"])
        return True
    narrate(f"✕ '{name}' 에 앱 조작 권한이 필요해요.")
    narrate("   이전 버전에서 허용했더라도, 지금 표시된 앱의 권한을 다시 확인해 주세요.")
    narrate("   시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용 에서 켜주세요.")
    narrate("   (macOS 27 에서는 같은 자리가 'Device Control and Data Access' 입니다.)")
    narrate("   (macOS 27.3 부터는 'System & App Protection Override' 입니다. 스위치 대신 + 로 추가하고 조작할 앱을 고릅니다.)")
    if st.get("why"):
        narrate(f"   ({st['why'].splitlines()[0]})")
    if interactive:
        open_settings("x-apple.systempreferences:com.apple.preference.security"
                      "?Privacy_Accessibility")
    return False
