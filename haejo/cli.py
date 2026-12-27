"""Haejo — reusable computer use.

Usage:
  haejo observe <bundle-id> --helper [--json]   # read an app's current selectors
      (--until-text TEXT | --until-gone TEXT [--timeout SECONDS] waits inside one command)
  haejo session <bundle-id> --helper --guide --steps   # observe, then run one Flow on the same connection
  haejo batch <flow.json | name> --helper   # one Flow, one {"params":{...}} line per item
  haejo windows <bundle-id> --helper   # list an app's windows (and a browser's tabs)
  haejo menu-state <bundle-id> <Menu> <Item> [<Submenu item> ...] [--helper] [--wait-enabled SECONDS]
  haejo hover <bundle-id> --helper --to X Y [--window TITLE] [--capture new.png]
  haejo resize <bundle-id> --helper --width W --height H [--window TITLE]
      (one task per user goal: first UI command --task new --goal "<goal>", later ones
       --task <id>, --finish-task on the last; haejo task status|list|note <id>)
  haejo <command> --help  # usage for one command; asking for help never runs it
  haejo --version         # which release this is
  haejo memory read [--json] | set --file <path> --revision <revision> | clear --revision <revision>
  haejo auth --help       # vault-backed delegated filling and login
  haejo doctor [--check] [--json]  # check Mac permissions and the desktop session
  haejo apps              # list running apps (GUI session check)
  haejo logs [--json|--open]  # automatic access receipts (no screen/input contents)
  haejo activity [--json] [--limit N]  # runs grouped by task, as the activity window shows them
  haejo uninstall [--remove-data] [--yes]  # remove links and app (data kept unless asked) to the Trash
  haejo launch <bundle-id> [--helper]  # explicitly start an installed app in background
  haejo activate <bundle-id> [--window TEXT] [--helper]  # on a person's request: bring the app (and that window) forward
  haejo open-url <URL> [--browser <bundle-id>] [--front] [--window <title part>] [--helper]  # open a web page behind the app in use (--front shows it)
  haejo page status | allow | text <URL> | value <URL> --selector CSS | fill <URL> --selector CSS --value TEXT | eval <URL> --js EXPR
      (Safari page scripts, when Safari allows them: read any tab, read values, fill with input/change events)
  haejo keep-awake [--minutes N] | --stop  # opt-in: no idle display/system sleep during long remote work (no screen-saver or policy lock guarantee)
  haejo capture <bundle-id> --helper --output window.png [--window TITLE]
  haejo drag <bundle-id> --helper --from X Y --to X Y [--window TITLE]
  haejo first-run --helper --yes      # new TextEdit document, fixed text, fresh verification
  haejo document-attachments <canonical path> --helper
      (read live attachment positions/references; does not verify payload bytes)
  haejo list              # list saved flows (+ where the IR lives)
  haejo flows [show|set|rename|rm <name>] [--json]   # manage saved flows
  haejo repair <flow.json> --packet <packet.json> --selector JSON --out <new.json> [--remaining]
  haejo show <name | flow.json> [--compact]  # inspect Flow JSON; compact omits parser defaults
  haejo eval --help       # evaluation options and checkout requirements
  haejo compile "<intent>"        # STAGE 1: intent -> Flow IR (uses a model)
      (--verify runs the result once and lets the model fix what failed)
  haejo do "<intent>"     # STAGE 1+2+3 (add --learn to author unknown tasks)
      (--provider codex|claude|gemini|opencode|cxweb|auto selects the model provider)
      (--think [N] lets a run stop and ask when the screen disagrees; N calls.
       Unset: 0 for built-in recipes, 1 for ones promoted from a walk; --think 0 = never)
      (--strict turns off reading the request itself: only phrasings the
       patterns already know, and an honest "I did not understand" otherwise)
  haejo do "<intent>" --trace run.json   # …and record a reproducible trace
  haejo run <flow.json> [--helper] [-p key=value] [--yes] [--timings]   # execute a Flow IR file directly (no intent step)
      (--strict-params requires --flow-sha256 and accepts only declared writable parameters, once each)
      (--journal-dir /absolute/private/run-directory — do/run/replay: reserve input
       before dispatch; reuse this directory on restart to refuse duplicate input.
       This does not automatically resume.)
  haejo attach <name> /absolute/file [...] | --list | --forget <name>
      (register files for a page's file control in Safari, pinned by SHA-256; a Flow
       step {"action":"attach_files","params":{"scope":"<name>"}} attaches them)
  haejo web-upload /absolute/private/config.json --scope name --check
      (register immutable browser files; omit --check to review/approve and
       verify independent receiving evidence; supports --journal-dir and --report)
  haejo web status | install [--playwright X.Y.Z] | remove   # Playwright and Chromium for web-upload,
      (downloaded on request into the Haejo data folder; not part of Haejo.app)
  haejo parameterize <flow> -p 12=a -p 34=b --digits   # concrete IR -> template
  haejo parallel <manifest.json> --helper [--workers 1..4] [--json]  # 1..16 checked AX window jobs, isolated signed sessions
      (--helper routes through the signed Swift helper that holds the permissions)
      (signed macOS tasks use the existing Haejo menu; configure the task banner in app Settings)
  haejo replay <name>     # replay a saved flow by name
      (run/replay: --think N lets a step that declared a surprise ask N times;
       unset, a recipe promoted from a walk may ask once, a written one never)
      (replay <name> --receipt /absolute/private/new.json: also write one
       content-free outcome with the resolved recipe's identity to a new file in an
       owner-only folder. Once, as two words (not --receipt=), and not with
       --flow-sha256 or auto-repair. Without it replay is unchanged.)
  haejo candidates        # what a screen-loop run would like to
                                      # become a recipe, and why it is not yet
  haejo promote <name> [-p 25=n]
                                      # make one a recipe, if its gate is clean;
                                      # -p turns a value from the request into an
                                      # input, and the recipe then answers the
                                      # same sentence with any value (haejo do "…")
      (a model reviews the walk once for judgment points; --no-decisions skips it)

  A step the policy will not run on its own authority (saving a file, sending a
  message) asks first. Answer at the prompt, or pass --yes for scripts; with no
  terminal to ask at, the answer is no.

Things it already knows how to do (haejo do "…"):
  7 더하기 8 해줘                  계산기 — 사칙연산 전부
  다운로드 폴더 열어줘              Finder
  새 문서 만들어줘                  TextEdit
  “회의 준비” 라고 써줘             문서에 입력 (따옴표 안이 입력될 내용)
  굵게 해줘                        전체 선택 + 굵게
  “보고서.rtf” 로 저장해줘          이름을 정해 저장 — 확인을 묻습니다
"""

# Detect accidental co-installation with the unrelated PyPI haejo simulator.
import haejo as _runtime_package
if getattr(_runtime_package, "__haejo_runtime__", False) is not True:
    raise ImportError("Haejo runtime namespace conflict; install haejo-runtime in an isolated environment")

import sys


def _utf8_streams():
    """Windows pipes and files default to the ANSI code page (cp949 on Korean
    Windows): a window title holding an emoji raised UnicodeEncodeError, and
    agents read the JSON in an encoding they did not expect. Haejo's streams
    are UTF-8 everywhere; a console already is."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except (ValueError, OSError):
                pass


def _live(arguments):
    """main()'s `live` branch: an exit code, or None for any other command.
    Haejo Live is reached only through the signed launcher's live handoff:
    no task binding, flags, help or other command paths."""
    if arguments[:1] != ['live']:
        return None
    from .live_runtime import cli_main as live_main
    return live_main(arguments[1:])


if __name__ == "__main__":
    # The launcher starts Live as `python -I -B -m haejo.cli live …`. Take
    # main()'s live branch before the agent and Flow imports below: Live never
    # uses them, and its driver comes from haejo._driver_factory, as every
    # command's does. Any other command falls through to main() unchanged.
    _utf8_streams()
    _live_code = _live(sys.argv[1:])
    if _live_code is not None:
        sys.exit(_live_code)

import json
import re
import threading
from contextlib import ExitStack, contextmanager

from .agent import Agent
from .store import FlowStore
from .helper import HelperUnavailable, HelperLeaseRefused
from ._driver_factory import DirectPermissionMissing, _execution_journal, _JournalUnavailable, _make_driver, _with_journal


def _journal_from(argv):
    """Strip one explicit run directory before intent/recipe processing."""
    import os
    directory, rest, i = None, [], 0
    while i < len(argv):
        token = argv[i]
        if token == '--journal-dir' or token.startswith('--journal-dir='):
            if directory is not None:
                raise ValueError('--journal-dir may be supplied only once')
            if token == '--journal-dir':
                i += 1
                if i >= len(argv):
                    raise ValueError('--journal-dir requires an absolute path')
                value = argv[i]
            else:
                value = token.split('=', 1)[1]
            if not os.path.isabs(value) or '\0' in value:
                raise ValueError('--journal-dir requires an absolute path')
            directory = value
        else:
            rest.append(token)
        i += 1
    return directory, rest


def _confirmer(argv):
    """How a consequential step gets the user's yes.

    A gate nobody can answer is the same as a task that cannot run, which is
    what saving a file did before this existed. `--yes` is for scripts, and
    when there is no terminal to ask at, the answer is no — silence is not
    consent.
    """
    import sys as _sys
    from .menu_approval import enabled as _menu_enabled
    if _menu_enabled():
        # Opt-in menu approval decides confirm steps whatever the flags or
        # terminal; off keeps the branches below exactly as they were.
        from .menu_approval import RuntimeConfirm
        return RuntimeConfirm()
    if "--yes" in argv or "-y" in argv:
        return lambda what: True
    if not _sys.stdin.isatty():
        def no_terminal(what: str) -> bool:
            return False
        no_terminal.no_terminal = True
        return no_terminal
    def ask(what: str) -> bool:
        print(f"\n  ⚠  {what}")
        try:
            return input("     진행할까요? [y/N] ").strip().lower() in ("y", "yes", "네")
        except (EOFError, KeyboardInterrupt):
            return False
    return ask


_PROVIDERS = ("auto", "claude", "codex", "gemini", "opencode", "cxweb")


def _provider_from(argv):
    """Keep provider configuration out of the user's task text."""
    provider, rest, seen = "auto", [], False
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--provider" or token.startswith("--provider="):
            if seen:
                raise ValueError("--provider may be supplied only once")
            seen = True
            if token == "--provider":
                i += 1
                if i >= len(argv):
                    raise ValueError("--provider requires a value")
                provider = argv[i]
            else:
                provider = token.split("=", 1)[1]
            if provider not in _PROVIDERS:
                raise ValueError(f"unsupported provider: {provider!r}")
        else:
            rest.append(token)
        i += 1
    return provider, rest


@contextmanager
def cooperative_stop(signals=None):
    """A host stop for one general run: SIGTERM/SIGHUP cancel cooperatively.

    The first signal sets the event, which stops an in-flight model request
    (owned provider group, or the launcher's per-request cancel) and the run
    at its next check. The handler then restores the previous disposition, so
    a second signal behaves as before. Off the main thread nothing changes.
    """
    import signal
    stop = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield stop
        return
    chosen = tuple(signals or (signal.SIGTERM, signal.SIGHUP))
    previous = {number: signal.getsignal(number) for number in chosen}
    def handler(number, frame):
        stop.set()
        for each, disposition in previous.items():
            signal.signal(each, disposition)
    for number in chosen:
        signal.signal(number, handler)
    try:
        yield stop
    finally:
        for number, disposition in previous.items():
            signal.signal(number, disposition)


def _general_limits_from(argv):
    flags = {"--general-timeout": "timeout_seconds", "--max-screens": "max_screens",
             "--prompt-budget": "budget", "--max-pages": "max_pages"}
    limits = {"timeout_seconds": None, "max_screens": 8, "budget": 16000, "max_pages": 8}
    rest, seen, i = [], set(), 0
    while i < len(argv):
        token = argv[i]
        name, equals, value = token.partition("=")
        if name not in flags:
            rest.append(token)
        else:
            if name in seen:
                raise ValueError(f"{name} may be supplied only once")
            seen.add(name)
            if not equals:
                i += 1
                if i >= len(argv):
                    raise ValueError(f"{name} requires a positive integer")
                value = argv[i]
            if not value.isascii() or not value.isdecimal() or int(value) <= 0:
                raise ValueError(f"{name} requires a positive integer")
            limits[flags[name]] = int(value)
        i += 1
    return limits, rest


class _Refused(Exception):
    pass


def _promote_decisions(rec: dict, flow, provider: str, taken_names=frozenset()):
    """The recipe with the walk's judgment points turned into decide steps."""
    from .contract import Envelope
    from .promote import (Candidate, checked_decisions, decision_prompt,
                          replays_the_walk, with_decisions)
    if not isinstance(rec.get("candidate"), dict):
        return flow
    c = Candidate(**{k: v for k, v in rec["candidate"].items() if k != "envelope"},
                  envelope=Envelope.minimal())
    # Only a click made while something was visible to base it on can have
    # been a judgment; a walk with none is not worth a model call.
    if not any(a.get("do") == "click" and a.get("screen_reads") for a in c.actions):
        return flow
    from .authoring import _extract_json, reach_model
    print("  🧠 판단이 필요했던 단계가 있는지 기록을 검토합니다…")
    try:
        answer = _extract_json(reach_model(decision_prompt(c), provider, expect_json=True))
    except Exception as exc:
        raise _Refused(f"기록을 검토하지 못했습니다 ({type(exc).__name__}) — "
                       "판단 단계 없이 만들려면 --no-decisions") from None
    proposed = answer.get("decisions") if isinstance(answer, dict) else None
    decisions, refused = checked_decisions(c, proposed, rec.get("request") or c.goal)
    for w in refused:
        print(f"    · 받지 않은 제안: {w}")
    if not decisions:
        print("    판단 단계 없음 — 기록대로 재생합니다")
        return flow
    # A branch is filed under the answer the walk had. If the decider that
    # will answer at replay, shown what the walk saw, would not say the same,
    # the branch would replay for the wrong cases — so it is not kept.
    from .judge import model_decider
    decider = model_decider(provider=provider)
    for d in [x for x in decisions if x.get("scope") == "rest"]:
        said = decider(d["question"], d["choices"], {"seen_case": d["basis"].get("value")})
        if said != d["taken"]:
            print(f"    · 받지 않은 제안: {d['step']}번 — 기록의 화면을 보고 다시 물었더니 "
                  f"'{said}' 라고 합니다 (기록은 '{d['taken']}')")
            decisions = [x for x in decisions if x is not d]
    if not decisions:
        print("    판단 단계 없음 — 기록대로 재생합니다")
        return flow
    # The recipe may already read some typed values afresh (lifted), which
    # put steps in front of the walk's; decisions are counted in walk steps.
    from .promote import lift_screen_values, shifted, to_flow
    _, lifted = lift_screen_values(c, to_flow(c, "walk"), rec.get("request") or c.goal)
    decisions = shifted(decisions, lifted)
    decided = with_decisions(flow, decisions, goal=c.goal, taken_names=taken_names)
    if not replays_the_walk(decided, flow, decisions):
        raise _Refused("판단 단계를 넣은 레시피가 원래 실행을 재현하지 않습니다 — 만들지 않았습니다")
    for d in decisions:
        if d.get("scope") == "rest":
            print(f"    · {d['step']}번 단계부터 경우가 나뉩니다: {d['question']}"
                  f"  ({' / '.join(d['choices'])}) — '{d['taken']}' 은 이번에 한 대로, "
                  "나머지는 처음 만날 때 화면을 보며 하고 배웁니다")
        else:
            print(f"    · {d['step']}번 단계는 재생할 때 묻습니다: {d['question']}"
                  f"  ({' / '.join(d['choices'])})")
    return decided


def _load_recipe(name: str):
    """A recipe by name — a built-in always from the code, never a stale copy.

    `haejo do` already worked this way; `haejo replay` and `haejo show` read the
    saved copy, and the one in flows/ for textedit_write_note dated from
    2026-09-16 and declared `write_ephemeral` where the code now says
    `write_persistent`, so every replay was refused as a contract mismatch —
    the very recipe the skill points agents to (2026-10-07).
    """
    from .library import builders
    build = builders().get(name)
    return build() if build is not None else FlowStore().load(name)


from .document_scope import document_observation as _document_observation


def document_window_view(tree: str, path: str) -> str | None:
    """Only the window whose `Document:` is exactly this file, or None.

    "The document at this path" is not "the focused window": the person may be
    working in another document of the same app (2026-10-10, an agent could
    not tell which TextEdit window held the evaluator's file). Indices are the
    observation's own, so a recipe can act on what is printed; select inside
    it with `"ancestor": "<the same path>"`.
    """
    from .flow import Selector
    import unicodedata
    want = unicodedata.normalize('NFC',path)
    blocks, current = [], None
    for line in tree.splitlines():
        if line and not line[0].isspace():
            current = [line]
            blocks.append(current)
        elif current is not None:
            current.append(line)
    found = [b for b in blocks
             if Selector._attr(b[0], "Document") == want]
    return "\n".join(found[0]) if len(found) == 1 else None


def focused_window_view(tree: str) -> str:
    """The window being worked on, and only the titles of the others.

    An agent reads this on every step. Printing every window cost Haejo twice
    Sky's tokens on the same TextEdit task — 182 lines across 4 windows per
    look, three of them unrelated documents (2026-10-07). Element indices are
    unchanged, so nothing that refers to them breaks; `--all-windows` prints
    everything.
    """
    blocks, current = [], None
    for line in tree.splitlines():
        if line and not line[0].isspace():
            current = [line]
            blocks.append(current)
        elif current is not None:
            current.append(line)
    if len(blocks) <= 1:
        return tree
    from .document_label import window_flag, window_attributes
    focused = [b for b in blocks if window_flag(b[0],"focused")]
    # Main and focused windows may both be marked (e.g. a parent and its dialog).
    # Without a unique focus, hiding every other block conceals valid controls.
    if len(focused) != 1:
        return tree
    keep = focused[0]
    others = [b[0] for b in blocks if b is not keep]
    names = []
    for head in others:
        attrs=window_attributes(head)
        if attrs is not None:
            names.append(attrs.get("Title","?"))
            continue
        m = re.search(r"Title: (.*?)(?:, \w+:|\s*\[|$)", head)
        names.append(m.group(1) if m else head.split()[1] if len(head.split()) > 1 else "?")
    return ("\n".join(keep) + f"\n… 다른 창 {len(others)}개: " + ", ".join(names[:8])
            + (" …" if len(names) > 8 else "") + "  (모두 보려면 --all-windows)")


def _same_steps(a, b) -> bool:
    """Do two flows run the same actions against the same elements?"""
    def shape(flow):
        return [(st.action, json.dumps(st.selector.__dict__ if st.selector else None,
                                       sort_keys=True, default=str),
                 json.dumps(st.params, sort_keys=True, default=str)) for st in flow.steps]
    return shape(a) == shape(b)


def _params_from(argv):
    """Collect -p key=value pairs into a dict (and return the rest)."""
    out, rest = {}, []
    i = 0
    while i < len(argv):
        if argv[i] in ("-p", "--param") and i + 1 < len(argv):
            k, _, v = argv[i + 1].partition("=")
            out[k] = v
            i += 2
        else:
            rest.append(argv[i]); i += 1
    return out, rest


def _indicator_for(target, argv):
    """Show a 'being controlled' outline on the target window during a run,
    unless the caller opted out. Never blocks the task if it can't draw."""
    if "--no-indicator" in argv or sys.platform == "win32":
        # Windows has no indicator yet; the macOS overlay must not load there.
        from contextlib import nullcontext
        return nullcontext()
    from .overlay import Indicator
    # The indicator child resolves the app itself: finding a pid here loaded
    # the PyObjC in-process driver (~0.2 s) into every run that drives the app
    # through the signed helper and never uses that driver.
    return Indicator(None, target=target, notify=lambda m: print(f"  {m}"))


def _emit_pin_diagnostic(reason):
    from .pin_diagnostic import format_pin_diagnostic
    line = format_pin_diagnostic(reason)
    if line is not None:print(line)


def _run_flow(flow, argv, walked: bool = False, *, _driver=None, _confirm=None, _on_result=None, _result_observer=None, _result_presenter=None, _auto_params=None, _replay_seed=None, _replay_secrets=(), _replay_sensitive_names=frozenset(), _run_receipt=None, _run_state=None, _earlier_input=False, _on_stop=None):
    """All direct replay commands use the same consent and trace path.

    And the same judgment as `haejo do`: a recipe promoted from a walk may ask
    once where a step declared a surprise, `--think N` sets how often, and
    `--think 0` turns it off. Before this, the same recipe re-aimed its way
    past Calculator's `Clear`/`All Clear` under `do` and failed under `replay`.
    """
    # One typed outcome per run: a caller's state (batch, History) and an
    # opt-in receipt read the same object; nothing classifies twice.
    _run_state = _run_state_for(_run_receipt, _run_state)
    if _run_state is not None:
        _run_state.set('not_started', 'not_started', 'preflight_failed')
    if flow.target.startswith('ios:') and _driver is None:
        print(json.dumps({'type':'error','error':'ios_bridge_not_configured','effect':'not_started'}))
        return 2
    if '--auto-repair' in argv or '--max-repairs' in argv or '--repair-timeout' in argv:
        from .auto_repair import parse_options, RepairRefused
        try:clean,automatic=parse_options(argv)
        except RepairRefused as exc:
            print(str(exc));return 2
        try:flow.bind(**(_auto_params or {}))
        except (ValueError,TypeError,KeyError,ArithmeticError):
            print('invalid_parameters: provide defaults in params or -p name=value');return 2
        from .flow_batch import BatchDriver
        # Repair segments run with their own evidence; this run does not
        # classify them, so it claims nothing beyond "unknown".
        if _run_state is not None:
            _run_state.set('unknown', 'unknown', 'evidence_missing')
        driver=_driver if isinstance(_driver,BatchDriver) else BatchDriver(_driver or _make_driver(clean))
        try:
            code,_=automatic.run(flow,_auto_params or {},clean,driver=driver,run_flow=_run_flow,emit=print)
            return code
        finally:
            if _driver is None:driver.close()

    from .flow import replay
    import time
    timing_started = time.monotonic() if "--timings" in argv else None
    think = 1 if walked else 0
    if "--think" in argv:
        k = argv.index("--think")
        nxt = argv[k + 1] if k + 1 < len(argv) else ""
        think = int(nxt) if nxt.isdigit() else 1
    from .window_scope import take_window_arg, bind_window
    try:argv,window_id=take_window_arg(argv)
    except ValueError as error:print(str(error));return 2
    from .menu_approval import take_approval_arg, enabled as _menu_enabled
    try:argv,approval_id=take_approval_arg(argv)
    except ValueError as error:print(str(error));return 2
    menu = _confirm is None and _menu_enabled()
    if approval_id is not None and not menu:
        print('approval_not_enabled: --approval is used only when menu approval is on');return 2
    document = None
    if "--document" in argv:
        k=argv.index("--document")
        if argv.count("--document")!=1 or k+1>=len(argv) or not argv[k+1].startswith("/") or "--all-windows" in argv:
            print("--document requires one canonical absolute path")
            return 2
        document=argv[k+1]
        if flow.target!='com.apple.TextEdit':
            print("document_scope_unavailable: --document requires com.apple.TextEdit")
            return 2
    repair_path = None
    if '--repair-packet' in argv:
        k=argv.index('--repair-packet')
        import os
        if argv.count('--repair-packet')!=1 or k+1>=len(argv) or not os.path.isabs(argv[k+1]) or os.path.lexists(argv[k+1]):
            print('repair_packet: use one absolute new output path');return 2
        repair_path=argv[k+1]
    driver = _driver if _driver is not None else _make_driver(argv)
    patient = bool(flow.steps) and flow.steps[0].action=='wait_until'
    if window_id is not None:
        problem=bind_window(driver,flow.target,window_id,patient=patient)
        if problem is not None:print(json.dumps(problem,ensure_ascii=False));return 1
    # A session already pinned its window with this selector when it started;
    # resolving it again could pick a different (newer) matching window.
    from .window_scope import pin_for_flow
    problem=pin_for_flow(driver,flow,patient=patient)
    if problem is not None:print(json.dumps(problem,ensure_ascii=False));return 1
    from .window_scope import tab_note
    note=tab_note(driver)
    if note:print(note,file=sys.stderr)
    timed_driver = None
    if document is not None:
        from .document_scope import DocumentScopedDriver, DocumentScopeUnavailable
        try:driver=DocumentScopedDriver(driver,flow.target,document)
        except DocumentScopeUnavailable as exc:
            _emit_pin_diagnostic(exc.pin_reason)
            print(f"document_scope_unavailable: {exc}")
            return 1
    if timing_started is not None:
        from .runtime_timing import TimedDriver
        timed_driver = TimedDriver(driver)
        driver = timed_driver
    trace_path = None
    tracer = None
    if "--trace" in argv:
        k = argv.index("--trace")
        if k + 1 == len(argv) or argv[k + 1].startswith("--"):
            print("--trace requires a path")
            return 2
        trace_path = argv[k + 1]
        import os
        if os.path.exists(trace_path):
            try:
                with open(trace_path, encoding="utf-8") as fh:
                    if "steps" in json.load(fh):
                        print("트레이스로 레시피를 덮어쓸 수 없습니다")
                        return 2
            except (ValueError, TypeError):
                pass
        from .trace import Trace, TracingDriver
        tracer = TracingDriver(driver, Trace(flow=flow.name, target=flow.target))
        driver = tracer
    agent = Agent(driver=driver)
    if menu:
        from .menu_approval import plan as _menu_plan, RuntimeConfirm, PENDING_EXIT
        approvals, blocked, outcome = _menu_plan(flow, agent, window_id=window_id, approval_id=approval_id)
        if outcome is not None:
            if _run_state is not None and not _run_state.approval(outcome['type']):
                _run_state.set('not_started', 'not_started', 'approval_unavailable')
            from .access_log import record_failure
            record_failure(outcome['type'], 'authorize')
            print(json.dumps(outcome, ensure_ascii=False))
            return PENDING_EXIT if outcome['type'] in ('approval_pending', 'approval_claimed') else 1
        confirmer = RuntimeConfirm(flow.target)
    else:
        confirmer = _confirmer(argv) if _confirm is None else _confirm
        ask = confirmer
        if confirmer is not None and _run_state is not None:
            import functools

            def ask(description):
                allowed = confirmer(description)
                if not allowed:
                    if getattr(confirmer, 'no_terminal', False) or getattr(confirmer, 'no_approver', False):
                        _run_state.set('not_started', 'not_started', 'approval_unavailable')
                    else:
                        _run_state.approval('declined')
                return allowed
            # Keep the confirmer's markers (no_terminal, no_approver, ...).
            functools.update_wrapper(ask, confirmer, assigned=(), updated=('__dict__',))
        approvals, blocked = agent.authorize(flow, ask=ask)
    if blocked:
        from .access_log import record_failure
        record_failure('step_not_authorized', 'authorize')
        print("\n".join(blocked))
        return 1
    try:
        hooks = agent.commit_adapter_hooks(agent.commit_adapter_for(flow))
    except Exception as exc:
        from .access_log import record_failure
        record_failure('commit_adapter_unavailable', 'prepare')
        print(f"저장 결과 검증 준비 실패: {exc}")
        return 1
    if _on_result is not None:
        hooks = {**hooks, '_retain_continuation':True}
    if _replay_seed is not None:
        hooks = {**hooks, '_seed':_replay_seed, '_seed_secrets':_replay_secrets,
                           '_seed_sensitive_names':_replay_sensitive_names}
    # A plain replay stays model-free. Only a recipe that PLANS a judgment
    # gets something to ask, and only for those steps.
    decider = None
    if any(st.action == "decide" for st in flow.steps):
        from .judge import model_decider
        try:
            provider, _ = _provider_from(argv)
        except ValueError as exc:
            print(str(exc))
            return 2
        decider = model_decider(provider=provider, narrate=lambda s: print(f"  {s}"))
    judge = None
    if think:
        from .judge import model_judge
        try:
            provider, _ = _provider_from(argv)
        except ValueError as exc:
            print(str(exc))
            return 2
        judge = model_judge(target=flow.target, provider=provider,
                            narrate=lambda s: print(f"  {s}"))
    with _indicator_for(flow.target, argv):
        replay_started = time.monotonic()
        try:
            if _run_state is not None:
                _run_state.set('unknown', 'unknown', 'evidence_missing')
            result = replay(driver, flow, approvals=approvals,
                            narrate=lambda text: print(f"  … {text}"), decide=decider,
                            confirm=confirmer, escalate=judge, budget=think, **hooks)
            if _run_state is not None:
                _run_state.observe(result)
            if menu:
                from .menu_approval import finish as _menu_finish
                _menu_finish(approvals, result.ok)
        finally:
            if timed_driver is not None:
                report = timed_driver.snapshot()
                report["replay_seconds"] = round(time.monotonic() - replay_started, 6)
                report["run_flow_seconds"] = round(time.monotonic() - timing_started, 6)
                print("HAEJO_TIMINGS " + json.dumps(report, separators=(',', ':')), file=sys.stderr)
    if _on_result is not None:
        _on_result(result)
    if _result_observer is not None:
        _result_observer(result)
    if repair_path is not None:
        from .repair_packet import packet_for
        packet=packet_for(flow,result)
        if packet is not None:
            from .storage import write_private
            try:
                write_private(repair_path,json.dumps(packet,ensure_ascii=False,separators=(',',':')),overwrite=False)
                print('HAEJO_REPAIR_PACKET ' + repair_path)
            except OSError:
                print('repair_packet_write_failed; task remains failed, do not resend')
    if tracer:
        print(f"트레이스 저장: {tracer.trace.save(trace_path)}")
    from .preparation_diagnostic import MARKER, preparation_diagnostic
    for candidate in getattr(result, 'preparation_diagnostics', ()):
        diagnostic = preparation_diagnostic(candidate)
        if diagnostic is not None:
            print(MARKER + json.dumps(diagnostic, ensure_ascii=True, separators=(',', ':')))
    # Which means delivered each input, when the driver named one: a route
    # past plain accessibility, or a click re-sent as pointer events.
    for entry in result.log:
        if not isinstance(entry, dict):
            continue
        if entry.get('status') == 'route_fallback':
            print('HAEJO_ROUTE ' + json.dumps({k: entry.get(k) for k in ('step', 'action', 'status', 'from', 'to', 'route_level', 'dispatched')},
                                              ensure_ascii=True, separators=(',', ':')))
        route = entry.get('route')
        if isinstance(route, dict) and route.get('input_route') != 'ax_action':
            print('HAEJO_ROUTE ' + json.dumps({'step': entry.get('step'), 'action': entry.get('action'), **route},
                                              ensure_ascii=True, separators=(',', ':')))
    for event in getattr(result, 'events', ()):
        # Which way each attach_files step drove the open panel.
        if isinstance(event, dict) and isinstance(event.get('attach'), dict):
            print('HAEJO_ATTACH ' + json.dumps(event['attach'], ensure_ascii=False, separators=(',', ':')))
    if not result.ok:
        from .access_log import record_failure
        last = result.log[-1] if result.log else {}
        record_failure(last.get('error') or 'flow_failed', last.get('stage'))
    presented = _result_presenter(result) is True if _result_presenter is not None else False
    if presented:
        pass
    elif result.ok:
        value = result.log[-1].get("result") if result.log else None
        # A recipe that ANSWERS says its answer: the run's closing entry holds
        # every named capture (the last read of each), already redacted.
        captured = result.log[-1].get("captured") if result.log else None
        if not isinstance(captured, dict):
            captured = {}
        shown = value or (next(iter(captured.values())) if len(captured) == 1
                          else "; ".join(f"{k}: {v}" for k, v in captured.items()))
        print("done" + (f" — 결과: {shown}" if shown else ""))
    else:
        last = result.log[-1] if result.log else {}
        saved_state = any(e.get('saved_state_verified') for e in getattr(result,'events',()))
        if last.get('detail') == 'saved_state_does_not_confirm_dispatch':
            print('unverified — 저장된 파일 내용은 확인했지만 저장 요청의 실행 여부는 확인하지 못했습니다.\n'
                  f'  detail: {last}')
        elif last.get("stage") in ("verify_observe", "recovery_observe", "visual_step") and saved_state:
            print('failed — 저장된 파일 내용은 확인했지만 이후 화면을 읽지 못해 작업을 중단했습니다.\n'
                  f'  detail: {last}')
        elif last.get("stage") in ("verify_observe", "recovery_observe", "visual_step") and result.commit_evidence:
            print(f"failed — 변경 {len(result.commit_evidence)}건은 영수증으로 확인했지만, "
                  "이후 화면을 읽지 못해 작업을 중단했습니다.\n"
                  f"  detail: {last}")
        elif last.get("target_terminated"):
            print("stopped — 이 단계의 동작은 전달됐고, 그 뒤 대상 앱이 종료되었습니다. 같은 동작을 다시 보내지 마세요.\n"
                  f"  detail: {last}")
        elif last.get("error") == "commit_unverified" and last.get("effect") == "unknown":
            # Missing receipt says nothing about whether a file exists, which
            # action wrote it, or whether this was a Save at all. Persistent
            # set_value and other consequential actions use this branch too.
            observed = last.get("postcondition_observed")
            print("unverified — 변경 완료를 확인할 호스트 영수증이 없습니다. 실행 효과는 미확정입니다.\n"
                  + ("  단계의 postcondition 은 화면에서 확인됐습니다(호스트 영수증을 대신하지는 않음).\n"
                     if observed is True else
                     "  단계의 postcondition 이 시간 안에 화면에 나타나지 않았습니다.\n"
                     if observed is False else
                     "  동작 뒤에도 화면이 그대로였습니다. 이 단계에 postcondition(실행 전에는 거짓, 실행 뒤에 참인 결과)을 붙이면 그 결과가 보일 때 완료로 끝납니다.\n"
                     if "postcondition_observed" not in last else "")
                  + "  같은 동작을 다시 실행하지 말고 해당 대상의 현재 상태를 읽어 확인하세요.\n"
                  f"  detail: {last}")
        else:
            print(f"failed: {last}")
        # Auto-repair may still continue this run; it gives the advice itself.
        if _on_stop is not None:
            _on_stop(result)
        else:
            from .failure_guidance import next_step
            print(next_step(result, earlier=_earlier_input))
    return 0 if result.ok else 1


def _invalid_run_parameters(message, receipt=None, state=None):
    from .access_log import record_failure
    record_failure('invalid_parameters', 'load')
    if receipt is not None:
        receipt.set('not_started', 'not_started', 'invalid_parameters')
    elif state is not None:
        state.set('not_started', 'not_started', 'invalid_parameters')
    print('invalid_parameters: ' + message, file=sys.stderr)
    return 2


def _run_state_for(receipt, state):
    """Share the caller's outcome with its receipt when both are present."""
    if receipt is not None:
        if state is not None:
            receipt.state = state
        return receipt.state
    return state


def _with_run_outcome(call, state=None):
    from .access_log import current
    from .execution_summary import RunOutcomeState
    log = current.get()
    if log is None or log.fd is None or log.command not in ('run', 'replay'):
        return call(state)
    if state is None:
        state = RunOutcomeState()
    try:
        return call(state)
    finally:
        log.run_outcome(state.snapshot())


def _run_file(rest, params, expected_digest, receipt=None, *, strict_params=False, state=None):
    from .flow import Flow
    state = _run_state_for(receipt, state)
    try:
        with open(rest[0], "rb") as fh:
            data = fh.read()
        source = data.decode("utf-8")
        if expected_digest is not None:
            import hashlib
            # The reviewed digest covers the raw bytes, a BOM and CRLF included.
            if hashlib.sha256(data).hexdigest() != expected_digest:
                if state is not None:
                    state.set('not_started', 'not_started', 'flow_changed')
                from .failure_guidance import refused
                print("flow_changed: the reviewed Flow changed; refresh before running", file=sys.stderr)
                print(refused("검토한 뒤에 Flow 파일이 바뀌었어요. 새로고침해서 바뀐 내용을 확인하세요."), file=sys.stderr)
                return 2
        # The digest covers the file as written; a Windows PowerShell 5 BOM is
        # not part of the JSON (upstream run reads with utf-8-sig).
        flow = Flow.from_json(source[1:] if source.startswith("\ufeff") else source)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        from .flow_errors import feedback
        from .access_log import record_failure
        record_failure('invalid_flow', 'load')
        if state is not None:
            state.set('not_started', 'not_started', 'invalid_flow')
        print("invalid_flow: " + feedback(exc), file=sys.stderr)
        return 2
    if strict_params:
        from .flow_library import writable_run_parameters
        if not params.keys() <= writable_run_parameters(flow):
            return _invalid_run_parameters('use only writable input names declared in the Flow params', receipt, state)
    walked = bool(flow.intents)
    from .task import note_flow       # source=file, ahead of replay's name-only note
    if '--auto-repair' in rest:
        note_flow(flow.name, 'file')
        return _run_flow(flow, rest, walked=walked, _auto_params=params, _run_state=state)
    if flow.params or flow.tables or flow.derived or params:
        try:
            flow = flow.bind(**params)
        except (ValueError, TypeError, KeyError, ArithmeticError):
            return _invalid_run_parameters('provide defaults in params or -p name=value; placeholders use {{name}}', receipt, state)
    note_flow(flow.name, 'file')
    options = {} if receipt is None else {'_run_receipt': receipt}
    return _run_flow(flow, rest, walked=walked, _run_state=state, **options)


def _replay_named(rest, params, receipt=None, state=None):
    """`replay <name>`: one load by the named-recipe precedence, then one run."""
    from .access_log import record_failure
    state = _run_state_for(receipt, state)

    def stopped(reason):
        if state is not None:
            state.set('not_started', 'not_started', reason)
    try:
        flow = _load_recipe(rest[0])
    except FileNotFoundError:
        # A wrong name used to end in a FileNotFoundError traceback.
        record_failure('unknown_flow', 'load')
        stopped('unknown_flow')
        print(f"unknown_flow: no recipe named '{rest[0]}' — names: haejo list", file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError) as exc:
        record_failure('invalid_flow', 'load')
        stopped('invalid_flow')
        print(f"invalid_flow: {exc}", file=sys.stderr)
        return 2
    if receipt is not None:
        # The unbound recipe, before -p values: the same recipe keeps one identity.
        receipt.identify_recipe(flow)
    walked = bool(flow.intents)      # binding drops it; decide first
    if '--auto-repair' in rest:
        return _run_flow(flow,rest,walked=walked,_auto_params=params,_run_state=state)
    if flow.params or flow.tables or flow.derived or params:
        try:
            flow = flow.bind(**params)
        except (ValueError, TypeError, KeyError, ArithmeticError):
            record_failure('invalid_parameters', 'load')
            stopped('invalid_parameters')
            print(f"invalid_parameters: check the -p values against: haejo show {rest[0]}", file=sys.stderr)
            return 2
    options = {} if receipt is None else {'_run_receipt': receipt}
    return _run_flow(flow, rest, walked=walked, _run_state=state, **options)


_RECEIPT_INCOMPATIBLE = ('--flow-sha256', '--auto-repair', '--max-repairs', '--repair-timeout')
# Options on the replay path that take the next word as their operand. A
# `--receipt` right after one of them is that option's (missing) value, so the
# pair is ambiguous and refused rather than reinterpreted by a later parser.
_RECEIPT_OPERAND_OPTIONS = (
    '-p', '--param',                                   # _params_from
    '--task', '--goal', '--detail', '--why',           # task binding and prose
    '--journal-dir',                                   # _journal_from
    '--document', '--window-id', '--window-match',     # document and window scope
    '--approval', '--repair-packet', '--trace', '--think',  # _run_flow options
)
_NAMED_RECEIPT_USAGE = ('invalid_run_receipt: use replay <name> --receipt /absolute/private/new.json '
                        '(once, without --receipt=, --flow-sha256 or auto-repair)')


_STRICT_PARAM_OPTION = '--strict-params'
# `--json` shapes the errors main() writes for a refused task or a failed connection.
_RUN_FLAGS = ('--helper', '--yes', '-y', '--json', '--timings', '--all-windows', '--no-indicator')
_RUN_VALUES = ('--document', '--window-id', '--window-match', '--approval', '--repair-packet', '--trace',
               '--provider', '--auto-repair', '--max-repairs', '--repair-timeout', '--receipt',
               '--journal-dir', '-p', '--param')
# Read by `run` alone; `replay` ignored them, so a pinned digest was never checked.
_FILE_RUN_FLAGS, _FILE_RUN_VALUES = (_STRICT_PARAM_OPTION,), ('--flow-sha256',)


def _run_option_problem(command, args):
    """Why `run`/`replay` cannot take these words, or None.

    An unknown option was ignored and the recipe ran anyway: `--docment X`
    lost the document it was meant to stay in, `--think=0` still asked a model.
    Values are never repeated in the answer.
    """
    file_run = command == 'run'
    flags = _RUN_FLAGS + (_FILE_RUN_FLAGS if file_run else ())
    values = _RUN_VALUES + (_FILE_RUN_VALUES if file_run else ())
    i = 0
    while i < len(args):
        word = args[i]
        if word in ('-p', '--param'):
            name, equals, _ = (args[i + 1] if i + 1 < len(args) else '').partition('=')
            if not name or not equals:
                return f'{word} needs name=value'
        if word in values:
            i += 2
            continue
        if word == '--think':
            i += 2 if i + 1 < len(args) and args[i + 1].isdigit() else 1
            continue
        if (word not in flags and not word.startswith('--provider=')      # _provider_from takes both forms
                and re.fullmatch(r'--?[A-Za-z][\w-]*(=.*)?', word, re.S)):
            name = word.partition('=')[0]
            if name in values + flags + ('--think',):
                return f'{name} takes no "="; write its value as the next word'
            return f'unknown option {name}'
        i += 1
    return None


def _refuse_run_options(command, args):
    problem = _run_option_problem(command, args)
    if problem is None:
        return False
    from .access_log import record_failure
    record_failure('invalid_arguments', 'load')
    print(f'invalid_arguments: {problem}; nothing was run. See haejo {command} --help', file=sys.stderr)
    return True


_STRICT_RUN_VALUE_OPTIONS = (frozenset(_RECEIPT_OPERAND_OPTIONS) - {'--think'}) | {
    '--flow-sha256', '--receipt', '--provider',
}
_STRICT_RUN_INCOMPATIBLE = ('--auto-repair', '--max-repairs', '--repair-timeout')


def _strict_run_requested(args):
    return any(arg == _STRICT_PARAM_OPTION or arg.startswith(_STRICT_PARAM_OPTION + '=') for arg in args)


def _valid_strict_run_arguments(args):
    """Validate pairs before any parser can discard an intervening option."""
    if (args.count(_STRICT_PARAM_OPTION) != 1 or args[0] == _STRICT_PARAM_OPTION
            or args.count('--flow-sha256') != 1
            or args[args.index(_STRICT_PARAM_OPTION) - 1] == '--think'
            or any(arg.startswith((_STRICT_PARAM_OPTION + '=', '--receipt=', '--flow-sha256=', '-p=', '--param='))
                   or any(arg == flag or arg.startswith(flag + '=') for flag in _STRICT_RUN_INCOMPATIBLE)
                   for arg in args)):
        return False
    keys = set()
    for index, option in enumerate(args):
        if option not in _STRICT_RUN_VALUE_OPTIONS:
            continue
        operand = args[index + 1] if index + 1 < len(args) else ''
        option_prefix = '--' if option in ('--goal', '--detail', '--why') else '-'
        if not operand or operand.startswith(option_prefix):
            return False
        if option == '--flow-sha256' and (index == 0 or not re.fullmatch(r'[0-9a-f]{64}', operand)):
            return False
        if option in ('-p', '--param'):
            key, separator, _ = operand.partition('=')
            if not key or not separator or key in keys:
                return False
            keys.add(key)
    return True


def _publish_file_run_receipt(receipt):
    try:
        receipt.publish()
    except OSError:
        print('run_receipt_write_failed', file=sys.stderr)
    finally:
        receipt.close()


def _invalid_strict_run_arguments(args):
    message = 'use --strict-params once with --flow-sha256 DIGEST, without auto-repair, and give each -p name=value once'
    # Report a not-started result only when the independent receipt and pin
    # pairs are unambiguous even in the malformed original argument list.
    options = ('--flow-sha256', '--receipt')
    if (any(args.count(option) != 1 for option in options)
            or any(arg.startswith(option + '=') for arg in args for option in options)
            or any(arg == flag or arg.startswith(flag + '=') for arg in args for flag in _STRICT_RUN_INCOMPATIBLE)):
        return _invalid_run_parameters(message)
    indexes = [args.index(option) for option in options]
    if any(index == 0 or index + 1 >= len(args) or args[index + 1].startswith('-')
           or args[index - 1] in _STRICT_RUN_VALUE_OPTIONS for index in indexes):
        return _invalid_run_parameters(message)
    digest, path = (args[index + 1] for index in indexes)
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        return _invalid_run_parameters(message)
    from .execution_summary import ReviewedRunReceipt
    try:
        receipt = ReviewedRunReceipt(path, digest)
    except (OSError, ValueError):
        return _invalid_run_parameters(message)
    try:
        return _invalid_run_parameters(message, receipt)
    finally:
        _publish_file_run_receipt(receipt)


def _named_receipt_requested(args):
    return any(arg == '--receipt' or arg.startswith('--receipt=') for arg in args)


def _named_receipt_operand(args):
    if (args.count('--receipt') != 1 or any(arg.startswith('--receipt=') for arg in args)
            or any(arg == flag or arg.startswith(flag + '=')
                   for arg in args for flag in _RECEIPT_INCOMPATIBLE)):
        return None
    index = args.index('--receipt')
    if (index == 0 or index + 1 >= len(args) or not args[index + 1]
            or args[index + 1].startswith('-')
            or args[index - 1] in _RECEIPT_OPERAND_OPTIONS):
        return None
    return args[index + 1]


def _replay_with_receipt(original, rest, params):
    """Check the original option pair before anything loads or connects."""
    path = _named_receipt_operand(original)
    if path is None or _named_receipt_operand(rest) != path or rest[0].startswith('-'):
        print(_NAMED_RECEIPT_USAGE, file=sys.stderr)
        return 2
    if _refuse_run_options('replay', original):
        return 2
    index = rest.index('--receipt')
    from .execution_summary import ReviewedRunReceipt
    try:
        receipt = ReviewedRunReceipt(path, None, named=True)
    except (OSError, ValueError):
        print('invalid_run_receipt: use an absolute new path in a canonical owner-only directory',
              file=sys.stderr)
        return 2
    del rest[index:index + 2]
    try:
        return _with_run_outcome(lambda state: _replay_named(rest, params, receipt, state), receipt.state)
    finally:
        try:
            receipt.publish()
        except OSError:
            print('run_receipt_write_failed', file=sys.stderr)
        finally:
            receipt.close()


def version_text(start=None):
    """Read release provenance from the runtime's own location."""
    import plistlib
    import tomllib
    from pathlib import Path
    module = Path(start or __file__).resolve()
    for folder in module.parents:
        if folder.name == 'Contents' and folder.parent.suffix == '.app':
            try:
                info = plistlib.loads((folder/'Info.plist').read_bytes())
            except (OSError, ValueError):
                continue
            tag = info.get('HaejoReleaseTag')
            if isinstance(tag, str) and tag:
                commit = info.get('HaejoSourceCommit')
                return f'haejo {tag.removeprefix("v")}' + (f' ({commit[:7]})' if isinstance(commit, str) and commit else '')
    try:
        project = tomllib.loads((module.parent.parent / 'pyproject.toml').read_text(encoding='utf-8')).get('project')
    except (OSError, ValueError):
        project = None
    checkout = isinstance(project, dict) and project.get('name') == 'haejo-runtime'
    try:
        from importlib.metadata import version
        label = 'source checkout' if checkout else 'installed package'
        return f'haejo {version("haejo-runtime")} ({label})'
    except Exception:
        return 'haejo (source checkout)' if checkout else 'haejo'


def _main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("--version", "-V", "version"):
        print(version_text())
        return 0
    if not argv or argv[0] in ("--help", "-h", "help"):
        print(__doc__)
        return 0
    cmd, *rest = argv
    from .command_help import command_help
    help_text = command_help(cmd, rest)
    if help_text is not None:
        print(help_text)
        return 0

    if cmd == "doctor":
        invalid = next((arg for arg in rest if arg not in ("--check", "--json")), None)
        if invalid is not None or len(rest) != len(set(rest)):
            detail = (f"unrecognized argument: {invalid!r}" if invalid is not None
                      else "--check and --json may each be passed once")
            if "--json" in rest:
                print(json.dumps({"type": "error", "error": "invalid_arguments", "detail": detail}))
            else:
                print(f"usage: haejo doctor [--check] [--json]\n{detail}", file=sys.stderr)
            return 2
        if sys.platform != "darwin":
            detail = "doctor is macOS-only; see docs/windows.md"
            if "--json" in rest:
                print(json.dumps({"type": "error", "error": "unsupported_platform", "detail": detail}))
            else:
                print(detail)
            return 2

    if cmd == 'memory':
        from .memory import main as memory_main
        return memory_main(rest)

    if cmd == 'task':
        from .task import main as task_main
        return task_main(rest)

    if cmd in ('observe','session','windows','activate','launch','capture','drag','hover','resize') and any(arg.startswith('ios:') for arg in rest):
        print(json.dumps({'type':'error','error':'ios_bridge_not_configured','effect':'not_started'}))
        return 2

    if cmd == 'auth':
        from .credential_cli import main as credential_main
        return credential_main(rest,driver_factory=_make_driver)

    # Wheels do not include source-only evaluator fixtures. Report that before
    # importing native GUI dependencies, which an isolated install may lack.
    if cmd == "eval":
        import os as _os
        evaluator = _os.path.join(_os.path.dirname(_os.path.dirname(
            _os.path.abspath(__file__))), "examples", "eval.py")
        if not _os.path.isfile(evaluator):
            print("평가 fixture는 wheel에 포함되지 않습니다. 소스 checkout에서 "
                  "examples/eval.py를 실행하세요.")
            return 2

    # Everything that touches the screen, stopped before it can misreport a
    # sandbox as a missing permission. Reading and writing recipes, and
    # learning one, still work in a sandbox.
    if cmd in ("parallel", "windows", "doctor", "apps", "launch", "activate", "open-url", "first-run", "observe", "session", "batch", "document-attachments", "capture", "drag", "resize", "hover", "vroid-drag", "vroid-focus", "run", "replay", "do", "eval"):
        if sys.platform == "win32":
            if cmd in ("parallel", "windows", "launch", "activate", "open-url", "first-run", "document-attachments", "capture", "drag", "resize",
                       "hover", "vroid-drag", "vroid-focus"):
                print(f"{cmd} is macOS-only; see docs/windows.md")
                return 2
            from .windows_driver import keep_awake
            from .windows_control import control
            # Esc stops the run; the notice never takes focus. No prompt.
            notice = "--no-indicator" not in rest
            # Consumed here, so every screen command accepts it as on `do`.
            rest = [arg for arg in rest if arg != "--no-indicator"]
            with keep_awake(), control(notice=notice):
                return _dispatch(cmd, rest)
        from .session import SANDBOXED, sandboxed
        if sandboxed():
            if cmd == "doctor" and "--json" in rest:
                print(json.dumps({"type": "error", "error": "sandboxed", "detail": SANDBOXED},
                                 ensure_ascii=False))
            else:
                print(SANDBOXED)
            return 3
        if cmd == "doctor" and rest:
            return _dispatch(cmd, rest)
        # Hold the display awake for as long as this command runs. Only `do`
        # did, but an agent drives Haejo one command at a time — observe, run,
        # replay — and with this Mac's 3-minute screensaver lock the screen
        # locked in the middle of its work (2026-09-28). Release the assertion
        # when this invocation ends, even when main is called in a long-lived
        # process or command dispatch raises. -w also covers abrupt exit.
        from .session import KeepAwake
        with KeepAwake():
            return _dispatch(cmd, rest)

    return _dispatch(cmd, rest)


def _dispatch(cmd, rest):
    if cmd == 'run' and _strict_run_requested(rest) and not _valid_strict_run_arguments(rest):
        return _invalid_strict_run_arguments(rest)
    if cmd == 'replay' and _named_receipt_requested(rest) and _named_receipt_operand(rest) is None:
        # Journal parsing below removes words; judge the receipt pair first,
        # also when this entry is called directly rather than through main().
        print(_NAMED_RECEIPT_USAGE, file=sys.stderr)
        return 2
    try:
        directory, rest = _journal_from(rest)
    except ValueError as exc:
        print(str(exc))
        return 2
    if directory is None:
        # Nested `do <IR file>` dispatch retains its enclosing run's barrier.
        return _dispatch_command(cmd, rest)
    if cmd not in ('do', 'run', 'replay', 'web-upload'):
        print('--journal-dir is supported only for do/run/replay/web-upload')
        return 2
    if sys.platform == 'win32':
        # The journal pins its directory by POSIX descriptor and owner id.
        print('--journal-dir is macOS-only; see docs/windows.md')
        return 2
    with ExitStack() as stack:
        token = _execution_journal.set((directory, stack))
        try:
            return _dispatch_command(cmd, rest)
        except _JournalUnavailable:
            print('dispatch_journal_unavailable — private owned journal directory required')
            return 2
        finally:
            _execution_journal.reset(token)


_MENU_JSON_OUT = None


def _dispatch_command(cmd, rest):
    global _MENU_JSON_OUT
    if cmd == 'do' and '--json' in rest and _MENU_JSON_OUT is None:
        from .menu_approval import enabled as _menu_enabled
        if _menu_enabled():
            # With menu approval and --json, stdout carries only the final JSON
            # object; narration, guidance and trace lines go to stderr.
            import contextlib
            _MENU_JSON_OUT = sys.stdout
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    return _dispatch_command(cmd, rest)
            finally:
                _MENU_JSON_OUT = None
    if cmd == 'parallel':
        from .parallel_run import main as parallel_main
        return parallel_main(rest)
    from .command_help import command_help
    help_text = command_help(cmd, rest)
    if help_text is not None:
        print(help_text)
        return 0
    if cmd == 'uninstall':
        from .uninstall import main as uninstall_main
        return uninstall_main(rest)
    if cmd == 'activity':
        from .activity import main as activity_main
        return activity_main(rest)
    if cmd == 'logs':
        from .access_log import recent_logs, private_directory, log_directory
        if rest not in ([], ['--json'], ['--open']):
            print('usage: haejo logs [--json|--open]')
            return 2
        try:
            if rest == ['--open']:
                from AppKit import NSWorkspace
                from Foundation import NSURL
                folder = private_directory(log_directory())
                return 0 if NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(folder))) else 1
            report = recent_logs()
        except (OSError, ImportError):
            print('access_log_unavailable')
            return 1
        if rest == ['--json']:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print(report['directory'])
            for row in report['files']:
                print(row['name'])
        return 0

    if cmd == 'launch':
        targets = [value for value in rest if value != '--helper']
        if len(targets) != 1 or rest.count('--helper') > 1:
            print('usage: launch <bundle-id> [--helper]')
            return 2
        from .app_launch import launch_app
        from .app_names import with_app_hint
        result = with_app_hint(launch_app(targets[0]), targets[0])
        from .access_log import current
        if current.get() is not None:
            current.get().task_result(result)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get('type') == 'app_launch' else 1

    if cmd == 'keep-awake':
        # Opt-in: keep the screen from idle-locking during long remote work.
        if sys.platform != 'darwin':
            print('keep-awake is macOS-only; see docs/windows.md')
            return 2
        from .session import keep_awake_for, stop_keep_awake, KEEP_AWAKE_MAX_MINUTES
        usage = f'usage: keep-awake [--minutes 1..{KEEP_AWAKE_MAX_MINUTES}] | keep-awake --stop'
        if rest == ['--stop']:
            stopped = stop_keep_awake()
            print(json.dumps(stopped))
            return 1 if stopped.get('unverified') else 0
        minutes = 60
        if rest:
            if len(rest) != 2 or rest[0] != '--minutes' or not rest[1].isdigit():
                print(usage)
                return 2
            minutes = int(rest[1])
        try:
            print(json.dumps(keep_awake_for(minutes)))
        except ValueError:
            print(usage)
            return 2
        except (RuntimeError, OSError):
            print(json.dumps({'type': 'error', 'error': 'keep_awake_unverified', 'effect': 'not_started',
                              'detail': 'the previous holder could not be checked; run keep-awake --stop again'}))
            return 1
        return 0

    if cmd == 'page':
        if sys.platform != 'darwin':
            print('page is macOS-only; see docs/windows.md')
            return 2
        from .safari_js import main as page_main
        return page_main(rest)

    if cmd == 'open-url':
        # Behind what the person is using; --front (or --window, which picks a
        # window by bringing it forward) shows the browser.
        args = [value for value in rest if value not in ('--helper', '--front')]
        front = '--front' in rest
        browser = None
        if '--browser' in args:
            at = args.index('--browser')
            browser = args[at + 1] if at + 1 < len(args) else None
            args = args[:at] + args[at + 2:]
        # The browser opens a link in its front window. With --window that
        # window is brought forward first, so the tab lands in it rather than
        # in whatever window another task left in front (2026-10-29).
        window = None
        if '--window' in args:
            at = args.index('--window')
            window = args[at + 1] if at + 1 < len(args) else None
            args = args[:at] + args[at + 2:]
        if len(args) != 1 or rest.count('--helper') > 1 or rest.count('--front') > 1 or ('--browser' in rest and browser is None) \
                or ('--window' in rest and (window is None or '--helper' not in rest)):
            print('usage: open-url <http(s) URL> [--browser <bundle-id>] [--front] [--window <part of its title>] [--helper]'
                  '  (opens behind the app in use; --front shows the browser; --helper confirms the page loaded;'
                  ' --window needs --helper and brings that window forward)')
            return 2
        from .open_url import open_url, DEFAULT_BROWSER
        driver = None
        if '--helper' in rest:
            from .helper import HelperUnavailable, HelperLeaseRefused
            try:
                driver = _make_driver(rest)
            except (HelperUnavailable, OSError, ValueError) as exc:
                if isinstance(exc, HelperLeaseRefused):
                    raise
                _record_reason('helper_unavailable', 'helper')
                print(json.dumps({'type': 'error', 'error': 'helper_unavailable', 'effect': 'not_started',
                                  'hint': 'haejo doctor --check'}))
                return 1
        result = None
        if window is not None:
            from .app_launch import activate_app
            shown = activate_app(browser or DEFAULT_BROWSER, window=window, driver=driver)
            if not (shown.get('foreground_verified') and shown.get('window_verified')):
                result = {'type': 'error', 'error': shown.get('error') or 'window_not_verified',
                          'effect': 'not_started', 'window': window,
                          **({'windows': shown['windows']} if 'windows' in shown else {})}
        if result is None:
            result = open_url(args[0], browser=browser or DEFAULT_BROWSER, driver=driver, front=front or window is not None)
        from .app_names import with_app_hint
        result = with_app_hint(result, browser or DEFAULT_BROWSER)
        from .access_log import current
        if current.get() is not None:
            current.get().task_result({k: v for k, v in result.items() if k not in ('url', 'landed_url', 'shown_url', 'note', 'hint')})
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get('type') == 'url_opened' else 1

    if cmd == 'activate':
        # Only on a person's request: an agent never takes the foreground on
        # its own (skill/SKILL.md). --window needs the signed helper's AX access.
        args = [value for value in rest if value != '--helper']
        window = None
        if '--window' in args:
            at = args.index('--window')
            window = args[at + 1] if at + 1 < len(args) else None
            args = args[:at] + args[at + 2:]
        if len(args) != 1 or rest.count('--helper') > 1 or (window is not None and '--helper' not in rest) \
                or ('--window' in rest and window is None):
            print('usage: activate <bundle-id> [--window <part of its title>] [--helper]  (--window needs --helper)')
            return 2
        from .app_launch import activate_app
        driver = None
        if window is not None or '--helper' in rest:
            # With the helper the result also says a window is showing.
            from .helper import HelperUnavailable, HelperLeaseRefused
            try:
                driver = _make_driver(rest)
            except (HelperUnavailable, OSError, ValueError) as exc:
                if isinstance(exc, HelperLeaseRefused):
                    raise
                print(json.dumps({'type': 'error', 'error': 'helper_unavailable', 'target': args[0],
                                  'effect': 'not_started', 'hint': 'haejo doctor --check'}))
                return 1
        from .app_names import with_app_hint
        result = with_app_hint(activate_app(args[0], window=window, driver=driver), args[0])
        from .access_log import current
        if current.get() is not None:
            current.get().task_result(result)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get('type') == 'app_activation' and result.get('window_verified', True) else 1

    if cmd == 'first-run':
        if sorted(rest) != ['--helper', '--yes']:
            print('usage: first-run --helper --yes (creates one document and writes the fixed welcome text)')
            return 2
        from .first_run import run_first_task
        from .helper import HelperUnavailable, HelperLeaseRefused
        try:
            driver = _make_driver(rest)
        except (HelperUnavailable, OSError, ValueError) as exc:
            if isinstance(exc, HelperLeaseRefused):
                raise
            result = dict(type='first_run', status='failed', stage='connect',
                          error='helper_unavailable', effect='not_started',
                          model_calls=0, save_command_sent=False, repeat_write=False,
                          hint='haejo doctor --check')
            from .access_log import current
            if current.get() is not None:
                current.get().task_result(result)
            print(json.dumps(result))
            return 1
        try:
            result = run_first_task(driver)
        finally:
            driver.close()
        from .access_log import current
        if current.get() is not None:
            current.get().task_result(result)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get('status') == 'text_verified' else 1

    if cmd == 'repair':
        from .repair_packet import main as repair_main
        return repair_main(rest)

    if cmd == 'batch':
        from .flow_batch import run_batch
        return run_batch(rest, make_driver=_make_driver, run_flow=_run_flow,
                         stdin=sys.stdin, emit=lambda text:print(text,flush=True),
                         load_recipe=_load_recipe)

    if cmd == 'session':
        from .flow_session import run_session
        return run_session(rest, make_driver=_make_driver, run_flow=_run_flow,
                           stdin=sys.stdin, emit=lambda text: print(text, flush=True))

    if cmd == 'attach':
        from .page_attach import main as attach_main
        return attach_main(rest)

    if cmd == 'web':
        from .web_runtime import main as web_main
        return web_main(rest)

    if cmd == 'web-upload':
        from .web_upload_cli import main as upload_main
        return upload_main(rest, wrap_driver=_with_journal)

    if cmd == "doctor":
        from . import onboard
        if "--json" in rest:
            report = onboard.status()
            print(json.dumps(report, ensure_ascii=False))
            if not report["ok"]:
                _record_reason(_not_ready(report), "permission")
            return 0 if report["ok"] else 1
        if "--check" not in rest:
            from .legacy_data import migrate_legacy_data
            for old, new in migrate_legacy_data():
                print(f"Tacto 데이터를 옮겼습니다: {old} -> {new}")
        ok = onboard.run(interactive="--check" not in rest)
        if not ok:
            _record_reason(_not_ready(onboard.status()), "permission")
        return 0 if ok else 1

    if cmd == "eval":
        # Run the suite through this process, so the helper scenarios
        # see the signed launcher in their ancestry.
        import runpy, os as _os
        root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        product = '--product-comparison' in rest
        if rest.count('--product-comparison') > 1:
            print('--product-comparison may be supplied only once')
            return 2
        evaluator = _os.path.join(root, "examples", "product_comparison.py" if product else "eval.py")
        if not _os.path.isfile(evaluator):
            print("평가 fixture는 wheel에 포함되지 않습니다. 소스 checkout에서 "
                  "examples/eval.py를 실행하세요.")
            return 2
        # runpy keeps OUR argv, and the suite reads it to narrow the run — so
        # hand it the arguments meant for it, not the ones meant for us.
        argv = sys.argv
        sys.argv = [_os.path.basename(evaluator), *([r for r in rest if r != '--product-comparison'] if product else rest)]
        try:
            runpy.run_path(evaluator, run_name="__main__")
        finally:
            sys.argv = argv
        return 0

    if cmd == "windows":
        args=[x for x in rest if x!='--helper']
        if len(args)!=1 or args[0].startswith('-'):
            print('usage: windows <bundle-id> --helper');return 2
        driver=_make_driver(rest)
        if 'observe.window_list' not in getattr(driver,'capabilities',()):
            print('{"type":"error","error":"window_list_unavailable"}');return 1
        from .app_names import with_app_hint
        reply=with_app_hint(driver.windows(args[0]),args[0]);print(json.dumps(reply,ensure_ascii=False))
        return 0 if reply.get('type')=='windows' else 1

    if cmd == "apps":
        try:
            r = _make_driver(rest).list_targets()
        except DirectPermissionMissing:
            # Advice elsewhere sends people here for a bundle ID, and macOS
            # gives the list of running apps to any process.
            from .driver import Driver
            r = Driver.list_targets()
        if r.get("type") == "error":
            print(f"{r.get('error')}: {r.get('detail', '')}")
            return 1
        if not r["apps"]:
            if sys.platform == "win32":
                # SSH and services run in session 0, where no app windows exist.
                print("보이는 앱 창이 없습니다 — SSH나 서비스(session 0)에서는 데스크톱 앱이 보이지 않습니다. "
                      "로그인한 데스크톱의 터미널에서 실행하세요.")
            else:
                print("화면(GUI) 세션에 연결돼 있지 않습니다 — tmux 밖에서 실행하거나 "
                      "reattach-to-user-namespace 를 쓰세요.")
            return 1
        for a in sorted(r["apps"], key=lambda x: x["displayName"]):
            print(f"  {a['id']:40} {a['displayName']}")
        return 0

    if cmd == "observe":
        app = "<app.exe | pid:N>" if sys.platform == "win32" else "<bundle-id>"
        usage = (f"usage: observe {app} [--helper] [--json] [--all-windows | --document <absolute path>]"
                 " [--overview | --region NAME]"
                 " [--reveal <exact label>]... [--until '<postcondition JSON>' | --until-text TEXT"
                 " | --until-gone TEXT] [--timeout SECONDS]")

        def refuse(reason):
            print(f"observe: {reason}; nothing was read\n{usage}")
            return 2
        structured = "--json" in rest
        until = None
        until_options = [flag for flag in ("--until", "--until-text", "--until-gone", "--timeout") if flag in rest]
        if until_options:
            # Wait inside one command instead of polling observe from outside:
            # 77 separate observes in 24 s on 2026-11-04, each its own process.
            values = {}
            for flag in until_options:
                k = rest.index(flag)
                if rest.count(flag) != 1 or k + 1 >= len(rest):
                    return refuse(f"give {flag} once, followed by its value")
                values[flag] = rest[k + 1]
                rest = rest[:k] + rest[k + 2:]
            kinds = [flag for flag in ("--until", "--until-text", "--until-gone") if flag in values]
            if len(kinds) != 1:
                return refuse("use one of --until, --until-text or --until-gone"
                              + ("" if kinds else "; --timeout only limits such a wait"))
            try:
                timeout_s = float(values.get("--timeout", "10"))
                import math as _math
                if not _math.isfinite(timeout_s) or not 0 < timeout_s <= 300:
                    raise ValueError
            except ValueError:
                print("usage: --timeout SECONDS (0 < seconds <= 300)"); return 2
            kind, raw = kinds[0], values[kinds[0]]
            if kind == "--until-text":
                until = lambda tree, text=raw: text in tree
            elif kind == "--until-gone":
                until = lambda tree, text=raw: text not in tree
            else:
                from .flow import Flow
                from .flow_errors import feedback
                try:
                    condition = json.loads(raw)
                    if not isinstance(condition, dict):
                        raise ValueError("postcondition must be an object, not " + type(condition).__name__)
                    # A typo here would otherwise wait out the whole timeout on a
                    # check that can never pass.
                    known = {"field", "equals", "contains", "absent", "attribute", "absent_role", "all_of"}
                    unknown = sorted(set(condition) - known)
                    problem = None
                    if unknown:
                        problem = f"unknown key; use only {', '.join(sorted(known))}"
                    elif not any(condition.get(key) for key in ("equals", "contains", "absent", "absent_role", "all_of")):
                        problem = "add equals, contains, absent, absent_role or all_of"
                    if problem:
                        print("invalid_until: " + problem); return 2
                    probe = Flow.from_json(json.dumps({"schema": 2, "name": "until", "target": "until.check",
                        "steps": [{"action": "read", "selector": {"role": "Window"},
                                   "postcondition": condition}]}))
                    until = probe.steps[0].postcondition.check
                    field = probe.steps[0].postcondition.field
                    if field is not None and not field._names_something():
                        print("invalid_until: field names no element — add title, desc, identifier, value,"
                              " subrole or placeholder next to role"); return 2
                except json.JSONDecodeError as error:
                    print(f"invalid_until: not JSON ({error.msg} at column {error.colno})"); return 2
                except (ValueError, TypeError, KeyError) as error:
                    print("invalid_until: " + feedback(error).replace("steps[0].", "")); return 2
            if "--document" in rest or "--reveal" in rest:
                return refuse("a wait cannot be combined with --document or --reveal")
        from .window_scope import take_window_arg, bind_window
        try:rest,window_id=take_window_arg(rest)
        except ValueError as error:print(str(error));return 2
        identities='--window-identity' in rest
        rest=[arg for arg in rest if arg!='--window-identity']
        reveal = []
        while "--reveal" in rest:
            # Each one an exact name to look for past the per-container cap.
            k = rest.index("--reveal")
            if k + 1 >= len(rest):
                return refuse("--reveal needs the exact label to look for")
            reveal.append(rest[k + 1])
            rest = rest[:k] + rest[k + 2:]
        from .protocol import reveal_problem
        if reveal and "--document" in rest:
            return refuse("--reveal cannot be combined with --document")
        if reveal and reveal_problem(reveal):
            return refuse("--reveal: " + reveal_problem(reveal))
        if rest.count("--json") > 1:
            return refuse("give --json once")
        document = None
        if "--document" in rest:
            k = rest.index("--document")
            if rest.count("--document") != 1 or k + 1 >= len(rest):
                return refuse("give --document once, followed by its path")
            if "--all-windows" in rest:
                return refuse("use either --document or --all-windows")
            document = rest[k + 1]
            rest = rest[:k] + rest[k + 2:]
            if not document.startswith("/"):
                return refuse("--document needs an absolute path, starting with /")
        overview = "--overview" in rest
        region_name = None
        if "--region" in rest:
            k = rest.index("--region")
            if overview:
                return refuse("use either --overview or --region")
            if (rest.count("--region") != 1 or k + 1 >= len(rest)
                    or not rest[k + 1].strip() or rest[k + 1].startswith("-")):
                return refuse("give --region once, followed by a region name from --overview")
            region_name = rest[k + 1]
            rest = rest[:k] + rest[k + 2:]
        if rest.count("--overview") > 1:
            return refuse("give --overview once")
        if identities and (overview or region_name is not None):
            return refuse("--window-identity cannot be combined with --overview or --region")
        targets = [value for value in rest if value not in ("--helper", "--all-windows", "--json", "--overview")]
        for word in targets:
            if word.startswith("-"):
                return refuse(f"unknown option {word.partition('=')[0]}"
                              + (" (options and values are separate words)" if "=" in word else ""))
        if len(targets) != 1:
            return refuse("name one app" if not targets else "name only one app; quote a value that has spaces")
        if document is not None and targets[0]!='com.apple.TextEdit':
            print('document_scope_unavailable: --document requires com.apple.TextEdit')
            return 2
        if identities and document is not None:
            print('window identity discovery cannot be combined with --document');return 2
        driver=_make_driver(rest)
        if window_id is not None:
            problem=bind_window(driver,targets[0],window_id)
            if problem is not None:
                _record_reason(problem.get('error'), 'select_window', targets[0])
                print(json.dumps(problem));return 1
            from .window_scope import tab_note
            note=tab_note(driver)
            if note:print(note,file=sys.stderr)
        if until is not None:
            if identities:
                print('--window-identity is not reported with --until', file=sys.stderr)
            import time as _time
            started = _time.monotonic()
            import inspect
            share = {"yield_between": True} if window_id is None and "yield_between" in inspect.signature(driver.wait_until).parameters else {}
            o = driver.wait_until(targets[0], until, timeout_ms=int(timeout_s * 1000), poll_ms=400, **share)
            waited = round(_time.monotonic() - started, 2)
            if o.get("type") == "timeout":
                last = o.get("last_obs") or {}
                o = {"type": "error", "error": "until_timeout", "effect": "not_started", "waited_s": waited,
                     "detail": f"{timeout_s:g}초 안에 조건이 화면에 나타나지 않았습니다",
                     **({"tree": last["tree"]} if structured and isinstance(last.get("tree"), str) else {})}
                _record_reason("until_timeout", "observe", targets[0])
                if not structured and isinstance(last.get("tree"), str):
                    print(f"until_timeout: {o['detail']} (waited {waited}s) — 마지막 화면:")
                    print(last["tree"] if "--all-windows" in rest else focused_window_view(last["tree"]))
                    return 1
            elif o.get("type") == "observation":
                o = {**o, "waited_s": waited}
        else:
            o = (_document_observation(driver,targets[0],document) if document is not None
                 else driver.observe(targets[0], "tree_full", reveal=reveal, **({"window_identity":True} if identities else {})) if reveal
                 else driver.observe(targets[0], "tree_full", window_identity=True) if identities
                 else driver.observe(targets[0], "tree_full"))
        if (overview or region_name is not None) and o.get("type") == "observation":
            from .observation_paging import observation_regions, observation_view
            regions = observation_regions(o['tree'], exact_name=region_name)
            if region_name is not None and len(regions) != 1:
                o = {'type': 'error', 'effect': 'not_started',
                     'error': 'observation_region_ambiguous' if regions else 'observation_region_missing',
                     'detail': 'Use --overview to inspect named regions in the current observation.'}
            else:
                o = observation_view(o, regions=regions if overview else None,
                                     region=regions[0] if region_name is not None else None)
            if not structured and o.get('observation_view') == 'overview':
                for region in o['regions']:
                    path = ' / '.join((*region['path'], region['label']))
                    print(f"{path} [{region['role']}] ({region['element_count']})")
                if o.get('truncated') or o.get('has_more_observation'):
                    print("… (트리 일부만 표시)")
                return 0
            if not structured and o.get('observation_view') == 'region':
                print(o['tree'])
                if o.get('truncated') or o.get('has_more_observation'):
                    print("… (트리 일부만 표시)")
                return 0
        if o.get("type") != "observation":
            _record_reason(o.get("error") or "observation_failed", "observe", targets[0])
        if structured:
            try:
                encoded=json.dumps(o,ensure_ascii=False,allow_nan=False)
            except (TypeError,ValueError,OverflowError):
                print('{"type":"error","error":"observation_serialization_failed"}')
                return 1
            print(encoded)
            return 0 if o.get("type") == "observation" else 1
        if o["type"] != "observation":
            if document is not None:_emit_pin_diagnostic(o.get('pin_reason_code'))
            reason = o.get("reason_code") if document is not None else o.get("reason")
            suffix = f" (reason={reason})" if reason else ""
            if document is not None and o.get('pin_reason_code'):
                suffix += f" (pin_reason={o['pin_reason_code']})"
            print(f"{o.get('error')}{suffix}: {o.get('detail','')}")
            if o.get("hint"):
                print(f"  hint: {o['hint']}")
            return 1
        if document is not None:
            print(o['tree'])
            return 0
        print(o["tree"] if "--all-windows" in rest else focused_window_view(o["tree"]))
        return 0

    if cmd == "vroid-focus":
        from .vroid_focus import main as focus_main
        return _after_arguments(focus_main, rest)

    if cmd == "capture":
        from .native_drag import capture_main
        return _after_arguments(capture_main, rest)
    if cmd == "drag":
        from .native_drag import main as drag_main
        return _after_arguments(drag_main, rest)
    if cmd == 'resize':
        from .window_resize import main as resize_main
        return _after_arguments(resize_main, rest, close=True)
    if cmd == "hover":
        from .native_hover import main as hover_main
        return _after_arguments(hover_main, rest)
    if cmd == "vroid-drag":
        from .vroid_drag import main as drag_main
        return _after_arguments(drag_main, rest)

    if cmd == "document-attachments":
        if len(rest) != 2 or rest.count('--helper') != 1:
            print('usage: document-attachments <canonical TextEdit document path> --helper')
            return 2
        path = next(value for value in rest if value != '--helper')
        try:
            from .native_document import validate_document_selection_path
            validate_document_selection_path(path)
        except (ValueError, TypeError):
            print('{"type":"error","error":"invalid_document_selector"}')
            return 2
        driver = _make_driver(rest)
        text = driver.document_text('com.apple.TextEdit', document_path=path, max_utf16_units=100000)
        unavailable = {'type':'error','error':'document_attachment_metadata_unavailable','effect':'not_started'}
        if text.get('type') != 'document_text' or text.get('document_path') != path:
            result = unavailable
        else:
            result = driver.document_attachment_metadata('com.apple.TextEdit', text['document_token'])
            import hashlib
            encoded = text['text'].encode('utf-16-le')
            positions = [i//2 for i in range(0, len(encoded), 2) if encoded[i:i+2] == b'\xfc\xff']
            if (result.get('type') != 'document_attachment_metadata' or result.get('document_path') != path
                    or result.get('text_sha256') != hashlib.sha256(text['text'].encode('utf-8')).hexdigest()
                    or result.get('utf16_length') != len(encoded)//2
                    or [row['utf16_index'] for row in result.get('occurrences', [])] != positions):
                result = unavailable
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result.get('type') == 'document_attachment_metadata' else 1

    if cmd == "menu-state":
        # Read-only: is a menu item enabled for this app right now? A
        # background app often reports items disabled that work in front
        # (Save, New Folder — 2026-10-09); this makes that visible without
        # pressing anything.
        args = [value for value in rest if value != "--helper"]
        wait_seconds=None
        if '--wait-enabled' in args:
            try:
                if args.count('--wait-enabled')!=1:raise ValueError()
                index=args.index('--wait-enabled')
                wait_seconds=float(args[index+1])
                import math
                if not math.isfinite(wait_seconds) or not 0<=wait_seconds<=60:raise ValueError()
                del args[index:index+2]
            except (ValueError,IndexError):
                print('usage: --wait-enabled SECONDS (finite 0..60)');return 2
        unknown = _unknown_option(args, ())
        if unknown is not None:
            # It was looked for as a menu item.
            print(f"menu-state: unknown option {unknown}; nothing was read. See haejo menu-state --help")
            return 2
        if len(args) < 3 or args[0].startswith("-"):
            print("usage: menu-state <bundle-id> <Menu> <Item> [<Submenu item> ...] [--helper] [--wait-enabled SECONDS]")
            return 2
        if wait_seconds is not None:
            from .menu_readiness import wait_menu_enabled
            result=wait_menu_enabled(_make_driver(rest),args[0],args[1:],timeout_seconds=wait_seconds)
            print(json.dumps(result.to_dict(),ensure_ascii=False))
            return 0 if result.state=='ready' else 1
        from .app_names import with_app_hint
        result = with_app_hint(_make_driver(rest).menu_state(args[0], args[1:]), args[0])
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("type") == "menu_state" else 1

    if cmd == "show":
        if (len(rest) not in (1, 2) or rest[0].startswith('-')
                or (len(rest) == 2 and rest[1] != '--compact')):
            print("usage: haejo show <name | flow.json> [--compact]")
            return 2
        name = rest[0]
        is_path = '/' in name or name.endswith('.json')
        try:
            if is_path:
                from .flow import Flow
                with open(name, encoding='utf-8') as source:
                    flow = Flow.from_json(source.read())
            else:
                flow = _load_recipe(name)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            if not is_path and isinstance(exc, FileNotFoundError):
                from os.path import lexists
                if exc.filename is None or not lexists(exc.filename):
                    print(f'flow_not_found: no saved flow named {name!r} — names: haejo list', file=sys.stderr)
                    return 1
            from .flow_errors import feedback
            print('invalid_flow: ' + feedback(exc), file=sys.stderr)
            return 2
        print(flow.to_json(compact=len(rest) == 2))
        return 0

    if cmd == "candidates":
        # What the screen loop worked out and would like to become a recipe,
        # with the reasons it is not one yet. Nothing here replays.
        from .promote import CandidateStore
        cs = CandidateStore()
        names = cs.list()
        if not names:
            print("  (아직 제안된 것이 없습니다)")
            return 0
        print(f"  제안 위치: {cs.path}\n")
        for n in names:
            rec = cs.get(n) or {}
            why = rec.get("blocked_by") or []
            mark = "준비됨" if not why else "아직"
            print(f"  [{mark}] {n}  ({rec.get('runs', 1)}회)  "
                  f"{rec.get('candidate', {}).get('goal', '')[:40]}")
            for w in why:
                print(f"           · {w}")
            params = rec.get("parameters") or {}
            if params:
                print(f"           부탁에서 온 값: {', '.join(params)}")
            explored = (rec.get("candidate") or {}).get("explored") or []
            if explored:
                print("           살펴보기만 한 단계(레시피에서 뺌): "
                      + ", ".join(str(a.get("label") or a.get("match")) for a in explored))
        print("\n  레시피로 만들려면:  haejo promote <이름>")
        return 0

    if cmd == "promote":
        from .flow import Flow
        from .promote import CandidateStore
        if not rest:
            print("사용법: haejo promote <이름>"); return 2
        name = rest[0]
        rec = CandidateStore().get(name)
        if rec is None:
            print(f"  '{name}' 제안을 찾지 못했습니다"); return 1
        why = rec.get("blocked_by") or []
        if why or not rec.get("flow"):
            print(f"  '{name}' 은 아직 레시피가 될 수 없습니다:")
            for w in why:
                print(f"    · {w}")
            return 1
        import json as _json
        flow = Flow.from_json(_json.dumps(rec["flow"]))
        chosen, words = _params_from(rest[1:])
        try:
            provider, words = _provider_from(words)
        except ValueError as exc:
            print(str(exc)); return 2
        # Where the walk chose by what it READ, replaying the choice blindly
        # is wrong the first time the screen differs. A model reviews the
        # walk once for such steps; the recording decides which proposals
        # stand. Only a click made while a value was on screen can be one.
        if "--no-decisions" not in words:
            try:
                flow = _promote_decisions(rec, flow, provider)
            except _Refused as exc:
                print(f"  {exc}"); return 1
        # Which values become inputs is the person's call, not the run's: the
        # candidate only reports which ones came from the request.
        offered = rec.get("parameters") or {}
        unknown = [lit for lit in chosen if lit not in offered]
        if unknown:
            print(f"  부탁에서 온 값이 아닙니다: {', '.join(unknown)}"
                  f"  (고를 수 있는 값: {', '.join(offered) or '없음'})")
            return 1
        if chosen:
            from .reparam import parameterize as _par, digits_table as _dt
            concrete = flow
            flow = _par(concrete, chosen, tables=_dt())
            # The template, given back this run's values, must BE this run's
            # recipe. Anything else means a value was not (or not only) where
            # the template put it, and the recipe would replay something else.
            if not _same_steps(flow.bind(**{p: lit for lit, p in chosen.items()}), concrete):
                print("  입력으로 바꾼 레시피가 원래 실행을 그대로 재현하지 않습니다 — 만들지 않았습니다")
                return 1
            # The sentences it answers: what was said, and what the reading of
            # it came to, each with the chosen values marked as inputs. Only a
            # sentence where every value appears exactly once is kept — one
            # where "25" appears twice cannot say which of them is the input.
            said = [rec.get("request") or "", (rec.get("candidate") or {}).get("goal") or ""]
            intents = []
            for sentence in dict.fromkeys(x for x in said if x):
                if all(len(re.findall(rf"(?<![0-9]){re.escape(lit)}(?![0-9])", sentence)) == 1
                       for lit in chosen):
                    for lit, p in chosen.items():
                        sentence = re.sub(rf"(?<![0-9]){re.escape(lit)}(?![0-9])",
                                          "{{%s}}" % p, sentence)
                    intents.append(sentence)
            flow.intents = intents
        else:
            flow.intents = [x for x in dict.fromkeys(
                [rec.get("request") or "", (rec.get("candidate") or {}).get("goal") or ""]) if x]
        path = FlowStore().save(flow)
        print(f"  '{name}' 을 레시피로 만들었습니다 → {path}")
        from .flow import every_step
        asks = sum(st.action == "decide" for st in every_step(flow.steps))
        how = (f"재생할 때 판단 지점 {asks}곳에서만 모델에 묻습니다" if asks
               else "이제 토큰 없이 재생됩니다")
        # A value a decision now chooses is not an input any more.
        decided = {c for st in flow.steps if st.action == "decide" for c in st.params["choices"]}
        offered = {lit: at for lit, at in offered.items() if lit not in decided}
        # Values inside a branch belong to that case, not to the request.
        if any("branches" in st.params for st in flow.steps if st.action == "decide"):
            offered = {}
        if flow.params:
            example = " ".join(f"-p {p}=…" for p in flow.params)
            print(f"  {how}:  haejo replay {flow.name} {example}")
        else:
            print(f"  {how}:  haejo run {path}")
            if offered:
                print(f"  값을 바꿔 쓰려면:  haejo promote {name} "
                      + " ".join(f"-p {lit}=이름" for lit in offered))
        return 0

    if cmd == "flows":
        from .flow_library import main as _flows
        return _flows(rest)

    if cmd == "list":
        store = FlowStore()
        names = store.list()
        if not names:
            print("  (no saved flows)")
            return 0
        print(f"  저장 위치(Flow IR): {store.path}")
        for n in names:
            print(f"  {n}")
        print("  전체 IR 보기:  haejo show <이름>  ·  관리:  haejo flows --help")
        return 0

    if cmd == "compile":
        # STAGE 1 only: natural language -> Flow IR. Spends model tokens;
        # writes the recipe and stops. Nothing on screen is touched.
        if not rest:
            from .authoring import PROVIDER_ORDER
            print('usage: compile "<intent>" [-o <flow.json>] [--verify] '
                  '[--repair-rounds N] [--compile-engine claude|codex|opencode|cxweb]')
            print('  무효 레시피는 실행 없이 기본 최대 1회 모델에 수정 요청합니다. '
                  '--repair-rounds 0으로 추가 호출을 끕니다.')
            print('  --verify[ --verify-rounds N]: 만든 레시피를 실행해 보고, 실패하면 '
                  '그 이유를 모델에 돌려주어 N번까지 고칩니다 (화면을 조작합니다)')
            print('  기본 auto — 시도 순서: ' + ' -> '.join(PROVIDER_ORDER))
            return 2
        out = provider = None
        # Verification RUNS the recipe, so it is opt-in: compile otherwise
        # promises not to touch the screen.
        verify = "--verify" in rest
        rounds = 1
        if '--repair-rounds' in rest and '--verify-rounds' in rest:
            print('choose --repair-rounds or --verify-rounds')
            return 2
        for flag in ('--repair-rounds', '--verify-rounds'):
            if flag in rest:
                k = rest.index(flag)
                if rest.count(flag) != 1 or k + 1 >= len(rest) or not rest[k+1].isascii() or not rest[k+1].isdigit():
                    print(f'{flag} requires a nonnegative integer')
                    return 2
                rounds = int(rest[k+1])
                verify = verify or flag == '--verify-rounds'
                rest = rest[:k] + rest[k+2:]
        words = [w for w in rest if w != "--verify"]
        if words.count('-o') > 1 or sum(words.count(flag) for flag in _COMPILE_VALUES[1:]) > 1:
            print('give -o and the provider once each; nothing was run')
            return 2
        for flag in _COMPILE_VALUES:
            if flag in words and (words.index(flag) + 1 == len(words)
                                  or words[words.index(flag) + 1].startswith('-')):
                print(f'{flag} requires a value; nothing was run')
                return 2
        unknown = _unknown_option(words, _COMPILE_OPTIONS)
        if unknown is not None:
            # It used to join the request and be sent to the model with it.
            print(f"{unknown} 은(는) 여기서 쓸 수 없는 옵션이거나 = 없이 띄어 써야 하는 옵션입니다. "
                  f"모델을 부르지 않았습니다.\n쓸 수 있는 옵션: {' '.join(_COMPILE_OPTIONS)}")
            return 2
        for flag, setter in (("-o", "out"), ("--provider", "provider"),
                             ("--compile-engine", "provider"), ("--engine", "provider")):
            if flag in words:
                k = words.index(flag)
                val = words[k + 1] if k + 1 < len(words) else None
                if setter == "out":
                    out = val
                else:
                    provider = val
                del words[k:k + 2]
        if provider is not None and provider not in _PROVIDERS:
            print(f"unsupported provider: {provider!r}; use {' | '.join(_PROVIDERS)}")
            return 2
        intent = " ".join(w for w in words if w != "--helper")
        if not intent.strip():
            return _nothing_asked('compile')
        from .authoring import author as _author
        from .store import FlowStore as _FS
        print(f"  🧠 '{intent}' 를 배우는 중… (엔진: {provider or 'auto'})")
        try:
            flow = _author(intent, _make_driver(rest), provider=provider or "auto", narrate=print,
                           verify=verify, rounds=rounds)
        except DirectPermissionMissing:
            raise
        except RuntimeError as exc:
            from .provider_result import unavailable_words
            print(f"compile_failed: {unavailable_words(str(exc)) or exc}")
            return 1
        except TimeoutError:
            print("compile_failed: AI가 제시간에 답하지 않아 저장한 것이 없습니다. 잠시 뒤 다시 해 주세요.")
            return 1
        except ValueError as exc:
            print("compile_failed: AI의 답으로 레시피를 만들지 못해 저장한 것이 없습니다. "
                  f"앱 이름과 할 일을 더 자세히 적어 다시 해 주세요. ({exc})")
            return 1
        if out:
            from .storage import write_private
            path = write_private(out, flow.to_json())
        else:
            path = _FS().save(flow)
        print(f"  ✓ IR 저장: {path}  ({len(flow.steps)}단계, 앱 {flow.target})")
        print(f"  실행:  haejo run {path}")
        return 0

    if cmd == "parameterize":
        # Rewrite an existing recipe so chosen literals become inputs.
        # Text-level transform on the IR: no model, no app, no screen.
        params, rest = _params_from(rest)
        if not rest or not params:
            print('usage: parameterize <flow.json|name> -p 12=a -p 34=b [-p 408=result] '
                  '[--derived result="{{a}} * {{b}}"] [--digits] [-o out.json]')
            return 2
        import json as _j, os as _os
        from .flow import Flow as _F
        from .reparam import parameterize as _par, digits_table as _dt
        if not all(value and name for value, name in params.items()) or "-p" in rest or "--param" in rest:
            print("-p needs VALUE=NAME; nothing was saved")
            return 2
        src, out, derived = rest[0], None, {}
        words = rest[1:]
        i = 0
        while i < len(words):
            flag, equals, value = words[i].partition("=")
            if flag in ("-o", "--derived") and not equals:
                i += 1
                value = words[i] if i < len(words) else ""
            if flag == "-o" and value and not value.startswith("-"):
                out = value
            elif flag == "--derived" and value and not value.startswith("--"):
                # A bare formula is the result's.
                name, _, rhs = value.partition("=") if "=" in value else ("result", "", value)
                if not rhs:
                    print("--derived needs NAME=FORMULA; nothing was saved")
                    return 2
                derived[name or "result"] = rhs
            elif flag not in ("--digits", "--helper") or equals:
                print(f"{flag}: not an option here, or its value is missing; nothing was saved")
                return 2
            i += 1
        if _os.path.exists(src):
            with open(src, encoding="utf-8") as source:
                flow = _F.from_json(source.read())
        else:
            try:
                flow = _load_recipe(src)
            except FileNotFoundError:
                print(f"unknown_flow: no recipe named '{src}' — names: haejo list", file=sys.stderr)
                return 2
        tmpl = _par(flow, params, tables=_dt() if "--digits" in words else None,
                    derived=derived or None)
        if out:
            from .storage import write_private
            path = write_private(out, tmpl.to_json())
        else:
            path = FlowStore().save(tmpl)
        print(f"  ✓ 파라미터화: {path}")
        print(f"    params={tmpl.params} derived={tmpl.derived or {}}")
        print(f"    실행:  haejo run {path} " + " ".join(f"-p {k}=…" for k in tmpl.params if k not in (tmpl.derived or {})))
        return 0

    if cmd == "run":
        # Execute a Flow IR straight from a file — skips intent resolution
        # entirely, which is what you want for scripting/CI.
        strict_params = _strict_run_requested(rest)
        if strict_params and not _valid_strict_run_arguments(rest):
            return _invalid_strict_run_arguments(rest)
        if rest and rest[0] not in ("--help", "-h", "help") and _refuse_run_options('run', rest):
            return 2
        params, rest = _params_from(rest)
        if strict_params:
            rest.remove(_STRICT_PARAM_OPTION)
        if not rest or rest[0] in ("--help", "-h", "help"):
            # `--help` used to be opened as a file and crash with
            # FileNotFoundError — the first thing an agent tries (2026-10-07).
            print('usage: run <flow.json> [-p a=12 -p b=34] [--helper] [--yes] [--think N] [--document /absolute/path] [--journal-dir /absolute/private/run]\n'
                  '  --strict-params requires --flow-sha256; use declared writable inputs with no duplicates\n'
                  '  reviewed run receipt: --flow-sha256 DIGEST --receipt /absolute/private/new.json\n'
                  '  built-in recipes: haejo list · haejo show <name> · haejo replay <name> -p key=value')
            return 2 if not rest else 0
        expected_digest = None
        if "--flow-sha256" in rest:
            index = rest.index("--flow-sha256")
            if (index == 0 or index + 1 >= len(rest) or rest.count("--flow-sha256") != 1
                    or not re.fullmatch(r"[0-9a-f]{64}", rest[index + 1])):
                print("invalid_flow_digest: --flow-sha256 requires a SHA-256 digest", file=sys.stderr)
                return 2
            expected_digest = rest[index + 1]
            del rest[index:index + 2]
        if '--receipt' not in rest:
            return _with_run_outcome(lambda state: _run_file(rest, params, expected_digest,
                                                              strict_params=strict_params, state=state))
        index = rest.index('--receipt')
        if (index == 0 or index + 1 >= len(rest) or rest.count('--receipt') != 1
                or expected_digest is None or any(flag in rest for flag in
                    ('--auto-repair', '--max-repairs', '--repair-timeout'))):
            print('invalid_run_receipt: use one --receipt path with --flow-sha256 and without auto-repair',
                  file=sys.stderr)
            return 2
        from .execution_summary import ReviewedRunReceipt
        try:
            receipt = ReviewedRunReceipt(rest[index + 1], expected_digest)
        except (OSError, ValueError):
            print('invalid_run_receipt: use an absolute new path in a canonical owner-only directory',
                  file=sys.stderr)
            return 2
        del rest[index:index + 2]
        try:
            # The outcome is recorded before the receipt is published, so a
            # receipt write failure never erases it.
            return _with_run_outcome(lambda state: _run_file(rest, params, expected_digest, receipt,
                                                              strict_params=strict_params, state=state),
                                     receipt.state)
        finally:
            _publish_file_run_receipt(receipt)

    if cmd == "replay":
        if not rest:
            print("usage: replay <name>"); return 2
        # Decide the opt-in on the original words: a -p/--param value must not
        # be able to swallow --receipt (or a second one) unnoticed.
        original = list(rest)
        receipt_requested = _named_receipt_requested(original)
        if not receipt_requested and rest[0] not in ("--help", "-h", "help") and _refuse_run_options('replay', original):
            return 2
        params, rest = _params_from(rest)
        if not rest or rest[0] in ("--help", "-h", "help"):
            print("usage: replay <name> [-p a=12 -p b=34] [--helper] [--yes] [--think N] [--document /absolute/path] [--journal-dir /absolute/private/run]\n"
                  "  names: haejo list · inputs and steps: haejo show <name>")
            return 2 if not rest else 0
        if receipt_requested:
            return _replay_with_receipt(original, rest, params)
        return _with_run_outcome(lambda state: _replay_named(rest, params, state=state))

    if cmd == "do":
        try:
            provider, rest = _provider_from(rest)
            general_limits, rest = _general_limits_from(rest)
        except ValueError as exc:
            print(str(exc))
            return 2
        # A path where an intent was expected is a recipe, not a sentence —
        # run it rather than failing to resolve it as natural language.
        import os as _os
        if rest and _os.path.exists(rest[0]) and rest[0].endswith(".json"):
            print("  (" + rest[0] + " 은 IR 파일이라 바로 실행합니다)")
            return main(["run"] + [word for word in rest if word not in ('--strict', '--learn')])
        unknown = _unknown_do_option(rest)
        if unknown is not None:
            if unknown in _DO_OPTIONS + _DO_MENU_OPTIONS and unknown not in rest:
                print(f"{unknown} 은(는) = 없이 띄어 써 주세요"
                      f"{' (예: --think 2)' if unknown == '--think' else ''}. 아무것도 실행하지 않았습니다.")
                return 2
            print(f"{unknown} 은(는) 여기서 쓸 수 없는 옵션입니다. 아무것도 실행하지 않았습니다.\n"
                  f"부탁하는 말의 일부라면 따옴표로 묶어 주세요: haejo do \"… {unknown} …\"\n"
                  f"쓸 수 있는 옵션: {' '.join(_DO_OPTIONS + _DO_READ_EARLIER)}")
            return 2
        intent = " ".join(rest)
        if not intent.strip():
            return _nothing_asked('do')
        # gate on permissions first — the beginner path. UI Automation on
        # Windows has no permission grant or macOS session lock to check.
        if sys.platform != "win32":
            from . import onboard
            if not onboard.run(interactive=False, narrate=lambda s: None):
                code, said = onboard.blocker(onboard.status())
                print(said)
                from .access_log import current
                if current.get() is not None:
                    current.get().task_result({'status': 'failed', 'error': code, 'stage': 'permission'})
                return 1
            from .session import preflight
            pf = preflight()
            if pf["verdict"] == "session_locked":
                print("화면이 잠겨 있어요. 잠금을 풀어주시면 바로 이어서 할게요.")
                _record_reason("screen_locked", "permission")
                return 1
        # Read the flag BEFORE stripping it. Checking `rest` afterwards, as this
        # did, could never be true — so `--learn` has never once reached the
        # authoring path and every unknown task was reported unconditionally.
        learning = "--learn" in rest
        rest = [r for r in rest if r != "--learn"]
        trace_path = None
        if "--trace" in rest:
            k = rest.index("--trace")
            if k + 1 == len(rest) or rest[k + 1].startswith("-"):
                print("--trace requires a path")
                return 2
            trace_path = rest[k + 1]
            rest = [r for j, r in enumerate(rest) if j not in (k, k + 1)]
        # Guard: a trace and a flow are different IRs. Writing a trace over a
        # saved flow destroys the recipe (a real user hit this), so refuse.
        if trace_path:
            import os
            from .store import FlowStore as _FS
            flows_dir = os.path.abspath(_FS().path)
            tp = os.path.abspath(trace_path)
            clashes = os.path.dirname(tp) == flows_dir
            if not clashes and os.path.exists(tp):
                try:
                    import json as _j
                    with open(tp, encoding="utf-8") as fh:
                        clashes = "steps" in _j.load(fh)      # looks like a Flow IR
                except Exception:
                    clashes = False
            if clashes:
                print(f"'{trace_path}' 은(는) 실행 레시피(Flow IR)입니다. "
                      f"트레이스는 다른 경로에 저장해 주세요 (예: --trace run.json).\n"
                      f"  Flow IR  = 무엇을 할지 (haejo show <이름>)\n"
                      f"  Trace IR = 실행 중 무엇이 보였는지 (--trace)")
                return 2

        # Flags are not part of what the user asked for. Left in, `haejo do "..."
        # --helper` sends "… --helper" to the intent matcher as if it were words
        # the person said.
        # `--think [N]`: let the run stop and ask when the screen disagrees with
        # the recipe. Unset, a built-in recipe asks nothing and one promoted
        # from an agent's walk may ask once (see Agent.handle); `--think 0`
        # turns that off too.
        think = None
        if "--think" in rest:
            k = rest.index("--think")
            nxt = rest[k + 1] if k + 1 < len(rest) else ""
            think = int(nxt) if nxt.isdigit() else 1
            rest = [w for j, w in enumerate(rest)
                    if j != k and not (j == k + 1 and nxt.isdigit())]
            intent = " ".join(rest)

        from .menu_approval import take_approval_arg, enabled as _menu_enabled
        _approval = None
        if _menu_enabled():
            # The approval id is an option, never part of the request text.
            try:rest,_approval=take_approval_arg(rest)
            except ValueError as error:print(str(error));return 2
        _menu_json = _menu_enabled() and '--json' in rest
        intent = " ".join(w for w in rest if w not in
                          ("--yes", "-y", "--helper", "--strict", "--no-indicator")
                          + (("--json",) if _menu_enabled() else ())).strip()
        if not intent:
            return _nothing_asked('do')

        driver = _make_driver(rest)
        tracer = None
        if trace_path:
            from .trace import TracingDriver, Trace
            tracer = TracingDriver(driver, Trace(intent=intent))
            driver = tracer
        # STAGE 1+2+3. Learning an unknown task spends model tokens, so it is
        # opt-in: without --learn an unknown request is reported, not billed.
        author_hook = None
        if learning:
            from .authoring import author as _author
            def author_hook(intent_text, drv):        # noqa: E306
                print("  🧠 처음 보는 작업이라 배우는 중… (모델 사용)")
                return _author(intent_text, drv, provider=provider, narrate=print)
        # Reading the request is on by default. A product for people who
        # cannot use a computer cannot answer only to phrasings a regex was
        # written for — and the patterns now say so themselves rather than
        # guessing. `--strict` keeps the old behaviour for scripts that want a
        # hard "I did not understand" instead of a question.
        interpret = None
        if "--strict" not in rest:
            from .ask import ask as _ask

            def interpret(q):                                  # noqa: F811
                print(f"  🧠 말씀을 읽는 중… ({q.kind})")
                return _ask(q, provider=provider, narrate=lambda m: print(f"  {m}"),
                            raise_not_installed=True)

        # The other half: a task no recipe covers is done by looking at the
        # screen and asking about it — one question per screen, not per click.
        # Same boundary problem as learning, and worth saying up front rather
        # than after four provider timeouts.
        general_hook = None
        if interpret is not None:
            from .ask import ask as _ask2, ask_here_paged

            def general_hook(target, goal, confirm, env=None, need=None):  # noqa: F811
                from .ask import where_is
                from .general import run as _run
                def here(g, cands, done):
                    print(f"  👀 화면을 보고 있어요… ({len(cands)}개)")
                    return ask_here_paged(g, cands, done, provider=provider,
                                          budget=general_limits["budget"],
                                          max_pages=general_limits["max_pages"],
                                          narrate=lambda m: print(f"  {m}"))
                def where(field, cands):
                    print(f"  🔎 보내기 전에 '{field}' 를 확인합니다")
                    return _ask2(where_is(field, cands), provider=provider)
                with cooperative_stop() as stop:
                    return _run(driver, target, goal, here, envelope=env,
                                timeout_seconds=general_limits["timeout_seconds"],
                                max_screens=general_limits["max_screens"],
                                witnesses=need, ask_where=where,
                                approve=confirm, narrate=lambda m: print(f"  {m}"),
                                cancelled=stop.is_set)

        judge = None
        if think is None or think:
            # Built lazily in effect: it costs nothing until a step that
            # declared a surprise actually meets one.
            from .judge import model_judge
            judge = model_judge(provider=provider, narrate=lambda s: print(f"  {s}"))
        decider = None
        if interpret is not None:
            from .judge import model_decider
            decider = model_decider(provider=provider, narrate=lambda s: print(f"  {s}"))
        review = None
        if interpret is not None:
            def review(rec, flow, taken):
                try:
                    return _promote_decisions(rec, flow, provider, taken_names=taken)
                except _Refused:
                    return flow
        agent = Agent(driver=driver, narrate=lambda s: print(f"  🗣  {s}"),
                      author=author_hook, interpret=interpret,
                      general=general_hook, judge=judge, decide=decider, review=review)
        # The person should be able to see their computer being driven, and
        # stop it: outline the window while the task runs.
        from .store import FlowStore as _S
        guess = None
        try:
            from .library import builders
            hit = agent.resolve(intent)
            if hit and _S().has(hit.name):
                guess = _S().load(hit.name).target
            elif hit and hit.name in builders():
                # A recipe that ships with Haejo but has not been saved yet still
                # deserves the outline — otherwise the very first run of a task
                # is the one run nobody can see or stop.
                guess = builders()[hit.name]().target
        except Exception:
            guess = None
        from .provider_result import ModelNotInstalled
        try:
            with _indicator_for(guess or "", rest):
                turn = (agent.handle(intent, ask=_confirmer(rest), think=think, approval_id=_approval)
                        if _approval is not None else agent.handle(intent, ask=_confirmer(rest), think=think))
        except ModelNotInstalled as error:
            # Raised while the request was being read, before any app is touched.
            from .access_log import record_failure
            record_failure('model_not_installed', stage='command')
            from .agent import Turn
            turn = Turn("failed", f"{error}\n아직 아무것도 하지 않았어요. 저장된 작업은 AI 없이도 할 수 있어요: haejo list")
        if tracer is not None:
            tracer.trace.flow = turn.flow or "(unresolved)"
            print(f"\n트레이스 저장: {tracer.trace.save(trace_path)}"
                  f"  (이 파일만 있으면 다른 컴퓨터에서 그대로 재현됩니다)")
        detail = getattr(turn, 'detail', None)
        if isinstance(detail, dict) and str(detail.get('type', '')).startswith('approval_'):
            # A menu approval outcome is one JSON object on the last line.
            from .menu_approval import PENDING_EXIT
            if not _menu_json:
                print(f"\n[{turn.status}] {turn.say if not turn.say.startswith('{') else ''}".rstrip())
            print(json.dumps(detail, ensure_ascii=False), file=_MENU_JSON_OUT or sys.stdout)
            return PENDING_EXIT if detail['type'] in ('approval_pending', 'approval_claimed') else 1
        print(f"\n[{turn.status}] {turn.say}")
        from .agent import turn_error
        _record_reason(turn_error(turn), 'request')
        return 0 if turn.status == "done" else 1

    from .command_help import unknown_command
    print(unknown_command(cmd))
    return 2


_DO_OPTIONS = ('--helper', '--yes', '--think', '--learn', '--strict', '--trace', '--no-indicator')
_DO_MENU_OPTIONS = ('--approval', '--json')
_DO_READ_EARLIER = ('--provider', '--general-timeout', '--max-screens', '--prompt-budget',
                    '--max-pages', '--journal-dir')


_COMPILE_VALUES = ('-o', '--provider', '--compile-engine', '--engine')
_COMPILE_OPTIONS = ('--verify', '--verify-rounds', '--repair-rounds', '--helper') + _COMPILE_VALUES


def _not_ready(report):
    """Why this Mac is not ready, for the history; never a reason for doctor to fail."""
    from .onboard import blocker
    try:
        return blocker(report)[0]
    except (KeyError, TypeError):
        return 'unknown_failure'


def _record_reason(error, stage, target=None):
    """Name a failure in the run history unless this run already named one."""
    from .access_log import current, record_failure
    log = current.get()
    if error and log is not None and not log.failure_recorded:
        record_failure(error, stage, target)


def _unknown_do_option(words):
    """The first word shaped like an option that `do` does not have.

    It used to join the request, so a mistyped `--helpr` was read as something
    the person had asked for. A quoted request is one word with spaces in it
    and may contain any option it likes. `--json` and `--approval` belong to
    menu approval and are refused while that is off.
    """
    from .menu_approval import enabled
    return _unknown_option(words, ('-y',) + _DO_OPTIONS + (_DO_MENU_OPTIONS if enabled() else ()))


def _unknown_option(words, known):
    for i, word in enumerate(words):
        if (re.fullmatch(r'--?[A-Za-z][\w-]*(=.*)?', word, re.S) and word not in known
                and (i == 0 or words[i - 1] != '--trace')):
            return word.partition('=')[0]
    return None


class _DriverNotMade(Exception):
    """Carries a failure to connect past a command's own handlers.

    Those handlers answer for input that may have been sent; none was.
    Deliberately not a RuntimeError, which they catch.
    """


def _after_arguments(command, rest, *, close=False):
    """Run a command that parses `rest` itself, then needs a driver."""
    driver = _DriverOnFirstUse(rest)
    try:
        return command(rest, driver)
    except _DriverNotMade as error:
        raise error.__cause__ from None
    finally:
        if close:
            driver.close()


class _DriverOnFirstUse:
    """Makes the driver when a command first needs it.

    These commands check their own arguments, but were handed a driver first:
    `haejo resize` alone answered with a missing permission, not its usage.
    """

    def __init__(self, rest):
        self._rest, self._made = rest, None

    def __getattr__(self, name):
        if self._made is None:
            try:
                self._made = _make_driver(self._rest)
            except Exception as error:
                raise _DriverNotMade from error
        return getattr(self._made, name)

    def close(self):
        if self._made is not None:
            self._made.close()


def _nothing_asked(command):
    """Refuse an empty request before a model or the screen is involved.

    An empty `do` asked a model what was meant, then read the front app and
    looked for something to do there.
    """
    print(f'할 일을 적어 주세요. 아무것도 실행하지 않았습니다.\n'
          f'usage: haejo {command} "<request>" · 자세히: haejo {command} --help')
    return 2


TASK_BINDABLE = frozenset(('windows', 'resize', 'hover'))


def _task_binding(arguments):
    """Resolve goal lifecycle before any driver, helper or KeepAwake work."""
    from . import task as tasks
    from .access_log import COMMANDS
    command = arguments[0] if arguments else ''
    if command == 'task':
        return None, list(arguments), None
    created = None
    try:
        clean, goal, finish = tasks.inline_options(arguments[1:])
        clean, detail, why = tasks.inline_prose(clean)
        if tasks.current.get() is not None:
            if goal is not None or finish or detail is not None or why is not None:
                raise tasks.TaskRefused('task_nested_lifecycle', 'Use lifecycle options on the outer command.')
            _, _, rest = tasks.split_binding(clean, environ={})
            return None, [command, *rest], None
        task_id, explicit, rest = tasks.split_binding(clean)
        if command in ('', '--help', '-h', 'help'):
            return None, [command, *rest] if command else rest, None
        from .command_help import command_help
        if command_help(command, rest) is not None:
            return None, [command, *rest], None
        if command not in COMMANDS and command not in TASK_BINDABLE:
            if explicit or goal is not None or finish or detail is not None or why is not None:
                raise tasks.TaskRefused('task_not_applicable', f'{command or "this command"} does not touch the screen; run it without task options.')
            return None, [command, *rest], None
        if task_id == 'new':
            created = tasks.start(goal, detail=detail)
            task_id = created['id']
        elif goal is not None or detail is not None:
            raise tasks.TaskRefused('task_goal_invalid', 'Use --goal/--detail only with --task new or HAEJO_TASK=new.')
        if task_id is None:
            if finish:
                raise tasks.TaskRefused('task_required', '--finish-task requires a task ID.')
            if why is not None:
                raise tasks.TaskRefused('task_required', '--why records a reason in a task; add --task <id>.')
            return None, list(arguments), None
        binding = tasks.bind(task_id, command, **({'environ': {}} if created else {}))
        binding.created_inline = created is not None
        binding.finish_requested = finish
        binding.why = why
        binding.json_output = '--json' in rest
        return binding, [command, *rest], None
    except (tasks.TaskRefused, OSError) as exc:
        if created is not None:
            try:
                tasks.end(created['id'], 'failed')
            except (OSError, tasks.TaskRefused):
                pass
        code = exc.code if isinstance(exc, tasks.TaskRefused) else 'task_storage_unavailable'
        from .private_fs import access_repair_hint
        detail = exc.detail if isinstance(exc, tasks.TaskRefused) else 'Could not record this task; no UI input was sent.' + access_repair_hint(exc)
        print(json.dumps({'type':'error','error':code,'effect':'not_started','detail':detail},
                         ensure_ascii=False) if '--json' in arguments else f'{code}: {detail}')
        return None, list(arguments), 2


def main(argv=None):
    _utf8_streams()
    arguments = list(sys.argv[1:] if argv is None else argv)
    code = _live(arguments)
    if code is not None:
        return code
    from .access_log import current, AccessLog, COMMANDS
    from . import task as tasks
    if arguments[:1] == ['run'] and _strict_run_requested(arguments[1:]):
        if not _valid_strict_run_arguments(arguments[1:]):
            return _invalid_strict_run_arguments(arguments[1:])
    if arguments[:1] == ['replay'] and _named_receipt_requested(arguments[1:]):
        # Task and journal parsing can remove words. Refuse malformed receipt
        # requests while the CLI still has the operator's exact option pair.
        if _named_receipt_operand(arguments[1:]) is None:
            print(_NAMED_RECEIPT_USAGE, file=sys.stderr)
            return 2
    if arguments[:1] == ['session']:
        from .flow_session import OUTCOME_RECEIPT_USAGE, outcome_receipt_index, outcome_receipt_requested
        if outcome_receipt_requested(arguments[1:]) and outcome_receipt_index(arguments[1:]) is None:
            print(OUTCOME_RECEIPT_USAGE, file=sys.stderr)
            return 2
    binding, arguments, refused = _task_binding(arguments)
    if refused is not None:
        return refused
    argv = arguments
    command = arguments[0] if arguments else ''
    log = AccessLog(command, task=binding) if command in COMMANDS and current.get() is None else None
    if binding is not None:
        try:
            binding.admit(log.path.name if log is not None and log.path is not None else None)
        except tasks.TaskRefused as exc:
            binding.close_unadmitted_inline()
            print(json.dumps({'type': 'error', 'error': exc.code, 'effect': 'not_started', 'detail': exc.detail},
                             ensure_ascii=False) if '--json' in arguments else f'{exc.code}: {exc.detail}')
            if log is not None:
                log.task_result({'status': 'failed', 'error': exc.code, 'stage': 'task'})
                log.finish(2); log.close()
            return 2
        except OSError as exc:
            from .private_fs import access_repair_hint
            binding.close_unadmitted_inline()
            print('task_storage_unavailable: the task could not record this call; nothing was sent to the screen.'
                  + access_repair_hint(exc))
            if log is not None:
                log.task_result({'status': 'failed', 'error': 'task_storage_unavailable', 'stage': 'task'})
                log.finish(2); log.close()
            return 2
    task_token = tasks.current.set(binding) if binding is not None else None
    code = None
    try:
        if binding is not None and binding.created_inline:
            print('HAEJO_TASK ' + json.dumps({'id': binding.task_id}, separators=(',', ':')),
                  file=sys.stderr if binding.json_output else sys.stdout, flush=True)
            hint = tasks.prose_hint(binding.task_id, root=binding.directory.parent)
            if hint:
                print(hint, file=sys.stderr if binding.json_output else sys.stdout, flush=True)
        code = _main_logged(argv, arguments, log)
        return code
    finally:
        if binding is not None:
            try:
                binding.finish(code, log)
                binding.close_if_requested(code)
            finally:
                tasks.current.reset(task_token)


def _main_logged(argv, arguments, log):
    from .access_log import current
    token = current.set(log) if log is not None else None
    try:
        code = _main(argv)
        if log is not None:
            log.finish(code)
        return code
    except FlowStore.MigrationRequired as exc:
        print(f"migration_required: {exc}", file=sys.stderr)
        if log is not None:
            log.finish(2)
        return 2
    except HelperLeaseRefused as exc:
        print(json.dumps(exc.result(), ensure_ascii=False))
        if log is not None:
            log.task_result(exc.result())
            log.finish(2)
        return 2
    except HelperUnavailable:
        detail = "도우미 연결을 사용할 수 없습니다. Haejo 앱에서 권한과 연결 상태를 확인하세요."
        if '--json' in arguments:
            print(json.dumps({'type':'error','error':'helper_unavailable','effect':'unknown','detail':detail},ensure_ascii=False))
        else:
            print('helper_unavailable: '+detail,file=sys.stderr)
        if log is not None:
            log.task_result({'status': 'failed', 'error': 'helper_unavailable', 'stage': 'helper'})
            log.finish(2)
        return 2
    except DirectPermissionMissing as exc:
        if '--json' in arguments:
            print(json.dumps(exc.result(), ensure_ascii=False))
        else:
            print(exc, file=sys.stderr)
        if log is not None:
            log.task_result({'status': 'failed', 'error': exc.code, 'stage': 'permission'})
            log.finish(1)
        return 1
    except BaseException:
        if log is not None:
            log.finish(1)
        raise
    finally:
        if token is not None:
            current.reset(token)
        if log is not None:
            log.close()


if __name__ == "__main__":
    sys.exit(main())
