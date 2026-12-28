"""What a person can do after a stopped run, in fixed words.

Two separate questions: what to look at (from the error code) and whether
running again could repeat an input (from the run's own evidence, never from
the code: the same `stale_observation` is harmless on the first step and a
second message on the third).

A run can be one part of a longer command (a batch row, a `--then` stage, the
rest of a repaired Flow). Its own evidence then says nothing about the parts
before it, so the caller passes `earlier=True`.
"""

import re

from .execution_summary import RunOutcomeState

# flow.py adds this to a missing target when the save panel shows no content.
SAVE_PANEL_UNREADABLE = "저장 창은 열렸지만 macOS가 그 내용을 읽게 해 주지 않았어요"

# code: (what happened, what to do about it)
_WORDS = {
    "target_not_found": ("그 앱을 찾지 못했어요.",
                         "앱이 켜져 있는지, 이름이 맞는지 확인하세요."),
    "screen_locked": ("화면이 잠겨 있어요.", "화면 잠금을 푸세요."),
    "gui_session_unavailable": (
        "지금은 화면에 접근할 수 없어요.",
        "tmux 안에서 실행 중이라면, tmux 밖 터미널에서 실행하거나 "
        "`reattach-to-user-namespace uv run haejo ...` 로 실행하세요."),
    "no_window_content": ("앱 창이 보이지 않아요.",
                          "앱 창이 열려 있는지, 최소화되지 않았는지, 화면이 잠겨 있지 않은지 확인하세요."),
    "empty_tree": ("앱 화면을 읽을 수 없어요.", "앱 창을 한 번 클릭하세요."),
    "target_missing": ("화면에서 필요한 항목을 찾지 못했어요.",
                       "그 항목이 보이는 화면인지 확인하세요. 화면이 맞다면 Flow가 찾는 이름을 고쳐야 할 수 있어요."),
    "target_ambiguous": ("같은 이름의 항목이 여러 개라 무엇을 눌러야 할지 모르겠어요.",
                         "Flow에서 그 항목을 하나로 좁혀 지정해야 해요."),
    "precondition_failed": ("눌러야 할 항목이 지금은 비활성 상태예요.",
                            "빠진 입력이나 열려 있는 대화상자가 없는지 확인하세요."),
    "postcondition_timeout": ("동작은 했는데 결과가 화면에 나타나지 않았어요.", ""),
    "expect_not_met": ("결과가 예상과 달라요.", ""),
    "stale_observation": ("화면이 도중에 바뀌었을 수 있어서 멈췄어요.", ""),
    "target_changed": ("누르려던 항목이 도중에 바뀌었어요.", ""),
    "target_seen_in_front": ("그 앱이 맨 앞에 나와 있어서 입력을 멈췄어요.",
                             "앱을 쓰고 있다면 먼저 마치세요."),
    "aborted_by_user": ("중지 요청을 받아 멈췄어요.", ""),
    "gated": ("승인이나 직접 조작이 필요한 단계에서 멈췄어요.", ""),
    "action_failed": ("동작을 실행하는 중 오류가 났어요.", ""),
    "driver_exception": ("동작을 실행하는 중 오류가 났어요.", ""),
    "wait_timeout": ("기다린 내용이 시간 안에 화면에 나타나지 않았어요.", "기다리는 화면이 열려 있는지 확인하세요."),
    "app_control_not_allowed": ("macOS가 이 앱의 조작을 허용하지 않았어요.",
                                "시스템 설정의 Haejo Helper 앱 목록에 이 앱을 추가하고 ‘항상’으로 바꾸세요."),
    "accessibility_permission_missing": ("Haejo Helper를 거치지 않아 앱을 조작할 권한이 없었어요.",
                                         "같은 명령 끝에 --helper를 붙이세요."),
    "window_list_unavailable": ("앱이 창 목록을 알려 주지 않았어요.",
                                "계속되면 저장하지 않은 작업을 확인한 뒤 앱을 종료했다가 다시 여세요."),
    "application_process_unavailable": ("macOS가 그 앱의 실행 정보를 알려 주지 않았어요.",
                                        "저장하지 않은 작업을 확인한 뒤 앱을 종료했다가 다시 여세요."),
    "target_busy": ("다른 작업이 그 앱을 쓰고 있었어요.", "그 작업이 끝났는지 확인하세요."),
    "input_busy": ("다른 작업이 입력을 쓰고 있었어요.", "그 작업이 끝났는지 확인하세요."),
    "indicator_unavailable": ("조작 중이라는 화면 표시를 켜지 못했어요.",
                              "메뉴바에 Haejo 표시가 보이는지, 시스템 설정의 ‘화면 및 시스템 오디오 녹음’에서 Haejo 권한이 켜져 있는지 확인하세요."),
    "observation_unavailable": ("앱 화면을 읽지 못했어요.", "앱 창이 열려 있는지 확인하세요."),
    "contract_invalidated": ("Flow에 적힌 내용이 지금 화면과 맞지 않아 멈췄어요.", "Flow를 고쳐야 할 수 있어요."),
    "commit_unverified": ("변경이 끝났는지 확인하지 못했어요.", ""),
    "decision_unavailable": ("AI에게 물어보는 단계인데 물어볼 AI가 연결되지 않았어요.", ""),
    "decision_failed": ("AI에게 물어보는 단계에서 답을 받지 못했어요.", ""),
    "decision_invalid": ("AI에게 물어보는 단계에서 쓸 수 있는 답을 받지 못했어요.", ""),
}

# Not driver codes: _code_and_detail reads these from the detail of a common one.
_DETAIL_WORDS = {
    "front_app_not_allowed": ("지금 맨 앞에 있는 앱을 macOS가 Haejo Helper에 허용하지 않아, 쓰고 있는 입력을 건드리지 않는지 확인할 수 없었어요.",
                              "조작할 앱을 맨 앞으로 가져오거나, 시스템 설정의 Haejo Helper 앱 목록에 지금 맨 앞에 있는 앱도 추가하세요."),
    "save_panel_unreadable": (SAVE_PANEL_UNREADABLE + ".",
                              "열려 있는 저장 창에서 직접 저장하거나 취소하세요. 앱을 하나씩 허용한 Mac에서는 macOS가 저장 창을 따로 막을 수 있어요."),
    "save_folder_empty": ("고른 폴더에 보이는 파일이 없어 어느 폴더에 저장되는지 확인하지 못해서, 저장 버튼을 누르지 않았어요.",
                          "열려 있는 저장 창에서 직접 저장하거나 취소하세요. 다음에는 파일이 하나라도 있는 폴더를 고르세요."),
}

# Refused while the Flow was checked, usually before its first step. A decide
# branch is checked when it is entered, after input may have been sent, so the
# words say only that it stopped. The Flow (or the way
# it was started) has to change, so running it again as it is cannot help.
_REFUSED = ("이 방식으로는 실행할 수 없는 단계가 있어 멈췄어요.",
            "위에 나온 단계(0부터 셈)와 이유를 보고 Flow를 고치세요. --helper 없이 실행했다면 붙여 보세요.")
_REFUSED_WORDS = {
    **dict.fromkeys(("invalid_action", "invalid_wait", "visual_scope_required", "drag_unavailable",
                     "explicit_opening_contract_required", "upload_contract_required",
                     "attach_contract_required", "window_preparation_contract_required",
                     "focused_document_guard_unavailable", "navigation_contract_required",
                     "composed_text_aims", "decision_drives_consent"), _REFUSED),
    "contract_required": ("안전 정보(safety)가 없는 단계가 있어 멈췄어요.",
                          "그 단계에 safety를 채우세요. 예시: haejo run --help --example"),
    "unverifiable_input_step": ("결과를 확인할 방법이 없는 입력 단계가 있어 멈췄어요.",
                                "그 단계에 postcondition(실행한 뒤 화면에 보일 결과)을 적으세요."),
    "selection_label_required": ("고를 항목이 적히지 않은 단계가 있어 멈췄어요.",
                                 "그 단계의 params.option_label에 화면에 보이는 항목 이름을 적으세요."),
    "unsupported_schema": ("이 버전이 읽을 수 없는 Flow 형식이라 시작하지 않았어요.",
                           "Flow의 schema 값을 확인하세요."),
}
_WORDS.update(_REFUSED_WORDS)

# A read or a wait did not "do" anything, so the words above would mislead.
_READ_WORDS = {
    "postcondition_timeout": ("기다린 내용이 화면에 나타나지 않았어요.", "읽으려는 화면이 열려 있는지 확인하세요."),
    "expect_not_met": ("화면에서 읽은 내용이 예상과 달라요.", "읽으려는 화면이 열려 있는지 확인하세요."),
    "capture_failed": ("읽으려는 값을 화면에서 찾지 못했어요.", "읽으려는 화면이 열려 있는지 확인하세요."),
}

_READS = ("read", "wait_until")

_RETRY = {
    "earlier": "여기서는 보낸 입력이 없지만, 앞에서 이미 입력을 보냈을 수 있어요. 처음부터 다시 실행하지 말고, "
               "앱의 지금 상태를 확인한 뒤 멈춘 곳부터 이어서 하세요.",
    "refused": "아직 보낸 입력은 없지만, 그대로 다시 실행하면 같은 이유로 멈춰요.",
    "not_started": "아직 보낸 입력이 없으니, 확인한 뒤 다시 실행해도 돼요.",
    "dispatched": "이미 보낸 입력이 있어요. 처음부터 다시 실행하면 같은 입력이 반복될 수 있으니, "
                  "앱의 지금 상태를 먼저 확인하세요.",
    "unknown": "입력이 전달됐는지 확실하지 않아요. 다시 실행하기 전에 앱의 지금 상태를 먼저 확인하세요.",
}


def _code_and_detail(row):
    """The innermost code and text; an initial observe nests both in `detail`."""
    code, detail = row.get("error"), row.get("detail")
    if row.get("status") == "gated":
        code = "gated"
    if isinstance(detail, dict):
        if detail.get("reason") == "screen_locked":
            code = "screen_locked"
        elif code == "wait_observation_failed":
            code = detail.get("error") or code
        code = code or detail.get("error")
        detail = detail.get("detail")
    if code == "action_failed" and detail == "user focus not allowed":
        code = "front_app_not_allowed"
    elif code == "target_missing" and isinstance(detail, str) and SAVE_PANEL_UNREADABLE in detail:
        code = "save_panel_unreadable"
    elif code == "host_evidence_preparation_failed" and detail == "SnapshotUnavailable: snapshot_save_folder_empty":
        code = "save_folder_empty"
    return code if isinstance(code, str) else None, detail if isinstance(detail, str) else ""


def _words(row, code):
    if row.get("action") in _READS and code in _READ_WORDS:
        return _READ_WORDS[code]
    return _DETAIL_WORDS.get(code) or _WORDS.get(code, ("", ""))


def explain(row):
    """(what happened, what to do); either may be empty."""
    code, detail = _code_and_detail(row)
    cause, todo = _words(row, code)
    # A Korean detail names the element or lists the open apps, so it says more
    # than the fixed line. An English one is a driver's internal message.
    if re.search("[가-힣]", detail):
        cause = detail if detail.endswith((".", "요", ")")) else detail + "."
    return cause, todo


def _only_read(result):
    """Every step reached was a read, a wait or a question to the AI, and no other action was tried.

    Any other row or event (a recovery, a walked branch) leaves this False."""
    steps = [row for row in result.log if row.get("step") is not None]
    return (bool(steps) and all(row.get("action") in (*_READS, "decide") and not row.get("target_terminated")
                                and row.get("walked") is None for row in steps)
            and all(event.get("action", {}).get("name") == "read" for event in result.events))


def retry_advice(result, *, earlier=False):
    state = RunOutcomeState()
    state.observe(result)
    outcome = state.snapshot()
    effect = outcome["effect"]
    # `unknown` with a step index means well-formed evidence that was not
    # enough for a receipt; a run that only read has nothing to repeat.
    if effect == "unknown" and "step_index" in outcome and _only_read(result):
        effect = "not_started"
    if effect == "not_started" and earlier:
        effect = "earlier"
    elif effect == "not_started" and result.log and _code_and_detail(result.log[-1])[0] in _REFUSED_WORDS:
        effect = "refused"
    return _RETRY.get(effect, _RETRY["unknown"])


def refused(cause):
    """The same line for a run refused before its first step."""
    return f"다음에 할 일: {cause} {_RETRY['not_started']}"


def next_step(result, *, earlier=False):
    """The line printed under `failed: {...}`; fixed words only."""
    row = result.log[-1] if result.log else {}
    code, _ = _code_and_detail(row)
    cause, todo = _words(row, code)
    if row.get("target_terminated"):
        cause, todo = "동작을 보낸 뒤 앱이 종료됐어요.", ""
    if not cause:
        # Codes are fixed identifiers; anything else could be app text.
        named = isinstance(code, str) and re.fullmatch("[a-z][a-z0-9_]{0,63}", code)
        cause = "실행이 중간에 멈췄어요" + (f"(오류 코드: {code})." if named else ".")
    return "다음에 할 일: " + " ".join(filter(None, (cause, todo, retry_advice(result, earlier=earlier))))


# Where the first task stopped decides what may be left in TextEdit. It types
# only into the new document it made, and never sends Save.
_FIRST_TASK_LEFT = {
    "launch": "TextEdit 문서는 만들지 않았으니, 확인한 뒤 첫 작업을 다시 실행해도 돼요.",
    "observe": "TextEdit 문서는 만들지 않았으니, 확인한 뒤 첫 작업을 다시 실행해도 돼요.",
    "new_document": "글자는 입력하지 않았어요. TextEdit에 빈 새 문서가 생겼을 수 있지만, 확인한 뒤 첫 작업을 다시 실행해도 돼요.",
}
_FIRST_TASK_TYPED = ("TextEdit의 새 문서에 글자가 이미 들어갔을 수 있어요. 그 문서를 먼저 확인하세요. "
                     "첫 작업을 다시 실행하면 새 문서가 하나 더 생겨요.")


def first_task_next_step(stage, code):
    """The same three answers for the welcome task: what, what to do, what is left."""
    cause, todo = _WORDS.get(code, ("첫 작업이 중간에 멈췄어요.", ""))
    if "Flow" in todo:   # this task is fixed; the person has no Flow to correct
        todo = ""
    left = _FIRST_TASK_LEFT["new_document"] if stage in ("new_document_identity", "authorize") \
        else _FIRST_TASK_LEFT.get(stage, _FIRST_TASK_TYPED)
    if code == "aborted_by_user" and left != _FIRST_TASK_TYPED:
        # Stopping was the person's choice, so do not invite another run.
        left = "TextEdit에 글자는 입력하지 않았어요."
    return " ".join(filter(None, (cause, todo, left)))
