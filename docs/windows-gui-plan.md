# Windows GUI plan

Status: M1 (activity, settings) and M2 (approval cards) implemented on `feat/windows-gui`, 2026-12-10. Decisions taken: WPF/.NET 10, M1 first, `haejo activity --json`. Base: `main` 4e95ca2 (1.0.9rc3).

## 1. What the macOS setup app does, and what Windows needs

| macOS feature | Contract it uses | Windows |
|---|---|---|
| Permission onboarding (Accessibility, Screen Recording, helper preflight, restart resume) | TCC, `Haejo Helper.app --screen-capture-preflight`, `resume-setup` | **Not needed.** UI Automation needs no grant (`docs/windows.md` › Permissions). |
| Agent connection (`~/.local/bin/haejo`, skill links) | symlinks, `skill/install.sh` (bash) | Later. On Windows `uv tool install` puts `haejo` on PATH; skill links are a junction (documented by hand today). |
| First run (`first-run`, Terminal `.command`) | TextEdit, Terminal.app | **Not needed** now; `first-run` is macOS-only. |
| Approval cards (once / task 1 h / always / deny) | `approval.sock` (AF_UNIX, one JSON line each way), ops `plan resume claim consume finish runtime`, `approvals/always.json`; `haejo/menu_approval.py` is the client | **Needed — the main value.** Agents run Haejo without a terminal, and today a `confirm` step then has only `--yes` or refusal. Needs a new transport: CPython on Windows has no `socket.AF_UNIX` (checked on jiun-home, Python 3.10.11). |
| Native (helper) approval stage, Keychain anchor, `native_check` | signed Swift helper, audit token, Keychain, HMAC'd `native.json` | **Not needed.** There is no helper on Windows. |
| Activity record (runs grouped by task, search, failed/unverified filter, step timeline, 2 s refresh) | `Logs/haejo-*.jsonl` (and day files on macOS), `Tasks/t-*/task.json` + `events.jsonl` | **Needed.** `%LOCALAPPDATA%\Haejo\Logs` already exists on Windows (one file per run; no day files, since compaction needs `fcntl`). |
| Settings › 일반 | writes `preferences.json` (Python only reads it) | **Needed.** Nothing on Windows writes it today. `show_control_banner`, `keep_helper_warm`, `helper_idle_minutes` do not apply on Windows. |
| Delete all records, clear always grants, uninstall | file deletion, `haejo uninstall` | Delete records: yes. Uninstall: `uninstall.py` has no Windows branch → later. |
| Live runs in the menu bar, stop one / stop all | `DistributedNotificationCenter open330.haejo.runtime.*` | Later. Windows stops with Esc today; a cross-process stop needs a new channel. |
| Saved flows, memory, vault pages | `haejo flows/memory/auth … --json` | Later (CLI-backed, portable). |

Found while surveying: with `require_menu_approval: true` on Windows,
`menu_approval.call()` raises `AttributeError` (no `AF_UNIX`), which the
`except (OSError, ValueError, UnicodeError)` does not catch, so `plan()`
crashes instead of failing closed. It is latent only because nothing on
Windows writes the preference yet. Any GUI that offers that switch must fix
it first.

## 2. Goals and non-goals

Goals
- A native-feeling Windows app for the three things Windows lacks: the
  activity record, general settings, and (milestone 2) approval cards that
  an agent-launched run can wait on.
- Same files and the same approval protocol as macOS; the Python side stays
  the source of truth for policy (`contract.py`, `safety.py`).
- Crisp at 4K 150 % (per-monitor DPI v2), keyboard-usable, readable by
  Narrator (UIA names on every control), Korean UI as on macOS.

Non-goals
- Permission onboarding, the helper, native approval, Keychain.
- Changing consent policy, approval semantics or the access-record schema.
- An installer, Authenticode signing or auto-update in the first milestones.
- Tray-resident live-run control (later milestone).

## 3. Technology options

| | WPF on .NET 10 (LTS) | WinUI 3 (Windows App SDK) | Python (tkinter / Win32 ctypes / PySide6) |
|---|---|---|---|
| Runtime dependency | .NET 10 Desktop Runtime, or self-contained publish (~70 MB, single exe) | Windows App SDK runtime + .NET; unpackaged mode possible but bootstrapper/MSIX friction | none extra for tkinter/ctypes (already in the uv tool env); PySide6 ≈ 200 MB, LGPL |
| Signing / SmartScreen | Authenticode on one exe | MSIX needs signing even for sideload; unpackaged = exe signing | python.exe already signed by PSF; nothing new to sign |
| DPI 4K 150 % | per-monitor v2 via manifest, vector layout | best (per-monitor by default) | tkinter: blurry or manual scaling; `windows_control.py` notes Tk steals focus; ctypes: hand-drawn everything |
| Accessibility | full UIA peers for built-in controls | full UIA | tkinter: weak UIA; ctypes: only what we write; PySide6: good |
| Build where | app compiles on macOS too with `EnableWindowsTargeting` (checked with SDK 10.0.403), runs on Windows; logic library + tests run anywhere | Windows only, VS toolchain heavier | anywhere |
| Fit with repo | new `windows/` dir, like `setup/` is Swift | same, heavier | lives in `haejo/` |
| Maturity / risk | very mature, low risk | younger, more breaking changes | ctypes UI of this size is costly; tkinter fails DPI/a11y bar |

Recommendation: **WPF on .NET 10**, framework-dependent build from source
for now (the test machine has SDK 10.0.404). .NET 8 support ended on
2026-11-10, so 10 is the only current LTS.

## 4. Boundary with Python

- **Activity record:** a new `haejo activity --json` command in Python
  produces the run/task list the GUI shows (reusing `access_log.read_run`
  and the task store). The GUI does not parse JSONL itself, so the schema has
  one owner and is unit-tested on every platform. The GUI refreshes when
  `FileSystemWatcher` sees a change under `Logs`/`Tasks` (debounced) and on
  demand, not on a 2 s timer: a `haejo` start costs ~0.2 s on the test
  machine (`haejo task list --json` 0.16 s, `--version` 0.21 s).
- **Settings:** the GUI writes `preferences.json` itself (atomic replace;
  same keys, schema 1, same validation as `preferences.py`), as the Swift app
  does. Unknown keys are preserved. `require_menu_approval` is not offered
  until milestone 2 ships the transport.
- **Delete records:** the GUI deletes only names matching the access-log
  pattern in `Logs`, as macOS does (tasks are kept).
- **Approval (M2):** a named pipe `\\.\pipe\haejo-approval-<user SID>`
  created by the GUI with an owner-only DACL; the client verifies the server
  process owner via `GetNamedPipeServerProcessId`. Same JSON-line ops
  (`plan resume claim consume finish runtime`), no deciding op. Python:
  `menu_approval.call()` gets a Windows transport (ctypes `CreateFileW` +
  overlapped/timeout read), and catches every transport failure as
  `MenuUnavailable` so it always fails closed. Grant rules (sensitive,
  irreversible delete, task 1 h, always file) are ported and tested against
  the same cases as `tests/test_menu_approval*.py`. App "team" on Windows =
  Authenticode signer of the target exe; unresolved → only once/deny, which
  the protocol already defines.

## 5. Screens

M1
- Main window: sidebar 실행 기록 / 설정.
- 실행 기록: search (app or task), filter 전체 / 실패 / 완료 확인 없음, list
  grouped by task, detail pane with command, app, time, duration, outcome
  and the step timeline (same Korean step names as `ActivityCenter.swift`).
  Empty, damaged and truncated states shown explicitly.
- 설정 › 일반: 자동 기록 on/off, 보관 기간 7/30/90일, 기록 폴더 열기,
  저장된 기록 모두 삭제… (with confirmation).

M2: approval card window (topmost, does not steal focus until shown by the
person's click on the toast/tray, Esc = 거절), 설정 › 승인 (switch, clear
always grants), tray icon so the pipe server lives while the main window is
closed.

## 6. Testing

- Python: unittest for `haejo activity --json` (fixture logs/tasks via
  `tests/_isolation.py`), and for preference round-trips written in the GUI's
  format. Whole suite: `uv run python -B -m unittest discover -s tests`.
- .NET: `Haejo.Windows.Core` (net10.0, no WPF) holds view-model logic —
  activity JSON mapping, filtering/search/grouping, step names, preference
  read/merge/validate/write, record-deletion name filter — with xUnit tests
  that run on macOS and Windows.
- Live: on jiun-home's desktop session via an interactive scheduled task,
  screenshot at 4K 150 %, with records produced by `haejo` runs against an
  owned Notepad instance. Narrator/Inspect spot-check of control names.
- CI: add the .NET build and tests to `.github/workflows/windows.yml`
  (later commit, once the layout is agreed).

## 7. Milestones

1. **M1 — activity and settings (read-mostly):** `windows/` WPF app +
   Core + tests, `haejo activity --json`, docs. No change to consent paths.
2. **M2 — approval:** fix the latent `AF_UNIX` crash (fail closed on
   Windows) as its own commit first; named-pipe server in the app, Windows
   client transport, card UI, tray, settings switch.
3. **M3 — runs and polish:** live runs/stop, saved flows and memory pages,
   uninstall branch, self-contained signed publish, CI.

## 8. Decisions needed from the person

1. Stack: WPF/.NET 10 (recommended), WinUI 3, or Python.
2. First milestone: M1 activity + settings (recommended: lowest risk, sets up
   build, DPI and test pipeline), or start with M2 approval.
3. Activity data boundary: new `haejo activity --json` (recommended) or the
   GUI parsing JSONL directly as the Swift app does.
